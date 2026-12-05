"""`mods add` and `mods update`: a package from a folder, a zip or a git
URL into the mods folder (drop-in mods D2, D3, D8, D10).

Nothing in a package runs while it is added: a folder is copied, a zip
unpacked (no links, no path that leaves it, size and count caps), a git
URL cloned into <mods-dir>/.cache/git/<id>/ and the commit's files copied
without .git/. The copy is checked before it takes the package's place,
so a refused package leaves the mods folder as it was.
"""

import os
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile

from ..host import CliError, Refusal
from . import manifest as mm

# Zip caps beyond the package's own (D10): the unpacked total, so a
# decompression bomb stops before it fills the disk.
MAX_ZIP_TOTAL = 64 << 20

# A clone's size on disk, history included: the download stops past it.
MAX_CLONE = 256 << 20
# A git command's wall clock: a server that trickles stops here.
GIT_TIMEOUT = 600

URL_SCHEMES = ("https://", "ssh://", "file://")
_SCP_RE = re.compile(r"^[A-Za-z0-9._-]+@[A-Za-z0-9.-]+:[^/\\].*$")


def kind_of(arg):
    """'git', 'zip' or 'path' for what `mods add` was given; Refusal for a
    URL with a scheme it does not take. A file or folder that exists is
    taken by its whole name ('#' in an archive's name is no ref)."""
    if os.path.exists(arg):
        return "zip" if arg.lower().endswith(".zip") and os.path.isfile(arg) else "path"
    base, _, ref = arg.partition("#")
    if base.startswith("-") or ref.startswith("-"):
        raise Refusal("%s: a source or a ref does not start with '-'" % arg, "url_scheme")
    if _SCP_RE.match(base) or base.startswith(URL_SCHEMES):
        return "git"
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", base) or base.startswith("ext::"):
        raise Refusal(
            "%s: only https://, ssh:// (or user@host:path) and file:// URLs are taken; "
            "a plain-text git:// or http:// one could be changed on the way" % base,
            "url_scheme",
        )
    if base.lower().endswith(".zip") and os.path.isfile(base):
        return "zip"
    return "path"


def split_ref(arg):
    """(url, ref or "") from URL#REF."""
    url, _, ref = arg.partition("#")
    return url, ref


# ── copies ───────────────────────────────────────────────────────────────


def folder_problems(src, mods_dir):
    """What refuses a folder before a byte of it is copied: the zip caps
    (file count, size, total), links, and a folder that holds the mods
    folder (the copy would go into itself)."""
    real = os.path.realpath(src)
    md = os.path.realpath(mods_dir)
    if md == real or md.startswith(real.rstrip(os.sep) + os.sep):
        return ["%s holds the mods folder (%s)" % (src, mods_dir)]
    out, total, files = [], 0, 0
    for d, dirs, names in os.walk(src):
        rel_d = os.path.relpath(d, src)
        if rel_d == ".":
            dirs[:] = [x for x in dirs if x != ".git"]
        for x in list(dirs):
            if os.path.islink(os.path.join(d, x)):
                out.append("%s: a link; a package holds no links" % os.path.join(rel_d, x))
                dirs.remove(x)
        for n in names:
            pth = os.path.join(d, n)
            rel = os.path.normpath(os.path.join(rel_d, n)).replace(os.sep, "/")
            if os.path.islink(pth):
                out.append("%s: a link; a package holds no links" % rel)
                continue
            files += 1
            size = os.lstat(pth).st_size
            if size > mm.MAX_FILE:
                out.append("%s: %d bytes, over the 1 MiB a package file may have" % (rel, size))
            total += size
        if files > mm.MAX_FILES or total > MAX_ZIP_TOTAL or len(out) > 20:
            break
    if files > mm.MAX_FILES:
        out.append("over %d files, the most a package may have" % mm.MAX_FILES)
    if total > MAX_ZIP_TOTAL:
        out.append("over %d bytes, the most a package may have" % MAX_ZIP_TOTAL)
    return out


def copy_folder(src, dst):
    """src's files into dst, .git/ left out (folder_problems ran first)."""

    def ignore(d, names):
        return [".git"] if os.path.samefile(d, src) and ".git" in names else []

    shutil.copytree(src, dst, symlinks=True, ignore=ignore)


