"""The free-space floor: a developer machine keeps some of its disk free.

resources.check_disk asks whether one build fits; this asks whether the
machine may start writing at all. A workstation where builds, benches,
goldens, packages and extracts land day after day fills up a few GB at a
time, and a disk that reaches zero leaves half-written trees and a stuck
desktop. So the commands that write refuse to start below a floor and say
where the space went and how to get it back.

The floor is the machine's, not the game's: it lives in the workspace
config (benchdb.toml, found as benchdb finds it: $BENCHDB_CONFIG, else
walking up from the game), which never sits in a repository and is one
file per machine:

  [disk]
  min_free_gb = 80        # heavy commands (default 20; 0: no floor)
  light_min_free_gb = 2   # light ones (default 2; 0: no floor)

No workspace config (a player's machine) means no floor: the per-build
check in resources still refuses a build that would not fit.

Heavy commands write gigabytes here: build, all, package, extract, golden
run and play (the game and its frame dumps on this machine), and bench
build, all and integrate when this machine compiles. Light ones write
megabytes here: bench run, golden, pacing, logs and sync (logs and pulled
frames), every bench verb when BENCH_BUILD_HOST or BENCH_BUILD=host
compiles elsewhere, bench buildhost, and frames compact (which frees space
and needs room for one frame). The check runs on the machine whose disk the
command writes, so a PC-side build driven from a Mac under its floor still
starts, and the PC's own `xbr build` checks the PC's own config.

--low-disk-ok runs one command anyway, with a warning."""

import os
import shlex
import shutil
import subprocess
import time
import tomllib

from . import host

FLAG = "--low-disk-ok"
CODE = "low-disk"
GB = 1000**3  # decimal, as clean.human prints
DEFAULT_MIN_FREE_GB = 20
DEFAULT_LIGHT_MIN_FREE_GB = 2
KEYS = {"min_free_gb", "light_min_free_gb"}
HEAVY, LIGHT = "heavy", "light"
TOP = 5
# Sizing the consumers runs only on a refusal; a workspace of millions of
# files takes du about a minute, and a refusal must not hang.
DU_TIMEOUT = 120


def take_flag(argv):
    """(argv without --low-disk-ok, whether it was there); arguments after
    a `--` belong to another tool and are left alone."""
    out, seen, passthrough = [], False, False
    for a in argv:
        if a == "--":
            passthrough = True
        if a == FLAG and not passthrough:
            seen = True
            continue
        out.append(a)
    return out, seen


def tier(argv):
    """HEAVY, LIGHT or None for an xbr command line (after --game/--prog).
    bench is judged in bench.main, which knows where it builds."""
    cmd = argv[0] if argv else ""
    sub = argv[1] if len(argv) > 1 else ""
    if any(a in ("-h", "--help") for a in argv):
        return None
    if cmd in ("build", "all", "package", "extract"):
        # Listings and dry runs write nothing.
        if cmd == "extract" and (
            "delta-check" in argv[1:] or any(a in ("--list", "--scan") for a in argv[1:])
        ):
            return None
        if cmd == "package" and "--plan" in argv[1:]:
            return None
        return HEAVY
    if cmd == "golden":
        return HEAVY if sub in ("run", "play") else None
    if cmd == "frames":
        return LIGHT if sub == "compact" else None
    return None


def bench_tier(cmd, local_build, build_host):
    """The bench verb's tier on this machine: it compiles here only for
    build, all and integrate with BENCH_BUILD=local and no BENCH_BUILD_HOST;
    every other writing verb pulls logs, frames or an exe."""
    if cmd in ("build", "all", "integrate"):
        return HEAVY if local_build and not build_host else LIGHT
    if cmd in ("run", "golden", "pacing", "logs", "sync", "buildhost"):
        return LIGHT
    return None


def find_config(start):
    """The workspace config's path, or None."""
    from .benchdb import config as bconfig

    try:
        return bconfig.find(start)
    except bconfig.ConfigError:
        return None


