"""det: replay a pad record in the deterministic mode and compare guest state
across runs and hosts, the gate for online co-op's lockstep.

  <game> det replay RECORD [--out DIR] [--exe PATH] [--backend B] [--secs S]
                    [--ref LOG] [--min-polls N] [--lock-wait S] [VAR=val...]
  <game> det compare A.log B.log [--pages] [--ram A.ram B.ram] [--min-polls N]
                    [--tail N] [--json]

Two hosts in lockstep must compute the same guest state from the same
inputs. `replay` runs this host's build on RECORD (a pad_record on the poll
clock, ending in @end) with RECOMP_DEBUG=deterministic, a per-poll guest
RAM hash (state_hash) and pad_quit, so the run ends where the record does.
With --ref (another host's or another build's state.log of the same record)
it then compares the two and exits as `compare` does. `compare` is the
toolkit's tools/det/compare.py: the first poll apart, the windows the runs
parted and healed in, the pages and the RAM dwords; exit 0 only on a match.

replay, per run:

  env    the process environment without inherited RECOMP_* variables, then
         RECOMP_PB_BACKEND=B (default: metal on macOS, d3d11 elsewhere),
         RECOMP_HEADLESS=1, silent audio (SDL_AUDIO_DRIVER/SDL_AUDIODRIVER
         dummy), no config, menu, host pads, mouse or keyboard, an empty hdd
         and save dir of the run's own, RECOMP_DEBUG=deterministic,
         state_hash=DIR/state.log,pad_quit,pad_script=@RECORD, then the
         VAR=val arguments (RECOMP_DEBUG and RECOMP_TRACE add up; give
         det_profile=, state_dump= or occ_bool=0 here)
  lock   on macOS the Mac run lock, as golden run takes it
  stop   pad_quit ends the game after the record's @end; --secs (default
         1800) is the bound

Run dir: DIR/<stamp>-det-<record>/ (DIR: --out, default the game's
bench-logs/) with run-info.txt, game-stdio.log, state.log(.pages) and
exit-code. Exit: compare's with --ref, else 1 when the game did not end by
itself or left no state.log, else 0; 75 when the lock was not free.

Stdlib only."""

import os
import subprocess
import sys
import time

from . import host

BACKENDS = ("metal", "d3d11", "gles", "cpu")


class DetError(Exception):
    def __init__(self, msg, rc=1):
        super().__init__(msg)
        self.rc = rc


def default_backend(os_name=None):
    return "metal" if (os_name or host.host_os()) == "macos" else "d3d11"


def parse_replay(args):
    o = {
        "record": None,
        "out": None,
        "exe": None,
        "backend": None,
        "secs": 1800,
        "ref": None,
        "min_polls": 1,
        "lock_wait": 3600,
        "extra": [],
    }
    it = iter(args)
    for a in it:
        if a in ("--out", "--exe", "--backend", "--secs", "--ref", "--min-polls", "--lock-wait"):
            v = next(it, None)
            if v is None:
                raise DetError("det replay: %s takes a value" % a)
            if a == "--backend":
                if v not in BACKENDS:
                    raise DetError("det replay: --backend is one of %s" % ", ".join(BACKENDS))
                o["backend"] = v
            elif a in ("--secs", "--min-polls", "--lock-wait"):
                try:
                    o[a[2:].replace("-", "_")] = int(v)
                except ValueError:
                    raise DetError("det replay: %s takes a number, not %r" % (a, v)) from None
            else:
                o[a[2:]] = os.path.abspath(v)
        elif a.startswith("-"):
            raise DetError("det replay: unknown option %s" % a)
        elif "=" in a and o["record"] is not None:
            k, v = a.split("=", 1)
            o["extra"].append((k, v))
        elif o["record"] is None:
            o["record"] = os.path.abspath(a)
        else:
            raise DetError("det replay: one RECORD, then VAR=val (got %r)" % a)
    if not o["record"]:
        raise DetError("det replay: which record? (a pad_record file)")
    return o


def add_list(env, k, v):
    env[k] = env[k] + "," + v if env.get(k) else v


def replay_env(base, run_dir, record, backend, extra):
    """The run's environment (module doc, env). pad_script goes last: its
    value may hold commas, and the key takes every fragment after it."""
    env = {k: v for k, v in base.items() if not k.startswith("RECOMP_")}
    env.update(
        RECOMP_PB_BACKEND=backend,
        RECOMP_HEADLESS="1",
        SDL_AUDIO_DRIVER="dummy",
        SDL_AUDIODRIVER="dummy",
        RECOMP_CONFIG="none",
        RECOMP_MENU="0",
        RECOMP_HOST_PAD="0",
        RECOMP_MOUSE="0",
        RECOMP_KEYBOARD="0",
        RECOMP_OVERLAY_STATS="0",
        RECOMP_HDD_DIR=os.path.join(run_dir, "hdd"),
        RECOMP_SAVE_DIR=os.path.join(run_dir, "hdd"),
    )
    env["RECOMP_DEBUG"] = "deterministic,state_hash=%s" % os.path.join(run_dir, "state.log")
    for k, v in extra:
        if k in ("RECOMP_TRACE", "RECOMP_DEBUG"):
            add_list(env, k, v)
        elif k.startswith("RECOMP_") or k.startswith("SDL_"):
            env[k] = v
        else:
            # A bare key=value is a debug item (det_profile=..., occ_bool=0).
            add_list(env, "RECOMP_DEBUG", "%s=%s" % (k, v))
    add_list(env, "RECOMP_DEBUG", "pad_quit,pad_script=@" + record)
    return env


