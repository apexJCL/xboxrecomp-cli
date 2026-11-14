"""Tests for the native linux install: install_lib.py rendered with
RUNTIME native (linux.install_values), on fake linux bundles; migrate from
a Proton (steamos) install on a fake one; Steam's binary shortcuts.vdf and
the shortcut take-over on scratch copies; and the linux launch.sh in an
installed root (no game data, no Steam, no network).

The Proton install a migrate reads is snapshotted before and after, the
whole tree: migrate only ever copies from it.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import struct
import subprocess

import pytest
from test_steamos_install import found_proton, found_umu, make_bundle, make_exe

from xboxrecomp_cli.package import linux, plib, steamos

pl = plib()
VALUES = linux.install_values(pl)
APP = VALUES["APP"]
EXE = VALUES["EXE"]
BASH = shutil.which("bash")
V1 = "20261101.0000-ca-tb-g1"
V2 = "20261102.0000-ca-tb-g2"
V3 = "20261103.0000-ca-tb-g3"


def load(tmp_path_factory, values, name):
    d = tmp_path_factory.mktemp(name)
    p = str(d / "install_lib.py")
    steamos.render_lf(steamos.template("install_lib.py"), values, p, 0o644)
    spec = importlib.util.spec_from_file_location("install_lib_" + name, p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture(scope="module")
def nil(tmp_path_factory):
    """The native installer."""
    return load(tmp_path_factory, VALUES, "native")


@pytest.fixture(scope="module")
def pil(tmp_path_factory):
    """The Proton (steamos) installer, for the install migrate reads."""
    return load(tmp_path_factory, steamos.steamos_values(pl), "proton")


@pytest.fixture(autouse=True)
def no_real_steam(d, monkeypatch):
    """No test sees the real ~/Games, ~/.steam or a set root variable."""
    h = os.path.join(d, "home")
    os.makedirs(h, exist_ok=True)
    monkeypatch.setenv("HOME", h)
    for k in (VALUES["ROOT_ENV"], VALUES["PROTON_ROOT_ENV"]):
        monkeypatch.delenv(k, raising=False)
    return h


def native_bundle(base, version, exe=b"\x7fELF game", game=None):
    """A payload like `package linux` stages: the ELF exe, lib/, the
    installer, a linux manifest."""
    b = os.path.join(base, "%s-%s-linux" % (APP, version))
    os.makedirs(os.path.join(b, "game_files", "media"))
    files = {
        EXE: exe,
        "lib/libSDL3.so.0": b"\x7fELF sdl",
        "launch.sh": b"#!/bin/sh\nexit 0\n",
        "install.sh": b"#!/bin/sh\n",
        "install_lib.py": b"# lib\n",
        "icon.png": b"png",
        "launch.env.default": b"",
        "README.txt": b"readme\n",
    }
    game = game or {"default.xbe": b"XBEH game", "media/a.xpr": b"asset a"}
    for n, data in files.items():
        os.makedirs(os.path.dirname(os.path.join(b, n)), exist_ok=True)
        with open(os.path.join(b, n), "wb") as f:
            f.write(data)
    for n, data in game.items():
        with open(os.path.join(b, "game_files", n), "wb") as f:
            f.write(data)
    st = {"commit": "a" * 40, "branch": "main", "dirty": False, "dirty_paths": 0, "_dirt": ""}
    m = pl.build_manifest(
        b, "linux-x86_64", version, st, st, "c" * 64, 1, {"CMAKE_BUILD_TYPE": "Release"}, "clang"
    )
    with open(os.path.join(b, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(m, f)
    with open(os.path.join(b, "SHA256SUMS"), "w", encoding="utf-8") as f:
        f.write(pl.sums_text(m))
    return b


def tree(top):
    """Every path under top: (mode, size, mtime, sha256) or a link target."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(top):
        for n in dirnames + filenames:
            p = os.path.join(dirpath, n)
            st = os.lstat(p)
            if os.path.islink(p):
                out[os.path.relpath(p, top)] = ("link", os.readlink(p))
            elif os.path.isfile(p):
                with open(p, "rb") as f:
                    sha = hashlib.sha256(f.read()).hexdigest()
                out[os.path.relpath(p, top)] = (st.st_mode, st.st_size, st.st_mtime_ns, sha)
            else:
                out[os.path.relpath(p, top)] = ("dir", st.st_mode)
    return out


