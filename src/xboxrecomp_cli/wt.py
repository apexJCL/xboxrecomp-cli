"""Worktree sets: one agent's worktrees, one per repo, under the workspace's
wt root, each on its own branch (or detached at its base, --detach), with
the untracked state its repo's rules name. Run outside any game, like `frames`.

  xbr wt new NAME REPO... [--base [REPO=]BRANCH]... [--branch [REPO=]BRANCH]...
             [--detach] [--add] [--dry-run] [--workspace DIR] [--low-disk-ok]
  xbr wt repos [--workspace DIR]

The workspace is the folder of benchdb.toml ($BENCHDB_CONFIG, else found
walking up from the cwd) or --workspace DIR. The repos are its main
checkouts (a .git folder, not a worktree's .git file) one or two levels
down, outside the wt root, plus [wt.repos.<key>] path; each is named by its
path from the workspace, and its worktree sits at <wt root>/NAME/<that
path>, so sibling paths (../xboxrecomp) resolve inside the set too. Every
path given to git is absolute: a relative `git -C repo worktree add
wt/NAME` would put the worktree inside the main checkout.

Base, per repo: --base REPO=B, a bare --base B, [wt.repos.<repo>] base,
[clean.integration] <repo>, else the branch the main checkout is on. A bare
--base never overrides a configured base: it refuses (base-conflict) and
asks for REPO=B, which the plan line then names as an override. The
branch: --branch REPO=B, a bare --branch B, else NAME, each a valid branch
name (git check-ref-format --branch); one that exists and no worktree holds
is checked out as it is, and an explicit --base for it refuses
(base-unused): the branch would not start from it. --detach makes no
branch: each worktree is detached at its base's commit, for read-only
bench and golden runs that would otherwise leave empty branches behind;
it refuses --branch (detach-branch), and an existing branch named NAME is
neither checked out nor a reason for base-unused. A dirty main checkout does not
matter: the branch starts from the base ref, not the working tree.

Untracked state (the repo's rules; only entries the main checkout has):
- a game repo (game.toml at its root) links data.game_files, third_party,
  .venv* and bench-logs (the runs' store, a link or a real folder in the
  main checkout), and clones pipeline.out, pipeline.gen and the gen key
  beside it (gen.key.json: without it `bench build` sees gen as stale);
- any repo re-makes its untracked top-level symlinks (bench-logs);
- [wt.repos.<repo>] link = [...] and clone = [...] add more (globs too).
A link points at the main entry's real path, absolute. A clone is one
clonefile(2) per entry (APFS: no space; a folder in one call), else a plain
copy; a symlink inside it is kept as it is, and an entry that is itself a
symlink becomes a link to its real path. A path the branch tracks in part
is entered and only its missing children are linked or cloned: a tracked
file always wins. A rule inside another rule's whole link or clone is
skipped and the plan says so: writing it would go through the link into
the main checkout. .venv* is linked only in game repos: a repo that
installs itself (an editable package) would share a venv whose .pth names
the main checkout's source. No default rule names build*/ (a CMake cache
names its source tree); a game's pipeline.out may.

  [wt]
  dir = "wt"                       # default: the worktrees root, else wt
  [wt.repos.xboxrecomp]            # key: the repo's path from the workspace
  base = "posix-host/portability"
  link = ["third_party/llvm-mingw"]
  clone = []
  path = "xboxrecomp"              # a repo the scan does not find

Every check runs before the first write: an unknown repo, a bad NAME or
branch, an existing wt/NAME (unless --add) or wt/NAME/<repo>, a set whose
real path is inside a main checkout, a base that does not resolve, is
ambiguous or would go unused, a branch a worktree holds, the [disk] floor
(and, where a clone can only be a copy, the floor after the copy).
--dry-run prints the plan and the refusals and writes nothing. A failure
part way keeps the worktrees made, prints how to remove them and removes
only the folders this run made that are still empty. Removal stays with
`git worktree remove` and `benchdb plan`/`clean`: no wt rm."""

import argparse
import glob
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tomllib

from . import disk, host, resources
from .host import CliError, Refusal

NAME_RE = re.compile(r"[A-Za-z0-9_.-]+\Z")
WT_KEYS = {"dir", "repos"}
REPO_KEYS = {"path", "base", "link", "clone"}
GAME_LINKS = ("third_party", ".venv*", "bench-logs")
# The generation key recomp writes beside gen/ (manifest.Game.gen_key).
GEN_KEY = "gen.key.json"
SCAN_DEPTH = 2


