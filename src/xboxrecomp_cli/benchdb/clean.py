"""benchdb plan and clean (design D11): the one deletion path for derived
data, which agents run themselves.

`plan` lists what may go and why, and what is refused and why, and writes
the plan to <store>/clean-plans/<id>.json. `clean <id>` makes a fresh plan
under <store>/benchdb-clean.lock and deletes only what both plans hold
with the same size and newest mtime: the plan file sits in a writable dir,
so nothing in it is trusted but the paths.

The guards (D11.3), each checked at plan and again at clean time:
  1. the parent's realpath is under a deletable root, the leaf is examined
     with lstat, a link is only unlinked, any other leaf must be its own
     realpath; the deleted path is always realpath(parent)/name;
  2. the path (relative to its root) matches the root's pattern, is not
     under or over a [never] path, and is the user's when the root says own;
  3. nothing in the reference text cites it (refs.collect, failing closed);
  4. a worktree has no tracked changes, and every untracked file has the
     same bytes somewhere under notes/<name>/ (--force-dirty skips this);
     a merged worktree (Planner.merged) needs that of its notes only;
  5. it has an exit-code if it is a run, and its newest mtime is older than
     the root's days (or --older-than); a merged worktree has no age;
  6. in the store, D10 decides: a superseded run loses its heavy files, and
     a run dir goes whole only when every row of it is unparsed;
  7. a host tree's bench-logs/<stamp> runs each have a whole local copy.
Build outputs (Planner.output_of: a CMake tree, a package stage) are
regenerable: they skip guards 3 and 4 and the merge check, but keep
guards 1, 2 and 5 (at OUTPUT_DAYS), hold no tracked file and have no
file open in any process.
plan --slim takes only the bulk files of runs topics (Planner.slim), and
plan --pressure plans again with 1-day ages and fewer pins, up to each
root's budget (make_plan); both are the orchestrator's, and each row
names the pin or rule it overrides.
A refusal names the rule. Nothing is renamed, moved or relinked to get
past one."""

import fnmatch
import json
import math
import os
import re
import secrets
import shutil
import stat
import string
import subprocess
import time
import unicodedata

from ..bench.config import LOCK_DENIED_RC, PC_LOCK
from . import config, ingest, pending, retain, store
from . import refs as refs_mod
from .store import DbError, flock, now_iso

PLANS = "clean-plans"
CLEAN_LOG = "clean.log"
CLEAN_LOCK = "benchdb-clean.lock"
PLAN_MAX_AGE = 3600
# Guard 5's least age for --older-than without --force-young, in days.
MIN_OLDER_THAN = 1.0
# A build output's age (an outputs root's days override it): a day after
# its last write, the review or bench that made it is over.
OUTPUT_DAYS = 1.0
# The CMake trees a build or test makes: build, build-win, posix-ctest.
OUTPUT_TREE_RE = re.compile(r"build[A-Za-z0-9_.-]*|[A-Za-z0-9_.-]+-ctest")
# A package's stage, which a failed or interrupted package leaves behind.
OUTPUT_STAGE_RE = re.compile(r"dist/\.stage-[A-Za-z0-9_.-]+")
# Where a session keeps its scratch files below a scratch root's entry.
SCRATCHPAD = "scratchpad"
# Worktree dirs whose build trees are kept on purpose: the build-all matrix
# reuses its trees run after run (a clean would force full rebuilds), and
# they hold the saved exes and save files the matrix compares.
REUSED_BUILDS = ("build-matrix",)
# guard_hours' floor for a runs topic (from review): a topic is named
# by hand, so its live work is told only loosely.
RUNS_GUARD_HOURS = 24.0
# plan --pressure's age for every root (benchdb-slim D2): the floor
# --older-than keeps without --force-young.
PRESSURE_DAYS = 1.0
LARGE_BYTES = 100 * 10**9
LARGE_SHARE = 0.20
PLAN_ID_RE = re.compile(r"^[0-9]{14}-[a-z]{6}$")
# A HEAD reflog entry that makes a new commit in that worktree. A fresh
# worktree's HEAD is main's tip, and one that caught up with main (a
# fast-forward merge, pull or rebase) is again a commit of main's: both are
# about to be worked in, never merged work.
OWN_WORK_RE = re.compile(
    r"^((commit( \([a-z]+\))?|cherry-pick|revert|am):"
    r"|(merge|pull)\b[^:]*: Merge made by )"
)
# A rebase's last entry: its own work only when the result is not onto.
REBASE_END_RE = re.compile(r"^rebase( -i)? \(finish\):")
REBASE_START_RE = re.compile(r"^rebase( -i)? \(start\):")
# What ends a rebase's run of entries: a finish, an abort, or a new start.
REBASE_STOP_RE = re.compile(r"^rebase( -i)? \((finish|abort|start)\):")
# A checkout's git dir while an operation is under way: its state (the
# original commits of a rebase, the other side of a merge) lives there
# only (Opus review 3, 2026-11-06). locked is git worktree lock's.
IN_PROGRESS = (
    "rebase-merge",
    "rebase-apply",
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
    "sequencer",
    "locked",
)
# A tip prefix this long is taken as it is; a shorter one must name one
# object in the repo.
TIP_UNIQUE = 12
# How a squash merge names the branch it took ("Branch x, tip <sha>").
TIP_RE = re.compile(r"(?<![A-Za-z0-9])tip:?\s+([0-9a-f]{7,40})(?![0-9A-Za-z])")
# The untracked files a merged worktree keeps (the user, 2026-11-06):
# its notes and scripts, copied to notes/<name>/ before it goes, matched
# in any case, and patches, which may be a piece of work's only copy.
# Build trees, logs, results and saves go with it.
KEEP_SUFFIXES = (
    ".md",
    ".markdown",
    ".txt",
    ".rst",
    ".sh",
    ".py",
    ".ps1",
    ".bat",
    ".cmd",
    ".patch",
    ".diff",
)
# A checkout detached at an ancestor of its integration branch made no
# commit there that the reflog shows: it is merged only once nothing in
# its dir was written for a day (the user, 2026-11-06).
DETACHED_QUIET_DAYS = 1.0
# A name that is a short or full build sha (a Deck run dir) pins as a bare
# word: unlike ssx3 or cli, it is no word of prose.
HEX_RE = re.compile(r"[0-9a-f]{7,}")
# The store's own files: never a sweep's, never an explicit path's.
STORE_OWN = {
    "bench.db",
    "bench.db-wal",
    "bench.db-shm",
    "bench.db.lock",
    CLEAN_LOCK,
    CLEAN_LOG,
    PLANS,
    "db-backup",
    "inbox",
    "golden-sessions.tsv",
    "tracker-states.json",
    "tracker-states.json.tmp",
}
HOST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "host")
LIST_TIMEOUT = 600
# The apply waits up to an hour for the run lock, then deletes.
APPLY_TIMEOUT = 3600 + 1800


# ---- the pin index ------------------------------------------------------------


class Pins:
    """Guard 3 over a Refs: a stamp, its HHMMSS token, or (for a name with
    no stamp) a path to it, such as runs/<topic>, wt/<name> or runs\\<task>.
    A bare name never pins, but for a build sha: ssx3, cli or bench-logs
    are words of ordinary prose, and as words they pinned trees no note
    meant. Each answer names the citing file.

    With a pending.Pending judge each citation is weighed by the
    work it belongs to, and only a live one pins; the answer then names
    the file and line and why it is live. released keeps the names whose
    every citation was closed work, and stats counts the judged citations.
    release_failsafe (plan --release-failsafe NAME...) is the names whose
    fail-safe verdicts may go as closed ones would, when the judge calls
    them releasable (no work ref at all, or only closed work in the file);
    golden references, open work, unknown items and specs not on main
    still pin. freed_asked keeps the asked names that were released."""

    def __init__(self, refs, base=None, pending=None):
        self.refs = refs
        self.base = base
        self.pending = pending
        self.stamp, self.six = {}, {}
        for path, text in refs.files.items():
            for s in set(refs_mod.STAMP_RE.findall(text)):
                self.stamp.setdefault(s, []).append(path)
            for s in set(refs_mod.SIX_RE.findall(text)):
                self.six.setdefault(s, []).append(path)
        self.released = {}
        self.release_failsafe = frozenset()
        self.freed_asked = set()
        self._cache = {}
        self._gold = None

    def where(self, path):
        if self.base and path.startswith(self.base.rstrip(os.sep) + os.sep):
            return os.path.relpath(path, self.base)
        return path

    def source(self, names):
        """The citing file and match for the first of names that is cited,
        or None. A name with no stamp matches only as a path (it holds a
        / or a \\) or as a build sha, never as a bare word."""
        key = tuple(names)
        if key not in self._cache:
            self._cache[key] = self._source(names)
        return self._cache[key]

    def started(self, names):
        """The first live citation of names by started work (Pending.started),
        or None: plan --slim keeps a candidate such work pins, since that
        work may still read the bulk."""
        key = ("started",) + tuple(names)
        if key not in self._cache:
            self._cache[key] = self._source(names, want=self.pending and self.pending.started)
        return self._cache[key]

    def _source(self, names, want=None):
        """want: a test on a live citation's why; only one it accepts is
        answered, and nothing is logged as released."""
        closed, seen = [], set()
        asked = [n for n in names if n and n in self.release_failsafe]
        free = bool(asked)
        for n in names:
            if not n:
                continue
            m = refs_mod.STAMP_RE.search(n)
            if m:
                st = m.group(1)
                # Every spelling of a run holds its stamp: weigh it once.
                if st in seen:
                    continue
                seen.add(st)
                pat = re.compile(r"(?<!\d)" + st + r"(?!\d)")
                for path in self.stamp.get(st, ()):
                    got = self.cite(path, pat, "%s cites %s", st, closed, free, want)
                    if got:
                        return got
                pat = re.compile(r"(?<!\d)" + st[9:] + r"(?!\d)")
                for path in self.six.get(st[9:], ()):
                    got = self.cite(path, pat, "%s cites %s (HHMMSS)", st[9:], closed, free, want)
                    if got:
                        return got
                continue
            if HEX_RE.fullmatch(n):
                # A dir named by a build sha (a Deck run dir): its sha cited
                # alone, or in full where the name is a prefix, pins it.
                pat = re.compile(r"(?<![\w.-])" + re.escape(n) + r"[0-9a-f]*(?![\w-])")
            elif "/" in n or "\\" in n:
                # Windows paths are cited in either case.
                flags = re.I if "\\" in n else 0
                pat = re.compile(r"(?<![\w.-])" + re.escape(n) + r"(?![\w-])", flags)
            else:
                continue
            for path, text in self.refs.files.items():
                if pat.search(text):
                    got = self.cite(path, pat, "%s names %s", n, closed, free, want)
                    if got:
                        return got
        if closed and want is None:
            first = next((n for n in names if n), "")
            self.released[first] = list(dict.fromkeys(closed))
            if any(FREED in x or pending.PRESSED in x for x in closed):
                self.freed_asked.update(asked)
        return None

    def cite(self, path, pat, fmt, what, closed, free=False, want=None):
        """The answer for path's citations of pat, or None when the judge
        finds every one of them closed (each added to closed). free: the
        name was given to --release-failsafe. want: answer only a live
        citation whose why it accepts (Pins.started)."""
        if self.pending is None:
            return fmt % (self.where(path), what)
        for m in pat.finditer(self.refs.files[path]):
            live, failsafe, why, line = self.pending.judge(path, m.start())
            where = "%s:%d" % (self.where(path), line)
            if live and failsafe and free and self.pending.releasable(why):
                closed.append("%s (%s%s)" % (where, FREED, why))
                continue
            if not live and pending.PRESSED in why and not free:
                # plan --pressure lets a task list's Backlog pin go only for
                # the names given to --release-failsafe: the task list keeps
                # it for work the tracker has not started yet.
                live = True
                why = "pending: %s; --pressure releases it only by name" % (
                    why[len("closed: ") :].replace(pending.PRESSED, "")
                )
            if live:
                if want is not None and not want(why):
                    continue
                return (fmt % (where, what)) + " (%s)" % why
            closed.append("%s (%s)" % (where, why))
        return None

    def golden(self, names):
        """The golden file that cites one of names (a stamp in it, its
        HHMMSS, or a path), or None. Every golden citation pins, so this
        needs no judge: plan --slim asks it before it overrides a pin."""
        if self._gold is None:
            self._gold = [p for p in self.refs.files if self.is_golden(p)]
            self._gold_text = "\n".join(self.refs.files[p] for p in self._gold)
        gold = self._gold
        if not gold:
            return None
        # plan --slim asks this for every dir and candidate of a topic: a
        # substring test on the joined texts spares the regex for names no
        # golden file holds, which is nearly all of them.
        text = self._gold_text
        for n in names:
            if not n:
                continue
            for st in refs_mod.STAMP_RE.findall(n):
                for tok in (st, st[9:]):
                    if tok not in text:
                        continue
                    pat = re.compile(r"(?<!\d)" + tok + r"(?!\d)")
                    for p in gold:
                        if pat.search(self.refs.files[p]):
                            return "%s cites %s (golden reference)" % (self.where(p), tok)
            if ("/" in n or "\\" in n) and n in text:
                pat = re.compile(r"(?<![\w.-])" + re.escape(n) + r"(?![\w-])")
                for p in gold:
                    if pat.search(self.refs.files[p]):
                        return "%s names %s (golden reference)" % (self.where(p), n)
        return None

    def golden_below(self, rel):
        """The golden file that names a path below rel (a topic, as cited
        from its runs root or the workspace: game-reset/frames/f1.bmp),
        or None."""
        self.golden(())
        text = self._gold_text
        if not self._gold or (rel + "/") not in text:
            return None
        # A bare game-reset/ names the topic too.
        pat = re.compile(r"(?<![\w.-])" + re.escape(rel) + r"/")
        for p in self._gold:
            if pat.search(self.refs.files[p]):
                return "%s names a path in %s (golden reference)" % (self.where(p), rel)
        return None

    def is_golden(self, path):
        return any(under(path, g) for g in getattr(self.refs, "golden", ()))


# The mark of a citation --release-failsafe let go, in Pins.released.
FREED = "fail safe released: "


# ---- helpers ------------------------------------------------------------------


def under(p, base):
    base = base.rstrip(os.sep) or os.sep
    return p == base or p.startswith(base.rstrip(os.sep) + os.sep)


# ---- the floor (D11.2): the refusals no benchdb.toml lifts --------------------
#
# Each entry is (kind, path). "tree": the path, anything below it and
# anything above it. "self": the path and anything above it (what is below
# may go by the roots). "bench": a bench base, where only
# <bench>/<game>/runs/<name> and below may go; the base, its game_files and
# its lock stay whatever a root's pattern says.

BENCH_RUN_RE = re.compile(r"[^/]+/runs/[^/]+(/.*)?")


def local_floor(cfg):
    home = os.path.expanduser("~")
    out = [("self", p) for p in (home, "/", "/tmp", "/var/tmp", "/private/tmp")]
    out += [("self", "/private/var/tmp"), ("self", cfg.dir)]
    out += [("tree", os.path.join(home, n)) for n in ("Games", ".recomp-mac.lock")]
    out += [("tree", "/Applications"), ("bench", os.path.join(home, "xbr-bench"))]
    if cfg.path:
        out.append(("tree", cfg.path))
    if cfg.db:
        d = os.path.dirname(cfg.db)
        out.append(("self", d))
        out += [("tree", cfg.db + x) for x in ("", "-wal", "-shm", "-journal")]
        out += [("tree", os.path.join(d, n)) for n in ("bench.db.lock", "db-backup")]
    for p in list(cfg.games.values()) + [cfg.toolkit, cfg.cli]:
        if p:
            out.append(("tree", p))
    # A floor path is matched as given and as its real path: /tmp is
    # /private/tmp on macOS, and a checkout may be reached through a link.
    real = [(k, spelling(os.path.realpath(p))) for k, p in out]
    return out + [x for x in real if x not in out]


