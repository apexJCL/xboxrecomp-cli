"""<game> android install|push-files|run|stop|logs|screenshot (the Android
port spec, D10): the phone over the pinned adb (platform-tools from
setup --android, else adb on PATH). The serial comes from --serial or
ANDROID_SERIAL; with two devices attached and none named it refuses.

Nothing here uninstalls: an uninstall deletes Android/data/<package>/,
the game files and saves with it. install is always `install -r`, which
the one debug keystore makes possible from any tree."""

import os
import shlex
import shutil
import subprocess
import time

from .. import host
from ..host import CliError
from . import sdk

ACTIVITY = "org.xboxrecomp.host.XbrActivity"


def adb_exe(env=None):
    p = sdk.adb_path(sdk.sdk_root(env))
    if os.path.isfile(p):
        return p
    found = shutil.which("adb")
    if not found:
        raise CliError("no adb: run '%s setup --android'" % host.prog())
    return found


def devices(text):
    """Serials in the `device` state from `adb devices` output."""
    out = []
    for line in (text or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            out.append(parts[0])
    return out


def pick_serial(listed, given):
    """The serial to use: the given one (it must be attached), else the
    only device; refuses none and several."""
    if given:
        if given not in listed:
            raise CliError(
                "device %s is not attached (attached: %s)" % (given, ", ".join(listed) or "none")
            )
        return given
    if not listed:
        raise CliError("no Android device attached (adb devices lists none in the device state)")
    if len(listed) > 1:
        raise CliError(
            "%d devices attached (%s): name one with --serial or ANDROID_SERIAL"
            % (len(listed), ", ".join(listed))
        )
    return listed[0]


def files_dir(package):
    """The app's external files dir as the shell user reaches it."""
    return "/sdcard/Android/data/%s/files" % package


def env_lines(pairs, script=None, script_env="RECOMP_INPUT_SCRIPT"):
    """The xbr.env extra: KEY=value lines (XbrActivity sets each if unset)."""
    lines = []
    for p in pairs or ():
        if "=" not in p or not p.split("=", 1)[0]:
            raise CliError("--env %r: not KEY=value" % p)
        if "\n" in p:
            raise CliError("--env %r: one line per key" % p)
        lines.append(p)
    if script:
        lines.append("%s=%s" % (script_env, script))
    return "\n".join(lines)


def start_cmd(package, env_text, restart=True):
    """The `am start` line for adb shell, quoted for the device's sh (adb
    shell joins its arguments into one command line)."""
    parts = ["am", "start"] + (["-S"] if restart else []) + ["-n", "%s/%s" % (package, ACTIVITY)]
    if env_text:
        parts += ["--es", "xbr.env", env_text]
    return " ".join(shlex.quote(x) for x in parts)


def remote_sizes(text):
    """{relative path: size} from `find ... -type f -exec stat -c '%s %n'`."""
    out = {}
    for line in (text or "").splitlines():
        size, _, path = line.partition(" ")
        if size.isdigit() and path:
            out[path] = int(size)
    return out


def local_sizes(root):
    out = {}
    for d, _, files in os.walk(root, followlinks=True):
        for f in files:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root).replace(os.sep, "/")] = os.path.getsize(p)
    return out


class Device:
    """One attached device; every adb call goes through run (a fake in the
    tests)."""

    def __init__(self, serial=None, env=None, run=subprocess.run, adb=None):
        self.run_ = run
        self.adb = adb or adb_exe(env)
        env = os.environ if env is None else env
        r = self.run_([self.adb, "devices"], capture_output=True, text=True)
        self.serial = pick_serial(devices(r.stdout), serial or env.get("ANDROID_SERIAL"))

    def cmd(self, *args):
        return [self.adb, "-s", self.serial] + list(args)

    def call(self, *args, capture=False, check=True):
        r = self.run_(self.cmd(*args), capture_output=capture, text=capture)
        if check and r.returncode != 0:
            raise CliError("adb %s failed (exit %d)" % (" ".join(args[:2]), r.returncode))
        return r

    def shell(self, line, capture=True, check=False):
        return self.call("shell", line, capture=capture, check=check)


def _package(g):
    return g.m["android"]["package"]


def cmd_install(d, g, a):
    from . import build as android_build

    apk = a.apk or android_build.apk_path(g.build_dir("android"), g.m["android"]["label"])
    if not os.path.isfile(apk):
        raise CliError("no %s: run '%s build android'" % (apk, host.prog()))
    host.say("installing %s on %s (install -r: the app's files stay)" % (apk, d.serial))
    d.call("install", "-r", apk)