def git(cwd, *args, check=True):
    p = subprocess.run(
        ["git", "-C", cwd] + list(args),
        capture_output=True,
        text=True,
    )
    if check and p.returncode:
        raise CliError("git -C %s %s: %s" % (cwd, " ".join(args), p.stderr.strip()))
    return p


def inside(rel):
    """A relative path that stays under its root."""
    if not isinstance(rel, str) or not rel or rel.startswith(("/", "~", "\\")):
        return False
    return ".." not in rel.replace("\\", "/").split("/") and not os.path.isabs(rel)


def is_main_checkout(path):
    return os.path.isdir(os.path.join(path, ".git"))


class Repo:
    def __init__(self, name, path, cfg):
        self.name, self.path, self.cfg = name, path, cfg
        self.game = os.path.isfile(os.path.join(path, "game.toml"))
        self._manifest = None

    def manifest(self):
        if self._manifest is None:
            path = os.path.join(self.path, "game.toml")
            try:
                with open(path, "rb") as f:
                    self._manifest = tomllib.load(f)
            except (OSError, tomllib.TOMLDecodeError) as e:
                raise CliError("%s: %s" % (path, e)) from e
        return self._manifest

    def rules(self):
        """(link patterns, clone patterns), paths from the repo root."""
        links, clones = [], []
        if self.game:
            m = self.manifest()
            data, pipe = m.get("data", {}), m.get("pipeline", {})
            links += [data.get("game_files", "game_files")] + list(GAME_LINKS)
            clones.append(pipe.get("out", "analysis"))
            gen = posixpath.normpath(pipe["gen"].replace("\\", "/")) if pipe.get("gen") else ""
            if gen and gen != ".":
                # The key goes with gen: a gen without it reads as stale.
                clones += [gen, posixpath.join(posixpath.dirname(gen), GEN_KEY)]
        links += self.cfg.get("link", [])
        clones += self.cfg.get("clone", [])
        return links, clones