def host_floor(h, roots, extra=()):
    """A host's floor, with ~ for its home (check_entry fills it from the
    listing; the apply scripts from $HOME). extra: bench_env_floor's."""
    out = list(extra)
    if h.os != "windows":
        out += [("self", p) for p in ("~", "/", "/tmp", "/var/tmp")]
        out += [("tree", "~/" + n) for n in ("Games", ".recomp-run.lock", ".steam")]
        out += [("tree", "~/.local/share/Steam"), ("tree", "~/xbr-bench/.bench-lock")]
        return out + [("bench", "~/xbr-bench")]
    drives = {"C:", "D:"} | {r.path[:2].upper() for r in roots if r.path[1:2] == ":"}
    for d in sorted(drives):
        out += [("self", d + "\\"), ("self", d + "\\xbr"), ("self", d + "\\Users")]
        out += [("tree", d + "\\xbr\\.bench-lock"), ("tree", d + "\\Windows")]
        out += [("tree", d + "\\Program Files"), ("tree", d + "\\Program Files (x86)")]
        out.append(("bench", d + "\\xbr\\bench"))
    return out


def bench_env_floor(cfg):
    """{host key: floor} from each game's scripts/bench.env: the BENCH_DIR
    a bench ships to is a bench base wherever it is (~/blx-bench, a data
    drive), and its game files, prefix and lock stay whole. A bench.env
    that does not read refuses the plan, as a missing pin source does."""
    from ..bench import config as bench_config

    home = os.path.expanduser("~")
    out = {}
    for d in sorted(cfg.games.values()):
        p = os.path.join(d, "scripts", "bench.env")
        if not os.path.isfile(p):
            continue
        try:
            env = bench_config.read_env_file(p, home)
        except (OSError, UnicodeDecodeError, bench_config.ConfigError) as e:
            raise DbError("cannot read %s for the bench floor: %s" % (p, e)) from e
        key = cfg.host_of_alias(env.get("BENCH_HOST", ""))
        if key is None:
            continue
        win = cfg.hosts[key].os == "windows"

        def host_path(v, win=win):
            # An unquoted ~ was expanded to this machine's home: it is the host's.
            if v == home or v.startswith(home + "/"):
                v = "~" + v[len(home) :]
            return v.replace("/", "\\") if win else v.rstrip("/")

        fl = out.setdefault(key, [])
        if env.get("BENCH_DIR"):
            fl.append(("bench", host_path(env["BENCH_DIR"])))
        for k in ("BENCH_GAME_FILES", "BENCH_PREFIX", "BENCH_LOCK"):
            if env.get(k):
                fl.append(("tree", host_path(env[k])))
    return out


def host_names(res, win, home):
    """The spellings a note may cite a host entry by besides its full path
    and its stamps: each ending of its path of two or more parts
    (runs/<sha>, blinx2/runs/<sha>, xbr-bench/blinx2/runs/<sha>; an ending
    also matches inside ~/... or a longer path), its path from ~ on a POSIX
    host, and on Windows each in both slash forms."""
    sep = "\\" if win else "/"
    parts = [x for x in res.split(sep) if x]
    out = []
    if not win and under_text(res, home, sep) and res != home:
        out.append("~/" + res[len(home.rstrip(sep)) + 1 :])
    # Longest first, so a refusal names the spelling the note used.
    for k in range(len(parts), 1, -1):
        tail = sep.join(parts[-k:])
        out.append(tail)
        if win:
            out.append(tail.replace("\\", "/"))
    return out


def floor_hit(floor, p, sep="/", fold=False):
    """The floor path p is refused by, or None."""
    a = p.lower() if fold else p
    for kind, n in floor:
        b = n.lower() if fold else n
        if under_text(b, a, sep):
            return n
        if kind == "tree" and under_text(a, b, sep):
            return n
        if kind == "bench" and under_text(a, b, sep):
            rest = a[len(b.rstrip(sep)) + 1 :].replace(sep, "/")
            if not BENCH_RUN_RE.fullmatch(rest):
                return n
    return None


def _fold(n):
    return unicodedata.normalize("NFC", n).casefold()


def spelling(p, cache=None):
    """p as the disk spells it, each name read back from its parent's
    listing. APFS is case- and normalisation-insensitive, and realpath
    keeps the spelling given: runs/b3-x would miss a [never] or a pin on
    runs/B3-X. A name not listed (gone, unreadable) is kept as given."""
    cache = {} if cache is None else cache
    out = os.sep if os.path.isabs(p) else ""
    for n in [x for x in p.split(os.sep) if x]:
        d = out or "."
        names = cache.get(d)
        if names is None:
            try:
                names = os.listdir(d)
            except OSError:
                names = []
            cache[d] = names
        if n not in names:
            hits = [x for x in names if _fold(x) == _fold(n)]
            if len(hits) == 1:
                n = hits[0]
        out = os.path.join(out, n)
    return out


def sh_quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def sh_path(p):
    """A host path for bash: a leading ~ is the remote $HOME."""
    if p == "~":
        return '"$HOME"'
    if p.startswith("~/"):
        return '"$HOME"/' + sh_quote(p[2:])
    return sh_quote(p)


def sh_array(name, items):
    return "%s=(%s)\n" % (name, " ".join(items))


def ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def ps_array(items):
    return "@(%s)" % ", ".join(items)


def host_text(name):
    """A host script without its #@ header lines."""
    with open(os.path.join(HOST_DIR, name), encoding="utf-8", newline="") as f:
        lines = f.read().splitlines(True)
    i = 0
    while i < len(lines) and lines[i].startswith("#@"):
        i += 1
    return "".join(lines[i:])


def span(days):
    """An age for a message: days, or hours under one day (guard_hours)."""
    if days < 1:
        return "%g hours" % round(days * 24, 2)
    return "%g days" % days


def plan_id(now=None):
    """The time and six letters: neither STAMP_RE nor SIX_RE finds a stamp
    in it, so a plan never pins what it names."""
    t = time.strftime("%Y%m%d%H%M%S", time.localtime(now))
    return "%s-%s" % (t, "".join(secrets.choice(string.ascii_lowercase) for _ in range(6)))


def agent():
    return os.environ.get("BENCHDB_AGENT") or os.environ.get("USER") or "unknown"


def sha_tree(d):
    """The sha256 of every regular file under d (no link followed)."""
    out = set()
    if not os.path.isdir(d):
        return out
    for dp, _dirs, files in os.walk(d, followlinks=False):
        for n in files:
            p = os.path.join(dp, n)
            if os.path.isfile(p) and not os.path.islink(p):
                out.add(refs_mod.sha256_file(p))
    return out


def has_dot_git(names):
    # APFS is case-insensitive: scratch/clone/.GIT is a repo there.
    return any(n.lower() == ".git" for n in names)


def git_dirs(top):
    """The repository checkouts under a worktree dir (a .git file or dir,
    in any case), without entering them or any link."""
    out = []
    for dp, dirs, files in os.walk(top, followlinks=False):
        if has_dot_git(files) or has_dot_git(dirs):
            out.append(dp)
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(dp, d))]
    return out


def main_of(checkout):
    """The main checkout of a linked worktree, from its .git file."""
    g = os.path.join(checkout, ".git")
    if not os.path.isfile(g):
        return None
    with open(g, encoding="utf-8", errors="replace") as f:
        text = f.read()
    gitdir = text.split("gitdir:", 1)[-1].strip()
    if not os.path.isabs(gitdir):
        # worktree.useRelativePaths writes it relative to the checkout.
        gitdir = os.path.normpath(os.path.join(checkout, gitdir))
    gitdir = gitdir.replace(os.sep, "/")
    if "/.git/worktrees/" not in gitdir:
        return None
    return gitdir.split("/.git/worktrees/")[0]


def all_git_dirs(top):
    """Every checkout at or under top, nested ones too (for the prune
    after a delete), without entering .git dirs or links."""
    out = []
    for dp, dirs, files in os.walk(top, followlinks=False):
        if has_dot_git(files) or has_dot_git(dirs):
            out.append(dp)
        dirs[:] = [
            d for d in dirs if d.lower() != ".git" and not os.path.islink(os.path.join(dp, d))
        ]
    return out


def is_git_dir(d):
    """A repository by its contents (a bare clone, a --separate-git-dir
    target, a .git dir under any name): HEAD, objects/ and refs/."""
    return (
        os.path.isfile(os.path.join(d, "HEAD"))
        and os.path.isdir(os.path.join(d, "objects"))
        and os.path.isdir(os.path.join(d, "refs"))
    )


