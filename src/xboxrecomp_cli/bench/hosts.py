"""A native Windows bench host (BENCH_HOST_OS=windows): Windows 11 with the
OpenSSH server, whose login shell is cmd.exe. No bash, rsync, flock or
Proton there, so the host side is PowerShell (host/windows/*.ps1): copied
once per digest to <BENCH_DIR>/.xbr/host/<digest>/ by scp, each run given
a JSON params file instead of shell assignments, and its files pulled with
sftp batches. The POSIX host's paths in bench/__init__.py, golden.py and
ship.py are untouched; they call here only when cfg.windows.

Paths here are drive paths with / (config.windows_paths): scp takes
D:/x, sftp names the same file /D:/x, and the game is handed D:\\x."""

import contextlib
import hashlib
import json
import os
import posixpath
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

from . import ship as ship_mod
from .config import LOCK_DENIED_RC
from .remote import KEEPALIVE, BenchError, env_split, ssh_bin

WIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "host", "windows")
SCRIPTS = (
    "build.ps1",
    "hold_lock.ps1",
    "launch.ps1",
    "prune_frames.ps1",
    "run_game.ps1",
    "ship.ps1",
)

# RECOMP_TRACE and RECOMP_DEBUG are lists: a scenario's pins and BENCH_ENV
# each add their keys (docs/env.md) instead of the last one winning, as
# run_game.sh joins them.
LIST_KEYS = ("RECOMP_TRACE", "RECOMP_DEBUG")

# What a Windows host cannot do, and why: the verbs left are run, golden,
# logs, build and sync (both local), all, shell and integrate.
REFUSED = {
    "setup": "nothing to set up: the host only runs what this machine built (no box, no Proton)",
    "tests": "the toolkit's Proton ctests need a POSIX host",
    "pacing": "pacing reads Proton's timings; not ported to a Windows host",
    "gc": "gc's host scripts are bash; clear BENCH_DIR's run directories by hand",
    "doctor": "doctor's checks are bash; `bench shell` opens the host",
    "symbolize": "symbolize runs llvm-symbolizer on the host; not installed on a Windows host",
}

# check_run_end's word for a run that reached its limit (timeout's code on
# the POSIX host): the game exits 0 itself at RECOMP_WINDOW_QUIT_AFTER, and
# a backstop kill past the limit reads the same, as a Deck timeout does.
TIMED_OUT_RC = 124
# held_lock's lease on hold_lock.ps1: a '.' every HOLD_BEAT_S while the
# block runs, an 'x' at its end. The holder gives the lock up after
# HOLD_LEASE_S without a byte (this process dead, the Mac asleep) or
# HOLD_MAX_S in all (a seed ship takes minutes), and the controller drops
# the ssh session when the holder has not exited HOLD_RELEASE_S after.
HOLD_MAX_S = 1800
HOLD_LEASE_S = 60
HOLD_BEAT_S = 10
HOLD_RELEASE_S = 60
# hold_lock.ps1's exits: the lock let go on the lease or max_s (the block
# went on unlocked), and a stdin it cannot poll (before any lock).
HOLD_LAPSED_RC = 78
HOLD_NO_PIPE_RC = 79


def refusal(cmd):
    why = REFUSED.get(cmd)
    return "%s: not on a Windows host (BENCH_HOST_OS=windows): %s" % (cmd, why) if why else None


def win_path(p):
    """The game's spelling of a host path."""
    return p.replace("/", "\\")


def sftp_path(p):
    """sftp names a Windows drive path /D:/..., scp takes D:/..."""
    return p if p.startswith("/") else "/" + p


def ps_quote(s):
    """A PowerShell single-quoted literal."""
    return "'" + s.replace("'", "''") + "'"


def script_digest():
    h = hashlib.sha256()
    for name in SCRIPTS:
        with open(os.path.join(WIN_DIR, name), "rb") as f:
            h.update(name.encode() + b"\0" + f.read() + b"\0")
    return h.hexdigest()[:16]


