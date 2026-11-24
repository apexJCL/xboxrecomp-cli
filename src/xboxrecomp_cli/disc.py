"""disc: the game's disc image on demand, from the owner's backups.

A workspace keeps no disc images once `import --check` passes: they are
backups (7z archives) in a folder this machine or the Windows PC can
read, a mounted share or a UNC path. `disc run` unpacks the game's one
into a temp dir of its own, checks it, hands its path to the consumer
(the game's import, or any command after `--`) and removes the dir, on
success, failure and Ctrl-C alike. `disc list` says what a run would
pick and where it would go, and writes nothing.

Where the backups are is the machine's, never the game's or the CLI's:
the [disc] table of the workspace config (benchdb.toml, found as disk.py
finds it), $XBR_DISC_SOURCE or --source. Nothing here names a host or a
share, and an unset key refuses with its name.

  [disc]
  source = "/Volumes/<share>/games/xbox"  # this machine's view
  on = "pc"                               # the default --on
  dir = ""                                # scratch parent, absolute (default: temp)
  seven_zip = ""                          # default: 7zz, 7z, 7za on PATH
  min_free_gb = 80                        # --on local: the floor after it
  [disc.archives]
  mygame = "<file>.7z"                    # when the name match is not enough
  [disc.pc]
  ssh = "<alias>"                         # the PC's ssh target
  root = "D:/.../{slug}"                  # holds game/ and xboxrecomp-cli/
  source = '\\\\<host>\\<share>\\games\\xbox'
  dir = "D:/.../disc-bench"               # required, a *-bench folder
  seven_zip = ""

--on pc (the default) runs `disc run --on local` in the PC's game tree
over ssh, with [disc.pc]'s source, dir and 7-Zip: the image is unpacked,
read and removed there and never crosses the network twice.

Each run writes an owner file (pid, the process's start) in its temp dir
and removes that dir itself. A later run skips a live run's dir and names
every other one with `benchdb plan`: derived data is deleted only through
benchdb, which journals it. On the PC the dir sits in a *-bench folder, a
pattern benchdb's PC scratch root matches."""

import argparse
import base64
import glob
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import tomllib

from . import disk, host, pwsh
from .host import CliError, Refusal

ENV_SOURCE = "XBR_DISC_SOURCE"
# The consumer's view of the image: {disc} in its arguments, $XBR_DISC
# and the game's [data] disc_env names in its environment.
PLACEHOLDER = "{disc}"
ENV_DISC = "XBR_DISC"
PREFIX = "xbr-disc-"
OWNER = "xbr-disc-owner.json"
# The scratch folders benchdb's host-scratch roots clean (benchdb.toml
# `pattern`): a run removes a dead run's dir only inside one of these.
BENCH_DIR = re.compile(r"^[a-z0-9-]+-bench$")
ARCHIVES = (".7z",)
IMAGES = (".iso", ".xiso")
# Inside a backup: what is never the disc itself.
NESTED = (".7z", ".zip", ".rar", ".tar", ".gz", ".xz", ".bz2", ".zst")
SEVEN_ZIPS = ("7zz", "7z", "7za")
# The Mac's rule (the workspace's CLAUDE.md): it keeps 80 GB free. Used when
# neither [disc] nor [disk] sets a floor.
DEFAULT_MIN_FREE_GB = 80
ONS = ("pc", "local")
KEYS = {"source", "on", "dir", "seven_zip", "min_free_gb", "archives", "pc"}
PC_KEYS = {"ssh", "root", "source", "dir", "seven_zip"}
IMPORT_MODES = ("check", "replace")


def g():
    return host.g()


