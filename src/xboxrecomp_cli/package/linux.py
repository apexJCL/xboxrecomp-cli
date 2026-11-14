"""The linux target: the native build (Direct3D 11 over Vulkan through
DXVK-native) as one folder that runs where it is unpacked, and one tar that
is the same from any build host.

The folder holds the exe (its RUNPATH is $ORIGIN/lib), lib/ with the shared
libraries a Steam Deck's host lacks or has at another version, launch.sh,
the licence of every library in lib/ and BUNDLED-LIBRARIES.md. The
libraries come from where the build linked them (its CMakeCache):
DXVK-native's release, the toolkit's vkd3d-shader build and the sniper
sysroot. elfcheck.check then reads every ELF in the payload: a dependency
that is neither a host library nor bundled with its licence stops the
package."""

import glob
import os
import shutil

from ..host import CliError
from . import DEFAULTS as TEMPLATES
from . import app, elfcheck, g
from . import template as find_template
from .steamos import render_lf, stage_installer, steamos_values, wrap_steamos

DEFAULTS = os.path.join(TEMPLATES, "linux")
LICENCES = os.path.join(DEFAULTS, "LICENSES")

# The libraries lib/ may hold, by soname: where the build found them, the
# credits.py entry, the licence and its file (templates/linux/LICENSES/,
# the Debian copyright files of the sniper SDK's packages, which carry
# every notice of the binaries they describe).
BUNDLED = {
    "libdxvk_d3d11.so.0": {
        "from": "dxvk",
        "credit": "DXVK",
        "license": "Zlib",
        "file": "dxvk-copyright.txt",
    },
    "libdxvk_dxgi.so.0": {
        "from": "dxvk",
        "credit": "DXVK",
        "license": "Zlib",
        "file": "dxvk-copyright.txt",
    },
    # LGPL: the text is the toolkit's LICENSES/LGPL-2.1.txt (staged for
    # every target); the library stays a separate, replaceable file, and
    # BUNDLED-LIBRARIES.md names the exact source.
    "libvkd3d-shader.so.1": {
        "from": "vkd3d",
        "credit": "vkd3d",
        "license": "LGPL-2.1-or-later",
        "file": "vkd3d-copyright.txt",
    },
    # The Deck's host has SDL3 3.4.12; the game is built against sniper's
    # 3.4.16 headers, so it ships the library it was built with.
    "libSDL3.so.0": {
        "from": "sysroot",
        "credit": "SDL",
        "license": "Zlib",
        "file": "sdl3-copyright.txt",
    },
    "libepoxy.so.0": {
        "from": "sysroot",
        "credit": "libepoxy",
        "license": "MIT",
        "file": "libepoxy-copyright.txt",
    },
    # xbox_kernel's OpenSSL::Crypto: sniper has only 1.1, which SteamOS no
    # longer ships.
    "libcrypto.so.1.1": {
        "from": "sysroot",
        "credit": "OpenSSL",
        "license": "OpenSSL",
        "file": "openssl-1.1-copyright.txt",
    },
}

# The toolkit licence text an LGPL library needs beside it.
LGPL_TEXT = "LGPL-2.1.txt"
VKD3D_SOURCE = "https://dl.winehq.org/vkd3d/source/vkd3d-%s.tar.xz"


def template(name):
    """The game's override of a linux template, else the CLI's default."""
    return find_template("linux", name, content=name == "README.part")


def linux_values(lib):
    """The @KEY@ values of the linux templates."""
    from . import patch

    G = g()
    return {
        "NAME": lib.PRODUCT_NAME,
        "APP": app(),
        "EXE": G.exe_name,
        "ROOT_ENV": G.m["game"]["slug"].upper().replace("-", "_") + "_ROOT",
        # The installer's, for the README (install_values has the rest).
        "INSTALL_ROOT": patch.linux_default_root(G.m),
        "INSTALL_ROOT_ENV": patch.linux_root_env(G.m),
        "PROTON_ROOT": G.m["data"]["steamos"],
        "SHORTCUT": lib.PRODUCT_NAME + " (native)",
    }


