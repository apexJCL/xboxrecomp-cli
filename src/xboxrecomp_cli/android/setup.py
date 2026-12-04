"""setup --android (the Android port spec, D10): the SDK and NDK, SDL3, the
dsp56300 archive, the launcher icon and the debug keystore, each
idempotent, one summary line each. Everything lands in user space or in
the game's ignored trees (external/, third_party/, build-android-icon/);
nothing is installed system-wide."""

import os

from .. import fetch, host
from ..host import CliError
from . import dsp, keystore, sdk, sdl3

ICON_DIR = "build-android-icon"


def icon_dir():
    return os.path.join(host.g().root, ICON_DIR)


def setup_icon(force=False):
    from ..package import icon

    g = host.g()
    xbe = g.xbe if g.m.get("package", {}).get("icon", "xbe") == "xbe" else ""
    if xbe and not os.path.isfile(xbe):
        host.say(
            "Android icon: no %s yet; the generic icon until '%s import' and setup --android again"
            % (os.path.relpath(xbe, g.root), host.prog())
        )
    desc, rebuilt = icon.make_android_icons(xbe, icon_dir(), g.root, force)
    return "%s%s (%s/res)" % (desc, "" if rebuilt else ", cached", ICON_DIR)


def setup_android(accept=False, force=False):
    pins = sdk.load_pins()
    summary = []
    host.step("setup: Android SDK and NDK")
    root, home = sdk.setup_sdk(pins, accept, force, root=sdk.sdk_root())
    summary.append("SDK: %s (NDK %s)" % (root, pins["ndk"]["revision"]))
    host.step("setup: SDL3 for Android")
    prefix = sdl3.setup_sdl3(pins, fetch.load_pins(), root, home, force)
    summary.append("SDL3: %s" % os.path.relpath(prefix, host.g().root))
    host.step("setup: dsp56300 for Android")
    path, why = dsp.build_dsp(pins, root, force)
    if path:
        summary.append("DSP: %s" % os.path.relpath(path, host.g().root))
    else:
        host.say("WARNING: the APU DSP stays off on Android: %s" % why)
        summary.append("DSP: off (the stub mix): %s" % why.splitlines()[0])
    host.step("setup: the Android launcher icon")
    summary.append("icon: " + setup_icon(force))
    host.step("setup: the debug keystore")
    summary.append("keystore: " + keystore.ensure(home))
    for line in summary:
        host.say("android %s" % line)


def build_inputs(env=None):
    """What `build android` passes to CMake, from what setup --android left;
    raises with the fix when a piece is missing."""
    pins = sdk.load_pins()
    root = sdk.sdk_root(env)
    missing = sdk.missing_packages(root, pins)
    if missing:
        raise CliError(
            "no %s in %s: run '%s setup --android'" % (", ".join(missing), root, host.prog())
        )
    pin = fetch.load_pins().get("sdl3")
    if not pin or not sdl3.installed(pin, pins):
        raise CliError("no SDL3 for Android: run '%s setup --android'" % host.prog())
    ks = keystore.path(env)
    if not os.path.isfile(ks):
        raise CliError("no debug keystore at %s: run '%s setup --android'" % (ks, host.prog()))
    home, _ = sdk.java_home(pins, env)
    arc, sha = dsp.archive(pins)
    return {
        "pins": pins,
        "sdk": root,
        "java_home": home,
        "sdl3": sdl3.prefix_dir(pins["abi"]),
        "keystore": ks,
        "dsp_archive": arc,
        "dsp_sha256": sha,
    }