def floors(path):
    """{HEAVY: bytes, LIGHT: bytes} from path's [disk] table (defaults for
    keys it leaves out), or None when there is no config."""
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            doc = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise host.CliError("%s: %s" % (path, e)) from e
    t = doc.get("disk", {})
    if not isinstance(t, dict):
        raise host.CliError("%s: [disk] is not a table" % path)
    bad = sorted(set(t) - KEYS)
    if bad:
        raise host.CliError("%s: disk.%s: unknown key" % (path, bad[0]))
    out = {}
    for key, tier_, default in (
        ("min_free_gb", HEAVY, DEFAULT_MIN_FREE_GB),
        ("light_min_free_gb", LIGHT, DEFAULT_LIGHT_MIN_FREE_GB),
    ):
        v = t.get(key, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            raise host.CliError("%s: disk.%s: want a number of GB, 0 or more" % (path, key))
        out[tier_] = int(v * GB)
    return out


def free_bytes(path):
    from . import resources

    return resources.disk_free(path)


def entries(root):
    """The paths a refusal sizes, relative to root: two levels down under
    each real folder (wt/<name>, runs/<topic>), and the top-level entries
    that are not (a disc image, a link, an empty folder)."""
    out = []
    try:
        top = sorted(os.listdir(root))
    except OSError:
        return out
    for name in top:
        p = os.path.join(root, name)
        subs = []
        if os.path.isdir(p) and not os.path.islink(p):
            try:
                subs = sorted(os.listdir(p))
            except OSError:
                pass
        out += [os.path.join(name, s) for s in subs] if subs else [name]
    return out


def _du(du, root, paths, deadline, run=subprocess.run):
    """[(bytes, relpath)] from `du -sk` (BSD du takes no -a with -d), in
    chunks that keep the command line short; None past the deadline or when
    du fails."""
    out = []
    for i in range(0, len(paths), 256):
        chunk = paths[i : i + 256]
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        try:
            p = run(
                [du, "-sk"] + [os.path.join(root, r) for r in chunk],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=left,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        for line in p.stdout.splitlines():
            kb, _, path = line.partition("\t")
            try:
                out.append((int(kb) * 1024, os.path.relpath(path, root)))
            except ValueError:
                continue
    return out


def _walk(root, paths, deadline):
    """The same as _du with os.walk, for a host without du (Windows); None
    past the deadline."""
    out = []
    for r in paths:
        p = os.path.join(root, r)
        n = 0
        if os.path.isdir(p) and not os.path.islink(p):
            for dirpath, _dirs, files in os.walk(p):
                for f in files:
                    try:
                        n += os.lstat(os.path.join(dirpath, f)).st_size
                    except OSError:
                        pass
                if time.monotonic() > deadline:
                    return None
        else:
            try:
                n = os.lstat(p).st_size
            except OSError:
                pass
        out.append((n, r))
    return out


def consumers(root, n=TOP):
    """The n largest entries under root (as entries() picks them), largest
    first, or None when they could not be sized in time. du and the walk
    share one deadline, and the walk runs only where there is no du: a du
    that timed out would only be followed by a walk that times out too, and
    the refusal would hang twice as long."""
    paths = entries(root)
    deadline = time.monotonic() + DU_TIMEOUT
    du = shutil.which("du")
    found = _du(du, root, paths, deadline) if du else _walk(root, paths, deadline)
    if found is None:
        return None
    return sorted(found, key=lambda x: (-x[0], x[1]))[:n]


def plan_command(cfg, targets):
    """The benchdb call that plans what may go: it deletes nothing, and its
    guards refuse anything pinned, live, young or outside its roots. The
    targets are paths from the config's folder (./ so a bare name is not
    read as a root's name)."""
    words = ["cd", shlex.quote(os.path.dirname(cfg)), "&&"]
    words += ["BENCHDB_CONFIG=" + shlex.quote(cfg), "benchdb", "plan"]
    words += [shlex.quote("./" + t.replace(os.sep, "/")) for t in targets]
    return " ".join(words)


def refusal_text(what, path, free, floor, cfg, top):
    from .resources import gb

    key = "min_free_gb" if what == HEAVY else "light_min_free_gb"
    lines = [
        "disk: %s free on the disk of %s, under the floor of %s ([disk] %s in %s)"
        % (gb(free), path, gb(floor), key, cfg)
    ]
    ws = os.path.dirname(cfg)
    if top:
        lines.append("the largest under %s:" % ws)
        for n, rel in top:
            lines.append("  %10s  %s" % (gb(n), rel))
    elif top is None:
        lines.append("(sizing %s took too long: `du -h -d 2 %s` lists it)" % (ws, ws))
    lines.append(
        "plan what may go (it deletes nothing; `benchdb clean PLAN_ID` then does): %s"
        % plan_command(cfg, [rel for _n, rel in top or []])
    )
    lines.append("or run the heavy work on another host; %s runs this command once anyway" % FLAG)
    return "\n".join(lines)


def check(what, path, low_ok=False, start=None):
    """Refuse (code low-disk) when the disk path is on has less free space
    than the floor for what (HEAVY or LIGHT); with low_ok, a warning. No
    config, a floor of 0 or an unknown free figure: nothing to check."""
    if what is None:
        return
    cfg = find_config(start or path)
    fl = floors(cfg)
    if not fl or not fl[what]:
        return
    free = free_bytes(path)
    if free is None or free >= fl[what]:
        return
    if low_ok:
        from .resources import gb

        host.say(
            "WARNING: disk: %s free, under the floor of %s; going on (%s)"
            % (gb(free), gb(fl[what]), FLAG)
        )
        return
    raise host.Refusal(
        refusal_text(what, path, free, fl[what], cfg, consumers(os.path.dirname(cfg))), CODE
    )


def add_flag(p):
    p.add_argument(
        FLAG,
        dest="low_disk_ok",
        action="store_true",
        help="start even when the disk is under the workspace's [disk] floor (a "
        "warning instead of a refusal, for this run only)",
    )
