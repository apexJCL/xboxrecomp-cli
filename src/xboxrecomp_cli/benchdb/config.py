"""benchdb.toml: the workspace's private settings (roots, hosts, refs, the
db path). It never lives in a repository. benchdb takes $BENCHDB_CONFIG
when it is set, else finds it by walking up from the cwd, the way git
finds .git.

  db = "bench-logs/bench.db"            # relative to this file's dir
  host = "local"                        # this machine: 'local' or a [hosts] key

  [roots.store]                         # one table per root
  path = "bench-logs"
  host = "local"                        # or a [hosts] key
  kind = "store"                        # see KINDS
  pattern = ['[0-9]{8}-[0-9]{6}(-[A-Za-z0-9_.-]+)?']   # deletable leaves
  days = 7                              # guard 5's age (default: 2 for runs,
                                        # else the games' longest [bench.gc] days)
  own = false                           # the leaf must be the user's
  lock = "flock"                        # host roots: flock | bench-lock
  budget_gb = 40                        # local roots: the use status and
                                        # plan --pressure aim under (GB)
  budget_exclude = ["build-matrix"]     # top-level names it leaves out

  [never]
  local = ["game_files"]                # per host: paths no rule deletes
  hostA = ["~/xbr-bench/mygame/game_files"]

  [refs]
  paths = ["notes"]                     # more pin sources
  exclude = ["notes/bench-db"]          # never pin sources

  [release]
  export_maps = "notes/public"          # <slug>.map: <public> <private> <date>
  toolkit_map = "notes/public-toolkit-map/map.txt"   # <private> <public>
  toolkit = "xboxrecomp"                # the private toolkit repo
  cli = "xboxrecomp-cli"                # the CLI repo

  [hosts.hostA]
  os = "linux-proton"
  ssh = "hosta"                         # the ssh alias (default: the key)
  markers = ['^proton:\\s+/srv/u/']     # regexes over a run-info, first
  names = []                            # the run-info's host: line (exact)
  inbox = ""                            # the host's inbox dir

  [games]
  mygame = "mygame"                     # slug = game dir

  [clean]
  orchestrator = "lead"                 # the BENCHDB_AGENT that may pass
                                        # plan --release-failsafe, --slim
                                        # and --pressure

  [clean.slim]                          # plan --slim's bulk (the defaults)
  suffixes = [".bmp", ".img", ".f32", ".bgra", ".rec"]
  dirs = ["dump-*"]                     # globs of dirs taken whole
  days = 7                              # its age (at least 1)
  min_mb = 1                            # smaller ones stay (MiB allocated)

  [clean.integration]                   # a repo's integration branch, by its
  xboxrecomp = "posix-host/portability" # main checkout (default: the game's
                                        # [bench] main_branch, else main)

Every relative local path is relative to the config file's directory.
Without a config, the clean verbs are refused (D3).

A build host without the db (the PC under Windows) keeps a config of its
own above its checkouts that names itself and its inbox, so its builds,
packages and gen verbs copy their records there for `benchdb pull`:

  host = "pc"
  [hosts.pc]
  os = "windows"
  inbox = 'D:\\xbr\\benchdb-inbox'"""

import os
import re
import tomllib