def install_values(lib):
    """The @KEY@ values of the installer the linux bundle shares with the
    steamos one (templates/steamos/install_lib.py, RUNTIME native). Its
    root and variable are not the Proton install's (patch.linux_root), so
    the two installs of a game never share a folder; the Proton ones name
    migrate's source."""
    from . import patch

    v = steamos_values(lib)
    v.update(
        {
            "RUNTIME": "native",
            "DEFAULT_ROOT": patch.linux_default_root(g().m),
            "ROOT_ENV": patch.linux_root_env(g().m),
        }
    )
    return v


def _cache_value(cache, key):
    v = (cache or {}).get(key)
    return v if v else None


def lib_dirs(cache):
    """{"dxvk", "vkd3d", "sysroot": [dirs]} from the build's CMakeCache
    (lib.read_cache's dict): where the exe was linked against them."""
    dirs = {"dxvk": [], "vkd3d": [], "sysroot": []}
    dx = _cache_value(cache, "XBOXRECOMP_DXVK_NATIVE_CACHE")
    if dx:
        dirs["dxvk"] = sorted(
            glob.glob(os.path.join(dx, "dxvk-native-*-steamrt-sniper", "usr", "lib"))
        )
    vk = _cache_value(cache, "XBOXRECOMP_VKD3D_SHADER_DIR")
    if vk:
        dirs["vkd3d"] = [os.path.join(vk, "lib")]
    sr = _cache_value(cache, "SNIPER_SYSROOT")
    if sr:
        dirs["sysroot"] = [
            os.path.join(sr, "usr", "lib", "x86_64-linux-gnu"),
            os.path.join(sr, "lib", "x86_64-linux-gnu"),
        ]
    return dirs


def find_lib(name, dirs):
    """The real file behind soname name in dirs (symlinks followed), or
    None."""
    for d in dirs:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return os.path.realpath(p)
    return None


def resolve(exe, cache, bundled=None, host=None):
    """[(soname, source file)] of every bundled library exe needs, its
    own needs followed, in the order found. A library in neither table is
    left for elfcheck.check to report."""
    bundled = BUNDLED if bundled is None else bundled
    host = elfcheck.HOST if host is None else host
    dirs = lib_dirs(cache)
    out, seen = [], set()
    todo = list(_needed(exe))
    while todo:
        name = todo.pop(0)
        if name in seen or name in host or name not in bundled:
            continue
        seen.add(name)
        src = find_lib(name, dirs[bundled[name]["from"]])
        if not src:
            raise CliError(
                "linux: %s (needed by the game) is not in %s; reconfigure the build "
                "(xbr build linux)" % (name, ", ".join(dirs[bundled[name]["from"]]) or "the build")
            )
        out.append((name, src))
        todo += _needed(src)
    return out


def _needed(path):
    """path's DT_NEEDED; a file elfcheck cannot read stops the package."""
    try:
        return elfcheck.read_dynamic(path)["needed"]
    except elfcheck.ElfError as err:
        raise CliError("linux: %s" % err) from None


def lib_inputs(exe, cache):
    """The stage key's view of lib/: each library's source path and size
    and mtime (a moved pin or rebuilt sysroot restages)."""
    out = {}
    for name, src in resolve(exe, cache):
        st = os.stat(src)
        out[name] = [src, st.st_size, int(st.st_mtime)]
    return out


def stage_linux(payload, exe, cache, lib, icon_dir=None):
    """The exe (no suffix, mode 0755), lib/, launch.sh, the installer
    (install.sh, install_lib.py, running_game.py, icon.png), the licences
    and BUNDLED-LIBRARIES.md; then elfcheck over the result."""
    G = g()
    dst = os.path.join(payload, G.exe_name)
    shutil.copy2(exe, dst)
    os.chmod(dst, 0o755)
    libs = resolve(exe, cache)
    if libs:
        os.makedirs(os.path.join(payload, "lib"))
    for name, src in libs:
        p = os.path.join(payload, "lib", name)
        shutil.copyfile(src, p)
        os.chmod(p, 0o755)
    render_lf(template("launch.sh"), linux_values(lib), os.path.join(payload, "launch.sh"), 0o755)
    if icon_dir:
        stage_installer(payload, install_values(lib), icon_dir)
    stage_licences(payload, libs, exe, cache)
    problems = elfcheck.check(payload, G.exe_name, BUNDLED)
    if problems:
        raise CliError("refusing to package (linux libraries):\n  " + "\n  ".join(problems))


