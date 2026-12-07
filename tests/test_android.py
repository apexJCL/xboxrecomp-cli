"""The Android target (the Android port spec): the pins, the SDK checks,
SDL3's configure line, the DSP's cargo environment, the manifest's
[android] table, the debug keystore's place, the launcher icon and the adb
commands (a fake runner: nothing here touches a device)."""

import json
import os
import subprocess
import sys
import time
import types

import pytest
from test_manifest import MINIMAL

from xboxrecomp_cli import manifest
from xboxrecomp_cli.android import adb, dsp, keystore, sdk, sdl3
from xboxrecomp_cli.android import build as android_build
from xboxrecomp_cli.host import CliError
from xboxrecomp_cli.package import icon

PINS = sdk.load_pins()


def test_pins_shape():
    for k in ("cmdline_tools", "ndk", "platform", "build_tools", "platform_tools"):
        assert k in PINS
    assert PINS["dsp56300_src"]["url"].startswith("https://")
    assert len(PINS["dsp56300_src"]["sha256"]) == 64
    for kind in ("cmdline_tools", "jdk", "rustup"):
        assert set(PINS[kind]["hosts"]) == set(sdk.HOSTS)
        for pin in PINS[kind]["hosts"].values():
            assert pin["url"].startswith("https://")
            assert len(pin["sha256"]) == 64 and pin["size"] > 0
    assert set(PINS["ndk_host_tag"]) == set(sdk.HOSTS)
    assert PINS["abi"] == "arm64-v8a"
    assert PINS["min_sdk"] == 30 and PINS["target_sdk"] == 33
    assert PINS["rust"]["target"] == "aarch64-linux-android"
    assert sdk.platform_name(PINS) == "android-35"


def test_paths_and_revisions(tmp_path):
    root = str(tmp_path)
    ndk = sdk.ndk_dir(root, PINS)
    assert ndk == os.path.join(root, "ndk", PINS["ndk"]["package"].split(";")[1])
    assert sdk.ndk_toolchain(root, PINS).endswith(
        os.path.join("build", "cmake", "android.toolchain.cmake")
    )
    clang = sdk.ndk_clang(root, PINS, "linux-x86_64")
    assert clang == os.path.join(
        ndk, "toolchains", "llvm", "prebuilt", "linux-x86_64", "bin", "clang"
    )
    assert sdk.clang_target(PINS) == "--target=aarch64-linux-android30"
    assert sorted(sdk.missing_packages(root, PINS)) == sorted(
        p["package"] for p in sdk.sdk_packages(PINS)
    )
    os.makedirs(ndk)
    with open(os.path.join(ndk, "source.properties"), "w", encoding="utf-8") as f:
        f.write("Pkg.Desc = Android NDK\nPkg.Revision = %s\n" % PINS["ndk"]["revision"])
    assert PINS["ndk"]["package"] not in sdk.missing_packages(root, PINS)
    assert sdk.revision_ok("2.0.0", "2") and not sdk.revision_ok("3", "2")
    assert not sdk.revision_ok(None, "2")


def test_sdk_root_order(tmp_path):
    assert sdk.sdk_root({"ANDROID_HOME": "/a"}) == os.path.abspath("/a")
    assert sdk.sdk_root({"ANDROID_SDK_ROOT": "/b", "ANDROID_HOME": "/a"}) == os.path.abspath("/b")
    assert sdk.sdk_root({}, "macos").endswith(os.path.join("Library", "Android", "sdk"))
    assert sdk.sdk_root({}, "linux").endswith(os.path.join("Android", "Sdk"))
    assert sdk.default_root("windows", {"LOCALAPPDATA": "L"}) == os.path.join("L", "Android", "Sdk")


def test_licence_never_answered_without_the_flag(tmp_path):
    ran = []
    with pytest.raises(CliError, match="not accepted yet: read it at\n  https://developer"):
        sdk.install_packages(str(tmp_path), PINS, False, {}, run=lambda *a: ran.append(a))
    assert ran == []


def test_only_the_pinned_licence_is_kept(tmp_path):
    def run(cmd, env, accept):
        lic = tmp_path / "licenses"
        lic.mkdir(exist_ok=True)
        (lic / PINS["license"]).write_text("x")
        (lic / "android-sdk-preview-license").write_text("x")

    with pytest.raises(CliError, match="android-sdk-preview-license"):
        sdk.install_packages(str(tmp_path), PINS, True, {}, run=run)
    assert sdk.licenses(str(tmp_path)) == {PINS["license"]}


def test_java_home_picks_a_jdk_in_range():
    def run(cmd, **kw):
        v = "11.0.2" if "old" in cmd[0] else "21.0.1"
        return types.SimpleNamespace(stdout="", stderr='openjdk version "%s"' % v)

    home, major = sdk.java_home(
        PINS,
        {"JAVA_HOME": "/old"},
        which=lambda n: None,
        run=run,
        isfile=lambda p: True,
    )
    assert major == 21 and home != "/old"


