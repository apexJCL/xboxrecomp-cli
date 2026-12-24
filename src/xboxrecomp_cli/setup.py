"""setup: the game's tools environment, llvm-mingw, NSIS on Windows, the
toolkit at its pin, SDL3 for iPadOS on request (--ios); and what setup
would fetch or cannot fix (the package plan and doctor ask)."""

import os
import shutil

from . import cli_dir, doctor, env, fetch, host, toolkit
from .host import CliError


def run_setup(dev=False, force=False, no_toolkit=False, need_uv=True, ios=False, mingw=True):
    """Every step skips what is already in place, so package can run it
    whenever something is missing (with need_uv False: a working .venv
    does not make a missing uv an error there). mingw False: no
    llvm-mingw or NSIS, which package android never uses (its compiler is
    the NDK's)."""
    host.step("setup: Python venv (.venv, from uv.lock)")
    env.sync_venv(dev, required=need_uv)
    if mingw and host.g().m["toolchain"]["llvm_mingw"]:
        # The pins are read here, not first: a game without the windows
        # target has none to read.
        pins = fetch.load_pins()
        host.step("setup: llvm-mingw")
        fetch.fetch_mingw(pins, force)
        if host.host_os() == "windows":
            step_nsis(pins, force)
    if ios:
        from . import ios_sdl3

        host.step("setup: SDL3 for iPadOS")
        ios_sdl3.setup_ios(fetch.load_pins(), force)
        host.step("setup: the iOS app icon")
        ios_sdl3.setup_ios_icon(force)
    if not no_toolkit:
        host.step("setup: toolkit")
        toolkit.clone_toolkit()
    cli_dir.checkout_pin()


def step_nsis(pins, force):
    """The pinned NSIS first: a makensis on PATH (2.x, an old 3.x) is a
    stranger to the installer script. Only when the pinned one cannot be
    fetched (a host whose HTTPS checks fail everywhere) does a PATH
    makensis stand in, named so a bad installer can be traced to it."""
    host.step("setup: NSIS")
    try:
        dest = fetch.fetch_nsis(pins, force)
    except CliError as e:
        mk = shutil.which("makensis")
        if not mk:
            raise
        host.say("%s" % e)
        host.say(
            "NSIS: the pinned %s could not be fetched; using %s" % (pins["nsis"]["version"], mk)
        )
        return
    host.say("NSIS: using %s" % os.path.join(dest, "makensis.exe"))


# The needs setup meets by fetching or moving the toolkit: what is generated
# and built on it is judged only after.
TOOLKIT_NEEDS = frozenset(("no toolkit", "toolkit not at the pin", "toolkit line endings"))


def setup_needs(target, system_tools=False):
    """What `setup` would fetch for this target: [] when nothing."""
    needs = []
    if not system_tools:
        for t in ("cmake", "ninja"):
            if not os.path.isfile(os.path.join(host.venv_bin(), t + host.exe_suffix())):
                needs.append("no %s" % t)
    try:
        toolkit.tool_python()
    except CliError:
        needs.append("no tools Python")
    if needs:
        try:
            env.find_uv()
        except CliError:
            needs.append("no uv")
    tk = toolkit.toolkit_dir()
    if not os.path.isdir(os.path.join(tk, "tools")):
        needs.append("no toolkit")
    elif toolkit.off_pin(tk, host.g().m["toolkit"]):
        # Setup moves the clone to the pin. Left behind, a game update
        # compiled its new code against the old toolkit and failed.
        needs.append("toolkit not at the pin")
    elif toolkit.line_endings_unset(tk):
        # A clone an older CLI made under core.autocrlf=true: its CRLF
        # shaders and scripts fail the bundle's LF check.
        needs.append("toolkit line endings")
    if target in ("windows", "steamos", "linux"):
        try:
            fetch.mingw_root()
        except CliError:
            needs.append("no llvm-mingw")
    if target == "windows" and host.host_os() == "windows" and not doctor.makensis_path():
        needs.append("no NSIS")
    return needs


def host_blockers(target, importing=False):
    """What stops this target on this host that setup cannot install, each
    with its one-line fix: [] when nothing. importing: package --dump,
    which puts the XBE in place itself."""
    g = host.g()
    out = []
    if not importing and not os.path.isfile(g.xbe):
        out.append("no %s: %s" % (g.rel(g.xbe), doctor.dump_fix()))
    os_name = host.host_os()
    if target == "macos":
        if os_name != "macos":
            out.append("the macos target needs a macOS host (Apple clang, codesign, hdiutil)")
        elif not os.path.isdir(host.CLT):
            out.append("Command Line Tools: xcode-select --install")
        else:
            missing = doctor.brew_missing()
            if missing:
                out.append("Homebrew: brew install %s" % " ".join(missing))
    if target == "windows" and os_name != "windows" and not doctor.makensis_path():
        out.append("makensis: " + doctor.makensis_hint())
    if target == "android":
        from .android import sdk as android_sdk

        try:
            android_sdk.host_key(os_name)
        except CliError as e:
            out.append(str(e))
    if target == "linux":
        if os_name == "windows":
            out.append("the linux target needs a macOS or Linux host (docker builds its sysroot)")
        else:
            from . import linux_sdk

            _, why = linux_sdk.doctor_lines(toolkit.toolkit_dir())
            if why:
                out.append(why)
    return out