def call(il, bundle, root, *args, running=lambda: False):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            rc = il.main(
                list(args) + ["--root", root, "--bundle", bundle],
                host_check=False,
                bench="/nonexistent-bench",
                umu=found_umu,
                proton=found_proton,
                steam_running=running,
            )
        except SystemExit as e:
            rc = e.code
    return rc, buf.getvalue()


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


# ── binary VDF ───────────────────────────────────────────────────────────


def vstr(k, v):
    return b"\x01" + k.encode() + b"\0" + v.encode() + b"\0"


def vint(k, n):
    return b"\x02" + k.encode() + b"\0" + struct.pack("<I", n)


def vmap(k, body):
    return b"\x00" + k.encode() + b"\0" + body + b"\x08"


def shortcut(i, name, exe, start, opts, appid, icon=""):
    return vmap(
        str(i),
        vint("appid", appid)
        + vstr("AppName", name)
        + vstr("Exe", exe)
        + vstr("StartDir", start)
        + vstr("icon", icon)
        + vstr("ShortcutPath", "")
        + vstr("LaunchOptions", opts)
        + vint("IsHidden", 0)
        + vint("LastPlayTime", 1762990000)
        + vmap("tags", vstr("0", "favorite")),
    )


def shortcuts_vdf(*entries):
    return vmap("shortcuts", b"".join(entries)) + b"\x08"


# ── fixtures: a Proton install with the player's data ────────────────────


def proton_install(pil, d, name="BLiNX-proton"):
    """A steamos install root with saves, settings, a texture pack, a
    launch.env and a Steam shortcut (shortcuts.vdf in d)."""
    src = os.path.join(d, name)
    b = make_bundle(os.path.join(d, "pb"), V1)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = pil.main(
            ["install", "--root", src, "--bundle", b],
            host_check=False,
            bench="/nonexistent-bench",
            umu=found_umu,
            proton=found_proton,
        )
    assert rc == 0, buf.getvalue()
    write(os.path.join(src, "hdd", "UDATA", "4d530065", "save.xsv"), b"save")
    write(os.path.join(src, "config", "config.toml"), "[render]\nscale = 2\n")
    write(
        os.path.join(src, "config", "launch.env"),
        "RECOMP_RENDER_SCALE=2\nPROTONPATH=GE-Proton\nWINEDLLOVERRIDES=x=n\nRECOMP_DUMP=D:/dumps\n",
    )
    write(os.path.join(src, "textures", "textures.pack"), b"pack" * 100)
    write(os.path.join(src, "logs", "game-1.log"), b"log")
    vdf = os.path.join(d, "userdata", "1", "config", "shortcuts.vdf")
    write(
        vdf,
        shortcuts_vdf(
            shortcut(0, "Other", '"/usr/bin/other"', '"/usr/bin/"', "", 7),
            shortcut(
                1,
                "BLiNX 2",
                '"%s"' % os.path.join(src, APP),
                '"%s/"' % src,
                "RECOMP_TEXTURES_PACK=Z:%s/textures/textures.pack RECOMP_TEXTURES_DETILE=on "
                "PROTON_LOG=1 %%command%% -windowed" % src,
                0x9ABCDEF0,
                icon=os.path.join(src, "current", "icon.png"),
            ),
        ),
    )
    return src, vdf


# ── render ───────────────────────────────────────────────────────────────


def test_render_fully(d):
    """The native installer, the linux launch.sh and README part leave no
    placeholder."""
    p = os.path.join(d, "install_lib.py")
    steamos.render_lf(steamos.template("install_lib.py"), VALUES, p, 0o644)
    assert not re.findall(r"@[A-Z_]+@", read(p))
    lv = linux.linux_values(pl)
    for name in ("launch.sh", "README.part"):
        out = os.path.join(d, name)
        steamos.render_lf(linux.template(name), lv, out, 0o755)
        left = [
            x
            for x in re.findall(r"@[A-Z_]+@", read(out))
            if x not in ("@VERSION@", "@INPUT_BINDINGS@")
        ]
        assert not left, (name, left)
    assert subprocess.run([BASH, "-n", os.path.join(d, "launch.sh")]).returncode == 0
    # Not the Proton install's root or variable.
    assert VALUES["DEFAULT_ROOT"] == VALUES["PROTON_ROOT"] + "-linux"
    assert VALUES["ROOT_ENV"] == "BLINX2_LINUX_ROOT"
    assert VALUES["PROTON_ROOT_ENV"] == "BLINX2_ROOT"