@pytest.mark.skipif(sys.platform == "win32", reason="the stub is a macOS path")
def test_java_home_never_takes_the_macos_stub():
    """/usr/bin/java on macOS is a stub: its JDK comes from java_home, and
    /usr itself is never taken as JAVA_HOME."""

    def run(cmd, **kw):
        if cmd[0] == sdk.MACOS_JAVA_HOME:
            return types.SimpleNamespace(stdout="/jdk/Home\n", stderr="", returncode=0)
        return types.SimpleNamespace(stdout="", stderr='openjdk version "27.0.1"')

    home, major = sdk.java_home(
        PINS, {}, which=lambda n: sdk.MACOS_JAVA_STUB, run=run, isfile=lambda p: True
    )
    assert home == "/jdk/Home" and major == 27

    def no_jdk(cmd, **kw):
        if cmd[0] == sdk.MACOS_JAVA_HOME:
            return types.SimpleNamespace(stdout="", stderr="none", returncode=1)
        return types.SimpleNamespace(stdout="", stderr='openjdk version "27.0.1"')

    home, _ = sdk.java_home(
        PINS, {}, which=lambda n: sdk.MACOS_JAVA_STUB, run=no_jdk, isfile=lambda p: True
    )
    assert home != "/usr"


def test_sdl3_configure_line(tmp_path):
    cmd = sdl3.configure_cmd("cmake", "src", "b", "pre", "/sdk", PINS, "/jdk")
    assert "-DSDL_SHARED=ON" in cmd and "-DSDL_STATIC=OFF" in cmd
    assert "-DSDL_ANDROID_JAR=ON" in cmd and "-DANDROID_ABI=arm64-v8a" in cmd
    assert "-DANDROID_PLATFORM=android-30" in cmd
    assert sdl3.java_env("/jdk", {})["JDK_JAVAC_OPTIONS"] == "--release 17"
    assert not sdl3.installed({"version": "3.4.18", "sha256": "ab"}, PINS, root=str(tmp_path))


def test_sdl3_uses_the_chosen_jdk_tools():
    cmd = sdl3.configure_cmd("cmake", "src", "b", "pre", "/sdk", PINS, "/jdk")
    want = {
        "Java_JAVA_EXECUTABLE": "java",
        "Java_JAVAC_EXECUTABLE": "javac",
        "Java_JAR_EXECUTABLE": "jar",
    }
    for var, tool in want.items():
        path = sdk.to_cmake_path(os.path.join("/jdk", "bin", tool + sdl3.host.exe_suffix()))
        assert "-D%s=%s" % (var, path) in cmd
    assert "-DJava_ROOT=/jdk" in cmd
    assert not any("/usr/bin" in a for a in cmd)


def test_sdl3_stale_build_dir_is_cleared(tmp_path, monkeypatch):
    """A build dir left by an earlier run (its CMakeCache naming the
    /usr/bin stubs) is removed before configure."""
    root = tmp_path / "game"
    tp = root / "third_party"
    stale = tp / "sdl3-android-build" / "build"
    stale.mkdir(parents=True)
    (stale / "CMakeCache.txt").write_text("Java_JAVA_EXECUTABLE:FILEPATH=/usr/bin/java\n")
    seen = []

    class G:
        pass

    g = G()
    g.root, g.third_party, g.venv = str(root), str(tp), str(tmp_path / "venv")
    monkeypatch.setattr(sdl3.host, "g", lambda: g)
    monkeypatch.setattr(sdl3, "_tool", lambda n: n)
    monkeypatch.setattr(sdl3.fetch, "download", lambda *a, **k: None)
    monkeypatch.setattr(sdl3.fetch, "extract", lambda *a, **k: None)

    def run(cmd, env=None):
        if "-S" in cmd:
            seen.append(os.path.isfile(str(stale / "CMakeCache.txt")))
            seen.append(cmd)
            raise sdl3.CliError("stop")

    monkeypatch.setattr(sdl3.host, "run", run)
    pin = {"version": "3.4.18", "sha256": "ab", "url": "u"}
    with pytest.raises(sdl3.CliError):
        sdl3.setup_sdl3(PINS, {"sdl3": pin}, "/sdk", "/jdk", env={})
    assert seen[0] is False
    assert (
        "-DJava_JAVAC_EXECUTABLE=%s"
        % sdk.to_cmake_path(os.path.join("/jdk", "bin", "javac" + sdl3.host.exe_suffix()))
        in seen[1]
    )


@pytest.mark.parametrize("key", sdk.HOSTS)
def test_cargo_env_names_the_ndk_clang(key):
    e = dsp.cargo_env("/sdk", PINS, {}, key)
    clang = sdk.ndk_clang("/sdk", PINS, key)
    tag = PINS["ndk_host_tag"][key]
    assert tag in clang and os.path.basename(clang).startswith("clang")
    assert clang.endswith(".exe") == (key.startswith("windows"))
    assert e["CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER"] == clang
    assert e["CARGO_TARGET_AARCH64_LINUX_ANDROID_RUSTFLAGS"] == (
        "-C link-arg=--target=aarch64-linux-android30"
    )
    assert e["CC_aarch64_linux_android"] == clang
    assert e["CFLAGS_aarch64_linux_android"] == "--target=aarch64-linux-android30"
    assert os.path.basename(e["AR_aarch64_linux_android"]).startswith("llvm-ar")
    tc = PINS["rust"]["toolchain"]
    if key == "windows-x86_64":
        assert e["RUSTUP_TOOLCHAIN"] == tc + "-x86_64-pc-windows-gnu"
    else:
        assert e["RUSTUP_TOOLCHAIN"] == tc
    cmd = dsp.cargo_build_cmd("cargo", PINS)
    assert cmd[:3] == ["cargo", "rustc", "--lib"]
    assert "--locked" in cmd and PINS["dsp56300_src"]["crate"] in cmd


def test_native_libs_parse():
    text = "note: Link against ...\nnote: native-static-libs: -ldl -llog -lc -lm\n"
    assert dsp.native_libs(text) == "-ldl -llog -lc -lm"
    assert dsp.native_libs("nothing") == ""