def head_bytes(f, n, most=None):
    """The first n bytes of f when it is a regular file (of at most most
    bytes), else b"". A FIFO, socket or device is never opened: opening
    a FIFO blocks the plan, and clean holds its lock meanwhile (Opus
    review 4, 2026-11-06)."""
    try:
        st = os.lstat(f)
        if not stat.S_ISREG(st.st_mode) or (most is not None and st.st_size > most):
            return b""
        fd = os.open(f, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        try:
            return os.read(fd, n)
        finally:
            os.close(fd)
    except OSError:
        return b""


def gitdir_file(f):
    """Whether f is a small file that points at a git dir (gitdir: ...)."""
    return head_bytes(f, 7, 4096) == b"gitdir:"


def git_data(top, checkouts):
    """Why top holds git data that no judged checkout accounts for, or
    None: a .git (file, dir or link, in any case) beside the checkouts
    judged, a dir that is a repository by its contents, a file starting
    with gitdir:, a *.bundle, or a dir the walk could not read. A judged
    checkout's own .git is its rules' (the checkouts' own work)."""
    own = {os.path.join(os.path.normpath(c), ".git").lower() for c in checkouts}
    errs = []
    for dp, dirs, files in os.walk(top, followlinks=False, onerror=errs.append):
        keep = []
        for n in dirs:
            p = os.path.join(dp, n)
            if os.path.normpath(p).lower() in own:
                continue
            if n.lower() == ".git" or is_git_dir(p):
                return "%s is a git dir" % os.path.relpath(p, top)
            if not os.path.islink(p):
                keep.append(n)
        dirs[:] = keep
        for n in files:
            p = os.path.join(dp, n)
            if os.path.normpath(p).lower() in own:
                continue
            rel = os.path.relpath(p, top)
            if n.lower() == ".git":
                return "%s is a .git" % rel
            if n.lower().endswith(".bundle"):
                return "%s is a git bundle" % rel
            if not os.path.islink(p) and gitdir_file(p):
                return "%s points at a git dir" % rel
    if errs:
        return "cannot read %s" % (errs[0].filename or top)
    return None


def keeper(f):
    if f.lower().endswith(KEEP_SUFFIXES):
        return True
    if os.path.splitext(os.path.basename(f))[1]:
        return False
    # An extension-less script (#!/bin/sh).
    return head_bytes(f, 2) == b"#!"


def in_build_tree(f, top, seen):
    """Whether f lies in a CMake build dir below top (one holding
    CMakeCache.txt): its .txt and .py files are CMake's and its fetched
    deps', which go with the build tree. The climb stops at a checkout
    root or top and counts neither: a notes dir that holds a stray
    CMakeCache.txt is no build tree. seen caches each dir."""
    d = os.path.dirname(f)
    top = os.path.normpath(top)
    walked = []
    hit = False
    while under(d, top) and d != top:
        if d in seen:
            hit = seen[d]
            break
        if os.path.lexists(os.path.join(d, ".git")):
            break
        walked.append(d)
        if os.path.isfile(os.path.join(d, "CMakeCache.txt")):
            hit = True
            break
        d = os.path.dirname(d)
    for w in walked:
        seen[w] = hit
    return hit


def git_text(d, *args):
    """A git command's stdout in d, or None when it fails."""
    r = subprocess.run(["git", "-C", d, *args], capture_output=True)
    return r.stdout.decode(errors="replace") if r.returncode == 0 else None


def processes():
    """(pid, command, path) of every file a process visible to this user
    has open, its cwd and executables included, or None when they cannot
    be listed: lsof, else /proc."""
    try:
        r = subprocess.run(["lsof", "-n", "-w", "-F", "pcn"], capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        r = None
    if r is not None and r.stdout:
        out, pid, cmd = [], None, ""
        for line in r.stdout.decode(errors="replace").splitlines():
            if line[:1] == "p":
                pid, cmd = line[1:], ""
            elif line[:1] == "c":
                cmd = line[1:]
            elif line[:1] == "n" and pid is not None:
                out.append((pid, cmd, line[1:]))
        return out
    if not os.path.isdir("/proc/self"):
        return None
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % pid, encoding="utf-8", errors="replace") as f:
                cmd = f.read().strip()
        except OSError:
            continue
        links = ["/proc/%s/cwd" % pid, "/proc/%s/exe" % pid]
        try:
            fd = "/proc/%s/fd" % pid
            links += [os.path.join(fd, n) for n in os.listdir(fd)]
        except OSError:
            pass
        for link in links:
            try:
                out.append((pid, cmd, os.readlink(link)))
            except OSError:
                pass
    return out


# Untracked or ignored paths that are regenerable output, never an agent's
# work. A build* dir counts only with a CMakeCache.txt in it (refs.build_dir):
# build-notes/ is prose.
BUILD_OUTPUT_RE = re.compile(
    r"(^|/)(\.venv[^/]*|__pycache__|node_modules|[^/]*\.egg-info|\.pytest_cache"
    r"|\.ruff_cache|\.mypy_cache|xcuserdata)(/|$)|(^|/)\.DS_Store$|\.py[co]$"
)


def tracked_in(d):
    """Why a build output may not go because git tracks a file in it, or
    None. Outside any repository nothing is tracked; a git that cannot say
    keeps it."""
    r = subprocess.run(
        ["git", "-C", d, "ls-files", "-z", "--", "."], capture_output=True, timeout=120
    )
    if r.returncode != 0:
        err = r.stderr.decode(errors="replace").strip()
        if "not a git repository" in err:
            return None
        return "cannot list its tracked files (%s)" % (err or "git exited %d" % r.returncode)
    if r.stdout.strip(b"\0"):
        first = r.stdout.split(b"\0")[0].decode(errors="replace")
        return "git tracks files in it (%s)" % first
    return None


def build_output(d, path):
    path = path.rstrip("/")
    if BUILD_OUTPUT_RE.search(path):
        return True
    parts = path.split("/")
    return any(refs_mod.build_dir(os.path.join(d, *parts[:i]), parts[i]) for i in range(len(parts)))


def pipeline_output(d):
    """A game checkout's regenerable pipeline dirs (gen and the stage
    outputs), relative to it with a trailing /; none for another repo."""
    if not os.path.isfile(os.path.join(d, "game.toml")):
        return ()
    from .. import manifest

    try:
        m = manifest.load(d).m
    except Exception:
        return ()
    out = [m["pipeline"]["gen"]] + [m["pipeline"]["out"] + "/" + x for x in refs_mod.STAGE_DIRS]
    return tuple(x.strip("/") + "/" for x in out)


def repo_state(d):
    """One checkout's porcelain: (paths to keep, nested checkouts), or why
    it must stay. -z keeps a name git would C-quote (résumé.md) as bytes."""
    st = subprocess.run(
        ["git", "-C", d, "status", "--porcelain=v1", "-z", "--untracked-files=all"]
        + ["--ignored=matching"],
        capture_output=True,
    )
    if st.returncode != 0:
        return "git status failed in %s" % d
    regen = pipeline_output(d)
    keep, nested = [], []
    parts = st.stdout.split(b"\0")
    i = 0
    while i < len(parts):
        e = parts[i]
        i += 1
        if not e:
            continue
        xy, path = e[:2].decode(errors="replace"), os.fsdecode(e[3:])
        if xy[0] in "RC":
            i += 1  # the source path of a rename or copy follows
        if xy not in ("??", "!!"):
            return "uncommitted changes in %s (%s %s)" % (d, xy, path)
        if build_output(d, path) or path.startswith(regen):
            continue
        p = os.path.join(d, path)
        if os.path.isdir(p) and not os.path.islink(p) and os.path.lexists(os.path.join(p, ".git")):
            nested.append(os.path.normpath(p))
            continue
        keep.append(path.rstrip("/") if path.endswith("/") else path)
    # A HEAD no branch, tag or remote holds (a detached commit) is lost
    # with the worktree; a branch survives git worktree remove.
    head = subprocess.run(
        ["git", "-C", d, "rev-parse", "-q", "--verify", "HEAD"], capture_output=True
    )
    if head.returncode == 0:
        refs = subprocess.run(
            ["git", "-C", d, "for-each-ref", "--contains", "HEAD", "--count=1"]
            + ["refs/heads", "refs/tags", "refs/remotes"],
            capture_output=True,
        )
        if refs.returncode != 0:
            return "git for-each-ref failed in %s" % d
        if not refs.stdout.strip():
            return "HEAD %s in %s is on no branch or tag (its commits would be lost)" % (
                head.stdout.decode().strip()[:12],
                d,
            )
    return keep, nested


def regular_files(p):
    """The regular files at or under p, no link followed or listed, and the
    checkouts (a dir holding .git) found inside, which are judged as their
    own repos."""
    if os.path.islink(p):
        return [], []
    if os.path.isfile(p):
        return [p], []
    out, nested = [], []
    for dp, dirs, files in os.walk(p, followlinks=False):
        if dp != p and os.path.lexists(os.path.join(dp, ".git")):
            nested.append(os.path.normpath(dp))
            dirs[:] = []
            continue
        for n in files:
            f = os.path.join(dp, n)
            if os.path.isfile(f) and not os.path.islink(f):
                out.append(f)
    return out, nested


def same_file(a, b):
    try:
        if os.path.islink(b) or os.path.getsize(a) != os.path.getsize(b):
            return False
    except OSError:
        return False
    return refs_mod.sha256_file(a) == refs_mod.sha256_file(b)


def make_writable(top):
    """u+w on every entry that is not a link, never following one: an old
    read-only game_files copy goes with its tree, and a link to a read-only
    dir elsewhere leaves that dir as it was."""
    try:
        st = os.lstat(top)
    except OSError:
        return
    if stat.S_ISLNK(st.st_mode):
        return
    os.chmod(top, st.st_mode | stat.S_IWUSR, follow_symlinks=False)
    for dp, dirs, files in os.walk(top, followlinks=False):
        for n in dirs + files:
            p = os.path.join(dp, n)
            try:
                s = os.lstat(p)
            except OSError:
                continue
            if not stat.S_ISLNK(s.st_mode):
                os.chmod(p, s.st_mode | stat.S_IWUSR, follow_symlinks=False)


def disk(path):
    try:
        u = shutil.disk_usage(path)
        return u.total, u.free
    except OSError:
        return 0, 0


# ---- the plan -----------------------------------------------------------------


class Planner:
    """One plan's state: the config, the db, the pins, the items and the
    refusals."""

    def __init__(
        self,
        cfg,
        db,
        older_than=None,
        force_dirty=False,
        now=None,
        refs=None,
        judge=None,
        guard_hours=None,
        pressure=False,
    ):
        self.cfg, self.db = cfg, db
        # plan --pressure: every age capped at PRESSURE_DAYS (D2 of
        # benchdb-slim). Its pins go only by name (Pins.cite).
        self.pressure = pressure
        self.older_than = older_than
        self.force_dirty = force_dirty
        self.now = now if now is not None else time.time()
        self.refs = refs if refs is not None else refs_mod.collect(cfg)
        # judge is a pending.Pending (citations of closed work do
        # not pin), guard_hours the store and runs roots' short age.
        self.judge = judge
        self.guard_hours = guard_hours
        self.pins = Pins(self.refs, cfg.dir, judge)
        self.wt_roots = [
            os.path.realpath(r.path)
            for r in cfg.roots.values()
            if r.local and r.kind == "worktrees"
        ]
        self.items, self.refused = [], []
        self.seen = set()
        self.disks = {}
        self._decide = None
        self._gc_days = None
        self._floor = None
        self._names = {}
        self._bench_floor = None
        self._history = {}
        self._procs = False
        self.slim_stats = dict(topics=0, candidates=0, small=0)

    # ---- results -----------------------------------------------------------

    def add(self, root, path, rel, kind, size, mtime, rule, host="local", copy=None, age=None):
        if (host, path) in self.seen:
            return
        self.seen.add((host, path))
        it = dict(
            root=root.name,
            host=host,
            path=path,
            rel=rel,
            kind=kind,
            bytes=int(size),
            mtime=int(mtime),
            rule=rule,
            age=int((self.days(root) if age is None else age) * 86400),
        )
        if copy:
            # [source, destination] pairs remove_local copies first.
            it["copy"] = copy
        self.items.append(it)

    def refuse(self, path, why, root=None, host="local"):
        if (host, path) in self.seen:
            return
        self.seen.add((host, path))
        self.refused.append(dict(root=root.name if root else None, host=host, path=path, why=why))

    def days(self, root):
        """Guard 5's age: --older-than, else the root's days, else 2 for a
        runs root and the longest [bench.gc] days of the games (7 with no
        game) for the store and the hosts. guard_hours shortens the local
        store's and runs root's age; a runs topic gets at least a day, since
        its name rarely matches the worktree or item that writes it."""
        if self.older_than is not None:
            return float(self.older_than)
        if self.pressure:
            return min(self._days(root), PRESSURE_DAYS)
        return self._days(root)

    def _days(self, root):
        if root.days is not None:
            return root.days
        if self.guard_hours is not None and root.local and root.kind == "store":
            return self.guard_hours / 24.0
        if self.guard_hours is not None and root.local and root.kind == "runs":
            return max(self.guard_hours, RUNS_GUARD_HOURS) / 24.0
        if root.kind == "runs":
            return 2.0
        return self.gc_days()

    def gc_days(self):
        if self._gc_days is None:
            ds = [
                float(ingest.settings(self.cfg, g)["bench"]["gc"]["days"]) for g in self.cfg.games
            ]
            self._gc_days = max(ds) if ds else 7.0
        return self._gc_days

    def failing(self, rel):
        """Whether a store entry holds a run with a verdict other than pass:
        a failure's evidence keeps the games' [bench.gc] days, guard_hours
        or not."""
        like = rel.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
        return bool(
            self.db.sql(
                "SELECT 1 FROM verdicts v JOIN runs r ON r.id = v.run_id "
                "WHERE (r.relpath = ? OR r.relpath LIKE ? ESCAPE '\\') AND v.word != 'pass' "
                "LIMIT 1",
                (rel, like),
            )
        )

    def young(self, root, mtime, rel=None):
        d = self.days(root)
        if (
            rel is not None
            and (self.guard_hours is not None or self.pressure)
            and self.older_than is None
            and root.days is None
            and root.local
            and root.kind == "store"
            and self.failing(rel)
        ):
            # A failure's evidence keeps the [bench.gc] days; under
            # --pressure at least its 1 day, not guard_hours' few hours.
            floor = self.gc_days()
            if self.pressure:
                floor = min(floor, PRESSURE_DAYS)
            d = max(d, floor)
        return mtime > self.now - d * 86400, d

    # ---- local roots --------------------------------------------------------

    def local_roots(self):
        out = []
        for r in self.cfg.roots.values():
            if r.local:
                out.append((os.path.realpath(r.path), r))
        # The deepest root first: a store inside a runs root is the store.
        # At one path a deletable root comes first: an outputs root names a
        # checkout that a reference-only checkout root also names.
        out.sort(key=lambda x: (len(x[0]), x[1].deletable), reverse=True)
        return out

    def resolve(self, path):
        """Guard 1 for a local path: (root, resolved path, rel, lstat) or a
        refusal reason."""
        if ".." in path.replace("\\", "/").split("/"):
            return None, "a .. in the path"
        path = os.path.abspath(os.path.expanduser(path))
        parent = os.path.realpath(os.path.dirname(path))
        name = os.path.basename(path)
        res = os.path.join(parent, name)
        # Before any root, pattern, never or pin check, all of which compare
        # spellings: a variant would slip past every one of them.
        disk = spelling(res, self._names)
        if disk != res and os.path.lexists(res):
            return None, "spelled %s on disk" % disk
        root = None
        for base, r in self.local_roots():
            if res == base:
                return None, "the root %s itself" % r.name
            if under(parent, base):
                root = (base, r)
                break
        if root is None:
            return None, "outside the deletable roots"
        base, r = root
        if not r.deletable:
            return None, "under the reference-only root %s (%s)" % (r.name, r.kind)
        try:
            st = os.lstat(res)
        except OSError:
            return None, "does not exist"
        if not stat.S_ISLNK(st.st_mode) and os.path.realpath(res) != res:
            return None, "its real path is %s, not %s" % (os.path.realpath(res), res)
        rel = os.path.relpath(res, base).replace(os.sep, "/")
        return (r, res, rel, st), None

    def never_hit(self, host, path, output_of=None):
        """The never-path a local path is under or over: the built-in floor
        first, which no config lifts, then the config's [never].
        output_of: the checkout an outputs root names, for a build output
        in it (output_of): that one checkout's own floor and never entry do
        not keep it (they keep everything else in the checkout)."""
        if self._floor is None:
            self._floor = local_floor(self.cfg)
        floor = self._floor
        if output_of is not None:
            floor = [(k, n) for k, n in floor if not (k == "tree" and n == output_of)]
        hit = floor_hit(floor, path)
        if hit:
            return "%s (built in)" % hit
        for n in self.cfg.never.get(host, []):
            nr = spelling(os.path.realpath(n), self._names) if host == "local" else n
            if output_of is not None and nr == output_of:
                continue
            if under(path, nr) or under(nr, path):
                return n
        return None

    def check_local(self, path, inside=False):
        """Every guard for one local path; adds an item or a refusal.
        inside: a child of a topic dir being split, whose pattern its topic
        dir passed."""
        got, why = self.resolve(path)
        if got is None:
            # A .. path is shown as given: normalised, it would name another path.
            dotdot = ".." in path.replace("\\", "/").split("/")
            self.refuse(path if dotdot else os.path.abspath(path), why)
            return
        r, res, rel, st = got
        reused = self.reused_build(res)
        if reused:
            self.refuse(res, "%s's build trees are reused on purpose" % reused, r)
            return
        out = self.output_of(r, res, rel, st)
        if out is not None:
            return self.output(r, res, rel, st, out)
        if r.kind == "outputs":
            self.refuse(res, "not a build output (a CMake build tree or dist/.stage-*)", r)
            return
        kind = "link" if stat.S_ISLNK(st.st_mode) else None
        first = rel.split("/")[0]
        if r.kind == "store" and first in STORE_OWN:
            if first == PLANS and rel.count("/") == 1 and kind is None:
                return self._old_plan(r, res, rel, st)
            self.refuse(res, "the store's own %s" % first, r)
            return
        hit = self.never_hit("local", res)
        if hit:
            self.refuse(res, "under or over the never-path %s" % hit, r)
            return
        if (
            not inside
            and not r.matches(rel)
            and not (kind == "link" and r.kind == "store" and "/" not in rel)
            and not self.scratch_item(r, rel)
        ):
            self.refuse(res, "%s does not match the %s root's pattern" % (rel, r.name), r)
            return
        if r.own and st.st_uid != os.getuid():
            self.refuse(res, "owned by uid %d, not this user" % st.st_uid, r)
            return
        if kind == "link":
            # A link is only unlinked and its target stays, so no tree rule
            # applies; but its own name can be cited (a link other tools
            # rely on), and one made just now is still in use.
            src = self.pins.source(self.local_names(r, res, rel))
            if src:
                self.refuse(res, "pinned: %s" % src, r)
                return
            y, d = self.young(r, st.st_mtime)
            if y:
                self.refuse(res, "a link made within %s" % span(d), r)
                return
            self.add(r, res, rel, "link", 0, st.st_mtime, "a link (unlinked, target kept)")
            return
        if r.kind == "worktrees":
            kind = "worktree"
            src = self.pins.source(self.local_names(r, res, rel))
        else:
            kind = "tree" if stat.S_ISDIR(st.st_mode) else "file"
            src = self.pins.source(self.local_names(r, res, rel))
        if src:
            self.refuse(res, "pinned: %s" % src, r)
            return
        if kind == "tree":
            held = self.nested_pins(res, r)
            if held and (
                refs_mod.STAMP_RE.search(os.path.basename(res))
                or os.path.isfile(os.path.join(res, "run-info.txt"))
                or os.path.isdir(os.path.join(res, "bench-logs"))
            ):
                # A run is never taken apart: a pinned file in it keeps it
                # all. Nor is one bench's output dir (its bench.log and env
                # beside bench-logs/<stamp>), which tells how the run was made.
                self.refuse(
                    res,
                    "pinned: %s (in %s)" % (held[0][1], os.path.relpath(held[0][0], res)),
                    r,
                )
                return
            if held:
                return self.split(r, res, held)
        merged = unmerged = copy = None
        if kind == "worktree":
            why = self.live_tree(res)
            if why:
                self.refuse(res, why, r)
                return
            # One walk finds the checkouts both guard 4 and merged judge.
            err, checkouts, lost = self.scan(res)
            if err:
                unmerged = err
            else:
                merged, unmerged = self.merged(res, checkouts)
            if not self.force_dirty:
                if err:
                    self.refuse(res, err, r)
                    return
                kept = [] if merged else lost
                if kept:
                    why = "untracked files not under notes/%s/: %s" % (
                        os.path.basename(res),
                        ", ".join(sorted(x[0] for x in kept)[:8])
                        + (" ..." if len(kept) > 8 else ""),
                    )
                    if unmerged:
                        why += "; not merged: %s" % unmerged
                    self.refuse(res, why, r)
                    return
            if merged:
                copy, why = self.keepers(res, lost)
                if why and not self.force_dirty:
                    self.refuse(res, why, r)
                    return
                if copy:
                    many = "" if len(copy) == 1 else "s"
                    merged += "; keeps %d note%s or script%s (%s) in notes/%s/" % (
                        len(copy),
                        many,
                        many,
                        human(sum(os.lstat(x[0]).st_size for x in copy)),
                        os.path.basename(res),
                    )
                gone = sorted(x for x in lost if not x[2])
                if gone:
                    merged += "; %d untracked %s (%s): %s" % (
                        len(gone),
                        "file goes" if len(gone) == 1 else "files go",
                        human(sum(x[1] for x in gone)),
                        ", ".join(x[0] for x in gone[:5]) + (" ..." if len(gone) > 5 else ""),
                    )
        if r.kind == "store":
            why = self.store_dir(res, rel)
            if why:
                self.refuse(res, why, r)
                return
        if kind == "tree" and os.path.isfile(os.path.join(res, "run-info.txt")):
            if not os.path.isfile(os.path.join(res, "exit-code")):
                self.refuse(res, "a run with no exit-code (being written)", r)
                return
        live = self.live(r, rel)
        if live:
            self.refuse(res, live, r)
            return
        if self.scratch_item(r, rel):
            # A live session's scratch: its own files may be in use now.
            why = self.open_in(res, strict=True)
            if why:
                self.refuse(res, why, r)
                return
        mt = refs_mod.newest_mtime(res)
        if merged is not None:
            # Its work is on the integration branch and no agent is in it:
            # its age tells nothing more.
            self.add(r, res, rel, kind, refs_mod.allocated(res), mt, merged, copy=copy)
            return
        y, d = self.young(r, mt, rel)
        if y:
            why = "written within %s" % span(d)
            if unmerged:
                why += "; not merged: %s" % unmerged
            self.refuse(res, why, r)
            return
        if kind == "worktree":
            rule = "a worktree with its notes kept, older than %s" % span(d)
        elif r.kind == "store" and self.has_rows(rel):
            rule = "an unparsed run older than %s" % span(d)
        else:
            rule = "older than %s" % span(d)
        self.add(r, res, rel, kind, refs_mod.allocated(res), mt, rule)

    def scratch_item(self, r, rel):
        """Whether rel is one item of a session's scratchpad in a scratch
        root: <entry>/scratchpad/<name>, or <entry>/<name> when the entry
        the pattern matches is the scratchpad itself. The session's dir as
        a whole stays an explicit-path delete; one finished item (a 5 GB
        test tree) may go while the session lives."""
        if r.kind != "scratch" or "/" not in rel:
            return False
        head, name = rel.rsplit("/", 1)
        if name in ("", ".", ".."):
            return False
        if head.split("/")[-1] == SCRATCHPAD and r.matches(head):
            return True
        if "/" in head and head.endswith("/" + SCRATCHPAD):
            return r.matches(head[: -len(SCRATCHPAD) - 1])
        return False

    def open_in(self, top, strict=False):
        """Why top is in use: a process has a file in it (its cwd, an
        executable, any open file), or None. strict: with no process list
        it may be in use, so that is the reason."""
        if self._procs is False:
            self._procs = processes()
        if self._procs is None and strict:
            return "the processes could not be listed (it may be in use)"
        for pid, cmd, path in self._procs or ():
            if under(path, top):
                return "live: pid %s (%s) has %s open" % (
                    pid,
                    cmd or "?",
                    os.path.relpath(path, top),
                )
        return None

    # ---- build outputs -------------------------------------------------------

    def output_of(self, r, res, rel, st):
        """What a build output is ('a CMake build tree', 'a package stage'),
        or None. An outputs root's entry: a CMake tree (build*, *-ctest)
        at its top, or dist/.stage-*. A worktrees root's sub-item: a CMake
        tree at wt/<name>/<tree> or wt/<name>/<checkout>/<tree>. A CMake
        tree holds CMakeCache.txt: a spec dir named build-notes does not."""
        if not stat.S_ISDIR(st.st_mode):
            return None
        parts = rel.split("/")
        name = parts[-1]
        cmake = OUTPUT_TREE_RE.fullmatch(name) and os.path.isfile(
            os.path.join(res, "CMakeCache.txt")
        )
        if r.kind == "outputs":
            if len(parts) == 1 and cmake:
                return "a CMake build tree"
            if OUTPUT_STAGE_RE.fullmatch(rel):
                return "a package stage"
            return None
        if r.kind == "worktrees" and len(parts) in (2, 3) and cmake and r.matches(parts[0]):
            return "a CMake build tree"
        return None

    def output(self, r, res, rel, st, what):
        """Guards for a build output: no merge check and no pins (it is
        rebuilt from the sources, and a note naming it cites a path, not
        evidence), but the floor, the pattern, no tracked file in it, no
        process in it, its worktree not live, and OUTPUT_DAYS since its last
        write."""
        own = os.path.realpath(r.path) if r.kind == "outputs" else None
        hit = self.never_hit("local", res, output_of=own)
        if hit:
            self.refuse(res, "under or over the never-path %s" % hit, r)
            return
        if r.kind == "outputs" and not r.matches(rel):
            self.refuse(res, "%s does not match the %s root's pattern" % (rel, r.name), r)
            return
        if r.own and st.st_uid != os.getuid():
            self.refuse(res, "owned by uid %d, not this user" % st.st_uid, r)
            return
        why = tracked_in(res)
        if why:
            self.refuse(res, why, r)
            return
        if r.kind == "worktrees":
            # The worktree's agent may be mid-build with no file open (between
            # steps): its started item or a process anywhere in its dir keeps
            # the tree, as it keeps the whole dir.
            why = self.live_tree(os.path.join(os.path.realpath(r.path), rel.split("/")[0]))
            if why:
                self.refuse(res, why, r)
                return
        why = self.open_in(res, strict=True)
        if why:
            self.refuse(res, why, r)
            return
        if self.older_than is not None:
            d = float(self.older_than)
        elif r.kind == "outputs" and r.days is not None:
            d = r.days
        else:
            d = OUTPUT_DAYS
        if self.older_than is None and self.pressure:
            d = min(d, PRESSURE_DAYS)
        mt = refs_mod.newest_mtime(res)
        if mt > self.now - d * 86400:
            self.refuse(res, "written within %s" % span(d), r)
            return
        self.add(
            r,
            res,
            rel,
            "tree",
            refs_mod.allocated(res),
            mt,
            "%s, older than %s" % (what, span(d)),
            age=d,
        )

    def live(self, r, rel):
        """Why a runs-root entry is being written now, or None. Only with
        guard_hours or --pressure: otherwise the roots' days keep a live
        topic anyway, and pressure's 1 day may not."""
        if self.judge is None or r.kind != "runs":
            return None
        if self.guard_hours is None and not self.pressure:
            return None
        return self.judge.live_topic(rel.split("/")[0], self.wt_roots)

    def local_names(self, r, res, rel):
        """The spellings a note may cite a local entry by: its stamp (in any
        of them), its path below the root, from the workspace and in full."""
        return [rel, os.path.basename(res), os.path.relpath(res, self.cfg.dir), res]

    def nested_pins(self, res, r):
        """Guard 3 below a tree: a topic dir (runs/ab-fade, a store copy)
        holds runs whose stamps a note cites while its own name cites
        nothing. Each cited stamped dir or file inside, with its citation;
        a cited dir is not walked further."""
        base = os.path.realpath(r.path)
        out = []
        for dp, dirs, files in os.walk(res, followlinks=False):
            keep = []
            for n in sorted(dirs) + sorted(files):
                p = os.path.join(dp, n)
                src = None
                if refs_mod.STAMP_RE.search(n):
                    src = self.pins.source(
                        [n, os.path.relpath(p, base), os.path.relpath(p, self.cfg.dir)]
                    )
                if src:
                    out.append((p, src))
                elif n in dirs:
                    keep.append(n)
            dirs[:] = keep
        return out

    def split(self, r, res, held):
        """A topic dir kept only for the pinned runs inside it keeps just
        those: each other child is judged alone, with every guard, and the
        topic dir stays until it is empty (the user, 2026-10-25). A topic
        dir cited as a whole never gets here: it stays whole."""
        first = os.path.relpath(held[0][0], res)
        self.refuse(
            res,
            "kept until empty: %d nested run%s pinned (%s: %s)"
            % (len(held), "" if len(held) == 1 else "s", first, held[0][1]),
            r,
        )
        for n in sorted(os.listdir(res)):
            self.check_local(os.path.join(res, n), inside=True)

    def _old_plan(self, r, res, rel, st):
        y, d = self.young(r, st.st_mtime)
        if y:
            self.refuse(res, "a plan written within %s" % span(d), r)
            return
        self.add(r, res, rel, "plan", st.st_blocks * 512, st.st_mtime, "an old plan")

    def store_dir(self, res, rel):
        """Guard 6 for a whole store entry: None when it may go whole (an
        unparsed run, or a topic copy whose runs are all gone), else why."""
        like = rel.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
        rows = self.db.sql(
            "SELECT status FROM runs WHERE relpath = ? OR relpath LIKE ? ESCAPE '\\'",
            (rel, like),
        )
        if rows and all(x["status"] == "unparsed" for x in rows):
            return None
        if rows:
            return "a run in the db: its large files go by retention (D10), its rows stay"
        if refs_mod.RUN_RE.match(os.path.basename(res)):
            return "a run not in the db: benchdb import first"
        if os.path.isdir(res) and not os.path.islink(res):
            for dp, dirs, _files in os.walk(res, followlinks=False):
                for n in dirs:
                    if refs_mod.RUN_RE.match(n):
                        return (
                            "holds runs not in the db (%s): benchdb import first"
                            % os.path.relpath(os.path.join(dp, n), res)
                        )
        return None

    def scan(self, top):
        """Guard 4's walk of a worktree dir: (why it must stay whatever,
        every checkout in it, the untracked files it alone holds). A file
        is held elsewhere when it is committed on a branch, regenerable
        build output, or a copy (by sha) of a file under notes/<name>/ or
        of the same path in the main checkout. Each lost file is (path
        below the dir, bytes, whether it is a note or script to keep)."""
        notes = self.notes_root()
        name = os.path.basename(top)
        trees = {}
        have = None
        lost = []

        def keep(f):
            nonlocal have
            if have is None:
                have = sha_tree(os.path.join(notes, name)) if notes else set()
            if refs_mod.sha256_file(f) not in have:
                lost.append(
                    (
                        os.path.relpath(f, top),
                        os.lstat(f).st_size,
                        keeper(f) and not in_build_tree(f, top, trees),
                    )
                )

        checkouts = [os.path.normpath(c) for c in git_dirs(top)]
        queue = list(checkouts)
        while queue:
            d = queue.pop(0)
            got = repo_state(d)
            if isinstance(got, str):
                return got, checkouts, lost
            files_at, nested = got
            queue += nested
            checkouts += nested
            main = main_of(d)
            regen = pipeline_output(d)
            for rel in files_at:
                p = os.path.join(d, rel)
                if not os.path.lexists(p):
                    return "cannot read an untracked name in %s: %r" % (d, rel), checkouts, lost
                files, more = regular_files(p)
                queue += more
                checkouts += more
                for f in files:
                    frel = os.path.relpath(f, d).replace(os.sep, "/")
                    # An ignored src/recomp/ holds gen/: judged file by file.
                    if build_output(d, frel) or frel.startswith(regen):
                        continue
                    if main and same_file(f, os.path.join(main, frel)):
                        continue
                    keep(f)
        # Files beside the checkouts (wt/<name>/NOTES.md, a scratch dir) are
        # in no repo: they are kept only as copies under notes/<name>/.
        inside = {os.path.normpath(c) for c in checkouts}
        errs = []
        for dp, dirs, files in os.walk(top, followlinks=False, onerror=errs.append):
            dirs[:] = [x for x in dirs if os.path.normpath(os.path.join(dp, x)) not in inside]
            for n in files:
                f = os.path.join(dp, n)
                if os.path.islink(f) or not os.path.isfile(f):
                    continue
                # A .venv or node_modules beside the checkouts regenerates
                # as it does inside one.
                if build_output(top, os.path.relpath(f, top).replace(os.sep, "/")):
                    continue
                keep(f)
        if errs:
            # An unread dir may hold anything: its files are not known kept.
            return "cannot read %s" % (errs[0].filename or top), checkouts, lost
        return None, checkouts, lost

    # ---- merged worktrees ----------------------------------------------------

    def reused_build(self, res):
        """The wt/<name> of REUSED_BUILDS that res is or lies in, by its
        realpath, under any worktrees root: an outputs root or a link
        pointed into it is refused as well."""
        real = os.path.realpath(res)
        for w in self.cfg.roots.values():
            if not (w.local and w.kind == "worktrees"):
                continue
            for name in REUSED_BUILDS:
                d = os.path.realpath(os.path.join(w.path, name))
                if real == d or real.startswith(d + os.sep):
                    return "wt/" + name
        return None

    def live_tree(self, top):
        """Why a worktree dir is in use now, or None: a process has a file
        (its cwd, an executable, any open file) in it, or (with tracker states) a started
        item carries its name as agent:<name> or its blxNNN."""
        why = self.open_in(top)
        if why:
            return why
        if self.judge is not None:
            why = self.judge.live_topic(os.path.basename(top), ())
            if why:
                return why
        return None

    def integration(self, main):
        """A repo's integration branch: [clean.integration] by its main
        checkout, else a game's [bench] main_branch, else main."""
        real = os.path.realpath(main)
        for p, b in self.cfg.integration.items():
            if os.path.realpath(p) == real:
                return b
        if os.path.isfile(os.path.join(main, "game.toml")):
            from .. import manifest

            try:
                return manifest.load(main).m["bench"]["main_branch"]
            except Exception:
                pass
        return "main"

    def history(self, main, branch):
        """The tip shas an integration branch's commit bodies name, each
        with the commit naming it; None when the branch is missing."""
        k = (os.path.realpath(main), branch)
        if k not in self._history:
            text = git_text(main, "log", "--format=%H%x00%B%x1e", "refs/heads/" + branch)
            if text is None:
                self._history[k] = None
            else:
                tips = {}
                for rec in text.split("\x1e"):
                    parts = rec.strip("\n").split("\0", 1)
                    if len(parts) < 2:
                        continue
                    for m in TIP_RE.finditer(parts[1]):
                        tips.setdefault(m.group(1), parts[0])
                self._history[k] = tips
        return self._history[k]

    def own_commit(self, d, head):
        """Whether HEAD is a commit made in this worktree: its HEAD reflog
        has an entry that made it (OWN_WORK_RE), or a rebase whose result
        is not where it started (onto)."""
        log = git_text(d, "log", "-g", "--format=%H %gs", "HEAD")
        rows = [x.split(" ", 1) for x in (log or "").splitlines()]
        rows = [x if len(x) == 2 else [x[0], ""] for x in rows]
        for i, (sha, subject) in enumerate(rows):
            if sha != head:
                continue
            if OWN_WORK_RE.match(subject):
                return True
            if REBASE_END_RE.match(subject):
                # The log is newest first: the start is further down.
                onto = next((x[0] for x in rows[i + 1 :] if REBASE_START_RE.match(x[1])), None)
                if onto is not None and onto != head:
                    return True
        return False

    def reflog_only(self, d):
        """A commit that only this worktree's HEAD reflog holds (it goes
        with the worktree), or None: any sha HEAD was at that no shared
        ref reaches, such as a detached commit or merge left by a checkout,
        a reset or a switch back to the branch. Exempt are only an amend's
        predecessor and a finished rebase's start, picks and original tip;
        the amend and the finish are checked themselves (Opus reviews 2
        and 3, 2026-11-06). "?" when it cannot be checked."""
        log = git_text(d, "log", "-g", "--format=%H %gs", "HEAD")
        if not (log or "").strip():
            # Deleted, expired or never written (logAllRefUpdates=false):
            # what HEAD held is unknown (Opus review 4).
            return "?"
        rows = [x.split(" ", 1) for x in log.splitlines()]
        rows = [x if len(x) == 2 else [x[0], ""] for x in rows]
        rows.reverse()  # oldest first
        exempt = set()
        for i, (_sha, subject) in enumerate(rows):
            if subject.startswith("commit (amend)") and i:
                exempt.add(i - 1)
            elif REBASE_START_RE.match(subject):
                stop = next(
                    (j for j in range(i + 1, len(rows)) if REBASE_STOP_RE.match(rows[j][1])),
                    None,
                )
                # An aborted, restarted or unfinished rebase replaced nothing.
                if stop is not None and REBASE_END_RE.match(rows[stop][1]):
                    exempt.update(range(max(i - 1, 0), stop))
        check = {sha for i, (sha, _s) in enumerate(rows) if i not in exempt}
        if not check:
            return None
        refs = git_text(d, "for-each-ref", "--format=%(refname)")
        if refs is None:
            return "?"
        # Per-worktree refs go with the worktree.
        shared = [
            x
            for x in refs.split()
            if not x.startswith(("refs/worktree/", "refs/bisect/", "refs/rewritten/"))
        ]
        # The branches' reflogs stay in the main repo: a branch's commits
        # from before its rebase are held there (Opus review 4).
        heads = [x for x in shared if x.startswith("refs/heads/")]
        held = git_text(d, "log", "-g", "--format=%H", *heads) if heads else ""
        if held is None:
            return "?"
        r = subprocess.run(
            ["git", "-C", d, "rev-list", "--stdin"],
            input="".join(x + "\n" for x in sorted(check))
            + "".join("^%s\n" % x for x in shared)
            + "".join("^%s\n" % x for x in sorted(set(held.split()))),
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            return "?"
        out = r.stdout.split()
        return out[0] if out else None

    def unique_tip(self, d, tip):
        if len(tip) >= TIP_UNIQUE:
            return True
        out = git_text(d, "rev-parse", "--disambiguate=" + tip)
        return out is not None and len(out.split()) == 1

    def notes_root(self):
        for r in self.cfg.roots.values():
            if r.local and r.kind == "notes":
                return r.path
        return None

    def keepers(self, top, lost):
        """The [source, destination] copies that keep a merged dir's lost
        notes and scripts under notes/<name>/, and why they cannot be
        made: no notes root, or a destination holding other bytes."""
        keep = sorted(x[0] for x in lost if x[2])
        if not keep:
            return [], None
        notes = self.notes_root()
        name = os.path.basename(top)
        if notes is None:
            return [], "no notes root to copy its notes and scripts to: %s" % ", ".join(keep[:8])
        big = [x[0] for x in lost if x[2] and x[1] > refs_mod.MAX_REF_FILE]
        if big:
            # notes/ is a ref source, and every later plan refuses a file
            # it cannot read whole.
            return [], "notes or scripts over %d MB, too big for notes/: %s" % (
                refs_mod.MAX_REF_FILE >> 20,
                ", ".join(sorted(big)[:8]) + (" ..." if len(big) > 8 else ""),
            )
        copy, clash = [], []
        for rel in keep:
            dst = os.path.join(notes, name, rel)
            # scan found no copy of these bytes under notes/<name>/.
            if os.path.lexists(dst):
                clash.append(rel)
            else:
                copy.append([os.path.join(top, rel), dst])
        if clash:
            return copy, "notes/%s/ already has other bytes at: %s" % (
                name,
                ", ".join(clash[:8]) + (" ..." if len(clash) > 8 else ""),
            )
        return copy, None

    def merged_checkout(self, d, top):
        """(how, None) when one checkout's HEAD is merged work, else (None,
        why not). Its tracked state is guard 4's (repo_state)."""
        rel = os.path.relpath(d, top)
        main = main_of(d)
        if main is None:
            # A clone (or a main checkout): its commits may live only here.
            return None, "%s is no linked worktree" % rel
        if under(os.path.realpath(main), os.path.realpath(top)):
            return None, "%s: its main checkout %s is in the dir" % (rel, main)
        head = (git_text(d, "rev-parse", "-q", "--verify", "HEAD^{commit}") or "").strip()
        if not head:
            return None, "%s: no HEAD" % rel
        name = (git_text(d, "symbolic-ref", "-q", "--short", "HEAD") or "").strip()
        name = name or "detached HEAD"
        branch = self.integration(main)
        tips = self.history(main, branch)
        if tips is None:
            return None, "%s: no integration branch %s" % (rel, branch)
        gd = (git_text(d, "rev-parse", "--absolute-git-dir") or "").strip()
        busy = [x for x in IN_PROGRESS if gd and os.path.lexists(os.path.join(gd, x))]
        if not gd or busy:
            return None, "%s: %s" % (
                rel,
                "its git dir is unreadable" if not gd else "%s in its git dir" % busy[0],
            )
        lost = self.reflog_only(d)
        if lost == "?":
            return None, "%s: its HEAD reflog or refs cannot be read" % rel
        if lost:
            return None, "%s: commit %s is only in its HEAD reflog" % (rel, lost[:12])
        r = subprocess.run(
            ["git", "-C", d, "merge-base", "--is-ancestor", head, "refs/heads/" + branch],
            capture_output=True,
        )
        ancestor = r.returncode == 0
        if not self.own_commit(d, head):
            why = "%s: HEAD %s is no commit made in it" % (rel, head[:12])
            if not ancestor or name != "detached HEAD":
                return None, why
            # A test checkout of a merged commit: nothing of its own to
            # lose once nobody has written in the dir for a day.
            quiet = (self.now - refs_mod.newest_mtime(top)) / 86400.0
            if quiet < DETACHED_QUIET_DAYS:
                return None, "%s, and the dir was written within %s" % (
                    why,
                    "a day" if DETACHED_QUIET_DAYS == 1 else span(DETACHED_QUIET_DAYS),
                )
            return "%s: detached HEAD %s is in %s, nothing written for %s" % (
                rel,
                head[:12],
                branch,
                span(round(quiet, 1)),
            ), None
        if ancestor:
            return "%s: %s %s is in %s" % (rel, name, head[:12], branch), None
        for tip, at in sorted(tips.items()):
            if head.startswith(tip) and self.unique_tip(d, tip):
                return "%s: %s squash-merged, tip %s in %s %s" % (
                    rel,
                    name,
                    tip,
                    branch,
                    at[:12],
                ), None
        return None, "%s: %s %s is not in %s" % (rel, name, head[:12], branch)

    def merged(self, top, checkouts):
        """(rule, None) when every checkout in a worktree dir (as scan
        found them) holds only merged work, else (None, why not). Merged
        is: a linked worktree whose main checkout is outside the dir, a
        HEAD the worktree committed itself, and that HEAD an ancestor of
        its repo's integration branch or a tip a squash merge's body names
        ("tip <sha>"). Tracked edits are scan's. It needs the tracker
        states, so a started item tells a live agent, and the process
        list."""
        if self.judge is None or self.judge.items is None:
            # No reason shown: without the tracker the guards are as before.
            return None, None
        if self._procs is None:
            return None, "the processes could not be listed"
        checkouts = {os.path.normpath(c) for c in checkouts}
        # Git data no checkout accounts for (a bare clone, a bundle, a
        # .GIT) would go as untracked files: its commits may be the only
        # copy (Opus review 2, 2026-11-06).
        why = git_data(top, checkouts)
        if why:
            return None, ("no checkout judged, yet %s" if not checkouts else "%s") % why
        if not checkouts:
            # No checkout left (the user, 2026-11-06), so no .git at all.
            return "a worktree dir with no checkout left, its notes kept", None
        stray = sorted(
            os.path.relpath(x, top)
            for x in {os.path.normpath(x) for x in all_git_dirs(top)} - checkouts
        )
        if stray:
            return None, "%s has a .git no walk judged" % stray[0]
        hows = []
        for d in sorted(checkouts):
            how, why = self.merged_checkout(d, top)
            if how is None:
                return None, why
            hows.append(how)
        return "a merged worktree, its notes kept (%s)" % "; ".join(hows), None

    # ---- store sweeps and retention ----------------------------------------

    def decisions(self):
        if self._decide is None:

            def pinned(r):
                return self.pins.source([r["relpath"], r["relpath"].split("/")[-1]])

            young = self.guard_hours / 24.0 if self.guard_hours is not None else None
            self._decide = retain.decide(
                self.db, self.cfg, pinned=pinned, now=self.now, young_days=young
            )
        return self._decide

    def sweep_local(self, r):
        base = os.path.realpath(r.path)
        if not os.path.isdir(base):
            self.refuse(base, "the root %s does not exist" % r.name, r)
            return
        if r.kind == "outputs":
            # Only the shapes an outputs root holds: the rest of a checkout
            # is its sources.
            names = sorted(os.listdir(base))
            cands = [n for n in names if OUTPUT_TREE_RE.fullmatch(n)]
            dist = os.path.join(base, "dist")
            if os.path.isdir(dist) and not os.path.islink(dist):
                cands += ["dist/" + n for n in sorted(os.listdir(dist)) if n.startswith(".stage-")]
            for n in cands:
                p = os.path.join(base, *n.split("/"))
                if os.path.isdir(p) and not os.path.islink(p) and r.matches(n):
                    self.check_local(p)
            return
        for n in sorted(os.listdir(base)):
            p = os.path.join(base, n)
            if r.kind == "store":
                if n == PLANS and os.path.isdir(p) and not os.path.islink(p):
                    for x in sorted(os.listdir(p)):
                        self.check_local(os.path.join(p, x))
                    continue
                if n in STORE_OWN:
                    continue
                if not os.path.islink(p) and r.matches(n) and self.has_rows(n):
                    # A run in the db is retention's (below), not a whole delete.
                    if not self.all_unparsed(n):
                        continue
            elif not r.matches(n) and not os.path.islink(p):
                continue
            self.check_local(p)
        if r.kind == "store":
            self.retention(r, base)

    def has_rows(self, rel):
        return bool(self.db.sql("SELECT 1 FROM runs WHERE relpath = ? LIMIT 1", (rel,)))

    def all_unparsed(self, rel):
        rows = self.db.sql("SELECT status FROM runs WHERE relpath = ?", (rel,))
        return all(x["status"] == "unparsed" for x in rows)

    def retention(self, r, base):
        """Guard 6: the heavy files of the runs D10 lets go."""
        dec = self.decisions()
        gone = [rid for rid, (keep, _why) in dec.items() if not keep]
        if not gone:
            return
        q = (
            "SELECT a.relpath, a.kind, a.bytes, r.relpath AS run FROM artifacts a "
            "JOIN runs r ON r.id = a.run_id WHERE a.root = ? AND a.heavy = 1 "
            "AND a.state = 'present' AND a.run_id IN (%s) ORDER BY a.relpath"
        )
        run_mt = {}
        for i in range(0, len(gone), 500):
            chunk = gone[i : i + 500]
            for a in self.db.sql(q % ",".join("?" * len(chunk)), [r.name] + chunk):
                p = os.path.join(base, *a["relpath"].split("/"))
                # Guard 5 on the whole run: its start can be old while a
                # re-pull, a re-judge or a copied-in dump wrote it today.
                run = os.path.join(base, *a["run"].split("/"))
                if run not in run_mt:
                    run_mt[run] = refs_mod.newest_mtime(run) if os.path.isdir(run) else 0
                y, d = self.young(r, run_mt[run])
                if y:
                    self.refuse(p, "its run was written within %s" % span(d), r)
                    continue
                got, why = self.resolve(p)
                if got is None:
                    if why != "does not exist":
                        self.refuse(p, why, r)
                    continue
                rr, res, rel, st = got
                if rr.name != r.name or not r.matches(rel.split("/")[0]):
                    self.refuse(res, "not a run's file in the %s root" % r.name, r)
                    continue
                hit = self.never_hit("local", res)
                if hit:
                    self.refuse(res, "under or over the never-path %s" % hit, r)
                    continue
                kind = "link" if stat.S_ISLNK(st.st_mode) else "heavy"
                mt = st.st_mtime if kind == "link" else refs_mod.newest_mtime(res)
                size = 0 if kind == "link" else refs_mod.allocated(res)
                self.add(r, res, rel, kind, size, mt, "superseded (D10): %s" % a["kind"])

    def frames(self, r, within=()):
        """plan --frames: the frame dumps of the settled runs in
        root r whose every verdict is pass (at least one), when nothing
        live pins the run. The verdict judges the end: a golden run is
        stopped (124, -2, -9) and a crash is FAIL-RUN, so the exit code
        only has to be known. within: realpaths that
        bound the runs (the plan's explicit targets)."""
        base = os.path.realpath(r.path)
        rows = self.db.sql(
            "SELECT r.id, r.relpath AS run, r.exit_code, a.relpath FROM artifacts a "
            "JOIN runs r ON r.id = a.run_id WHERE a.root = ? AND a.kind = 'frames' "
            "AND a.state = 'present' ORDER BY a.relpath",
            (r.name,),
        )
        words = {}
        for v in self.db.sql("SELECT run_id, word FROM verdicts WHERE run_id IS NOT NULL"):
            words.setdefault(v["run_id"], set()).add(v["word"])
        for a in rows:
            p = os.path.join(base, *a["relpath"].split("/"))
            run = os.path.join(base, *a["run"].split("/"))
            if within and not any(run == w or under(run, w) or under(w, run) for w in within):
                continue
            if not os.path.lexists(p):
                continue
            w = words.get(a["id"], set())
            if w != {"pass"}:
                why = "verdicts %s" % "/".join(sorted(w)) if w else "no verdict"
                self.refuse(p, "frames kept: %s" % why, r)
                continue
            if a["exit_code"] is None:
                self.refuse(p, "frames kept: no exit code parsed", r)
                continue
            if not os.path.isfile(os.path.join(run, "exit-code")) and os.path.isfile(
                os.path.join(run, "run-info.txt")
            ):
                self.refuse(p, "a run with no exit-code (being written)", r)
                continue
            rel_run = os.path.relpath(run, base).replace(os.sep, "/")
            names = self.local_names(r, run, rel_run) + [
                os.path.relpath(p, base).replace(os.sep, "/")
            ]
            src = self.pins.source(names)
            if src:
                self.refuse(p, "pinned: %s" % src, r)
                continue
            live = self.live(r, rel_run)
            if live:
                self.refuse(p, live, r)
                continue
            y, d = self.young(r, refs_mod.newest_mtime(run))
            if y:
                self.refuse(p, "its run was written within %s" % span(d), r)
                continue
            got, why = self.resolve(p)
            if got is None:
                self.refuse(p, why, r)
                continue
            rr, res, rel, st = got
            if rr.name != r.name or not r.matches(rel.split("/")[0]):
                self.refuse(res, "not a run's file in the %s root" % r.name, r)
                continue
            hit = self.never_hit("local", res)
            if hit:
                self.refuse(res, "under or over the never-path %s" % hit, r)
                continue
            if stat.S_ISLNK(st.st_mode):
                self.refuse(res, "frames that are a link", r)
                continue
            self.add(
                r,
                res,
                rel,
                "frames",
                refs_mod.allocated(res),
                refs_mod.newest_mtime(res),
                "frames of a passing run",
            )

    # ---- plan --slim (benchdb-slim D1) -----------------------------------------

    def slim(self, r, within=()):
        """plan --slim: the bulk of each topic in runs root r (within:
        realpaths that bound it). A file with a [clean.slim] suffix or a
        dir matching its dirs, of min_mb or more, older than its days. The
        topic's own pin and its runs' stamp pins are overridden, and each
        row names them; a golden reference, a live citation of a path below
        the topic, a live topic and a never path still keep."""
        base = os.path.realpath(r.path)
        if not os.path.isdir(base):
            self.refuse(base, "the root %s does not exist" % r.name, r)
            return
        conf = self.cfg.slim
        if self.older_than is not None:
            days = float(self.older_than)
        elif self.pressure:
            days = min(conf["days"], PRESSURE_DAYS)
        else:
            days = conf["days"]
        bulk = dict(
            days=days,
            least=int(conf["min_mb"] * 1024 * 1024),
            suffixes=tuple(conf["suffixes"]),
            dirs=[re.compile(fnmatch.translate(g)) for g in conf["dirs"]],
        )
        for t in sorted(os.listdir(base)):
            tp = os.path.join(base, t)
            if within and not any(under(tp, w) or under(w, tp) for w in within):
                continue
            if os.path.islink(tp) or not os.path.isdir(tp) or not r.matches(t):
                continue
            self.slim_topic(r, base, t, tp, within, bulk)

    def slim_topic(self, r, base, t, tp, within, bulk):
        hit = self.never_hit("local", tp)
        if hit:
            # A never path in a topic leaves the whole topic alone.
            self.refuse(tp, "slim: under or over the never-path %s" % hit, r)
            return
        names = self.local_names(r, tp, t)
        for why in (
            self.judge.live_topic(t, self.wt_roots),
            self.open_in(tp, strict=True),
            self.slim_held(base, tp, ()),
            self.slim_topic_pin(t, names),
        ):
            if why:
                self.refuse(tp, "slim: %s" % why, r)
                return
        self.slim_stats["topics"] += 1
        topic = os.path.relpath(tp, self.cfg.dir)
        src = self.pins.source(names)
        # The paths below the topic the refs cite, and the files citing
        # each: read once per topic, not once per dir.
        texts = {}
        sub = re.compile(r"(?<![\w.-])" + re.escape(t) + r"/[\w./-]+")
        for f, x in self.refs.files.items():
            if (t + "/") not in x:
                continue
            for m in sub.finditer(x):
                texts.setdefault(m.group(0).rstrip("./"), set()).add(f)
        for dp, ds, fs in os.walk(tp, followlinks=False):
            keep = []
            for n in sorted(ds):
                d = os.path.join(dp, n)
                if os.path.islink(d):
                    continue
                if within and not any(under(d, w) or under(w, d) for w in within):
                    continue
                why = self.slim_held(base, d, texts)
                if why:
                    if self.has_bulk(d, bulk):
                        self.refuse(d, "slim: %s" % why, r)
                    continue
                if any(g.fullmatch(n) for g in bulk["dirs"]):
                    # Taken whole: a live citation of a file in it keeps it.
                    why = self.slim_held(base, d, texts, inside=True)
                    if why:
                        self.refuse(d, "slim: %s" % why, r)
                        continue
                    self.slim_item(r, base, topic, src, d, "dir", bulk, texts)
                    continue
                keep.append(n)
            ds[:] = keep
            for n in sorted(fs):
                p = os.path.join(dp, n)
                if os.path.splitext(n)[1].lower() not in bulk["suffixes"] or os.path.islink(p):
                    continue
                if within and not any(under(p, w) for w in within):
                    continue
                self.slim_item(r, base, topic, src, p, "file", bulk, texts)

    def slim_topic_pin(self, t, names):
        """Why plan --slim keeps a whole topic despite overriding its pin,
        or None: a golden file names a path in it (spelled from the runs
        root too), or started work cites it and may still read its bulk."""
        g = self.pins.golden_below(t)
        if g:
            return "pinned: " + g
        hot = self.pins.started(names)
        if hot:
            return "pinned by started work: " + hot
        return None

    def slim_held(self, base, p, texts, inside=False):
        """Why plan --slim keeps p and all under it, or None: a run being
        written, a golden citation of it (by stamp or path), or a live
        citation of its own path below the topic (texts: {cited path below
        the topic: the files citing it}); inside (a dir slim takes whole):
        or of any path in it."""
        if os.path.isfile(os.path.join(p, "run-info.txt")) and not os.path.isfile(
            os.path.join(p, "exit-code")
        ):
            return "a run with no exit-code (being written)"
        rel = os.path.relpath(p, base).replace(os.sep, "/")
        names = [rel, os.path.relpath(p, self.cfg.dir), p]
        g = self.pins.golden(names + [os.path.basename(p)])
        if g:
            return "pinned: %s" % g
        # The path itself, not a path inside it: a note citing one frame
        # of a dir keeps that frame, not the dir's dumps beside it.
        if not texts:
            return None
        cited = [rel] if rel in texts else []
        if inside:
            cited += sorted(k for k in texts if k.startswith(rel + "/"))
        for c in cited:
            pat = re.compile(r"(?<![\w.-])" + re.escape(c) + r"(?![\w-]|/[\w.-])")
            for f in sorted(texts[c]):
                got = self.pins.cite(f, pat, "%s names %s", c, [])
                if got:
                    return "pinned: %s (a path below the topic)" % got
        return None

    def has_bulk(self, d, bulk):
        """Whether d holds a slim candidate: a held dir with none in it is
        no refusal worth a row."""
        for _dp, ds, fs in os.walk(d, followlinks=False):
            if any(g.fullmatch(n) for g in bulk["dirs"] for n in ds):
                return True
            if any(os.path.splitext(n)[1].lower() in bulk["suffixes"] for n in fs):
                return True
        return False

    def slim_item(self, r, base, topic, src, p, what, bulk, texts):
        got, why = self.resolve(p)
        if got is None:
            self.refuse(p, why, r)
            return
        rr, res, rel, st = got
        if rr.name != r.name or stat.S_ISLNK(st.st_mode):
            self.refuse(res, "slim: not a file or dir of the %s root" % r.name, r)
            return
        hit = self.never_hit("local", res)
        if hit:
            self.refuse(res, "slim: under or over the never-path %s" % hit, r)
            return
        if what == "file":
            why = self.slim_held(base, res, texts)
            if why:
                self.refuse(res, "slim: %s" % why, r)
                return
        size = refs_mod.allocated(res)
        if size < bulk["least"]:
            # Small evidence costs nothing to keep (a sparse hdd image).
            self.slim_stats["small"] += 1
            return
        self.slim_stats["candidates"] += 1
        mt = refs_mod.newest_mtime(res)
        if mt > self.now - bulk["days"] * 86400:
            self.refuse(res, "slim: written within %s" % span(bulk["days"]), r)
            return
        kept = [src] if src else []
        for stamp in dict.fromkeys(refs_mod.STAMP_RE.findall(rel)):
            hot = self.pins.started([stamp])
            if hot:
                # Started work cites this run: it may still read the bulk.
                self.refuse(res, "slim: pinned by started work: %s" % hot, r)
                return
            run = self.pins.source([stamp])
            if run:
                kept.append(run)
        if what == "dir":
            label = "a %s dir" % os.path.basename(res)
        else:
            label = "a %s file" % os.path.splitext(res)[1].lower()
        rule = "slim: %s of %s, older than %s (%s)" % (
            label,
            topic,
            span(bulk["days"]),
            "pins kept for the rest: " + "; ".join(kept) if kept else "the topic is not pinned",
        )
        self.add(r, res, rel, "slim", size, mt, rule, age=bulk["days"])

    def pin_stats(self):
        """The judge's counts for the plan: citations by verdict and
        source file, the refusals the fail safe made, and the names no
        longer pinned because every citation of them is closed work."""
        if self.judge is None:
            return None
        by = {"live": {}, "failsafe": {}, "closed": {}}
        for (path, _pos), (live, fs, _why, _line) in self.judge.judged():
            k = "failsafe" if live and fs else ("live" if live else "closed")
            w = self.pins.where(path)
            by[k][w] = by[k].get(w, 0) + 1
        kept = [x for x in self.refused if x["why"].startswith("pinned: ")]
        fs = [x for x in kept if "(fail-safe:" in x["why"] or "(anywhere in the file)" in x["why"]]
        freed = {k: v for k, v in self.pins.released.items() if any(FREED in x for x in v)}
        return dict(
            tracker=self.judge.items is not None,
            citations={k: sum(v.values()) for k, v in by.items()},
            by_file={k: dict(sorted(v.items(), key=lambda kv: -kv[1])) for k, v in by.items()},
            pinned=len(kept),
            pinned_failsafe=len(fs),
            pinned_golden=sum(1 for x in kept if "(golden reference)" in x["why"]),
            released=dict(sorted(self.pins.released.items())),
            released_failsafe=sorted(freed),
        )

    # ---- remote roots ------------------------------------------------------

    def host_roots(self, key):
        return [r for r in self.cfg.roots.values() if r.host == key]

    def check_remote(self, key, paths, sweep):
        """Guards for one host: its listing, then each entry. paths are the
        explicit host paths; sweep the deletable roots to list."""
        h = self.cfg.hosts[key]
        roots = [r for r in self.host_roots(key) if r.deletable]
        if not roots:
            for p in paths:
                self.refuse(p, "host %s has no deletable root" % key, host=key)
            return
        for p in paths:
            if ".." in p.replace("\\", "/").split("/"):
                self.refuse(p, "a .. in the path", host=key)
        paths = [p for p in paths if ".." not in p.replace("\\", "/").split("/")]
        try:
            rc, text = run_host(h, list_script(h, roots, sweep, paths))
        except (OSError, subprocess.SubprocessError, DbError) as e:
            rc, text = -1, str(e)
        if rc != 0:
            why = "host %s not reached (it is down, or up on the other OS)" % key
            for p in paths or [r.path for r in sweep]:
                self.refuse(p, why, host=key)
            return
        listing = parse_listing(text)
        resolved = {}
        for i, r in enumerate(roots):
            t = listing["roots"].get(i)
            if t:
                resolved[r.name] = t
                self.disks[(key, r.name)] = (t["kb"] * 1024, t["avail"] * 1024)
        for p in listing["missing"]:
            self.refuse(p, "does not exist", host=key)
        for p in listing["bad"]:
            self.refuse(p, "a tab or newline in the name", host=key)
        for e in listing["entries"]:
            # With no sweep, only the paths asked for: a listing line for
            # anything else is the host script misbehaving, never a target.
            if not sweep and e["given"] not in paths:
                continue
            self.check_entry(key, h, roots, resolved, e, listing)

    def check_entry(self, key, h, roots, resolved, e, listing):
        res = e["resolved"]
        win = h.os == "windows"
        sep = "\\" if win else "/"
        root = None
        for r in sorted(
            roots, key=lambda x: len(resolved.get(x.name, {}).get("path", "")), reverse=True
        ):
            base = resolved.get(r.name, {}).get("path")
            if not base:
                continue
            if res.lower() == base.lower() if win else res == base:
                self.refuse(res, "the root %s itself" % r.name, host=key)
                return
            pref = base.rstrip(sep) + sep
            if res.lower().startswith(pref.lower()) if win else res.startswith(pref):
                root = r
                break
        if root is None:
            self.refuse(res, "outside host %s's deletable roots" % key, host=key)
            return
        base = resolved[root.name]["path"]
        rel = res[len(base.rstrip(sep)) + 1 :].replace("\\", "/")
        if e["type"] != "l" and e["real"] != res:
            self.refuse(res, "its real path is %s, not %s" % (e["real"], res), root, key)
            return
        home = listing.get("home", "~")
        if not win and not home.startswith("/"):
            self.refuse(res, "host %s's listing has no home" % key, root, key)
            return
        if self._bench_floor is None:
            self._bench_floor = bench_env_floor(self.cfg)
        floor = [
            (k, home + n[1:] if n.startswith("~") else n)
            for k, n in host_floor(h, roots, self._bench_floor.get(key, []))
        ]
        hit = floor_hit(floor, res, sep, fold=win)
        if hit:
            self.refuse(res, "under or over the never-path %s (built in)" % hit, root, key)
            return
        for n in self.cfg.never.get(key, []):
            nn = n.replace("~", home, 1) if n.startswith("~") else n
            a, b = (res.lower(), nn.lower()) if win else (res, nn)
            if under_text(a, b, sep) or under_text(b, a, sep):
                self.refuse(res, "under or over the never-path %s" % n, root, key)
                return
        # After the never-paths, so a never-path is reported as one even when
        # the pattern would refuse it too.
        if not root.matches(rel):
            self.refuse(
                res, "%s does not match the %s root's pattern" % (rel, root.name), root, key
            )
            return
        if root.own and e["uid"] not in ("-", listing["uid"]):
            self.refuse(res, "owned by uid %s, not this user" % e["uid"], root, key)
            return
        stamps = listing["stamps"].get(res, {})
        names = [res] + host_names(res, win, home) + [rel, rel.split("/")[-1]] + list(stamps)
        src = self.pins.source(names)
        if src:
            self.refuse(res, "pinned: %s" % src, root, key)
            return
        if e["type"] == "l":
            # As locally: the name is pin-checked above, the target stays.
            y, d = self.young(root, e["mtime"])
            if y:
                self.refuse(res, "a link made within %g days" % d, root, key)
                return
            self.add(root, res, rel, "link", 0, e["mtime"], "a link (unlinked)", host=key)
            return
        for st, s in sorted(stamps.items()):
            if not s["exit"]:
                self.refuse(res, "bench-logs/%s has no exit-code (being written)" % st, root, key)
                return
        if stamps:
            store = self.cfg.store()
            if store is None:
                self.refuse(res, "no local store to check its runs were pulled", root, key)
                return
            state = refs_mod.pulled_state(
                store.path,
                [{"name": n} for n in stamps],
                {n: listing["files"].get((res, n), []) for n in stamps},
                {n: s["sha"] for n, s in stamps.items()},
            )
            short = sorted(n for n, v in state.items() if v != 0)
            if short:
                self.refuse(
                    res,
                    "runs not pulled whole to the store: %s" % ", ".join(short[:6]),
                    root,
                    key,
                )
                return
        y = e["mtime"] > listing["now"] - self.days(root) * 86400
        if y:
            self.refuse(res, "written within %g days" % self.days(root), root, key)
            return
        self.add(
            root,
            res,
            rel,
            "tree" if e["type"] == "d" else "file",
            e["kb"] * 1024,
            e["mtime"],
            "older than %g days" % self.days(root)
            + (", its %d runs pulled whole" % len(stamps) if stamps else ""),
            host=key,
        )

    def result(self, args):
        total = sum(i["bytes"] for i in self.items)
        return dict(
            id=None,
            made=now_iso(),
            made_ts=self.now,
            args=args,
            items=self.items,
            refused=self.refused,
            bytes=total,
        )


def under_text(p, base, sep):
    base = base.rstrip(sep)
    return p == base or p.startswith(base + sep)


# ---- host scripts -------------------------------------------------------------


def list_script(h, roots, sweep, paths):
    """(command, stdin) of the host listing."""
    if h.os == "windows":
        pre = "$Roots = %s\n$Sweep = %s\n$Paths = %s\n" % (
            ps_array(ps_quote(r.path) for r in roots),
            ps_array("1" if r in sweep else "0" for r in roots),
            ps_array(ps_quote(p) for p in paths),
        )
        return ps_stdin(), host_text("clean_lib.ps1") + pre + host_text("clean_list.ps1")
    pre = sh_array("ROOTS", [sh_path(r.path) for r in roots])
    pre += sh_array("SWEEP", ["1" if r in sweep else "0" for r in roots])
    pre += sh_array("PATHS", [sh_path(p) for p in paths])
    pre += "home=$HOME\nprintf 'Z\\t%s\\n' \"$home\"\n"
    return "bash -s", pre + host_text("clean_list.sh")


def apply_script(h, items, roots, never, owner, extra_floor=()):
    """(command, stdin) of the host deletes for items (one host's)."""
    idx = {r.name: i for i, r in enumerate(roots)}
    floor = host_floor(h, roots, extra_floor)

    def floor_of(kind):
        return [n for k, n in floor if k == kind]

    if h.os == "windows":
        rows = []
        for it in items:
            r = roots[idx[it["root"]]]
            pat = "|".join(p.pattern for p in r.patterns)
            rows.append(
                "@{p=%s; r=%d; pat=%s; m=%d; age=%d}"
                % (ps_quote(it["path"]), idx[it["root"]], ps_quote(pat), it["mtime"], it["age"])
            )
        pre = "$Lock = %s\n$Owner = %s\n$Roots = %s\n$Never = %s\n" % (
            ps_quote(lock_path(h, roots)),
            ps_quote(owner),
            ps_array(ps_quote(r.path) for r in roots),
            ps_array(ps_quote(n) for n in list(never) + floor_of("tree")),
        )
        pre += "$NeverSelf = %s\n$Bench = %s\n$Items = %s\n" % (
            ps_array(ps_quote(n) for n in floor_of("self")),
            ps_array(ps_quote(n) for n in floor_of("bench")),
            ps_array(rows),
        )
        return ps_stdin(), host_text("clean_lib.ps1") + pre + host_text("clean_apply.ps1")
    pre = sh_array("ROOTS", [sh_path(r.path) for r in roots])
    pre += sh_array("NEVER", [sh_path(n) for n in list(never) + floor_of("tree")])
    pre += sh_array("NEVER_SELF", [sh_path(n) for n in floor_of("self")])
    pre += sh_array("BENCH", [sh_path(n) for n in floor_of("bench")])
    cols = {"P": [], "R": [], "PAT": [], "M": [], "AGE": [], "OWN": []}
    for it in items:
        r = roots[idx[it["root"]]]
        cols["P"].append(sh_quote(it["path"]))
        cols["R"].append(str(idx[it["root"]]))
        cols["PAT"].append(sh_quote("|".join(p.pattern for p in r.patterns)))
        cols["M"].append(str(it["mtime"]))
        cols["AGE"].append(str(it["age"]))
        cols["OWN"].append("1" if r.own else "0")
    for k, v in cols.items():
        pre += sh_array(k, v)
    return "bash -s", pre + host_text("clean_apply.sh")


def lock_path(h, roots):
    """The PC's run lock, the one file its bench runs and builds take
    (bench.config.PC_LOCK), in Windows spelling."""
    return PC_LOCK.replace("/", "\\")


def ps_stdin():
    """cmd.exe runs this; it reads the script from stdin and runs it, so
    no command line holds the paths (and its length limit never bites)."""
    import base64

    boot = "$s = [Console]::In.ReadToEnd(); & ([scriptblock]::Create($s))"
    return (
        "powershell -NoProfile -NonInteractive -EncodedCommand %s"
        % base64.b64encode(boot.encode("utf-16-le")).decode()
    )


def run_host(h, cmd_stdin, timeout=LIST_TIMEOUT):
    """(rc, stdout) of a host script sent on ssh's stdin; a module function
    so the tests put a fake in its place."""
    command, script = cmd_stdin
    s = shutil.which("ssh")
    if not s:
        raise DbError("no ssh on PATH")
    r = subprocess.run(
        [s, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", h.ssh, command],
        input=script.encode(),
        capture_output=True,
        timeout=timeout,
    )
    return r.returncode, r.stdout.decode(errors="replace")


def parse_listing(text):
    out = dict(
        uid="-",
        now=time.time(),
        home="~",
        roots={},
        entries=[],
        stamps={},
        files={},
        missing=[],
        bad=[],
    )
    for line in text.splitlines():
        f = line.split("\t")
        tag = f[0]
        try:
            if tag == "H" and len(f) == 3:
                out["uid"], out["now"] = f[1], float(f[2])
            elif tag == "Z" and len(f) == 2:
                out["home"] = f[1]
            elif tag == "T" and len(f) == 5:
                out["roots"][int(f[1])] = dict(path=f[2], kb=int(f[3]), avail=int(f[4]))
            elif tag == "E" and len(f) == 8:
                out["entries"].append(
                    dict(
                        given=f[1],
                        resolved=f[2],
                        real=f[3],
                        type=f[4],
                        uid=f[5],
                        mtime=int(f[6] or 0),
                        kb=int(f[7] or 0),
                    )
                )
            elif tag == "S" and len(f) == 5:
                out["stamps"].setdefault(f[1], {})[f[2]] = dict(
                    sha=None if f[3] == "-" else f[3], exit=f[4] == "1"
                )
            elif tag == "F" and len(f) == 4:
                out["files"].setdefault((f[1], f[2]), []).append(f[3])
            elif tag == "M" and len(f) == 2:
                out["missing"].append(f[1])
            elif tag == "B" and len(f) == 2:
                out["bad"].append(f[1])
        except ValueError:
            continue
    return out


def parse_apply(text):
    """[(result, path, why)] of an apply script's lines."""
    out = []
    for line in text.splitlines():
        f = line.split("\t")
        if f[0] in ("deleted", "skipped", "failed") and len(f) >= 2:
            out.append((f[0], f[1], f[2] if len(f) > 2 else ""))
    return out


# ---- the verbs' bodies --------------------------------------------------------


def split_targets(cfg, targets):
    """(root names, local paths, {host: [paths]}) of plan's arguments: a
    root's name (even when the cwd holds an entry so named), host:path for
    a [hosts] key or ssh alias, else a local path."""
    roots, local, remote = [], [], {}
    for t in targets:
        # A root's name wins over a cwd entry of the same name: plan from
        # the workspace names "runs" for the root, never ./runs. A path
        # spells itself with a / (./runs).
        if t in cfg.roots:
            roots.append(t)
            continue
        head, sep, tail = t.partition(":")
        key = cfg.host_of_alias(head) if sep and len(head) > 1 else None
        if key and tail:
            remote.setdefault(key, []).append(tail)
        else:
            local.append(t)
    return roots, local, remote


def check_older_than(days, force_young):
    """--older-than below MIN_OLDER_THAN days would let guard 5 take a run
    being written or one ship touched seconds ago: only with --force-young.
    Never below 0 or not a number."""
    if days is None:
        return None
    try:
        days = float(days)
    except (TypeError, ValueError):
        raise DbError("--older-than %r is not a number of days" % (days,)) from None
    if not math.isfinite(days) or days < 0:
        raise DbError("--older-than %g: the days must be 0 or more" % days)
    if days < MIN_OLDER_THAN and not force_young:
        raise DbError(
            "--older-than %g is under the %g-day floor (a run being written or shipped "
            "would go): pass --force-young after checking" % (days, MIN_OLDER_THAN)
        )
    return days


def check_orchestrator(cfg, judge, flag):
    """The agent allowed to pass flag, or DbError: the [clean] orchestrator
    (BENCHDB_AGENT, not $USER, which every agent shares), with the tracker
    states read (without them every item is unknown)."""
    who = os.environ.get("BENCHDB_AGENT", "").strip()
    if not cfg.orchestrator:
        raise DbError("%s needs [clean] orchestrator in benchdb.toml" % flag)
    if not who:
        raise DbError("%s needs BENCHDB_AGENT (the orchestrator's name)" % flag)
    if who != cfg.orchestrator:
        raise DbError(
            "%s is for the orchestrator (%s) only, not %s (BENCHDB_AGENT)"
            % (flag, cfg.orchestrator, who)
        )
    if judge is None or judge.items is None:
        raise DbError("%s needs the tracker states ([pending] or --states)" % flag)
    return who


def check_release_failsafe(cfg, judge, names):
    """The agent allowed to let the fail safe go, or DbError. A fail-safe
    pin is a citation benchdb could not tie to any work: only the
    orchestrator, who knows what the workspace still needs, may release
    them, and only with the tracker read (without it every item is
    unknown, and every pin would go). It names what it lets go: a blanket
    release would free runs a note keeps for work benchdb cannot see."""
    who = check_orchestrator(cfg, judge, "--release-failsafe")
    if not names:
        raise DbError("--release-failsafe needs the names to release")
    return who


def root_use(r):
    """(allocated bytes, [(entry, bytes)] largest first) of a local root,
    its budget_exclude names left out."""
    base = os.path.realpath(r.path)
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return 0, []
    out = [
        (n, refs_mod.allocated(os.path.join(base, n))) for n in names if n not in r.budget_exclude
    ]
    out.sort(key=lambda x: (-x[1], x[0]))
    return sum(b for _n, b in out), out


def fill(pl, cfg, targets, frames, slim):
    """The planner's items and refusals for targets (split_targets)."""
    roots, local, remote = split_targets(cfg, targets)
    if not targets:
        kinds = ("runs",) if slim else ("store", "runs")
        roots = [r.name for r in cfg.roots.values() if r.local and r.kind in kinds]
    if frames:
        # Only the frame dirs of the runs in the db: an explicit local path
        # bounds which runs, a root name picks the root.
        mine = [r for r in cfg.roots.values() if r.local and r.kind in ("store", "runs")]
        within = [os.path.realpath(p) for p in local]
        for name in roots:
            r = cfg.roots[name]
            if r not in mine:
                pl.refuse(r.path, "--frames covers the store and runs roots only", r)
        for r in mine:
            if r.name in roots or within:
                pl.frames(r, within)
        for k, paths in remote.items():
            for x in paths:
                pl.refuse(x, "--frames covers the store and runs roots only", host=k)
        return
    if slim:
        # A runs root by name (every topic), or a local path in one, which
        # bounds the candidates. Resolved, so no link or spelling carries
        # the plan out of the runs roots.
        only = "--slim covers runs roots only"
        within = {}
        for p in local:
            got, why = pl.resolve(p)
            if got is None:
                pl.refuse(os.path.abspath(p), why)
            elif got[0].kind != "runs":
                pl.refuse(got[1], only, got[0])
            else:
                within.setdefault(got[0].name, []).append(got[1])
        for name in roots:
            r = cfg.roots[name]
            if r.kind != "runs" or not r.local:
                pl.refuse(r.path, only, r)
        for r in cfg.roots.values():
            if not (r.local and r.kind == "runs" and r.deletable):
                continue
            if r.name in roots:
                pl.slim(r)
            elif r.name in within:
                pl.slim(r, within[r.name])
        for k, paths in remote.items():
            for x in paths:
                pl.refuse(x, only, host=k)
        return
    for p in local:
        pl.check_local(p)
    sweep_remote = {}
    for name in roots:
        r = cfg.roots[name]
        if not r.deletable:
            pl.refuse(r.path, "the %s root %s is reference-only" % (r.kind, name), r)
            continue
        if r.local:
            if r.kind in ("worktrees", "scratch"):
                # One at a time: a sweep would weigh every agent's tree.
                pl.refuse(r.path, "%s roots are cleaned by explicit path only" % r.kind, r)
                continue
            pl.sweep_local(r)
        else:
            sweep_remote.setdefault(r.host, []).append(r)
    for key in sorted(set(remote) | set(sweep_remote)):
        pl.check_remote(key, remote.get(key, []), sweep_remote.get(key, []))


def covered(it, inside):
    """Whether item inside lies below item it, on one host."""
    if it["host"] != inside["host"] or it["path"] == inside["path"]:
        return False
    sep = "/" if it["host"] == "local" else ("\\" if "\\" in it["path"] else "/")
    return under_text(inside["path"], it["path"], sep)


def merge_pressure(cfg, base, pres, use):
    """(items, refused, extra, trimmed) of plan --pressure: the normal
    plan's items and the pressure plan's extra ones, each saying why the
    normal plan refused it. In a root with a budget the extra ones are
    taken oldest first while the root, after the plan, is over it; the
    rest are refused as not needed. A root with no budget, or on a host,
    takes none: pressure frees space toward a target, and without one it
    would take all it could. use(root) sizes a root once."""
    have = {key(i): i for i in base.items}
    why = {(r["host"], r["path"]): r["why"] for r in base.refused}
    extra = []
    for it in pres.items:
        if key(it) in have:
            continue
        w = why.get(key(it))
        if w is None:
            # A topic the normal plan split is refused by its own path;
            # a child of a refused dir by the nearest one above it.
            w = next(
                (
                    r["why"]
                    for r in base.refused
                    if r["host"] == it["host"] and covered(dict(r), it)
                ),
                "not planned",
            )
        under_it = [k for k, b in have.items() if covered(it, b)]
        extra.append((it, w, under_it))
    chosen, trimmed = [], []
    by_root = {}
    for e in extra:
        by_root.setdefault((e[0]["host"], e[0]["root"]), []).append(e)
    for (host, name), group in sorted(by_root.items()):
        r = cfg.roots.get(name)
        if host != "local" or r is None or r.budget is None:
            # The normal plan's refusal stands, and says why.
            why = "pressure: no budget_gb on the %s root; normally refused: %s"
            trimmed += [(e, why % (name, e[1])) for e in group]
            continue
        after = use(r) - sum(i["bytes"] for i in base.items if i["root"] == name)
        for e in sorted(group, key=lambda x: (x[0]["mtime"], x[0]["path"])):
            if after <= r.budget:
                trimmed.append(
                    (
                        e,
                        "pressure: not needed: %s would be at %s of its %s budget"
                        % (r.name, gb(after), gb(r.budget)),
                    )
                )
                continue
            chosen.append(e)
            after -= e[0]["bytes"] - sum(have[k]["bytes"] for k in e[2])
    gone = {k for e in chosen for k in e[2]}
    items = [i for i in base.items if key(i) not in gone]
    for it, w, _u in chosen:
        items.append(dict(it, rule="pressure (normally refused: %s); %s" % (w, it["rule"])))
    # A pressure refusal of a path the normal plan deletes is no refusal.
    kept = {key(i) for i in items}
    refused = [r for r in pres.refused if (r["host"], r["path"]) not in kept]
    seen = {(r["host"], r["path"]) for r in refused}
    for (it, _w, _u), why in trimmed:
        refused.append(dict(root=it["root"], host=it["host"], path=it["path"], why=why))
        # What the normal plan refused inside it stays refused, as there.
        for b in base.refused:
            k = (b["host"], b["path"])
            if k not in seen and covered(it, b):
                refused.append(b)
                seen.add(k)
    return items, refused, [e[0] for e in chosen], [t[0][0] for t in trimmed]


def budgets(cfg, plan, use):
    """{root: {used, budget, planned, after}} of the budgeted local roots
    the plan touches."""
    out = {}
    touched = {i["root"] for i in plan["items"] if i["host"] == "local"}
    touched |= {r["root"] for r in plan["refused"] if r["host"] == "local" and r["root"]}
    for name in sorted(touched):
        r = cfg.roots.get(name)
        if r is None or r.budget is None:
            continue
        used = use(r)
        planned = sum(i["bytes"] for i in plan["items"] if i["root"] == name)
        out[name] = dict(used=used, budget=r.budget, planned=planned, after=used - planned)
    return out


def make_plan(
    cfg,
    db,
    targets=(),
    older_than=None,
    force_dirty=False,
    now=None,
    refs=None,
    force_young=False,
    states=None,
    guard_hours=None,
    frames=False,
    release_failsafe=(),
    slim=False,
    pressure=False,
):
    """The plan of targets (as split_targets reads them); with none, the
    local store and runs roots. Raises DbError when the reference text
    cannot be read whole. states (a tracker states file) and [pending]
    turn the pending judge on, guard_hours (or [clean] guard_hours) the
    short age, frames the --frames plan, slim the --slim plan,
    release_failsafe lets the fail safe's pins of those names go
    (check_release_failsafe), and pressure plans again under pressure
    (merge_pressure)."""
    cfg.require("plan")
    older_than = check_older_than(older_than, force_young)
    if frames and slim:
        raise DbError("--frames and --slim plan different files: one at a time")
    now = now if now is not None else time.time()
    refs = refs if refs is not None else refs_mod.collect(cfg)
    warnings = []
    judged = bool(cfg.pending) or states is not None
    items = None
    if judged:
        items, _src, warn = pending.load_states(cfg, states, now)
        warnings += pending.require_states(items, warn)
    prefixes = cfg.pending.get("prefixes", list(config.DEFAULT_PREFIXES))

    def new_judge():
        return pending.Pending(cfg, refs, items, prefixes) if judged else None

    judge = new_judge()
    guard = pending.check_guard(guard_hours if guard_hours is not None else cfg.guard_hours)
    if guard is not None and (judge is None or judge.items is None):
        # The short age leans on the tracker to tell a run being written.
        warnings.append(
            "guard_hours %g not used: no tracker states to tell live runs, the roots' "
            "days apply" % guard
        )
        guard = None
    if release_failsafe is True or release_failsafe is False:
        # A plan saved before the flag took names: release nothing.
        release_failsafe = ()
    asked = sorted({n.strip().rstrip("/\\") for n in release_failsafe or () if n.strip()})
    by = check_release_failsafe(cfg, judge, asked) if release_failsafe else None
    boss = None
    for flag, on in (("--slim", slim), ("--pressure", pressure)):
        if on:
            boss = check_orchestrator(cfg, judge, flag)
    sizes = {}

    def use(r):
        if r.name not in sizes:
            sizes[r.name] = root_use(r)[0]
        return sizes[r.name]

    def planner(j, press):
        p = Planner(cfg, db, older_than, force_dirty, now, refs, j, guard, pressure=press)
        p.pins.release_failsafe = frozenset(asked)
        fill(p, cfg, targets, frames, slim)
        return p

    pl = planner(judge, False)
    extra = trimmed = None
    if pressure:
        pj = new_judge()
        pj.pressure = True
        pp = planner(pj, True)
        merged_items, merged_refused, extra, trimmed = merge_pressure(cfg, pl, pp, use)
        disks = dict(pl.disks)
        disks.update(pp.disks)
        base_pins = pl.pins
        pl = pp
        pl.items, pl.refused, pl.disks = merged_items, merged_refused, disks
    plan = pl.result(
        dict(
            targets=list(targets),
            older_than=older_than,
            force_dirty=bool(force_dirty),
            force_young=bool(force_young),
            states=states,
            guard_hours=guard_hours,
            frames=bool(frames),
            release_failsafe=asked,
            slim=bool(slim),
            pressure=bool(pressure),
        )
    )
    stats = pl.pin_stats()
    if stats is not None:
        plan["pins"] = stats
    if by is not None:
        # Logged in the plan file: who let the fail safe go, and which
        # names it held that now may be deleted.
        freed = stats["released_failsafe"] if stats else []
        kept = [n for n in asked if n not in pl.pins.freed_asked]
        plan["release_failsafe"] = dict(by=by, asked=asked, names=freed, kept=kept)
        warnings.append(
            "--release-failsafe by %s: %d name(s) the fail safe kept are no longer pinned"
            % (by, len(freed))
        )
        if kept:
            warnings.append(
                "--release-failsafe: not released (not pinned by a releasable fail safe: "
                "open work, an unknown item, a spec not on main, or no fail safe): %s"
                % ", ".join(kept)
            )
    if slim:
        sb = sum(i["bytes"] for i in plan["items"] if i["kind"] == "slim")
        plan["slim"] = dict(by=boss, bytes=sb, **pl.slim_stats)
    if pressure:
        released = sorted(
            n
            for n, v in pl.pins.released.items()
            if any(FREED in x or pending.PRESSED in x for x in v) and n not in base_pins.released
        )
        plan["pressure"] = dict(
            by=boss,
            extra=len(extra),
            extra_bytes=sum(i["bytes"] for i in extra),
            trimmed=len(trimmed),
            trimmed_bytes=sum(i["bytes"] for i in trimmed),
            released=released,
        )
        warnings.append(
            "--pressure by %s: %d item(s) the normal plan refused taken (%s), %d held back "
            "(no budget_gb on the root, or the root under it)"
            % (boss, len(extra), human(plan["pressure"]["extra_bytes"]), len(trimmed))
        )
        bare = sorted(
            {
                i["root"]
                for i in trimmed
                if i["host"] != "local" or getattr(cfg.roots.get(i["root"]), "budget", None) is None
            }
        )
        if bare:
            warnings.append(
                "--pressure: no budget_gb on %s: the normal plan stands there" % ", ".join(bare)
            )
    bud = budgets(cfg, plan, use)
    if bud:
        plan["budgets"] = bud
    if guard is not None:
        plan["guard_hours"] = guard
    if older_than is not None and older_than < MIN_OLDER_THAN:
        warnings.append(
            "--force-young: guard 5's age is %g days, under the %g-day floor"
            % (older_than, MIN_OLDER_THAN)
        )
    if pl.refs.listings:
        warnings.append(
            "%d saved plan table(s) not read as references: %s"
            % (len(pl.refs.listings), ", ".join(pl.refs.listings[:5]))
        )
    if warnings:
        plan["warnings"] = warnings
    plan["disks"] = {"%s:%s" % k: v for k, v in pl.disks.items()}
    return plan


def store_dir(cfg):
    r = cfg.store()
    if r is None:
        raise DbError("benchdb.toml has no local store root (for the plans and the journal)")
    return os.path.realpath(r.path)


def save_plan(cfg, plan, now=None):
    d = os.path.join(store_dir(cfg), PLANS)
    os.makedirs(d, exist_ok=True)
    while True:
        pid = plan_id(now)
        p = os.path.join(d, pid + ".json")
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            break
        except FileExistsError:
            continue
    plan["id"] = pid
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(plan, f, indent=1, sort_keys=True)
        f.write("\n")
    return pid, p


def load_plan(cfg, pid):
    if not PLAN_ID_RE.match(pid or ""):
        raise DbError("%r is not a plan id (YYYYMMDDHHMMSS-xxxxxx)" % pid)
    p = os.path.join(store_dir(cfg), PLANS, pid + ".json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise DbError("plan %s: %s" % (pid, e)) from e


def key(it):
    return (it["host"], it["path"])


def intersect(old, fresh):
    """(kept items, [(item, why)] skipped): the old plan's items that the
    fresh plan holds with the same kind, size and newest mtime. The fresh
    plan's own fields (its rule) are the ones kept."""
    now = {key(i): i for i in fresh["items"]}
    why = {(r["host"], r["path"]): r["why"] for r in fresh["refused"]}
    kept, skipped = [], []
    for it in old.get("items", []):
        f = now.get(key(it))
        if f is None:
            skipped.append((it, why.get(key(it), "no longer planned")))
        elif (f["bytes"], f["mtime"], f["kind"]) != (
            it.get("bytes"),
            it.get("mtime"),
            it.get("kind"),
        ):
            skipped.append((f, "changed since the plan"))
        else:
            kept.append(f)
    return kept, skipped


def over_cap(cfg, items, disks):
    """Why the items need --large, or None: over 100 GB in all, or over
    20% of a root's disk."""
    total = sum(i["bytes"] for i in items)
    if total > LARGE_BYTES:
        return "%s in all is over %s" % (human(total), human(LARGE_BYTES))
    per = {}
    for i in items:
        per[(i["host"], i["root"])] = per.get((i["host"], i["root"]), 0) + i["bytes"]
    for (host, root), b in sorted(per.items()):
        if host == "local":
            r = cfg.roots.get(root)
            size, _free = disk(r.path) if r else (0, 0)
        else:
            size = disks.get("%s:%s" % (host, root), (0, 0))[0]
        if size and b > LARGE_SHARE * size:
            return "%s in %s is over %d%% of its disk (%s)" % (
                human(b),
                root,
                int(LARGE_SHARE * 100),
                human(size),
            )
    return None


def human(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or u == "TB":
            return ("%d %s" if u == "B" else "%.1f %s") % (n, u)
        n /= 1024.0
    return str(n)


def gb(n):
    """Decimal GB, as budget_gb and [disk] count."""
    return "%.1f GB" % (n / config.GB)


def status(cfg, top=5):
    """benchdb status: each local deletable root's use (budget_exclude
    left out) against its budget, its disk's free space against the
    [disk] heavy floor, and its largest entries. A size report: it opens
    no db, weighs no pins and writes nothing."""
    from .. import disk as disk_mod
    from .. import host

    try:
        floors = disk_mod.floors(cfg.path) if cfg.present else None
    except host.CliError as e:  # a broken [disk] table is shown, not fatal here
        floors, floor_err = None, str(e)
    else:
        floor_err = None
    heavy = floors[disk_mod.HEAVY] if floors else None
    rows = []
    for r in cfg.roots.values():
        if not (r.local and r.deletable):
            continue
        base = os.path.realpath(r.path)
        if not os.path.isdir(base):
            rows.append(dict(root=r.name, kind=r.kind, path=base, missing=True))
            continue
        used, entries = root_use(r)
        total, free = disk(base)
        row = dict(
            root=r.name,
            kind=r.kind,
            path=base,
            used=used,
            budget=r.budget,
            over=r.budget is not None and used > r.budget,
            excluded=list(r.budget_exclude),
            disk_total=total,
            disk_free=free,
            floor=heavy,
            top=[dict(name=n, bytes=b) for n, b in entries[:top]],
        )
        if row["over"]:
            nxt = []
            if r.kind in ("store", "runs"):
                nxt.append("benchdb plan %s" % r.name)
            if r.kind == "runs":
                nxt.append("benchdb plan --slim %s" % r.name)
            nxt.append(
                "benchdb plan --pressure %s" % r.name
                if r.kind in ("store", "runs")
                else "benchdb plan --pressure <path in %s>" % r.name
            )
            row["next"] = nxt
        rows.append(row)
    out = dict(roots=rows)
    if floor_err:
        out["floor_error"] = floor_err
    return out


def status_lines(st):
    out = []
    for row in st["roots"]:
        if row.get("missing"):
            out.append("%-8s %-9s missing: %s" % (row["root"], row["kind"], row["path"]))
            continue
        budget = (
            "%s of %s budget (%s)"
            % (gb(row["used"]), gb(row["budget"]), "OVER" if row["over"] else "under")
            if row["budget"] is not None
            else "%s, no budget" % gb(row["used"])
        )
        if row["excluded"]:
            budget += ", %s left out" % ", ".join(row["excluded"])
        floor = ", floor %s" % gb(row["floor"]) if row["floor"] is not None else ""
        out.append(
            "%-8s %-9s %s; disk %s free of %s%s"
            % (row["root"], row["kind"], budget, gb(row["disk_free"]), gb(row["disk_total"]), floor)
        )
        for e in row["top"]:
            out.append("    %10s  %s" % (gb(e["bytes"]), e["name"]))
        for n in row.get("next", ()):
            out.append("    next: %s" % n)
    if st.get("floor_error"):
        out.append("WARNING: [disk] not read: %s" % st["floor_error"])
    return out


def copy_keepers(cfg, top, copy):
    """Copies a merged dir's notes and scripts to notes/<name>/ before it
    goes; raises OSError, with nothing deleted, when one cannot be kept."""
    roots = [os.path.realpath(r.path) for r in cfg.roots.values() if r.local and r.kind == "notes"]
    for src, dst in copy:
        if not under(os.path.realpath(src), os.path.realpath(top)):
            raise OSError("%s is not in %s: nothing deleted" % (src, top))
        if not any(under(os.path.realpath(os.path.dirname(dst)), n) for n in roots):
            raise OSError("%s is not under a notes root: nothing deleted" % dst)
        if os.path.lexists(dst) and not (
            os.path.isfile(dst)
            and not os.path.islink(dst)
            and refs_mod.sha256_file(dst) == refs_mod.sha256_file(src)
        ):
            raise OSError("%s already has other bytes: nothing deleted" % dst)
    for src, dst in copy:
        if os.path.lexists(dst):
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst, follow_symlinks=False)
        if refs_mod.sha256_file(dst) != refs_mod.sha256_file(src):
            raise OSError("the copy of %s to %s differs: nothing deleted" % (src, dst))


def remove_local(cfg, it):
    """Deletes one local item; raises OSError on a failure. Returns the
    notes for the journal: a git worktree remove that failed (the rmtree
    and prune after it still clear the tree and its registration)."""
    p = it["path"]
    st = os.lstat(p)
    if stat.S_ISLNK(st.st_mode):
        os.unlink(p)
        return []
    mains, notes = set(), []
    if it["kind"] == "worktree":
        copy_keepers(cfg, p, it.get("copy") or [])
        # The deepest first, so a nested worktree goes before the one
        # holding it; each repo's records are pruned after the rmtree.
        for d in sorted(all_git_dirs(p), key=len, reverse=True):
            m = main_of(d)
            if m:
                mains.add(m)
                r = subprocess.run(
                    ["git", "-C", m, "worktree", "remove", "--force", d], capture_output=True
                )
                if r.returncode != 0:
                    err = r.stderr.decode(errors="replace").strip().splitlines()
                    notes.append(
                        "git worktree remove %s exited %d%s"
                        % (d, r.returncode, ": " + err[-1] if err else "")
                    )
    if os.path.lexists(p):
        make_writable(p)
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
        else:
            os.unlink(p)
    for m in sorted(mains):
        subprocess.run(["git", "-C", m, "worktree", "prune"], capture_output=True)
    return notes


def clean(cfg, db, pid, large=False, force_dirty=False, now=None, refs=None, say=print):
    """Deletes the intersection of plan pid with a fresh plan. Returns
    {deleted, skipped, failed, bytes}."""
    cfg.require("clean")
    sd = store_dir(cfg)
    now = now if now is not None else time.time()
    with flock(os.path.join(sd, CLEAN_LOCK), exclusive=True):
        old = load_plan(cfg, pid)
        made = old.get("made_ts")
        if not isinstance(made, (int, float)) or now - made > PLAN_MAX_AGE or made > now + 60:
            raise DbError(
                "plan %s is over an hour old (or its time is unreadable): make a new one" % pid
            )
        args = old.get("args") or {}
        fresh = make_plan(
            cfg,
            db,
            args.get("targets") or (),
            args.get("older_than"),
            bool(args.get("force_dirty")) or force_dirty,
            now,
            refs,
            bool(args.get("force_young")),
            args.get("states"),
            args.get("guard_hours"),
            bool(args.get("frames")),
            args.get("release_failsafe") or (),
            bool(args.get("slim")),
            bool(args.get("pressure")),
        )
        kept, skipped = intersect(old, fresh)
        why = over_cap(cfg, kept, fresh.get("disks", {}))
        if why and not large:
            raise DbError("plan %s: %s; pass --large after checking it" % (pid, why))
        results = []
        for it, w in skipped:
            results.append((it, "refused:%s" % w))
        local = [i for i in kept if i["host"] == "local"]
        for it in local:
            try:
                notes = remove_local(cfg, it)
                if notes:
                    it = dict(it, rule="%s; %s" % (it.get("rule", ""), "; ".join(notes)))
                    for n in notes:
                        say("WARNING: %s" % n)
                results.append((it, "deleted"))
            except OSError as e:
                results.append((it, "failed:%s" % e))
        by_host = {}
        for it in kept:
            if it["host"] != "local":
                by_host.setdefault(it["host"], []).append(it)
        for hk, items in sorted(by_host.items()):
            results.extend(apply_remote(cfg, hk, items, pid, now))
        journal(cfg, db, sd, pid, results)
    out = dict(deleted=0, skipped=0, failed=0, bytes=0)
    for it, res in results:
        if res == "deleted":
            out["deleted"] += 1
            out["bytes"] += it.get("bytes") or 0
        elif res.startswith("failed"):
            out["failed"] += 1
        else:
            out["skipped"] += 1
        say(
            "%-8s %s%s  %s"
            % (res.split(":")[0], host_prefix(it), it["path"], res.partition(":")[2])
        )
    return out


def host_prefix(it):
    return "" if it.get("host", "local") == "local" else it["host"] + ":"


def apply_remote(cfg, hk, items, pid, now):
    h = cfg.hosts[hk]
    roots = [r for r in cfg.roots.values() if r.host == hk and r.deletable]
    never = cfg.never.get(hk, [])
    try:
        extra = bench_env_floor(cfg).get(hk, [])
        script = apply_script(h, items, roots, never, "bench benchdb-clean %s" % pid, extra)
        rc, text = run_host(h, script, APPLY_TIMEOUT)
    except (OSError, subprocess.SubprocessError, DbError) as e:
        return [(it, "failed:host %s: %s" % (hk, e)) for it in items]
    if rc == 75:
        return [(it, "failed:the run lock was held for an hour") for it in items]
    if rc == LOCK_DENIED_RC:
        return [(it, "failed:the run lock cannot be created (access denied)") for it in items]
    got = {}
    for res, path, why in parse_apply(text):
        got[path] = (res, why)
    out = []
    for it in items:
        res, why = got.get(it["path"], ("failed", "no line from the host (exit %d)" % rc))
        out.append(
            (
                it,
                res
                if res == "deleted"
                else "%s:%s" % ("refused" if res == "skipped" else res, why),
            )
        )
    return out


def journal(cfg, db, sd, pid, results):
    """A deletions row and a clean.log line per path, and the artifacts of
    the deleted paths marked deleted."""
    at = now_iso()
    who = agent()
    with open(os.path.join(sd, CLEAN_LOG), "a", encoding="utf-8") as f:
        for it, res in results:
            f.write(
                "\t".join(
                    [
                        at,
                        pid,
                        who,
                        res.replace("\t", " "),
                        "%s%s" % (host_prefix(it), it["root"]),
                        it["rel"],
                        str(it.get("bytes") or 0),
                        it.get("rule", ""),
                    ]
                )
                + "\n"
            )
    try:
        with db.write() as w:
            for it, res in results:
                w.deletion(
                    pid,
                    it["root"],
                    it["rel"],
                    it.get("rule", ""),
                    res,
                    bytes=it.get("bytes"),
                    agent=who,
                    at=at,
                )
                if res == "deleted":
                    w.sql(
                        "UPDATE artifacts SET state = 'deleted', seen = ? WHERE root = ? AND "
                        "(relpath = ? OR substr(relpath, 1, ?) = ?)",
                        (at, it["root"], it["rel"], len(it["rel"]) + 1, it["rel"] + "/"),
                    )
    except (DbError, OSError) as e:
        raise DbError("deleted, but the journal write failed (clean.log has it): %s" % e) from e


# ---- pins and gc --------------------------------------------------------------


def refresh_pins(cfg, db, refs=None):
    """The pins table from the reference text: each stamp and the file and
    line that cite it. Returns the row count."""
    refs = refs if refs is not None else refs_mod.collect(cfg)
    at = now_iso()
    rows = []
    for path, text in sorted(refs.files.items()):
        where = os.path.relpath(path, cfg.dir) if under(path, cfg.dir) else path
        for n, line in enumerate(text.splitlines(), 1):
            for s in refs_mod.STAMP_RE.findall(line):
                rows.append((s, "%s:%d" % (where, n)))
    with db.write() as w:
        w.sql("DELETE FROM pins")
        for s, src in sorted(set(rows)):
            w.pin(s, src, at)
    return len(set(rows))


def gc(cfg, db, say=print):
    """Reconcile the artifacts with the local disks, optimise, rotate the
    backups and vacuum when a quarter of the pages are free."""
    missing = 0
    roots = {r.name: r for r in cfg.roots.values() if r.local}
    present = db.sql("SELECT id, root, relpath FROM artifacts WHERE state = 'present'")
    gone = []
    for a in present:
        r = roots.get(a["root"])
        if r and not os.path.lexists(os.path.join(r.path, *a["relpath"].split("/"))):
            gone.append(a["id"])
    at = now_iso()
    with db.write() as w:
        for i in gone:
            w.sql("UPDATE artifacts SET state = 'missing', seen = ? WHERE id = ?", (at, i))
            missing += 1
        w.sql("PRAGMA optimize")
    say("benchdb gc: %d artifacts gone from disk marked missing" % missing)
    bd = os.path.join(os.path.dirname(db.path), store.BACKUPS)
    if os.path.isdir(bd):
        store.rotate(bd)
    pages = db.one("PRAGMA page_count")
    free = db.one("PRAGMA freelist_count")
    pc = list(pages.values())[0] if pages else 0
    fc = list(free.values())[0] if free else 0
    if pc and fc / pc > 0.25:
        with db.exclusive():
            c = store.connect(db.path)
            try:
                c.execute("VACUUM")
            finally:
                c.close()
        say("benchdb gc: vacuumed (%d of %d pages were free)" % (fc, pc))
    return missing


def table(plan, out_say=print):
    """gc's table style: one line per item and refusal, then the total."""
    for it in plan["items"]:
        out_say(
            "%-8s %10s  %s%s  (%s)"
            % ("remove", human(it["bytes"]), host_prefix(it), it["path"], it["rule"])
        )
    for r in plan["refused"]:
        out_say("%-8s %10s  %s%s  (%s)" % ("REFUSE", "", host_prefix(r), r["path"], r["why"]))
    for w in plan.get("warnings", []):
        out_say("WARNING: %s" % w)
    ps = plan.get("pins")
    if ps:
        c = ps["citations"]
        out_say(
            "PINS: %d citations live, %d live by the fail safe, %d closed; %d refused as "
            "pinned (%d by the fail safe, %d golden); %d names no longer pinned"
            % (
                c["live"],
                c["failsafe"],
                c["closed"],
                ps["pinned"],
                ps["pinned_failsafe"],
                ps["pinned_golden"],
                len(ps["released"]),
            )
        )
    rf = plan.get("release_failsafe")
    if rf:
        out_say(
            "RELEASED by the fail safe's release (%s): %s"
            % (rf["by"], ", ".join(rf["names"]) or "none")
        )
        if rf.get("kept"):
            out_say("KEPT despite --release-failsafe: %s" % ", ".join(rf["kept"]))
    sl = plan.get("slim")
    if sl:
        out_say(
            "SLIM: by %s, %d topics, %d candidates (%d small ones kept), %s planned"
            % (sl["by"], sl["topics"], sl["candidates"], sl["small"], human(sl["bytes"]))
        )
    pr = plan.get("pressure")
    if pr:
        out_say(
            "PRESSURE: by %s, %d items the normal plan refused taken (%s), %d held back "
            "(%s); %d names released"
            % (
                pr["by"],
                pr["extra"],
                human(pr["extra_bytes"]),
                pr["trimmed"],
                human(pr["trimmed_bytes"]),
                len(pr["released"]),
            )
        )
    for name, b in sorted(plan.get("budgets", {}).items()):
        out_say(
            "BUDGET: %s uses %s of %s; %s planned, %s after (%s)"
            % (
                name,
                gb(b["used"]),
                gb(b["budget"]),
                gb(b["planned"]),
                gb(b["after"]),
                "over" if b["after"] > b["budget"] else "under",
            )
        )
    out_say(
        "plan %s: %d to remove, %s; %d refused"
        % (plan.get("id"), len(plan["items"]), human(plan["bytes"]), len(plan["refused"]))
    )
