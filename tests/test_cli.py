"""The CLI's host logic, with fake downloads and mocked hosts: no network,
no toolchain, no build. A test that needs a game tree gets a scratch copy
of testdata/game (fake_tree), so nothing real is read or written.

  uv run pytest tests/test_cli.py

(These were BLiNX 2's scripts/test_blinx2_cli.py, against blinx2.py.)
"""

import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tarfile
import urllib.request
import zipfile

from xboxrecomp_cli import build, env, fetch, host, main, manifest, pipeline, setup, toolkit
from xboxrecomp_cli import doctor as doctor_mod
from xboxrecomp_cli import package as pkg
from xboxrecomp_cli.host import CliError
from xboxrecomp_cli.package import lib as pl

HERE = os.path.dirname(os.path.abspath(__file__))
GAME = os.path.join(HERE, "testdata", "game")


def raises(fn, *a, match=""):
    try:
        fn(*a)
    except CliError as e:
        assert match in str(e), (match, str(e))
        return str(e)
    raise AssertionError("no CliError from %s%r" % (fn.__name__, a))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def gen_inputs():
    """Every group's inputs together (the key keeps them per group)."""
    out = {}
    for v in pipeline.group_inputs().values():
        out.update(v)
    return out


def stage_argv():
    """The commands a fresh `analyze` + `recomp` runs, with placeholders,
    as one list (the key hashes them per group, pipeline.group_argv)."""
    cmds = pipeline.parse_cmds() + pipeline.disasm_cmds() + pipeline.funcid_cmds()
    cmds += pipeline.abi_cmds() + pipeline.names_cmds() + pipeline.symbols_cmds()
    cmds += pipeline.recomp_cmds()
    return pipeline._placeholders(json.dumps(cmds))


SPIN_FLAG = 'parser.add_argument("--spin-waits", metavar="JSON")\n'


@contextlib.contextmanager
def fake_tree(d):
    """The test game copied to d/cat with the files the pipeline reads, a
    fake toolkit at d/tk; the current game while it runs."""
    root = os.path.join(d, "cat")
    tk = os.path.join(d, "tk")
    os.makedirs(root)
    shutil.copy(os.path.join(GAME, "game.toml"), root)
    shutil.copytree(os.path.join(GAME, "config"), os.path.join(root, "config"))
    G = manifest.load(root)
    for p in (G.gen, G.game_files, G.out):
        os.makedirs(p, exist_ok=True)
    for p, text in (
        (G.xbe, "xbe"),
        (G.seeds[0], "[]"),
        (G.names_hooks[0], "#"),
        (G.recomp_manual, "/* */"),
        (G.spin_waits, "{}"),
    ):
        write(p, text)
    open(os.path.join(G.gen, "recomp_funcs.h"), "w", encoding="utf-8").close()
    os.makedirs(os.path.join(tk, "tools", "recomp", "output"), exist_ok=True)
    # The fork's recomp parser has --spin-waits (upstream's has none).
    write(os.path.join(tk, "tools", "recomp", "spin_waits_flag.py"), SPIN_FLAG)
    keys = ("XBOXRECOMP_DIR", "ICALL_DB", "SPLIT", "XBOXRECOMP_PYTHON", "LLVM_MINGW_ROOT")
    env_saved = {k: os.environ.get(k) for k in keys}
    saved = manifest.current()
    os.environ["XBOXRECOMP_DIR"] = tk
    for k in ("ICALL_DB", "SPLIT"):
        os.environ.pop(k, None)
    manifest.use(G)
    try:
        yield root, tk
    finally:
        manifest.use(saved)
        for k, v in env_saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_host_mapping():
    assert [
        host.host_os(s) for s in ("Windows", "Darwin", "Linux", "CYGWIN_NT-10.0", "MSYS_NT")
    ] == ["windows", "macos", "linux", "windows", "windows"]
    assert [host.host_arch(m) for m in ("AMD64", "x86_64", "arm64", "aarch64", "ARM64")] == [
        "x86_64",
        "x86_64",
        "aarch64",
        "aarch64",
        "aarch64",
    ]
    assert host.exe_suffix("windows") == ".exe" and host.exe_suffix("linux") == ""


def test_asset_selection():
    t = "20260922"
    want = {
        ("windows", "x86_64"): "llvm-mingw-20260922-ucrt-x86_64.zip",
        ("windows", "aarch64"): "llvm-mingw-20260922-ucrt-aarch64.zip",
        ("linux", "x86_64"): "llvm-mingw-20260922-ucrt-ubuntu-22.04-x86_64.tar.xz",
        ("linux", "aarch64"): "llvm-mingw-20260922-ucrt-ubuntu-22.04-aarch64.tar.xz",
        ("macos", "x86_64"): "llvm-mingw-20260922-ucrt-macos-universal.tar.xz",
        ("macos", "aarch64"): "llvm-mingw-20260922-ucrt-macos-universal.tar.xz",
    }
    for (o, a), name in want.items():
        assert fetch.mingw_asset_name(t, o, a) == name
    raises(fetch.mingw_asset_name, t, "freebsd", "x86_64", match="no llvm-mingw build")
    assert fetch.mingw_dir_for(want[("windows", "x86_64")]).endswith(
        os.path.join("third_party", "llvm-mingw-20260922-ucrt-x86_64")
    )


def test_every_asset_pinned():
    """The test game's setup-pins.json (BLiNX 2's) holds every asset this
    CLI may ask for, at the tag game.toml names."""
    pins = fetch.load_pins()
    tag = fetch.mingw_tag({})
    assert pins["llvm_mingw"]["tag"] == tag
    names = {v.format(tag=tag) for v in fetch.MINGW_ASSETS.values()}
    assert names == set(pins["llvm_mingw"]["assets"]), names ^ set(pins["llvm_mingw"]["assets"])
    for a in pins["llvm_mingw"]["assets"].values():
        assert (
            len(a["sha256"]) == 64 and a["size"] > 0 and a["url"].startswith("https://github.com/")
        )
    nsis = host.g().m["toolchain"]["nsis"]
    assert pins["nsis"]["version"] == nsis and len(pins["nsis"]["sha256"]) == 64
    assert "toolkit" not in pins  # game.toml [toolkit] holds that pin


def test_lockfile_hashed():
    """Every package this CLI's uv.lock downloads is pinned by hash."""
    import tomllib

    with open(os.path.join(os.path.dirname(HERE), "uv.lock"), "rb") as f:
        lock = tomllib.load(f)
    pkgs = {}
    for p in lock["package"]:
        if "registry" not in p["source"]:
            continue  # the project itself
        files = ([p["sdist"]] if "sdist" in p else []) + p.get("wheels", [])
        assert files, p["name"]
        for f in files:
            assert f["hash"].startswith("sha256:") and len(f["hash"]) == 71, (p["name"], f)
        pkgs.setdefault(p["name"], []).append(p["version"])
    for name in ("pytest", "ruff", "numpy"):
        assert name in pkgs, name
    assert pkgs["ruff"] == ["0.16.10"], pkgs["ruff"]


def fake_urlopen(payload):
    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    return lambda req, **kw: R(payload)


def test_digest_mismatch_deletes(d, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen(b"evil bytes"))
    dest = os.path.join(d, "x.zip")
    raises(
        fetch.download, "https://example.invalid/x.zip", dest, "0" * 64, match="checksum mismatch"
    )
    assert os.listdir(d) == [], os.listdir(d)
    good = hashlib.sha256(b"evil bytes").hexdigest()
    raises(
        fetch.download, "https://example.invalid/x.zip", dest, good, 999, match="checksum mismatch"
    )
    assert os.listdir(d) == []
    fetch.download("https://example.invalid/x.zip", dest, good, len(b"evil bytes"))
    assert os.listdir(d) == ["x.zip"]