def test_build_args_dsp_off_without_an_archive():
    inputs = {
        "pins": PINS,
        "sdk": "/sdk",
        "java_home": "/jdk",
        "sdl3": "/g/external/sdl3-android/arm64-v8a",
        "keystore": "/k/debug.keystore",
        "dsp_archive": None,
        "dsp_sha256": None,
    }
    game = {"package": "com.example.x", "label": "X"}
    a = android_build.cmake_args(inputs, game)
    assert "-DANDROID_STL=none" in a and "-DXBOXRECOMP_APU_DSP=OFF" in a
    assert "-DXBOXRECOMP_ANDROID_PACKAGE=com.example.x" in a
    inputs.update(dsp_archive="/a.tar.gz", dsp_sha256="cd" * 32)
    a = android_build.cmake_args(inputs, game)
    assert "-DXBOXRECOMP_DSP56300_SHA256=" + "cd" * 32 in a
    assert "-DXBOXRECOMP_APU_DSP=OFF" not in a
    assert android_build.apk_path("/b", "X") == os.path.join("/b", "X.apk")


def test_manifest_android_defaults():
    m = manifest.parse_text(MINIMAL)
    assert m["android"] == {"package": "com.example.some_game", "label": "some-game"}
    assert m["build"]["android_dir"] == "build-android"
    m = manifest.parse_text(
        MINIMAL.replace(
            'exe = "some_recomp"', 'exe = "some_recomp"\ntargets = ["windows", "android"]'
        )
    )
    assert m["build"]["targets"] == ["windows", "android"]


@pytest.mark.parametrize("pkg", ["nodots", "com.1bad", "com..x", "com.example.x-y"])
def test_manifest_android_package_checked(pkg):
    with pytest.raises(manifest.ManifestError, match="android.package"):
        manifest.parse_text(MINIMAL + '[android]\npackage = "%s"\n' % pkg)