ENV = "BENCHDB_CONFIG"
NAME = "benchdb.toml"
DELETABLE = ("store", "runs", "worktrees", "scratch", "host-scratch", "outputs")
KINDS = DELETABLE + ("inbox", "checkout", "notes")
OSES = ("macos", "windows", "linux-proton", "linux-native")
LOCKS = ("", "flock", "bench-lock")
TABLE_KEYS = {
    "roots": {
        "path",
        "host",
        "kind",
        "deletable",
        "pattern",
        "days",
        "own",
        "lock",
        "df",
        "budget_gb",
        "budget_exclude",
    },
    "hosts": {"os", "ssh", "markers", "names", "inbox", "label"},
}
REFS_KEYS = {"paths", "exclude"}
PENDING_KEYS = {"states", "states_file", "prefixes", "cache_minutes"}
# [pending] prefixes when the table names none: the tracker project ids.
DEFAULT_PREFIXES = ("BLX",)
CLEAN_KEYS = {"guard_hours", "integration", "orchestrator", "slim"}
SLIM_KEYS = {"suffixes", "dirs", "days", "min_mb"}
# plan --slim's bulk (design D1 of benchdb-slim): raw frame and audio
# dumps and disk images; logs, json, png and the verdict files stay.
SLIM_DEFAULTS = dict(
    suffixes=[".bmp", ".img", ".f32", ".bgra", ".rec"], dirs=["dump-*"], days=7.0, min_mb=1.0
)
BRANCH_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*")
RELEASE_KEYS = {"export_maps", "toolkit_map", "toolkit", "cli"}


GB = 1000**3  # decimal, as [disk] counts


class ConfigError(Exception):
    pass


def parse_slim(t):
    """([clean.slim] over SLIM_DEFAULTS, errors)."""
    out = dict(SLIM_DEFAULTS)
    out["suffixes"], out["dirs"] = list(out["suffixes"]), list(out["dirs"])
    if not isinstance(t, dict):
        return out, ["clean.slim: not a table"]
    errors = ["clean.slim.%s: unknown key" % k for k in sorted(set(t) - SLIM_KEYS)]
    suf = t.get("suffixes", out["suffixes"])
    if (
        not isinstance(suf, list)
        or not suf
        or not all(isinstance(x, str) and re.fullmatch(r"\.[A-Za-z0-9_]+", x) for x in suf)
    ):
        errors.append("clean.slim.suffixes: not a list of suffixes such as .bmp")
    else:
        out["suffixes"] = sorted({x.lower() for x in suf})
    dirs = t.get("dirs", out["dirs"])
    if not isinstance(dirs, list) or not all(
        isinstance(x, str) and x.strip("*?") and "/" not in x and "\\" not in x for x in dirs
    ):
        # A bare * would take every dir of a topic.
        errors.append("clean.slim.dirs: not a list of dir name globs such as dump-*")
    else:
        out["dirs"] = list(dirs)
    for k, least in (("days", 1), ("min_mb", 0)):
        v = t.get(k, out[k])
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not v >= least:
            errors.append("clean.slim.%s: %r is not a number of %g or more" % (k, v, least))
        else:
            out[k] = float(v)
    return out, errors


def find(cwd=None):
    """The path of benchdb.toml, or None: $BENCHDB_CONFIG when it is set
    (an explicit choice beats a file that happens to be above the cwd),
    else the nearest one walking up from cwd."""
    env = os.environ.get(ENV)
    if env:
        if not os.path.isfile(env):
            raise ConfigError("%s=%s: no such file" % (ENV, env))
        return os.path.abspath(env)
    d = os.path.abspath(cwd or os.getcwd())
    while True:
        p = os.path.join(d, NAME)
        if os.path.isfile(p):
            return p
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
    return None


class Root:
    def __init__(self, name, path, host, kind, deletable, patterns, days, own, lock, df):
        self.name, self.path, self.host, self.kind = name, path, host, kind
        self.deletable, self.patterns, self.days = deletable, patterns, days
        self.own, self.lock, self.df = own, lock, df
        # The use status and plan --pressure aim under (bytes), and the
        # top-level names left out of the count.
        self.budget, self.budget_exclude = None, ()

    @property
    def local(self):
        return self.host == "local"

    def matches(self, leaf):
        return any(p.fullmatch(leaf) for p in self.patterns)


class Host:
    def __init__(self, key, os_, ssh, markers, names, inbox, label):
        self.key, self.os, self.ssh = key, os_, ssh
        self.markers, self.names, self.inbox, self.label = markers, names, inbox, label