NSIS_SF = "https://sourceforge.net/projects/nsis/files/NSIS%203/3.13/nsis-3.13.zip/download"


def test_sources_sourceforge_mirrors():
    """A SourceForge /download link gets its named mirrors after it; any
    other link stands alone."""
    got = fetch.sources(NSIS_SF)
    direct = "https://downloads.sourceforge.net/project/nsis/NSIS%203/3.13/nsis-3.13.zip"
    assert got[0] == NSIS_SF
    assert got[1:] == ["%s?use_mirror=%s" % (direct, m) for m in fetch.SF_MIRRORS]
    assert "freefr" not in fetch.SF_MIRRORS
    assert fetch.sources("https://github.com/a/b/releases/download/t/x.zip") == [
        "https://github.com/a/b/releases/download/t/x.zip"
    ]


def test_download_falls_back_past_expired_mirror(d, monkeypatch):
    """The location-picked mirror's certificate has expired; the
    next named mirror serves the pinned bytes."""
    import urllib.error

    payload, tried = b"nsis zip", []

    def urlopen(req, **kw):
        tried.append(req.full_url)
        if len(tried) == 1:
            raise urllib.error.URLError("certificate verify failed: certificate has expired")
        if len(tried) == 2:
            return fake_urlopen(b"a mirror's other bytes")(req)
        return fake_urlopen(payload)(req)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    dest = os.path.join(d, "nsis-3.13.zip")
    fetch.download(NSIS_SF, dest, hashlib.sha256(payload).hexdigest(), len(payload))
    assert tried == fetch.sources(NSIS_SF)[:3]
    assert os.listdir(d) == ["nsis-3.13.zip"]


def test_download_all_sources_fail_names_each(d, monkeypatch):
    import urllib.error

    def urlopen(req, **kw):
        raise urllib.error.URLError("certificate has expired")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    dest = os.path.join(d, "nsis-3.13.zip")
    try:
        fetch.download(NSIS_SF, dest, "0" * 64)
    except CliError as e:
        msg = str(e)
    else:
        raise AssertionError("no error")
    assert "no source worked" in msg
    for src in fetch.sources(NSIS_SF):
        assert src in msg
    assert os.listdir(d) == []
    # One source: a plain error, not a traceback.
    raises(
        fetch.download,
        "https://example.invalid/x.zip",
        dest,
        "0" * 64,
        match="nsis-3.13.zip: certificate has expired; nothing was unpacked",
    )


def test_download_mid_stream_failure_cleans_and_falls_back(d, monkeypatch):
    """A connection dropped after the first chunk leaves no .part; an
    HTTPError keeps its status in the report."""
    import urllib.error

    payload, tried = b"nsis zip", []

    class Dropped(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

        def read(self, n=-1):
            if self.tell():
                raise ConnectionResetError("connection reset")
            return super().read(1)

    def urlopen(req, **kw):
        tried.append(req.full_url)
        if len(tried) == 1:
            return Dropped(b"partial")
        if len(tried) == 2:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        return fake_urlopen(payload)(req)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    dest = os.path.join(d, "nsis-3.13.zip")
    fetch.download(NSIS_SF, dest, hashlib.sha256(payload).hexdigest())
    assert len(tried) == 3 and os.listdir(d) == ["nsis-3.13.zip"]
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, **kw: (_ for _ in ()).throw(
            urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        ),
    )
    raises(fetch.download, "https://example.invalid/x.zip", dest, "0" * 64, match="HTTP Error 404")


def test_download_local_errors_stop_at_once(d, monkeypatch):
    """A disk or file error is this host's, not the mirror's: no fallback,
    no .part left, and Ctrl-C is never swallowed."""
    payload, tried = b"nsis zip", []

    def urlopen(req, **kw):
        tried.append(req.full_url)
        return fake_urlopen(payload)(req)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    def locked(src, dst):
        raise PermissionError(13, "locked by another process", dst)

    monkeypatch.setattr(fetch.os, "replace", locked)
    dest = os.path.join(d, "nsis-3.13.zip")
    good = hashlib.sha256(payload).hexdigest()
    try:
        fetch.download(NSIS_SF, dest, good)
    except PermissionError:
        pass
    else:
        raise AssertionError("no PermissionError")
    assert len(tried) == 1 and os.listdir(d) == []
    monkeypatch.undo()

    def interrupted(req, **kw):
        tried.append(req.full_url)
        raise KeyboardInterrupt

    tried.clear()
    monkeypatch.setattr(urllib.request, "urlopen", interrupted)
    try:
        fetch.download(NSIS_SF, dest, good)
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("no KeyboardInterrupt")
    assert len(tried) == 1 and os.listdir(d) == []


def test_fetch_mingw_mismatch_unpacks_nothing(d, monkeypatch):
    with fake_tree(d):
        monkeypatch.setattr(fetch, "mingw_tag", lambda env=None: "t1")
        asset = fetch.mingw_asset_name("t1")
        pins = {
            "llvm_mingw": {
                "tag": "t1",
                "assets": {
                    asset: {"url": "https://example.invalid/a", "sha256": "1" * 64, "size": 3}
                },
            }
        }
        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen(b"abc"))
        raises(fetch.fetch_mingw, pins, match="checksum mismatch")
        assert os.listdir(host.g().third_party) == []


def test_archive_member_checks(d):
    bad = [
        [("top/../../etc/x", None, False)],
        [("/abs", None, False)],
        [("C:\\x", None, False)],
        [("top/link", "../../outside", True)],
        [("top/hl", "/etc/passwd", False)],
    ]
    for m in bad:
        raises(fetch.check_archive_members, m, match="unsafe")
    fetch.check_archive_members(
        [
            ("top/bin/clang", None, False),
            ("top/bin/cc", "clang", True),
            ("top/lib/x", "../bin/clang", True),
        ]
    )
    # A good tar: strip=1, the in-tree symlink kept.
    tp = os.path.join(d, "a.tar.xz")
    with tarfile.open(tp, "w:xz") as t:
        data = b"#!/bin/sh\n"
        ti = tarfile.TarInfo("llvm-mingw-x/bin/clang")
        ti.size, ti.mode = len(data), 0o755
        t.addfile(ti, io.BytesIO(data))
        li = tarfile.TarInfo("llvm-mingw-x/bin/cc")
        li.type, li.linkname = tarfile.SYMTYPE, "clang"
        t.addfile(li)
    fetch.extract(tp, os.path.join(d, "out"))
    assert os.access(os.path.join(d, "out", "bin", "clang"), os.X_OK)
    assert os.readlink(os.path.join(d, "out", "bin", "cc")) == "clang"
    # A zip with a '..' member is refused before anything is written.
    zp = os.path.join(d, "a.zip")
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("top/ok", "1")
        z.writestr("top/../../evil", "2")
    raises(fetch.extract, zp, os.path.join(d, "zout"), match="unsafe")
    assert not os.path.exists(os.path.join(d, "zout", "ok"))


def test_venv_layout():
    assert host.venv_bin("/v", "windows") == os.path.join("/v", "Scripts")
    assert host.venv_bin("/v", "linux") == os.path.join("/v", "bin")
    assert host.venv_python("/v", "windows") == os.path.join("/v", "Scripts", "python.exe")
    assert host.venv_python("/v", "macos") == os.path.join("/v", "bin", "python")