class Config:
    """The [disc] table, checked; path is the file it came from (None: no
    workspace config, so only flags and $XBR_DISC_SOURCE configure it)."""

    def __init__(self, doc=None, path=None, env=None):
        env = os.environ if env is None else env
        self.path = path
        doc = doc or {}
        t = doc.get("disc", {})
        where = path or "the workspace config"
        if not isinstance(t, dict):
            raise CliError("%s: [disc] is not a table" % where)
        bad = sorted(set(t) - KEYS)
        if bad:
            raise CliError("%s: disc.%s: unknown key" % (where, bad[0]))
        self.source = env.get(ENV_SOURCE) or self._str(t, "source", where)
        self.on = self._str(t, "on", where) or "pc"
        if self.on not in ONS:
            raise CliError("%s: disc.on: want one of %s" % (where, ", ".join(ONS)))
        self.dir = self._str(t, "dir", where)
        self.dir = os.path.expanduser(self.dir)
        self.dir_error = None
        if self.dir and not os.path.isabs(self.dir):
            # Against which folder? The config's and the shell's differ, and
            # either guess could land the image in a tree; say so instead.
            # Kept, not raised: `disc list` reports it, a run refuses.
            self.dir_error = "%s: disc.dir: %r is relative; give an absolute folder" % (
                where,
                self.dir,
            )
        self.seven_zip = self._str(t, "seven_zip", where)
        self.min_free_gb = self._floor(t, doc, where)
        arch = t.get("archives", {})
        if not isinstance(arch, dict) or not all(isinstance(v, str) for v in arch.values()):
            raise CliError('%s: [disc.archives]: want slug = "file name" lines' % where)
        self.archives = dict(arch)
        pc = t.get("pc", {})
        if not isinstance(pc, dict):
            raise CliError("%s: [disc.pc] is not a table" % where)
        bad = sorted(set(pc) - PC_KEYS)
        if bad:
            raise CliError("%s: disc.pc.%s: unknown key" % (where, bad[0]))
        self.pc = {k: self._str(pc, k, where, "disc.pc.") for k in PC_KEYS}

    @staticmethod
    def _str(t, k, where, prefix="disc."):
        v = t.get(k, "")
        if not isinstance(v, str):
            raise CliError("%s: %s%s: want a string" % (where, prefix, k))
        return v

    @staticmethod
    def _floor(t, doc, where):
        """[disc] min_free_gb, else the machine's [disk] min_free_gb, else 80."""
        for key, table in (("disc.min_free_gb", t), ("disk.min_free_gb", doc.get("disk", {}))):
            if not isinstance(table, dict) or "min_free_gb" not in table:
                continue
            v = table["min_free_gb"]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                raise CliError("%s: %s: want a number of GB, 0 or more" % (where, key))
            return v
        return DEFAULT_MIN_FREE_GB

    def key(self, name):
        """How to name a key in a refusal: where it goes."""
        return "%s in %s" % (name, self.path) if self.path else "%s in benchdb.toml" % name


def load_config(start=None, env=None):
    path = disk.find_config(start or g().root)
    doc = {}
    if path:
        try:
            with open(path, "rb") as f:
                doc = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise CliError("%s: %s" % (path, e)) from e
    return Config(doc, path, env)


# ── the archive ──────────────────────────────────────────────────────────


def norm(s):
    """A name as the match compares it: lowercase letters and digits."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def backups(source):
    """The archive and image file names in source, sorted."""
    try:
        names = sorted(os.listdir(source))
    except OSError as e:
        raise CliError("disc source %s: %s" % (source, e.strerror or e)) from e
    return [
        n
        for n in names
        if n.lower().endswith(ARCHIVES + IMAGES) and os.path.isfile(os.path.join(source, n))
    ]


def choose(names, cfg, archive=None):
    """The backup this game takes from names: --archive, [disc.archives],
    else the one whose name holds the game's name or slug."""
    G = g()
    want = archive or cfg.archives.get(G.slug)
    if want:
        if want not in names:
            raise Refusal(
                "disc: no %s in the source (%s)" % (want, ", ".join(names) or "it is empty"),
                "disc-missing",
            )
        return want
    keys = {k for k in (norm(G.name), norm(G.slug)) if k}
    hits = [n for n in names if any(k in norm(os.path.splitext(n)[0]) for k in keys)]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        msg = "disc: no backup in the source names %s (%s)" % (
            G.name,
            ", ".join(names) or "it is empty",
        )
    else:
        msg = "disc: several backups name %s: %s" % (G.name, ", ".join(hits))
    raise Refusal(
        msg + "; pass --archive NAME or set %s" % cfg.key("[disc.archives] %s" % G.slug),
        "disc-ambiguous" if hits else "disc-missing",
    )