def _zip_problems(z):
    out, total, files = [], 0, 0
    for info in z.infolist():
        name = info.filename
        mode = (info.external_attr >> 16) & 0o170000
        if mode == stat.S_IFLNK:
            out.append("%s: a link; a package holds no links" % name)
            continue
        parts = re.split(r"[\\/]+", name)
        if (
            name.startswith(("/", "\\"))
            or re.match(r"^[A-Za-z]:", name)
            or ".." in parts
            or "\0" in name
        ):
            out.append("%s: a path that leaves the package" % name)
            continue
        if info.is_dir():
            continue
        files += 1
        if info.file_size > mm.MAX_FILE:
            out.append(
                "%s: %d bytes, over the 1 MiB a package file may have" % (name, info.file_size)
            )
        total += info.file_size
    if files > mm.MAX_FILES:
        out.append("%d files, over the %d a package may have" % (files, mm.MAX_FILES))
    if total > MAX_ZIP_TOTAL:
        out.append("%d bytes unpacked, over the %d a package may have" % (total, MAX_ZIP_TOTAL))
    return out


def unpack_zip(path, dst):
    """The zip's package into dst: its one top folder's contents when it
    has one with mod.toml, else its top. Refusal, writing nothing, on a
    link, an escaping path or a cap."""
    try:
        z = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise CliError("%s: not a zip (%s)" % (path, e)) from e
    with z:
        probs = _zip_problems(z)
        if probs:
            raise Refusal("%s: refused:\n  %s" % (path, "\n  ".join(probs)), "check")
        names = [i.filename.replace("\\", "/") for i in z.infolist()]
        prefix = ""
        if mm.FILE not in names:
            tops = {n.split("/", 1)[0] for n in names if n.strip("/")}
            if len(tops) == 1 and (next(iter(tops)) + "/" + mm.FILE) in names:
                prefix = next(iter(tops)) + "/"
        os.makedirs(dst)
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            if not name.startswith(prefix) or info.is_dir():
                continue
            rel = name[len(prefix) :]
            if not rel or rel.split("/", 1)[0] == ".git":
                continue
            out = os.path.join(dst, *rel.split("/"))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as fi, open(out, "wb") as fo:
                shutil.copyfileobj(fi, fo)


def _size(path):
    total = 0
    for d, _dirs, names in os.walk(path):
        for n in names:
            try:
                total += os.lstat(os.path.join(d, n)).st_size
            except OSError:
                pass
    return total