def polls(log):
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            return sum(1 for line in f if line[:1].isdigit())
    except OSError:
        return 0


def compare_argv(tk, py, a, b, more=()):
    return [py, "-m", "tools.det.compare", a, b, *more], tk


def run_compare(args, env=None):
    """tools/det/compare.py of the toolkit this game builds against."""
    from . import toolkit

    tk = toolkit.toolkit_dir(env)
    if not os.path.isfile(os.path.join(tk, "tools", "det", "compare.py")):
        print(
            "det compare: %s has no tools/det/compare.py (an older toolkit)" % tk,
            file=sys.stderr,
        )
        return 2
    argv, cwd = compare_argv(tk, toolkit.tool_python(env), *args[:2], more=args[2:])
    return subprocess.run(argv, cwd=cwd).returncode


def run_game(exe, cwd, env, secs, log_path):
    """(exit code or None on the bound, wall seconds)."""
    t0 = time.monotonic()
    with open(log_path, "wb") as log:
        p = subprocess.Popen(
            [exe], cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL
        )
        try:
            rc = p.wait(timeout=secs)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            rc = None
    return rc, time.monotonic() - t0


def say_now(msg):
    print(msg, flush=True)


def cmd_replay(args, game=None, lock=None, say=say_now):
    try:
        o = parse_replay(args)
    except DetError as e:
        print(e, file=sys.stderr)
        return e.rc
    if game is None:
        from . import manifest

        game = manifest.load(host.g().root)
    os_name = host.host_os()
    target = {"macos": "macos", "windows": "windows"}.get(os_name, "linux")
    exe = o["exe"] or game.exe(game.build_dir(target), target)
    backend = o["backend"] or default_backend(os_name)
    if not os.path.isfile(o["record"]):
        print("det replay: no record %s" % o["record"], file=sys.stderr)
        return 1
    if not os.path.isfile(exe):
        print("det replay: no %s (build it, or --exe PATH)" % exe, file=sys.stderr)
        return 1
    if o["ref"] and not os.path.isfile(o["ref"]):
        print("det replay: no reference log %s" % o["ref"], file=sys.stderr)
        return 1
    out = o["out"] or os.path.join(game.root, "bench-logs")
    name = os.path.splitext(os.path.basename(o["record"]))[0]
    d = os.path.join(out, "%s-det-%s" % (time.strftime("%Y%m%d-%H%M%S"), name))
    os.makedirs(os.path.join(d, "hdd"))
    env = replay_env(os.environ, d, o["record"], backend, o["extra"])
    if lock is None and sys.platform == "darwin":
        from .golden_run import mac_lock

        lock = mac_lock("det replay " + name, o["lock_wait"], say=say)
    say("det replay: %s on %s (%s), stop by %d s -> %s" % (name, exe, backend, o["secs"], d))
    try:
        if lock is not None:
            with lock:
                rc, wall = run_game(
                    exe, game.root, env, o["secs"], os.path.join(d, "game-stdio.log")
                )
        else:
            rc, wall = run_game(exe, game.root, env, o["secs"], os.path.join(d, "game-stdio.log"))
    except Exception as e:  # the lock's refusal carries its exit code
        rcode = getattr(e, "rc", None)
        if rcode is None:
            raise
        print(e, file=sys.stderr)
        return rcode
    log = os.path.join(d, "state.log")
    n = polls(log)
    with open(os.path.join(d, "exit-code"), "w", encoding="utf-8") as f:
        f.write("%s\n" % ("timeout" if rc is None else rc))
    with open(os.path.join(d, "run-info.txt"), "w", encoding="utf-8") as f:
        f.write(
            "record %s\nexe %s\nbackend %s\nhost %s\nwall_s %.1f\npolls %d\n"
            % (o["record"], exe, backend, os_name, wall, n)
        )
        for k in sorted(env):
            if k.startswith("RECOMP_"):
                f.write("env %s=%s\n" % (k, env[k]))
    say(
        "det replay: exit %s after %.1f s, %d polls in %s"
        % ("timeout" if rc is None else rc, wall, n, log)
    )
    ok = rc is not None and n
    if o["ref"]:
        cmp_rc = run_compare([o["ref"], log, "--pages", "--min-polls", str(o["min_polls"])])
        # A run cut off by --secs never reached the record's end: its polls
        # may all match the reference's first ones and still not be the gate.
        if cmp_rc == 0 and not ok:
            say("det replay: FAIL, the game did not end by itself (timeout or no polls)")
            return 1
        return cmp_rc
    return 0 if ok else 1


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    if argv[0] == "replay":
        return cmd_replay(argv[1:])
    if argv[0] == "compare":
        if len(argv) < 3:
            print("det compare: A.log B.log [options]", file=sys.stderr)
            return 2
        return run_compare(argv[1:])
    print("det: unknown subcommand %s (replay, compare)" % argv[0], file=sys.stderr)
    return 2