def test_linux_patch_name(d):
    assert os.path.basename(linux.patch_path(d, V2, V1)) == "%s-%s-linux-patch-from-%s.tar" % (
        APP,
        V2,
        steamos_short(V1),
    )


def steamos_short(v):
    from xboxrecomp_cli.package import patch

    return patch.short(v)


# ── install, update, rollback ────────────────────────────────────────────


def test_native_install(nil, d):
    root = os.path.join(d, "r")
    rc, out = call(nil, native_bundle(os.path.join(d, "1"), V1), root, "install")
    assert rc == 0, out
    cur = os.path.join(root, "current")
    assert os.readlink(cur) == os.path.join("versions", V1)
    assert os.access(os.path.join(cur, EXE), os.X_OK)
    assert os.path.isfile(os.path.join(cur, "lib", "libSDL3.so.0"))
    assert os.path.isfile(os.path.join(root, "game_files", "default.xbe"))
    # No Proton: no umu-run record, no runtime update, no prefix.
    for n in ("state/umu-run", "state/runtime-update", "prefix"):
        assert not os.path.exists(os.path.join(root, n)), n
    desk = dict(
        line.split("=", 1) for line in read(os.path.join(root, APP + ".desktop")).splitlines()[1:]
    )
    assert desk["Name"] == pl.PRODUCT_NAME  # no Proton install beside it
    b2 = native_bundle(os.path.join(d, "2"), V2, exe=b"\x7fELF v2")
    rc, out = call(nil, b2, root)
    assert rc == 0, out
    assert os.readlink(cur) == os.path.join("versions", V2)
    rc, out = call(nil, b2, root, "rollback")
    assert rc == 0 and os.readlink(cur) == os.path.join("versions", V1), out
    assert not os.path.exists(os.path.join(root, "state", "runtime-update"))
    rc, out = call(nil, b2, root, "status")
    assert rc == 0 and V1 in out and "umu" not in out.lower(), out


def test_native_refuses_proton_options(nil, d):
    b = native_bundle(d, V1)
    for opt in ("--fetch-umu", "--no-proton"):
        rc, out = call(nil, b, os.path.join(d, "r"), "install", opt)
        assert rc == 2 and "steamos (Proton) bundle" in out, out


def test_proton_refuses_native_options(pil, d):
    rc, out = call(pil, make_bundle(d, V1), os.path.join(d, "r"), "install", "--migrate")
    assert rc == 2 and "linux bundle" in out, out


def test_target_guard(nil, pil, d):
    """A linux bundle never installs over a Proton install's root, nor the
    other way round."""
    src, _vdf = proton_install(pil, d)
    before = tree(src)
    rc, out = call(nil, native_bundle(os.path.join(d, "n"), V2), src, "install")
    assert rc == 1 and "holds the steamos-x86_64-proton install" in out, out
    assert tree(src) == before
    root = os.path.join(d, "native")
    assert call(nil, native_bundle(os.path.join(d, "n1"), V1), root, "install")[0] == 0
    rc, out = call(pil, make_bundle(os.path.join(d, "p2"), V2), root, "install")
    assert rc == 1 and "holds the linux-x86_64 install" in out, out


def test_adopts_unpacked_bundle(nil, d):
    """A root holding a hand-unpacked linux bundle (and the hdd/ it ran
    with) takes the install; the unpacked folder is left as it was."""
    root = os.path.join(d, "Games", APP + "-linux")
    hand = native_bundle(root, "20261030.0000-ca-tb-g0")
    write(os.path.join(root, "hdd", "s"), b"s")
    before = tree(hand)
    rc, out = call(nil, native_bundle(os.path.join(d, "1"), V1), root, "install")
    assert rc == 0, out
    assert tree(hand) == before
    assert read(os.path.join(root, "hdd", "s")) == "s"
    # Anything else still makes the root foreign.
    other = os.path.join(d, "other")
    write(os.path.join(other, "notes.txt"), "mine")
    rc, out = call(nil, native_bundle(os.path.join(d, "2"), V1), other, "install")
    assert rc == 1 and "not a %s install root" % APP in out, out