class Config:
    """A parsed benchdb.toml. path is None for the empty config (no file):
    queries work on a db given by path, and the clean verbs refuse."""

    def __init__(self, path=None, doc=None):
        self.path = path
        self.dir = os.path.dirname(path) if path else os.getcwd()
        doc = doc or {}
        errors = []
        known = {
            "db",
            "host",
            "roots",
            "never",
            "refs",
            "release",
            "hosts",
            "games",
            "pending",
            "clean",
            # The machine's free-space floor: the CLI's (disk.py), not benchdb's.
            "disk",
            # Worktree sets: the CLI's (wt.py), not benchdb's.
            "wt",
            # Disc images from the backups: the CLI's (disc.py), not benchdb's.
            "disc",
        }
        for k in doc:
            if k not in known:
                errors.append("%s: unknown key" % k)
        self.db = self.local_path(doc["db"]) if "db" in doc else None
        # A misspelt key (nevr, paterns) is an error, never a silent default.
        for table, keys in TABLE_KEYS.items():
            for name, t in sorted(doc.get(table, {}).items()):
                if not isinstance(t, dict):
                    errors.append("%s.%s: not a table" % (table, name))
                    continue
                for k in sorted(set(t) - keys):
                    errors.append("%s.%s.%s: unknown key" % (table, name, k))
        for table, keys in (
            ("refs", REFS_KEYS),
            ("release", RELEASE_KEYS),
            ("pending", PENDING_KEYS),
            ("clean", CLEAN_KEYS),
        ):
            for k in sorted(set(doc.get(table, {})) - keys):
                errors.append("%s.%s: unknown key" % (table, k))
        self.hosts = {}
        for key, h in sorted(doc.get("hosts", {}).items()):
            if not isinstance(h, dict):
                continue
            o = h.get("os", "")
            if o not in OSES:
                errors.append("hosts.%s.os: %r is not one of %s" % (key, o, ", ".join(OSES)))
            try:
                markers = [re.compile(m, re.M) for m in h.get("markers", [])]
            except re.error as e:
                errors.append("hosts.%s.markers: %s" % (key, e))
                markers = []
            self.hosts[key] = Host(
                key,
                o,
                h.get("ssh", key),
                markers,
                list(h.get("names", [])),
                h.get("inbox", ""),
                h.get("label", ""),
            )
        # Which machine reads this file: the writers' host key, and the
        # inbox their records go to when the file names no db.
        self.this_host = doc.get("host", "local")
        if not isinstance(self.this_host, str):
            # A table or list would be unhashable in the hosts lookup.
            errors.append("host: %r is not a string" % (self.this_host,))
            self.this_host = "local"
        elif self.this_host != "local" and self.this_host not in self.hosts:
            errors.append("host: %r is not local or a [hosts] key" % (self.this_host,))
        self.roots = {}
        for name, r in sorted(doc.get("roots", {}).items()):
            if not isinstance(r, dict):
                continue
            kind = r.get("kind", "")
            host = r.get("host", "local")
            if kind not in KINDS:
                errors.append("roots.%s.kind: %r is not one of %s" % (name, kind, ", ".join(KINDS)))
            if host != "local" and host not in self.hosts:
                errors.append("roots.%s.host: %r is not local or a [hosts] key" % (name, host))
            if "path" not in r:
                errors.append("roots.%s.path: required" % name)
                continue
            deletable = bool(r.get("deletable", kind in DELETABLE))
            if deletable and kind not in DELETABLE:
                errors.append("roots.%s: a %s root is never deletable" % (name, kind))
            pats = r.get("pattern", [])
            pats = [pats] if isinstance(pats, str) else list(pats)
            try:
                patterns = [re.compile(p) for p in pats]
            except re.error as e:
                errors.append("roots.%s.pattern: %s" % (name, e))
                patterns = []
            if deletable and not patterns:
                errors.append("roots.%s.pattern: a deletable root needs one" % name)
            if kind == "outputs" and host != "local":
                # Its guards read the tree (CMakeCache.txt, git, lsof) here.
                errors.append("roots.%s: an outputs root is local only" % name)
            lock = r.get("lock", "")
            if lock not in LOCKS:
                errors.append("roots.%s.lock: %r is not flock or bench-lock" % (name, lock))
            days = r.get("days")
            if days is not None:
                ok = isinstance(days, (int, float)) and not isinstance(days, bool)
                if not ok or not days >= 1:
                    # Guard 5's floor: under a day, a run being written or
                    # shipped would go (only plan --force-young goes lower).
                    errors.append("roots.%s.days: %r is not a number of 1 or more" % (name, days))
                    days = None
            budget = r.get("budget_gb")
            if budget is not None:
                ok = isinstance(budget, (int, float)) and not isinstance(budget, bool)
                if not ok or not budget > 0:
                    errors.append("roots.%s.budget_gb: %r is not a number above 0" % (name, budget))
                    budget = None
                elif host != "local":
                    # status and the pressure plan size a root on this disk.
                    errors.append("roots.%s.budget_gb: a local root only" % name)
                    budget = None
            excl = r.get("budget_exclude", [])
            if not isinstance(excl, list) or not all(
                isinstance(x, str) and x and "/" not in x and "\\" not in x and x not in (".", "..")
                for x in excl
            ):
                errors.append("roots.%s.budget_exclude: not a list of top-level names" % name)
                excl = []
            path = self.local_path(r["path"]) if host == "local" else r["path"]
            self.roots[name] = Root(
                name,
                path,
                host,
                kind,
                deletable,
                patterns,
                float(days) if days is not None else None,
                bool(r.get("own", False)),
                lock,
                r.get("df", ""),
            )
            if budget is not None:
                self.roots[name].budget = int(float(budget) * GB)
            self.roots[name].budget_exclude = tuple(excl)
        self.never = {}
        for host, paths in doc.get("never", {}).items():
            if host != "local" and host not in self.hosts:
                errors.append("never.%s: not local or a [hosts] key" % host)
                continue
            if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
                errors.append("never.%s: not a list of paths" % host)
                continue
            self.never[host] = [self.local_path(p) if host == "local" else p for p in paths]
        refs = doc.get("refs", {})
        self.refs = [self.local_path(p) for p in refs.get("paths", [])]
        self.refs_exclude = [self.local_path(p) for p in refs.get("exclude", [])]
        rel = doc.get("release", {})
        self.export_maps = self.local_path(rel["export_maps"]) if rel.get("export_maps") else None
        self.toolkit_map = self.local_path(rel["toolkit_map"]) if rel.get("toolkit_map") else None
        self.toolkit = self.local_path(rel["toolkit"]) if rel.get("toolkit") else None
        self.cli = self.local_path(rel["cli"]) if rel.get("cli") else None
        self.games = {k: self.local_path(v) for k, v in sorted(doc.get("games", {}).items())}
        # The tracker states that judge each citation (pending.py),
        # and the short age of unpinned runs.
        pend = doc.get("pending", {})
        self.pending = {}
        if pend:
            cmd = pend.get("states")
            if cmd is not None and (
                not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) for x in cmd)
            ):
                errors.append("pending.states: not a command (a list of strings)")
            elif cmd:
                self.pending["states"] = list(cmd)
            if "states_file" in pend:
                if not isinstance(pend["states_file"], str):
                    errors.append("pending.states_file: not a path")
                else:
                    self.pending["states_file"] = self.local_path(pend["states_file"])
            if "states" not in self.pending and "states_file" not in self.pending:
                errors.append("pending: needs states or states_file")
            pre = pend.get("prefixes", list(DEFAULT_PREFIXES))
            if (
                not isinstance(pre, list)
                or not pre
                or not all(
                    isinstance(x, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", x) for x in pre
                )
            ):
                errors.append("pending.prefixes: not a list of project identifiers")
            else:
                self.pending["prefixes"] = [x.upper() for x in pre]
            cm = pend.get("cache_minutes", 10)
            if isinstance(cm, bool) or not isinstance(cm, (int, float)) or cm < 0:
                errors.append("pending.cache_minutes: not a number of minutes")
            else:
                self.pending["cache_minutes"] = cm
        gh = doc.get("clean", {}).get("guard_hours")
        if gh is not None and (isinstance(gh, bool) or not isinstance(gh, (int, float)) or gh < 1):
            errors.append("clean.guard_hours: a number of hours, at least 1")
            gh = None
        self.guard_hours = float(gh) if gh is not None else None
        # The one agent (BENCHDB_AGENT) that may pass plan --release-failsafe.
        orch = doc.get("clean", {}).get("orchestrator", "")
        if not isinstance(orch, str):
            errors.append("clean.orchestrator: not an agent name")
            orch = ""
        self.orchestrator = orch.strip()
        # The branch a merged worktree's work must be on, by its repo's
        # main checkout (clean.Planner.merged).
        integ = doc.get("clean", {}).get("integration", {})
        self.integration = {}
        if not isinstance(integ, dict):
            errors.append("clean.integration: not a table of checkout = branch")
        else:
            for k, v in sorted(integ.items()):
                if not isinstance(v, str) or not BRANCH_RE.fullmatch(v) or ".." in v:
                    errors.append("clean.integration.%s: %r is not a branch name" % (k, v))
                    continue
                self.integration[self.local_path(k)] = v
        self.slim, slim_errors = parse_slim(doc.get("clean", {}).get("slim", {}))
        errors += slim_errors
        if errors:
            raise ConfigError("%s: %s" % (path or NAME, "; ".join(errors)))

    def local_path(self, p):
        p = os.path.expanduser(p)
        return os.path.normpath(p if os.path.isabs(p) else os.path.join(self.dir, p))

    @property
    def present(self):
        return self.path is not None

    def require(self, verb):
        """Refuses a deletion verb without a config file."""
        if not self.present:
            raise ConfigError(
                "benchdb %s: no %s (looked up from %s and in $%s); the clean verbs need one"
                % (verb, NAME, os.getcwd(), ENV)
            )

    def store(self):
        """The first local store root (where the db's locks, plans and
        backups live), or None."""
        for r in self.roots.values():
            if r.kind == "store" and r.local:
                return r
        return None

    def locate(self, path):
        """(root, relpath) of a local absolute path, by the deepest root
        that holds it; None when no root does (a path outside every root is
        refused when written, D4)."""
        p = os.path.normpath(os.path.abspath(path))
        best = None
        for r in self.roots.values():
            if not r.local:
                continue
            for base in {r.path, os.path.realpath(r.path)}:
                if p == base or p.startswith(base.rstrip(os.sep) + os.sep):
                    rel = os.path.relpath(p, base).replace(os.sep, "/")
                    if best is None or len(base) > len(best[2]):
                        best = (r.name, rel, base)
        return (best[0], best[1]) if best else None

    def host_of_alias(self, alias):
        for h in self.hosts.values():
            if h.ssh == alias or h.key == alias:
                return h.key
        return None


def load(path=None, cwd=None):
    """The workspace Config: path, else the one find() names, else the
    empty Config."""
    path = path or find(cwd)
    if not path:
        return Config()
    try:
        with open(path, "rb") as f:
            doc = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError("%s: %s" % (path, e)) from e
    return Config(os.path.abspath(path), doc)


def game_settings(game):
    """A game's [bench.db], [bench.db.regress] and [release] from its
    loaded manifest (defaults filled in by manifest.validate)."""
    m = game.m
    return {"db": m["bench"]["db"], "release": m["release"], "gc": m["bench"]["gc"]}