def cmd_push_files(d, g, a):
    src = a.source or g.path(g.m["data"]["game_files"])
    if not os.path.isfile(os.path.join(src, "default.xbe")):
        raise CliError("no default.xbe in %s: '%s import' your dump first" % (src, host.prog()))
    remote = files_dir(_package(g)) + "/game_files"
    have = local_sizes(src)
    r = d.shell(
        "cd %s 2>/dev/null && find . -type f -exec stat -c '%%s %%n' {} +" % shlex.quote(remote)
    )
    there = {k[2:] if k.startswith("./") else k: v for k, v in remote_sizes(r.stdout).items()}
    if there == have and not a.force:
        host.say(
            "game files: the %d files on %s match (%s); nothing pushed"
            % (len(have), d.serial, remote)
        )
        return
    host.say(
        "pushing %d files (%.1f GB) to %s:%s"
        % (len(have), sum(have.values()) / 1e9, d.serial, remote)
    )
    d.shell("mkdir -p %s" % shlex.quote(remote), capture=False, check=True)
    d.call("push", src.rstrip("/") + "/.", remote + "/")


def newest_log(d, package):
    r = d.shell("ls -t %s/logs/game-*.log 2>/dev/null | head -n 1" % files_dir(package))
    line = (r.stdout or "").strip().splitlines()
    return line[0].strip() if line else ""


def cmd_run(d, g, a):
    pkg = _package(g)
    before = newest_log(d, pkg)
    env_text = env_lines(a.env, a.script, g.m["input"]["script_env"])
    d.shell(start_cmd(pkg, env_text, restart=not a.no_restart), capture=False, check=True)
    host.say("started %s on %s%s" % (pkg, d.serial, " with:\n" + env_text if env_text else ""))
    if a.seconds <= 0:
        return
    log = ""
    t0 = time.monotonic()
    while time.monotonic() - t0 < 20:
        log = newest_log(d, pkg)
        if log and log != before:
            break
        time.sleep(1)
    if not log or log == before:
        host.say(
            "no new game log yet (the first-run dialog, or a crash: '%s android logs' "
            "and adb logcat -s xbr)" % host.prog()
        )
        return
    host.say("following %s for %d s" % (log, a.seconds))
    try:
        d.run_(d.cmd("shell", "timeout %d tail -f %s" % (a.seconds, shlex.quote(log))))
    except KeyboardInterrupt:
        pass


def cmd_stop(d, g, a):
    d.shell("am force-stop %s" % shlex.quote(_package(g)), capture=False, check=True)


def cmd_logs(d, g, a):
    os.makedirs(a.out, exist_ok=True)
    root = files_dir(_package(g))
    if a.all:
        d.call("pull", root + "/logs/.", a.out)
    else:
        log = newest_log(d, _package(g))
        if not log:
            raise CliError("no game log on %s yet" % d.serial)
        d.call("pull", log, a.out)
        d.call("pull", root + "/logs/xbox_kernel.log", a.out, check=False)
    host.say("logs -> %s" % a.out)


def cmd_screenshot(d, g, a):
    with open(a.out, "wb") as f:
        r = d.run_(d.cmd("exec-out", "screencap", "-p"), stdout=f)
    if r.returncode != 0:
        raise CliError("screencap failed (exit %d)" % r.returncode)
    host.say("screenshot -> %s" % a.out)


ACTIONS = {
    "install": cmd_install,
    "push-files": cmd_push_files,
    "run": cmd_run,
    "stop": cmd_stop,
    "logs": cmd_logs,
    "screenshot": cmd_screenshot,
}


def configure(p):
    p.add_argument("--serial", help="the device (default ANDROID_SERIAL, else the only one)")
    sub = p.add_subparsers(dest="action", metavar="action")
    sub.required = True
    i = sub.add_parser("install", description="adb install -r the APK build android made")
    i.add_argument("--apk", help="another APK")
    f = sub.add_parser(
        "push-files",
        description="adb push the imported game_files/ to the app's files/game_files "
        "(skipped when every file and size already matches)",
    )
    f.add_argument("--source", help="another game_files folder")
    f.add_argument("--force", action="store_true", help="push even when the sizes match")
    r = sub.add_parser(
        "run",
        description="start the app (am start -S), then follow the new game log",
    )
    r.add_argument("--env", action="append", metavar="K=V", help="a key for this run (repeat)")
    r.add_argument("--script", help="the input script (e.g. @attract)")
    r.add_argument("--seconds", type=int, default=0, help="follow the game log this long")
    r.add_argument("--no-restart", action="store_true", help="bring it forward, no -S")
    sub.add_parser("stop", description="am force-stop the app")
    lg = sub.add_parser("logs", description="adb pull the newest game log (and the kernel log)")
    lg.add_argument("out", help="a folder outside any repo (runs/...)")
    lg.add_argument("--all", action="store_true", help="every log in files/logs")
    s = sub.add_parser("screenshot", description="adb exec-out screencap -p")
    s.add_argument("out", help="the PNG to write")


def run_command(a, device=None):
    g = host.g()
    if "android" not in g.m["build"]["targets"]:
        raise CliError("game.toml's build.targets has no android")
    d = device or Device(a.serial)
    ACTIONS[a.action](d, g, a)
    return 0