# ── migrate ──────────────────────────────────────────────────────────────


def test_install_migrate(nil, pil, d):
    src, vdf = proton_install(pil, d)
    before, vdf_before = tree(src), tree(os.path.dirname(vdf))
    root = os.path.join(d, "native")
    write(os.path.join(root, "config", "launch.env"), "RECOMP_RENDER_SCALE=3\n")
    rc, out = call(
        nil,
        native_bundle(os.path.join(d, "n"), V1),
        root,
        "install",
        "--migrate",
        "--from",
        src,
        "--shortcuts-vdf",
        vdf,
    )
    assert rc == 0, out
    # Only copies: the Proton install and Steam's file are as they were.
    assert tree(src) == before
    assert tree(os.path.dirname(vdf)) == vdf_before
    assert read(os.path.join(root, "hdd", "UDATA", "4d530065", "save.xsv")) == "save"
    assert read(os.path.join(root, "config", "config.toml")) == "[render]\nscale = 2\n"
    with open(os.path.join(root, "textures", "textures.pack"), "rb") as f:
        assert f.read() == b"pack" * 100
    assert not os.path.exists(os.path.join(root, "logs", "game-1.log"))
    env = read(os.path.join(root, "config", "launch.env"))
    lines = [x for x in env.splitlines() if x and not x.startswith("# From")]
    assert lines == [
        "RECOMP_RENDER_SCALE=3",  # the native value wins
        "# RECOMP_DUMP=D:/dumps   (not migrated: a Windows drive (D:) the native game cannot see)",
        # Z: and the Proton root's textures/ become the native root's.
        "RECOMP_TEXTURES_PACK=%s/textures/textures.pack" % root,
        "RECOMP_TEXTURES_DETILE=on",
    ], env
    assert "PROTONPATH" not in env and "WINEDLL" not in env and "PROTON_LOG" not in env
    assert "game arguments): -windowed" in out, out
    assert "is unchanged and still runs" in out
    assert "(native)" in read(os.path.join(root, APP + ".desktop"))


def test_copy_keeps_holes(nil, d):
    # The Deck's BLiNX 2 hdd images: 5.3 GB of size in 392 MB of blocks.
    # A dense copy filled the disk with zeros.
    src, dst = os.path.join(d, "Partition1.img"), os.path.join(d, "out", "Partition1.img")
    size = 64 * nil.SPARSE_CHUNK + 5
    with open(src, "wb") as f:
        f.write(b"head")
        f.seek(40 * nil.SPARSE_CHUNK)
        f.write(b"mid")
        f.truncate(size)
    nil.copy_file(src, dst)
    with open(src, "rb") as a, open(dst, "rb") as b:
        assert a.read() == b.read()
    assert os.path.getsize(dst) == size
    if os.stat(src).st_blocks * 512 < size // 4:  # the file system keeps holes
        assert os.stat(dst).st_blocks * 512 < size // 4
    assert not os.path.exists(dst + ".tmp-migrate")


def test_migrate_keeps_native_saves(nil, pil, d):
    src, vdf = proton_install(pil, d)
    root = os.path.join(d, "native")
    write(os.path.join(root, "hdd", "mine.xsv"), b"mine")
    write(os.path.join(root, "config", "config.toml"), "[render]\nscale = 4\n")
    assert (
        call(nil, native_bundle(os.path.join(d, "n"), V1), root, "install", "--no-migrate")[0] == 0
    )
    rc, out = call(
        nil, native_bundle(d, V1), root, "migrate", "--from", src, "--shortcuts-vdf", vdf
    )
    assert rc == 0, out
    assert sorted(os.listdir(os.path.join(root, "hdd"))) == ["mine.xsv"]
    assert "kept the native saves" in out
    assert read(os.path.join(root, "config", "config.toml")) == "[render]\nscale = 4\n"
    # Twice adds nothing: every key is there now.
    env = read(os.path.join(root, "config", "launch.env"))
    rc, out = call(
        nil,
        native_bundle(os.path.join(d, "x"), V1),
        root,
        "migrate",
        "--from",
        src,
        "--shortcuts-vdf",
        vdf,
    )
    assert rc == 0 and read(os.path.join(root, "config", "launch.env")) == env, out