def env_words(env_text):
    """({key: value}, {list key: [values]}) of the raw GAME_ENV text, split
    into the words run_game.sh is given too (remote.env_split); a later key
    wins, a list key adds."""
    out, lists = {}, {k: [] for k in LIST_KEYS}
    for w in env_split(env_text):
        if "=" not in w:
            continue
        k, v = w.split("=", 1)
        if k in lists:
            lists[k].append(v)
        else:
            out[k] = v
    return out, lists


# bench golden's host paths (golden.ship_seeds): RECOMP_HDD_DIR=@seed:DIR,
# an hdd tree run_game.ps1 copies into the run, and a pad script file,
# RECOMP_PAD_SCRIPT=@seed:FILE or RECOMP_DEBUG's pad_script=@seed:FILE,
# which the game reads where it is.
SEED = "@seed:"
PAD_KEY = "pad_script=" + SEED


def seed_files(env_text):
    """(hdd seed dir or "", [pad script files]) the env names by @seed:,
    for run_game.ps1 to copy and check."""
    out, lists = env_words(env_text)
    hdd = out.get("RECOMP_HDD_DIR", "")
    pads = []
    if out.get("RECOMP_PAD_SCRIPT", "").startswith(SEED):
        pads.append(out["RECOMP_PAD_SCRIPT"][len(SEED) :])
    for v in lists["RECOMP_DEBUG"]:
        pads += [x[len(PAD_KEY) :] for x in v.split(",") if x.startswith(PAD_KEY)]
    return (hdd[len(SEED) :] if hdd.startswith(SEED) else ""), pads


def seed_pad(item):
    """One RECOMP_DEBUG list item with pad_script=@seed:FILE as the @file
    the runtime opens (a drive path; run_game.sh's is Wine's Z:)."""
    return ",".join(
        "pad_script=@" + win_path(x[len(PAD_KEY) :]) if x.startswith(PAD_KEY) else x
        for x in item.split(",")
    )


def game_env(env_text, log_dir, game_files, frames, timeout, cache_dir=None):
    """[(key, value)] the game starts with: the raw GAME_ENV text split as
    run_game.sh's bash splits it, the list keys joined, @run and @seed:
    resolved to this run's log dir and the shipped seeds and the bench's
    own keys added, every path in the game's spelling.
    RECOMP_WINDOW_QUIT_AFTER makes the game end itself at the limit (no
    SIGINT on Windows); the controller's kill is only the backstop.
    cache_dir: the base's shader cache (RECOMP_DXBC_CACHE)."""
    out, lists = env_words(env_text)
    log = win_path(log_dir)
    if out.get("RECOMP_SAVE_DIR") == "@run":
        out["RECOMP_SAVE_DIR"] = log + "\\save"
    # An hdd seed: run_game.ps1 copies it to the run's hdd\, the disk and
    # the save dir both, over any save dir set (as run_game.sh does): a
    # save dir of the run's own would boot on an empty save.
    if out.get("RECOMP_HDD_DIR", "").startswith(SEED):
        out["RECOMP_HDD_DIR"] = out["RECOMP_SAVE_DIR"] = log + "\\hdd"
    if out.get("RECOMP_PAD_SCRIPT", "").startswith(SEED):
        out["RECOMP_PAD_SCRIPT"] = "@" + win_path(out["RECOMP_PAD_SCRIPT"][len(SEED) :])
    lists["RECOMP_DEBUG"] = [seed_pad(v) for v in lists["RECOMP_DEBUG"]]
    if out.get("RECOMP_FB_DUMP") == "@run":
        del out["RECOMP_FB_DUMP"]
        lists["RECOMP_DEBUG"].append("fb_dump=%s\\frames\\f" % log)
    if frames == "1":
        lists["RECOMP_DEBUG"].append("d3d11_dump=%s\\frames\\" % log)
    for k in LIST_KEYS:
        if lists[k]:
            out[k] = ",".join(lists[k])
    out["RECOMP_STDIO_LOG"] = log + "\\game-stdio.log"
    # A fresh emulated disk per run: the default is the player's own, one per
    # title (%LOCALAPPDATA%\xboxrecomp\<title id>, copied once from the shared
    # %LOCALAPPDATA%\xboxrecomp root), which no Wine prefix stands in for here.
    out.setdefault("RECOMP_HDD_DIR", log + "\\hdd")
    # The shader cache defaults to the HDD dir, which would make every run
    # compile cold; a Deck run keeps its prefix's cache warm. Compile
    # stalls shift wall time against flips, and wall-time content (a
    # title's rotation) with it, so the PC keeps one cache per base.
    if cache_dir:
        out.setdefault("RECOMP_DXBC_CACHE", win_path(cache_dir))
    out.setdefault("RECOMP_GAME_FILES", win_path(game_files))
    if timeout:
        out["RECOMP_WINDOW_QUIT_AFTER"] = str(timeout)
    return sorted(out.items())


