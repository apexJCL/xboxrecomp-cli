"""<game> android devices|install|push-files|run|stop|logs|screenshot (the
Android port spec, D10; devices --json for the wizard, android-build-anywhere
D7): the phone over the pinned adb (platform-tools from
setup --android, else adb on PATH). The serial comes from --serial or
ANDROID_SERIAL; with two devices attached and none named it refuses.

Nothing here uninstalls: an uninstall deletes Android/data/<package>/,
the game files and saves with it. install is always `install -r`, which
the one debug keystore makes possible from any tree."""

import json
import os
import posixpath
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from .. import host
from ..host import CliError
from . import sdk

ACTIVITY = "org.xboxrecomp.host.XbrActivity"

# push-files sends the changed files one by one up to this many, else the
# whole folder in one adb push.
FEW = 64


def server_address(env=None):
    """(host, port) of the adb server a client would use:
    ADB_SERVER_SOCKET=tcp:HOST:PORT, else ANDROID_ADB_SERVER_PORT on
    localhost, else 5037."""
    env = os.environ if env is None else env
    sock = env.get("ADB_SERVER_SOCKET", "")
    if sock.startswith("tcp:"):
        h, _, p = sock[4:].rpartition(":")
        if p.isdigit():
            return (h or "127.0.0.1", int(p))
    port = env.get("ANDROID_ADB_SERVER_PORT", "")
    return ("127.0.0.1", int(port) if port.isdigit() else 5037)


def server_version(addr, connect=socket.create_connection):
    """The running server's protocol version (host:version), or None when
    none answers. Asking it changes nothing on the server."""
    try:
        with connect(addr, timeout=3) as s:
            s.sendall(b"000chost:version")
            head = b""
            while len(head) < 12:
                b = s.recv(12 - len(head))
                if not b:
                    break
                head += b
    except OSError:
        return None
    if head[:4] != b"OKAY":
        return None
    try:
        return int(head[8:12], 16)
    except ValueError:
        return None


CLIENT_VERSION = re.compile(r"Debug Bridge version \d+\.\d+\.(\d+)")