def test_stopped_hdd_copy_starts_over(nil, pil, d, monkeypatch):
    """A migrate stopped in the middle of hdd/ leaves hdd.migrate-partial/,
    never a half hdd/; the next migrate copies the saves again."""
    src, vdf = proton_install(pil, d)
    write(os.path.join(src, "hdd", "UDATA", "4d530065", "two.xsv"), b"two")
    root = os.path.join(d, "native")
    b = native_bundle(os.path.join(d, "n"), V1)
    assert call(nil, b, root, "install", "--no-migrate")[0] == 0
    real, n = nil.copy_file, []

    def stop_after_one(s_, d_, base=None):
        if n:
            raise KeyboardInterrupt
        n.append(d_)
        real(s_, d_, base)

    monkeypatch.setattr(nil, "copy_file", stop_after_one)
    with pytest.raises(KeyboardInterrupt):
        call(nil, b, root, "migrate", "--from", src, "--shortcuts-vdf", vdf)
    assert os.path.isdir(os.path.join(root, nil.HDD_PARTIAL))
    hdd = os.path.join(root, "hdd")
    assert not (os.path.isdir(hdd) and os.listdir(hdd))
    write(os.path.join(root, "config", "x.toml.tmp-migrate"), b"half")
    monkeypatch.setattr(nil, "copy_file", real)
    rc, out = call(nil, b, root, "migrate", "--from", src, "--shortcuts-vdf", vdf)
    assert rc == 0 and "copying them again" in out, out
    assert sorted(nil.files_under(hdd)) == sorted(nil.files_under(os.path.join(src, "hdd")))
    assert not os.path.exists(os.path.join(root, nil.HDD_PARTIAL))
    assert not os.path.exists(os.path.join(root, "config", "x.toml.tmp-migrate"))


@pytest.mark.skipif(not hasattr(os, "fork"), reason="flock")
def test_migrate_refuses_a_running_proton_game(nil, pil, d):
    import fcntl

    src, vdf = proton_install(pil, d)
    os.makedirs(os.path.join(src, "state"), exist_ok=True)
    lock = os.path.join(src, "state", "launch.lock")
    with open(lock, "ab") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX)
        before = tree(src)
        rc, out = call(
            nil,
            native_bundle(d, V1),
            os.path.join(d, "native"),
            "migrate",
            "--from",
            src,
            "--shortcuts-vdf",
            vdf,
        )
    assert rc == 1 and "is running" in out, out
    assert tree(src) == before
    assert not os.path.exists(os.path.join(d, "native", "hdd"))


def test_space_check_counts_blocks(nil, pil, d, monkeypatch):
    """A sparse hdd image needs its blocks, not its size."""
    src, vdf = proton_install(pil, d)
    img = os.path.join(src, "hdd", "Partition1.img")
    with open(img, "wb") as f:
        f.truncate(4 << 30)
    if os.stat(img).st_blocks * 512 > 64 << 20:
        pytest.skip("this file system keeps no holes")
    monkeypatch.setattr(nil, "free_bytes", lambda p: 256 << 20)
    rc, out = call(
        nil,
        native_bundle(d, V1),
        os.path.join(d, "native"),
        "migrate",
        "--from",
        src,
        "--shortcuts-vdf",
        vdf,
    )
    assert rc == 0, out
    assert os.path.getsize(os.path.join(d, "native", "hdd", "Partition1.img")) == 4 << 30


def test_links_into_the_proton_root_are_copied(nil, pil, d):
    src, vdf = proton_install(pil, d)
    os.symlink(
        os.path.join(src, "config", "config.toml"), os.path.join(src, "config", "alias.toml")
    )
    os.symlink("/usr/bin", os.path.join(src, "config", "outside"))
    root = os.path.join(d, "native")
    rc, out = call(
        nil, native_bundle(d, V1), root, "migrate", "--from", src, "--shortcuts-vdf", vdf
    )
    assert rc == 0, out
    alias = os.path.join(root, "config", "alias.toml")
    assert not os.path.islink(alias) and read(alias) == "[render]\nscale = 2\n"
    assert os.readlink(os.path.join(root, "config", "outside")) == "/usr/bin"
    # A linked folder inside the Proton root is refused, nothing copied.
    os.symlink(os.path.join(src, "textures"), os.path.join(src, "config", "tex"))
    root2 = os.path.join(d, "native2")
    rc, out = call(
        nil,
        native_bundle(os.path.join(d, "y"), V1),
        root2,
        "migrate",
        "--from",
        src,
        "--shortcuts-vdf",
        vdf,
    )
    assert rc == 1 and "not a file" in out, out
    assert not os.path.exists(os.path.join(root2, "hdd"))