class Workspace:
    def __init__(self, root, cfg_path, doc):
        self.root, self.cfg_path, self.doc = root, cfg_path, doc
        t = doc.get("wt", {})
        if not isinstance(t, dict):
            raise CliError("%s: [wt] is not a table" % cfg_path)
        bad = sorted(set(t) - WT_KEYS)
        if bad:
            raise CliError("%s: wt.%s: unknown key" % (cfg_path, bad[0]))
        repos = t.get("repos", {})
        for key, r in sorted(repos.items()):
            if not isinstance(r, dict):
                raise CliError("%s: wt.repos.%s: not a table" % (cfg_path, key))
            bad = sorted(set(r) - REPO_KEYS)
            if bad:
                raise CliError("%s: wt.repos.%s.%s: unknown key" % (cfg_path, key, bad[0]))
            # The key names wt/NAME/<key> and the path a main checkout: both
            # stay inside the workspace.
            for what, v in (("", key), (".path", r.get("path", key))):
                if not inside(v):
                    raise CliError(
                        "%s: wt.repos.%s%s: %r is absolute or has .. (a path from the workspace)"
                        % (cfg_path, key, what, v)
                    )
            for k in ("link", "clone"):
                v = r.get(k, [])
                if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                    raise CliError("%s: wt.repos.%s.%s: want a list of paths" % (cfg_path, key, k))
                for x in v:
                    if not inside(x):
                        raise CliError(
                            "%s: wt.repos.%s.%s: %r is absolute or has .. (a path from the repo)"
                            % (cfg_path, key, k, x)
                        )
        self.repo_cfg = repos
        self.wt_dir = self.abs(t["dir"]) if "dir" in t else self.worktrees_root()
        self.integration = doc.get("clean", {}).get("integration", {})
        self.repos = self.discover()

    def abs(self, p):
        return os.path.normpath(os.path.join(self.root, os.path.expanduser(p)))

    def worktrees_root(self):
        roots = [
            r
            for r in self.doc.get("roots", {}).values()
            if isinstance(r, dict)
            and r.get("kind") == "worktrees"
            and r.get("host", "local") == "local"
        ]
        return self.abs(roots[0]["path"]) if len(roots) == 1 else self.abs("wt")

    def discover(self):
        found = {}

        def scan(d, depth):
            try:
                names = sorted(os.listdir(d))
            except OSError:
                return
            for n in names:
                p = os.path.join(d, n)
                if n.startswith(".") or not os.path.isdir(p) or os.path.islink(p):
                    continue
                if os.path.realpath(p) == os.path.realpath(self.wt_dir):
                    continue
                if is_main_checkout(p):
                    found[os.path.relpath(p, self.root).replace(os.sep, "/")] = p
                elif depth < SCAN_DEPTH:
                    scan(p, depth + 1)

        scan(self.root, 1)
        for key, r in self.repo_cfg.items():
            p = self.abs(r.get("path", key))
            if not is_main_checkout(p):
                raise CliError(
                    "%s: wt.repos.%s: %s is not a main checkout" % (self.cfg_path, key, p)
                )
            found[key] = p
        return {k: Repo(k, p, self.repo_cfg.get(k, {})) for k, p in sorted(found.items())}

    def configured_base(self, repo):
        """(base, where it came from) from the config, or (None, None)."""
        if repo.cfg.get("base"):
            return repo.cfg["base"], "[wt.repos.%s] base" % repo.name
        if self.integration.get(repo.name):
            return self.integration[repo.name], "[clean.integration] %s" % repo.name
        return None, None

    def base_of(self, repo):
        """(base, where it came from) from the config or the main checkout,
        or (None, why)."""
        base, why = self.configured_base(repo)
        if base:
            return base, why
        p = git(repo.path, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        if p.returncode == 0:
            return p.stdout.strip(), "the main checkout's branch"
        return None, "the main checkout is detached"


def find_workspace(arg, start):
    if arg:
        root = os.path.abspath(arg)
        if not os.path.isdir(root):
            raise CliError("--workspace %s: no such folder" % arg)
        cfg = os.path.join(root, "benchdb.toml")
        cfg = cfg if os.path.isfile(cfg) else None
    else:
        cfg = disk.find_config(start)
        if not cfg:
            raise Refusal(
                "no workspace: no benchdb.toml here or above (or $BENCHDB_CONFIG); "
                "pass --workspace DIR",
                "no-workspace",
            )
        root = os.path.dirname(cfg)
    doc = {}
    if cfg:
        try:
            with open(cfg, "rb") as f:
                doc = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise CliError("%s: %s" % (cfg, e)) from e
    return Workspace(root, cfg, doc)


def worktrees(repo_path):
    """{branch: worktree path} for every worktree of the repo, the main
    checkout included."""
    out, cur = {}, None
    for line in git(repo_path, "worktree", "list", "--porcelain").stdout.splitlines():
        if line.startswith("worktree "):
            cur = line[len("worktree ") :]
        elif line.startswith("branch refs/heads/") and cur:
            out[line[len("branch refs/heads/") :]] = cur
    return out


def resolve(repo_path, ref):
    p = git(repo_path, "rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False)
    return p.stdout.strip() if p.returncode == 0 else None


def tracked(repo_path, commit, paths):
    """(files, dirs) the commit tracks under paths."""
    if not paths:
        return set(), set()
    p = git(repo_path, "ls-tree", "-r", "--name-only", commit, "--", *paths)
    files = set(p.stdout.splitlines())
    dirs = set()
    for f in files:
        parts = f.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:i]))
    return files, dirs


def expand(main, patterns):
    """Relative paths in main that the patterns name, in order, once each."""
    out = []
    for pat in patterns:
        pat = pat.strip("/")
        if glob.has_magic(pat):
            hits = sorted(glob.glob(os.path.join(glob.escape(main), pat), include_hidden=True))
            rels = [os.path.relpath(h, main).replace(os.sep, "/") for h in hits]
        else:
            rels = [pat] if os.path.lexists(os.path.join(main, pat)) else []
        out += [r for r in rels if r not in out]
    return out


def untracked_links(main):
    """The main checkout's top-level symlinks that git does not track."""
    names = [n for n in sorted(os.listdir(main)) if os.path.islink(os.path.join(main, n))]
    if not names:
        return []
    known = set(git(main, "ls-files", "--", *names).stdout.splitlines())
    return [n for n in names if n not in known]