def test_macos_target_refused():
    for h in ("linux", "windows"):
        msg = raises(build.check_build_target, "macos", h, match="needs a macOS host")
        assert "windows" in msg
    build.check_build_target("macos", "macos")
    build.check_build_target("windows", "linux")
    assert build.default_build_target("macos") == "macos"
    assert build.default_build_target("windows") == build.default_build_target("linux") == "windows"


def test_build_target_not_in_manifest(d):
    """A game whose build.targets leaves macos out is refused it on a Mac."""
    with fake_tree(d):
        host.g().m["build"]["targets"] = ["windows"]
        raises(build.check_build_target, "macos", "macos", match="build.targets")
        build.check_build_target("windows", "macos")


def test_ninja_required_on_windows(d):
    with fake_tree(d):
        venv = host.g().venv
        os.makedirs(os.path.join(venv, "Scripts"))
        open(os.path.join(venv, "Scripts", "cmake.exe"), "w", encoding="utf-8").close()
        raises(build.build_tools, False, "windows", match="Ninja is required")
        os.makedirs(os.path.join(venv, "bin"))
        open(os.path.join(venv, "bin", "cmake"), "w", encoding="utf-8").close()
        assert build.build_tools(False, "linux") == (os.path.join(venv, "bin", "cmake"), None)


def test_windows_path_warnings():
    assert doctor_mod.windows_path_warnings("C:\\b2", True) == []
    w = doctor_mod.windows_path_warnings(
        "C:\\Users\\someone\\Documents\\projects\\games\\recomp\\blinx2-recomp-checkout", False
    )
    assert len(w) == 2 and "short" in w[0] and "LongPathsEnabled" in w[1], w
    assert doctor_mod.windows_path_warnings("C:\\b2", None) == []


def test_reserved_names():
    for bad in ("CON", "nul.txt", "COM1", "LPT9.bin", "x.", "x ", "a?b"):
        assert pl.name_problem(bad), bad
    for ok in ("console", "default.xbe", "COM10", "media"):
        assert pl.name_problem(ok) is None, ok


def test_developer_dir(d, monkeypatch):
    monkeypatch.setattr(host, "CLT", d)
    e = host.build_env({"PATH": "/usr/bin"}, "macos")
    assert e["DEVELOPER_DIR"] == d
    e = host.build_env({"PATH": "/usr/bin", "DEVELOPER_DIR": "/Applications/Xcode.app"}, "macos")
    assert e["DEVELOPER_DIR"] == "/Applications/Xcode.app"
    assert "DEVELOPER_DIR" not in host.build_env({"PATH": "/usr/bin"}, "linux")
    monkeypatch.setattr(host, "CLT", os.path.join(d, "absent"))
    assert "DEVELOPER_DIR" not in host.build_env({"PATH": "/usr/bin"}, "macos")


def fake_uv_on_path(d, version, monkeypatch):
    """PATH holding only an executable named uv, whose version uv_version
    reports as given (None: no uv on PATH at all)."""
    bindir = os.path.join(d, "uvbin")
    os.makedirs(bindir, exist_ok=True)
    if version is not None:
        exe = os.path.join(bindir, "uv" + host.exe_suffix())
        write(exe, "")
        os.chmod(exe, 0o755)
    monkeypatch.setenv("PATH", bindir)
    monkeypatch.setattr(env, "uv_version", lambda uv: version)


def test_uv_hint():
    for os_name, cmd in (
        ("macos", "brew install uv"),
        ("linux", "https://astral.sh/uv/install.sh"),
        ("windows", "winget install --id=astral-sh.uv"),
    ):
        h = env.uv_hint(os_name)
        assert cmd in h and env.UV_DOCS in h, h


def test_find_uv(d, monkeypatch):
    fake_uv_on_path(d, None, monkeypatch)
    raises(env.find_uv, match="no uv on PATH; install it with: " + env.UV_HINT[host.host_os()])
    fake_uv_on_path(os.path.join(d, "old"), (0, 4, 30), monkeypatch)
    raises(env.find_uv, match="is uv 0.4.30, older than 0.5.31")
    fake_uv_on_path(os.path.join(d, "good"), (0, 12, 21), monkeypatch)
    uv, ver = env.find_uv()
    assert os.path.basename(uv).startswith("uv") and ver == (0, 12, 21), (uv, ver)


def test_sync_venv_without_uv(d, monkeypatch):
    """setup proper needs uv; the package plan's setup leaves a working
    .venv alone without one, and an empty .venv still needs uv."""
    with fake_tree(d):
        fake_uv_on_path(d, None, monkeypatch)
        raises(env.sync_venv, False, True, match="no uv on PATH")
        raises(env.sync_venv, False, False, match="no uv on PATH")
        for t in ("cmake", "ninja", "python"):
            write(os.path.join(host.venv_bin(), t + host.exe_suffix()), "")
        assert env.venv_ready()
        env.sync_venv(False, False)
        raises(env.sync_venv, False, True, match="no uv on PATH")


def test_cli_rejects_stray_args():
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            main.main(["--game", GAME, "doctor", "--bogus"])
            raise AssertionError("accepted --bogus")
        except SystemExit as e:
            assert e.code == 2
    assert "unrecognized arguments" in err.getvalue()


