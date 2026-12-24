"""Pinned downloads: llvm-mingw and NSIS, each checked against the sha256 in
the game's config/setup-pins.json before anything is unpacked."""

import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

from . import host
from .host import CliError

# The llvm-mingw asset for each host, by OS and arch.
MINGW_ASSETS = {
    ("windows", "x86_64"): "llvm-mingw-{tag}-ucrt-x86_64.zip",
    ("windows", "aarch64"): "llvm-mingw-{tag}-ucrt-aarch64.zip",
    ("linux", "x86_64"): "llvm-mingw-{tag}-ucrt-ubuntu-22.04-x86_64.tar.xz",
    ("linux", "aarch64"): "llvm-mingw-{tag}-ucrt-ubuntu-22.04-aarch64.tar.xz",
    ("macos", "x86_64"): "llvm-mingw-{tag}-ucrt-macos-universal.tar.xz",
    ("macos", "aarch64"): "llvm-mingw-{tag}-ucrt-macos-universal.tar.xz",
}

# A SourceForge /download link sends each host to a mirror picked by its
# location, and one of those can be broken: freefr's certificate expired in
# February 2026 and players in France got it every time. After
# the pinned link fails, the same file is asked for on these mirrors by
# name (SourceForge honours use_mirror). The sha256 guards every source.
SF_DOWNLOAD = re.compile(r"^https://sourceforge\.net/projects/([^/]+)/files/(.+)/download$")
SF_MIRRORS = ("gigenet", "netix", "phoenixnap", "deac-fra")

# What a bad source raises, as opposed to this host's own disk: a full disk
# or a locked file fails the same way on every mirror, so it stops at once.
SOURCE_ERRORS = (
    urllib.error.URLError,
    http.client.HTTPException,
    ssl.SSLError,
    ConnectionError,
    TimeoutError,
)

# Seconds per socket wait (connect, or a read that gets nothing) when the
# caller names none. Without one a stalled mirror hung setup for good.
DEFAULT_TIMEOUT = 60

# curl exit codes that blame the source, not TLS: 6 name not resolved,
# 7 no connection, 22 an HTTP error (--fail), 28 timed out. curl runs
# only after Python failed the certificate check on that same source, so
# any other failure (35 handshake, 60 peer certificate, 58/77/83
# certificate setup, 90/91 pinned key or certificate status, 2 a flag
# this curl lacks, ...) still counts as TLS and keeps the advice.
CURL_SOURCE_EXITS = frozenset((6, 7, 22, 28))

# Too new for an old curl.exe (7.70, Windows 10 before its 2020 updates):
# dropped on a retry when curl calls it unknown.
CURL_REVOKE_FLAG = "--ssl-revoke-best-effort"


def load_pins(path=None):
    """config/setup-pins.json. A game without one (a fresh scaffold made
    offline) gets the command that writes it, not a traceback."""
    path = path or host.g().pins
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except OSError as e:
        raise CliError(
            "no %s (%s): run '%s pins refresh' to write the download hashes"
            % (os.path.relpath(path, host.g().root), e.strerror, host.prog())
        ) from e
    except ValueError as e:
        raise CliError("%s: not JSON (%s); run '%s pins refresh'" % (path, e, host.prog())) from e


def mingw_tag(env=None):
    env = os.environ if env is None else env
    tag = env.get("LLVM_MINGW_TAG") or host.g().m["toolchain"]["llvm_mingw"]
    if not tag:
        raise CliError("game.toml sets no toolchain.llvm_mingw (the windows target needs it)")
    return tag


def mingw_root(env=None):
    """LLVM_MINGW_ROOT, else the pinned tag under third_party/, else ''
    (the toolchain file then searches PATH)."""
    env = os.environ if env is None else env
    if env.get("LLVM_MINGW_ROOT"):
        return os.path.abspath(env["LLVM_MINGW_ROOT"])
    third_party = host.g().third_party
    prefix = "llvm-mingw-%s-" % mingw_tag(env)
    if os.path.isdir(third_party):
        cands = sorted(
            d
            for d in os.listdir(third_party)
            if d.startswith(prefix)
            and not d.endswith(".partial")
            and os.path.isdir(os.path.join(third_party, d))
        )
        if cands:
            return os.path.join(third_party, cands[-1])
    if shutil.which("x86_64-w64-mingw32-clang"):
        return ""
    raise CliError("no llvm-mingw: run '%s setup' (or set LLVM_MINGW_ROOT)" % host.prog())


