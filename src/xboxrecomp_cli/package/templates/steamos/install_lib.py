#!/usr/bin/env python3
"""@NAME@ installer for a SteamOS PC: a Steam Deck, or a gaming distribution
that ships umu-run (the steamos bundle).

Run through install.sh from the bundle directory:

  ./install.sh [install] [--root DIR] [--keep N] [--steam] [--import-saves DIR]
               [--fetch-umu] [--umu-dir DIR] [--no-proton]
  ./install.sh patch [the same options] [--yes]   (a patch folder: has patch.json)
  ./install.sh rollback [VERSION] | status | list | uninstall   [--root DIR]

A patch holds only what changed since the version it is for, which must be
the current one; install on a patch folder runs patch.

Layout under the root (default @DEFAULT_ROOT@):

  @APP@                 stable launcher (the Steam shortcut's target)
  current -> versions/<v>
  versions/<v>/          program files, hard-linked against the previous version
  game_files/            the dump, synced from the bundle on every install
  state/                 history, layout, umu-run (the umu-run install found),
                         runtime-update, launch.lock (held while the game runs)
  prefix/                Wine prefix, made by the first launch; disposable
  hdd/ config/ logs/     yours: saves, settings, logs

hdd/, config/ and logs/ are never written by any command here: install
only creates an absent config/, and --import-saves copies into an absent or
empty hdd/. Standard library only; Python 3.9 is enough.

The game runs under Proton through umu-run (umu-launcher). Some gaming
distributions ship it; a stock Steam Deck does not, so install finds it on PATH, in
~/.local/bin or in the copy it fetched itself, and otherwise offers to
download the one release the CLI pins, checked against its sha256.

The Proton it runs on is pinned the same way: install puts the one GE-Proton
release the CLI pins into ~/.local/share/Steam/compatibilitytools.d (once,
sha256 checked) and the launcher uses it, so no launch downloads a Proton.

The linux bundle (the native build, no Proton) carries this same installer
with RUNTIME native: the same layout, patches, rollback and --steam, with
no umu-run, Proton or prefix/. Its default root is not the Proton one, so
both installs live side by side, and it adds:

  ./install.sh [install] --migrate [--from DIR]   (or: ./install.sh migrate)
      copies saves (hdd/), settings (config/) and texture packs (textures/)
      from the Proton install of the same game, and turns its launch
      options and config/launch.env into native ones; the Proton install
      is only read
  ./install.sh take-over-shortcut [--from DIR]
      points the Proton install's Steam shortcut at this install (Steam
      closed; shortcuts.vdf is backed up first)
"""

import argparse
import ctypes
import datetime
import errno
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import struct
import subprocess
import sys

try:
    import fcntl
except ImportError:  # the tests import this on any host; the Deck has it
    fcntl = None

PRODUCT = "@PRODUCT@"
NAME = "@NAME@"
APP = "@APP@"
EXE = "@EXE@"
# manifest.json "sources" names the game's tree by its pipeline name.
SOURCE = "@SOURCE_NAME@"
LAYOUT = 1
DEFAULT_ROOT = "@DEFAULT_ROOT@"
ROOT_ENV = "@ROOT_ENV@"
DEFAULT_KEEP = 3
USER_DIRS = ("hdd", "config", "logs")
# "proton" (the steamos bundle) or "native" (the linux bundle).
RUNTIME = "@RUNTIME@"
NATIVE = RUNTIME == "native"
# The native installer's source for --migrate: the steamos install's
# default root and its variable.
PROTON_ROOT = "@PROTON_ROOT@"
PROTON_ROOT_ENV = "@PROTON_ROOT_ENV@"
# What a root holds that no command removes: the user's folders, and
# textures/, where a player puts texture packs.
KEPT_DIRS = USER_DIRS + ("textures",)
NOTICE = (
    "PRIVATE: this install holds your own copy of %s and code generated "
    "from it. It is for your own machines only: never share, upload or publish it." % NAME
)

STABLE_LAUNCHER = (
    """#!/bin/sh
# %s: the Steam shortcut's target. Runs the current version's launcher.
# Written by install.sh; a real file (not a link) so that Steam, which
# resolves links when it adds a shortcut, keeps pointing here.
exec "$(dirname "$(readlink -f "$0")")/current/launch.sh" "$@"
"""
    % NAME
)


class InstallError(Exception):
    pass


def say(msg=""):
    print(msg, flush=True)


def sha256_file(path, bufsize=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(bufsize)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── bundle ───────────────────────────────────────────────────────────────


def read_sums(path):
    sums = {}
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.rstrip("\n")
            if not line:
                continue
            m = re.match(r"^([0-9a-f]{64})  (.+)$", line)
            if not m:
                raise InstallError("%s:%d: not a sha256sum line" % (path, n))
            sums[m.group(2)] = m.group(1)
    return sums


def seed_config(src_dir, root):
    """The options chosen in the build wizard (package --seed-config, the
    bundle's config.seed.toml) become config/config.toml only when there
    is none yet: the player's own file is never replaced, so a later
    install leaves it. An earlier version's config/enhance.toml is the
    player's file too: the game renames it to config.toml only while
    config.toml is missing, so a seed there would hide it."""
    seed = os.path.join(src_dir, "config.seed.toml")
    dst = root.p("config", "config.toml")
    if os.path.isfile(seed) and not os.path.exists(dst):
        old = root.p("config", "enhance.toml")
        if os.path.exists(old):
            say("config: kept your existing settings (%s)" % old)
            return
        shutil.copyfile(seed, dst)
        say("config: your options -> %s" % dst)


class Bundle:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        mp = os.path.join(self.path, "manifest.json")
        if not os.path.isfile(mp):
            raise InstallError("%s is not a %s bundle (no manifest.json)" % (self.path, APP))
        with open(mp, encoding="utf-8") as f:
            self.manifest = json.load(f)
        if self.manifest.get("product") != PRODUCT:
            raise InstallError("%s: manifest names another product" % mp)
        self.version = self.manifest["version"]
        self.sums = read_sums(os.path.join(self.path, "SHA256SUMS"))

    def verify(self):
        """sha256 of every payload file against SHA256SUMS."""
        for rel, want in sorted(self.sums.items()):
            p = os.path.join(self.path, rel)
            if not os.path.isfile(p):
                raise InstallError("bundle file missing: %s" % rel)
            if sha256_file(p) != want:
                raise InstallError("bundle file damaged (checksum mismatch): %s" % rel)

    def program_files(self):
        """What goes in versions/<v>/, as relative POSIX paths: the
        top-level files (the program, launch.sh, defaults, docs, the
        installer itself) and every subdirectory but game_files/, which is
        installed once at the root (enhance/hud.pack when the bundle was
        packaged with --hud-pack; config.default.toml names it relative to
        the program). In a subdirectory only what SHA256SUMS lists is
        taken: what else lands in an unpacked bundle (a __pycache__/, a
        file manager's notes) is not the program. No symlink is followed:
        the tar has none, so one was put there."""
        out = []
        for dirpath, dirnames, filenames in os.walk(self.path):
            rel_dir = os.path.relpath(dirpath, self.path)
            top = rel_dir == "."
            dirnames[:] = sorted(
                n for n in dirnames if n != "__pycache__" and not (top and n == "game_files")
            )
            for n in dirnames:
                if os.path.islink(os.path.join(dirpath, n)):
                    raise InstallError("symlink in the bundle: %s" % self.rel(dirpath, n))
            for n in filenames:
                p = os.path.join(dirpath, n)
                rel = n if top else self.rel(dirpath, n)
                if n == ".DS_Store" or not (top or rel in self.sums):
                    continue
                if os.path.islink(p):
                    raise InstallError("symlink in the bundle: %s" % rel)
                if os.path.isfile(p):
                    out.append(rel)
        # A listed file the walk did not reach (under a symlinked or
        # skipped directory) would pass verify() and never be installed.
        have = set(out)
        missed = sorted(
            r
            for r in self.sums
            if not r.startswith("game_files/")
            and r not in have
            and os.path.basename(r) != ".DS_Store"
        )
        if missed:
            raise InstallError("bundle file missing: %s" % missed[0])
        return sorted(out)

    def rel(self, dirpath, name):
        return os.path.relpath(os.path.join(dirpath, name), self.path).replace(os.sep, "/")

    def game_files(self):
        base = os.path.join(self.path, "game_files")
        out = []
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames.sort()
            for f in sorted(filenames):
                if f == ".DS_Store":
                    continue
                out.append(os.path.relpath(os.path.join(dirpath, f), base))
        return out

    def size(self, names, under=""):
        return sum(os.path.getsize(os.path.join(self.path, under, n)) for n in names)


# ── install root ─────────────────────────────────────────────────────────


class Root:
    def __init__(self, path):
        self.path = os.path.abspath(os.path.expanduser(path))

    def p(self, *parts):
        return os.path.join(self.path, *parts)

    def current(self):
        try:
            return os.path.basename(os.readlink(self.p("current")))
        except OSError:
            return None

    def history(self):
        try:
            with open(self.p("state", "history"), encoding="utf-8") as f:
                lines = [line.split() for line in f if line.strip()]
        except OSError:
            return []
        # "<utc> <what> <old> -> <new>"
        return [
            {"time": parts[0], "what": parts[1], "old": parts[2], "new": parts[4]}
            for parts in lines
            if len(parts) == 5 and parts[3] == "->"
        ]

    def previous(self):
        cur = self.current()
        for h in reversed(self.history()):
            if h["new"] == cur and h["old"] not in ("-", cur):
                return h["old"]
        return None

    def versions(self):
        """Installed versions of this product, oldest first by last switch
        time (then by name, which starts with the build date)."""
        vdir = self.p("versions")
        if not os.path.isdir(vdir):
            return []
        mine = [v for v in os.listdir(vdir) if is_product_dir(os.path.join(vdir, v))]
        last = {}
        for i, h in enumerate(self.history()):
            last[h["new"]] = i
        return sorted(mine, key=lambda v: (last.get(v, -1), v))

    def manifest(self, version):
        with open(self.p("versions", version, "manifest.json"), encoding="utf-8") as f:
            return json.load(f)


def is_product_dir(d):
    if d.endswith((".partial", ".old")) or not os.path.isdir(d):
        return False
    try:
        with open(os.path.join(d, "manifest.json"), encoding="utf-8") as f:
            return json.load(f).get("product") == PRODUCT
    except (OSError, ValueError):
        return False


# ── checks ───────────────────────────────────────────────────────────────


def bench_dir():
    """The dev/bench tree on this host: BENCH_DIR from the environment, else
    ~/xbox-recomp. A player's machine has neither; the markers in
    check_not_dev_tree find any other checkout. Nothing of a maintainer's
    own configuration (bench.env) is read here."""
    d = os.environ.get("BENCH_DIR")
    return os.path.realpath(os.path.expanduser(d or "~/xbox-recomp"))


def check_not_dev_tree(root, bench=None):
    real = os.path.realpath(root)
    bench = bench or bench_dir()
    if real == bench or real.startswith(bench.rstrip("/") + "/"):
        raise InstallError("refusing %s: it is inside the dev/bench tree %s" % (root, bench))
    for marker in (".git", "@SOURCE_NAME@", "xboxrecomp"):
        if os.path.exists(os.path.join(real, marker)):
            raise InstallError("refusing %s: it holds %s/ (a source checkout?)" % (root, marker))
    d = os.path.dirname(real)
    while d and d != "/":
        if os.path.exists(os.path.join(d, ".git")):
            raise InstallError("refusing %s: it is inside the git checkout %s" % (root, d))
        d = os.path.dirname(d)


def check_host():
    if platform.system() != "Linux" or platform.machine() not in ("x86_64", "AMD64"):
        raise InstallError(
            "this bundle is for a Linux x86-64 PC (this is %s %s)"
            % (platform.system(), platform.machine())
        )


# ── umu-run ──────────────────────────────────────────────────────────────

# The one umu-launcher release --fetch-umu downloads: the CLI's pin (pins.py),
# written in when the bundle is packaged. Nothing else is ever fetched.
UMU_VERSION = "@UMU_VERSION@"
UMU_URL = "@UMU_URL@"
UMU_SHA256 = "@UMU_SHA256@"
UMU_MEMBER = "umu/umu-run"


def data_home():
    return os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")


def default_umu_dir():
    """Where --fetch-umu puts its copy: one per user, shared by every game
    this CLI packages, outside any install root (uninstall keeps it)."""
    return os.path.join(data_home(), "xboxrecomp", "umu")


def is_exe(p):
    return bool(p) and os.path.isfile(p) and os.access(p, os.X_OK)


def find_umu(umu_dir=None):
    """(path, where) of the umu-run to use, or (None, None). The launcher
    searches the same places, since Game Mode's PATH lacks ~/.local/bin."""
    p = shutil.which("umu-run")
    if p:
        return os.path.abspath(p), "PATH"
    p = os.path.expanduser("~/.local/bin/umu-run")
    if is_exe(p):
        return p, "~/.local/bin"
    for d in (umu_dir, default_umu_dir()):
        if d and is_exe(os.path.join(d, "umu-run")):
            return os.path.join(os.path.abspath(d), "umu-run"), "fetched copy"
    return None, None


def download(url, dst):
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "%s-install" % PRODUCT})
    with urllib.request.urlopen(req, timeout=60) as r, open(dst, "wb") as f:
        shutil.copyfileobj(r, f)