def test_keystore_outside_the_tree(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    with pytest.raises(CliError, match="inside"):
        keystore.ensure("/jdk", str(game), env={"ANDROID_USER_HOME": str(game / ".android")})
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        open(cmd[cmd.index("-keystore") + 1], "wb").close()
        return subprocess.CompletedProcess(cmd, 0, "", "")

    home = tmp_path / "home"
    p = keystore.ensure("/jdk", str(game), env={"ANDROID_USER_HOME": str(home)}, run=run)
    assert p == str(home / "debug.keystore") and len(calls) == 1
    assert calls[0][0] == os.path.join("/jdk", "bin", sdk.exe("keytool"))
    assert "androiddebugkey" in calls[0]
    # Kept on the next run.
    keystore.ensure("/jdk", str(game), env={"ANDROID_USER_HOME": str(home)}, run=run)
    assert len(calls) == 1


def test_android_icons(tmp_path):
    files = icon.android_icon_files(icon.generic_icon(64))
    assert set(files) == set(icon.android_outputs())
    import struct

    def side(png):
        return struct.unpack(">I", png[16:20])[0]

    for d, s in icon.ANDROID_DENSITIES:
        assert side(files["mipmap-%s/ic_launcher.png" % d]) == s
        assert side(files["mipmap-%s/ic_launcher_foreground.png" % d]) == round(s * 108 / 48)
    root = tmp_path / "game"
    root.mkdir()
    with pytest.raises(ValueError):
        icon.make_android_icons("none.xbe", str(root / "res"), str(root))
    out = root / "build-android-icon"
    desc, rebuilt = icon.make_android_icons(str(root / "none.xbe"), str(out), str(root))
    assert rebuilt and desc.startswith("generic")
    assert not icon.make_android_icons(str(root / "none.xbe"), str(out), str(root))[1]


# ---- adb, over a fake runner ------------------------------------------------------


class Fake:
    def __init__(self, devices="List of devices attached\nR5C device\n", replies=None):
        self.devices = devices
        self.replies = replies or {}
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        out = self.devices if cmd[1:2] == ["devices"] else ""
        for k, v in self.replies.items():
            if k in " ".join(cmd):
                out = v
        return subprocess.CompletedProcess(cmd, 0, out, "")


def test_serial_pick():
    assert adb.devices("List\nA device\nB offline\nC unauthorized\n") == ["A"]
    assert adb.pick_serial(["A"], None) == "A"
    with pytest.raises(CliError, match="2 devices"):
        adb.pick_serial(["A", "B"], None)
    with pytest.raises(CliError, match="not attached"):
        adb.pick_serial(["A"], "Z")
    with pytest.raises(CliError, match="no Android device"):
        adb.pick_serial([], None)


def test_start_cmd_quotes_the_env_extra():
    line = adb.start_cmd("com.example.x", "RECOMP_INPUT_SCRIPT=@attract\nA=b c")
    assert line.startswith("am start -S -n com.example.x/org.xboxrecomp.host.XbrActivity")
    assert "--es xbr.env 'RECOMP_INPUT_SCRIPT=@attract\nA=b c'" in line
    assert "-S" not in adb.start_cmd("p.q", "", restart=False)
    with pytest.raises(CliError):
        adb.env_lines(["novalue"])
    assert adb.env_lines(["A=1"], "@x", "S") == "A=1\nS=@x"


DUMPSYS = """Packages:
  Package [com.example.x] (1234abc):
    userId=10339
    flags=[ HAS_CODE ALLOW_CLEAR_USER_DATA %s]
    privateFlags=[ PRIVATE_FLAG_ACTIVITIES_RESIZE_MODE_RESIZEABLE ]
"""


def test_debuggable_reads_the_package_flags():
    assert adb.debuggable(DUMPSYS % "DEBUGGABLE ") is True
    assert adb.debuggable(DUMPSYS % "") is False
    assert adb.debuggable("Unable to find package: com.example.x\n") is None
    assert adb.debuggable(None) is None


def _run_args(**kw):
    a = dict(env=["RECOMP_MENU=0"], script=None, no_restart=False, seconds=0)
    a.update(kw)
    return types.SimpleNamespace(**a)


RUN_GAME = types.SimpleNamespace(
    m={"android": {"package": "com.example.x"}, "input": {"script_env": "RECOMP_INPUT_SCRIPT"}}
)


def test_run_warns_when_a_release_build_drops_the_env(capsys):
    f = Fake(replies={"dumpsys package": DUMPSYS % ""})
    adb.cmd_run(adb.Device(run=f, adb="adb", env={}), RUN_GAME, _run_args())
    assert "release build: it ignores --env" in capsys.readouterr().out
    assert any("am start" in " ".join(c) for c in f.calls)


def test_run_quiet_on_a_debuggable_build_or_without_env(capsys):
    f = Fake(replies={"dumpsys package": DUMPSYS % "DEBUGGABLE "})
    adb.cmd_run(adb.Device(run=f, adb="adb", env={}), RUN_GAME, _run_args())
    assert "release build" not in capsys.readouterr().out
    f = Fake(replies={"dumpsys package": DUMPSYS % ""})
    adb.cmd_run(adb.Device(run=f, adb="adb", env={}), RUN_GAME, _run_args(env=[]))
    assert "release build" not in capsys.readouterr().out
    assert not any("dumpsys" in " ".join(c) for c in f.calls)


def test_build_refuses_debuggable_off_android():
    from xboxrecomp_cli import main

    a = types.SimpleNamespace(target="windows", debuggable=True, extra=[])
    with pytest.raises(CliError, match="--debuggable goes with build android"):
        main.cmd_build(a)


def test_debuggable_args_both_ways():
    assert android_build.debuggable_args(False) == ["-DXBOXRECOMP_ANDROID_DEBUGGABLE=OFF"]
    assert android_build.debuggable_args(True) == ["-DXBOXRECOMP_ANDROID_DEBUGGABLE=ON"]


def test_device_commands_carry_the_serial():
    f = Fake()
    d = adb.Device(run=f, adb="adb", env={})
    assert d.serial == "R5C"
    d.shell("am force-stop com.example.x")
    assert f.calls[-1] == ["adb", "-s", "R5C", "shell", "am force-stop com.example.x"]


def _push_setup(tmp_path):
    src = tmp_path / "game_files"
    src.mkdir()
    (src / "default.xbe").write_bytes(b"x" * 10)
    (src / "media").mkdir()
    (src / "media" / "a.bin").write_bytes(b"y" * 3)
    g = types.SimpleNamespace(m={"android": {"package": "com.example.x"}, "data": {}})
    a = types.SimpleNamespace(source=str(src), force=False)
    return src, g, a


def _manifest(src):
    return json.dumps({"schema": 1, "files": adb.local_manifest(str(src))})


FILES = "/sdcard/Android/data/com.example.x/files"
SIZES = "10 ./default.xbe\n3 ./media/a.bin\n"


def _pushes(f):
    return [c for c in f.calls if c[3:4] == ["push"]]


def test_push_files_skips_when_the_manifest_matches(tmp_path):
    src, g, a = _push_setup(tmp_path)
    f = Fake(replies={"stat -c": SIZES, "cat ": _manifest(src)})
    adb.cmd_push_files(adb.Device(run=f, adb="adb", env={}), g, a)
    assert _pushes(f) == []


def test_push_files_without_a_manifest_pushes_the_folder(tmp_path):
    src, g, a = _push_setup(tmp_path)
    f = Fake(replies={"stat -c": SIZES, "cat ": "cat: no such file"})
    adb.cmd_push_files(adb.Device(run=f, adb="adb", env={}), g, a)
    folder, manifest = _pushes(f)
    assert folder[4:] == [str(src) + os.sep + ".", FILES + "/game_files/"]
    assert manifest[4].endswith(adb.MANIFEST) and manifest[5] == FILES + "/" + adb.MANIFEST


def test_push_files_same_size_different_content(tmp_path):
    src, g, a = _push_setup(tmp_path)
    old = _manifest(src)
    (src / "media" / "a.bin").write_bytes(b"z" * 3)
    f = Fake(replies={"stat -c": SIZES, "cat ": old})
    adb.cmd_push_files(adb.Device(run=f, adb="adb", env={}), g, a)
    one, manifest = _pushes(f)
    assert one[4:] == [os.path.join(str(src), "media", "a.bin"), FILES + "/game_files/media/a.bin"]
    assert manifest[5].endswith(adb.MANIFEST)


def test_push_files_a_missing_file_alone(tmp_path):
    src, g, a = _push_setup(tmp_path)
    f = Fake(replies={"stat -c": "10 ./default.xbe\n", "cat ": _manifest(src)})
    adb.cmd_push_files(adb.Device(run=f, adb="adb", env={}), g, a)
    assert f.calls[-3][3:] == ["shell", "mkdir -p %s/game_files/media" % FILES]
    assert _pushes(f)[0][4:] == [
        os.path.join(str(src), "media", "a.bin"),
        FILES + "/game_files/media/a.bin",
    ]
    assert adb.read_manifest("{") is None and adb.read_manifest('{"files": 3}') is None


def test_nothing_uninstalls():
    src = open(adb.__file__, encoding="utf-8").read()
    assert '"uninstall"' not in src and "pm clear" not in src


# ---- every desktop host (android-build-anywhere D1-D3, D5, D7) ----------------------


@pytest.mark.parametrize(
    "os_name,machine,key",
    [
        ("macos", "arm64", "macos-arm64"),
        ("windows", "AMD64", "windows-x86_64"),
        ("linux", "x86_64", "linux-x86_64"),
    ],
)
def test_host_key(os_name, machine, key):
    assert sdk.host_key(os_name, machine) == key
    assert sdk.host_pin(PINS, "cmdline_tools", key)["url"].endswith(".zip")


@pytest.mark.parametrize(
    "os_name,machine", [("macos", "x86_64"), ("windows", "ARM64"), ("linux", "aarch64")]
)
def test_unpinned_hosts_refused(os_name, machine):
    with pytest.raises(CliError, match="pinned for macOS on Apple silicon"):
        sdk.host_key(os_name, machine)


def test_cmdline_tools_url_per_host():
    names = {k: os.path.basename(sdk.host_pin(PINS, "cmdline_tools", k)["url"]) for k in sdk.HOSTS}
    assert names["macos-arm64"].startswith("commandlinetools-mac_arm64-")
    assert names["windows-x86_64"].startswith("commandlinetools-win-")
    assert names["linux-x86_64"].startswith("commandlinetools-linux-")
    assert len({n.split("-")[2] for n in names.values()}) == 1  # one build everywhere
    jdk = sdk.host_pin(PINS, "jdk", "windows-x86_64")
    assert jdk["url"].endswith(".zip") and jdk["home"] == ""
    assert sdk.host_pin(PINS, "jdk", "macos-arm64")["home"] == "Contents/Home"
    assert sdk.host_pin(PINS, "rustup", "windows-x86_64")["triple"] == "x86_64-pc-windows-gnu"


def test_windows_tool_names(tmp_path):
    root = str(tmp_path)
    assert sdk.adb_path(root, "windows").endswith(os.path.join("platform-tools", "adb.exe"))
    assert sdk.adb_path(root, "linux").endswith(os.path.join("platform-tools", "adb"))
    assert sdk.sdkmanager_path(root, PINS, "windows").endswith("sdkmanager.bat")
    assert sdk.sdkmanager_path(root, PINS, "macos").endswith(os.path.join("bin", "sdkmanager"))
    assert sdk.sdkmanager_cmd(root, PINS, ["x"], "windows")[0].endswith("sdkmanager.bat")


def test_windows_paths_for_cmake_and_bat():
    assert sdk.to_cmake_path(r"D:\xbr\a b\sdk") == "D:/xbr/a b/sdk"
    sdk.check_root(r"D:\xbr\a b (x)\sdk", "windows")
    with pytest.raises(CliError, match="sdkmanager.bat"):
        sdk.check_root(r"D:\Tom & Jerry\sdk", "windows")
    sdk.check_root("/tmp/Tom & Jerry", "macos")
    inputs = {
        "pins": PINS,
        "sdk": r"D:\r\tools\android-sdk",
        "java_home": r"D:\r\jdk",
        "sdl3": r"D:\r\src\external\sdl3-android\arm64-v8a",
        "keystore": r"D:\h\.android\debug.keystore",
        "dsp_archive": r"D:\r\src\third_party\dsp.tar.gz",
        "dsp_sha256": "ab" * 32,
    }
    args = android_build.cmake_args(inputs, {"package": "com.example.x", "label": "X"})
    assert not any("\\" in a for a in args)
    assert "-DXBOXRECOMP_ANDROID_SDK=D:/r/tools/android-sdk" in args


def test_java_home_order_and_pinned_jdk(tmp_path):
    """JAVA_HOME, then PATH's, then (macOS) Homebrew's, then the pinned JDK
    in the SDK root; Windows names java.exe."""
    root = str(tmp_path)
    pinned = sdk.pinned_jdk_home(root, PINS, "windows-x86_64")
    assert pinned == os.path.join(root, ".xbr", "jdk-" + PINS["jdk"]["version"])
    seen = []

    def run(cmd, **kw):
        seen.append(cmd[0])
        v = "21.0.13" if cmd[0].startswith(pinned) else "11.0.1"
        return types.SimpleNamespace(stdout="", stderr='openjdk version "%s"' % v)

    home, major = sdk.java_home(
        PINS,
        {"JAVA_HOME": "/old"},
        which=lambda n: None,
        run=run,
        isfile=lambda p: p.endswith(".exe"),
        root=root,
        os_name="windows",
    )
    assert home == pinned and major == 21
    assert seen[0] == os.path.join("/old", "bin", "java.exe")
    # Homebrew's fallback is a macOS path: never tried on another host.
    assert not any("homebrew" in s for s in seen)
    with pytest.raises(CliError, match="setup --android' fetches"):
        sdk.java_home(
            PINS,
            {},
            which=lambda n: None,
            run=run,
            isfile=lambda p: False,
            root=root,
            os_name="linux",
        )


def test_ensure_java_fetches_only_when_none(tmp_path, monkeypatch):
    got = []
    monkeypatch.setattr(sdk, "install_jdk", lambda root, pins, key=None: got.append(root))
    calls = iter([CliError("none"), ("/jdk", 21)])

    def jh(pins, env=None, root=None):
        r = next(calls)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(sdk, "java_home", jh)
    assert sdk.ensure_java(str(tmp_path), PINS) == ("/jdk", 21)
    assert got == [str(tmp_path)]


def test_rustup_found_in_cargo_home_and_init_cmd(tmp_path):
    home = tmp_path / "cargo"
    (home / "bin").mkdir(parents=True)
    exe = home / "bin" / sdk.exe("rustup")
    exe.write_text("")
    assert dsp.find_rustup({"CARGO_HOME": str(home)}) == str(exe)
    cmd = dsp.rustup_init_cmd("rustup-init.exe", "x86_64-pc-windows-gnu")
    assert cmd[cmd.index("--default-host") + 1] == "x86_64-pc-windows-gnu"
    assert "--no-modify-path" in cmd and "-y" in cmd
    assert cmd[cmd.index("--default-toolchain") + 1] == "none"


def test_archive_name_unquotes():
    assert sdk.archive_name("https://x/jdk-21%2B2/a%2Bb.tar.gz") == "a+b.tar.gz"
    for k in sdk.HOSTS:
        assert sdk.archive_name(sdk.host_pin(PINS, "jdk", k)["url"]).endswith((".zip", ".tar.gz"))


def test_device_rows():
    text = (
        "List of devices attached\n"
        "QX00TEST01             device usb:1-1 product:sample model:Sample_Phone_5 "
        "device:sample transport_id:3\n"
        "R5C                    unauthorized usb:1-2 transport_id:4\n"
        "emulator-5554          offline transport_id:5\n"
        "0123                   no permissions (user in plugdev group; are your udev rules "
        "wrong?); see [http://developer.android.com/tools/device.html] usb:1-3\n"
    )
    rows = adb.device_rows(text)
    assert rows[0] == {"serial": "QX00TEST01", "state": "device", "model": "Sample Phone 5"}
    assert [r["state"] for r in rows] == ["device", "unauthorized", "offline", "no permissions"]
    assert adb.device_rows("List of devices attached\n\n") == []


def test_devices_json(capsys):
    def run(cmd, **kw):
        assert cmd == ["adb", "devices", "-l"]
        return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nA device\n", "")

    doc = adb.list_devices(adb="adb", run=run)
    assert doc == {"adb": "adb", "devices": [{"serial": "A", "state": "device", "model": ""}]}


def test_bat_cmdline_quotes_cmd_separators():
    cmd = sdk.sdkmanager_cmd(r"D:\x y\sdk", PINS, ["ndk;30.0.1", "platform-tools"], "windows")
    line = sdk.bat_cmdline(cmd)
    assert '"ndk;30.0.1"' in line and " platform-tools" in line
    assert '"--sdk_root=D:\\x y\\sdk"' in line


def test_host_dlltool_is_the_ndks_llvm_dlltool_on_windows(tmp_path):
    bin_ = tmp_path / "ndk" / "bin"
    bin_.mkdir(parents=True)
    clang = str(bin_ / "clang.exe")
    work = str(tmp_path / "w")
    assert dsp.host_dlltool_dir(clang, work, "darwin") is None
    assert dsp.host_dlltool_dir(clang, work, "windows") is None
    (bin_ / "llvm-dlltool.exe").write_bytes(b"llvm")
    d = dsp.host_dlltool_dir(clang, work, "windows")
    assert open(os.path.join(d, "dlltool.exe"), "rb").read() == b"llvm"


def test_cmdline_tools_pin_is_a_real_sdkmanager():
    # 23.0 and later ship sdkmanager as a shim over Google's Android CLI,
    # fetched unpinned into ~/.android with usage metrics on.
    c = sdk.load_pins()["cmdline_tools"]
    assert int(c["version"].split(".")[0]) <= 22
    for h in c["hosts"].values():
        assert c["build"] in h["url"] and len(h["sha256"]) == 64 and h["size"] > 0


def test_java_home_passes_over_a_jre(tmp_path):
    """A JAVA_HOME with java alone (a JRE) is not a JDK: the pinned one is
    taken, and with it missing too the error says to fetch it."""
    jre = tmp_path / "jre" / "bin"
    jre.mkdir(parents=True)
    (jre / "java.exe").write_bytes(b"")
    root = str(tmp_path / "sdk")
    pinned = sdk.pinned_jdk_home(root, PINS, "windows-x86_64")

    def run(cmd, **kw):
        return types.SimpleNamespace(stdout="", stderr='openjdk version "21.0.13"')

    env = {"JAVA_HOME": str(tmp_path / "jre")}
    with pytest.raises(CliError, match="no JDK"):
        sdk.java_home(PINS, env, which=lambda n: None, run=run, root=root, os_name="windows")
    os.makedirs(os.path.join(pinned, "bin"))
    for t in sdk.JDK_TOOLS:
        open(os.path.join(pinned, "bin", t + ".exe"), "wb").close()
    home, _ = sdk.java_home(PINS, env, which=lambda n: None, run=run, root=root, os_name="windows")
    assert home == pinned


def test_server_address_and_version():
    assert adb.server_address({}) == ("127.0.0.1", 5037)
    assert adb.server_address({"ANDROID_ADB_SERVER_PORT": "5038"}) == ("127.0.0.1", 5038)
    assert adb.server_address({"ADB_SERVER_SOCKET": "tcp:10.0.0.2:15037"}) == ("10.0.0.2", 15037)

    class Sock:
        def __init__(self, reply):
            self.reply, self.sent = reply, b""

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def sendall(self, b):
            self.sent += b

        def recv(self, n):
            out, self.reply = self.reply[:n], self.reply[n:]
            return out

    assert adb.server_version(("h", 1), connect=lambda *a, **k: Sock(b"OKAY00040029")) == 41

    def refused(*a, **k):
        raise ConnectionRefusedError

    assert adb.server_version(("h", 1), connect=refused) is None


def test_adb_exe_never_restarts_a_running_server(tmp_path, monkeypatch):
    ours = tmp_path / "platform-tools" / "adb"
    ours.parent.mkdir()
    ours.write_bytes(b"")
    monkeypatch.setattr(sdk, "adb_path", lambda root: str(ours))
    monkeypatch.setattr(sdk, "sdk_root", lambda env=None: str(tmp_path))

    def run(cmd, **kw):
        v = "41" if cmd[0] == str(ours) else "39"
        return types.SimpleNamespace(stdout="Android Debug Bridge version 1.0.%s\n" % v)

    which = lambda n: "/usr/bin/adb"  # noqa: E731
    assert adb.adb_exe({}, run=run, which=which, running=None) == str(ours)
    assert adb.adb_exe({}, run=run, which=which, running=41) == str(ours)
    assert adb.adb_exe({}, run=run, which=which, running=39) == "/usr/bin/adb"
    with pytest.raises(CliError, match="already running"):
        adb.adb_exe({}, run=run, which=which, running=40)


def test_run_command_stops_only_the_server_it_started(monkeypatch):
    g = types.SimpleNamespace(m={"build": {"targets": ["android"]}})
    monkeypatch.setattr(adb.host, "g", lambda: g)
    monkeypatch.setattr(adb, "adb_exe", lambda env=None: "adb")
    killed = []
    monkeypatch.setattr(adb.subprocess, "run", lambda cmd, **kw: killed.append(cmd))
    a = types.SimpleNamespace(action="devices", json=True)
    for before, after, want in ((None, 41, [["adb", "kill-server"]]), (41, 41, [])):
        killed.clear()
        states = iter([before, after])
        monkeypatch.setattr(adb, "server_version", lambda addr, s=states: next(s))
        monkeypatch.setattr(adb, "cmd_devices", lambda a, **kw: None)
        adb.run_command(a, env={})
        assert killed == want


def test_push_files_drops_the_manifest_before_pushing(tmp_path):
    src, g, a = _push_setup(tmp_path)
    f = Fake(replies={"stat -c": "10 ./default.xbe\n", "cat ": _manifest(src)})
    adb.cmd_push_files(adb.Device(run=f, adb="adb", env={}), g, a)
    rm = f.calls.index(["adb", "-s", "R5C", "shell", "rm -f %s/%s" % (FILES, adb.MANIFEST)])
    first_push = f.calls.index(_pushes(f)[0])
    assert rm < first_push
    assert _pushes(f)[-1][5] == FILES + "/" + adb.MANIFEST


def test_list_devices_waits_for_a_fresh_server():
    outs = iter(
        [
            "List of devices attached\n",
            "List of devices attached\nQX00TEST01 authorizing usb:1-1\n",
            "List of devices attached\nQX00TEST01 device usb:1-1 model:Sample_Phone_5\n",
        ]
    )
    slept = []

    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, next(outs), "")

    doc = adb.list_devices("adb", run, settle=5, sleep=slept.append)
    assert [r["state"] for r in doc["devices"]] == ["device"] and len(slept) == 2
    # No settle (a server already up): one listing, whatever it says.
    doc = adb.list_devices(
        "adb",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "List of devices attached\n", ""),
        sleep=slept.append,
    )
    assert doc["devices"] == [] and len(slept) == 2