def stage_licences(payload, libs, exe=None, cache=None):
    """Each bundled library's licence into LICENSES/ and
    BUNDLED-LIBRARIES.md naming the library, its version and where its
    source is. Refuses a library with no credits.py entry, and an LGPL one
    without the toolkit's LGPL text staged (stage_toolkit_licenses)."""
    from .. import credits

    dst = os.path.join(payload, "LICENSES")
    by_name = {c["name"]: c for c in credits.THIRD_PARTY}
    problems = []
    rows = []
    for name, src in libs:
        info = BUNDLED[name]
        c = by_name.get(info["credit"])
        if c is None:
            problems.append("%s: no credits.py entry named %s" % (name, info["credit"]))
            continue
        if "LGPL" in info["license"] and not os.path.isfile(os.path.join(dst, LGPL_TEXT)):
            problems.append("%s: LICENSES/%s (the toolkit's) is not staged" % (name, LGPL_TEXT))
        rows.append((name, os.path.basename(src), info, c))
    if problems:
        raise CliError("cannot license the bundled libraries: " + "; ".join(problems))
    if not rows:
        return
    os.makedirs(dst, exist_ok=True)
    for f in sorted({info["file"] for _, _, info, _ in rows}):
        shutil.copyfile(os.path.join(LICENCES, f), os.path.join(dst, f))
    lines = [
        "# Libraries in lib/",
        "",
        "The game loads these shared libraries from lib/ beside it. Each is the",
        "unmodified upstream build named below and may be replaced by another",
        "build of the same library and soname. Their licences are in this folder.",
        "",
        "| File | Library | Licence | Licence file | Source |",
        "|---|---|---|---|---|",
    ]
    for name, real, info, c in rows:
        source = c["url"]
        if info["from"] == "vkd3d":
            # LGPL: the bundle names the exact source it was built from,
            # never the project's front page.
            source = vkd3d_source(cache)
            if not source:
                raise CliError(
                    "linux: the vkd3d-shader build has no valid SOURCE file (vkd3d "
                    "<version> sha256 <sha>); rebuild it (xbr setup linux)"
                )
        lines.append(
            "| lib/%s (%s) | %s | %s | %s%s | %s |"
            % (
                name,
                real,
                c["name"],
                info["license"],
                info["file"],
                ", " + LGPL_TEXT if "LGPL" in info["license"] else "",
                source,
            )
        )
    lines += [
        "",
        "DXVK is the dxvk-native release for the Steam Linux Runtime 3.0 (sniper);",
        "SDL3, libepoxy and OpenSSL 1.1 are that runtime's Debian packages, whose",
        "sources are on repo.steampowered.com (steamrt sniper).",
        "",
    ]
    with open(os.path.join(dst, "BUNDLED-LIBRARIES.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))


def vkd3d_source(cache):
    """The source line, <url> (sha256 <sha>), from the vkd3d build's SOURCE file."""
    vk = _cache_value(cache, "XBOXRECOMP_VKD3D_SHADER_DIR")
    try:
        with open(os.path.join(vk or "", "SOURCE"), encoding="utf-8") as f:
            words = f.read().split()
    except OSError:
        return None
    if len(words) == 4 and words[0] == "vkd3d" and words[2] == "sha256":
        return "%s (sha256 %s)" % (VKD3D_SOURCE % words[1], words[3])
    return None


def bundle_path(out, version):
    return os.path.join(out, "%s-%s-linux.tar" % (app(), version))


def patch_path(out, version, base_version):
    from .steamos import patch_path as steamos_patch_path

    return steamos_patch_path(out, version, base_version, "linux")


def wrap_linux(payload, version, exe, out, choice=None):
    """The full tar, or a patch (choice), as wrap_steamos makes them, with
    the exe, launch.sh and install.sh executable (the loader maps lib/'s
    libraries without the x bit)."""
    top = "%s-%s-linux" % (app(), version)
    execs = {"launch.sh", "install.sh", g().exe_name}
    return wrap_steamos(
        payload,
        version,
        exe,
        out,
        top,
        choice,
        dst=bundle_path(out, version),
        execs=execs,
        target="linux",
    )