def client_version(exe, run=subprocess.run):
    """The server protocol an adb client speaks (`adb version`: 1.0.41 is
    41), or None. `adb version` never contacts the server."""
    try:
        r = run([exe, "version"], capture_output=True, text=True, errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    m = CLIENT_VERSION.search(r.stdout or "")
    return int(m.group(1)) if m else None


def adb_exe(env=None, run=subprocess.run, which=shutil.which, running=None):
    """The adb to run: setup's platform-tools, else adb on PATH. An adb
    server already running (Android Studio's, a phone tool's) is never
    replaced: a client of another version kills and restarts the server
    when it connects, so with one up, the adb that speaks its version is
    taken (ours, else PATH's), and with none such this refuses."""
    ours = sdk.adb_path(sdk.sdk_root(env))
    cands = [p for p in (ours if os.path.isfile(ours) else None, which("adb")) if p]
    if not cands:
        raise CliError("no adb: run '%s setup --android'" % host.prog())
    if running is None:
        running = server_version(server_address(env))
    if running is None:
        return cands[0]
    for c in cands:
        if client_version(c, run) == running:
            return c
    raise CliError(
        "an adb server (version %d) is already running, and no adb here speaks its "
        "version (%s): connecting would restart it. Close the program that runs it "
        "(Android Studio, a phone manager), or put its adb on PATH" % (running, ", ".join(cands))
    )


def devices(text):
    """Serials in the `device` state from `adb devices` output."""
    out = []
    for line in (text or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            out.append(parts[0])
    return out


def device_rows(text):
    """Every attached device from `adb devices -l`, whatever its state:
    [{"serial", "state", "model"}]. A state can be two words ("no
    permissions"); the rest of the line is key:value pairs."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith(("List of devices", "*")):
            continue
        parts = line.split()
        serial, rest = parts[0], parts[1:]
        state_words = []
        while rest and ":" not in rest[0]:
            state_words.append(rest.pop(0))
        info = dict(p.split(":", 1) for p in rest if ":" in p)
        model = info.get("model", "").replace("_", " ")
        # "no permissions (...; see [http://...])" carries its own words.
        state = " ".join(state_words)
        if state.startswith("no permissions"):
            state = "no permissions"
        out.append({"serial": serial, "state": state, "model": model})
    return out


# A server that has just started lists a phone as connecting or
# authorizing, or not at all, for its first moments: with a fresh server
# the listing is asked again for this long before it counts.
SETTLE_S = 5.0
SETTLING = ("connecting", "authorizing")


def settled(rows):
    return bool(rows) and not any(r["state"] in SETTLING for r in rows)


def list_devices(adb=None, run=subprocess.run, env=None, settle=0.0, sleep=time.sleep):
    """{"adb", "devices"}: the devices adb sees (its server is started if it
    is not running). settle: seconds to keep asking while the list is empty
    or a device is still connecting (a server this command started)."""
    exe = adb or adb_exe(env)
    waited = 0.0
    while True:
        r = run([exe, "devices", "-l"], capture_output=True, text=True, errors="replace")
        if r.returncode != 0:
            raise CliError(
                "adb devices failed (exit %d): %s" % (r.returncode, (r.stderr or "").strip())
            )
        rows = device_rows(r.stdout)
        if settled(rows) or waited >= settle:
            return {"adb": exe, "devices": rows}
        sleep(0.5)
        waited += 0.5


def cmd_devices(a, run=subprocess.run, settle=0.0):
    doc = list_devices(run=run, settle=settle)
    if a.json:
        print(json.dumps(doc))
        return
    host.say("adb: %s" % doc["adb"])
    if not doc["devices"]:
        host.say("no device attached")
    for d in doc["devices"]:
        host.say("%s  %s%s" % (d["serial"], d["state"], "  " + d["model"] if d["model"] else ""))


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

    def __init__(self, serial=None, env=None, run=subprocess.run, adb=None, settle=0.0):
        self.run_ = run
        self.adb = adb or adb_exe(env)
        env = os.environ if env is None else env
        doc = list_devices(self.adb, run, settle=settle)
        listed = [r["serial"] for r in doc["devices"] if r["state"] == "device"]
        waiting = [r["serial"] for r in doc["devices"] if r["state"] == "unauthorized"]
        try:
            self.serial = pick_serial(listed, serial or env.get("ANDROID_SERIAL"))
        except CliError as e:
            if waiting:
                raise CliError(
                    "%s; %s waits for USB debugging to be allowed: unlock the phone, tick "
                    '"Always allow from this computer" and tap Allow' % (e, ", ".join(waiting))
                ) from e
            raise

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


MANIFEST = "xbr-push.json"


def local_manifest(root):
    """{relative path: [size, sha256]} of every file under root."""
    out = {}
    for rel, size in sorted(local_sizes(root).items()):
        p = os.path.join(root, *rel.split("/"))
        out[rel] = [size, host.sha256_path(p)]
    return out


def read_manifest(text):
    """The phone's manifest from its JSON text, or None when it is missing
    or unreadable (then the whole folder is pushed)."""
    try:
        doc = json.loads(text or "")
    except ValueError:
        return None
    files = doc.get("files") if isinstance(doc, dict) else None
    if not isinstance(files, dict):
        return None
    return {k: list(v) for k, v in files.items() if isinstance(v, list) and len(v) == 2}


def changed_files(have, there_sizes, manifest):
    """The local files the phone lacks or holds otherwise: by size from the
    phone's listing, by content from the manifest the last push left (a
    file changed at the same size shows only there). None: no manifest,
    so nothing on the phone is known by content."""
    if manifest is None:
        return None
    return sorted(
        k
        for k, (size, sha) in have.items()
        if there_sizes.get(k) != size or manifest.get(k) != [size, sha]
    )


def cmd_push_files(d, g, a):
    src = a.source or g.path(g.m["data"]["game_files"])
    if not os.path.isfile(os.path.join(src, "default.xbe")):
        raise CliError("no default.xbe in %s: '%s import' your dump first" % (src, host.prog()))
    files = files_dir(_package(g))
    remote = files + "/game_files"
    have = local_manifest(src)
    r = d.shell(
        "cd %s 2>/dev/null && find . -type f -exec stat -c '%%s %%n' {} +" % shlex.quote(remote)
    )
    there = {k[2:] if k.startswith("./") else k: v for k, v in remote_sizes(r.stdout).items()}
    manifest = None if a.force else read_manifest(d.shell("cat %s/%s" % (files, MANIFEST)).stdout)
    changed = changed_files(have, there, manifest)
    if changed == []:
        host.say(
            "game files: the %d files on %s match by content (%s); nothing pushed"
            % (len(have), d.serial, remote)
        )
        return
    # The manifest says what a finished push left: it goes first, so an
    # interrupted push leaves none and the next one sends the whole folder.
    d.shell("rm -f %s/%s" % (files, MANIFEST), capture=False, check=True)
    if changed is not None and there and len(changed) <= FEW:
        # The phone has the game already and a few files differ (two
        # imports write their own .xbr-dump.json and analysis): those
        # alone, not the whole 1 GB again (the PC run re-sent it all).
        host.say("pushing %d changed file(s) to %s:%s" % (len(changed), d.serial, remote))
        for rel in changed:
            dest = remote + "/" + rel
            d.shell("mkdir -p %s" % shlex.quote(posixpath.dirname(dest)), capture=False, check=True)
            d.call("push", os.path.join(os.path.normpath(src), *rel.split("/")), dest)
    else:
        total = sum(v[0] for v in have.values())
        host.say("pushing %d files (%.1f GB) to %s:%s" % (len(have), total / 1e9, d.serial, remote))
        d.shell("mkdir -p %s" % shlex.quote(remote), capture=False, check=True)
        # The folder's contents, in the host's own path form (adb on
        # Windows takes a backslash path ending in \.).
        d.call("push", os.path.join(os.path.normpath(src), "."), remote + "/")
    # What is on the phone now, by content, for the next push. It sits
    # beside game_files/, never in it, so the game never sees it.
    with tempfile.TemporaryDirectory() as t:
        p = os.path.join(t, MANIFEST)
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"schema": 1, "files": have}, f)
        d.call("push", p, files + "/" + MANIFEST)


def newest_log(d, package):
    r = d.shell("ls -t %s/logs/game-*.log 2>/dev/null | head -n 1" % files_dir(package))
    line = (r.stdout or "").strip().splitlines()
    return line[0].strip() if line else ""


def debuggable(dumpsys):
    """Whether `dumpsys package` says the installed app is debuggable (its
    flags=[ ... DEBUGGABLE ... ] line); None when it names no flags."""
    m = re.search(r"^\s*(?:pkgF|f)lags=\[([^\]]*)\]", dumpsys or "", re.M)
    return None if m is None else "DEBUGGABLE" in m.group(1).split()


def cmd_run(d, g, a):
    pkg = _package(g)
    before = newest_log(d, pkg)
    env_text = env_lines(a.env, a.script, g.m["input"]["script_env"])
    if env_text and debuggable(d.shell("dumpsys package %s" % shlex.quote(pkg)).stdout) is False:
        # XbrActivity drops the extra on a release APK (any app could send
        # it), so the run would go ahead without the keys.
        host.say(
            "WARNING: %s is a release build: it ignores --env and --script; "
            "'%s build android --debuggable' and install that" % (pkg, host.prog())
        )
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
    p.add_argument(
        "--keep-server",
        action="store_true",
        help="leave an adb server this command starts running and record it in the build "
        "folder (the build wizard keeps one for its session, then runs stop-server)",
    )
    sub = p.add_subparsers(dest="action", metavar="action")
    sub.required = True
    sub.add_parser(
        "stop-server",
        description="adb kill-server, only for a server a --keep-server command started "
        "(recorded in the build folder); for the build wizard, which runs it on close",
    )
    dv = sub.add_parser(
        "devices", description="the attached devices and their states (adb devices -l)"
    )
    dv.add_argument("--json", action="store_true", help="as JSON (the build wizard reads it)")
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


# A server a --keep-server command started is recorded here (its
# address), in the build folder, so stop-server stops only a server these
# commands started, never Android Studio's or another tool's.
MARKER = ".xbr-adb-server"


def marker_path(g):
    return os.path.join(g.build_dir("android"), MARKER)


def addr_text(addr):
    return "%s:%d" % addr


# A record from before a reboot names a server that is gone: one up on
# that address now is someone else's. Boot times are compared within this
# many seconds (Windows' is derived from the uptime, so it drifts a little).
BOOT_SLACK_S = 120


def boot_time(run=subprocess.run):
    """When this computer booted, in epoch seconds, or None."""
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/stat", encoding="ascii") as f:
                for line in f:
                    if line.startswith("btime "):
                        return int(line.split()[1])
        elif sys.platform == "darwin":
            out = run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True).stdout
            m = re.search(r"sec = (\d+)", out or "")
            return int(m.group(1)) if m else None
        elif sys.platform == "win32":
            import ctypes

            ticks = ctypes.windll.kernel32.GetTickCount64
            ticks.restype = ctypes.c_uint64
            return int(time.time() - ticks() / 1000)
    except (OSError, ValueError, AttributeError):
        pass
    return None


def marker_text(addr, boot):
    # "by": the writer, so a record another command rewrote (same address,
    # same boot) never reads as the one stop-server read.
    text = addr_text(addr) + "\n"
    if boot is not None:
        text += "boot %d\n" % boot
    return text + "by %d %d\n" % (os.getpid(), time.time_ns())


def remove_if_unchanged(path, text):
    """Delete the record only if it still reads text: a command of a
    second wizard may have recorded its own server meanwhile."""
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() != text:
                return
        os.remove(path)
    except OSError:
        pass


def write_marker(g, addr):
    try:
        os.makedirs(os.path.dirname(marker_path(g)), exist_ok=True)
        with open(marker_path(g), "w", encoding="utf-8") as f:
            f.write(marker_text(addr, boot_time()))
    except OSError:
        pass


def same_boot(recorded, now):
    return recorded is None or now is None or abs(recorded - now) <= BOOT_SLACK_S


def stop_server(g, addr, env=None):
    """android stop-server: adb kill-server only when the marker names
    this address (a server a --keep-server command started), then the
    marker goes. A marker for another address is left alone."""
    path = marker_path(g)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return
    lines = text.splitlines()
    named = lines[0].strip() if lines else ""
    fields = dict(line.split(" ", 1) for line in lines[1:] if " " in line)
    boot = fields.get("boot", "")
    boot = int(boot) if boot.isdigit() else None
    if not same_boot(boot, boot_time()):
        # The computer rebooted since: our server died with it.
        remove_if_unchanged(path, text)
        return
    if named != addr_text(addr):
        host.say(
            "adb server: %s was started for %s, not %s; left running"
            % (path, named, addr_text(addr))
        )
        return
    try:
        if server_version(addr) is not None:
            subprocess.run([adb_exe(env), "kill-server"], capture_output=True)
    except (CliError, OSError):
        pass
    remove_if_unchanged(path, text)


def run_command(a, device=None, env=None):
    g = host.g()
    addr = server_address(env)
    if a.action == "stop-server":
        stop_server(g, addr, env)
        return 0
    if "android" not in g.m["build"]["targets"]:
        raise CliError("game.toml's build.targets has no android")
    # A server this command starts (adb starts one on first use) is ours
    # to stop when it is done: left running, its adb.exe stays locked and
    # the build folder cannot be deleted on Windows. A server that was
    # already up is someone else's and is never stopped.
    started = device is None and server_version(addr) is None
    settle = SETTLE_S if started else 0.0
    keep = getattr(a, "keep_server", False)
    if started and keep:
        # Recorded before the action starts the server: a command killed
        # outright (the wizard's cancel is taskkill /T /F on Windows) runs
        # no finally, and its server would outlive it unrecorded, keeping
        # adb.exe locked. stop-server drops a record whose server is down.
        write_marker(g, addr)
    try:
        if a.action == "devices":
            cmd_devices(a, settle=settle)
            return 0
        d = device or Device(a.serial, settle=settle)
        ACTIONS[a.action](d, g, a)
        return 0
    finally:
        if started and keep:
            # Kept for the wizard's session: the marker lets its
            # stop-server stop this server, and only this one.
            try:
                if server_version(addr) is not None:
                    write_marker(g, addr)
            except OSError:
                pass
        if started and not keep:
            # Never in place of the command's own error. Between the start
            # and this stop another tool could have begun using the server
            # (it would see one up and connect); it then loses it, as it
            # would on any adb kill-server.
            try:
                if server_version(addr) is not None:
                    subprocess.run([adb_exe(env), "kill-server"], capture_output=True)
            except (CliError, OSError):
                pass