def seven_zip(cfg):
    if cfg.seven_zip:
        found = shutil.which(cfg.seven_zip)
        if not found:
            raise CliError("disc: no 7-Zip at %s (disc.seven_zip)" % cfg.seven_zip)
        return found
    for name in SEVEN_ZIPS:
        found = shutil.which(name)
        if found:
            return found
    raise Refusal(
        "disc: no 7-Zip on PATH (%s); install it or set %s"
        % (", ".join(SEVEN_ZIPS), cfg.key("[disc] seven_zip")),
        "no-7zip",
    )


def parse_listing(text):
    """[(path, size)] of the files in `7z l -slt -ba`'s output (folders
    left out)."""
    out = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        f = {}
        for line in block.splitlines():
            k, eq, v = line.partition(" = ")
            if eq:
                f[k.strip()] = v
        if "Path" not in f:
            continue
        if f.get("Folder") == "+" or f.get("Attributes", "").startswith("D"):
            continue
        try:
            size = int(f.get("Size") or 0)
        except ValueError:
            size = 0
        out.append((f["Path"], size))
    return out


def listing(sz, archive):
    p = subprocess.run(
        [sz, "l", "-slt", "-ba", archive],
        capture_output=True,
        text=True,
        errors="replace",
    )
    if p.returncode:
        raise CliError(
            "disc: 7-Zip cannot list %s (exit %d): %s"
            % (archive, p.returncode, p.stderr.strip() or p.stdout.strip())
        )
    return parse_listing(p.stdout)


# The smallest file an XDVDFS image can be: its volume descriptor sits in
# sector 32 (2 KiB sectors). A member smaller than this is not the disc.
MIN_IMAGE = 33 * 2048


def member(entries, archive):
    """The one disc image in the archive's entries: (path, size), judged by
    name and size before anything is unpacked."""
    base = os.path.basename(archive)
    if not entries:
        raise Refusal("disc: %s holds nothing" % base, "disc-not-one-image")
    images = [e for e in entries if e[0].lower().endswith(IMAGES)]
    if len(images) > 1:
        raise Refusal(
            "disc: %s holds %s, not one disc image" % (base, ", ".join(e[0] for e in images)),
            "disc-not-one-image",
        )
    if not images:
        nested = [e[0] for e in entries if e[0].lower().endswith(NESTED)]
        if nested:
            what = "an archive inside the backup (%s): repack the image itself" % ", ".join(nested)
        else:
            what = "no %s file (%s)" % (" or ".join(IMAGES), ", ".join(e[0] for e in entries))
        raise Refusal("disc: %s holds %s, not a disc image" % (base, what), "disc-not-image")
    path, size = images[0]
    parts = re.split(r"[\\/]", path)
    if os.path.isabs(path) or ".." in parts or re.match(r"^[A-Za-z]:", path):
        raise CliError("disc: %s: the member %s leaves the folder" % (archive, path))
    check_size(path, size)
    return images[0]


def check_size(name, size):
    if size < MIN_IMAGE:
        raise Refusal(
            "disc: %s is %d bytes, too small to be a disc image" % (name, size), "disc-not-image"
        )


def unpack(sz, archive, name, dest):
    """name from archive into dest (7-Zip tests each member's CRC as it
    goes and exits non-zero on a bad one); its path."""
    host.say("disc: unpacking %s from %s" % (name, archive))
    # -spd: the name is a name, not a wildcard ([ and * are legal in one).
    rc = run_child([sz, "x", "-y", "-bd", "-bso0", "-spd", "-o" + dest, archive, "--", name])
    if rc:
        raise CliError(
            "disc: 7-Zip failed on %s (exit %d): a bad CRC or a short archive; "
            "the backup itself needs checking" % (archive, rc)
        )
    out = os.path.join(dest, *re.split(r"[\\/]", name))
    if not os.path.isfile(out):
        raise CliError("disc: 7-Zip left no %s" % name)
    return out


# ── the checks ───────────────────────────────────────────────────────────