class Action:
    def __init__(self, kind, src, dst):
        self.kind, self.src, self.dst = kind, src, dst


def entries(main, rel, kind, files, dirs, out):
    """Actions that bring main/rel into the worktree: the whole entry when
    the branch tracks nothing at rel, its children when rel is a tracked
    folder, nothing for a tracked file."""
    src = os.path.join(main, rel)
    if rel in files:
        return
    if rel in dirs and os.path.isdir(src) and not os.path.islink(src):
        for n in sorted(os.listdir(src)):
            entries(main, rel + "/" + n, kind, files, dirs, out)
        return
    if rel in dirs:
        return
    out.append(Action(kind, src, rel))


class RepoPlan:
    def __init__(self, repo, dst, branch, base, base_why, commit, reuse):
        # branch None: a detached worktree at commit (--detach).
        self.repo, self.dst, self.branch = repo, dst, branch
        self.base, self.base_why, self.commit, self.reuse = base, base_why, commit, reuse
        self.actions, self.skipped, self.notes = [], [], []

    def command(self):
        c = ["git", "-C", self.repo.path, "worktree", "add"]
        if self.branch is None:
            return c + ["--detach", self.dst, self.commit]
        if self.reuse:
            return c + [self.dst, self.branch]
        return c + ["-b", self.branch, self.dst, self.base]


def nest(actions):
    """(actions, skipped [(action, the action that holds it)]): an entry
    inside another's whole link or clone is already there, and writing it
    would go through the link into the main checkout. Checked in target
    order, so an outer entry is seen before its inner ones whatever the
    rule order; the plan keeps the rule order."""
    outers, skipped, drop = [], [], set()
    for i in sorted(range(len(actions)), key=lambda i: (actions[i].dst, i)):
        act = actions[i]
        outer = next(
            (k for k in outers if act.dst == k.dst or act.dst.startswith(k.dst + "/")), None
        )
        if outer:
            skipped.append((act, outer))
            drop.add(i)
        else:
            outers.append(act)
    return [a for i, a in enumerate(actions) if i not in drop], skipped


def size_of(path):
    if os.path.islink(path) or not os.path.isdir(path):
        try:
            return os.lstat(path).st_size
        except OSError:
            return 0
    n = 0
    for d, _dirs, fs in os.walk(path):
        for f in fs:
            try:
                n += os.lstat(os.path.join(d, f)).st_size
            except OSError:
                pass
    return n


def can_clone(src, dst_dir):
    from .package import lib as plib_mod

    return plib_mod._clonefile() is not None and resources.volume(src) == resources.volume(dst_dir)


def pick(values, repo_name, names):
    """(per-repo value, bare value) from --base/--branch arguments."""
    per, bare = {}, None
    for v in values:
        left, eq, right = v.partition("=")
        if eq and left in names:
            per[left] = right
        elif eq:
            raise Refusal("%s: no repo %s in the workspace" % (v, left), "unknown-repo")
        else:
            bare = v
    return per.get(repo_name), bare


def branch_ok(repo_path, branch):
    """git's own rule for a branch name (no .., no .lock, no trailing .)."""
    if not branch or branch.startswith("-"):
        return False
    p = git(repo_path, "check-ref-format", "--branch", branch, check=False)
    return p.returncode == 0 and p.stdout.strip() == branch