def fetch_umu(umu_dir, fetch=None):
    """The pinned umu-launcher zipapp into <umu_dir>/umu-launcher-<v>/,
    checked against its sha256 before anything is unpacked, then
    <umu_dir>/umu-run linked to it. Returns the umu-run path."""
    if "@" in UMU_URL or not re.match(r"^[0-9a-f]{64}$", UMU_SHA256):
        raise InstallError("this bundle carries no umu-launcher pin; install umu-launcher yourself")
    fetch = fetch or download
    umu_dir = os.path.abspath(os.path.expanduser(umu_dir))
    vdir = os.path.join(umu_dir, "umu-launcher-%s" % UMU_VERSION)
    exe = os.path.join(vdir, "umu-run")
    link = os.path.join(umu_dir, "umu-run")
    if not is_exe(exe):
        os.makedirs(umu_dir, exist_ok=True)
        tar = os.path.join(umu_dir, ".umu-launcher-%s.tar.part" % UMU_VERSION)
        say("umu: downloading umu-launcher %s ..." % UMU_VERSION)
        try:
            try:
                fetch(UMU_URL, tar)
            except Exception as e:
                raise InstallError("umu: download failed: %s (%s)" % (e, UMU_URL)) from e
            got = sha256_file(tar)
            if got != UMU_SHA256:
                raise InstallError(
                    "umu: the download's sha256 is %s, not the pinned %s; nothing installed"
                    % (got, UMU_SHA256)
                )
            import tarfile

            # Only the one program file is taken (the tar also holds a
            # link to it): no path from the archive is ever written.
            with tarfile.open(tar) as t:
                try:
                    m = t.getmember(UMU_MEMBER)
                except KeyError:
                    raise InstallError("umu: %s is not in the release tar" % UMU_MEMBER) from None
                if not m.isfile():
                    raise InstallError("umu: %s in the release tar is not a file" % UMU_MEMBER)
                os.makedirs(vdir, exist_ok=True)
                src = t.extractfile(m)
                with open(exe + ".tmp-install", "wb") as f:
                    shutil.copyfileobj(src, f)
            os.chmod(exe + ".tmp-install", 0o755)
            os.replace(exe + ".tmp-install", exe)
        finally:
            if os.path.exists(tar):
                os.remove(tar)
    if os.path.realpath(link) != os.path.realpath(exe):
        tmp = link + ".new"
        if os.path.lexists(tmp):
            os.remove(tmp)
        os.symlink(os.path.relpath(exe, umu_dir), tmp)
        os.replace(tmp, link)
    say("umu: %s (umu-launcher %s, sha256 checked)" % (link, UMU_VERSION))
    return link