def test_help_outside_a_game(tmp_path):
    """`xbr --help` where no game.toml is says how to start one; bare `xbr`
    prints the same as an error, and any other command names `xbr new`."""
    for flag in ("--help", "-h"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert main.main(["--game", str(tmp_path), flag]) == 0
        assert out.getvalue().startswith("usage: xbr [--game DIR] command"), out.getvalue()
        assert "xbr new DIR [--xbe DUMP]" in out.getvalue()
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert main.main(["--game", str(tmp_path)]) == 1
    assert "xbr new DIR [--xbe DUMP]" in err.getvalue()
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert main.main(["--game", str(tmp_path), "doctor"]) == 1
    assert "start one with `xbr new DIR`" in err.getvalue()
    # Inside a game, --help is still the game's own.
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            main.main(["--game", GAME, "--prog", "blinx2", "--help"])
        except SystemExit as e:
            assert e.code == 0
    assert out.getvalue().startswith("usage: blinx2 [-h] command"), out.getvalue()


def test_manifest_error_named():
    """A broken game.toml stops every command with the key and the reason."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert main.main(["--game", HERE, "--prog", "blinx2", "doctor"]) == 1
    assert err.getvalue().startswith("blinx2: "), err.getvalue()


# ── the one-liner: native target, generation key, plan, packaging build ──


def test_native_target(monkeypatch):
    assert [main.native_target(o) for o in ("macos", "linux", "windows")] == [
        "macos",
        "steamos",
        "windows",
    ]
    seen = []
    monkeypatch.setattr(main, "cmd_package", lambda a: seen.append(a.target))
    assert main.main(["--game", GAME]) == 0
    assert seen == [main.native_target()]


def _package_args(monkeypatch):
    seen = []
    monkeypatch.setattr(
        main, "cmd_package", lambda a: seen.append((a.target, a.dump, a.replace, a.hud_pack))
    )
    return seen


def test_a_path_is_package_dump(d, monkeypatch):
    seen = _package_args(monkeypatch)
    iso = os.path.join(d, "BLiNX 2.iso")
    write(iso, "x")
    native = main.native_target()
    assert main.main(["--game", GAME, iso]) == 0
    assert main.main(["--game", GAME, iso, "--replace"]) == 0
    assert main.main(["--game", GAME, d, "--hud-pack"]) == 0
    assert seen == [
        (native, iso, False, None),
        (native, iso, True, None),
        (native, d, False, ""),
    ]


def test_a_command_wins_over_a_folder_of_its_name(d, monkeypatch):
    os.makedirs(os.path.join(d, "doctor"))
    ran = []
    monkeypatch.setattr(main, "cmd_doctor", lambda a: ran.append("doctor"))
    monkeypatch.chdir(d)
    assert main.main(["--game", GAME, "doctor"]) == 0
    assert ran == ["doctor"]


def test_a_missing_path_is_an_error_with_the_hint(d):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            main.main(["--game", GAME, os.path.join(d, "BLiNX2.iso")])
            raise AssertionError("accepted a missing path")
        except SystemExit as e:
            assert e.code == 2
    text = err.getvalue()
    assert "invalid choice" in text
    assert text.endswith("\nto import a disc image or a folder, pass a path that exists\n")


def test_replace_needs_dump(monkeypatch):
    seen = _package_args(monkeypatch)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            main.main(["--game", GAME, "package", "macos", "--replace"])
            raise AssertionError("accepted --replace alone")
        except SystemExit as e:
            assert e.code == 2
    assert "--replace goes with --dump PATH" in err.getvalue() and seen == []


def test_import_check_takes_no_replace(d):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert main.main(["--game", GAME, "import", d, "--check", "--replace"]) == 1
    assert "--check writes nothing" in err.getvalue()


def test_package_dump_refuses_a_hand_placed_dump(d, monkeypatch):
    from test_xbe import header

    with fake_tree(d) as (root, tk):
        G = manifest.current()
        src = os.path.join(d, "disc")
        os.makedirs(src)
        with open(os.path.join(src, "default.xbe"), "wb") as f:
            f.write(header("BLiNX 2", G.m["xbe"]["title_id"]))
        monkeypatch.setattr(setup, "host_blockers", lambda t, importing=False: [])
        a = A(target="macos", dump=src, replace=False, hud_pack=None, out=os.path.join(d, "o"))
        e = raises(pkg.package, a, match="already holds a dump that was put there by hand")
        assert "rerun with --replace to replace it, or run %s alone" % host.cli_name() in e
        with open(G.xbe, encoding="utf-8") as f:
            assert f.read() == "xbe"  # untouched


def test_package_plan_with_an_import(d, monkeypatch):
    class Imp:
        writes = True

        def plan_why(self):
            return "g.iso, ISO, 3.1 GB, 486 files"

    with fake_tree(d):
        monkeypatch.setattr(setup, "setup_needs", lambda t, s: [])
        monkeypatch.setattr(pipeline, "gen_plan", lambda: ([], []))
        plan = pkg.package_plan(A(target="macos"), Imp())
        assert [n for n, _ in plan] == ["import", "generate", "build", "package"]
        assert plan[0][1] == "g.iso, ISO, 3.1 GB, 486 files"
        assert plan[1] == ("generate", "checked after import")
        Imp.writes = False  # already in place: only build and package
        assert [n for n, _ in pkg.package_plan(A(target="macos"), Imp())] == ["build", "package"]


def test_command_table():
    main.register()
    funcs = {name: f.__name__ for name, _, _, f in main.COMMANDS}
    assert funcs["package"] == "cmd_package" and funcs["setup"] == "cmd_setup"
    assert funcs["doctor"] == "cmd_doctor" and funcs["build"] == "cmd_build"
    names = [name for name, _, _, _ in main.COMMANDS]
    assert names == [
        "build",
        "parse",
        "disasm",
        "funcid",
        "abi",
        "ghidra",
        "names",
        "hooks",
        "recomp",
        "analyze",
        "all",
        "setup",
        "doctor",
        "android",
        "features",
        "pins",
        "package",
        "mods",
        "clean",
        "import",
        "disc",
        "saves",
        "report",
        "fingerprint",
        "match",
        "xbsdb",
        "xdklib",
        "derive",
        "enhance",
        "extract",
        "wizard",
        "public",
        "hud-map",
    ], names


def test_help_sections():
    ap, _ = main.make_parser()
    text = ap.format_help()
    cmds, dev = text.split("\nCommands:")[1].split("Developer commands:")
    for w in ("analyze", "recomp", "blinx2 build [", "pins"):
        assert w not in cmds and w in dev, w
    assert "blinx2 package" in cmds and "blinx2 doctor" in cmds


def test_help_bench_is_a_developer_command():
    ap, _ = main.make_parser()
    text = ap.format_help()
    cmds, dev = text.split("\nCommands:")[1].split("Developer commands:")
    assert "bench" not in cmds and "blinx2 bench <command>" in dev, text
    # The player block is the one from before bench existed.
    assert cmds.strip().splitlines()[-1].strip().startswith("blinx2 setup [--dev]"), cmds


def test_help_is_the_bootstraps():
    """--help through argparse and helptext.py run alone (the bootstrap's
    no-uv path) print the same bytes."""
    import subprocess

    from xboxrecomp_cli import helptext

    ap, _ = main.make_parser("blinx2")
    alone = subprocess.run(
        [sys.executable, helptext.__file__, GAME, "blinx2"], capture_output=True, text=True
    ).stdout
    assert ap.format_help() == alone


def test_bench_help_and_dispatch():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert main.main(["--game", GAME, "bench", "--help"]) == 0
    text = out.getvalue()
    for w in (
        "integrate",
        "golden",
        "pacing",
        "doctor",
        "BENCH_HOST",
        "outer flock",
        "$BENCH_DIR/xboxrecomp",
        "blinx2 golden record",
        "cat_recomp.exe",
    ):
        assert w in text, w
    import re

    assert not re.search(r"@[A-Z_]+@", text), text  # every placeholder filled
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert main.main(["--game", GAME, "bench", "nonsense"]) == 1


def test_stage_argv_snapshot(d):
    with fake_tree(d):
        argv = json.loads(stage_argv())
        sections = ",".join(host.g().m["pipeline"]["disasm"]["extra_sections"])
    tm = "$TK/tools/ghidra_naming/merge_names.py"
    assert tm not in json.dumps(argv)  # no Ghidra export: no names stage
    assert argv == [
        [
            "tool",
            "xbe_parser",
            ["$ROOT/game_files/default.xbe", "--json", "$ROOT/game_files/default_analysis.json"],
        ],
        [
            "tool",
            "disasm",
            [
                "$ROOT/game_files/default.xbe",
                "--analysis-json",
                "$ROOT/game_files/default_analysis.json",
                "-o",
                "$ROOT/analysis/disasm",
                "--text-only",
                "--extra-sections",
                sections,
                "--seed-functions",
                "$ROOT/config/seed_functions.json",
                "-v",
            ],
        ],
        [
            "tool",
            "func_id",
            [
                "$ROOT/game_files/default.xbe",
                "--functions",
                "$ROOT/analysis/disasm/functions.json",
                "--strings",
                "$ROOT/analysis/disasm/strings.json",
                "--xrefs",
                "$ROOT/analysis/disasm/xrefs.json",
                "-o",
                "$ROOT/analysis/func_id",
                "-v",
            ],
        ],
        [
            "tool",
            "abi_analysis",
            [
                "$ROOT/game_files/default.xbe",
                "--disasm-dir",
                "$ROOT/analysis/disasm",
                "--func-id-dir",
                "$ROOT/analysis/func_id",
                "--output-dir",
                "$ROOT/analysis/abi",
                "-v",
            ],
        ],
        [
            "tool",
            "recomp",
            [
                "$ROOT/game_files/default.xbe",
                "--all",
                "--split",
                "250",
                "--gen-dir",
                "$ROOT/src/recomp/gen",
                "--exclude-manual",
                "$ROOT/src/recomp_manual.c",
                "--game-name",
                "cat",
                "--disasm-dir",
                "$ROOT/analysis/disasm",
                "--func-id-dir",
                "$ROOT/analysis/func_id",
                "--abi-dir",
                "$ROOT/analysis/abi",
                "--spin-waits",
                "$ROOT/config/spin_waits.json",
                "-o",
                "$ROOT/analysis/recomp",
            ],
        ],
    ], argv


def test_stage_argv_optional_inputs(d):
    """A game without exclude_manual, spin_waits or extra sections passes
    none of their flags (upstream's README order otherwise)."""
    with fake_tree(d):
        p = host.g().m["pipeline"]
        p["exclude_manual"] = p["spin_waits"] = ""
        p["disasm"]["extra_sections"] = []
        manifest.use(manifest.Game(host.g().root, host.g().m))
        argv = json.dumps(json.loads(stage_argv()))
    for flag in ("--exclude-manual", "--spin-waits", "--extra-sections"):
        assert flag not in argv, flag


def test_recomp_seeds_probe(d, capsys):
    """recomp gets --seeds per pipeline.seeds file, after --spin-waits, only
    when the toolkit's recomp parser defines the flag; a mention of it in a
    comment is not one. The flag is part of the key's argv."""
    with fake_tree(d) as (root, tk):
        main_py = os.path.join(tk, "tools", "recomp", "__main__.py")
        write(main_py, "# --seeds is not here yet\nparser.add_argument('--other')\n")
        before = stage_argv()
        args = pipeline.recomp_cmds()[0][2]
        assert "--seeds" not in args
        assert "toolkit has no --seeds" in capsys.readouterr().err
        pipeline.recomp_cmds()
        assert capsys.readouterr().err == ""  # once per process

        pipeline._flag_probe.clear()
        write(main_py, 'parser.add_argument(\n    "--seeds", metavar="JSON", action="append")\n')
        args = pipeline.recomp_cmds()[0][2]
        i = args.index("--seeds")
        assert args[i + 1] == host.g().seeds[0]
        assert args.index("--spin-waits") < i < args.index("-o")
        assert stage_argv() != before
        assert "$ROOT/config/seed_functions.json" in stage_argv()
    pipeline._flag_probe.clear()


def test_recomp_spin_waits_probe(d, capsys):
    """Upstream xboxrecomp's recomp has no --spin-waits: the flag is left
    out with one warning, so the commands are the toolkit's own (regen.sh's
    gen/); a comment naming the flag is not the parser's."""
    with fake_tree(d) as (root, tk):
        os.remove(os.path.join(tk, "tools", "recomp", "spin_waits_flag.py"))
        write(os.path.join(tk, "tools", "recomp", "__main__.py"), "# no --spin-waits\n")
        pipeline._flag_probe.clear()
        before = stage_argv()
        args = pipeline.recomp_cmds()[0][2]
        assert "--spin-waits" not in args
        err = capsys.readouterr().err
        assert "toolkit has no --spin-waits" in err and "config/spin_waits.json" in err
        pipeline.recomp_cmds()
        assert "--spin-waits" not in capsys.readouterr().err  # once per process

        pipeline._flag_probe.clear()
        write(os.path.join(tk, "tools", "recomp", "__main__.py"), SPIN_FLAG)
        args = pipeline.recomp_cmds()[0][2]
        assert args[args.index("--spin-waits") + 1] == host.g().spin_waits
        assert "--spin-waits" not in capsys.readouterr().err
        assert stage_argv() != before

        # A game with no spin_waits file is not warned about the flag.
        pipeline._flag_probe.clear()
        write(os.path.join(tk, "tools", "recomp", "__main__.py"), "#\n")
        p = host.g().m["pipeline"]
        p["spin_waits"] = ""
        manifest.use(manifest.Game(host.g().root, host.g().m))
        pipeline.recomp_cmds()
        assert "--spin-waits" not in capsys.readouterr().err
    pipeline._flag_probe.clear()


def test_recomp_back_edge_yield_probe(d, capsys):
    """recomp gets --back-edge-yield only when the toolkit's parser defines
    it. Neither the fork's older --no-back-edge-yield nor a comment counts,
    and a toolkit without it gets no warning (it never needed the flag)."""
    with fake_tree(d) as (root, tk):
        main_py = os.path.join(tk, "tools", "recomp", "__main__.py")
        write(
            main_py,
            "# --back-edge-yield comes later\n"
            'parser.add_argument("--no-back-edge-yield", action="store_true")\n',
        )
        pipeline._flag_probe.clear()
        before = stage_argv()
        args = pipeline.recomp_cmds()[0][2]
        assert "--back-edge-yield" not in args
        assert "back-edge" not in capsys.readouterr().err
        assert not pipeline.toolkit_has_back_edge_yield()

        pipeline._flag_probe.clear()
        write(
            main_py, SPIN_FLAG + 'parser.add_argument("--back-edge-yield", action="store_true")\n'
        )
        args = pipeline.recomp_cmds()[0][2]
        assert args.index("--spin-waits") < args.index("--back-edge-yield") < args.index("-o")
        assert stage_argv() != before
    pipeline._flag_probe.clear()


def test_recomp_trace_stores(d):
    """recomp --trace-stores passes the toolkit flag in its = form (so the
    XBE path is never read as the ranges): the given ranges, else
    [pipeline] trace_stores. A toolkit without the flag refuses; without the
    option the argv is unchanged."""
    with fake_tree(d) as (root, tk):
        main_py = os.path.join(tk, "tools", "recomp", "__main__.py")
        write(main_py, "# --trace-stores later\n")
        pipeline._flag_probe.clear()
        raises(pipeline.trace_stores_args, True, match="--trace-stores")

        pipeline._flag_probe.clear()
        write(main_py, 'parser.add_argument("--trace-stores", nargs="?")\n')
        p = host.g().m["pipeline"]
        p["trace_stores"] = "0xAE7744+12"
        manifest.use(manifest.Game(host.g().root, host.g().m))
        assert pipeline.trace_stores_args(True) == ["--trace-stores=0xAE7744+12"]
        assert pipeline.trace_stores_args("0x4B271C+4") == ["--trace-stores=0x4B271C+4"]
        assert not any("trace-stores" in x for x in pipeline.recomp_cmds()[0][2])
        args = pipeline.recomp_cmds(pipeline.trace_stores_args(True))[0][2]
        assert "--trace-stores=0xAE7744+12" in args
    pipeline._flag_probe.clear()


def test_recomp_trace_stores_option_parses(d):
    """`recomp --trace-stores [RANGES]` is an option of recomp alone."""
    with fake_tree(d):
        ap, _ = main.make_parser("xbr")
        a, extra = ap.parse_known_args(["recomp", "--trace-stores"])
        assert a.trace_stores is True and extra == []
        a, _ = ap.parse_known_args(["recomp", "--trace-stores", "0x10+4"])
        assert a.trace_stores == "0x10+4"
        a, _ = ap.parse_known_args(["recomp"])
        assert a.trace_stores is None
        a, extra = ap.parse_known_args(["abi", "--trace-stores"])
        assert extra == ["--trace-stores"]


def test_recomp_probe_before_setup(d, capsys, monkeypatch):
    """No toolkit yet: no flag, no upstream warning, and nothing cached, so
    the checkout setup then makes answers for itself."""
    with fake_tree(d) as (root, tk):
        pipeline._flag_probe.clear()
        monkeypatch.setenv("XBOXRECOMP_DIR", os.path.join(d, "no-toolkit"))
        assert not pipeline.toolkit_has_spin_waits()
        assert capsys.readouterr().err == "" and pipeline._flag_probe == {}
        monkeypatch.setenv("XBOXRECOMP_DIR", tk)
        assert pipeline.toolkit_has_spin_waits()
    pipeline._flag_probe.clear()


def test_gen_key_inputs(d):
    with fake_tree(d) as (root, tk):
        inputs = gen_inputs()
        assert inputs["$ROOT/config/seed_functions.json"] != "absent"
        assert inputs["$ROOT/config/spin_waits.json"] != "absent"
        assert inputs["$TK/tools/recomp/output/icall_targets.json"] == "absent"
        assert inputs["$ROOT/analysis/ghidra/export/functions.json"] == "absent"
        for p in inputs:
            real = p.replace("$ROOT", root).replace("$TK", tk)
            assert os.path.isfile(real) == (inputs[p] != "absent"), p


def test_gen_key_staleness(d, monkeypatch):
    with fake_tree(d):
        G = host.g()
        assert pipeline.gen_stale_reasons() == ["no key"]
        pipeline.write_gen_key()
        assert pipeline.gen_stale_reasons() == []
        cases = [
            (lambda: write(G.seeds[0], "[1]"), "config/seed_functions.json changed"),
            (lambda: write(G.xbe, "xbe2"), "the XBE changed"),
            (lambda: write(G.recomp_manual, "/* 2 */"), "src/recomp_manual.c changed"),
            (lambda: write(G.spin_waits, '{"auto": true}'), "config/spin_waits.json changed"),
            # The gitignored feedback database appearing changes inputs and argv.
            (
                lambda: write(pipeline.icall_db(), "{}"),
                "toolkit:tools/recomp/output/icall_targets.json changed",
            ),
            (lambda: os.environ.__setitem__("SPLIT", "100"), "stage commands changed"),
            (lambda: write(G.ghidra_export, "{}"), "Ghidra export appeared or went"),
        ]
        for change, why in cases:
            change()
            got = pipeline.gen_stale_reasons()
            assert why in got, (why, got)
            pipeline.write_gen_key()
            assert pipeline.gen_stale_reasons() == [], why
        # Any stage run invalidates the key; extra arguments keep it stale.
        pipeline.begin_stage("disasm", ["--foo"])
        assert pipeline.gen_stale_reasons() == ["no key"]
        pipeline.write_gen_key()
        assert pipeline.gen_stale_reasons() == ["a stage ran with extra arguments"]
        pipeline.begin_stage("disasm", [])
        pipeline.write_gen_key()
        assert pipeline.gen_stale_reasons() == []
        # Extras from hand-run stages the package regenerate does not rerun
        # (names with arguments; ghidra records none, its export is an input)
        # are cleared by that regenerate, so the next package run is a no-op.
        pipeline.begin_stage("ghidra", ["-max-cpu", "2"])
        pipeline.begin_stage("names", ["--min-len", "3"])
        pipeline.write_gen_key()
        assert pipeline.gen_stale_reasons() == ["a stage ran with extra arguments"]
        for n in ("parse", "disasm", "funcid", "abi"):
            monkeypatch.setattr(pipeline, "stage_" + n, lambda n=n: pipeline.begin_stage(n))
        monkeypatch.setattr(pipeline, "maybe_names", lambda: pipeline.begin_stage("names"))
        monkeypatch.setattr(
            pipeline,
            "stage_recomp",
            lambda: (pipeline.begin_stage("recomp"), pipeline.write_gen_key()),
        )
        pkg.run_plan_prefix(A(), [("generate", "stale")])
        monkeypatch.undo()
        assert pipeline.gen_stale_reasons() == []
        open(G.regen_marker, "w", encoding="utf-8").close()
        assert pipeline.gen_stale_reasons() == ["the last recomp did not finish"]


def test_recomp_verbose_not_hashed(d, monkeypatch):
    """recomp runs with -v (progress lines for the view), but the key's argv
    leaves it out, so the flag never stales gen/; the game name is fixed."""
    with fake_tree(d):
        G = host.g()
        write(os.path.join(G.out, "abi", "abi_functions.json"), "{}")
        ran = []
        monkeypatch.setattr(pipeline, "run_cmds", lambda cmds: ran.extend(cmds))
        pipeline.stage_recomp()
        monkeypatch.undo()
        assert ran and ran[0][2][-1] == "-v", ran
        assert json.loads(stage_argv())[-1][2][-1] != "-v"
        assert pipeline.gen_stale_reasons() == []
        assert G.m["pipeline"]["game_name"] == "cat"


def test_exclude_pin_mark(d):
    """The pin mark stays out of `git status` in a plain clone and in a
    worktree, whose exclude file is under the main repo's .git."""
    import subprocess as sp

    def git(*args, cwd):
        return sp.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    main_ = os.path.join(d, "tk")
    os.makedirs(main_)
    git("init", "-q", cwd=main_)
    write(os.path.join(main_, "f"), "x")
    git("add", "f", cwd=main_)
    git("commit", "-qm", "f", cwd=main_)
    wt = os.path.join(d, "tk-wt")
    git("worktree", "add", "-q", wt, cwd=main_)
    for tk in (wt, main_):  # the worktree first: the exclude file is shared
        write(os.path.join(tk, toolkit.PIN_MARK), "pin")
        if tk == wt:
            assert git("status", "--porcelain", cwd=tk).strip(), tk
        toolkit.exclude_pin_mark(tk)
        toolkit.exclude_pin_mark(tk)  # once only
        assert git("status", "--porcelain", cwd=tk) == "", tk
    with open(os.path.join(main_, ".git", "info", "exclude"), encoding="utf-8") as f:
        assert f.read().count(toolkit.PIN_MARK) == 1


def test_legacy_pin_mark_renamed(d):
    """A toolkit clone the game's old CLI made (.blinx2-pin) keeps counting
    as the pinned clone: the mark is renamed, not lost."""
    tk = os.path.join(d, "tk")
    write(os.path.join(tk, ".blinx2-pin"), "abc\n")
    toolkit.rename_legacy_mark(tk)
    assert not os.path.exists(os.path.join(tk, ".blinx2-pin"))
    with open(os.path.join(tk, toolkit.PIN_MARK), encoding="utf-8") as f:
        assert f.read() == "abc\n"


class A:
    def __init__(self, **kw):
        self.__dict__.update(
            dict(
                target="macos",
                no_setup=False,
                no_build=False,
                system_tools=False,
                reconfigure=False,
            )
        )
        self.__dict__.update(kw)


def test_package_plan(d, monkeypatch):
    with fake_tree(d):
        monkeypatch.setattr(setup, "setup_needs", lambda t, s=False: [])
        pipeline.write_gen_key()
        assert [n for n, _ in pkg.package_plan(A())] == ["build", "package"]
        assert (
            pkg.plan_line(pkg.package_plan(A(target="windows")))
            == "plan: build (build-pkg-win), package (windows)"
        )
        write(host.g().seeds[0], "[2]")
        plan = pkg.package_plan(A())
        assert plan[0] == ("generate", "config/seed_functions.json changed"), plan
        assert [n for n, _ in pkg.package_plan(A(no_build=True))] == ["package"]
        # A build host packages the gen/ it was sent, stale key or not.
        assert [n for n, _ in pkg.package_plan(A(stale_gen_ok=True))] == ["build", "package"]
        monkeypatch.setattr(setup, "setup_needs", lambda t, s=False: ["no llvm-mingw"])
        plan = pkg.package_plan(A(target="steamos"))
        assert plan[0] == ("setup", "no llvm-mingw") and plan[1][0] == "generate"
        assert pkg.package_plan(A(no_setup=True))[0][0] == "generate"


def test_setup_needs(d, monkeypatch):
    with fake_tree(d) as (root, tk):
        os.environ["XBOXRECOMP_PYTHON"] = sys.executable
        os.environ["LLVM_MINGW_ROOT"] = os.path.join(d, "mingw")
        path = os.environ.get("PATH", "")
        fake_uv_on_path(d, (0, 12, 21), monkeypatch)
        assert setup.setup_needs("macos") == ["no cmake", "no ninja"]
        # No uv: named only when setup would need it for the venv.
        fake_uv_on_path(os.path.join(d, "nouv"), None, monkeypatch)
        assert setup.setup_needs("macos") == ["no cmake", "no ninja", "no uv"]
        assert setup.setup_needs("macos", True) == []
        shutil.rmtree(os.path.join(tk, "tools"))
        assert setup.setup_needs("macos", True) == ["no toolkit"]
        # The windows and steamos targets need llvm-mingw as well.
        os.environ.pop("LLVM_MINGW_ROOT")
        monkeypatch.setenv("PATH", os.path.join(d, "empty"))
        assert setup.setup_needs("steamos", True) == ["no toolkit", "no llvm-mingw"]
        monkeypatch.setenv("PATH", path)


def fake_cmake(d):
    """A cmake that logs its argv and, on --build, creates the exe."""
    log = os.path.join(d, "cmake.log")
    path = os.path.join(d, "fakecmake.py")
    write(
        path,
        "import json, os, sys\n"
        "with open(%r, 'a') as f: f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "a = sys.argv[1:]\n"
        "if a[0] == '--build':\n"
        "    open(os.path.join(a[1], 'cat_recomp'), 'w').close()\n"
        "else:\n"
        "    b = a[a.index('-B') + 1]\n"
        "    os.makedirs(b, exist_ok=True)\n"
        "    open(os.path.join(b, 'CMakeCache.txt'), 'a').close()\n" % log,
    )
    return path, log


def test_packaging_build_dir(d, monkeypatch):
    with fake_tree(d) as (root, tk):
        write(os.path.join(tk, "CMakeLists.txt"), "")
        # A developer's build/ with enhancements off stays as it is.
        dev_cache = os.path.join(root, "build", "CMakeCache.txt")
        write(dev_cache, "XBOXRECOMP_ENHANCE:BOOL=OFF\n")
        script, log = fake_cmake(d)
        real_run = host.run
        calls = []
        monkeypatch.setattr(build, "build_tools", lambda s, o=None: ("CMAKE", None))

        def run(cmd, cwd=None, env=None, check=True, parser=None):
            calls.append(cmd)
            return real_run([sys.executable, script] + list(cmd[1:]), cwd=cwd, env=env)

        monkeypatch.setattr(host, "run", run)
        bdir = build.pkg_build_dir("macos")
        for _ in range(2):
            exe = build.build("macos", (), False, bdir=bdir, stock=True, stale_ok=True)
        assert exe == os.path.join(root, "build-pkg-macos", "cat_recomp")
        monkeypatch.undo()
    configures = [c for c in calls if c[1] == "-S"]
    assert len(configures) == 2, calls  # configured on every run
    for c in configures:
        assert c[c.index("-B") + 1] == bdir
        for opt in ("-DCMAKE_BUILD_TYPE=Release", "-DXBOXRECOMP_ENHANCE=ON", "-UCAT_GEN_OPT"):
            assert opt in c, (opt, c)
    dev = os.path.join(root, "build")
    assert not any(str(x) == dev or str(x).startswith(dev + os.sep) for c in calls for x in c), (
        calls
    )
    with open(dev_cache, encoding="utf-8") as f:
        assert f.read() == "XBOXRECOMP_ENHANCE:BOOL=OFF\n"


def _git(repo, *args):
    import subprocess

    subprocess.run(
        ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True,
        capture_output=True,
        env=dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1"),
    )


def test_gen_key_toolkit_trees(d):
    """The key's toolkit field follows tools/ and templates/runtime/ only: a
    runtime-only toolkit commit leaves gen/ fresh, a lifter or template
    commit (or an edit under either) stales it."""
    with fake_tree(d) as (root, tk):
        for rel in ("tools/recomp/a.py", "templates/runtime/recomp_types.h", "src/k.c"):
            write(os.path.join(tk, rel), "1\n")
        _git(tk, "init", "-q")
        _git(tk, "add", "-A")
        _git(tk, "commit", "-q", "-m", "a")
        state = toolkit.toolkit_state()
        assert "+" in state and "-dirty" not in state
        pipeline.write_gen_key()
        assert pipeline.gen_stale_reasons() == []
        write(os.path.join(tk, "src", "k.c"), "2\n")
        _git(tk, "commit", "-q", "-am", "runtime only")
        assert pipeline.gen_stale_reasons() == []
        for rel in ("tools/recomp/a.py", "templates/runtime/recomp_types.h"):
            write(os.path.join(tk, rel), "edit\n")
            assert pipeline.gen_stale_reasons() == ["toolkit changed"], rel  # uncommitted
            _git(tk, "commit", "-q", "-am", rel)
            assert pipeline.gen_stale_reasons() == ["toolkit changed"], rel
            pipeline.write_gen_key()
        write(os.path.join(tk, "templates", "runtime", "new.h"), "x\n")  # untracked
        assert pipeline.gen_stale_reasons() == ["toolkit changed"]


def test_gen_key_version_1_is_stale(d):
    with fake_tree(d):
        pipeline.write_gen_key()
        with open(host.g().gen_key, encoding="utf-8") as f:
            rec = json.load(f)
        rec["version"] = 1
        with open(host.g().gen_key, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        assert pipeline.gen_stale_reasons() == ["key format changed"]


def test_stale_gen_and_stage_extras(d):
    """A recomp run by hand with extra arguments stales gen/ for package
    (which regenerates plain) but not for build and integrate, which compare
    the extras recorded now."""
    with fake_tree(d):
        pipeline.begin_stage("recomp", ["--trace"])
        pipeline.write_gen_key()
        assert pipeline.gen_stale_reasons() == ["a stage ran with extra arguments"]
        extras = pipeline._load_json(host.g().stage_extras, {})
        assert extras == {"recomp": ["--trace"]}
        assert pipeline.gen_stale_reasons(extra=extras) == []
        pipeline.refuse_stale_gen("--stale-gen-ok")  # no raise


def test_build_refuses_stale_gen(d, monkeypatch):
    with fake_tree(d) as (root, tk):
        write(os.path.join(tk, "CMakeLists.txt"), "")
        msg = raises(build.build, "macos", match="src/recomp/gen/ is stale: no key")
        assert "analyze && " in msg and "--stale-gen-ok" in msg
        ran = []
        monkeypatch.setattr(build, "build_tools", lambda s, o=None: ("CMAKE", None))
        monkeypatch.setattr(host, "run", lambda cmd, **kw: ran.append(cmd))
        raises(build.build, "macos", (), False, None, False, False, True, match="is missing")
        assert ran  # it got as far as cmake
        a = main.make_parser()[0].parse_args(["build", "--stale-gen-ok"])
        assert a.stale_gen_ok


def test_traced_gen_is_refused_for_build(d, monkeypatch, capsys):
    """A store-traced gen/ (recomp --trace-stores) is fresh by its key, so
    build, golden and integrate would use it silently: build refuses it
    unless --allow-traced-gen, by the recorded extras or by the header the
    lift writes; golden warns."""
    with fake_tree(d) as (root, tk):
        write(os.path.join(tk, "CMakeLists.txt"), "")
        assert pipeline.traced_gen() is None
        pipeline.warn_traced_gen()
        assert "store-traced" not in capsys.readouterr().out
        pipeline.begin_stage("recomp", ["--trace-stores=0x10+4"])
        pipeline.write_gen_key()
        assert pipeline.traced_gen() == "recomp ran with --trace-stores"
        msg = raises(lambda: build.build("macos", stale_ok=True), match="store-traced debug lift")
        assert "--allow-traced-gen" in msg
        pipeline.warn_traced_gen()
        assert "store-traced" in capsys.readouterr().out
        ran = []
        monkeypatch.setattr(build, "build_tools", lambda s, o=None: ("CMAKE", None))
        monkeypatch.setattr(host, "run", lambda cmd, **kw: ran.append(cmd))
        raises(lambda: build.build("macos", stale_ok=True, traced_ok=True), match="is missing")
        assert ran  # past the refusal, as far as cmake
        # A gen/ copied in without its extras: the header gives it away.
        pipeline.reset_stage_extras()
        write(os.path.join(host.g().gen, "recomp_store_trace.h"), "/* traced */\n")
        assert "recomp_store_trace.h is there" in pipeline.traced_gen()
        a = main.make_parser()[0].parse_args(["build", "--allow-traced-gen"])
        assert a.allow_traced_gen


def test_trace_stores_functions_alone_is_a_stock_gen(d):
    """--trace-stores-functions without --trace-stores lifts a stock gen/
    (the toolkit only warns), so build must not call it traced; the option
    itself counts in either spelling."""
    with fake_tree(d) as (root, tk):
        write(os.path.join(tk, "CMakeLists.txt"), "")
        pipeline.begin_stage("recomp", ["--trace-stores-functions", "f.json"])
        pipeline.write_gen_key()
        assert pipeline.traced_gen() is None
        pipeline.begin_stage("recomp", ["--trace-stores", "0x10+4"])
        pipeline.write_gen_key()
        assert pipeline.traced_gen() == "recomp ran with --trace-stores"


def test_stock_refusal_text():
    msg = pkg.stock_refusal(
        "macos",
        os.path.join(host.g().root, "build-pkg-macos"),
        ["XBOXRECOMP_ENHANCE=OFF (want ON)"],
    )
    assert msg.startswith("build-pkg-macos is not a stock build: XBOXRECOMP_ENHANCE=OFF (want ON)")
    assert "package macos --reconfigure" in msg and "delete build-pkg-macos/" in msg


def test_toolkit_features(d):
    """doctor names what the toolkit has of the fork's parts, by the file
    or parser line that brings each: upstream xboxrecomp has none of them."""
    with fake_tree(d) as (root, tk):
        os.remove(os.path.join(tk, "tools", "recomp", "spin_waits_flag.py"))
        assert toolkit.features(tk) == dict.fromkeys(
            ("env_table", "enhance", "d3d11", "metal", "spin_waits"), False
        )
        assert doctor_mod.features_line(toolkit.features(tk)) == (
            "the base toolkit only; no env table, enhancements, D3D11, Metal, spin waits"
        )
        write(os.path.join(tk, "tools", "recomp", "__main__.py"), SPIN_FLAG)
        write(os.path.join(tk, "src", "d3d", "nv2a_pb_metal.m"), "")
        assert doctor_mod.features_line(toolkit.features(tk)) == (
            "Metal, spin waits; no env table, enhancements, D3D11"
        )
        for rel in (
            "src/platform/recomp_env.h",
            "src/enhance/CMakeLists.txt",
            "src/d3d/nv2a_pb_d3d11.c",
        ):
            write(os.path.join(tk, *rel.split("/")), "")
        assert all(toolkit.features(tk).values())
        assert doctor_mod.features_line(toolkit.features(tk)) == (
            "env table, enhancements, D3D11, Metal, spin waits"
        )
        lines = doctor_mod.doctor_report()[0]
        assert "features:   env table, enhancements, D3D11, Metal, spin waits" in lines
        out = json.loads(doctor_mod.report_json(*doctor_mod.doctor_report()))
        assert out["toolkit_features"] == toolkit.features(tk)


def test_doctor_cli_row(d):
    """doctor's cli: row says whether the running CLI is the game's pin."""
    import pytest

    from xboxrecomp_cli import cli_dir

    with fake_tree(d):
        here = cli_dir.cli_dir()
        head = host.git_head(here)
        if not head:
            pytest.skip("the CLI is not a git checkout here")
        host.g().m["cli"]["commit"] = head
        assert cli_dir.doctor_line().endswith("@ %s (pinned)" % head[:12])
        host.g().m["cli"]["commit"] = "0" * 40
        assert cli_dir.doctor_line().endswith("(not the pin 000000000000)")


def test_refusal_prints_its_code(monkeypatch):
    """A Refusal's code follows its message on its own line, for a front
    end to tell the refusals apart without reading their text."""

    def refuse(a):
        raise host.Refusal("--patch-from X (v1): another target; make the full bundle", "target")

    real = main.make_parser

    def parser(prog=None):
        ap, sub = real(prog)
        sub.choices["doctor"].set_defaults(func=refuse)
        return ap, sub

    monkeypatch.setattr(main, "make_parser", parser)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rc = main.main(["--game", GAME, "--prog", "g", "doctor"])
    assert rc == 1
    assert err.getvalue().splitlines()[-2:] == [
        "g: --patch-from X (v1): another target; make the full bundle",
        "g: refused: target",
    ], err.getvalue()


def test_doctor_warns_of_a_tree_with_enhance_off(d):
    """A tree configured before the game turned the enhancements layer on
    keeps its cached OFF (build configures a tree once): doctor says so and
    how to turn it on."""
    from xboxrecomp_cli import doctor as doctor_mod

    with fake_tree(d):
        G = host.g()
        G.m["build"]["targets"] = ["windows", "macos"]
        G.m["build"]["stock_cmake"] = ["-DXBOXRECOMP_ENHANCE=ON"]
        win, mac = G.build_dir("windows"), G.build_dir("macos")
        write(os.path.join(win, "CMakeCache.txt"), "XBOXRECOMP_ENHANCE:BOOL=OFF\n")
        write(os.path.join(mac, "CMakeCache.txt"), "XBOXRECOMP_ENHANCE:BOOL=ON\n")
        (w,) = doctor_mod.enhance_off_warnings(G, "xbr")
        assert w.startswith(G.rel(win) + " caches XBOXRECOMP_ENHANCE=OFF")
        assert w.endswith("xbr build windows -- -DXBOXRECOMP_ENHANCE=ON")
        # A game whose stock build leaves the layer off is not warned.
        G.m["build"]["stock_cmake"] = []
        assert doctor_mod.enhance_off_warnings(G, "xbr") == []