def verify(path):
    """The image's title against [xbe] title_id (import's check: another
    game refuses), then fingerprint's verdict, which only warns."""
    from . import dump, fingerprint

    try:
        src = dump.Source(path)
    except CliError as e:
        raise Refusal("disc: %s" % e, "disc-not-image") from e
    with src:
        if src.kind != "image":
            raise Refusal("disc: %s is not a disc image" % path, "disc-not-image")
        h = dump.verify_title(src)
    v = fingerprint.of_path(path)
    note = fingerprint.note(v)
    if note:
        host.say("disc: %s" % note)
    host.say(
        "disc: %s, title 0x%08X, XBE %s (%s)"
        % (os.path.basename(path), h["title_id"], v.sha[:12], v.verdict)
    )
    return v


# ── the scratch folder ───────────────────────────────────────────────────


def inside(path, root):
    root = root.rstrip(os.sep)
    return path == root or path.startswith(root + os.sep)


def git_top(path):
    """The git work tree path lies in, or None."""
    from . import resources

    try:
        p = subprocess.run(
            ["git", "-C", resources.existing(path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    return p.stdout.strip() if p.returncode == 0 and p.stdout.strip() else None


def scratch_parent(cfg, d=None):
    """The temp dir's parent, resolved. Refused inside the game, its
    game_files, the workspace or a git work tree: an image there could be
    committed, imported or cleaned as that tree's own."""
    if not d and cfg.dir_error:
        raise CliError(cfg.dir_error)
    parent = os.path.realpath(os.path.abspath(d or cfg.dir or tempfile.gettempdir()))
    G = g()
    # The narrowest first, so the message names the tree that matters.
    fences = [("its game_files", G.game_files), ("the game", G.root)]
    if cfg.path:
        fences.append(("the workspace", os.path.dirname(os.path.abspath(cfg.path))))
    for what, root in fences:
        if inside(parent, os.path.realpath(root)):
            raise CliError(
                "disc: the scratch folder %s is inside %s (%s); give one outside it "
                "(--dir, [disc] dir)" % (parent, what, os.path.realpath(root))
            )
    top = git_top(parent)
    if top:
        raise CliError(
            "disc: the scratch folder %s is inside the git work tree %s; give one outside "
            "it (--dir, [disc] dir)" % (parent, top)
        )
    return parent


def check_space(parent, need, cfg, import_mode=None):
    """Refuse when unpacking need bytes (and, for --import replace on the
    same disk, the import's copy of them) would leave parent's disk under
    the floor, or when its free space cannot be read."""
    from . import resources

    free = resources.disk_free(parent)
    if free is None:
        raise Refusal(
            "disc: cannot read the free space on the disk of %s; not unpacking there" % parent,
            disk.CODE,
        )
    total, what = need, "the image (%s)" % resources.gb(need)
    if import_mode == "replace" and resources.volume(g().game_files) == resources.volume(parent):
        total += need
        what = "the image and the import's copy of it (%s)" % resources.gb(total)
    floor = int(cfg.min_free_gb * disk.GB)
    if free - total >= floor:
        return
    raise Refusal(
        "disc: %s free on the disk of %s; %s would leave %s, under the floor of %s (%s). "
        "Run it on the PC (--on pc) or free space first"
        % (
            resources.gb(free),
            parent,
            what,
            resources.gb(max(0, free - total)),
            resources.gb(floor),
            cfg.key("[disc] min_free_gb or [disk] min_free_gb"),
        ),
        disk.CODE,
    )


# ── owners and leftovers ─────────────────────────────────────────────────


def proc_start(pid):
    """When process pid started, as a token that differs once the pid is
    reused; None when no such process runs. OSError: this host cannot
    tell."""
    if os.name == "nt":
        return _proc_start_nt(pid)
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/%d/stat" % pid, encoding="ascii", errors="replace") as f:
                stat = f.read()
        except FileNotFoundError:
            return None
        # Field 22, starttime; the name in (...) may hold spaces.
        return stat.rpartition(")")[2].split()[19]
    p = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True, text=True)
    out = p.stdout.strip()
    if not out:
        # ps says nothing and exits 1 for no such process; anything on
        # stderr (a sandbox, a missing ps) means it could not look.
        if p.returncode == 1 and not p.stderr.strip():
            return None
        raise OSError("ps -p %d: exit %d %s" % (pid, p.returncode, p.stderr.strip()))
    return out


def _proc_start_nt(pid):
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        err = ctypes.get_last_error()
        if err == 87:  # ERROR_INVALID_PARAMETER: no process has that id
            return None
        raise OSError("OpenProcess(%d): error %d" % (pid, err))
    try:
        code = wintypes.DWORD()
        if k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:  # STILL_ACTIVE
            return None
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)):
            raise OSError("GetProcessTimes(%d): error %d" % (pid, ctypes.get_last_error()))
        return str((t[0].dwHighDateTime << 32) | t[0].dwLowDateTime)
    finally:
        k.CloseHandle(h)