def ask_yes(question):
    if not sys.stdin.isatty():
        return False
    try:
        return input(question + " [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def ensure_umu(want_fetch, umu_dir, fetch=None, ask=None):
    """The umu-run this install uses: found, or fetched when asked
    (--fetch-umu, or yes at the prompt)."""
    target = umu_dir or default_umu_dir()
    if want_fetch:
        return fetch_umu(target, fetch)
    p, where = find_umu(umu_dir)
    if p:
        say("umu: %s (%s)" % (p, where))
        return p
    say(
        "umu: umu-run is not installed. It runs the game under Proton; some gaming "
        "distributions ship it, a stock Steam Deck does not."
    )
    if (ask or ask_yes)(
        "Download umu-launcher %s (the pinned release, sha256 checked) into %s?"
        % (UMU_VERSION, target)
    ):
        return fetch_umu(target, fetch)
    raise InstallError(
        "umu-run is not installed; run './install.sh --fetch-umu' to download the "
        "pinned umu-launcher %s into %s, or install umu-launcher yourself" % (UMU_VERSION, target)
    )


def record_umu(root, path):
    """state/umu-run: the launcher's last place to look (a --umu-dir)."""
    p = root.p("state", "umu-run")
    with open(p + ".tmp-install", "w", encoding="utf-8") as f:
        f.write(path + "\n")
    os.replace(p + ".tmp-install", p)


def free_bytes(path):
    while not os.path.exists(path):
        path = os.path.dirname(path)
    return shutil.disk_usage(path).free


# ── Proton ───────────────────────────────────────────────────────────────

# The one GE-Proton release the game runs on: the CLI's pin, written in when
# the bundle is packaged. The launcher points PROTONPATH at it, so umu-run
# never fetches the newest release at launch; it is downloaded here, once.
PROTON_VERSION = "@PROTON_VERSION@"
PROTON_DIR = "@PROTON_DIR@"
PROTON_URL = "@PROTON_URL@"
PROTON_SHA256 = "@PROTON_SHA256@"


def compat_dir():
    """Where umu-run and Steam look for a Proton by name."""
    return os.path.join(data_home(), "Steam", "compatibilitytools.d")


def proton_installed(compat=None):
    return os.path.isfile(os.path.join(compat or compat_dir(), PROTON_DIR, "proton"))


def check_members(members, top):
    """Every member of the Proton tarball inside top/, and nothing that
    writes outside it once unpacked: no absolute or .. names, links that
    stay in the tree, no devices. The tarball is sha256-checked before
    this, so a refusal means a pin that names the wrong file."""
    root = os.path.join(os.sep, "x")
    tree = os.path.join(root, top)

    def inside(p):
        p = os.path.normpath(p)
        return p == tree or p.startswith(tree + os.sep)

    for m in members:
        if m.name.startswith("/") or ".." in m.name.split("/"):
            raise InstallError("proton: unsafe name in the release tar: %s" % m.name)
        p = os.path.join(root, m.name)
        if not inside(p):
            raise InstallError("proton: %s is not under %s/" % (m.name, top))
        if m.issym():
            if m.linkname.startswith("/") or not inside(
                os.path.join(os.path.dirname(p), m.linkname)
            ):
                raise InstallError("proton: link %s leaves the tree" % m.name)
        elif m.islnk():
            if not inside(os.path.join(root, m.linkname)):
                raise InstallError("proton: hard link %s leaves the tree" % m.name)
        elif not (m.isfile() or m.isdir()):
            raise InstallError("proton: %s is not a file, directory or link" % m.name)


def fetch_proton(compat, fetch=None):
    """The pinned GE-Proton tarball, checked against its sha256 before
    anything is unpacked, into <compat>/.<dir>.partial/, then renamed to
    <compat>/<dir> in one step. Nothing else in compat is touched: Steam
    and other games share it."""
    if "@" in PROTON_URL or not re.match(r"^[0-9a-f]{64}$", PROTON_SHA256):
        raise InstallError("this bundle carries no Proton pin")
    fetch = fetch or download
    os.makedirs(compat, exist_ok=True)
    final = os.path.join(compat, PROTON_DIR)
    tar = os.path.join(compat, ".%s.tar.gz.part" % PROTON_DIR)
    partial = os.path.join(compat, ".%s.partial" % PROTON_DIR)
    say("proton: downloading %s (about 560 MB, once) ..." % PROTON_VERSION)
    try:
        try:
            fetch(PROTON_URL, tar)
        except Exception as e:
            raise InstallError("proton: download failed: %s (%s)" % (e, PROTON_URL)) from e
        got = sha256_file(tar)
        if got != PROTON_SHA256:
            raise InstallError(
                "proton: the download's sha256 is %s, not the pinned %s; nothing installed"
                % (got, PROTON_SHA256)
            )
        import tarfile

        shutil.rmtree(partial, ignore_errors=True)
        os.makedirs(partial)
        with tarfile.open(tar) as t:
            members = t.getmembers()
            check_members(members, PROTON_DIR)
            if hasattr(tarfile, "data_filter"):
                t.extractall(partial, members, filter="data")
            else:
                t.extractall(partial, members)
        got_tree = os.path.join(partial, PROTON_DIR)
        if not os.path.isfile(os.path.join(got_tree, "proton")):
            raise InstallError("proton: the release tar has no %s/proton" % PROTON_DIR)
        if os.path.islink(final):
            os.remove(final)
        elif os.path.lexists(final):
            # A broken earlier copy (no proton file): replaced, never merged.
            shutil.rmtree(final)
        os.replace(got_tree, final)
    finally:
        if os.path.exists(tar):
            os.remove(tar)
        shutil.rmtree(partial, ignore_errors=True)
    say("proton: %s (%s, sha256 checked)" % (final, PROTON_VERSION))
    return final


def ensure_proton(compat=None, fetch=None):
    """The pinned Proton, fetched only when it is not there yet (umu-run,
    ProtonUp-Qt or an earlier install may have put it there)."""
    compat = compat or compat_dir()
    final = os.path.join(compat, PROTON_DIR)
    if proton_installed(compat):
        say("proton: %s (%s)" % (final, PROTON_VERSION))
        return final
    if free_bytes(compat) < 2 * 1024**3:
        raise InstallError(
            "not enough space at %s for %s: need 2 GB (or --no-proton)" % (compat, PROTON_VERSION)
        )
    return fetch_proton(compat, fetch)


def mark_runtime_update(root):
    """state/runtime-update: the next launch may update the Steam Linux
    Runtime; every other launch runs with UMU_RUNTIME_UPDATE=0."""
    with open(root.p("state", "runtime-update"), "w", encoding="utf-8") as f:
        f.write("%s\n" % utcnow())


def check_ours(root, installing):
    """Only a root this installer made is ever changed: install refuses an
    existing, non-empty directory without state/layout (it would sync
    game_files/ and prune there), rollback and uninstall refuse any root
    without it (uninstall deletes trees)."""
    marker = root.p("state", "layout")
    if os.path.isfile(marker):
        return
    # What uninstall leaves (the user-data folders alone) takes a fresh
    # install again: reinstalling after an uninstall must find the saves.
    if installing and (
        not os.path.isdir(root.path)
        or all(
            (n in KEPT_DIRS and os.path.isdir(root.p(n))) or unpacked_bundle(root, n)
            for n in os.listdir(root.path)
        )
    ):
        return
    raise InstallError(
        "%s is not a %s install root (no state/layout); refusing to %s it"
        % (root.path, APP, "install into" if installing else "change")
    )


def unpacked_bundle(root, name):
    """A linux bundle of this game a player unpacked into the root by hand
    (<App>-<version>-linux/, which runs where it is): the install goes in
    beside it and never changes it, so it stays runnable."""
    return (
        NATIVE
        and name.startswith(APP + "-")
        and name.endswith("-linux")
        and not os.path.islink(root.p(name))
        and is_product_dir(root.p(name))
    )


def unpacked_saves(root):
    """The hdd/ folders of linux bundles run unpacked (in root, or at
    $ROOT_ENV, where an unpacked launch.sh keeps its data) that are not
    this install's: the player may want those saves here."""
    if not NATIVE:
        return []
    dirs = [root.p(n) for n in sorted(os.listdir(root.path)) if unpacked_bundle(root, n)]
    env = os.environ.get(PROTON_ROOT_ENV)
    if env and not os.path.isfile(os.path.join(env, "state", "layout")):
        dirs.append(env)
    out = []
    for d in dirs:
        h = os.path.join(d, "hdd")
        if (
            os.path.isdir(h)
            and os.listdir(h)
            and os.path.realpath(h) != os.path.realpath(root.p("hdd"))
        ):
            out.append(h)
    return out


def check_target(root, manifest):
    """A root holds one target: a linux bundle never installs over the
    Proton install of the same game (or the other way round)."""
    cur = root.current()
    if not cur or not is_product_dir(root.p("versions", cur)):
        return
    have, want = root.manifest(cur).get("target"), manifest.get("target")
    if have != want:
        raise InstallError(
            "%s holds the %s install (%s); this bundle is %s: install it elsewhere "
            "(--root)" % (root.path, have, cur, want)
        )


def check_layout(root):
    try:
        with open(root.p("state", "layout"), encoding="utf-8") as f:
            have = int(f.read().strip() or 0)
    except OSError:
        return
    if have > LAYOUT:
        raise InstallError(
            "%s was installed by a newer installer (layout %d > %d); "
            "install a newer bundle" % (root.path, have, LAYOUT)
        )


# ── steps ────────────────────────────────────────────────────────────────


def same_file(a, b):
    try:
        return os.path.getsize(a) == os.path.getsize(b) and sha256_file(a) == sha256_file(b)
    except OSError:
        return False


def copy_atomic(src, dst):
    tmp = dst + ".tmp-install"
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


# The program files that run: the native build's exe too (an unpacker
# that drops modes would leave it unrunnable).
EXECUTABLES = ("launch.sh", "install.sh") + ((EXE,) if NATIVE else ())


# A test stands in here to stop the run at a named step, as a power loss or
# a kill would (the steps are in cmd_install and cmd_patch).
STEP_HOOK = None


def step(name):
    if STEP_HOOK is not None:
        STEP_HOOK(name)


def fsync_file(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def fsync_dir(path):
    """A rename or a new name reaches the disk only with its directory."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass  # a filesystem that cannot sync a directory (some FUSE mounts)
    finally:
        os.close(fd)


def fsync_tree(path):
    """Every file and directory under path, the deepest first."""
    for dirpath, _dirnames, filenames in os.walk(path, topdown=False):
        for f in filenames:
            p = os.path.join(dirpath, f)
            if not os.path.islink(p):
                fsync_file(p)
        fsync_dir(dirpath)


AT_FDCWD = -100
RENAME_EXCHANGE = 2


def exchange(a, b):
    """Swap two paths in one step, renameat2(RENAME_EXCHANGE) (Linux 3.15
    and later): neither name is ever missing. False where the call or the
    filesystem lacks it; the caller then renames twice."""
    if platform.system() != "Linux":
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        f = libc.renameat2
    except (OSError, AttributeError):
        return False
    f.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    if f(AT_FDCWD, os.fsencode(a), AT_FDCWD, os.fsencode(b), RENAME_EXCHANGE) == 0:
        return True
    e = ctypes.get_errno()
    if e in (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP):
        return False
    raise OSError(e, os.strerror(e), a)


def take_launch_lock(root):
    """state/launch.lock, which the launcher holds while the game runs:
    install and patch hold it for their whole run, so neither changes a
    running game's files and no launch starts mid-install. Returns the open
    file (the lock lasts as long as it is open), or None without flock."""
    if fcntl is None:
        return None
    os.makedirs(root.p("state"), exist_ok=True)
    f = open(root.p("state", "launch.lock"), "a", encoding="utf-8")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise InstallError(
            "the game is running (state/launch.lock is held); quit it first"
        ) from None
    return f


def repair(root):
    """An install stopped between the two renames of the reinstall path
    (no RENAME_EXCHANGE) left current naming a missing versions/<v> and the
    old tree at versions/<v>.old: it goes back first."""
    cur = root.current()
    if not cur:
        return
    final = root.p("versions", cur)
    old = final + ".old"
    if not os.path.lexists(final) and os.path.isdir(old):
        os.rename(old, final)
        fsync_dir(root.p("versions"))
        say("repaired: versions/%s (an install stopped mid-rename)" % cur)


def complete(final, bundle, name):
    """Whether an installed version has this program file at its size.
    A matching SHA256SUMS alone would take a version dir that lost a
    program file, or holds a truncated one, as installed; this repairs it."""
    p = os.path.join(final, name)
    return (
        os.path.isfile(p)
        and not os.path.islink(p)
        and os.path.getsize(p) == os.path.getsize(os.path.join(bundle.path, name))
    )


def install_program(bundle, root):
    """versions/<v>.partial/, hard-linked against the current version where
    a file is unchanged, verified, then renamed into place."""
    v = bundle.version
    final = root.p("versions", v)
    names = bundle.program_files()
    if (
        os.path.isdir(final)
        and same_file(os.path.join(final, "SHA256SUMS"), os.path.join(bundle.path, "SHA256SUMS"))
        and all(complete(final, bundle, n) for n in names)
    ):
        return False
    part = final + ".partial"
    shutil.rmtree(part, ignore_errors=True)
    os.makedirs(part)
    cur = root.current()
    prev_dir = root.p("versions", cur) if cur else None
    try:
        for name in names:
            src, dst = os.path.join(bundle.path, name), os.path.join(part, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            old = os.path.join(prev_dir, name) if prev_dir else None
            if old and not os.path.islink(old) and same_file(src, old):
                os.link(old, dst)
            else:
                shutil.copy2(src, dst)
        for name in names:
            want = bundle.sums.get(name)
            if want and sha256_file(os.path.join(part, name)) != want:
                raise InstallError("copy damaged (checksum mismatch): %s" % name)
        for exe in EXECUTABLES:
            p = os.path.join(part, exe)
            if os.path.exists(p):
                os.chmod(p, 0o755)
        fsync_tree(part)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    put_in_place(part, final, root)
    return True


def put_in_place(part, final, root):
    """versions/<v>.partial becomes versions/<v>. Reinstalling the current
    version swaps the two in one step where the kernel can, so current never
    names a missing tree; elsewhere the old tree is renamed aside first and
    repair() finishes a run stopped between the two renames."""
    vdir = root.p("versions")
    if os.path.lexists(final):
        step("reinstall-swap")
        if exchange(part, final):
            fsync_dir(vdir)
            shutil.rmtree(part, ignore_errors=True)
            return
        old = final + ".old"
        shutil.rmtree(old, ignore_errors=True)
        os.rename(final, old)
        fsync_dir(vdir)
        step("reinstall-between")
        os.rename(part, final)
        fsync_dir(vdir)
        shutil.rmtree(old, ignore_errors=True)
        return
    os.rename(part, final)
    fsync_dir(vdir)


def sync_game_files(bundle, root):
    """root/game_files = the bundle's, by checksum; extra files there are
    removed (this directory only). Returns (copied, removed)."""
    src = os.path.join(bundle.path, "game_files")
    dst = root.p("game_files")
    want = set(bundle.game_files())
    copied = removed = 0
    for rel in sorted(want):
        s, d = os.path.join(src, rel), os.path.join(dst, rel)
        if os.path.isfile(d) and not os.path.islink(d):
            if bundle.sums.get("game_files/" + rel.replace(os.sep, "/")) == sha256_file(d):
                continue
        os.makedirs(os.path.dirname(d), exist_ok=True)
        if os.path.isdir(d) and not os.path.islink(d):
            shutil.rmtree(d)
        copy_atomic(s, d)
        copied += 1
    for dirpath, _dirnames, filenames in os.walk(dst, topdown=False):
        for f in filenames:
            rel = os.path.relpath(os.path.join(dirpath, f), dst)
            if rel not in want:
                os.remove(os.path.join(dirpath, f))
                removed += 1
        if dirpath != dst and not os.listdir(dirpath):
            os.rmdir(dirpath)
    return copied, removed


def switch(root, version, what):
    """current -> versions/<version>, by one rename(2) of a relative link,
    so current is never missing; then the history line."""
    old = root.current() or "-"
    tmp = root.p("current.new")
    if os.path.lexists(tmp):
        os.remove(tmp)
    os.symlink(os.path.join("versions", version), tmp)
    fsync_dir(root.path)
    os.replace(tmp, root.p("current"))
    fsync_dir(root.path)
    step("switched")
    os.makedirs(root.p("state"), exist_ok=True)
    with open(root.p("state", "history"), "a", encoding="utf-8") as f:
        f.write("%s %s %s -> %s\n" % (utcnow(), what, old, version))
        f.flush()
        os.fsync(f.fileno())
    return old


def write_stable_launcher(root):
    p = root.p(APP)
    try:
        with open(p, encoding="utf-8") as f:
            if f.read() == STABLE_LAUNCHER and os.access(p, os.X_OK):
                return
    except OSError:
        pass
    if os.path.islink(p):
        os.remove(p)
    with open(p + ".tmp-install", "w", encoding="utf-8") as f:
        f.write(STABLE_LAUNCHER)
    os.chmod(p + ".tmp-install", 0o755)
    os.replace(p + ".tmp-install", p)


DESKTOP_RESERVED = set(" \t\n\"'\\><~|&;$*?#()`")


def desktop_exec_arg(path):
    """One Exec= argument, quoted per the Desktop Entry spec: inside double
    quotes ", `, $ and \\ take a backslash; then the value itself escapes
    backslashes again."""
    if any(c in DESKTOP_RESERVED for c in path):
        path = '"%s"' % re.sub(r'(["`$\\])', r"\\\1", path)
    return path.replace("\\", "\\\\")


def desktop_name(root):
    """The Name= of the installed .desktop entry (the Steam shortcut's
    name), or None."""
    try:
        with open(root.p(APP + ".desktop"), encoding="utf-8") as f:
            for line in f:
                if line.startswith("Name="):
                    return line[5:].strip()
    except OSError:
        pass
    return None


def write_desktop(root, name):
    """<root>/<app>.desktop: what add_to_steam hands to Steam, which takes
    the shortcut's name and icon from it (the icon: current/icon.png, the
    game's title image the bundle carries)."""
    p = root.p(APP + ".desktop")
    text = (
        "[Desktop Entry]\nType=Application\nName=%s\nExec=%s\nIcon=%s\nTerminal=false\n"
        "Categories=Game;\n"
        % (
            name,
            desktop_exec_arg(root.p(APP)),
            root.p("current", "icon.png").replace("\\", "\\\\"),
        )
    )
    with open(p + ".tmp-install", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(p + ".tmp-install", p)
    return p


def prune(root, keep):
    """Keep the newest `keep` versions plus current and previous; remove
    only this product's version dirs, and .partial and .old dirs (an
    interrupted install's) older than a day."""
    vdir = root.p("versions")
    removed, foreign = [], []
    if not os.path.isdir(vdir):
        return removed, foreign
    mine = root.versions()
    protect = set(mine[-keep:]) if keep > 0 else set()
    protect |= {root.current(), root.previous()}
    for v in mine:
        if v not in protect:
            shutil.rmtree(os.path.join(vdir, v))
            removed.append(v)
    now = datetime.datetime.now().timestamp()
    for name in sorted(os.listdir(vdir)):
        d = os.path.join(vdir, name)
        if name.endswith((".partial", ".old")):
            if now - os.path.getmtime(d) > 86400:
                shutil.rmtree(d, ignore_errors=True)
                removed.append(name)
        elif name not in mine and name not in removed:
            foreign.append(name)
    return removed, foreign


def add_to_steam(root):
    # The desktop entry gives the shortcut its name and icon; by hand,
    # Steam's dialog takes the launcher itself.
    target = root.p(APP + ".desktop")
    helper = shutil.which("steamos-add-to-steam")
    manual = (
        "  Steam (Desktop Mode) > Games > Add a Non-Steam Game to My Library >"
        " Browse > %s" % root.p(APP)
    )
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        say(
            "steam: no desktop session here; run './install.sh --steam' again from "
            "Desktop Mode with Steam open, or add it by hand:\n" + manual
        )
        return False
    if not helper:
        say("steam: steamos-add-to-steam is not installed; add the game by hand:\n" + manual)
        return False
    if subprocess.run(["pgrep", "-x", "steam"], stdout=subprocess.DEVNULL).returncode != 0:
        say(
            "steam: Steam is not running; open Steam and run './install.sh --steam' "
            "again, or add it by hand:\n" + manual
        )
        return False
    r = subprocess.run([helper, target])
    if r.returncode != 0:
        say(
            "steam: steamos-add-to-steam failed (exit %d); add it by hand:\n%s"
            % (r.returncode, manual)
        )
        return False
    say(
        "steam: added %s to Steam as a non-Steam game. Leave 'Force the use of a "
        "specific Steam Play compatibility tool' off for it." % target
    )
    return True


def import_saves(root, src):
    hdd = root.p("hdd")
    if os.path.isdir(hdd) and os.listdir(hdd):
        raise InstallError("--import-saves: %s is not empty; it never overwrites saves" % hdd)
    src = os.path.abspath(os.path.expanduser(src))
    parts = [
        n
        for n in ("UserData", "TitleData", "UDATA", "TDATA")
        if os.path.isdir(os.path.join(src, n))
    ]
    if not parts:
        raise InstallError(
            "--import-saves: %s has no UserData/, TitleData/, UDATA/ or TDATA/" % src
        )
    os.makedirs(hdd, exist_ok=True)
    for n in parts:
        shutil.copytree(os.path.join(src, n), os.path.join(hdd, n))
    return parts


def running_games(bundle_dir):
    rg = os.path.join(bundle_dir, "running_game.py")
    try:
        if os.path.isfile(rg):
            out = subprocess.run([sys.executable, rg], stdout=subprocess.PIPE).stdout.decode()
        else:
            out = subprocess.run(["pgrep", "-af", EXE], stdout=subprocess.PIPE).stdout.decode()
    except OSError:
        return []
    return [line for line in out.splitlines() if line.strip()]


def du(path):
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for f in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_blocks * 512
            except OSError:
                pass
    return total


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit) if unit != "B" else "%d B" % n
        n /= 1024.0


# ── from the Proton install (native only) ────────────────────────────────

# Launch settings that belong to Proton, umu-run or Wine, or to the shell
# Steam started the Proton launcher from: a native game has no use for
# them, and PATH or LD_* would break its own.
PROTON_KEYS = ("PROTONPATH", "GAMEID", "STORE", "PATH", "WINEPREFIX")
PROTON_PREFIXES = ("UMU_", "WINE", "PROTON_", "STEAM_COMPAT_", "LD_", "PRESSURE_VESSEL_")
# The folders of a root a path in a setting may name: the same folder of
# the native root replaces it.
ROOT_DIRS = KEPT_DIRS + ("game_files",)


def find_proton_root(path=None):
    """The steamos (Proton) install of this game: path, else
    PROTON_ROOT_ENV, else its default root; None when there is none (no
    state/layout, or no current version of this game)."""
    r = Root(path or os.environ.get(PROTON_ROOT_ENV) or PROTON_ROOT)
    cur = r.current()
    if not (os.path.isfile(r.p("state", "layout")) and cur):
        return None
    if not is_product_dir(r.p("versions", cur)):
        return None
    if r.manifest(cur).get("target", "").startswith("linux"):
        return None
    return r


def proton_source(root, path):
    """--from's Root, checked: a Proton install of this game that is not
    root itself."""
    src = find_proton_root(path)
    if src is None:
        raise InstallError(
            "no Proton install of %s at %s (it needs state/layout and a current version)"
            % (NAME, os.path.expanduser(path or os.environ.get(PROTON_ROOT_ENV) or PROTON_ROOT))
        )
    if os.path.realpath(src.path) == os.path.realpath(root.path):
        raise InstallError("--from names this install's own root (%s)" % root.path)
    return src


def files_under(top):
    """Relative paths of the files under top (no symlinked folder followed;
    a symlink is a file here)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(top):
        dirnames.sort()
        for n in sorted(
            filenames + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]
        ):
            out.append(os.path.relpath(os.path.join(dirpath, n), top))
    return out


def link_into(path, dst, base):
    """Whether the symlink path, copied as a link to dst, would point into
    the Proton root base (as it would resolve beside dst)."""
    t = os.path.normpath(os.path.join(os.path.dirname(dst), os.readlink(path)))
    for b in {os.path.normpath(base.path), os.path.realpath(base.path)}:
        if t == b or t.startswith(b + os.sep):
            return True
    return False


def copy_file(src, dst, base=None):
    """A copy (never a move or a hard link: the Proton install keeps its
    own), through a temporary name so a stopped copy leaves no half file.
    A link that would point back into the Proton root base gets the file
    it names instead: the native install never shares a file with it."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.islink(src) and not (base is not None and link_into(src, dst, base)):
        os.symlink(os.readlink(src), dst)
        return
    tmp = dst + ".tmp-migrate"
    copy_sparse(src, tmp)
    shutil.copystat(src, tmp)
    os.replace(tmp, dst)


SPARSE_CHUNK = 1 << 20


def copy_sparse(src, dst):
    """src to dst with its all-zero runs left as holes. The hdd partition
    images are sparse (one game's six hold 5.3 GB of size in 392 MB of
    blocks); copying them whole would fill the disk with zeros."""
    zero = bytes(SPARSE_CHUNK)
    with open(src, "rb") as r, open(dst, "wb") as w:
        while True:
            b = r.read(SPARSE_CHUNK)
            if not b:
                break
            if b == zero[: len(b)]:
                w.seek(len(b), os.SEEK_CUR)
            else:
                w.write(b)
        w.truncate()
        w.flush()
        os.fsync(w.fileno())


def windows_path(val, src, root):
    """A Proton setting's value as a native one: (value, None), or (None,
    why) when it cannot be (a drive other than Z:). Z: is the Linux root
    under Proton; a path into the Proton root's own folders (hdd/,
    config/, textures/, game_files/, logs/) moves to the native root's."""
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", val)
    if m:
        if m.group(1).lower() != "z":
            return None, "a Windows drive (%s:) the native game cannot see" % m.group(1)
        val = "/" + m.group(2).replace("\\", "/")
    if val.startswith("/"):
        base = os.path.realpath(src.path)
        for n in ROOT_DIRS:
            for pre in (src.path, base):
                d = os.path.join(pre, n)
                if val == d or val.startswith(d + "/"):
                    return root.p(n) + val[len(d) :], None
    return val, None


def proton_only(key):
    return key in PROTON_KEYS or key.startswith(PROTON_PREFIXES)


def read_env(path):
    """[(key, value)] of a launch.env (KEY=value lines; the rest skipped)."""
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\r\n")
                m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
                if m:
                    out.append((m.group(1), m.group(2)))
    except OSError:
        pass
    return out


def translate_env(items, src, root):
    """(lines to add, notes): each Proton setting as a native KEY=value
    line, or a # line saying why it was left out."""
    lines, notes = [], []
    for k, v in items:
        if proton_only(k):
            notes.append("launch.env: left out %s (Proton's, not the native game's)" % k)
            continue
        if "\n" in v or "\r" in v:
            # One KEY=value a line: the rest of the value would be a line
            # of its own, which the launcher refuses.
            flat = v.replace("\r", "\\r").replace("\n", "\\n")
            lines.append("# %s=%s   (not migrated: the value holds a line break)" % (k, flat))
            notes.append("launch.env: left %s commented out: the value holds a line break" % k)
            continue
        nv, why = windows_path(v, src, root)
        if nv is None:
            lines.append("# %s=%s   (not migrated: %s)" % (k, v, why))
            notes.append("launch.env: left %s commented out: %s" % (k, why))
            continue
        if nv != v:
            notes.append("launch.env: %s -> %s" % (k, nv))
        if re.search(r"\$[A-Za-z_{]", nv):
            # Steam's shell expanded it; launch.env takes values literally.
            lines.append(
                "# %s: the $ in its value stays as written (launch.env expands nothing)" % k
            )
            notes.append("launch.env: %s keeps a $ literally; set its value by hand" % k)
        lines.append("%s=%s" % (k, nv))
    return lines, notes


def merge_launch_env(root, items, src):
    """Adds the Proton settings (items, in order; a later one wins over an
    earlier one) to config/launch.env, translated. A key the native
    launch.env already sets keeps its value. Returns the notes."""
    path = root.p("config", "launch.env")
    have = {k for k, _v in read_env(path)}
    # A setting an earlier migrate left commented out is not added again.
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            noted = set(re.findall(r"^# ([A-Za-z_]\w*)=.*\(not migrated: ", f.read(), re.M))
    except OSError:
        noted = set()
    last = {}
    for k, v in items:
        last.pop(k, None)
        last[k] = v
    fresh = [(k, v) for k, v in last.items() if k not in have and k not in noted]
    kept = sorted(k for k in last if k in have)
    lines, notes = translate_env(fresh, src, root)
    for k in kept:
        notes.append("launch.env: kept your native %s" % k)
    if not lines:
        return notes
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = ""
    if text and not text.endswith("\n"):
        text += "\n"
    text += "# From the Proton install at %s (%s):\n" % (src.path, utcnow())
    text += "".join(line + "\n" for line in lines)
    os.makedirs(root.p("config"), exist_ok=True)
    with open(path + ".tmp-migrate", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".tmp-migrate", path)
    return notes


def split_launch_options(opts):
    """Steam launch options as (env [(key, value)], other tokens before
    %command%, arguments after it). Without %command% Steam passes the
    whole line to the program as arguments."""
    try:
        words = shlex.split(opts or "")
    except ValueError:
        return [], [], [opts]
    if "%command%" not in words:
        return [], [], words
    i = words.index("%command%")
    env, other = [], []
    for w in words[:i]:
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", w, re.S)
        if m and not other:
            env.append((m.group(1), m.group(2)))
        else:
            other.append(w)
    return env, other, words[i + 1 :]


def word_spans(opts):
    """[(start, end)] of each shell word of opts, as shlex.split splits
    them (quotes and backslashes kept inside the word)."""
    spans, i, n = [], 0, len(opts)
    while i < n:
        while i < n and opts[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        start, quote = i, None
        while i < n:
            c = opts[i]
            if quote:
                if c == quote:
                    quote = None
                elif c == "\\" and quote == '"':
                    i += 1
            elif c in "'\"":
                quote = c
            elif c == "\\":
                i += 1
            elif c in " \t\r\n":
                break
            i += 1
        spans.append((start, min(i, n)))
    return spans


def migrate(root, src, vdfs=None):
    """Copies the Proton install's saves, settings and texture packs into
    root and its launch settings into config/launch.env. Only copies:
    src is never written. A native folder that already has saves keeps
    them; a file the native root already has is kept."""
    say("migrate: from the Proton install at %s" % src.path)
    lock = source_lock(src)
    try:
        migrate_files(root, src)
    finally:
        if lock is not None:
            lock.close()
    items = read_env(src.p("config", "launch.env"))
    sc = find_shortcuts(src, vdfs)
    for vdf_path, entry in sc:
        env, other, args = split_launch_options(vfield(entry, "LaunchOptions") or "")
        items += env
        say(
            'migrate: Steam shortcut "%s" (%s): %d launch settings'
            % (vfield(entry, "AppName") or "?", vdf_path, len(env))
        )
        if other:
            say("migrate: not carried over (wrappers before %%command%%): %s" % " ".join(other))
        if args:
            say("migrate: not carried over (game arguments): %s" % " ".join(args))
    if not sc:
        say("migrate: no Steam shortcut of the Proton install found")
    for n in merge_launch_env(root, items, src):
        say("migrate: " + n)
    say("migrate: the Proton install at %s is unchanged and still runs" % src.path)


HDD_PARTIAL = "hdd.migrate-partial"


def source_lock(src):
    """The Proton install's state/launch.lock, held (not created: src is
    only read) while migrate copies, so its game neither runs during the
    copy (saves half written) nor starts in the middle of it."""
    p = src.p("state", "launch.lock")
    if fcntl is None or not os.path.isfile(p):
        return None
    f = open(p, "rb")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise InstallError(
            "migrate: the Proton install's game is running (%s is held); quit it first" % p
        ) from None
    return f


def migrate_files(root, src):
    """hdd/ whole (into an empty native one), config/ and textures/ file by
    file. hdd/ is copied into hdd.migrate-partial/ and renamed when whole,
    so a stopped copy is never taken for saves: the next migrate finds the
    partial folder and starts over."""
    native_hdd, partial = root.p("hdd"), root.p(HDD_PARTIAL)
    if os.path.lexists(partial):
        if os.path.islink(partial):
            os.remove(partial)
        else:
            shutil.rmtree(partial)
        say("migrate: an earlier copy of the saves was stopped; copying them again")
    for d in ("config", "textures"):
        for r in files_under(root.p(d)):
            if r.endswith(".tmp-migrate"):
                os.remove(root.p(d, r))
    hdd_files = files_under(src.p("hdd"))
    take_hdd = bool(hdd_files) and not (os.path.isdir(native_hdd) and os.listdir(native_hdd))
    todo = []
    if take_hdd:
        todo += [("hdd", r) for r in hdd_files]
    for d in ("config", "textures"):
        for r in files_under(src.p(d)):
            if d == "config" and r == "launch.env":
                continue
            if not os.path.lexists(root.p(d, r)):
                todo.append((d, r))
    for d, r in todo:
        p = src.p(d, r)
        if os.path.islink(p) and link_into(p, root.p(d, r), src) and not os.path.isfile(p):
            raise InstallError(
                "migrate: %s links to %s in the Proton install, which is not a file; "
                "the native install never links into it: copy it by hand" % (p, os.readlink(p))
            )
    # Blocks, not sizes: the hdd images are sparse, and so are their copies.
    need = sum(on_disk(src.p(d, r)) for d, r in todo)
    if free_bytes(root.path) < need + (64 << 20):
        raise InstallError(
            "migrate: not enough space at %s for the copies: need %s" % (root.path, human(need))
        )
    os.makedirs(root.path, exist_ok=True)
    for d, r in todo:
        to = os.path.join(partial, r) if d == "hdd" else root.p(d, r)
        copy_file(src.p(d, r), to, src)
    if take_hdd:
        fsync_dir(partial)
        if os.path.isdir(native_hdd):
            os.rmdir(native_hdd)  # empty, checked above
        os.rename(partial, native_hdd)
        fsync_dir(root.path)
    count = {d: sum(1 for x, _ in todo if x == d) for d in ("hdd", "config", "textures")}
    if take_hdd:
        say("migrate: saves: %d files -> %s" % (count["hdd"], native_hdd))
    elif hdd_files:
        say("migrate: saves: kept the native saves in %s (not empty); none copied" % native_hdd)
    else:
        say("migrate: saves: the Proton install has none yet")
    say("migrate: settings: %d files -> %s" % (count["config"], root.p("config")))
    say(
        "migrate: texture packs: %d files (%s) -> %s"
        % (
            count["textures"],
            human(sum(os.lstat(src.p("textures", r)).st_size for d, r in todo if d == "textures")),
            root.p("textures"),
        )
    )


def on_disk(path):
    """The bytes path takes on disk (a link: its own few)."""
    st = os.lstat(path)
    return st.st_blocks * 512 if hasattr(st, "st_blocks") else st.st_size


# ── Steam's shortcuts.vdf (binary VDF) ───────────────────────────────────

VDF_MAP, VDF_STR, VDF_INT, VDF_FLOAT, VDF_PTR, VDF_WSTR, VDF_COLOR, VDF_U64, VDF_END = range(9)
# Sizes of the fixed-width types, kept as raw bytes.
VDF_FIXED = {VDF_INT: 4, VDF_FLOAT: 4, VDF_PTR: 4, VDF_COLOR: 4, VDF_U64: 8}


def vdf_parse(data):
    """A binary VDF as nested dicts: a map is a dict, a string a str, any
    other value (type, raw bytes); key order is kept, so vdf_dump gives
    the same bytes back."""
    pos = 0

    def cstr():
        nonlocal pos
        end = data.index(b"\0", pos)
        v = data[pos:end].decode("utf-8", "surrogateescape")
        pos = end + 1
        return v

    def mapping():
        nonlocal pos
        out = {}
        while True:
            if pos >= len(data):
                raise InstallError("shortcuts.vdf: ends inside a map")
            t = data[pos]
            pos += 1
            if t == VDF_END:
                return out
            k = cstr()
            if t == VDF_MAP:
                out[k] = mapping()
            elif t == VDF_STR:
                out[k] = cstr()
            elif t in VDF_FIXED:
                n = VDF_FIXED[t]
                out[k] = (t, data[pos : pos + n])
                pos += n
            else:
                raise InstallError("shortcuts.vdf: unknown value type %d" % t)

    try:
        root = mapping()
    except (ValueError, IndexError) as e:
        raise InstallError("shortcuts.vdf: not a binary VDF (%s)" % e) from None
    if data[pos:].strip(b"\x08"):
        raise InstallError("shortcuts.vdf: bytes after the end")
    return root, data[pos:]


def vdf_dump(root, tail=b""):
    out = bytearray()

    def cstr(s):
        out.extend(s.encode("utf-8", "surrogateescape") + b"\0")

    def mapping(d):
        for k, v in d.items():
            if isinstance(v, dict):
                out.append(VDF_MAP)
                cstr(k)
                mapping(v)
            elif isinstance(v, str):
                out.append(VDF_STR)
                cstr(k)
                cstr(v)
            else:
                out.append(v[0])
                cstr(k)
                out.extend(v[1])
        out.append(VDF_END)

    mapping(root)
    return bytes(out) + tail


def vkey(entry, name):
    """The key spelled as Steam spelled it (AppName or appname, Exe or exe)."""
    for k in entry:
        if k.lower() == name.lower():
            return k
    return None


def vfield(entry, name):
    k = vkey(entry, name)
    return entry[k] if k is not None and isinstance(entry[k], str) else None


def shortcut_files():
    """Every Steam account's config/shortcuts.vdf on this PC."""
    out = []
    for base in ("~/.steam/steam", "~/.local/share/Steam"):
        ud = os.path.join(os.path.expanduser(base), "userdata")
        if not os.path.isdir(ud):
            continue
        for n in sorted(os.listdir(ud)):
            p = os.path.join(ud, n, "config", "shortcuts.vdf")
            if os.path.isfile(p) and not any(os.path.samefile(p, q) for q in out):
                out.append(p)
    return out


def unquote(s):
    s = (s or "").strip()
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] == '"' else s


def points_at(entry, src):
    exe = unquote(vfield(entry, "Exe"))
    if not exe:
        return False
    want = os.path.realpath(src.p(APP))
    return os.path.realpath(os.path.expanduser(exe)) == want or exe == src.p(APP)


def read_vdf(path):
    with open(path, "rb") as f:
        return vdf_parse(f.read())


def find_shortcuts(src, vdfs=None):
    """[(shortcuts.vdf, entry)] of the shortcuts that start the Proton
    install's launcher; the files are only read."""
    out = []
    for p in shortcut_files() if vdfs is None else vdfs:
        try:
            doc, _tail = read_vdf(p)
        except (OSError, InstallError) as e:
            say("steam: cannot read %s (%s)" % (p, e))
            continue
        for entry in (doc.get(vkey(doc, "shortcuts") or "shortcuts") or {}).values():
            if isinstance(entry, dict) and points_at(entry, src):
                out.append((p, entry))
    return out


def steam_running():
    try:
        return subprocess.run(["pgrep", "-x", "steam"], stdout=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


def quoted_like(old, value):
    return '"%s"' % value if (old or "").strip().startswith('"') else value


def compat_tool_forced(appid):
    """Whether Steam's config.vdf maps this shortcut to a compatibility
    tool (Properties > Compatibility): a native program must run without."""
    for base in ("~/.steam/steam", "~/.local/share/Steam"):
        p = os.path.join(os.path.expanduser(base), "config", "config.vdf")
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        i = text.find('"CompatToolMapping"')
        if i >= 0 and re.search(r'"%d"\s*\{\s*"name"\s*"[^"]+"' % appid, text[i:]):
            return True
    return False


STEAM_OPEN = (
    "take-over-shortcut: Steam is running; it would write its own copy of "
    "shortcuts.vdf back when it exits. Exit Steam (Steam > Exit; in Game Mode, "
    "switch to Desktop Mode and quit it there) and run this again"
)


def take_over_shortcut(root, src, vdfs=None, running=None):
    """Points the Proton install's Steam shortcut at this install: its
    target, start folder and icon; the launch settings migrate moved to
    config/launch.env leave its launch options. Its name, app id (so its
    artwork, play time and controller layout) stay. Steam rewrites
    shortcuts.vdf from memory when it exits, so it must be closed; the
    file is backed up first."""
    if (running or steam_running)():
        raise InstallError(STEAM_OPEN)
    files = shortcut_files() if vdfs is None else vdfs
    changed, names = 0, []
    for path in files:
        doc, tail = read_vdf(path)
        hits = [
            e
            for e in (doc.get(vkey(doc, "shortcuts") or "shortcuts") or {}).values()
            if isinstance(e, dict) and points_at(e, src)
        ]
        if not hits:
            continue
        for e in hits:
            exe_k = vkey(e, "Exe")
            e[exe_k] = quoted_like(e[exe_k], root.p(APP))
            k = vkey(e, "StartDir")
            if k:
                old = e[k]
                slash = unquote(old).endswith("/")
                e[k] = quoted_like(old, root.path + ("/" if slash else ""))
            k = vkey(e, "icon")
            if k and isinstance(e[k], str) and e[k]:
                e[k] = quoted_like(e[k], root.p("current", "icon.png"))
            k = vkey(e, "LaunchOptions")
            if k:
                env, other, args = split_launch_options(e[k])
                # Never dropped unmigrated: a key config/launch.env lacks
                # goes there first (migrate already put them there).
                for n in merge_launch_env(root, env, src):
                    say("steam: " + n)
                if env:
                    # The rest as the player wrote it: only the leading
                    # KEY=value words go, nothing is quoted again.
                    rest = e[k][word_spans(e[k])[len(env) - 1][1] :].strip()
                    e[k] = "" if rest == "%command%" else rest
            raw = e.get(vkey(e, "appid") or "appid")
            appid = struct.unpack("<I", raw[1])[0] if isinstance(raw, tuple) else None
            names.append(vfield(e, "AppName"))
            say(
                'steam: shortcut "%s" now starts %s (%s)'
                % (vfield(e, "AppName") or "?", root.p(APP), path)
            )
            if appid is not None and compat_tool_forced(appid):
                say(
                    "steam: it forces a Steam Play compatibility tool: turn that off "
                    "(Properties > Compatibility); the game is a Linux program now"
                )
            changed += 1
        backup = "%s.bak-%s" % (path, utcnow().replace(":", ""))
        shutil.copy2(path, backup)
        with open(path + ".tmp-install", "wb") as f:
            f.write(vdf_dump(doc, tail))
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".tmp-install", path)
        say("steam: backup of the old file: %s" % backup)
    if not changed:
        say(
            "steam: take-over-shortcut: no Steam shortcut starts %s; adding one instead"
            % src.p(APP)
        )
        add_to_steam(root)
        return 0
    if names[0]:
        # The .desktop names the shortcut now: uninstall names it, and a
        # later --steam finds it by that name instead of adding a second.
        write_desktop(root, names[0])
    say(
        "steam: the Proton install at %s keeps running from its folder; add it to Steam "
        "again (its install.sh --steam) to play it from Steam" % src.path
    )
    return changed


# ── commands ─────────────────────────────────────────────────────────────


# ── patch (D6, D7) ───────────────────────────────────────────────────────

PATCH_JSON = "patch.json"
GAME_PREFIX = "game_files/"
GAME_DATA_WARNING = "this update also changes game data; rolling back will not undo that"
# Only in the patch folder: never part of an installed version.
PATCH_ONLY = (PATCH_JSON,)


def is_patch(path):
    return os.path.isfile(os.path.join(path, PATCH_JSON))


def patch_path_ok(rel):
    """A relative path that stays under its folder (apply_plan.c's
    plan_path_ok): a patch's lists name what is written and removed."""
    if not isinstance(rel, str) or not rel or rel.startswith("/") or "\\" in rel:
        return False
    if any(ord(c) < 0x20 for c in rel):
        return False
    return all(part not in ("", ".", "..") for part in rel.split("/"))


def patch_version_ok(v):
    """A version folder name (apply_plan.c's plan_version_ok)."""
    if not isinstance(v, str) or not v or any(c in v for c in "/\\:") or v.startswith("."):
        return False
    return not v.endswith((".partial", ".old"))


class Patch:
    """A patch folder: the changed and new files of the version it makes,
    its full manifest.json and SHA256SUMS, and patch.json (what is changed,
    new, deleted and kept against base_version)."""

    def __init__(self, path):
        self.path = os.path.abspath(path)
        try:
            with open(os.path.join(self.path, "manifest.json"), encoding="utf-8") as f:
                self.manifest = json.load(f)
            with open(os.path.join(self.path, PATCH_JSON), encoding="utf-8") as f:
                self.doc = json.load(f)
        except (OSError, ValueError) as e:
            raise InstallError("%s is not a %s patch (%s)" % (self.path, APP, e)) from None
        if self.manifest.get("product") != PRODUCT:
            raise InstallError("%s: manifest names another product" % self.path)
        if self.doc.get("schema") != 1:
            raise InstallError(
                "%s: patch.json schema %r is not 1" % (self.path, self.doc.get("schema"))
            )
        self.version = self.manifest["version"]
        if self.doc.get("version") != self.version:
            raise InstallError("%s: patch.json and manifest.json name other versions" % self.path)
        self.base_version = self.doc["base_version"]
        self.sums = read_sums(os.path.join(self.path, "SHA256SUMS"))
        self.shipped = self.doc["changed"] + self.doc["new"]
        self.kept = self.doc["kept"]
        self.deleted = self.doc["deleted"]
        self.entries = {e["path"]: e for e in self.manifest.get("files", [])}
        self._check_names()

    def _check_names(self):
        """Every name the patch writes or removes, before any write: a
        deleted "game_files/../../x" would remove a file outside the install."""
        for v in (self.version, self.base_version):
            if not patch_version_ok(v):
                raise InstallError("%s: bad version %r (a damaged patch?)" % (self.path, v))
        lists = self.shipped + self.kept + self.deleted + self.manifest.get("files", [])
        for e in lists:
            rel = e.get("path") if isinstance(e, dict) else None
            if not patch_path_ok(rel):
                raise InstallError("%s: unsafe path %r (a damaged patch?)" % (self.path, rel))
        for rel in self.sums:
            if not patch_path_ok(rel):
                raise InstallError("%s: unsafe path %r (a damaged patch?)" % (self.path, rel))

    def verify(self):
        """The shipped files against SHA256SUMS and patch.json; the lists
        against the new manifest, so a kept file is one the version has."""
        for e in self.shipped:
            rel = e["path"]
            p = os.path.join(self.path, rel)
            if not os.path.isfile(p) or os.path.islink(p):
                raise InstallError("patch file missing: %s" % rel)
            got = sha256_file(p)
            if got != self.sums.get(rel) or got != e["sha256"]:
                raise InstallError("patch file damaged (checksum mismatch): %s" % rel)
        listed = {e["path"] for e in self.shipped + self.kept}
        if listed != set(self.entries) or listed != set(self.sums):
            raise InstallError("patch.json does not cover the new manifest; use the full installer")

    def program(self, entries):
        return [e for e in entries if not e["path"].startswith(GAME_PREFIX)]

    def game(self, entries):
        return [e for e in entries if e["path"].startswith(GAME_PREFIX)]

    def changes_game_data(self):
        return bool(self.game(self.shipped + self.deleted))

    def size(self, entries):
        return sum(int(e["size"]) for e in entries)


def mismatch(patch, found):
    return InstallError(
        "This update is for %s; this install is %s. Use the full installer for %s."
        % (patch.base_version, found or "not installed", patch.version)
    )


def file_matches(path, entry):
    """By size first: a mismatch is found without hashing gigabytes."""
    try:
        if os.path.islink(path) or os.path.getsize(path) != int(entry["size"]):
            return False
    except OSError:
        return False
    return sha256_file(path) == entry["sha256"]


def check_kept_game(patch, root):
    """Every kept game file under the root's game_files/, before anything
    is written: a patch never builds on game data it does not know."""
    for e in patch.game(patch.kept):
        if not file_matches(root.p(e["path"]), e):
            raise InstallError(
                "This update is for %s, but %s does not match it. Use the full installer for %s."
                % (patch.base_version, e["path"], patch.version)
            )


def check_base(patch, root):
    """current must be base_version, its manifest.json the one the patch
    was made against, and every kept program file as that manifest says.
    A version merely kept under versions/ is no base: the switch would also
    move the program past what the player has."""
    cur = root.current()
    if cur != patch.base_version:
        raise mismatch(patch, cur)
    base_dir = root.p("versions", cur)
    try:
        got = sha256_file(os.path.join(base_dir, "manifest.json"))
    except OSError:
        got = None
    if got != patch.doc["base_manifest_sha256"]:
        raise mismatch(patch, "%s with another manifest" % cur)
    for e in patch.program(patch.kept):
        if not file_matches(os.path.join(base_dir, e["path"]), e):
            raise InstallError(
                "This update is for %s, but versions/%s/%s does not match it. "
                "Use the full installer for %s." % (cur, cur, e["path"], patch.version)
            )
    check_kept_game(patch, root)


def version_complete(final, sums_src, entries):
    """versions/<v> has this SHA256SUMS and every program file at its size
    (install_program's check, against the manifest's sizes)."""
    return (
        os.path.isdir(final)
        and same_file(os.path.join(final, "SHA256SUMS"), sums_src)
        and all(
            os.path.isfile(os.path.join(final, e["path"]))
            and not os.path.islink(os.path.join(final, e["path"]))
            and os.path.getsize(os.path.join(final, e["path"])) == int(e["size"])
            for e in entries
        )
    )


def patch_program(patch, root):
    """versions/<new>: kept files hard-linked from the base, the changed and
    new ones copied from the patch, verified, flushed, renamed into place.
    <new> is never current here, so a stale incomplete versions/<new> is
    removed rather than swapped. Returns False when a complete one exists
    (the rerun after a stop between the rename and the switch)."""
    v = patch.version
    final = root.p("versions", v)
    prog = patch.program(patch.shipped + patch.kept)
    if version_complete(final, os.path.join(patch.path, "SHA256SUMS"), prog):
        return False
    base_dir = root.p("versions", patch.base_version)
    part = final + ".partial"
    shutil.rmtree(part, ignore_errors=True)
    os.makedirs(part)
    shipped = {e["path"] for e in patch.shipped}
    try:
        for e in sorted(prog, key=lambda e: e["path"]):
            rel = e["path"]
            dst = os.path.join(part, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if rel in shipped:
                shutil.copy2(os.path.join(patch.path, rel), dst)
            else:
                os.link(os.path.join(base_dir, rel), dst)
        for name in ("manifest.json", "SHA256SUMS"):
            shutil.copy2(os.path.join(patch.path, name), os.path.join(part, name))
        for e in prog:
            if not file_matches(os.path.join(part, e["path"]), e):
                raise InstallError("copy damaged (checksum mismatch): %s" % e["path"])
        for exe in EXECUTABLES:
            p = os.path.join(part, exe)
            if os.path.exists(p):
                os.chmod(p, 0o755)
        fsync_tree(part)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    step("patch-before-rename")
    if os.path.lexists(final):
        shutil.rmtree(final)
    os.rename(part, final)
    fsync_dir(root.p("versions"))
    return True


def patch_game_files(patch, root):
    """The patch-aware sync (D6): the full install's sync takes its want
    set from the files present, so on a patch it would delete every kept
    game file. Here want comes from the new manifest; only the new and
    changed files are written (<name>.partial, flushed, renamed over); only
    deleted paths are removed; anything else found is reported, never
    removed. A file already at its new sha256 is skipped, so a rerun after
    a stop here completes. Returns (written, removed, strays)."""
    want = {e["path"] for e in patch.game(patch.shipped + patch.kept)}
    written = removed = 0
    for e in sorted(patch.game(patch.shipped), key=lambda e: e["path"]):
        d = root.p(e["path"])
        if file_matches(d, e):
            continue
        os.makedirs(os.path.dirname(d), exist_ok=True)
        if os.path.isdir(d) and not os.path.islink(d):
            shutil.rmtree(d)
        tmp = d + ".partial"
        shutil.copy2(os.path.join(patch.path, e["path"]), tmp)
        fsync_file(tmp)
        step("game-file")
        os.replace(tmp, d)
        fsync_dir(os.path.dirname(d))
        written += 1
    for e in patch.game(patch.deleted):
        d = root.p(e["path"])
        if e["path"] in want:
            continue
        if os.path.isfile(d) or os.path.islink(d):
            os.remove(d)
            fsync_dir(os.path.dirname(d))
            removed += 1
    gone = {e["path"] for e in patch.game(patch.deleted)}
    strays = []
    base = root.p("game_files")
    for dirpath, _dirnames, filenames in os.walk(base):
        for f in filenames:
            rel = GAME_PREFIX + os.path.relpath(os.path.join(dirpath, f), base).replace(os.sep, "/")
            if rel not in want and rel not in gone and not f.endswith(".partial"):
                strays.append(rel)
    return written, removed, sorted(strays)


def cmd_patch(
    patch,
    root,
    keep,
    steam,
    saves_from,
    host_check=True,
    bench=None,
    fetch_umu_now=False,
    umu_dir=None,
    umu=None,
    proton=True,
    yes=False,
):
    """cmd_install with the program and game-file steps swapped for the
    patch's (D7), in cmd_install's order, so a patched install ends in the
    state a full install of the same version leaves."""
    prog_new = patch.program(patch.shipped)
    need = 2 * patch.size(prog_new) + patch.size(patch.game(patch.shipped))
    lock = pre_steps(root, need, host_check, bench, patch.manifest)
    try:
        cur = root.current()
        # A rerun after the switch: the version is in place, the rest of
        # the run is idempotent.
        finishing = cur == patch.version
        if finishing:
            check_kept_game(patch, root)
        else:
            check_base(patch, root)
        say("verifying the patch (%s -> %s) ..." % (patch.base_version, patch.version))
        patch.verify()
        if patch.changes_game_data() and not finishing:
            say("WARNING: " + GAME_DATA_WARNING)
            if not yes:
                if not sys.stdin.isatty():
                    raise InstallError("%s; run again with --yes to apply it" % GAME_DATA_WARNING)
                if not ask_yes("apply it?"):
                    raise InstallError("not applied")
        seed_dir = patch.path
        if not os.path.isfile(os.path.join(seed_dir, "config.seed.toml")):
            seed_dir = root.p("versions", cur)
        runtime_steps(root, seed_dir, fetch_umu_now, umu_dir, umu, proton)
        made = patch_program(patch, root)
        say(
            "program: %s"
            % (
                "installed versions/%s (%d files from the patch, %d kept)"
                % (patch.version, len(prog_new), len(patch.program(patch.kept)))
                if made
                else "versions/%s already installed" % patch.version
            )
        )
        step("program")
        gw, gr, strays = patch_game_files(patch, root)
        say("game files: %d written, %d removed, %d kept" % (gw, gr, len(patch.game(patch.kept))))
        for s in strays:
            say("left alone: %s (not in this version)" % s)
        step("game-files")
        post_steps(root, patch.version, patch.manifest["name"], "patch", keep, steam, saves_from)
    finally:
        if lock is not None:
            lock.close()


def scan_pack_key(path):
    """textures.pack in a TOML file by a line scan (a [textures] header,
    then pack = before the next header), as apply.exe and apply.command
    read it: the value without quotes, or None. An unusual layout only
    loses the note; the file is never changed."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    inside = False
    for raw in lines:
        line = raw.strip()
        if line.startswith("["):
            inside = line.split("#", 1)[0].strip().replace(" ", "") == "[textures]"
            continue
        key, eq, val = line.partition("=")
        if not inside or not eq or key.strip() != "pack":
            continue
        val = val.strip()
        if val[:1] in ('"', "'"):
            end = val.find(val[0], 1)
            return val[1:end] if end > 0 else val[1:]
        return val.split("#", 1)[0].strip()
    return None


def override_note(config_toml, defaults):
    """The note for a player's config.toml whose textures.pack hides this
    build's HUD pack, or names one it no longer ships, else "" (D8): the
    player's file wins over config.default.toml."""
    val = scan_pack_key(config_toml)
    if val is None:
        return ""
    ours = scan_pack_key(defaults)
    if ours and val != ours:
        return (
            'note: your config/config.toml sets textures.pack = "%s", which overrides '
            "this build's HUD pack; remove that line to use it" % val
        )
    if not ours and val != "none":
        return (
            'note: your config/config.toml sets textures.pack = "%s", and this build '
            "ships no HUD pack; remove that line" % val
        )
    return ""


def tweaks_line(m):
    """status's tweaks: the HUD pack the manifest records, or none."""
    hp = (m.get("enhance") or {}).get("hud_pack")
    if not isinstance(hp, dict) or not hp.get("sha256"):
        return "none"
    return "HUD pack %sx, %s entries (%s)" % (
        hp.get("scale", "?"),
        hp.get("entries", "?"),
        hp["sha256"][:8],
    )


def pre_steps(root, need, host_check, bench, manifest):
    """What every install and patch checks before it changes anything.
    Returns the launch lock, held until the run ends."""
    if host_check:
        check_host()
    check_not_dev_tree(root.path, bench)
    check_ours(root, installing=True)
    check_layout(root)
    # Before the lock: another target's root gets no state/launch.lock.
    check_target(root, manifest)
    if free_bytes(root.path) < need:
        raise InstallError("not enough space at %s: need %s" % (root.path, human(need)))
    # Only a root that is already ours can have a game running from it (a
    # fresh root gets no state/ before the bundle is verified).
    lock = take_launch_lock(root) if os.path.isfile(root.p("state", "layout")) else None
    repair(root)
    return lock


def runtime_steps(root, seed_dir, fetch_umu_now, umu_dir, umu, proton):
    """umu-launcher, Proton, the layout mark and config/, after the verify:
    umu-launcher may be a download, which a damaged bundle or a full disk
    would waste."""
    umu_run = None
    if not NATIVE:
        umu_run = (umu or ensure_umu)(fetch_umu_now, umu_dir)
        if proton:
            (ensure_proton if proton is True else proton)()
        else:
            say("proton: not checked (--no-proton); set PROTONPATH in config/launch.env")
    os.makedirs(root.p("versions"), exist_ok=True)
    os.makedirs(root.p("state"), exist_ok=True)
    with open(root.p("state", "layout"), "w", encoding="utf-8") as f:
        f.write("%d\n" % LAYOUT)
    if umu_run:
        record_umu(root, umu_run)
    if not NATIVE:
        mark_runtime_update(root)
    # config/ exists from the start, so a setting can be added to
    # config/launch.env by hand before the first launch; what is in it is
    # never touched.
    if not os.path.isdir(root.p("config")):
        os.makedirs(root.p("config"))
        say("config: created %s" % root.p("config"))
    seed_config(seed_dir, root)


def shortcut_name(name, proton_src=None):
    """The .desktop Name= (the Steam shortcut's name): the native install
    beside a Proton one of the same game (proton_src, migrate's source, or
    the default one) is "<name> (native)", so the two shortcuts tell
    apart."""
    if NATIVE and (proton_src is not None or find_proton_root() is not None):
        return "%s (native)" % name
    return name


def post_steps(root, version, name, what, keep, steam, saves_from, take_over=None, proton_src=None):
    cur = root.current()
    if cur != version:
        old = switch(root, version, what)
        say("current: %s -> %s" % (old, version))
    else:
        say("current: %s (unchanged)" % cur)
    write_stable_launcher(root)
    # A name once written stays: a later install beside or without the
    # Proton one, or a shortcut taken over, never renames the shortcut
    # uninstall names.
    write_desktop(root, desktop_name(root) or shortcut_name(name, proton_src))
    removed, foreign = prune(root, keep)
    say("kept: %s" % ", ".join(root.versions()))
    if removed:
        say("removed: %s" % ", ".join(removed))
    for f in foreign:
        say("left alone: versions/%s (not a %s version)" % (f, APP))
    if saves_from:
        say("imported saves: %s" % ", ".join(import_saves(root, saves_from)))
    if take_over is not None:
        take_over_shortcut(root, *take_over)
    elif steam:
        add_to_steam(root)
    if "-dirty" in version:
        say("WARNING: %s was built from uncommitted changes" % version)
    say("saves: %s (never touched by install, update, rollback or uninstall)" % root.p("hdd"))
    for d in unpacked_saves(root):
        say(
            "note: %s has saves from a build run unpacked; they are not copied: to keep "
            "playing them here, copy that hdd/ over %s with the game closed" % (d, root.p("hdd"))
        )
    say("launch: %s" % root.p(APP))
    note = override_note(
        root.p("config", "config.toml"), root.p("versions", version, "config.default.toml")
    )
    if note:
        say(note)
    say()
    say(NOTICE)


def cmd_install(
    bundle,
    root,
    keep,
    steam,
    saves_from,
    host_check=True,
    bench=None,
    fetch_umu_now=False,
    umu_dir=None,
    umu=None,
    proton=True,
    migrate_from=None,
    take_over=None,
    vdfs=None,
):
    """umu: ensure_umu's stand-in for the tests (None runs the real one).
    proton: False skips the pinned Proton (--no-proton), or ensure_proton's
    stand-in for the tests. migrate_from: the Proton install's Root to copy
    the player's data from (native). take_over: take_over_shortcut's
    (src, vdfs, running) after the install, instead of --steam. vdfs: the
    shortcuts.vdf files to read (None: every Steam account's)."""
    prog = bundle.program_files()
    need = 2 * bundle.size(prog)
    if not os.path.isfile(root.p("game_files", "default.xbe")):
        need += bundle.size(bundle.game_files(), "game_files")
    lock = pre_steps(root, need, host_check, bench, bundle.manifest)
    try:
        say("verifying the bundle (%s) ..." % bundle.version)
        bundle.verify()
        # Before runtime_steps: its config seed must not hide the Proton
        # install's config.toml.
        if migrate_from is not None:
            migrate(root, migrate_from, vdfs)
        runtime_steps(root, bundle.path, fetch_umu_now, umu_dir, umu, proton)
        copied = install_program(bundle, root)
        say(
            "program: %s"
            % (
                "installed versions/%s" % bundle.version
                if copied
                else "versions/%s already installed" % bundle.version
            )
        )
        step("program")
        gc, gr = sync_game_files(bundle, root)
        say(
            "game files: %d copied, %d removed, %d unchanged"
            % (gc, gr, len(bundle.game_files()) - gc)
        )
        step("game-files")
        post_steps(
            root,
            bundle.version,
            bundle.manifest["name"],
            "install",
            keep,
            steam,
            saves_from,
            take_over,
            migrate_from,
        )
        if NATIVE and migrate_from is None:
            src = find_proton_root()
            if src is not None:
                say(
                    "note: %s also has the Proton install at %s; './install.sh migrate' "
                    "copies its saves, settings and texture packs here" % (NAME, src.path)
                )
    finally:
        if lock is not None:
            lock.close()


def offer_migrate(root, path):
    """On a first native install beside a Proton one: asks whether to copy
    the player's data over (a terminal only; otherwise install names the
    command). None: no migration."""
    if os.path.isfile(root.p("state", "layout")):
        return None
    src = find_proton_root(path)
    if src is None or os.path.realpath(src.path) == os.path.realpath(root.path):
        return None
    hdd = root.p("hdd")
    if os.path.isdir(hdd) and os.listdir(hdd):
        return None
    if ask_yes(
        "Copy your saves, settings and texture packs from the Proton install at %s? "
        "(it is left as it is)" % src.path
    ):
        return src
    return None


def cmd_migrate(root, src, vdfs=None, bench=None):
    """migrate on its own: into this install (or a fresh root, which the
    next install takes)."""
    check_not_dev_tree(root.path, bench)
    check_ours(root, installing=True)
    lock = take_launch_lock(root) if os.path.isfile(root.p("state", "layout")) else None
    try:
        migrate(root, src, vdfs)
    finally:
        if lock is not None:
            lock.close()


def cmd_rollback(root, version=None):
    check_ours(root, installing=False)
    cur = root.current()
    target = version or root.previous()
    if not target:
        raise InstallError("no previous version to roll back to")
    if not is_product_dir(root.p("versions", target)):
        raise InstallError("version %s is not installed (see: ./install.sh list)" % target)
    if target == cur:
        say("current is already %s" % cur)
        return
    switch(root, target, "rollback")
    if not NATIVE:
        mark_runtime_update(root)
    say("current: %s -> %s (saves untouched)" % (cur, target))


def cmd_list(root):
    cur, prev = root.current(), root.previous()
    for v in reversed(root.versions()):
        m = root.manifest(v)
        s = m.get("sources", {})
        mark = "*" if v == cur else ("<" if v == prev else " ")
        say(
            "%s %s  built %s  %s %s  toolkit %s%s"
            % (
                mark,
                v,
                m.get("built", "?"),
                SOURCE,
                s.get(SOURCE, {}).get("commit", "?")[:7],
                s.get("toolkit", {}).get("commit", "?")[:7],
                "  (dirty)" if "-dirty" in v else "",
            )
        )
    say("(* current, < previous: rollback target)")


def cmd_status(root, bundle_dir):
    if not os.path.isdir(root.path):
        say("not installed at %s" % root.path)
        return
    cur = root.current()
    say("root:     %s" % root.path)
    if cur and is_product_dir(root.p("versions", cur)):
        m = root.manifest(cur)
        s = m.get("sources", {})
        say(
            "current:  %s (%s %s, toolkit %s, built %s)"
            % (
                cur,
                SOURCE,
                s.get(SOURCE, {}).get("commit", "?")[:7],
                s.get("toolkit", {}).get("commit", "?")[:7],
                m.get("built", "?"),
            )
        )
        # The wizard's Base page names a base by this ID (D2).
        say("update id: %s" % sha256_file(root.p("versions", cur, "manifest.json"))[:8])
        say("tweaks:   %s" % tweaks_line(m))
    else:
        say("current:  none")
    say("previous: %s" % (root.previous() or "none"))
    say("versions: %s" % (", ".join(root.versions()) or "none"))
    xbe = root.p("game_files", "default.xbe")
    say(
        "game:     %s"
        % (
            "%s (%s)" % (xbe, human(os.path.getsize(xbe)))
            if os.path.isfile(xbe)
            else "MISSING " + xbe
        )
    )
    for d in USER_DIRS + (() if NATIVE else ("prefix",)):
        p = root.p(d)
        say(
            "%-9s %s"
            % (d + ":", "%s, %s" % (p, human(du(p))) if os.path.isdir(p) else "not created yet")
        )
    if NATIVE:
        say("launcher: %s" % (root.p(APP) if os.access(root.p(APP), os.X_OK) else "missing"))
        games = running_games(bundle_dir)
        say("running:  %s" % ("; ".join(games) if games else "no game process"))
        return
    p, where = find_umu()
    try:
        with open(root.p("state", "umu-run"), encoding="utf-8") as f:
            recorded = f.read().strip()
    except OSError:
        recorded = ""
    if not p and is_exe(recorded):
        p, where = recorded, "recorded by install"
    say("umu-run:  %s" % ("%s (%s)" % (p, where) if p else "not found (./install.sh --fetch-umu)"))
    say(
        "proton:   %s"
        % (
            "%s (%s)" % (os.path.join(compat_dir(), PROTON_DIR), PROTON_VERSION)
            if proton_installed()
            else "%s MISSING (./install.sh)" % PROTON_VERSION
        )
    )
    say("launcher: %s" % (root.p(APP) if os.access(root.p(APP), os.X_OK) else "missing"))
    games = running_games(bundle_dir)
    say("running:  %s" % ("; ".join(games) if games else "no game process"))


def cmd_uninstall(root):
    if not os.path.isdir(root.path):
        say("not installed at %s" % root.path)
        return
    check_ours(root, installing=False)
    shortcut = desktop_name(root) or "game's"
    for name in ("current", "current.new", APP, APP + ".desktop"):
        p = root.p(name)
        if os.path.lexists(p):
            os.remove(p)
    for name in ("versions", "state", "game_files", "prefix"):
        shutil.rmtree(root.p(name), ignore_errors=True)
    kept = [d for d in KEPT_DIRS if os.path.isdir(root.p(d))]
    say("removed the program from %s" % root.path)
    say("kept: %s" % (", ".join(root.p(d) for d in kept) or "(no user data yet)"))
    say("Remove the %s shortcut in Steam yourself (right-click > Manage > Remove)." % shortcut)
    if not NATIVE and proton_installed():
        say(
            "%s stays in %s (about 1.5 GB; other games may use it): remove it yourself"
            " when nothing needs it." % (PROTON_VERSION, os.path.join(compat_dir(), PROTON_DIR))
        )


def main(argv=None, host_check=True, bench=None, umu=None, proton=True, steam_running=None):
    """steam_running: the tests' stand-in for the pgrep that keeps
    take-over-shortcut from editing shortcuts.vdf under a running Steam."""
    ap = argparse.ArgumentParser(
        prog="install.sh", description="Install, update and manage %s on this PC." % NAME
    )
    commands = ("install", "patch", "rollback", "status", "list", "uninstall")
    if NATIVE:
        commands += ("migrate", "take-over-shortcut")
    ap.add_argument("command", nargs="?", default="install", choices=commands)
    ap.add_argument("version", nargs="?", help="rollback: the version to switch to")
    ap.add_argument("--root", default=os.environ.get(ROOT_ENV, DEFAULT_ROOT))
    ap.add_argument("--keep", type=int, default=DEFAULT_KEEP)
    ap.add_argument(
        "--steam", action="store_true", help="add the game to Steam (Desktop Mode, Steam open)"
    )
    ap.add_argument(
        "--import-saves", metavar="DIR", help="copy an old save root into an empty hdd/"
    )
    ap.add_argument(
        "--fetch-umu",
        action="store_true",
        help="download the pinned umu-launcher %s (sha256 checked) and use it" % UMU_VERSION,
    )
    ap.add_argument(
        "--umu-dir",
        metavar="DIR",
        help="where --fetch-umu puts umu-launcher (default %s)"
        % default_umu_dir().replace(os.path.expanduser("~"), "~", 1),
    )
    ap.add_argument(
        "--no-proton",
        action="store_true",
        help="skip the pinned %s (you set PROTONPATH in config/launch.env)" % PROTON_VERSION,
    )
    ap.add_argument(
        "--yes",
        action="store_true",
        help="patch: apply a patch that changes game data without asking",
    )
    native = argparse.SUPPRESS if not NATIVE else None
    ap.add_argument(
        "--migrate",
        action="store_true",
        help=native
        or "install: first copy saves, settings and texture packs from the Proton install",
    )
    ap.add_argument(
        "--no-migrate", action="store_true", help=native or "install: do not ask to migrate"
    )
    ap.add_argument(
        "--from",
        dest="src",
        metavar="DIR",
        help=native
        or "the Proton install to migrate from (default $%s, else %s)"
        % (PROTON_ROOT_ENV, PROTON_ROOT),
    )
    ap.add_argument(
        "--take-over-shortcut",
        action="store_true",
        help=native
        or "install: point the Proton install's Steam shortcut here (Steam closed) "
        "instead of adding one",
    )
    ap.add_argument("--shortcuts-vdf", action="append", help=argparse.SUPPRESS)
    ap.add_argument(
        "--bundle", default=os.path.dirname(os.path.abspath(__file__)), help=argparse.SUPPRESS
    )
    a = ap.parse_args(argv)
    if NATIVE and (a.fetch_umu or a.umu_dir or a.no_proton):
        ap.error("--fetch-umu, --umu-dir and --no-proton are for the steamos (Proton) bundle")
    if not NATIVE and (a.migrate or a.no_migrate or a.src or a.take_over_shortcut):
        ap.error("--migrate, --from and --take-over-shortcut are for the linux bundle")
    if (a.migrate or a.no_migrate or a.take_over_shortcut) and a.command != "install":
        ap.error("--migrate, --no-migrate and --take-over-shortcut are taken by install")
    if a.src and a.command not in ("install", "migrate", "take-over-shortcut"):
        ap.error("--from is taken by install, migrate and take-over-shortcut")
    if a.migrate and a.no_migrate:
        ap.error("--migrate or --no-migrate, not both")
    if a.version and a.command != "rollback":
        ap.error("a version is only taken by rollback")
    if a.keep < 1:
        ap.error("--keep must be at least 1")
    # A patch folder installs as a patch, whichever of the two was asked.
    if a.command == "install" and is_patch(a.bundle):
        a.command = "patch"
    if (a.fetch_umu or a.umu_dir or a.no_proton) and a.command not in ("install", "patch"):
        ap.error("--fetch-umu, --umu-dir and --no-proton are taken by install and patch")
    if a.yes and a.command != "patch":
        ap.error("--yes is taken by patch")
    root = Root(a.root)
    vdfs = a.shortcuts_vdf
    try:
        if a.command == "patch":
            if not is_patch(a.bundle):
                raise InstallError("%s is a full bundle, not a patch: run install" % a.bundle)
            cmd_patch(
                Patch(a.bundle),
                root,
                a.keep,
                a.steam,
                a.import_saves,
                host_check,
                bench,
                a.fetch_umu,
                a.umu_dir,
                umu,
                False if a.no_proton else proton,
                a.yes,
            )
        elif a.command == "install":
            src = None
            # Taking the shortcut over moves its launch settings, so it
            # migrates too.
            if a.migrate or a.take_over_shortcut:
                src = proton_source(root, a.src)
            elif NATIVE and not a.no_migrate:
                src = offer_migrate(root, a.src)
            take_over = None
            if a.take_over_shortcut:
                # Before the install, so a running Steam costs no half run.
                if (steam_running or globals()["steam_running"])():
                    raise InstallError(STEAM_OPEN)
                if find_shortcuts(src, vdfs):
                    take_over = (src, vdfs, steam_running)
                else:
                    say(
                        "steam: --take-over-shortcut: no Steam shortcut starts %s; "
                        "adding one instead (--steam)" % src.p(APP)
                    )
                    a.steam = True
            cmd_install(
                Bundle(a.bundle),
                root,
                a.keep,
                a.steam,
                a.import_saves,
                host_check,
                bench,
                a.fetch_umu,
                a.umu_dir,
                umu,
                False if a.no_proton else proton,
                src,
                take_over,
                vdfs,
            )
        elif a.command == "migrate":
            cmd_migrate(root, proton_source(root, a.src), vdfs, bench)
        elif a.command == "take-over-shortcut":
            check_ours(root, installing=False)
            take_over_shortcut(root, proton_source(root, a.src), vdfs, steam_running)
        elif a.command == "rollback":
            cmd_rollback(root, a.version)
        elif a.command == "status":
            cmd_status(root, a.bundle)
        elif a.command == "list":
            cmd_list(root)
        elif a.command == "uninstall":
            cmd_uninstall(root)
    except InstallError as e:
        print("install: " + str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
