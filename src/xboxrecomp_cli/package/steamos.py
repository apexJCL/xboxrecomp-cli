"""The steamos target: the payload's launch and install scripts, and one tar
that is the same from any build host.

The installer (install.sh, install_lib.py), the launcher (launch.sh) and the
README's install section are this CLI's own, game-agnostic templates
(templates/steamos/), filled with the game's values from game.toml. A game
that needs its own copy of one puts it in <package.templates>/steamos/ (or
README.part in <package.content>/steamos/), and that file wins."""

import io
import json
import os
import shutil
import tarfile

from .. import pins
from ..host import CliError
from . import DEFAULTS as TEMPLATES
from . import app, g, render
from . import template as find_template

DEFAULTS = os.path.join(TEMPLATES, "steamos")
# Rendered with steamos_values(); install.sh is the one the installer runs.
FILES = (("install.sh", 0o755), ("launch.sh", 0o755), ("install_lib.py", 0o644))


def template(name):
    """The game's override of a steamos template, else the CLI's default."""
    return find_template("steamos", name, content=name == "README.part")


def steamos_values(lib):
    """The @KEY@ values of the steamos templates."""
    G = g()
    umu = pins.UMU_LAUNCHER
    proton = pins.GE_PROTON
    return {
        "NAME": lib.PRODUCT_NAME,
        "APP": app(),
        "PRODUCT": lib.PRODUCT,
        "EXE": G.exe_name,
        "SOURCE_NAME": lib.SOURCE_NAME,
        "DEFAULT_ROOT": G.m["data"]["steamos"],
        "ROOT_ENV": G.m["game"]["slug"].upper().replace("-", "_") + "_ROOT",
        "UMU_VERSION": umu["version"],
        "UMU_URL": umu["url"],
        "UMU_SHA256": umu["sha256"],
        "PROTON_VERSION": proton["version"],
        "PROTON_DIR": proton["dir"],
        "PROTON_URL": proton["url"],
        "PROTON_SHA256": proton["sha256"],
        "RUNTIME": "proton",
        "PROTON_ROOT": G.m["data"]["steamos"],
        "PROTON_ROOT_ENV": G.m["game"]["slug"].upper().replace("-", "_") + "_ROOT",
    }


def render_lf(src, values, dst, mode):
    """render(), with LF line endings whatever the checkout did."""
    render(src, values, dst, mode)
    with open(dst, "rb") as f:
        data = f.read()
    if b"\r\n" in data:
        with open(dst, "wb") as f:
            f.write(data.replace(b"\r\n", b"\n"))


RUNNING_GAME = os.path.join(os.path.dirname(os.path.dirname(__file__)), "running_game.py")


def stage_running_game(dst, exe):
    """running_game.py with DEFAULT_EXE set, so the bundle's copy runs with
    no --exe."""
    with open(RUNNING_GAME, encoding="utf-8") as f:
        text = f.read()
    old = "DEFAULT_EXE = None\n"
    assert text.count(old) == 1, RUNNING_GAME
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(text.replace(old, "DEFAULT_EXE = %s\n" % json.dumps(exe)))


def stage_steamos(payload, lib, icon_dir):
    """install.sh, launch.sh, install_lib.py, the CLI's running_game.py
    with the game's exe baked in (install.sh status asks it whether a copy
    runs) and the icon."""
    values = steamos_values(lib)
    render_lf(template("launch.sh"), values, os.path.join(payload, "launch.sh"), 0o755)
    stage_installer(payload, values, icon_dir)


def stage_installer(payload, values, icon_dir):
    """What the installer needs besides launch.sh (the linux target's
    install shares it, with its own values)."""
    for name, mode in FILES:
        if name != "launch.sh":
            render_lf(template(name), values, os.path.join(payload, name), mode)
    stage_running_game(os.path.join(payload, "running_game.py"), g().exe_name)
    shutil.copy2(os.path.join(icon_dir, "icon.png"), os.path.join(payload, "icon.png"))


def bundle_path(out, version):
    return os.path.join(out, "%s-%s-steamos.tar" % (app(), version))


