"""build android (the Android port spec, D1, D3): the configure arguments
for build-android/, the NDK's CMake toolchain and the inputs the toolkit's
xboxrecomp_android_app reads. The build itself is build.build's, as for
every target; its ALL target makes the signed APK."""

import os

from . import sdk


def debuggable_args(debuggable):
    """android:debuggable, given on every build and compared with the cache
    like the game's -D values (build.pool_moved), so a tree built once with
    --debuggable makes a release APK again on the next build without it.
    A release APK is what players get: SDL's Java side runs compiled, not
    in the interpreter, and the app ignores the xbr.env extra. Our runs
    that need run-as, simpleperf or xbr.env ask for --debuggable."""
    return ["-DXBOXRECOMP_ANDROID_DEBUGGABLE=" + ("ON" if debuggable else "OFF")]


def apk_path(bdir, label):
    return os.path.join(bdir, label + ".apk")


def cmake_args(inputs, game):
    """inputs: setup.build_inputs(). game: the [android] table (package,
    label). Generated code and the title compile as is; the toolkit and
    the title have no C++, so no STL. Paths go with forward slashes on
    every host (sdk.to_cmake_path)."""
    pins = inputs["pins"]
    c = sdk.to_cmake_path
    out = [
        "-DCMAKE_TOOLCHAIN_FILE=" + c(sdk.ndk_toolchain(inputs["sdk"], pins)),
        "-DANDROID_ABI=" + pins["abi"],
        "-DANDROID_PLATFORM=android-%d" % pins["min_sdk"],
        "-DANDROID_STL=none",
        "-DXBOXRECOMP_ANDROID_SDK=" + c(inputs["sdk"]),
        "-DXBOXRECOMP_ANDROID_BUILD_TOOLS=" + sdk.build_tools_version(pins),
        "-DXBOXRECOMP_ANDROID_PLATFORM=" + sdk.platform_name(pins),
        "-DXBOXRECOMP_ANDROID_SDL3=" + c(inputs["sdl3"]),
        "-DXBOXRECOMP_ANDROID_KEYSTORE=" + c(inputs["keystore"]),
        "-DXBOXRECOMP_ANDROID_JAVA_HOME=" + c(inputs["java_home"]),
        "-DXBOXRECOMP_ANDROID_TARGET_SDK=%d" % pins["target_sdk"],
        "-DXBOXRECOMP_ANDROID_PACKAGE=" + game["package"],
        "-DXBOXRECOMP_ANDROID_LABEL=" + game["label"],
    ]
    if inputs.get("dsp_archive"):
        out += [
            "-DXBOXRECOMP_DSP56300_ARCHIVE=" + c(inputs["dsp_archive"]),
            "-DXBOXRECOMP_DSP56300_SHA256=" + inputs["dsp_sha256"],
        ]
    else:
        # No local build of the crate: the stub mix, said by CMake once.
        out += ["-DXBOXRECOMP_APU_DSP=OFF"]
    return out