def mingw_tool(name):
    root = mingw_root()
    return (
        os.path.join(root, "bin", "x86_64-w64-mingw32-" + name + host.exe_suffix())
        if root
        else shutil.which("x86_64-w64-mingw32-" + name)
    )


def mingw_asset_name(tag, os_name=None, arch=None):
    key = (os_name or host.host_os(), arch or host.host_arch())
    if key not in MINGW_ASSETS:
        raise CliError("no llvm-mingw build for %s %s" % key)
    return MINGW_ASSETS[key].format(tag=tag)


def mingw_dir_for(asset):
    """third_party/<asset without its archive extension>."""
    for ext in (".tar.xz", ".zip"):
        if asset.endswith(ext):
            return os.path.join(host.g().third_party, asset[: -len(ext)])
    raise CliError("unknown archive type: %s" % asset)


def sources(url):
    """url, then the other places the same file can come from: for a
    SourceForge /download link, its named mirrors."""
    m = SF_DOWNLOAD.match(url)
    if not m:
        return [url]
    direct = "https://downloads.sourceforge.net/project/%s/%s" % m.groups()
    return [url] + ["%s?use_mirror=%s" % (direct, name) for name in SF_MIRRORS]


def download(url, dest, want_sha256, want_size=None, timeout=None, manual=None):
    """Fetch to dest.part, check the pinned sha256, then rename. A mismatch
    deletes the download: nothing unpinned is ever unpacked or run. A
    source that fails (network, TLS, HTTP or checksum) gives way to the
    next one from sources(); when all fail, the error names each. timeout:
    seconds per socket wait (None: DEFAULT_TIMEOUT). A file already at
    dest with the pinned sha256 is used as is: a player whose host cannot
    fetch it saves it there by hand. manual: what to tell that player
    when every source fails on TLS (None: save the file as dest)."""
    if os.path.isfile(dest) and _pinned(dest, want_sha256, want_size):
        host.say("%s: already here, sha256 verified" % os.path.basename(dest))
        return
    srcs = sources(url)
    failed = []
    for src in srcs:
        try:
            _download_one(src, dest, want_sha256, want_size, timeout)
            return
        except BadSource as e:
            failed.append((src, e))
            if len(srcs) > 1:
                host.say("could not fetch %s: %s" % (src, e.why))
    name = os.path.basename(dest)
    if len(failed) == 1:
        msg = "%s: %s; nothing was unpacked" % (name, failed[0][1].why)
    else:
        msg = "%s: no source worked; nothing was unpacked:\n%s" % (
            name,
            "\n".join("  %s: %s" % (src, e.why) for src, e in failed),
        )
    if all(e.tls for _, e in failed):
        msg += "\n" + tls_advice(url, dest, manual)
    raise CliError(msg)


def tls_advice(url, dest, manual=None):
    """What a player does when no source passes certificate checks: the
    servers serve valid chains, so the cause is on their machine."""
    return (
        "Every source failed the HTTPS certificate check, which usually means "
        "something on this computer:\n"
        "  - the system clock or date is wrong (fix it, then Retry);\n"
        "  - antivirus or firewall HTTPS scanning, or a proxy, replaces the "
        "certificates (turn the scanning off for the build, or trust its "
        "root certificate);\n"
        "  - the root certificates are out of date (on Windows, run Windows Update).\n"
        "Or fetch the file yourself: %s"
        % (
            manual
            or "download %s in a browser, save it as %s, then Retry (its sha256 is still checked)"
            % (url, dest)
        )
    )


def _pinned(path, want_sha256, want_size=None):
    if want_size and os.path.getsize(path) != want_size:
        return False
    return host.sha256_path(path) == want_sha256


class BadSource(Exception):
    """One source failed: the next may serve the file."""

    def __init__(self, why, tls=False):
        super().__init__(why)
        self.why = why
        self.tls = tls  # failed the certificate check, not the network


def cert_error(e):
    """The certificate-verify error inside e (urllib wraps it in a
    URLError), or None."""
    for x in (e, getattr(e, "reason", None)):
        if isinstance(x, ssl.SSLCertVerificationError):
            return x
    return None


def os_curl():
    """Windows' own curl.exe, or None. It verifies with schannel, the OS
    verifier: the Windows certificate store as Windows keeps it, missing
    intermediates fetched on demand, roots an antivirus added to the store.
    Python's ssl instead builds the chain in OpenSSL from the store's
    certificates, and a player's machine where that fails (a stale expired
    cross-sign, an intermediate only Windows would fetch) failed every
    download. Only System32's copy: a curl on PATH (Git's, MSYS2's) may be
    OpenSSL again. None on other hosts: their curl verifies with OpenSSL
    or LibreSSL against a bundle too, so it would add nothing."""
    if host.host_os() != "windows":
        return None
    exe = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "curl.exe")
    return exe if os.path.isfile(exe) else None