def write_owner(tmp):
    """Who made tmp, so a later run can tell a live run's dir from a dead
    one's. No start token (this host cannot tell): the dir is never
    removed by another run, only named."""
    try:
        start = proc_start(os.getpid())
    except OSError:
        start = None
    with open(os.path.join(tmp, OWNER), "w", encoding="utf-8") as f:
        json.dump(
            {"pid": os.getpid(), "start": start, "host": socket.gethostname(), "time": time.time()},
            f,
        )


def owner_state(d):
    """'alive', 'dead' or 'unknown': the run that made temp dir d."""
    try:
        with open(os.path.join(d, OWNER), encoding="utf-8") as f:
            o = json.load(f)
        pid, start, made_on = int(o["pid"]), o["start"], o["host"]
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"
    if made_on != socket.gethostname() or not start:
        return "unknown"
    try:
        now = proc_start(pid)
    except OSError:
        return "unknown"
    return "alive" if now == start else "dead"


def scan(parents):
    """Name the temp dirs earlier runs left in parents; a live run's is
    skipped. Nothing is removed: derived data goes only through benchdb,
    which journals each deletion."""
    seen = set()
    for parent in parents:
        if not parent or parent in seen:
            continue
        seen.add(parent)
        for d in sorted(glob.glob(os.path.join(glob.escape(parent), PREFIX + g().slug + "-*"))):
            state = owner_state(d)
            if state == "alive":
                continue
            host.say(
                "WARNING: disc: %s is left from an earlier run (%s); clean it with "
                "`benchdb plan %s` and `benchdb clean`"
                % (
                    d,
                    "that run is gone" if state == "dead" else "no owner this run can check",
                    d,
                )
            )


def parents_of(cfg, parent=None):
    """The scratch parents to scan, resolved, so one folder under two names
    ($TMPDIR and /private/var on the Mac) is scanned once."""
    mine = None if cfg.dir_error else cfg.dir
    return [os.path.realpath(p) for p in (parent, mine, tempfile.gettempdir()) if p]


# ── the consumer ─────────────────────────────────────────────────────────


class Unwinding:
    """SIGTERM and SIGHUP (a closed terminal, a kill) end the run as Ctrl-C
    does, so its finally stops the consumer and removes the temp dir (as
    bench_matrix's catch_signals). Once held (the cleanup has begun) a
    signal waits until the cleanup is done. Only the main thread can set
    handlers; elsewhere the defaults stay."""

    def __enter__(self):
        self.prior, self.held, self.pending = {}, False, None

        def unwind(signum, frame):
            if self.held or self.pending:
                self.pending = self.pending or signum
                return
            self.pending = signum
            raise SystemExit(128 + signum)

        for name in ("SIGTERM", "SIGHUP"):
            sig = getattr(signal, name, None)
            if sig is None:
                continue
            try:
                self.prior[sig] = signal.signal(sig, unwind)
            except ValueError:
                break
        return self

    def hold(self):
        """The cleanup has begun: SIGTERM and SIGHUP wait (their handler
        sees held), and so does SIGINT, until __exit__."""
        self.held = True
        try:
            self.prior.setdefault(signal.SIGINT, signal.signal(signal.SIGINT, self._later))
        except ValueError:
            pass

    def _later(self, signum, frame):
        self.pending = self.pending or signum

    def __exit__(self, exc_type, *exc):
        for sig, h in self.prior.items():
            signal.signal(sig, h)
        if self.pending and exc_type is None:
            if self.pending == signal.SIGINT:
                raise KeyboardInterrupt
            raise SystemExit(128 + self.pending)