def test_shortcut_name_stays(nil, pil, d):
    """The name written first stays: an update beside no Proton install
    (or a renamed one) keeps the shortcut's name."""
    src, vdf = proton_install(pil, d)
    root = os.path.join(d, "native")
    rc, out = call(
        nil,
        native_bundle(os.path.join(d, "n"), V1),
        root,
        "install",
        "--migrate",
        "--from",
        src,
        "--shortcuts-vdf",
        vdf,
    )
    assert rc == 0, out
    r = nil.Root(root)
    assert nil.desktop_name(r).endswith("(native)")
    nil.write_desktop(r, "My BLiNX")
    assert (
        call(nil, native_bundle(os.path.join(d, "m"), V2), root, "install", "--no-migrate")[0] == 0
    )
    assert nil.desktop_name(r) == "My BLiNX"


def test_install_notes_unpacked_saves(nil, d):
    root = os.path.join(d, "native")
    unpacked = os.path.join(root, "%s-%s-linux" % (APP, V1))
    shutil.copytree(native_bundle(os.path.join(d, "u"), V1), unpacked)
    write(os.path.join(unpacked, "hdd", "UDATA", "s.xsv"), b"s")
    rc, out = call(nil, native_bundle(os.path.join(d, "n"), V2), root, "install", "--no-migrate")
    assert rc == 0, out
    assert "note: %s has saves" % os.path.join(unpacked, "hdd") in out, out
    assert os.listdir(os.path.join(unpacked, "hdd")) == ["UDATA"]


def test_migrate_needs_a_proton_install(nil, d):
    rc, out = call(nil, native_bundle(d, V1), os.path.join(d, "r"), "migrate", "--from", d)
    assert rc == 1 and "no Proton install" in out, out


def test_install_notes_unmigrated(nil, pil, d, monkeypatch):
    """Not on a terminal, install never asks; it names the command."""
    src, _vdf = proton_install(pil, d)
    monkeypatch.setenv(VALUES["PROTON_ROOT_ENV"], src)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    root = os.path.join(d, "native")
    rc, out = call(nil, native_bundle(os.path.join(d, "n"), V1), root, "install")
    assert rc == 0 and "./install.sh migrate" in out, out
    assert not os.path.exists(os.path.join(root, "hdd"))


# ── shortcuts.vdf and the take-over ──────────────────────────────────────


def test_vdf_round_trip(nil):
    data = shortcuts_vdf(
        shortcut(0, "A", '"/a"', '"/"', "X=1 %command%", 1),
        shortcut(1, "B é", "/b", "/", "", 0xFFFFFFFF),
    )
    doc, tail = nil.vdf_parse(data)
    assert nil.vdf_dump(doc, tail) == data
    e = doc["shortcuts"]["1"]
    assert e["AppName"] == "B é" and e["appid"] == (2, b"\xff\xff\xff\xff")
    with pytest.raises(nil.InstallError):
        nil.vdf_parse(data[:-3])


@pytest.mark.parametrize(
    "opts, env, other, args",
    [
        ("A=1 B='x y' %command% -w", [("A", "1"), ("B", "x y")], [], ["-w"]),
        ("gamemoderun A=1 %command%", [], ["gamemoderun", "A=1"], []),
        ("-w", [], [], ["-w"]),
        ("", [], [], []),
    ],
)
def test_split_launch_options(nil, opts, env, other, args):
    assert nil.split_launch_options(opts) == (env, other, args)


def test_windows_path(nil, d):
    src, root = nil.Root(os.path.join(d, "p")), nil.Root(os.path.join(d, "n"))
    assert nil.windows_path("Z:\\home\\deck\\x.pack", src, root) == ("/home/deck/x.pack", None)
    assert nil.windows_path("Z:%s/hdd/a" % src.path, src, root) == (root.p("hdd") + "/a", None)
    assert nil.windows_path("%s/hdd-old/a" % src.path, src, root)[0] == "%s/hdd-old/a" % src.path
    assert nil.windows_path("C:/x", src, root)[0] is None
    assert nil.windows_path("on", src, root) == ("on", None)