def _why(e):
    # An HTTPError's reason drops its status ("Not Found"); its str keeps it.
    if isinstance(e, urllib.error.URLError) and not isinstance(e, urllib.error.HTTPError):
        return e.reason
    return e


def _download_one(url, dest, want_sha256, want_size=None, timeout=None):
    part = dest + ".part"
    timeout = timeout or DEFAULT_TIMEOUT
    host.say("fetching %s" % url)
    req = urllib.request.Request(url, headers={"User-Agent": "%s-setup" % host.prog()})
    try:
        try:
            _urllib_get(req, part, want_size, timeout)
        except SOURCE_ERRORS as e:
            bad = cert_error(e)
            curl = os_curl() if bad else None
            if not curl:
                raise BadSource(_why(e), tls=bool(bad)) from e
            host.say("Python's certificate check failed (%s); retrying with Windows' curl" % bad)
            _curl_get(curl, url, part, want_size, timeout, bad)
        got = host.sha256_path(part)
        if got != want_sha256 or (want_size and os.path.getsize(part) != want_size):
            raise BadSource("checksum mismatch (got %s, pinned %s)" % (got, want_sha256))
        os.replace(part, dest)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise
    host.say("sha256 verified: %s" % got)


def _progress(done, total):
    if host.VIEW and total:
        host.VIEW.progress(done >> 20, max(1, total >> 20))  # MiB


def _urllib_get(req, part, want_size, timeout):
    with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
        hdr = getattr(r, "headers", None)
        total = (int(hdr.get("Content-Length") or 0) if hdr else 0) or want_size or 0
        done = 0
        for chunk in iter(lambda: r.read(1 << 16), b""):
            f.write(chunk)
            done += len(chunk)
            _progress(done, total)


def _curl_get(curl, url, part, want_size, timeout, py_err):
    """url to part through curl; BadSource naming both verifiers when it
    fails. --speed-time aborts a transfer that stalls for timeout seconds,
    the same bound urllib's socket timeout gives; there is no cap on the
    whole transfer, which a slow link may need for llvm-mingw."""
    cmd = [
        curl,
        # First, or curl reads it too late: no %APPDATA%\_curlrc, whose
        # --insecure, proxy, -o or --verbose would change this download.
        "--disable",
        "--globoff",
        "--fail",
        "--silent",
        "--show-error",
        "--location",
        "--proto",
        "=https",
        "--proto-redir",
        "=https",
        "--connect-timeout",
        str(int(timeout)),
        "--speed-limit",
        "1",
        "--speed-time",
        str(int(timeout)),
        # schannel fails closed when the revocation server cannot be
        # reached (behind a proxy, a captive network); the sha256 pin is
        # what vouches for the bytes, so an unknown revocation state is
        # no reason to stop.
        CURL_REVOKE_FLAG,
        "--user-agent",
        "%s-setup" % host.prog(),
        "--output",
        part,
        url,
    ]
    rc, err = _curl_run(cmd, part, want_size, py_err)
    if rc == 2 and "unknown" in err.lower():
        cmd.remove(CURL_REVOKE_FLAG)
        rc, err = _curl_run(cmd, part, want_size, py_err)
    if rc:
        raise BadSource(
            "%s; Windows' curl too: %s" % (py_err, err or "exit %d" % rc),
            tls=rc not in CURL_SOURCE_EXITS,
        )


def _curl_run(cmd, part, want_size, py_err):
    """(exit code, stderr). stderr goes to a temporary file, not a pipe:
    nothing reads it until curl ends, and a full pipe would stall curl."""
    with tempfile.TemporaryFile() as errf:
        try:
            p = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errf
            )
        except OSError as e:
            raise BadSource("%s (curl did not start: %s)" % (py_err, e), tls=True) from e
        try:
            # curl's own timeouts end it; the poll only drives the progress bar.
            while p.poll() is None:
                time.sleep(0.5)
                if os.path.exists(part):
                    _progress(os.path.getsize(part), want_size or 0)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
        errf.seek(0)
        return p.returncode, errf.read().decode("utf-8", "replace").strip()


def _member_ok(name, linkname=None):
    """No absolute paths, no '..', no link leaving the tree (on top of
    tarfile's own data filter)."""
    for n in (name,) + ((linkname,) if linkname else ()):
        n = n.replace("\\", "/")
        if n.startswith("/") or (len(n) > 1 and n[1] == ":"):
            return False
        if ".." in n.split("/"):
            return False
    return True