def test_run_command_keep_server_and_stop_server(monkeypatch, tmp_path):
    """The wizard's --keep-server leaves a server it started running and
    records it in the build folder; its stop-server on close stops that
    server and drops the record. A command's error is never hidden by the
    stop."""
    g = types.SimpleNamespace(
        m={"build": {"targets": ["android"]}}, build_dir=lambda t: str(tmp_path / ("build-" + t))
    )
    marker = tmp_path / "build-android" / adb.MARKER
    monkeypatch.setattr(adb.host, "g", lambda: g)
    monkeypatch.setattr(adb, "adb_exe", lambda env=None: "adb")
    killed = []
    monkeypatch.setattr(adb.subprocess, "run", lambda cmd, **kw: killed.append(cmd))
    seen = {}
    monkeypatch.setattr(adb, "cmd_devices", lambda a, **kw: seen.update(kw))
    up = {"v": None}

    def version(addr):
        v = up["v"]
        up["v"] = 41  # the command's adb started one
        return v

    monkeypatch.setattr(adb, "server_version", version)
    a = types.SimpleNamespace(action="devices", json=True, keep_server=True)
    adb.run_command(a, env={})
    assert killed == [] and seen == {"settle": adb.SETTLE_S}
    assert marker.read_text().split("\n")[0] == "127.0.0.1:5037"
    adb.run_command(types.SimpleNamespace(action="stop-server"), env={})
    assert killed == [["adb", "kill-server"]] and not marker.exists()

    def boom(a, **kw):
        raise CliError("the command's own error")

    monkeypatch.setattr(adb, "cmd_devices", boom)
    up["v"] = None
    monkeypatch.setattr(adb, "adb_exe", lambda env=None: (_ for _ in ()).throw(CliError("no adb")))
    with pytest.raises(CliError, match="own error"):
        adb.run_command(types.SimpleNamespace(action="devices", json=True), env={})