def run_child(argv, env=None):
    """argv in a process group of its own, waited for. An unwind (Ctrl-C,
    SIGTERM, SIGHUP) stops the group before it goes on: nothing the child
    started still reads the image when its dir is removed."""
    if os.name == "nt":
        kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        kw = {"start_new_session": True}
    sys.stdout.flush()
    try:
        p = subprocess.Popen(argv, env=env, **kw)
    except OSError as e:
        raise CliError("disc: cannot run %s: %s" % (argv[0], e.strerror or e)) from e
    try:
        return p.wait()
    except BaseException:
        stop(p)
        raise


def stop(p, grace=10.0):
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            pass
    try:
        p.wait(grace)
    except subprocess.TimeoutExpired:
        pass
    if os.name != "nt":
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        p.wait(grace)
    except subprocess.TimeoutExpired:
        host.say("WARNING: disc: the consumer (pid %d) did not stop" % p.pid)


def consumer_argv(cmd, path):
    return [w.replace(PLACEHOLDER, path) for w in cmd]


def disc_env():
    """$XBR_DISC and the game's [data] disc_env names (checked, and kept off
    the system's and the CLI's own names, when game.toml loads)."""
    return [ENV_DISC] + list(g().m["data"].get("disc_env", []))


def consume(path, import_mode, cmd):
    if import_mode:
        from . import dump

        host.step("import %s --%s" % (path, import_mode))
        return dump.run_import(
            path, replace=import_mode == "replace", check_only=import_mode == "check"
        )
    if not cmd:
        host.say("disc: the backup is sound (no --import and no command: nothing else to do)")
        return 0
    argv = consumer_argv(cmd, path)
    env = dict(os.environ, **{k: path for k in disc_env()})
    host.step(" ".join(argv))
    return run_child(argv, env)


def run_local(cfg, source, archive, import_mode, cmd, parent):
    if not source:
        raise Refusal(
            "disc: no backup source: set %s, $%s or pass --source DIR"
            % (cfg.key("[disc] source"), ENV_SOURCE),
            "no-disc-source",
        )
    if not os.path.isdir(source):
        raise CliError("disc: the backup source %s is not a folder here (is it mounted?)" % source)
    name = choose(backups(source), cfg, archive)
    src = os.path.join(source, name)
    is_image = name.lower().endswith(IMAGES)
    sz = None
    if is_image:
        inner, need = name, os.path.getsize(src)
        check_size(name, need)
    else:
        sz = seven_zip(cfg)
        inner, need = member(listing(sz, src), src)
    os.makedirs(parent, exist_ok=True)
    scan(parents_of(cfg, parent))
    check_space(parent, need, cfg, import_mode)
    with Unwinding() as u:
        tmp = None
        try:
            # Inside the try: a signal between mkdtemp and the owner file
            # still removes the dir.
            tmp = tempfile.mkdtemp(prefix="%s%s-" % (PREFIX, g().slug), dir=parent)
            write_owner(tmp)
            if is_image:
                host.say("disc: copying %s" % src)
                path = os.path.join(tmp, name)
                shutil.copyfile(src, path)
            else:
                path = unpack(sz, src, inner, tmp)
            verify(path)
            return consume(path, import_mode, cmd)
        finally:
            u.hold()
            if tmp is not None:
                remove_own(tmp)


def remove_own(tmp):
    """This run's own temp dir, which only it made and only it uses."""
    shutil.rmtree(tmp, ignore_errors=True)
    if os.path.exists(tmp):
        host.say("WARNING: disc: could not remove %s; clean it with `benchdb plan %s`" % (tmp, tmp))
    else:
        host.say("disc: removed %s" % tmp)


# ── the PC ───────────────────────────────────────────────────────────────


