"""setup --android: SDL3 for Android from the game's pinned source tarball
([toolchain] sdl3, config/setup-pins.json, the same one iOS builds), with
the NDK's CMake toolchain, into external/sdl3-android/<abi>/: the shared
libSDL3.so (SDL's documented Android layout: its JNI_OnLoad and Java
natives stay exported) and SDL3-<version>.jar, SDL's own SDLActivity and
friends, which the APK's classes.dex is made from."""

import os
import shutil

from .. import fetch, host
from ..host import CliError
from . import sdk

STAMP = ".sdl3-android"


def prefix_dir(abi, root=None):
    return os.path.join(root or host.g().root, "external", "sdl3-android", abi)


def stamp_text(pin, pins):
    return "%s %s %s android-%d\n" % (
        pin["version"],
        pin["sha256"],
        pins["ndk"]["revision"],
        pins["min_sdk"],
    )


def jar_path(prefix, version):
    return os.path.join(prefix, "share", "java", "SDL3", "SDL3-%s.jar" % version)


def installed(pin, pins, root=None):
    """True when the prefix holds this pin's build (version, tarball, NDK and
    API level in its stamp), its library and its jar."""
    p = prefix_dir(pins["abi"], root)
    return (
        os.path.isfile(os.path.join(p, "lib", "libSDL3.so"))
        and os.path.isfile(jar_path(p, pin["version"]))
        and host.read_text(os.path.join(p, STAMP)) == stamp_text(pin, pins).strip()
    )


JAVA_TOOLS = (
    ("Java_JAVA_EXECUTABLE", "java"),
    ("Java_JAVAC_EXECUTABLE", "javac"),
    ("Java_JAR_EXECUTABLE", "jar"),
    ("Java_JAVADOC_EXECUTABLE", "javadoc"),
)


def java_tool_defs(java_home):
    """The chosen JDK's own tools, named for FindJava. Left to search, it
    took the macOS /usr/bin stubs, which pick their own JDK (or none), and
    a stub's `java -version` under CMake hung setup for 20 minutes."""
    b = os.path.join(java_home, "bin")
    return [
        "-D%s=%s" % (var, sdk.to_cmake_path(os.path.join(b, tool + host.exe_suffix())))
        for var, tool in JAVA_TOOLS
    ]


def configure_cmd(cmake, src, build, prefix, sdk_root, pins, java_home):
    """SDL3's own Android CMake support with the NDK's toolchain: shared
    only, and the jar (it needs android.jar, found through
    SDL_ANDROID_HOME, and javac from java_home). C++ stays the NDK's
    default static STL, inside libSDL3.so (SDL's HIDAPI is C++); the
    toolkit itself has none. Paths go to CMake with forward slashes
    (sdk.to_cmake_path), as on every host."""
    c = sdk.to_cmake_path
    return [
        cmake,
        "-S",
        src,
        "-B",
        build,
        "-G",
        "Ninja",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_TOOLCHAIN_FILE=%s" % c(sdk.ndk_toolchain(sdk_root, pins)),
        "-DANDROID_ABI=%s" % pins["abi"],
        "-DANDROID_PLATFORM=android-%d" % pins["min_sdk"],
        "-DCMAKE_INSTALL_PREFIX=%s" % c(prefix),
        "-DSDL_SHARED=ON",
        "-DSDL_STATIC=OFF",
        "-DSDL_ANDROID_JAR=ON",
        "-DSDL_ANDROID_HOME=%s" % c(sdk_root),
        "-DSDL_TEST_LIBRARY=OFF",
        "-DSDL_TESTS=OFF",
        "-DSDL_EXAMPLES=OFF",
        "-DSDL_INSTALL_DOCS=OFF",
        "-DJava_ROOT=%s" % c(java_home),
    ] + java_tool_defs(java_home)


def java_env(home, env=None):
    """SDL's jar rule runs javac with its own flags only: JDK_JAVAC_OPTIONS
    adds --release 17, so d8 reads the classes whatever the JDK."""
    e = sdk.java_env(home, env)
    e["JDK_JAVAC_OPTIONS"] = "--release 17"
    return e


def _tool(name):
    t = os.path.join(host.venv_bin(), name + host.exe_suffix())
    if os.path.isfile(t):
        return t
    found = shutil.which(name)
    if not found:
        raise CliError("setup --android: no %s (run '%s setup' first)" % (name, host.prog()))
    return found


def setup_sdl3(pins, game_pins, sdk_root, java_home, force=False, env=None):
    """Build SDL3 for Android unless this pin's build is in place."""
    pin = game_pins.get("sdl3")
    if not pin:
        raise CliError(
            "config/setup-pins.json has no sdl3 pin: set [toolchain] sdl3 in game.toml, "
            "then run '%s pins refresh'" % host.prog()
        )
    prefix = prefix_dir(pins["abi"])
    if not force and installed(pin, pins):
        host.say(
            "SDL3 %s for Android %s: already built (%s)"
            % (pin["version"], pins["abi"], os.path.relpath(prefix, host.g().root))
        )
        return prefix
    e = java_env(java_home, env)
    b = host.venv_bin()
    if os.path.isdir(b):
        e["PATH"] = b + os.pathsep + e.get("PATH", "")
    cmake, ninja = _tool("cmake"), _tool("ninja")
    work = os.path.join(host.g().third_party, "sdl3-android-build")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    arc = os.path.join(work, "SDL3-%s.tar.gz" % pin["version"])
    fetch.download(pin["url"], arc, pin["sha256"], pin.get("size"))
    src = os.path.join(work, "src")
    fetch.extract(arc, src)
    part = prefix + ".partial"
    shutil.rmtree(part, ignore_errors=True)
    # work/ is removed above, so no CMakeCache from an earlier run (one
    # that cached the /usr/bin stubs) is ever reused.
    build = os.path.join(work, "build")
    cmd = configure_cmd(cmake, src, build, part, sdk_root, pins, java_home)
    cmd.insert(1, "-DCMAKE_MAKE_PROGRAM=%s" % sdk.to_cmake_path(ninja))
    host.run(cmd, env=e)
    host.run([cmake, "--build", build], env=e)
    host.run([cmake, "--install", build], env=e)
    if not os.path.isfile(jar_path(part, pin["version"])):
        raise CliError(
            "SDL3's build made no SDL3-%s.jar (javac or android.jar not found by SDL's CMake)"
            % pin["version"]
        )
    with open(os.path.join(part, STAMP), "w", encoding="utf-8") as f:
        f.write(stamp_text(pin, pins))
    shutil.rmtree(prefix, ignore_errors=True)
    os.makedirs(os.path.dirname(prefix), exist_ok=True)
    os.rename(part, prefix)
    shutil.rmtree(work, ignore_errors=True)
    host.say("SDL3 %s -> %s" % (pin["version"], os.path.relpath(prefix, host.g().root)))
    return prefix