def test_stop_server_needs_our_marker(monkeypatch, tmp_path):
    """stop-server never stops a server no --keep-server command started:
    no marker, or a marker for another address (Studio's server on
    another port), leaves it running. A server already up when a kept
    command ran is not recorded."""
    g = types.SimpleNamespace(
        m={"build": {"targets": ["android"]}}, build_dir=lambda t: str(tmp_path / ("build-" + t))
    )
    marker = tmp_path / "build-android" / adb.MARKER
    monkeypatch.setattr(adb.host, "g", lambda: g)
    monkeypatch.setattr(adb, "adb_exe", lambda env=None: "adb")
    monkeypatch.setattr(adb, "server_version", lambda addr: 41)
    killed = []
    monkeypatch.setattr(adb.subprocess, "run", lambda cmd, **kw: killed.append(cmd))
    monkeypatch.setattr(adb, "cmd_devices", lambda a, **kw: None)
    stop = types.SimpleNamespace(action="stop-server")
    adb.run_command(stop, env={})
    adb.run_command(types.SimpleNamespace(action="devices", json=True, keep_server=True), env={})
    assert not marker.exists()
    marker.parent.mkdir()
    marker.write_text("127.0.0.1:5037\n")
    adb.run_command(stop, env={"ANDROID_ADB_SERVER_PORT": "5038"})
    assert killed == [] and marker.exists()
    # The marker is ours and names this address: stopped, even with a
    # game.toml that has no android target any more.
    g.m["build"]["targets"] = []
    adb.run_command(stop, env={})
    assert killed == [["adb", "kill-server"]] and not marker.exists()


