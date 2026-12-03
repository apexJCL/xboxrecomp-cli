"""setup --ios: SDL3 built static for iPadOS from the game's pinned source
tarball ([toolchain] sdl3, config/setup-pins.json), one prefix per SDK in
external/sdl3-ios/<sdk>/. The game's iOS configure puts that prefix on
CMAKE_PREFIX_PATH, and the toolkit's find_package(SDL3 ... CONFIG) finds it
there. iOS has no SDL3 package to install, which is why the source pin
exists."""

import os
import shutil
import subprocess

from . import fetch, host
from .host import CliError

# What every iOS build of a game targets (the iPadOS port spec, D3).
DEPLOYMENT_TARGET = "17.0"
SDKS = ("iphoneos", "iphonesimulator")
XCODE = "/Applications/Xcode.app/Contents/Developer"
STAMP = ".sdl3-ios"


def xcode_dir(env=None, isdir=os.path.isdir):
    """The full Xcode the iOS SDKs come from: DEVELOPER_DIR when it names
    one, else /Applications/Xcode.app. The Command Line Tools have no iOS
    SDK, so they never qualify."""
    env = os.environ if env is None else env
    d = env.get("DEVELOPER_DIR", "")
    for cand in (d, XCODE):
        if cand and ".app/" in cand + "/" and isdir(os.path.join(cand, "Platforms")):
            return cand
    raise CliError(
        "setup --ios needs Xcode (the iOS SDKs): install it from the App Store, "
        "or set DEVELOPER_DIR to its Contents/Developer"
    )


def prefix_dir(sdk, root=None):
    return os.path.join(root or host.g().root, "external", "sdl3-ios", sdk)


def stamp_text(pin):
    return "%s %s %s\n" % (pin["version"], pin["sha256"], DEPLOYMENT_TARGET)


def installed(sdk, pin, root=None):
    """True when the prefix holds this pin's build (version, tarball hash and
    deployment target in its stamp) and its CMake package."""
    p = prefix_dir(sdk, root)
    cfg = os.path.join(p, "lib", "cmake", "SDL3", "SDL3Config.cmake")
    return os.path.isfile(cfg) and host.read_text(os.path.join(p, STAMP)) == stamp_text(pin).strip()


def configure_cmd(cmake, src, build, prefix, sdk):
    """SDL3's own iOS CMake support, static only: the app links it into
    its one executable (no embedded frameworks to sign)."""
    return [
        cmake,
        "-S",
        src,
        "-B",
        build,
        "-G",
        "Ninja",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_SYSTEM_NAME=iOS",
        "-DCMAKE_OSX_SYSROOT=%s" % sdk,
        "-DCMAKE_OSX_ARCHITECTURES=arm64",
        "-DCMAKE_OSX_DEPLOYMENT_TARGET=%s" % DEPLOYMENT_TARGET,
        "-DCMAKE_INSTALL_PREFIX=%s" % prefix,
        "-DSDL_STATIC=ON",
        "-DSDL_SHARED=OFF",
        "-DSDL_TEST_LIBRARY=OFF",
        "-DSDL_TESTS=OFF",
        "-DSDL_EXAMPLES=OFF",
    ]


def _tool(name):
    t = os.path.join(host.venv_bin(), name + host.exe_suffix())
    if os.path.isfile(t):
        return t
    found = shutil.which(name)
    if not found:
        raise CliError("setup --ios: no %s (run '%s setup' first)" % (name, host.prog()))
    return found


def setup_ios(pins, force=False, env=None):
    """Build SDL3 for every iOS SDK that lacks this pin's build. Idempotent:
    a prefix whose stamp matches is left alone unless force."""
    if host.host_os() != "macos":
        raise CliError("setup --ios needs a macOS host with Xcode")
    pin = pins.get("sdl3")
    if not pin:
        raise CliError(
            "config/setup-pins.json has no sdl3 pin: set [toolchain] sdl3 in game.toml, "
            "then run '%s pins refresh'" % host.prog()
        )
    todo = [s for s in SDKS if force or not installed(s, pin)]
    if not todo:
        for s in SDKS:
            host.say(
                "SDL3 %s for %s: already built (%s)"
                % (pin["version"], s, os.path.relpath(prefix_dir(s), host.g().root))
            )
        return
    e = dict(os.environ if env is None else env)
    e["DEVELOPER_DIR"] = xcode_dir(e)
    b = host.venv_bin()
    if os.path.isdir(b):
        e["PATH"] = b + os.pathsep + e.get("PATH", "")
    cmake, ninja = _tool("cmake"), _tool("ninja")
    for s in todo:
        sdk_ok = subprocess.run(
            ["xcrun", "--sdk", s, "--show-sdk-path"], env=e, capture_output=True, text=True
        )
        if sdk_ok.returncode != 0:
            raise CliError("Xcode at %s has no %s SDK" % (e["DEVELOPER_DIR"], s))
    work = os.path.join(host.g().third_party, "sdl3-ios-build")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    arc = os.path.join(work, "SDL3-%s.tar.gz" % pin["version"])
    fetch.download(pin["url"], arc, pin["sha256"], pin.get("size"))
    src = os.path.join(work, "src")
    fetch.extract(arc, src)
    for s in todo:
        prefix = prefix_dir(s)
        part = prefix + ".partial"
        shutil.rmtree(part, ignore_errors=True)
        build = os.path.join(work, "build-" + s)
        host.step("setup: SDL3 %s for %s" % (pin["version"], s))
        cmd = configure_cmd(cmake, src, build, part, s)
        cmd.insert(1, "-DCMAKE_MAKE_PROGRAM=%s" % ninja)
        host.run(cmd, env=e)
        host.run([cmake, "--build", build], env=e)
        host.run([cmake, "--install", build], env=e)
        with open(os.path.join(part, STAMP), "w", encoding="utf-8") as f:
            f.write(stamp_text(pin))
        shutil.rmtree(prefix, ignore_errors=True)
        os.rename(part, prefix)
        host.say("SDL3 %s -> %s" % (pin["version"], os.path.relpath(prefix, host.g().root)))
    shutil.rmtree(work, ignore_errors=True)


# The app icon for the iOS build (the toolkit's xboxrecomp_ios_app reads
# it from here): the PC packages' icon, from the game's own XBE title
# image, as one 1024 square. Game data, so in an ignored build-* folder.
ICON_DIR = "build-ios-icon"


def icon_dir():
    return os.path.join(host.g().root, ICON_DIR)


def setup_ios_icon(force=False):
    from .package import icon

    g = host.g()
    xbe = g.xbe if g.package["icon"] == "xbe" else ""
    if xbe and not os.path.isfile(xbe):
        host.say(
            "iOS app icon: no %s yet; the generic icon until '%s import' and setup --ios again"
            % (os.path.relpath(xbe, g.root), host.prog())
        )
    desc, rebuilt = icon.make_ios_icon(xbe, icon_dir(), g.root, force)
    host.say(
        "iOS app icon: %s%s (%s)"
        % (desc, "" if rebuilt else ", cached", os.path.join(ICON_DIR, icon.IOS_FILE))
    )