def pc_dir(cfg):
    """[disc.pc] dir: required, and a *-bench folder, so benchdb's PC
    scratch root matches what a killed run leaves (no fallback to the PC's
    %TEMP%)."""
    d = cfg.pc["dir"].rstrip("\\/")
    if not d:
        raise Refusal(
            "disc: --on pc needs %s: a <name>-bench scratch folder on the PC"
            % cfg.key("[disc.pc] dir"),
            "no-disc-pc",
        )
    if not BENCH_DIR.match(re.split(r"[\\/]", d)[-1]):
        raise CliError(
            "disc: [disc.pc] dir %s: want a folder named <name>-bench (benchdb's scratch "
            "pattern), so what a killed run leaves can be cleaned" % d
        )
    return d


def pc_script(cfg, archive, import_mode, cmd):
    """The PowerShell the PC runs: the same command, --on local, in its
    game tree with its own view of the backups."""
    G = g()
    pc = cfg.pc
    for k in ("ssh", "root", "source"):
        if not pc[k]:
            raise Refusal(
                "disc: --on pc needs %s (or pass --on local)" % cfg.key("[disc.pc] %s" % k),
                "no-disc-pc",
            )
    if import_mode == "replace":
        # The PC tree's game_files/ is the bench build host's: its builds
        # and runs read it under D:/xbr/.bench-lock, which this would not
        # hold.
        raise Refusal(
            "disc: --on pc --import replace would rewrite the PC tree's game_files/ outside "
            "the bench lock its builds take; run it --on local, where the game's own "
            "game_files/ is replaced",
            "disc-pc-replace",
        )
    root = pc["root"].replace("{slug}", G.slug).replace("\\", "/").rstrip("/")
    args = ["disc", "run", "--on", "local", "--source", pc["source"], "--dir", pc_dir(cfg)]
    args += ["--min-free-gb", "%g" % cfg.min_free_gb]
    if pc["seven_zip"]:
        args += ["--seven-zip", pc["seven_zip"]]
    archive = archive or cfg.archives.get(G.slug)
    if archive:
        args += ["--archive", archive]
    if import_mode:
        args += ["--import", import_mode]
    if cmd:
        args += ["--"] + list(cmd)
    for w in args:
        problem = pwsh.native_arg_problem(w)
        if problem:
            raise CliError("disc: --on pc: the argument %r holds %s" % (w, problem))
    return "\n".join(
        [
            "$ErrorActionPreference = 'Stop'",
            "$root = %s" % pwsh.quote(root),
            "$env:XBOXRECOMP_DIR = Join-Path $root 'xboxrecomp'",
            "$env:XBOXRECOMP_CLI_DIR = Join-Path $root 'xboxrecomp-cli'",
            "Remove-Item Env:VIRTUAL_ENV, Env:UV_PROJECT_ENVIRONMENT -ErrorAction SilentlyContinue",
            "$xbr = @('run', '--quiet', '--project', $env:XBOXRECOMP_CLI_DIR, '--locked', "
            "'--no-dev', 'xbr', '--game', (Join-Path $root 'game'), '--prog', %s)"
            % pwsh.quote(G.slug),
            "$a = @(%s)" % ", ".join(pwsh.quote(w) for w in args),
            "& uv @xbr @a",
            "exit $LASTEXITCODE",
        ]
    )


def pc_argv(cfg, script):
    from .bench.remote import KEEPALIVE, ssh_bin

    # -EncodedCommand: base64 of UTF-16LE, so neither cmd.exe (the OpenSSH
    # server's shell) nor PowerShell re-reads the share path's backslashes
    # or the command's quotes.
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return (
        [ssh_bin(), "-o", "BatchMode=yes"]
        + KEEPALIVE
        + [
            cfg.pc["ssh"],
            "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + enc,
        ]
    )


def run_pc(cfg, archive, import_mode, cmd):
    from .bench.remote import BenchError

    script = pc_script(cfg, archive, import_mode, cmd)
    try:
        argv = pc_argv(cfg, script)
    except BenchError as e:
        raise CliError(str(e)) from e
    host.say("disc: on the PC (%s)" % cfg.pc["ssh"])
    sys.stdout.flush()
    # A Ctrl-C or a dropped link ends ssh, not the PC's run: that one goes
    # on to its own cleanup, or, killed, leaves its dir in the *-bench
    # folder for benchdb (the next run there names it).
    return subprocess.run(argv, stdin=subprocess.DEVNULL).returncode


