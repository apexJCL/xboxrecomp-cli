"""setup --android, the SDK half (the Android port spec, D2): Google's
command-line tools into ~/Library/Android/sdk (sha256-checked), then
sdkmanager installs exactly the pinned NDK, platform, build-tools and
platform-tools, each checked against its pinned revision afterwards.

The Android SDK licence is Google's to offer and the user's to accept:
without --accept-android-sdk-license this never answers sdkmanager's
prompt, and stops with the licence's name when it is not accepted yet."""

import json
import os
import re
import shutil
import subprocess

from .. import fetch, host
from ..host import CliError

PINS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pins.json")
DEFAULT_ROOT = os.path.join("~", "Library", "Android", "sdk")


def load_pins(path=PINS):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def sdk_root(env=None):
    """ANDROID_SDK_ROOT or ANDROID_HOME, else the standard per-user location
    on a Mac. The environment only, no flag: setup, build, doctor and the
    adb commands each read it, so a root given once to setup alone would
    leave the others looking in the default."""
    env = os.environ if env is None else env
    d = env.get("ANDROID_SDK_ROOT") or env.get("ANDROID_HOME") or DEFAULT_ROOT
    return os.path.abspath(os.path.expanduser(d))


def package_dir(root, package):
    """'ndk;30.0.1' -> <root>/ndk/30.0.1."""
    return os.path.join(root, *package.split(";"))


def cmdline_tools_dir(root, pins):
    return os.path.join(root, "cmdline-tools", pins["cmdline_tools"]["version"])


def ndk_dir(root, pins):
    return package_dir(root, pins["ndk"]["package"])


def build_tools_dir(root, pins):
    return package_dir(root, pins["build_tools"]["package"])


def build_tools_version(pins):
    return pins["build_tools"]["package"].split(";", 1)[1]


def platform_name(pins):
    """android-NN, the platform the APK compiles against."""
    return pins["platform"]["package"].split(";", 1)[1]


def android_jar(root, pins):
    return os.path.join(package_dir(root, pins["platform"]["package"]), "android.jar")


def adb_path(root):
    return os.path.join(root, "platform-tools", "adb")


def ndk_toolchain(root, pins):
    return os.path.join(ndk_dir(root, pins), "build", "cmake", "android.toolchain.cmake")


def ndk_clang(root, pins, api=None):
    """The NDK's clang wrapper for aarch64 at the min SDK (Rust's linker)."""
    return os.path.join(
        ndk_dir(root, pins),
        "toolchains",
        "llvm",
        "prebuilt",
        "darwin-x86_64",
        "bin",
        "aarch64-linux-android%d-clang" % (api or pins["min_sdk"]),
    )


PROPS_REV = re.compile(r"^Pkg\.Revision\s*=\s*(\S+)\s*$", re.M)


def installed_revision(root, package):
    """Pkg.Revision from the package's source.properties, or None."""
    text = host.read_text(os.path.join(package_dir(root, package), "source.properties"))
    m = PROPS_REV.search(text or "")
    return m.group(1) if m else None


def revision_ok(have, want):
    """A revision matches its pin: '2' and '2.0.0' are one revision."""
    if have is None:
        return False

    def parts(v):
        p = [int(x) if x.isdigit() else x for x in v.split(".")]
        while len(p) > 1 and p[-1] == 0:
            p.pop()
        return p

    try:
        return parts(have) == parts(want)
    except ValueError:
        return have == want


def sdk_packages(pins):
    return [pins[k] for k in ("ndk", "platform", "build_tools", "platform_tools")]


def missing_packages(root, pins):
    """The pinned packages not installed at their pinned revision."""
    return [
        p["package"]
        for p in sdk_packages(pins)
        if not revision_ok(installed_revision(root, p["package"]), p["revision"])
    ]


# ---- the JDK -------------------------------------------------------------------

JAVA_VERSION = re.compile(r'version "(\d+)(?:\.(\d+))?')