def test_device_names_always_allow_when_unauthorized():
    f = Fake(devices="List of devices attached\nQX00TEST01 unauthorized usb:1-1\n")
    with pytest.raises(CliError, match="Always allow from this computer"):
        adb.Device(run=f, adb="adb", env={})


def test_keep_server_records_before_the_action(monkeypatch, tmp_path):
    """The record exists while the action runs: a command killed outright
    (taskkill /F runs no finally) still leaves its server recorded."""
    g = types.SimpleNamespace(
        m={"build": {"targets": ["android"]}}, build_dir=lambda t: str(tmp_path / ("build-" + t))
    )
    marker = tmp_path / "build-android" / adb.MARKER
    monkeypatch.setattr(adb.host, "g", lambda: g)
    monkeypatch.setattr(adb, "server_version", lambda addr: None)
    seen = []
    monkeypatch.setattr(adb, "cmd_devices", lambda a, **kw: seen.append(marker.exists()))
    adb.run_command(types.SimpleNamespace(action="devices", json=True, keep_server=True), env={})
    assert seen == [True]


def test_stop_server_after_a_reboot_kills_nothing(monkeypatch, tmp_path):
    """A record from before a reboot is dropped without a kill: the
    server on that address now is not the one we started."""
    g = types.SimpleNamespace(
        m={"build": {"targets": ["android"]}}, build_dir=lambda t: str(tmp_path / ("build-" + t))
    )
    marker = tmp_path / "build-android" / adb.MARKER
    monkeypatch.setattr(adb.host, "g", lambda: g)
    monkeypatch.setattr(adb, "adb_exe", lambda env=None: "adb")
    monkeypatch.setattr(adb, "server_version", lambda addr: 41)
    killed = []
    monkeypatch.setattr(adb.subprocess, "run", lambda cmd, **kw: killed.append(cmd))
    monkeypatch.setattr(adb, "boot_time", lambda run=None: 1_000_000)
    adb.write_marker(g, ("127.0.0.1", 5037))
    assert marker.read_text().startswith("127.0.0.1:5037\nboot 1000000\nby ")
    monkeypatch.setattr(adb, "boot_time", lambda run=None: 1_000_000 + 3600)
    adb.run_command(types.SimpleNamespace(action="stop-server"), env={})
    assert killed == [] and not marker.exists()
    # Within the slack (Windows' derived boot time drifts): the same boot.
    adb.write_marker(g, ("127.0.0.1", 5037))
    monkeypatch.setattr(adb, "boot_time", lambda run=None: 1_000_000 + 3600 + 30)
    adb.run_command(types.SimpleNamespace(action="stop-server"), env={})
    assert killed == [["adb", "kill-server"]] and not marker.exists()


def test_boot_time_on_this_host():
    b = adb.boot_time()
    assert b is None or 0 < b <= time.time()


def test_stop_server_keeps_a_record_rewritten_meanwhile(monkeypatch, tmp_path):
    """Two wizards on one build folder: if the other's command records
    its own server while this stop-server kills, that record stays."""
    g = types.SimpleNamespace(
        m={"build": {"targets": ["android"]}}, build_dir=lambda t: str(tmp_path / ("build-" + t))
    )
    marker = tmp_path / "build-android" / adb.MARKER
    monkeypatch.setattr(adb.host, "g", lambda: g)
    monkeypatch.setattr(adb, "adb_exe", lambda env=None: "adb")
    monkeypatch.setattr(adb, "server_version", lambda addr: 41)
    adb.write_marker(g, ("127.0.0.1", 5037))

    def kill(cmd, **kw):
        adb.write_marker(g, ("127.0.0.1", 5037))  # the other wizard's command

    monkeypatch.setattr(adb.subprocess, "run", kill)
    before = marker.read_text()
    adb.run_command(types.SimpleNamespace(action="stop-server"), env={})
    assert marker.exists() and marker.read_text() != before