def tree_digest(path):
    """sha256 over a file's bytes, or a directory's relative names and
    file bytes in walk order (sorted): what send_seed compares."""
    h = hashlib.sha256()
    if os.path.isfile(path):
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    for d, dirs, files in os.walk(path):
        dirs.sort()
        rel = os.path.relpath(d, path).replace(os.sep, "/")
        h.update(b"d\0" + rel.encode() + b"\0")
        for n in sorted(files):
            h.update(b"f\0" + n.encode() + b"\0")
            with open(os.path.join(d, n), "rb") as f:
                for chunk in iter(lambda f=f: f.read(1 << 20), b""):
                    h.update(chunk)
    return h.hexdigest()


def sftp_batch(pairs):
    """An sftp -b batch getting each (remote, local dir); a leading - lets
    the batch go on past a file the run did not write. A trailing /* stays
    outside the quotes: sftp escapes a glob inside them, which then matches
    only a file named *."""

    def arg(r):
        r = sftp_path(r)
        return '"%s/"*' % r[:-2] if r.endswith("/*") else '"%s"' % r

    return "".join('-get %s "%s/"\n' % (arg(r), d) for r, d in pairs)


class WindowsHost:
    """target and base: the ssh target and the directory its scripts live
    under, BENCH_HOST and BENCH_DIR unless given (a build host's are
    BENCH_BUILD_HOST and BENCH_BUILD_DIR: bench/buildhost.py)."""

    def __init__(self, b, target=None, base=None):
        self.b = b
        self.c = b.cfg
        self.target = target or self.c.host
        self.base = base or self.c["BENCH_DIR"]
        self._scripts = None

    # transport
    def _run(self, argv, capture=False):
        sys.stdout.flush()
        # No stdin: the host scripts read their params file, and an ssh
        # left on this terminal's stdin would swallow what is typed next.
        r = subprocess.run(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if capture else None
        )
        return r.returncode, (r.stdout.decode(errors="replace") if capture else "")

    def ssh(self, cmd, capture=False):
        """ssh HOST CMD; cmd.exe reads CMD."""
        return self._run(
            [ssh_bin()] + ["-o", "BatchMode=yes"] + KEEPALIVE + [self.target, cmd], capture=capture
        )

    def powershell(self, command, capture=False):
        return self.ssh(
            'powershell -NoProfile -NonInteractive -Command "%s"' % command, capture=capture
        )

    def scp(self, files, dest_dir, recursive=False):
        return self._run(self._scp_argv(files, "%s:%s/" % (self.target, dest_dir), recursive))[0]

    def _scp_argv(self, files, target, recursive=False):
        s = shutil.which("scp")
        if not s:
            raise BenchError("no scp on PATH; install the OpenSSH client")
        r = ["-r"] if recursive else []
        return [s, "-q"] + r + ["-o", "BatchMode=yes"] + KEEPALIVE + list(files) + [target]

    def sftp(self, batch):
        s = shutil.which("sftp")
        if not s:
            raise BenchError("no sftp on PATH; install the OpenSSH client")
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".sftp", delete=False) as f:
            f.write(batch)
        try:
            argv = [s, "-q", "-o", "BatchMode=yes"] + KEEPALIVE + ["-b", f.name, self.target]
            r = subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        finally:
            os.remove(f.name)
        return r.returncode, r.stderr.decode(errors="replace")

    def send_seed(self, src, dst):
        """bench golden's hdd seed (a directory) or pad script (a file) at
        src made dst on the host, by scp: rsync's role on a POSIX host.
        dst's sha256 (tree_digest) sits beside it in dst.sha256, written
        last, so an unchanged seed is not sent again and a half-sent one
        is sent whole. The seed goes to dst.part first and replaces dst
        only once it is whole: a delete that fails (a handle held by
        Defender, the indexer or a game) stops the send, never leaving
        old files under a new marker. ReadOnly is cleared on what arrived:
        the fixture is kept read-only here, and the next replace or
        cleanup would fail on it. Returns 0, or the first failing step's
        exit code (4: an old copy could not be removed)."""
        digest = tree_digest(src)
        marker = dst + ".sha256"
        part = dst + ".part"
        is_dir = os.path.isdir(src)
        rc, _ = self.powershell(
            "$ErrorActionPreference = 'Stop'; $m = %s; $d = %s; $t = %s; "
            "if ((Test-Path -LiteralPath $d) -and (Test-Path -LiteralPath $m) -and "
            "(Get-Content -Raw -LiteralPath $m).Trim() -eq %s) { exit 0 }; "
            "if (Test-Path -LiteralPath $m) { Remove-Item -Force -LiteralPath $m }; "
            "if (Test-Path -LiteralPath $t) { Remove-Item -Recurse -Force -LiteralPath $t }; "
            "if (Test-Path -LiteralPath $t) { Write-Host ('golden: cannot remove ' + $t); exit 4 }; "
            "New-Item -ItemType Directory -Force -Path %s | Out-Null; exit 3"
            % (
                ps_quote(marker),
                ps_quote(dst),
                ps_quote(part),
                ps_quote(digest),
                ps_quote(part if is_dir else posixpath.dirname(dst)),
            )
        )
        if rc == 0:
            self.b.say("golden: %s:%s is current" % (self.target, dst))
            return 0
        if rc != 3:
            return rc or 1
        if is_dir:
            # Each entry, not src itself: scp -r of a directory into an
            # existing one nests it.
            names = sorted(os.listdir(src))
            sent = not names or not self.scp(
                [os.path.join(src, n) for n in names], part, recursive=True
            )
        else:
            sent = not self._run(self._scp_argv([src], "%s:%s" % (self.target, part)))[0]
        if not sent:
            # Under the lock (golden.seed_lock), so this part is ours: what
            # arrived goes now rather than at the next send's check.
            self.powershell(
                "$t = %s; if (Test-Path -LiteralPath $t) { Remove-Item -Recurse -Force "
                "-LiteralPath $t -ErrorAction SilentlyContinue }" % ps_quote(part)
            )
            return 1
        rc, _ = self.powershell(
            "$ErrorActionPreference = 'Stop'; $m = %s; $d = %s; $t = %s; "
            "Get-ChildItem -Recurse -Force -File -LiteralPath $t | "
            "Where-Object { $_.IsReadOnly } | ForEach-Object { $_.IsReadOnly = $false }; "
            "if (Test-Path -LiteralPath $d) { Remove-Item -Recurse -Force -LiteralPath $d }; "
            "if (Test-Path -LiteralPath $d) { Write-Host ('golden: cannot remove ' + $d); exit 4 }; "
            "Move-Item -LiteralPath $t -Destination $d; "
            "Set-Content -Encoding ASCII -LiteralPath $m %s"
            % (ps_quote(marker), ps_quote(dst), ps_quote(part), ps_quote(digest))
        )
        return rc

    # host scripts
    def scripts(self):
        """The host's copy of host/windows, sent once per digest (a changed
        script gets a new directory, so a run never mixes two versions)."""
        if self._scripts:
            return self._scripts
        d = "%s/.xbr/host/%s" % (self.base, script_digest())
        # The params dir every time: removed by hand, it would fail each
        # later ps() while digest.txt still says the copy is whole.
        rc, _ = self.powershell(
            "New-Item -ItemType Directory -Force -Path %s | Out-Null; "
            "if (Test-Path -LiteralPath %s) { exit 0 }; "
            "New-Item -ItemType Directory -Force -Path %s | Out-Null; exit 3"
            % (ps_quote(self.params_dir()), ps_quote(d + "/digest.txt"), ps_quote(d))
        )
        if rc == 3:
            with tempfile.TemporaryDirectory() as t:
                digest = os.path.join(t, "digest.txt")
                with open(digest, "w", encoding="utf-8") as f:
                    f.write(script_digest() + "\n")
                # digest.txt last: its presence says the copy is whole.
                if self.scp([os.path.join(WIN_DIR, n) for n in SCRIPTS], d) or self.scp(
                    [digest], d
                ):
                    raise BenchError("could not copy the host scripts to %s:%s" % (self.target, d))
        elif rc:
            raise BenchError(
                "ssh %s: PowerShell failed (exit %d); is it a Windows host?" % (self.target, rc)
            )
        self._scripts = d
        return d

    def params_dir(self):
        return "%s/.xbr/params" % self.base

    def ps(self, name, params, capture=False):
        """Run host/windows/NAME with PARAMS (a dict, sent as a JSON file
        the script reads and removes)."""
        return self.ssh(self.ps_command(name, params), capture=capture)

    def ps_command(self, name, params):
        """The host command line that runs NAME on PARAMS, sent first."""
        d = self.scripts()
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "%s-%d-%d.json" % (name[:-4], os.getpid(), time.time_ns()))
            with open(p, "w", encoding="utf-8") as f:
                json.dump(params, f, indent=1)
            if self.scp([p], self.params_dir()):
                raise BenchError("could not send %s's params to %s" % (name, self.target))
            remote = "%s/%s" % (self.params_dir(), os.path.basename(p))
        return (
            'powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%s/%s" -Params "%s"'
            % (d, name, remote)
        )

    @contextlib.contextmanager
    def held_lock(self, what, max_s=HOLD_MAX_S):
        """The host's bench lock (BENCH_LOCK, run_game.ps1's) held while the
        block runs, by hold_lock.ps1 over one ssh session: it says
        `@xbr-status locked` once it has the lock and keeps it while this
        renews its lease on stdin, for MAX_S seconds at most. The lease, not
        just stdin's end, lets a half-open session (the Mac asleep) go too."""
        c = self.c
        cmd = self.ps_command(
            "hold_lock.ps1",
            {
                "lock": c["BENCH_LOCK"],
                "owner": "bench %s %s %s" % (c.game.slug, what, socket.gethostname()),
                "max_s": max_s,
                "lease_s": HOLD_LEASE_S,
            },
        )
        sys.stdout.flush()
        p = subprocess.Popen(
            [ssh_bin(), "-o", "BatchMode=yes"] + KEEPALIVE + [self.target, cmd],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )

        def tell(word):
            # False once the session is gone: the holder then ends itself.
            try:
                p.stdin.write(word)
                p.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

        def show():
            # The holder's lines as they come, so a lapse shows during the
            # block, not after it.
            for line in p.stdout:
                sys.stdout.write(line.decode(errors="replace"))
                sys.stdout.flush()

        done = beater = reader = None
        failed = False
        try:
            for line in p.stdout:
                text = line.decode(errors="replace")
                if text.strip() == "@xbr-status locked":
                    break
                sys.stdout.write(text)
                sys.stdout.flush()
            else:
                rc = p.wait()
                if rc == 75:
                    raise BenchError("%s: %s was held for an hour" % (what, c["BENCH_LOCK"]))
                if rc == LOCK_DENIED_RC:
                    raise BenchError(
                        "%s: %s cannot be created on the host (access denied)"
                        % (what, c["BENCH_LOCK"])
                    )
                if rc == HOLD_NO_PIPE_RC:
                    raise BenchError(
                        "%s: hold_lock.ps1's stdin is not a pipe, so it cannot keep %s"
                        % (what, c["BENCH_LOCK"])
                    )
                raise BenchError(
                    "%s: could not take %s on the host (exit %d)" % (what, c["BENCH_LOCK"], rc)
                )
            stop = threading.Event()

            def beat():
                while not stop.wait(HOLD_BEAT_S):
                    if not tell(b"."):
                        return

            reader = threading.Thread(target=show, daemon=True)
            reader.start()
            beater = threading.Thread(target=beat, daemon=True)
            beater.start()
            done = stop
            try:
                yield
            except BaseException:
                failed = True
                raise
        finally:
            # Gone before the 'x': it let the lock go during the block.
            early = done is not None and p.poll() is not None
            if done:
                done.set()
                beater.join()
                tell(b"x")
            if p.stdin and not p.stdin.closed:
                try:
                    p.stdin.close()
                except OSError:
                    pass
            killed = False
            try:
                rc = p.wait(timeout=HOLD_RELEASE_S)
            except subprocess.TimeoutExpired:
                print(
                    "bench: %s: the host did not give %s up %ds after the end; dropping its ssh session"
                    % (what, c["BENCH_LOCK"], HOLD_RELEASE_S),
                    flush=True,
                )
                p.kill()
                rc = p.wait()
                killed = True
            if reader:
                reader.join()
            else:
                for line in p.stdout:
                    sys.stdout.write(line.decode(errors="replace"))
            sys.stdout.flush()
            p.stdout.close()
        # After the finally, so an error from the block itself wins.
        if done and not failed and not killed and (early or rc == HOLD_LAPSED_RC):
            raise BenchError(
                "%s: the host let %s go during the block (exit %d: its lease or max_s "
                "ran out, or the session dropped), so some of it ran unlocked: run it again"
                % (what, c["BENCH_LOCK"], rc)
            )

    # ship
    def ship(self, exe=None, exe_sha=None):
        """ship.ship for this host: the staged set made exactly the exe's
        directory's files (ship.ps1 lists what differs by sha256), sent by
        scp. No game files link: the game is pointed at BENCH_GAME_FILES."""
        b, c = self.b, self.c
        with ship_mod.staged(b, exe, exe_sha) as (t, out, exe, sha):
            if getattr(b, "_shipped", None) == (c.remote_game, sha):
                return sha
            dest = ship_mod.exe_rel(c)
            windows_dir = c.game.m["build"]["windows_dir"]
            prov = ship_mod.provenance_file(c, exe, sha, out, t)
            b.step("ship: %s -> %s:%s" % (os.path.relpath(exe, c.game_dir), c.host, c.remote_game))
            files = [
                [dest, n, ship_mod.sha256_file(os.path.join(out, n))]
                for n in ship_mod.tree_names(out)
            ]
            if os.path.dirname(prov) != out:
                files.append([windows_dir, "provenance.txt", ship_mod.sha256_file(prov)])
            rc, need = self.ps(
                "ship.ps1",
                {
                    "run_dir": c.remote_game,
                    "exact": dest,
                    "exe": os.path.basename(exe),
                    "files": files,
                },
                capture=True,
            )
            sys.stdout.write("".join(x for x in need.splitlines(True) if not x.startswith("need ")))
            if rc:
                raise BenchError("ship: the host refused (exit %d)" % rc)
            want = [x[5:].strip() for x in need.splitlines() if x.startswith("need ")]
            by_dir = {}
            for d, n, _ in files:
                if "%s/%s" % (d, n) in want:
                    src = (
                        prov
                        if (d, n) == (windows_dir, "provenance.txt")
                        and os.path.dirname(prov) != out
                        else os.path.join(out, n)
                    )
                    # scp takes one directory: a shaders/ file goes to its own.
                    by_dir.setdefault(posixpath.dirname("%s/%s" % (d, n)), []).append(src)
            for d, srcs in by_dir.items():
                b.say("ship: %d file(s) -> %s/" % (len(srcs), d))
                if self.scp(srcs, "%s/%s" % (c.remote_game, d)):
                    raise BenchError("ship: scp to %s:%s/%s failed" % (c.host, c.remote_game, d))
            if not by_dir:
                b.say("ship: the host has this build already")
        b._shipped = (c.remote_game, sha)
        return sha

    # run
    def run_game(self, stamp, game_args, env_text, timeout, frames, lock_held, kill_game, expect):
        c = self.c
        log = "%s/bench-logs/%s" % (c.remote_game, stamp)
        exe = c.game.m["build"]["exe"] + ".exe"
        hdd, pads = seed_files(env_text)
        params = {
            "stamp": stamp,
            "run_dir": c.remote_game,
            "log": log,
            "exe_rel": "%s/%s" % (ship_mod.exe_rel(c), exe),
            "provenance": "%s/provenance.txt" % c.game.m["build"]["windows_dir"],
            "game_files": c["BENCH_GAME_FILES"],
            "env": [
                list(kv)
                for kv in game_env(
                    env_text,
                    log,
                    c["BENCH_GAME_FILES"],
                    frames,
                    timeout,
                    cache_dir=c.base + "/shader-cache",
                )
            ],
            "hdd_seed": hdd,
            "pad_files": pads,
            "args": list(game_args),
            "timeout": int(timeout) if timeout else 0,
            "lock": c["BENCH_LOCK"],
            "lock_held": lock_held == "1",
            "kill_game": kill_game == "1",
            "expect_sha": expect,
            "owner": "bench %s %s %s" % (c.game.slug, stamp, socket.gethostname()),
            "launch": "%s/launch.ps1" % self.scripts(),
        }
        rc = self.ps("run_game.ps1", params)[0]
        if rc == ship_mod.EXE_CHANGED_RC:
            raise BenchError(
                "run: the exe in %s is no longer the one this command shipped "
                "(another ship to the same run directory?); nothing ran" % c.remote_game
            )
        if rc == 75:
            raise BenchError("run: %s was held for an hour; nothing ran" % c["BENCH_LOCK"])
        if rc == LOCK_DENIED_RC:
            raise BenchError(
                "run: %s cannot be created on the host (access denied); nothing ran"
                % c["BENCH_LOCK"]
            )
        if rc:
            raise BenchError("run: the host did not start the game (exit %d, see above)" % rc)

    # pulls
    def logs(self, stamps):
        """The runs' top-level files (logs, run-info, exit-code), not their
        frames/ or save/: sftp's get without -r skips directories."""
        dst = os.path.join(self.c.game_dir, "bench-logs")
        pairs = []
        for s in stamps:
            os.makedirs(os.path.join(dst, s), exist_ok=True)
            pairs.append(("%s/bench-logs/%s/*" % (self.c.remote_game, s), os.path.join(dst, s)))
        rc, err = self.sftp(sftp_batch(pairs))
        if rc:
            sys.stdout.write(err)
        return rc

    def pull_frames(self, stamp, names, dest):
        """frames/NAMES of a run into dest; returns the names not pulled."""
        src = "%s/bench-logs/%s/frames" % (self.c.remote_game, stamp)
        if names:
            self.sftp(sftp_batch([("%s/%s" % (src, n), dest) for n in names]))
        return [n for n in names if not os.path.isfile(os.path.join(dest, n))]

    def prune(self, stamps):
        return self.ps("prune_frames.ps1", {"run_dir": self.c.remote_game, "stamps": stamps})[0]

    def exe_sha(self):
        """(rc, "<sha256>  <path>") of the run directory's exe, as
        integrate_show.sh prints it."""
        c = self.c
        p = "%s/%s/%s.exe" % (c.remote_game, ship_mod.exe_rel(c), c.game.m["build"]["exe"])
        rc, out = self.powershell(
            "(Get-FileHash -LiteralPath %s).Hash.ToLower()" % ps_quote(p), capture=True
        )
        return rc, "%s  %s\n" % (out.strip(), p) if rc == 0 else out

    def shell(self):
        c = self.c
        sys.stdout.flush()
        return subprocess.run(
            [ssh_bin(), "-t"]
            + KEEPALIVE
            + [
                c.host,
                'powershell -NoExit -Command "Set-Location -LiteralPath %s"'
                % ps_quote(c.remote_game),
            ]
        ).returncode