def java_major(java, run=subprocess.run):
    """The major version `java -version` reports, or 0."""
    try:
        r = run([java, "-version"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return 0
    m = JAVA_VERSION.search((r.stderr or "") + (r.stdout or ""))
    if not m:
        return 0
    major = int(m.group(1))
    return int(m.group(2) or 0) if major == 1 else major


MACOS_JAVA_STUB = "/usr/bin/java"
MACOS_JAVA_HOME = "/usr/libexec/java_home"


def stub_home(run=subprocess.run):
    """The JDK macOS's /usr/bin/java stub stands for, from java_home, or
    None. The stub itself is never a JAVA_HOME: /usr is no JDK, and a stub
    run by CMake hung setup (it took /usr/bin/javac and java as the JDK)."""
    try:
        r = run([MACOS_JAVA_HOME], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    home = (r.stdout or "").strip()
    return home if getattr(r, "returncode", 0) == 0 and home else None


def java_home(pins, env=None, which=shutil.which, run=subprocess.run, isfile=os.path.isfile):
    """(JAVA_HOME, major): JAVA_HOME when set, else the JDK `java` on PATH
    belongs to; the pinned fallback (openjdk@25) when that one is older than
    the minimum or newer than the newest tested. sdkmanager, d8 and
    apksigner need 17 or later; javac --release 17 keeps the class files
    readable by d8 whatever the JDK."""
    env = os.environ if env is None else env
    j = pins["java"]
    cands = []
    if env.get("JAVA_HOME"):
        cands.append(env["JAVA_HOME"])
    java = which("java")
    if java and os.path.realpath(java) == MACOS_JAVA_STUB:
        home = stub_home(run)
        if home:
            cands.append(home)
    elif java:
        cands.append(os.path.dirname(os.path.dirname(os.path.realpath(java))))
    if j.get("fallback"):
        cands.append(os.path.join(j["fallback"], "libexec", "openjdk.jdk", "Contents", "Home"))
        cands.append(j["fallback"])
    seen = []
    for home in cands:
        exe = os.path.join(home, "bin", "java")
        if home in seen or not isfile(exe):
            continue
        seen.append(home)
        major = java_major(exe, run)
        if j["min"] <= major <= j["max_tested"]:
            return home, major
    raise CliError(
        "setup --android needs a JDK %d to %d (sdkmanager, d8, apksigner): "
        "brew install openjdk, or set JAVA_HOME" % (j["min"], j["max_tested"])
    )


def java_env(home, env=None):
    e = dict(os.environ if env is None else env)
    e["JAVA_HOME"] = home
    e["PATH"] = os.path.join(home, "bin") + os.pathsep + e.get("PATH", "")
    return e


# ---- install -------------------------------------------------------------------


def install_cmdline_tools(root, pins, force=False):
    """The pinned command-line tools (sdkmanager) into
    cmdline-tools/<version>/, from the sha256-checked zip."""
    ct = pins["cmdline_tools"]
    dest = cmdline_tools_dir(root, pins)
    sdkm = os.path.join(dest, "bin", "sdkmanager")
    if os.path.isfile(sdkm) and not force:
        return False
    work = os.path.join(root, ".xbr-download")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    arc = os.path.join(work, os.path.basename(ct["url"]))
    fetch.download(ct["url"], arc, ct["sha256"], ct.get("size"))
    part = dest + ".partial"
    shutil.rmtree(part, ignore_errors=True)
    fetch.extract(arc, part)  # the zip's top folder is cmdline-tools/
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    os.rename(part, dest)
    shutil.rmtree(work, ignore_errors=True)
    return True


def license_accepted(root, name):
    return os.path.isfile(os.path.join(root, "licenses", name))


def licenses(root):
    d = os.path.join(root, "licenses")
    return set(os.listdir(d)) if os.path.isdir(d) else set()


def sdkmanager_cmd(root, pins, packages):
    return [
        os.path.join(cmdline_tools_dir(root, pins), "bin", "sdkmanager"),
        "--sdk_root=%s" % root,
        "--install",
    ] + list(packages)


def install_packages(root, pins, accept, env, run=None):
    """sdkmanager --install the pinned packages that are missing, then check
    every revision. accept: --accept-android-sdk-license was given, so the
    licence prompt is answered yes; without it a licence not yet accepted
    stops here, and the prompt is never answered."""
    todo = missing_packages(root, pins)
    if not todo:
        return []
    lic = pins["license"]
    if not license_accepted(root, lic) and not accept:
        raise CliError(
            "the Android SDK licence (%s) is not accepted yet: read it with\n"
            "  %s --sdk_root=%s --licenses\n"
            "then run setup --android again with --accept-android-sdk-license "
            "to accept it" % (lic, sdkmanager_cmd(root, pins, [])[0], root)
        )
    cmd = sdkmanager_cmd(root, pins, todo)
    host.say("sdkmanager: %s" % " ".join(todo))
    before = licenses(root)
    (run or _run_yes)(cmd, env, accept)
    # The answers are a run of "y": a licence other than the pinned one
    # would be accepted with it. The pinned packages need only that one, so
    # another means the pins moved without review: its acceptance is
    # withdrawn and setup stops.
    extra = sorted(licenses(root) - before - {lic})
    if extra:
        for name in extra:
            os.remove(os.path.join(root, "licenses", name))
        raise CliError(
            "sdkmanager asked to accept %s besides the pinned %s; the acceptance was "
            "withdrawn: review the pins (%s)" % (", ".join(extra), lic, PINS)
        )
    still = missing_packages(root, pins)
    if still:
        raise CliError(
            "sdkmanager finished but %s %s not at the pinned revision"
            % (", ".join(still), "is" if len(still) == 1 else "are")
        )
    return todo


def _run_yes(cmd, env, accept):
    """sdkmanager reads its licence answers from stdin: "y" only when the
    user passed the flag, else EOF (a refusal)."""
    r = subprocess.run(cmd, env=env, input="y\n" * 8 if accept else "", text=True)
    if r.returncode != 0:
        raise CliError("sdkmanager failed (exit %d)" % r.returncode)


def setup_sdk(pins, accept=False, force=False, root=None, env=None):
    """Steps 1 and 2 of setup --android. Returns (root, java_home)."""
    if host.host_os() != "macos":
        raise CliError("setup --android runs on a macOS host for now (the pins are the Mac's)")
    root = root or sdk_root(env)
    home, major = java_home(pins, env)
    host.say("JDK %d at %s" % (major, home))
    e = java_env(home, env)
    os.makedirs(root, exist_ok=True)
    if install_cmdline_tools(root, pins, force):
        host.say("Android command-line tools %s -> %s" % (pins["cmdline_tools"]["version"], root))
    done = install_packages(root, pins, accept, e)
    host.say(
        "Android SDK: %s (%s)"
        % (
            ", ".join("%s %s" % (p["package"], p["revision"]) for p in sdk_packages(pins)),
            "installed now: " + ", ".join(done) if done else "already in place",
        )
    )
    return root, home


def doctor_lines(pins=None, env=None):
    """What doctor says about the Android toolchain: [(name, value)]."""
    pins = pins or load_pins()
    root = sdk_root(env)
    out = []
    if not os.path.isdir(root):
        return [("android sdk", "none (setup --android)")]
    out.append(("android sdk", root))
    for p in sdk_packages(pins):
        have = installed_revision(root, p["package"])
        out.append(
            (
                p["package"],
                (have or "missing")
                + ("" if revision_ok(have, p["revision"]) else " (pin %s)" % p["revision"]),
            )
        )
    try:
        home, major = java_home(pins, env)
        out.append(("jdk", "%d (%s)" % (major, home)))
    except CliError:
        out.append(("jdk", "none in range"))
    rustup = os.path.expanduser("~/.cargo/bin/rustup")
    out.append(("rustup", rustup if os.path.isfile(rustup) else "none (the DSP stays off)"))
    return out