# What a patch tar holds besides the changed and new files: the applier and
# what install.sh status runs, so the patch is applied by its own code (a
# base installed by an older install.sh is patched by this one).
PATCH_TOOLS = ("install.sh", "install_lib.py", "running_game.py")


def patch_path(out, version, base_version, target="steamos"):
    from . import patch

    return os.path.join(
        out, "%s-%s-%s-patch-from-%s.tar" % (app(), version, target, patch.short(base_version))
    )


def tar_rel(dirpath, payload, path=os.path):
    """dirpath's tar name below payload. Tar names use '/' on every build
    host: a Windows relpath (shaders\\crt) would match no patch path and
    drop the folder's files. path: the os.path module (ntpath in tests)."""
    return path.relpath(dirpath, payload).replace(path.sep, "/")


def wrap_steamos(
    payload, version, exe, out, top=None, choice=None, dst=None, execs=None, target="steamos"
):
    """One tar, written by tarfile with explicit modes, uid/gid 0 and no
    owner names (no account name leaks), the exe's mtime on every member and
    no symlinks: the same file from any build host, NTFS included. top: the
    tar's one folder, <App>-<version>-steamos (the staged payload keeps a
    fixed name, so the next run finds it). choice: a patch (patch.Choice):
    the tar holds only the changed and new files, the applier, the full
    manifest and SHA256SUMS, and patch.json; it is as deterministic as the
    full tar. dst and execs: another target's full tar (linux) and its
    top-level executables; target: the patch's name (linux patches too)."""
    from . import patch

    if choice is not None and choice.kind == "patch":
        dst = patch_path(out, version, choice.base.version, target)
        doc = patch.patch_doc(choice.base, _manifest(payload), choice.diff)
        only = {e["path"] for e in patch.shipped(choice.diff)}
        only |= set(PATCH_TOOLS) | {"manifest.json", "SHA256SUMS"}
        extra = {patch.PATCH_JSON: (json.dumps(doc, indent=1) + "\n").encode()}
        top = os.path.basename(dst)[: -len(".tar")]
    else:
        dst = dst or bundle_path(out, version)
        only, extra = None, {}
        top = top or "%s-%s-steamos" % (app(), version)
    part = dst + ".part"
    mtime = int(os.path.getmtime(exe))
    execs = execs or {"install.sh", "launch.sh"}

    def info(arc, path, isdir, size=None):
        ti = tarfile.TarInfo(arc)
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = ""
        ti.mtime = mtime
        if isdir:
            ti.type, ti.mode = tarfile.DIRTYPE, 0o755
        else:
            ti.size = os.path.getsize(path) if size is None else size
            ti.mode = 0o755 if os.path.basename(arc) in execs and arc.count("/") == 1 else 0o644
        return ti

    def wanted_dir(rel):
        # A patch names a folder only when it ships something below it.
        if only is None:
            return True
        return any(p.startswith(rel + "/") for p in only)

    with tarfile.open(part, "w", format=tarfile.PAX_FORMAT) as t:
        t.addfile(info(top, payload, True))
        for dirpath, dirnames, filenames in os.walk(payload):
            dirnames.sort()
            rel = tar_rel(dirpath, payload)
            for d in dirnames:
                p = os.path.join(dirpath, d)
                if os.path.islink(p):
                    raise CliError("symlink in the payload: %s" % p)
                drel = "/".join(x for x in (rel, d) if x != ".")
                if wanted_dir(drel):
                    t.addfile(info(top + "/" + drel, p, True))
            for fn in sorted(filenames):
                p = os.path.join(dirpath, fn)
                if os.path.islink(p):
                    raise CliError("symlink in the payload: %s" % p)
                frel = "/".join(x for x in (rel, fn) if x != ".")
                if only is not None and frel not in only:
                    continue
                with open(p, "rb") as f:
                    t.addfile(info(top + "/" + frel, p, False), f)
        for name in sorted(extra):
            data = extra[name]
            t.addfile(info(top + "/" + name, None, False, len(data)), io.BytesIO(data))
    os.replace(part, dst)
    return dst


def _manifest(payload):
    with open(os.path.join(payload, "manifest.json"), encoding="utf-8") as f:
        return json.load(f)