# ── the command ──────────────────────────────────────────────────────────


def gb_arg(v):
    try:
        n = float(v)
    except ValueError:
        n = -1
    if n < 0:
        raise argparse.ArgumentTypeError("want a number of GB, 0 or more")
    return n


def configure(p):
    sub = p.add_subparsers(dest="action", metavar="action")
    sub.required = True
    ls = sub.add_parser(
        "list",
        description="the backup source, its archives, the one this game takes, where a run "
        "goes and what earlier runs left; writes nothing",
    )
    ls.add_argument("--source", help="the folder of backups (default: [disc] source)")
    r = sub.add_parser(
        "run",
        description="unpack this game's disc image from its backup into a temp dir, check it, "
        "run --import or CMD on it ({disc}, $XBR_DISC, [data] disc_env), then remove it. "
        "Neither: only check the backup",
    )
    r.add_argument(
        "--on",
        choices=ONS,
        help="where it runs: the Windows PC over ssh, or this machine (default: [disc] on, "
        "else pc)",
    )
    r.add_argument("--archive", help="the backup's file name in the source")
    r.add_argument(
        "--import",
        dest="import_mode",
        choices=IMPORT_MODES,
        help="import the image: --check against game_files/, or --replace it (--on local)",
    )
    r.add_argument(
        "--min-free-gb",
        dest="min_free_gb",
        type=gb_arg,
        help="the floor left free after unpacking (default: [disc], else [disk], else 80)",
    )
    r.add_argument("--source", help="--on local: the folder of backups")
    r.add_argument("--dir", help="--on local: the temp dir's parent (default: [disc] dir)")
    r.add_argument("--seven-zip", dest="seven_zip", help="--on local: the 7-Zip binary")
    r.add_argument("cmd", nargs=argparse.REMAINDER, help="-- CMD...: the consumer")


def run(a):
    cfg = load_config()
    if a.action == "list":
        return cmd_list(cfg, a)
    cmd = list(a.cmd or [])
    if cmd[:1] == ["--"]:
        cmd = cmd[1:]
    if a.import_mode and cmd:
        raise CliError("disc run: --import or a command, not both")
    if a.min_free_gb is not None:
        cfg.min_free_gb = a.min_free_gb
    on = a.on or cfg.on
    if on == "pc":
        if a.source or a.dir or a.seven_zip:
            raise CliError(
                "disc run: --source, --dir and --seven-zip are --on local's ([disc.pc] sets the PC's)"
            )
        return run_pc(cfg, a.archive, a.import_mode, cmd)
    if a.seven_zip:
        cfg.seven_zip = a.seven_zip
    return run_local(
        cfg, a.source or cfg.source, a.archive, a.import_mode, cmd, scratch_parent(cfg, a.dir)
    )


def cmd_list(cfg, a):
    G = g()
    source = a.source or cfg.source
    host.say("config: %s" % (cfg.path or "none (no benchdb.toml here or above)"))
    host.say(
        "runs on: %s" % cfg.on
        + (" (%s)" % cfg.pc["ssh"] if cfg.on == "pc" and cfg.pc["ssh"] else "")
    )
    try:
        parent = scratch_parent(cfg)
        host.say("scratch: %s" % parent)
    except CliError as e:
        host.say("scratch: %s" % e)
        parent = None
    scan(parents_of(cfg, parent))
    if not source:
        host.say("source: not set ([disc] source, $%s or --source)" % ENV_SOURCE)
        return 0
    host.say("source: %s" % source)
    if not os.path.isdir(source):
        host.say("  not a folder here (is it mounted?)")
        return 1
    names = backups(source)
    for n in names:
        host.say("  %s" % n)
    try:
        host.say("%s takes: %s" % (G.slug, choose(names, cfg)))
    except CliError as e:
        host.say(str(e))
        return 1
    return 0