def test_take_over_shortcut(nil, pil, d):
    src, vdf = proton_install(pil, d)
    root = os.path.join(d, "native")
    b = native_bundle(os.path.join(d, "n"), V1)
    assert call(nil, b, root, "install", "--no-migrate")[0] == 0
    orig = open(vdf, "rb").read()
    # Never while Steam runs: it writes its own copy back on exit.
    rc, out = call(
        nil,
        b,
        root,
        "take-over-shortcut",
        "--from",
        src,
        "--shortcuts-vdf",
        vdf,
        running=lambda: True,
    )
    assert rc == 1 and "Steam is running" in out, out
    assert open(vdf, "rb").read() == orig
    rc, out = call(nil, b, root, "take-over-shortcut", "--from", src, "--shortcuts-vdf", vdf)
    assert rc == 0, out
    (bak,) = [n for n in os.listdir(os.path.dirname(vdf)) if ".bak-" in n]
    assert open(os.path.join(os.path.dirname(vdf), bak), "rb").read() == orig
    doc, _tail = nil.read_vdf(vdf)
    other, e = doc["shortcuts"]["0"], doc["shortcuts"]["1"]
    assert nil.vdf_parse(orig)[0]["shortcuts"]["0"] == other
    assert e["Exe"] == '"%s"' % os.path.join(root, APP)
    assert e["StartDir"] == '"%s/"' % root
    assert e["icon"] == os.path.join(root, "current", "icon.png")
    assert e["LaunchOptions"] == "%command% -windowed"
    # Name, app id (artwork, play time, controller layout) and tags kept.
    assert e["AppName"] == "BLiNX 2" and e["appid"] == (2, struct.pack("<I", 0x9ABCDEF0))
    assert e["LastPlayTime"] == (2, struct.pack("<I", 1762990000))
    assert e["tags"] == {"0": "favorite"}
    env = read(os.path.join(root, "config", "launch.env"))
    assert "RECOMP_TEXTURES_PACK=%s/textures/textures.pack" % root in env
    assert "RECOMP_TEXTURES_DETILE=on" in env and "PROTON_LOG" not in env
    # The .desktop now names the shortcut taken over, for uninstall and a
    # later --steam.
    assert nil.desktop_name(nil.Root(root)) == "BLiNX 2"
    # A second run finds no shortcut: it says so and adds one instead.
    after = open(vdf, "rb").read()
    rc, out = call(nil, b, root, "take-over-shortcut", "--from", src, "--shortcuts-vdf", vdf)
    assert rc == 0 and "no Steam shortcut starts" in out and "adding one" in out, out
    assert open(vdf, "rb").read() == after


def test_install_take_over_without_a_match(nil, pil, d):
    """install --take-over-shortcut with no shortcut to take checks that
    before installing, and adds one instead (--steam)."""
    src, _vdf = proton_install(pil, d)
    other = os.path.join(d, "other.vdf")
    write(other, shortcuts_vdf(shortcut(0, "Other", '"/usr/bin/other"', '"/usr/bin/"', "", 7)))
    orig = open(other, "rb").read()
    root = os.path.join(d, "native")
    rc, out = call(
        nil,
        native_bundle(os.path.join(d, "n"), V1),
        root,
        "install",
        "--take-over-shortcut",
        "--from",
        src,
        "--shortcuts-vdf",
        other,
    )
    assert rc == 0, out
    i = out.index("adding one instead")
    assert i < out.index("program: installed"), out
    assert "steam: " in out[out.index("program: installed") :]
    assert open(other, "rb").read() == orig


def test_take_over_keeps_the_options_as_written(nil, pil, d):
    """Only the leading KEY=value words leave the launch options; the rest
    stays as the player typed it, quotes and all."""
    src, _vdf = proton_install(pil, d)
    root = os.path.join(d, "native")
    b = native_bundle(os.path.join(d, "n"), V1)
    assert call(nil, b, root, "install", "--no-migrate")[0] == 0
    vdf = os.path.join(d, "mine.vdf")
    opts = "RECOMP_RENDER_SCALE=2 RECOMP_X=\"a b\" gamemoderun %command% -w \"two  words\" 'it''s'"
    write(
        vdf,
        shortcuts_vdf(shortcut(0, "Mine", '"%s"' % os.path.join(src, APP), '"%s/"' % src, opts, 5)),
    )
    rc, out = call(nil, b, root, "take-over-shortcut", "--from", src, "--shortcuts-vdf", vdf)
    assert rc == 0, out
    e = nil.read_vdf(vdf)[0]["shortcuts"]["0"]
    assert e["LaunchOptions"] == "gamemoderun %command% -w \"two  words\" 'it''s'"
    assert "RECOMP_X=a b" in read(os.path.join(root, "config", "launch.env"))
    assert nil.desktop_name(nil.Root(root)) == "Mine"


