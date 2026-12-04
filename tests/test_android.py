"""The Android target (the Android port spec): the pins, the SDK checks,
SDL3's configure line, the DSP's cargo environment, the manifest's
[android] table, the debug keystore's place, the launcher icon and the adb
commands (a fake runner: nothing here touches a device)."""

import os
import subprocess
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
    for k in ("cmdline_tools", "dsp56300_src"):
        assert PINS[k]["url"].startswith("https://")
        assert len(PINS[k]["sha256"]) == 64
    assert PINS["abi"] == "arm64-v8a"
    assert PINS["min_sdk"] == 30 and PINS["target_sdk"] == 33
    assert PINS["rust"]["target"] == "aarch64-linux-android"
    assert sdk.platform_name(PINS) == "android-35"


def test_paths_and_revisions(tmp_path):
    root = str(tmp_path)
    ndk = sdk.ndk_dir(root, PINS)
    assert ndk == os.path.join(root, "ndk", PINS["ndk"]["package"].split(";")[1])
    assert sdk.ndk_toolchain(root, PINS).endswith("build/cmake/android.toolchain.cmake")
    assert sdk.ndk_clang(root, PINS).endswith("aarch64-linux-android30-clang")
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
    assert sdk.sdk_root({"ANDROID_HOME": "/a"}) == "/a"
    assert sdk.sdk_root({"ANDROID_SDK_ROOT": "/b", "ANDROID_HOME": "/a"}) == "/b"
    assert sdk.sdk_root({}).endswith(os.path.join("Library", "Android", "sdk"))


def test_licence_never_answered_without_the_flag(tmp_path):
    ran = []
    with pytest.raises(CliError, match="not accepted yet"):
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
        assert "-D%s=%s" % (var, os.path.join("/jdk", "bin", tool + sdl3.host.exe_suffix())) in cmd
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
        "-DJava_JAVAC_EXECUTABLE=%s" % os.path.join("/jdk", "bin", "javac" + sdl3.host.exe_suffix())
        in seen[1]
    )


def test_cargo_env_names_the_ndk_clang():
    e = dsp.cargo_env("/sdk", PINS, {})
    clang = sdk.ndk_clang("/sdk", PINS)
    assert e["CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER"] == clang
    assert e["CC_aarch64_linux_android"] == clang
    assert e["AR_aarch64_linux_android"].endswith("llvm-ar")
    assert e["RUSTUP_TOOLCHAIN"] == PINS["rust"]["toolchain"]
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
    assert calls[0][0] == "/jdk/bin/keytool" and "androiddebugkey" in calls[0]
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
        out = self.devices if cmd[1:] == ["devices"] else ""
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


def test_device_commands_carry_the_serial():
    f = Fake()
    d = adb.Device(run=f, adb="adb", env={})
    assert d.serial == "R5C"
    d.shell("am force-stop com.example.x")
    assert f.calls[-1] == ["adb", "-s", "R5C", "shell", "am force-stop com.example.x"]


def test_push_files_skips_when_sizes_match(tmp_path):
    src = tmp_path / "game_files"
    src.mkdir()
    (src / "default.xbe").write_bytes(b"x" * 10)
    (src / "media").mkdir()
    (src / "media" / "a.bin").write_bytes(b"y" * 3)
    g = types.SimpleNamespace(m={"android": {"package": "com.example.x"}, "data": {}})
    a = types.SimpleNamespace(source=str(src), force=False)
    f = Fake(replies={"stat -c": "10 ./default.xbe\n3 ./media/a.bin\n"})
    adb.cmd_push_files(adb.Device(run=f, adb="adb", env={}), g, a)
    assert not any("push" in c for c in f.calls)
    f = Fake(replies={"stat -c": "10 ./default.xbe\n"})
    adb.cmd_push_files(adb.Device(run=f, adb="adb", env={}), g, a)
    assert f.calls[-1] == [
        "adb",
        "-s",
        "R5C",
        "push",
        str(src) + "/.",
        "/sdcard/Android/data/com.example.x/files/game_files/",
    ]


def test_nothing_uninstalls():
    src = open(adb.__file__, encoding="utf-8").read()
    assert '"uninstall"' not in src and "pm clear" not in src