def check_archive_members(members):
    """members: (name, linkname or None, is_link_relative_to_member_dir)."""
    bad = [m[0] for m in members if not _member_ok(m[0], None)]
    for name, link, rel in members:
        if link is None:
            continue
        target = os.path.normpath(os.path.join(os.path.dirname(name), link)) if rel else link
        if not _member_ok(target.replace(os.sep, "/")):
            bad.append("%s -> %s" % (name, link))
    if bad:
        raise CliError("archive has unsafe members: %s" % ", ".join(bad[:5]))


def extract(archive, dest, strip=1):
    """Unpack into dest, dropping the archive's top folder (strip=1)."""
    os.makedirs(dest, exist_ok=True)
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            check_archive_members([(i.filename, None, False) for i in z.infolist()])
            for i in z.infolist():
                parts = i.filename.replace("\\", "/").split("/")[strip:]
                if not parts or parts == [""]:
                    continue
                out = os.path.join(dest, *parts)
                if i.is_dir():
                    os.makedirs(out, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with z.open(i) as src, open(out, "wb") as f:
                    shutil.copyfileobj(src, f, 1 << 20)
                mode = (i.external_attr >> 16) & 0o777
                if mode:
                    os.chmod(out, mode)
        return
    with tarfile.open(archive) as t:
        members = t.getmembers()
        check_archive_members(
            [(m.name, m.linkname if (m.issym() or m.islnk()) else None, m.issym()) for m in members]
        )
        for m in members:
            parts = m.name.split("/")[strip:]
            if not parts or parts == [""]:
                continue
            m.name = "/".join(parts)
            if m.islnk():
                m.linkname = "/".join(m.linkname.split("/")[strip:])
            # The stdlib's own check on top of ours (no device files, no
            # setuid bits).
            t.extract(m, dest, filter="data")


def fetch_mingw(pins, force=False):
    tag = mingw_tag()
    asset = mingw_asset_name(tag)
    pin = pins["llvm_mingw"]["assets"].get(asset)
    if pins["llvm_mingw"]["tag"] != tag or not pin:
        raise CliError(
            "config/setup-pins.json has no pin for %s (run '%s pins refresh')"
            % (asset, host.prog())
        )
    root = host.g().root
    third_party = host.g().third_party
    dest = mingw_dir_for(asset)
    cc = os.path.join(dest, "bin", "x86_64-w64-mingw32-clang" + host.exe_suffix())
    if not force and os.path.isfile(cc) and host.read_text(os.path.join(dest, ".tag")) == tag:
        host.say("llvm-mingw %s: already installed (%s)" % (tag, os.path.relpath(dest, root)))
        return dest
    os.makedirs(third_party, exist_ok=True)
    arc = os.path.join(third_party, asset)
    download(pin["url"], arc, pin["sha256"], pin.get("size"))
    part = dest + ".partial"
    shutil.rmtree(part, ignore_errors=True)
    extract(arc, part)
    with open(os.path.join(part, ".tag"), "w", encoding="utf-8") as f:
        f.write(tag + "\n")
    shutil.rmtree(dest, ignore_errors=True)
    os.rename(part, dest)
    os.remove(arc)
    host.say("llvm-mingw %s -> %s" % (tag, os.path.relpath(dest, root)))
    return dest


def fetch_nsis(pins, force=False):
    """Windows hosts only: the portable NSIS zip (makensis.exe needs no
    install). Linux and macOS take makensis from the package manager."""
    pin = pins["nsis"]
    third_party = host.g().third_party
    dest = os.path.join(third_party, "nsis-%s" % pin["version"])
    if not force and os.path.isfile(os.path.join(dest, "makensis.exe")):
        host.say("NSIS %s: already installed" % pin["version"])
        return dest
    os.makedirs(third_party, exist_ok=True)
    arc = os.path.join(third_party, "nsis-%s.zip" % pin["version"])
    manual = (
        "download nsis-%s.zip from %s in a browser and unzip it so that %s exists "
        "(or save the zip itself as %s), then Retry"
        % (pin["version"], pin["url"], os.path.join(dest, "makensis.exe"), arc)
    )
    download(pin["url"], arc, pin["sha256"], pin.get("size"), manual=manual)
    part = dest + ".partial"
    shutil.rmtree(part, ignore_errors=True)
    extract(arc, part)
    shutil.rmtree(dest, ignore_errors=True)
    os.rename(part, dest)
    os.remove(arc)
    return dest