def under(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def plan(ws, a):
    """(plans, refusals [(code, text)]); writes nothing."""
    refusals = []
    name = a.name
    if not NAME_RE.match(name) or name in (".", ".."):
        raise Refusal("%r: a set's name is [A-Za-z0-9_.-]+, not . or .." % name, "bad-name")
    unknown = [r for r in a.repos if r not in ws.repos]
    if unknown:
        raise Refusal(
            "no repo %s in %s; the repos: %s" % (", ".join(unknown), ws.root, ", ".join(ws.repos)),
            "unknown-repo",
        )
    for v in a.base + a.branch:
        pick([v], None, ws.repos)
    if a.detach and a.branch:
        raise Refusal(
            "--detach makes no branch; drop --branch %s" % " --branch ".join(a.branch),
            "detach-branch",
        )
    rnames = list(dict.fromkeys(a.repos))
    # Every branch name, per repo, before anything else: a bad one would
    # otherwise fail in `git worktree add` after the first repo is made.
    branches, bad = {}, []
    for rname in [] if a.detach else rnames:
        per, bare = pick(a.branch, rname, ws.repos)
        branches[rname] = per or bare or name
        if not branch_ok(ws.repos[rname].path, branches[rname]):
            bad.append("%s: %r" % (rname, branches[rname]))
    if bad:
        raise Refusal(
            "not a valid branch name (git check-ref-format --branch): %s" % ", ".join(bad),
            "bad-name",
        )
    set_dir = os.path.join(ws.wt_dir, name)
    if os.path.lexists(set_dir) and not a.add:
        refusals.append(("wt-exists", "%s exists (--add adds repos to a set)" % set_dir))
    plans, copy_bytes = [], 0
    for rname in rnames:
        repo = ws.repos[rname]
        dst = os.path.join(set_dir, *rname.split("/"))
        if os.path.lexists(dst):
            refusals.append(("wt-exists", "%s exists" % dst))
        # A worktree inside a main checkout (a [wt] dir there, or a
        # symlinked wt/NAME) would show in its status and its clean.
        for other in ws.repos.values():
            if under(dst, other.path):
                refusals.append(
                    (
                        "wt-in-repo",
                        "%s: %s is inside the main checkout %s"
                        % (rname, os.path.realpath(dst), other.path),
                    )
                )
                break
        branch = branches.get(rname)
        held = worktrees(repo.path)
        if branch is not None and branch in held:
            refusals.append(
                (
                    "branch-in-use",
                    "%s: branch %s is checked out in %s" % (rname, branch, held[branch]),
                )
            )
        reuse = resolve(repo.path, "refs/heads/" + branch) if branch is not None else None
        per, bare = pick(a.base, rname, ws.repos)
        conf, conf_why = ws.configured_base(repo)
        if per:
            base, why = per, "--base %s=%s" % (rname, per)
            if conf and conf != per:
                why += ", overriding %s %s" % (conf_why, conf)
        elif bare and conf and conf != bare:
            refusals.append(
                (
                    "base-conflict",
                    "%s: a bare --base %s would override %s %s; pass --base %s=%s to mean it"
                    % (rname, bare, conf_why, conf, rname, bare),
                )
            )
            continue
        elif bare:
            base, why = bare, "--base %s" % bare
        else:
            base, why = ws.base_of(repo)
        if reuse and (per or bare):
            refusals.append(
                (
                    "base-unused",
                    "%s: branch %s exists, so it would not start from --base %s; "
                    "drop --base or pick a new --branch" % (rname, branch, base),
                )
            )
            continue
        commit = reuse
        if not reuse:
            if base is None:
                refusals.append(("no-base", "%s: no base (%s); pass --base" % (rname, why)))
                continue
            commit = resolve(repo.path, base)
            if not commit:
                refusals.append(
                    ("no-base", "%s: base %s (%s) is not a commit" % (rname, base, why))
                )
                continue
        p = RepoPlan(repo, dst, branch, base, why, commit, bool(reuse))
        links, clones = repo.rules()
        link_rels = expand(repo.path, links)
        link_rels += [n for n in untracked_links(repo.path) if n not in link_rels]
        clone_rels = [r for r in expand(repo.path, clones) if r not in link_rels]
        files, dirs = tracked(repo.path, commit, link_rels + clone_rels)
        for rel in link_rels:
            entries(repo.path, rel, "link", files, dirs, p.actions)
        for rel in clone_rels:
            entries(repo.path, rel, "clone", files, dirs, p.actions)
        p.actions, p.skipped = nest(p.actions)
        if repo.game and "bench" in repo.manifest() and "bench-logs" not in link_rels:
            p.notes.append(
                "WARNING: %s: no bench-logs in the main checkout; runs from this worktree "
                "would land in its own bench-logs/" % rname
            )
        if repo.game and ("bench-logs" in files or "bench-logs" in dirs):
            p.notes.append(
                "WARNING: %s: the base tracks bench-logs, so the worktree keeps the "
                "branch's and not the main checkout's store" % rname
            )
        clone_ok = can_clone(repo.path, ws.wt_dir)
        for act in p.actions:
            if act.kind == "clone":
                act.clonefile = clone_ok
                act.bytes = 0 if clone_ok else size_of(act.src)
                copy_bytes += act.bytes
        plans.append(p)
    try:
        disk.check(disk.HEAVY, ws.wt_dir, a.low_disk_ok, start=ws.cfg_path or ws.root)
        if copy_bytes:
            check_copy(ws, copy_bytes, a.low_disk_ok)
    except Refusal as e:
        refusals.append((e.code, str(e)))
    return plans, refusals


def check_copy(ws, n, low_ok):
    """The floor after the copies that cannot be clones."""
    gb = resources.gb
    fl = disk.floors(ws.cfg_path)
    free = disk.free_bytes(ws.wt_dir)
    if not fl or not fl[disk.HEAVY] or free is None or free - n >= fl[disk.HEAVY]:
        return
    msg = "disk: the clones are plain copies here (%s), leaving %s free, under the floor of %s" % (
        gb(n),
        gb(free - n),
        gb(fl[disk.HEAVY]),
    )
    if low_ok:
        host.say("WARNING: %s; going on (%s)" % (msg, disk.FLAG))
        return
    raise Refusal(msg, disk.CODE)


def show(ws, name, plans, dry):
    say = host.say
    say(
        "%swt new: set %s (workspace %s)"
        % ("dry run: " if dry else "", os.path.join(ws.wt_dir, name), ws.root)
    )
    for p in plans:
        if p.branch is None:
            say("%s: detached at %s (%s, %s)" % (p.repo.name, p.base, p.base_why, p.commit[:10]))
        elif p.reuse:
            say(
                "%s: existing branch %s at %s (the base is not used)"
                % (p.repo.name, p.branch, p.commit[:10])
            )
        else:
            say(
                "%s: new branch %s off %s (%s, %s)"
                % (p.repo.name, p.branch, p.base, p.base_why, p.commit[:10])
            )
        say("  " + " ".join(shlex.quote(c) for c in p.command()))
        for act in p.actions:
            dst = os.path.join(p.dst, *act.dst.split("/"))
            if act.kind == "link":
                say("  link  %s -> %s" % (dst, os.path.realpath(act.src)))
            else:
                how = "clonefile" if act.clonefile else "copy, %s" % resources.gb(act.bytes)
                say("  clone %s <- %s (%s)" % (dst, act.src, how))
        for act, outer in p.skipped:
            say(
                "  WARNING: skip %s %s: inside the %s of %s"
                % (act.kind, act.dst, outer.kind, outer.dst)
            )
        for note in p.notes:
            say("  " + note)


def clone(src, dst):
    from .package import lib as plib_mod

    f = plib_mod._clonefile()
    if os.path.islink(src):
        # Its target may be relative to the main checkout's folder.
        os.symlink(os.path.realpath(src), dst)
        return
    # clonefile(2) takes a whole folder at once on APFS.
    if f is not None and f(os.fsencode(src), os.fsencode(dst), 0) == 0:
        return
    if os.path.isdir(src):
        shutil.copytree(
            src, dst, symlinks=True, copy_function=lambda s, d: plib_mod.copy_file(s, d, f)
        )
    else:
        plib_mod.copy_file(src, dst, f)


def mkdirs(path):
    """os.makedirs, returning the folders it made, outermost first."""
    new, d = [], path
    while not os.path.lexists(d):
        new.append(d)
        d = os.path.dirname(d)
    os.makedirs(path, exist_ok=True)
    return new[::-1]


def apply(plans):
    made, dirs = [], []
    try:
        for p in plans:
            dirs += mkdirs(os.path.dirname(p.dst))
            dirs.append(p.dst)
            r = subprocess.run(
                p.command(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
            )
            if r.returncode:
                raise CliError("%s: %s" % (" ".join(p.command()), r.stdout.strip()))
            made.append(p)
            for act in p.actions:
                dst = os.path.join(p.dst, *act.dst.split("/"))
                if os.path.lexists(dst):
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if act.kind == "link":
                    os.symlink(os.path.realpath(act.src), dst)
                else:
                    clone(act.src, dst)
            warn_unignored(p)
    except (CliError, OSError, shutil.Error) as e:
        lines = ["wt new: stopped: %s" % e]
        if made:
            lines.append("made so far (no worktree was removed); to take them away:")
            lines += ["  " + remove_line(p) for p in made]
        # No empty wt/NAME left behind: only folders this run made, and only
        # while empty (a kept worktree keeps its parents).
        left, kept = [], {p.dst for p in made}
        for d in reversed(dirs):
            if d in kept:
                continue
            try:
                os.rmdir(d)
            except FileNotFoundError:
                pass
            except OSError:
                left.append(d)
        if left:
            lines.append("folders this run made that are not empty: %s" % ", ".join(left))
        raise CliError("\n".join(lines)) from None


def warn_unignored(p):
    """A link git does not ignore would go in with `git add -A`: an ignore
    rule with a trailing slash (game_files/) matches the main checkout's
    folder but not the worktree's link to it."""
    links = [a.dst for a in p.actions if a.kind == "link"]
    if not links:
        return
    r = git(p.dst, "check-ignore", "--", *links, check=False)
    ignored = set(r.stdout.splitlines())
    for rel in links:
        if rel not in ignored:
            host.say(
                "WARNING: %s: git does not ignore the link %s (no rule matches it, or one "
                "with a trailing / that matches only folders); `git add -A` would commit it"
                % (p.repo.name, rel)
            )


def remove_line(p):
    return "git -C %s worktree remove --force %s" % (shlex.quote(p.repo.path), shlex.quote(p.dst))


def cmd_new(ws, a):
    plans, refusals = plan(ws, a)
    if a.dry_run or not refusals:
        show(ws, a.name, plans, a.dry_run)
    if refusals:
        for _code, text in refusals:
            print("wt new: %s" % text, file=sys.stderr)
        raise Refusal("%d check(s) refused; nothing was written" % len(refusals), refusals[0][0])
    if a.dry_run:
        return 0
    apply(plans)
    host.say(
        "done. After the merge: %s; then `benchdb plan %s` and `benchdb clean PLAN_ID`"
        % (
            "; ".join(remove_line(p) for p in plans),
            shlex.quote(os.path.relpath(os.path.join(ws.wt_dir, a.name), ws.root)),
        )
    )
    return 0


def cmd_repos(ws, _a):
    host.say("workspace %s, wt root %s" % (ws.root, ws.wt_dir))
    for repo in ws.repos.values():
        base, why = ws.base_of(repo)
        links, clones = repo.rules()
        host.say("%s  %s" % (repo.name, repo.path))
        host.say("  base   %s (%s)" % (base or "-", why))
        host.say("  link   %s" % (" ".join(links + ["<untracked top-level symlinks>"])))
        host.say("  clone  %s" % (" ".join(clones) or "-"))
    return 0


def make_parser(prog):
    ap = argparse.ArgumentParser(prog="%s wt" % prog, description="agent worktree sets")
    sub = ap.add_subparsers(dest="verb", metavar="verb")
    sub.required = True
    n = sub.add_parser(
        "new",
        description="make wt/NAME/<repo> for each REPO, on its own branch or detached (--detach)",
    )
    n.add_argument("name", metavar="NAME")
    n.add_argument(
        "repos", metavar="REPO", nargs="+", help="a repo's path from the workspace (xbr wt repos)"
    )
    n.add_argument(
        "--base",
        action="append",
        default=[],
        metavar="[REPO=]BRANCH",
        help="the branch or commit a new branch starts from",
    )
    n.add_argument(
        "--branch",
        action="append",
        default=[],
        metavar="[REPO=]BRANCH",
        help="the branch name (default NAME)",
    )
    n.add_argument(
        "--detach",
        action="store_true",
        help="no branch: each worktree detached at its base (read-only bench and golden runs)",
    )
    n.add_argument("--add", action="store_true", help="add repos to an existing set")
    n.add_argument("--dry-run", action="store_true", help="check and print the plan; write nothing")
    n.add_argument("--workspace", metavar="DIR")
    disk.add_flag(n)
    r = sub.add_parser("repos", description="the workspace's repos, their bases and rules")
    r.add_argument("--workspace", metavar="DIR")
    return ap


def main(argv, start, prog="xbr"):
    a = make_parser(prog).parse_args(argv)
    try:
        ws = find_workspace(a.workspace, start)
        return (cmd_new if a.verb == "new" else cmd_repos)(ws, a)
    except CliError as e:
        print("%s wt: %s" % (prog, e), file=sys.stderr)
        if isinstance(e, Refusal):
            print("%s wt: refused: %s" % (prog, e.code), file=sys.stderr)
        return 1