@pytest.mark.parametrize(
    "opts",
    [
        "A=1 B='x y' %command% -w",
        'A="q \\" r" \\ C=2 %command%',
        "  A=1\tB=2   %command%  ",
        "%command%",
    ],
)
def test_word_spans_split_like_shlex(nil, opts):
    import shlex

    assert [shlex.split(opts[a:b]) for a, b in nil.word_spans(opts)] == [
        [w] for w in shlex.split(opts)
    ]


def test_translate_env_line_breaks_and_dollars(nil, d):
    src, root = nil.Root(os.path.join(d, "p")), nil.Root(os.path.join(d, "n"))
    lines, notes = nil.translate_env(
        [("A", "one\ntwo"), ("B", "$HOME/x"), ("C", "${XDG}/y"), ("D", "5$")], src, root
    )
    assert lines == [
        "# A=one\\ntwo   (not migrated: the value holds a line break)",
        "# B: the $ in its value stays as written (launch.env expands nothing)",
        "B=$HOME/x",
        "# C: the $ in its value stays as written (launch.env expands nothing)",
        "C=${XDG}/y",
        "D=5$",
    ], lines
    assert any("line break" in n for n in notes) and any("B keeps a $" in n for n in notes)


def test_install_take_over_refused_early(nil, pil, d):
    """With Steam running, install --take-over-shortcut stops before it
    installs anything."""
    src, vdf = proton_install(pil, d)
    root = os.path.join(d, "native")
    rc, out = call(
        nil,
        native_bundle(os.path.join(d, "n"), V1),
        root,
        "install",
        "--take-over-shortcut",
        "--from",
        src,
        "--shortcuts-vdf",
        vdf,
        running=lambda: True,
    )
    assert rc == 1 and "Steam is running" in out, out
    assert not os.path.exists(os.path.join(root, "versions"))


# ── launch.sh in an installed root ───────────────────────────────────────


@pytest.mark.skipif(BASH is None, reason="no bash")
def test_launch_uses_install_root(nil, d, monkeypatch):
    """Installed, launch.sh (in versions/<v>/) takes the install's root,
    whatever BLINX2_ROOT says; unpacked, that variable names the root."""
    lv = linux.linux_values(pl)
    b = native_bundle(os.path.join(d, "n"), V1)
    steamos.render_lf(linux.template("launch.sh"), lv, os.path.join(b, "launch.sh"), 0o755)
    make_exe(os.path.join(b, EXE), 'echo "HDD=$RECOMP_HDD_DIR"\n')
    with open(os.path.join(b, "SHA256SUMS"), "w", encoding="utf-8") as f:
        man = pl.build_manifest(
            b,
            "linux-x86_64",
            V1,
            *(
                [{"commit": "a" * 40, "branch": "m", "dirty": False, "dirty_paths": 0, "_dirt": ""}]
                * 2
            ),
            "c" * 64,
            1,
            {},
            "clang",
        )
        f.write(pl.sums_text(man))
    with open(os.path.join(b, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f)
    root = os.path.join(d, "root")
    assert call(nil, b, root, "install")[0] == 0
    elsewhere = os.path.join(d, "elsewhere")
    env = dict(os.environ, **{lv["ROOT_ENV"]: elsewhere})
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    r = subprocess.run(
        [BASH, os.path.join(root, APP)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )
    want = os.path.realpath(root)
    assert r.returncode == 0 and ("HDD=%s/hdd" % want) in r.stdout.decode(), r.stdout
    assert os.path.isdir(os.path.join(root, "logs"))
    assert not os.path.exists(elsewhere)
    # Unpacked: the variable wins.
    r = subprocess.run(
        [BASH, os.path.join(b, "launch.sh")],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    assert ("HDD=%s/hdd" % os.path.realpath(elsewhere)) in r.stdout.decode(), r.stdout