def _git(args, cwd=None, cap_dir=None):
    """git with only the transports `mods add` takes, no prompt and no
    hooks of the clone's. With cap_dir, git is stopped when that folder
    grows past MAX_CLONE."""
    env = dict(os.environ)
    env["GIT_ALLOW_PROTOCOL"] = "https:ssh:file"
    env["GIT_TERMINAL_PROMPT"] = "0"
    cmd = ["git", "-c", "protocol.ext.allow=never", "-c", "core.hooksPath=" + os.devnull]
    import time

    # Output to files, not pipes: a chatty git never blocks on a full pipe
    # while it is polled.
    with tempfile.TemporaryFile() as fo, tempfile.TemporaryFile() as fe:
        try:
            pr = subprocess.Popen(cmd + list(args), cwd=cwd, env=env, stdout=fo, stderr=fe)
        except OSError as e:
            raise CliError("git: %s (is git installed?)" % (e.strerror or e)) from e
        over = late = False
        end = time.monotonic() + GIT_TIMEOUT
        while True:
            try:
                pr.wait(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if cap_dir is not None and _size(cap_dir) > MAX_CLONE:
                    over = True
                elif time.monotonic() > end:
                    late = True
                if over or late:
                    pr.kill()
                    pr.wait()
                    break
        fo.seek(0)
        fe.seek(0)
        out = fo.read().decode("utf-8", "replace")
        err = fe.read().decode("utf-8", "replace")
    if late:
        raise CliError("git %s: no end after %d s" % (args[0], GIT_TIMEOUT))
    if over or (cap_dir is not None and _size(cap_dir) > MAX_CLONE):
        raise Refusal(
            "git %s: the clone passed %d MiB, the most a package's may take"
            % (args[0], MAX_CLONE >> 20),
            "too_large",
        )
    r = subprocess.CompletedProcess(pr.args, pr.returncode, out, err)
    if r.returncode:
        raise CliError(
            "git %s: %s" % (" ".join(args[:2]), (r.stderr or r.stdout).strip() or "failed")
        )
    return r.stdout.strip()


def clone(url, ref, cache):
    """A checkout of url at ref (its default branch for "") in cache;
    returns the commit."""
    if os.path.isdir(os.path.join(cache, ".git")):
        _git(["remote", "set-url", "origin", url], cwd=cache)
        _git(["fetch", "--quiet", "--tags", "--force", "origin"], cwd=cache, cap_dir=cache)
    else:
        if os.path.exists(cache):
            shutil.rmtree(cache)
        os.makedirs(cache)
        _git(
            ["clone", "--quiet", "--no-checkout", "--no-recurse-submodules", "--", url, cache],
            cap_dir=cache,
        )
    target = ref or "origin/HEAD"
    try:
        commit = (
            _git(["rev-parse", "--verify", "--quiet", "origin/%s^{commit}" % ref], cwd=cache)
            if ref
            else ""
        )
    except CliError:
        commit = ""
    if not commit:
        commit = _git(["rev-parse", "--verify", "%s^{commit}" % target], cwd=cache)
    _git(["checkout", "--quiet", "--force", "--detach", commit], cwd=cache)
    _git(["clean", "-q", "-f", "-d", "-x"], cwd=cache)
    return commit


def copy_checkout(cache, dst):
    """The commit's files (git ls-files), without .git/; links kept as
    links for the check to name."""
    files = _git(["ls-files", "-z"], cwd=cache).split("\0")
    os.makedirs(dst)
    for rel in files:
        if not rel:
            continue
        src = os.path.join(cache, *rel.split("/"))
        out = os.path.join(dst, *rel.split("/"))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if os.path.islink(src):
            os.symlink(os.readlink(src), out)
        else:
            shutil.copyfile(src, out)


# ── into the mods folder ─────────────────────────────────────────────────


def staging(mods_dir):
    """A fresh folder inside the mods folder for a package on its way in
    (same volume, so it is renamed into place)."""
    tmp = os.path.join(mods_dir, ".cache", "tmp")
    os.makedirs(tmp, exist_ok=True)
    return tempfile.mkdtemp(prefix="add-", dir=tmp)


def fetch(arg, mods_dir, cached=None):
    """(staged package folder, origin, source, ref, commit) for `mods add
    ARG`. The folder is inside a temporary one of the mods folder; the
    caller checks it and moves it, or removes it. cached: a kept clone
    (`mods update`) to fetch into instead of cloning again."""
    kind = kind_of(arg)
    tmp = staging(mods_dir)
    dst = os.path.join(tmp, "pkg")
    try:
        if kind == "path":
            src = os.path.abspath(os.path.expanduser(arg))
            if not os.path.isdir(src):
                raise CliError("%s: not a folder, a .zip or a URL" % arg)
            probs = folder_problems(src, mods_dir)
            if probs:
                raise Refusal("%s: refused:\n  %s" % (arg, "\n  ".join(probs)), "check")
            copy_folder(src, dst)
            return dst, "path", src, "", ""
        if kind == "zip":
            src = os.path.abspath(arg)
            unpack_zip(src, dst)
            return dst, "zip", src, "", ""
        url, ref = split_ref(arg)
        work = os.path.join(tmp, "clone")
        if cached and os.path.isdir(os.path.join(cached, ".git")):
            shutil.copytree(cached, work, symlinks=True)
        commit = clone(url, ref, work)
        copy_checkout(work, dst)
        return dst, "git", url, ref, commit
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def keep_clone(staged, mods_dir, mid):
    """After a git add: the clone kept as <mods-dir>/.cache/git/<id>/, for
    `mods update`."""
    work = os.path.join(os.path.dirname(staged), "clone")
    if not os.path.isdir(work):
        return
    cache = os.path.join(mods_dir, ".cache", "git", mid)
    if os.path.exists(cache):
        shutil.rmtree(cache)
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    os.replace(work, cache)


def discard(staged):
    shutil.rmtree(os.path.dirname(staged), ignore_errors=True)


def install(staged, mods_dir, mid):
    """The staged package into <mods-dir>/<id>, replacing what is there."""
    final = os.path.join(mods_dir, mid)
    old = None
    if os.path.exists(final):
        old = final + ".old"
        if os.path.exists(old):
            shutil.rmtree(old)
        os.replace(final, old)
    os.replace(staged, final)
    if old:
        shutil.rmtree(old, ignore_errors=True)
    discard(staged)
    return final


def file_list(root):
    out = []
    for d, dirs, files in os.walk(root):
        rel_d = os.path.relpath(d, root).replace(os.sep, "/")
        dirs[:] = sorted(x for x in dirs if not (rel_d == "." and x == ".git"))
        for f in sorted(files):
            out.append(f if rel_d == "." else rel_d + "/" + f)
    return sorted(out)
