"""The controller's checks on a pulled run, and the provenance of a sync:
the old scripts/bench.sh's check_run_end, check_present_mismatch,
tree_state and provenance, with the same messages and return codes."""

import os
import re
import socket
import subprocess
import sys
import time

from ..cli_dir import cli_dir
from ..package import lib as package_lib  # the one gen digest, shared with packaging


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _lines(text):
    return text.splitlines() if text else []


def awk_num(s):
    """awk's string-to-number: the leading numeric prefix, else 0."""
    m = re.match(r"\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", s or "")
    return float(m.group(0)) if m else 0.0


def _int(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


PRESENT_RE = re.compile(r"^\[D3D11\] flip .* present 0x[0-9A-Fa-f]+ walker 0x[0-9A-Fa-f]+")


def check_present_mismatch(log, out=print):
    """Fail a run whose D3D11 flips presented a surface other than the one
    the walker drew (`present X walker Y`, X != Y). A log without those
    lines (another backend, or no flip trace) passes with a note."""
    text = _read(log)
    if text is None:
        print("present: no log %s" % log, file=sys.stderr)
        return 1
    hits = [x for x in _lines(text) if PRESENT_RE.match(x)]
    if not hits:
        out("present: no [D3D11] flip lines in %s (not checked)" % log)
        return 0
    n, first = 0, ""
    for line in hits:
        f = line.split()
        p = w = ""
        # awk's `for (i = 1; i < NF; i++)`: the last field is never a key.
        for i in range(len(f) - 1):
            if f[i] == "present":
                p = f[i + 1]
            if f[i] == "walker":
                w = f[i + 1]
        if p != w:
            n += 1
            if n <= 5:
                first += " %s(%s/%s)" % (f[2] if len(f) > 2 else "", p, w)
    if n == 0:
        out("present: 0/%d flips mismatched" % len(hits))
        return 0
    out(
        "present: FAIL %d/%d flips present a surface the walker did not draw; first: %s"
        % (n, len(hits), first[1:])
    )
    return 1


def check_run_end(log, min_flips="", out=print, crash_tag="[CRASH]"):
    """Fail a run that crashed (a game-stdio.log line starting with
    CRASH_TAG, game.toml's bench.crash_tag) or ended before its limit; with
    MIN_FLIPS, a run under the floor is INCONCLUSIVE (3) on a busy host and
    a FAIL on an idle one. Returns 0, 1 or 3."""
    stdio = _read(os.path.join(log, "game-stdio.log"))
    crash = next((x for x in _lines(stdio) if x.startswith(crash_tag)), "")
    if crash:
        out("end: FAIL crashed: %s" % crash)
        return 1
    rc = (_read(os.path.join(log, "exit-code")) or "").rstrip("\n")
    if not rc:
        out("end: FAIL no exit-code in %s (host script died?)" % log)
        return 1
    info = _read(os.path.join(log, "run-info.txt"))
    limit = "\n".join(
        f[1]
        for f in (x.split() for x in _lines(info) if x.startswith("limit: "))
        if len(f) > 1 and f[1] != "none"
    )
    survived = _read(os.path.join(log, "survived"))
    if survived is not None:
        if any(x.startswith("still alive") for x in _lines(survived)):
            out(
                "end: FAIL the game outlived umu-run and survived wineserver -k and kill -9; "
                "see %s/survived" % log
            )
            return 1
        if not any(x.startswith("killed:") for x in _lines(survived)):
            out(
                "end: FAIL the survivor sweep did not finish (host script died in it?); "
                "see %s/survived" % log
            )
            return 1
        out("end: warning: the game outlived umu-run and was killed; see %s/survived" % log)
    if not limit:
        out("end: exit %s (no limit set; not checked)" % rc)
        return 0
    if rc == "124":
        out("end: ran to the %s s limit" % limit)
    elif rc == "137":
        out("end: FAIL ignored SIGINT at the %s s limit; SIGKILLed" % limit)
        return 1
    else:
        out("end: FAIL exit %s before the %s s limit" % (rc, limit))
        return 1
    if not min_flips:
        return 0
    flips = "\n".join(
        (f[1] if len(f) > 1 else "")
        for f in (x.split() for x in _lines(info) if x.startswith("flips: "))
    )
    busy = "\n".join(x[len("busy:") :].lstrip(" ") for x in _lines(info) if x.startswith("busy:"))
    if flips == "?":
        out("end: FAIL no game-stdio.log: the game wrote no log, so no flip count")
        return 1
    if not flips:
        out("end: FAIL no flips: line in run-info (host script died after the run?)")
        return 1
    try:
        rate = "%.1f" % (awk_num(flips) / awk_num(limit))
    except ZeroDivisionError:
        rate = ""
    fi, mi = _int(flips), _int(min_flips)
    floor = _floor_only(info)
    shown = "at least " + flips if floor else flips
    if fi is not None and mi is not None and fi >= mi:
        out("end: %s flips (%s/s; floor %s)" % (shown, rate, min_flips))
        return 0
    load = "\n".join(x[len("load:") :].lstrip(" ") for x in _lines(info) if x.startswith("load:"))
    if floor and fi is not None and mi is not None and fi + FLOOR_SLACK >= mi:
        # The run's own count is N to N+299: the floor may be met or not.
        out(
            "end: INCONCLUSIVE at least %s flips, under the floor %s (%s/s): no flip trace, "
            "so the count is a floor; set RECOMP_TRACE=flip" % (flips, min_flips, rate)
        )
        return 3
    if busy.startswith("yes"):
        out(
            "end: INCONCLUSIVE %s flips under the floor %s (%s/s): host busy, %s; load %s"
            % (shown, min_flips, rate, busy, load)
        )
        return 3
    out(
        "end: FAIL %s flips under the floor %s (%s/s) on an idle host: perf regression? load %s"
        % (shown, min_flips, rate, load)
    )
    return 1


# A floor count is the last "[d3d11] present #N", logged at present 1 and
# every 300th, so the run made N to N+299 presents.
FLOOR_SLACK = 299


def _floor_only(info):
    """run_game.sh's flips: line counted no flip trace lines and fell back
    to the last [d3d11] present #N, a floor up to 299 short."""
    return any(x.startswith("flips: ") and "(at least" in x for x in _lines(info))


def report_flips(log, out=print):
    """bench run's speed line: the run-info flip count over the limit, as
    `end: N flips (R/s)`, or `at least N` when run_game.sh only had the
    backend's present #N lines. Silent without a limit or a count."""
    info = _read(os.path.join(log, "run-info.txt"))
    limit = flips = ""
    for x in _lines(info):
        f = x.split()
        if x.startswith("limit: ") and len(f) > 1 and f[1] != "none":
            limit = f[1]
        if x.startswith("flips: ") and len(f) > 1:
            flips = f[1]
    n, secs = _int(flips), awk_num(limit)
    if not n or not secs:
        return
    floor = _floor_only(info)
    out(
        "end: %s%d flips (%.1f/s%s)"
        % (
            "at least " if floor else "",
            n,
            n / secs,
            "; no flip trace, set RECOMP_TRACE=flip for the exact count" if floor else "",
        )
    )


def mem_summary(stdio_log):
    """One line from the game's [MEM] line (the toolkit's mem_stats.c):
    `mem: ram R MiB (peak P, src) gpu G MiB (peak Q, src)`, n/a where the
    host or backend gives no figure, `(from a sample: no exit line)` when
    the game died before printing its exit line. None without a [MEM]
    line (a build from before it)."""
    from ..benchdb import parse

    m = parse.mem_stats(stdio_log)
    if not m:
        return None

    def mib(k):
        v = m.get(k)
        return "n/a" if v is None else "%.0f" % v

    return "mem: ram %s MiB (peak %s, %s) gpu %s MiB (peak %s, %s)%s" % (
        mib("ram_mib"),
        mib("ram_peak_mib"),
        m.get("ram_src", "?"),
        mib("gpu_mib"),
        mib("gpu_peak_mib"),
        m.get("gpu_src", "?"),
        " (from a sample: no exit line)" if m["kind"] != "exit" else "",
    )


def report_mem(log, out=print):
    """bench run's memory line (mem_summary) for a run dir; silent without
    a [MEM] line."""
    line = mem_summary(os.path.join(log, "game-stdio.log"))
    if line:
        out(line)


_ICALL_MISS = re.compile(r"\[ICALL\] Failed to resolve VA 0x([0-9A-Fa-f]{1,8})")


def icall_misses(stdio_log):
    """{va: count} of the run's `[ICALL] Failed to resolve VA` lines (the
    game's recomp_icall_fail_log): each one is an indirect call into code
    the disassembler never made a function. {} without a log."""
    seen = {}
    for m in _ICALL_MISS.finditer(_read(stdio_log) or ""):
        va = int(m.group(1), 16)
        seen[va] = seen.get(va, 0) + 1
    return seen


def icall_summary(stdio_log, limit=8):
    """The warning for a run that logged unresolved indirect calls, else
    None. An address outside an XBE's range (below 0x10000, or kernel
    space) is a bad pointer the game itself made, not a missed function,
    and says so."""
    seen = icall_misses(stdio_log)
    if not seen:
        return None

    def word(va):
        tag = "" if 0x10000 <= va < 0x80000000 else " (not code)"
        return "0x%08X x%d%s" % (va, seen[va], tag)

    vas = sorted(seen)
    more = " +%d more" % (len(vas) - limit) if len(vas) > limit else ""
    return "icall: %d unresolved VA(s): %s%s" % (
        len(vas),
        ", ".join(word(v) for v in vas[:limit]),
        more,
    )


def report_icall(log, out=print):
    """A run's unresolved indirect calls as one WARNING line, for a run
    dir; silent without any. Never a verdict: the point is that a
    discovery gap shows up in the gate that hit it."""
    line = icall_summary(os.path.join(log, "game-stdio.log"))
    if line:
        out("WARNING " + line)


def _git(d, *args):
    r = subprocess.run(
        ["git", "-C", d] + list(args), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    return r.returncode, r.stdout.decode(errors="replace")


def tree_state(name, d):
    """One line: commit, branch, and whether the working tree differs from
    it (tracked changes or untracked, non-ignored files: a sync sends both)."""
    rc, sha = _git(d, "rev-parse", "HEAD")
    if rc != 0:
        return "%s: (not a git checkout: %s)" % (name, d)
    rc, branch = _git(d, "rev-parse", "--abbrev-ref", "HEAD")
    branch = branch.strip() if rc == 0 else "?"
    n = _git(d, "status", "--porcelain")[1].count("\n")
    state = "clean" if n == 0 else "dirty (%d paths)" % n
    return "%s: %s %s %s" % (name, sha.strip(), branch, state)


def provenance(cfg):
    """What a sync sent: bench-provenance.txt on the host; a build copies
    it to build-win/provenance.txt and run-info.txt quotes that copy."""
    return "synced: %s from %s:%s\n%s\n%s\n%s\n" % (
        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        socket.gethostname().split(".")[0],
        cfg.game_dir,
        tree_state(cfg.game_name, cfg.game_dir),
        tree_state("toolkit", cfg.toolkit),
        # Which CLI synced and built: its own line, after the two trees
        # bench.sh named, so readers of the first lines see what they did.
        tree_state("cli", cli_dir()),
    )


def gen_digest_local(gen_dir):
    """sha256 over gen/'s `sha256  name` listing, sorted by name: the same
    digest package_lib records in a bundle's manifest (one implementation)."""
    return package_lib.gen_digest(gen_dir)[0]
