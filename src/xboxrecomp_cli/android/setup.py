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


def needs(env=None):
    """What setup --android would fetch or make now: [] when every piece is
    in place (package android's plan and the dry run ask)."""
    pins = sdk.load_pins()
    root = sdk.sdk_root(env)
    out = []
    try:
        sdk.java_home(pins, env, root=root)
    except CliError:
        out.append("no JDK")
    if not os.path.isfile(sdk.sdkmanager_path(root, pins)):
        out.append("no Android command-line tools")
    if sdk.missing_packages(root, pins):
        out.append("no SDK packages")
    pin = fetch.load_pins().get("sdl3")
    if not pin or not sdl3.installed(pin, pins):
        out.append("no SDL3 for Android")
    if dsp.archive(pins)[0] is None:
        out.append("no dsp56300 for Android")
    if not os.path.isfile(keystore.path(env)):
        out.append("no debug keystore")
    return out


def dry_run(env=None):
    """setup --android --dry-run: each piece and what setup would do with
    it, changing nothing (no folder made, nothing fetched)."""
    pins = sdk.load_pins()
    key = sdk.host_key()
    root = sdk.sdk_root(env)
    host.say("android host: %s" % key)
    host.say("android sdk root: %s%s" % (root, "" if os.path.isdir(root) else " (made by setup)"))
    try:
        home, major = sdk.java_home(pins, env, root=root)
        host.say("android jdk: %d at %s (kept)" % (major, home))
    except CliError:
        j = sdk.host_pin(pins, "jdk", key)
        host.say(
            "android jdk: none in range; would fetch Temurin %s (%s, %.0f MB) into %s"
            % (pins["jdk"]["version"], j["url"], j["size"] / 1e6, sdk.pinned_jdk_dir(root, pins))
        )
    ct = sdk.host_pin(pins, "cmdline_tools", key)
    if os.path.isfile(sdk.sdkmanager_path(root, pins)):
        host.say("android cmdline-tools %s: in place" % pins["cmdline_tools"]["version"])
    else:
        host.say(
            "android cmdline-tools %s: would fetch %s (%.0f MB)"
            % (pins["cmdline_tools"]["version"], ct["url"], ct["size"] / 1e6)
        )
    missing = sdk.missing_packages(root, pins)
    host.say(
        "android sdkmanager: %s"
        % ("would install " + ", ".join(missing) if missing else "every pinned package in place")
    )
    lic = pins["license"]
    if missing and not sdk.license_accepted(root, lic):
        host.say("android licence: %s not accepted yet (--accept-android-sdk-license)" % lic)
    pin = fetch.load_pins().get("sdl3")
    host.say(
        "android SDL3: %s"
        % (
            "built"
            if pin and sdl3.installed(pin, pins)
            else "would build %s" % (pin or {}).get("version")
        )
    )
    if dsp.archive(pins)[0]:
        host.say("android dsp56300: built")
    else:
        r = dsp.find_rustup(env)
        host.say(
            "android dsp56300: would build with %s"
            % (r or "rustup %s (would fetch rustup-init)" % pins["rustup"]["version"])
        )
    ks = keystore.path(env)
    host.say("android keystore: %s (%s)" % (ks, "kept" if os.path.isfile(ks) else "would make"))


def setup_android(accept=False, force=False, dry=False):
    if dry:
        dry_run()
        return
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
    home, _ = sdk.java_home(pins, env, root=root)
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
