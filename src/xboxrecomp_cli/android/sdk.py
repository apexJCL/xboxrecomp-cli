"""setup --android, the SDK half (the Android port spec, D2; on every
desktop host, android-build-anywhere D1-D3): Google's command-line tools
for this host into the SDK root (sha256-checked), then sdkmanager installs
exactly the pinned NDK, platform, build-tools and platform-tools, each
checked against its pinned revision afterwards. A JDK comes from the host
when it has one in range, else the pinned Temurin goes into the SDK root.

The Android SDK licence is Google's to offer and the user's to accept:
without --accept-android-sdk-license this never answers sdkmanager's
prompt, and stops with the licence's name when it is not accepted yet."""

import json
import os
import platform
import re
import shutil
import subprocess

from .. import fetch, host
from ..host import CliError

PINS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pins.json")
DEFAULT_ROOT = os.path.join("~", "Library", "Android", "sdk")
HOSTS = ("macos-arm64", "windows-x86_64", "linux-x86_64")


def load_pins(path=PINS):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def host_key(os_name=None, machine=None):
    """This host in the pins' words (D1), the keys wizard/pins.json's
    downloads use too. Any other host has no pinned tools: refused."""
    os_name = os_name or host.host_os()
    m = (machine or platform.machine()).lower()
    arch = {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(m, m)
    key = "%s-%s" % (os_name, arch)
    if key not in HOSTS:
        raise CliError(
            "the Android tools are pinned for macOS on Apple silicon, Windows x86_64 and "
            "Linux x86_64; this host is %s" % key
        )
    return key


def host_pin(pins, kind, key=None):
    """The pins' entry of one kind (cmdline_tools, jdk, rustup) for a host."""
    key = key or host_key()
    try:
        return pins[kind]["hosts"][key]
    except KeyError:
        raise CliError("android/pins.json has no %s for %s" % (kind, key)) from None


def default_root(os_name=None, env=None):
    """Where Android Studio keeps the SDK on each host, so a player who has
    one shares it (D2)."""
    env = os.environ if env is None else env
    os_name = os_name or host.host_os()
    if os_name == "windows":
        base = env.get("LOCALAPPDATA") or os.path.join("~", "AppData", "Local")
        return os.path.join(base, "Android", "Sdk")
    if os_name == "linux":
        return os.path.join("~", "Android", "Sdk")
    return DEFAULT_ROOT


def sdk_root(env=None, os_name=None):
    """ANDROID_SDK_ROOT or ANDROID_HOME, else the host's standard per-user
    location. The environment only, no flag: setup, build, doctor and the
    adb commands each read it, so a root given once to setup alone would
    leave the others looking in the default."""
    env = os.environ if env is None else env
    d = env.get("ANDROID_SDK_ROOT") or env.get("ANDROID_HOME") or default_root(os_name, env)
    return os.path.abspath(os.path.expanduser(d))


def exe(name, os_name=None):
    """A native program's file name on this host."""
    return name + host.exe_suffix(os_name)


def script(name, os_name=None):
    """A command-line tools script: sdkmanager.bat on Windows."""
    return name + (".bat" if (os_name or host.host_os()) == "windows" else "")


# cmd.exe reads these in a .bat's arguments: the SDK root reaches
# sdkmanager.bat on its command line, so a root holding one is refused.
BAT_UNSAFE = set('&^%!|<>"')


def check_root(root, os_name=None):
    if (os_name or host.host_os()) == "windows":
        bad = sorted(set(root) & BAT_UNSAFE)
        if bad:
            raise CliError(
                "the Android SDK folder %s holds %s, which sdkmanager.bat cannot take: "
                "set ANDROID_SDK_ROOT to a folder without them" % (root, " ".join(bad))
            )


# cmd.exe splits a .bat's arguments at these as well as at spaces when
# the script reads them one by one (%~1 and shift, as the 24.0 shim did:
# it got "ndk" and "30.0.16248370" for ndk;30.0.16248370 on the PC).
# Python quotes only spaces and tabs, so a .bat's command line is built
# here; a script that passes %* on gets the same arguments either way.
BAT_SPLIT = set(" \t;,=")


def bat_cmdline(cmd):
    """The command line for a .bat: every argument holding a separator in
    double quotes (%~1 strips them). check_root keeps quotes out."""
    return " ".join('"%s"' % a if set(a) & BAT_SPLIT else a for a in cmd)


def to_cmake_path(p):
    """A path for a CMake -D value: forward slashes on every host (CMake
    writes it into Ninja files and custom commands as is)."""
    return p.replace("\\", "/")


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


def adb_path(root, os_name=None):
    return os.path.join(root, "platform-tools", exe("adb", os_name))


def sdkmanager_path(root, pins, os_name=None):
    return os.path.join(cmdline_tools_dir(root, pins), "bin", script("sdkmanager", os_name))


def ndk_toolchain(root, pins):
    return os.path.join(ndk_dir(root, pins), "build", "cmake", "android.toolchain.cmake")


def ndk_bin(root, pins, key=None):
    """The NDK's LLVM bin folder for this host (D2: its host tag)."""
    key = key or host_key()
    return os.path.join(
        ndk_dir(root, pins), "toolchains", "llvm", "prebuilt", pins["ndk_host_tag"][key], "bin"
    )


def ndk_clang(root, pins, key=None):
    """The NDK's clang itself (Rust's linker and C compiler), never the
    per-API wrapper: that one is a shell script on macOS and Linux and a
    .cmd on Windows. Its target comes from clang_target()."""
    os_name = (key or host_key()).split("-")[0]
    return os.path.join(ndk_bin(root, pins, key), exe("clang", os_name))


def clang_target(pins, api=None):
    """--target for the NDK's clang: aarch64 at the min SDK, what the
    wrapper scripts pass."""
    return "--target=aarch64-linux-android%d" % (api or pins["min_sdk"])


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
        r = run([java, "-version"], capture_output=True, text=True, errors="replace", timeout=60)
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
        r = run([MACOS_JAVA_HOME], capture_output=True, text=True, errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    home = (r.stdout or "").strip()
    return home if getattr(r, "returncode", 0) == 0 and home else None


def pinned_jdk_dir(root, pins):
    """Where setup puts the pinned JDK: inside the SDK root, so one folder
    holds everything setup --android fetched (D3)."""
    return os.path.join(root, ".xbr", "jdk-%s" % pins["jdk"]["version"])


def pinned_jdk_home(root, pins, key=None):
    home = host_pin(pins, "jdk", key).get("home") or ""
    d = pinned_jdk_dir(root, pins)
    return os.path.join(d, *home.split("/")) if home else d


# What the APK's build runs from the JDK: a JRE has java alone, and the
# build then failed at javac or jar (review of android-build-anywhere).
JDK_TOOLS = ("java", "javac", "jar", "keytool")


def java_home(
    pins,
    env=None,
    which=shutil.which,
    run=subprocess.run,
    isfile=os.path.isfile,
    root=None,
    os_name=None,
):
    """(JAVA_HOME, major), the first in range (17 to the newest tested) of:
    JAVA_HOME; the JDK `java` on PATH belongs to (on macOS through
    java_home when it is the /usr/bin stub); Homebrew's openjdk@25 on macOS;
    the pinned JDK setup put in the SDK root. A home without javac, jar or
    keytool (a JRE) is passed over. sdkmanager, d8 and apksigner need 17
    or later; javac --release 17 keeps the class files readable by
    d8 whatever the JDK."""
    env = os.environ if env is None else env
    os_name = os_name or host.host_os()
    j = pins["java"]
    cands = []
    if env.get("JAVA_HOME"):
        cands.append(env["JAVA_HOME"])
    java = which("java")
    if java and os_name == "macos" and os.path.realpath(java) == MACOS_JAVA_STUB:
        home = stub_home(run)
        if home:
            cands.append(home)
    elif java:
        cands.append(os.path.dirname(os.path.dirname(os.path.realpath(java))))
    if j.get("fallback") and os_name == "macos":
        cands.append(os.path.join(j["fallback"], "libexec", "openjdk.jdk", "Contents", "Home"))
        cands.append(j["fallback"])
    if "jdk" in pins:
        # The one pinned host of an OS (an OS given for a test names it).
        key = next((k for k in HOSTS if k.startswith(os_name + "-")), None)
        if key and key in pins["jdk"]["hosts"]:
            cands.append(pinned_jdk_home(root or sdk_root(env, os_name), pins, key))
    seen = []
    for home in cands:
        java_exe = os.path.join(home, "bin", exe("java", os_name))
        if home in seen or not all(
            isfile(os.path.join(home, "bin", exe(t, os_name))) for t in JDK_TOOLS
        ):
            continue
        seen.append(home)
        major = java_major(java_exe, run)
        if j["min"] <= major <= j["max_tested"]:
            return home, major
    raise CliError(
        "no JDK %d to %d (sdkmanager, d8, apksigner): '%s setup --android' fetches the "
        "pinned one, or set JAVA_HOME" % (j["min"], j["max_tested"], host.prog())
    )


def install_jdk(root, pins, key=None):
    """The pinned Temurin JDK into the SDK root (D3): downloaded beside it,
    sha256- and size-checked, unpacked aside, then moved in."""
    pin = host_pin(pins, "jdk", key)
    dest = pinned_jdk_dir(root, pins)
    work = os.path.join(root, ".xbr-download")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    arc = os.path.join(work, archive_name(pin["url"]))
    host.say("JDK %s: %s" % (pins["jdk"]["version"], pin["url"]))
    fetch.download(pin["url"], arc, pin["sha256"], pin.get("size"))
    part = dest + ".partial"
    shutil.rmtree(part, ignore_errors=True)
    fetch.extract(arc, part)  # the archive's top folder is jdk-<version>/
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    os.rename(part, dest)
    shutil.rmtree(work, ignore_errors=True)
    return pinned_jdk_home(root, pins, key)


def archive_name(url):
    """The file name of a download URL (Temurin's has %2B for its '+')."""
    from urllib.parse import unquote

    return unquote(url.rsplit("/", 1)[-1])


def ensure_java(root, pins, env=None):
    """setup's JDK: the host's when one is in range, else the pinned one,
    fetched now. Returns (home, major)."""
    try:
        return java_home(pins, env, root=root)
    except CliError:
        pass
    install_jdk(root, pins)
    return java_home(pins, env, root=root)


def java_env(home, env=None):
    e = dict(os.environ if env is None else env)
    e["JAVA_HOME"] = home
    e["PATH"] = os.path.join(home, "bin") + os.pathsep + e.get("PATH", "")
    return e


# ---- install -------------------------------------------------------------------


def install_cmdline_tools(root, pins, force=False):
    """The pinned command-line tools (sdkmanager) into
    cmdline-tools/<version>/, from the sha256-checked zip."""
    ct = host_pin(pins, "cmdline_tools")
    dest = cmdline_tools_dir(root, pins)
    if os.path.isfile(sdkmanager_path(root, pins)) and not force:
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


# The licence's own page, as the wizard's Review page links it.
LICENSE_URL = "https://developer.android.com/studio/terms"


def licenses(root):
    d = os.path.join(root, "licenses")
    return set(os.listdir(d)) if os.path.isdir(d) else set()


def sdkmanager_cmd(root, pins, packages, os_name=None):
    return [
        sdkmanager_path(root, pins, os_name),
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
            "the Android SDK licence (%s) is not accepted yet: read it at\n"
            "  %s\n"
            "(or with: %s --sdk_root=%s --licenses), then run setup --android again "
            "with --accept-android-sdk-license to accept it"
            % (lic, LICENSE_URL, sdkmanager_cmd(root, pins, [])[0], root)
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
    if cmd[0].lower().endswith(".bat"):
        cmd = bat_cmdline(cmd)
    r = subprocess.run(cmd, env=env, input="y\n" * 8 if accept else "", text=True)
    if r.returncode != 0:
        raise CliError("sdkmanager failed (exit %d)" % r.returncode)


def setup_sdk(pins, accept=False, force=False, root=None, env=None):
    """Steps 1 and 2 of setup --android. Returns (root, java_home)."""
    host_key()
    root = root or sdk_root(env)
    check_root(root)
    os.makedirs(root, exist_ok=True)
    home, major = ensure_java(root, pins, env)
    host.say("JDK %d at %s" % (major, home))
    e = java_env(home, env)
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
        home, major = java_home(pins, env, root=root)
        out.append(("jdk", "%d (%s)" % (major, home)))
    except CliError:
        out.append(("jdk", "none in range (setup --android fetches it)"))
    from . import dsp

    rustup = dsp.find_rustup(env)
    out.append(("rustup", rustup or "none (setup --android fetches it)"))
    return out
