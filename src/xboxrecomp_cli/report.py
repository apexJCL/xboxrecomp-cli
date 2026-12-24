"""`<game> report inspect` and `<game> report replay` (openspec change
pad-recording-ui, R6): a bug report the in-game menu exported (a stored
zip of xbr-report.toml, the recordings under pad/ and the saves under
hdd/), read as the game reads it, then its recordings played from boot on
its saves.

The zip and manifest rules mirror the toolkit's saves_zip.c (sz_read,
sz_name_ok, report_manifest_parse, report_zip_check) and the re-sign
mirrors saves_sign.c (saves_resign_archive, saves_resign_lines), refusals
in the game's words: inspect says what the game would, and replay never
extracts what the game would refuse. Entries are read from the zip's own
bytes, never through zipfile's extractall."""

import os
import re
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import time
import zlib

from . import pad_script as P

SZ_MAX_ZIP = 64 << 20
SZ_MAX_ENTRIES = 4096
SZ_MAX_FILE = 16 << 20
SZ_MAX_TOTAL = 64 << 20
SZ_MAX_DEPTH = 8
SZ_NAME_MAX = 42
SZ_PATH_MAX = 384
SZ_MANIFEST_MAX = 4096
SZ_REPORT = "xbr-report.toml"
REPORT_FORMAT = 1
REPORT_CHAIN_MAX = 8
REPORT_PAD_MAX = 4 << 20
REPORT_PAD_DIR = "pad/"
TREE_UDATA, TREE_TDATA = 1, 2
RESIGN_MAX_SAVES = 64
KEYS_HERE = "zero"  # kernel_keys.c: a build's keys id while they are zero

SAID_RESIGNED = "re-signed for this build; it may not load on the console it came from"
SAID_SKIPPED = "skipped: this game's non-roamable (console-locked) saves aren't supported yet"
SAID_MARK = "re-signed (keys differed)"
SAID_WITHOUT = "the replay runs without the skipped saves"
KEPT, RESIGNED, SKIPPED = "kept", "resigned", "skipped"

REPLAY_SECS = 600


class ReportError(ValueError):
    """The game would refuse the zip; str() is its reason."""


class Entry:
    __slots__ = ("name", "is_dir", "data", "size", "crc")

    def __init__(self, name, is_dir, data, crc):
        self.name = name
        self.is_dir = is_dir
        self.data = data
        self.size = len(data)
        self.crc = crc


# ---- the zip (saves_zip.c sz_read) ----


def _utf8_seq(b, i):
    c = b[i]
    if c < 0x80:
        return 1
    if 0xC2 <= c <= 0xDF:
        n, cp = 2, c & 0x1F
    elif 0xE0 <= c <= 0xEF:
        n, cp = 3, c & 0x0F
    elif 0xF0 <= c <= 0xF4:
        n, cp = 4, c & 0x07
    else:
        return 0
    for k in range(1, n):
        if i + k >= len(b) or b[i + k] & 0xC0 != 0x80:
            return 0
        cp = cp << 6 | (b[i + k] & 0x3F)
    if (n == 3 and cp < 0x800) or (n == 4 and not 0x10000 <= cp <= 0x10FFFF):
        return 0
    if 0xD800 <= cp <= 0xDFFF:
        return 0
    return n


def _reserved(c):
    stem = c.split(b".", 1)[0]
    if len(stem) == 3 and stem.lower() in (b"con", b"prn", b"aux", b"nul"):
        return True
    return len(stem) == 4 and stem[3:4] in b"123456789" and stem[:3].lower() in (b"com", b"lpt")


def name_ok(name):
    """sz_name_ok over a name's bytes: None, or why the game refuses it."""
    if isinstance(name, str):
        name = name.encode("utf-8")
    if not name:
        return "an empty name"
    if name[:1] == b"/":
        return "an absolute path"
    depth, p = 0, 0
    while p < len(name):
        n = 0
        while p + n < len(name) and name[p + n] != 0x2F:
            ch = name[p + n]
            if ch < 0x20 or ch == 0x7F:
                return "a control character in a name"
            if ch == 0x5C:
                return "a backslash in a name"
            if ch == 0x3A:
                return "a drive letter or ':' in a name"
            if ch in b'*?"<>|':
                return "a character Windows refuses in a name"
            k = _utf8_seq(name, p + n)
            if not k:
                return "a name that is not UTF-8"
            n += k
        c = name[p : p + n]
        if n == 0:
            return "an empty folder name"
        if c in (b".", b".."):
            return "a '.' or '..' folder"
        if n > SZ_NAME_MAX:
            return "a name over 42 bytes"
        if c[-1:] in (b".", b" "):
            return "a name ending in a dot or space"
        if _reserved(c):
            return "a Windows device name"
        depth += 1
        if depth > SZ_MAX_DEPTH:
            return "folders nested too deep"
        p += n + 1
    return None


def _fold(name):
    n = name.encode("utf-8")
    return (n[:-1] if n.endswith(b"/") else n).lower()


def sz_read(z):
    """The zip's entries, every rule of the game's reader applied: stored
    or deflated (inflated to exactly the declared size, nothing after the
    stream), no links, no encryption, names any host can make, local
    headers agreeing with the index, checksums, no shared bytes, no two
    names one case-folding host takes as one. ReportError otherwise."""
    u16 = lambda o: struct.unpack_from("<H", z, o)[0]  # noqa: E731
    u32 = lambda o: struct.unpack_from("<I", z, o)[0]  # noqa: E731
    n = len(z)
    if n > SZ_MAX_ZIP:
        raise ReportError("This zip is over 64 MiB, too big for saves")
    if n < 22:
        raise ReportError("This is not a zip file")
    eocd = None
    k = n - 22
    while k >= 0 and n - k <= 22 + 0xFFFF:
        if u32(k) == 0x06054B50 and k + 22 + u16(k + 20) == n:
            eocd = k
            break
        k -= 1
    if eocd is None:
        raise ReportError("This is not a zip file")
    count, cd_size, cd_off = u16(eocd + 10), u32(eocd + 12), u32(eocd + 16)
    if u16(eocd + 4) or u16(eocd + 6) or u16(eocd + 8) != count:
        raise ReportError("This zip is split into parts")
    if count == 0xFFFF or cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
        raise ReportError("This zip uses zip64, which saves never need")
    if count > SZ_MAX_ENTRIES:
        raise ReportError("This zip has too many files for saves")
    if cd_off > eocd or cd_size > eocd - cd_off:
        raise ReportError("This zip is damaged (its index is out of place)")
    out, spans, total, p = [], [], 0, cd_off
    for _ in range(count):
        if p + 46 > cd_off + cd_size or u32(p) != 0x02014B50:
            raise ReportError("This zip is damaged (its index is cut short)")
        flags, method = u16(p + 8), u16(p + 10)
        csize, usize = u32(p + 20), u32(p + 24)
        nl, xl, cl = u16(p + 28), u16(p + 30), u16(p + 32)
        attr, lo = u32(p + 38), u32(p + 42)
        if p + 46 + nl + xl + cl > cd_off + cd_size:
            raise ReportError("This zip is damaged (its index is cut short)")
        raw = z[p + 46 : p + 46 + nl]
        if not nl or nl >= SZ_PATH_MAX or b"\0" in raw:
            raise ReportError("This zip has a file name saves cannot have")
        shown = shown_text(raw.decode("utf-8", "replace"))
        if flags & 0x41:
            raise ReportError("This zip is encrypted (%s)" % shown)
        if method not in (0, 8):
            raise ReportError("This zip is compressed (%s); export it again from the menu" % shown)
        if (method == 0 and csize != usize) or 0xFFFFFFFF in (usize, csize, lo):
            raise ReportError("This zip is damaged (%s)" % shown)
        why = name_ok(raw)
        if why:
            raise ReportError("This zip has %s (%s)" % (why, shown))
        is_dir = raw.endswith(b"/")
        if u16(p + 4) >> 8 == 3:
            kind = (attr >> 16) & 0o170000
            if kind and kind not in (0o100000, 0o040000):
                raise ReportError("This zip holds a link or a special file (%s)" % shown)
            if kind == 0o040000 and not is_dir:
                raise ReportError("This zip is damaged (%s)" % shown)
        if is_dir and usize:
            raise ReportError("This zip is damaged (%s)" % shown)
        if usize > SZ_MAX_FILE:
            raise ReportError("A file in this zip is over 16 MiB (%s)" % shown)
        total += usize
        if total > SZ_MAX_TOTAL:
            raise ReportError("This zip holds over 64 MiB, too much for saves")
        damaged = ReportError("This zip is damaged (%s)" % shown)
        if lo + 30 > cd_off or u32(lo) != 0x04034B50:
            raise damaged
        ln, lx = u16(lo + 26), u16(lo + 28)
        data = lo + 30 + ln + lx
        lflags = u16(lo + 6)
        if (
            ln != nl
            or z[lo + 30 : lo + 30 + nl] != raw
            or u16(lo + 8) != method
            or lflags & 0x41
            or data > cd_off
            or csize > cd_off - data
        ):
            raise damaged
        # a data-descriptor entry may leave the local sizes and CRC zero
        if not lflags & 0x08 or u32(lo + 14) or u32(lo + 18):
            if u32(lo + 14) != u32(p + 16) or u32(lo + 18) != csize or u32(lo + 22) != usize:
                raise damaged
        if method == 8:
            # bounded by the declared size (already within the caps): a
            # stream that is longer, shorter, cut short or followed by more
            # bytes is damaged, as in the game
            d = zlib.decompressobj(-15)
            try:
                body = d.decompress(bytes(z[data : data + csize]), usize + 1)
            except zlib.error:
                raise damaged from None
            if len(body) != usize or not d.eof or d.unused_data:
                raise damaged
        else:
            body = bytes(z[data : data + usize])
        crc = u32(p + 16)
        if zlib.crc32(body) != crc:
            raise ReportError("This zip is damaged (bad checksum in %s)" % shown)
        out.append(Entry(shown, is_dir, body, crc))
        spans.append((lo, data + csize))
        p += 46 + nl + xl + cl
    spans.sort()
    for i in range(1, len(spans)):
        if spans[i][0] < spans[i - 1][1]:
            raise ReportError("This zip is damaged (entries overlap)")
    order = sorted(out, key=lambda e: _fold(e.name))
    for i in range(1, len(order)):
        if _fold(order[i].name) == _fold(order[i - 1].name):
            raise ReportError("This zip has the same name twice (%s)" % order[i].name)
    return out


def find(entries, name):
    return next((e for e in entries if e.name == name), None)


# ---- the manifests ----


def _blank(c):
    return c in b" \t"


def _parse_value(v):
    """parse_value: ("s", bytes) or ("u", int), or None."""
    if v[:1] == b'"':
        out, i = bytearray(), 1
        while i < len(v) and v[i] != 0x22:
            if v[i] == 0x5C and i + 1 < len(v):
                i += 1
            if len(out) + 1 >= 128:
                return None
            out.append(v[i])
            i += 1
        if i >= len(v):
            return None
        rest = v[i + 1 :].lstrip(b" \t")
        if rest and rest[:1] != b"#":
            return None
        return ("s", bytes(out))
    m = re.match(rb"[0-9]+", v)
    if not m:
        return None
    u = int(m.group())
    if u > 0xFFFFFFFFFFFFFFFF:
        return None
    rest = v[m.end() :].lstrip(b" \t")
    if rest and rest[:1] != b"#":
        return None
    return ("u", u)


def _cstr(b, size):
    """snprintf into a char[size]: size - 1 bytes kept."""
    return b[: size - 1].decode("utf-8", "replace")


def saves_manifest_parse(text):
    """saves_manifest_parse: the shared keys as a dict, or ReportError
    with the reason (the caller prefixes it)."""
    m = {"format": 0, "kind": "", "title_id": 0, "title": "", "created": "", "keys": ""}
    m.update(files=0, bytes=0, toolkit="")
    seen = 0
    for line in text.split(b"\n"):
        if line.endswith(b"\r"):
            line = line[:-1]
        line = line.lstrip(b" \t")
        if not line or line[:1] == b"#":
            continue
        k = re.match(rb"[^= \t]*", line).group()
        rest = line[len(k) :].lstrip(b" \t")
        if rest[:1] != b"=":
            raise ReportError("a line that is not key = value")
        val = _parse_value(rest[1:].lstrip(b" \t"))
        if val is None:
            raise ReportError("a value it cannot read")
        t, v = val
        if k == b"format" and t == "u" and v < 1000:
            m["format"], seen = v, seen | 1
        elif k == b"kind" and t == "s":
            m["kind"], seen = _cstr(v, 16), seen | 2
        elif k == b"title_id" and t == "s":
            if not re.fullmatch(rb"[0-9a-fA-F]{8}", v):
                raise ReportError("a bad title_id")
            m["title_id"], seen = int(v, 16), seen | 4
        elif k == b"title" and t == "s":
            m["title"] = _cstr(v, 96)
        elif k == b"created" and t == "s":
            m["created"] = _cstr(v, 32)
        elif k == b"keys" and t == "s":
            m["keys"], seen = _cstr(v, 48), seen | 8
        elif k == b"files" and t == "u" and v <= SZ_MAX_ENTRIES:
            m["files"], seen = v, seen | 16
        elif k == b"bytes" and t == "u" and v <= SZ_MAX_TOTAL:
            m["bytes"], seen = v, seen | 32
        elif k == b"toolkit" and t == "s":
            m["toolkit"] = _cstr(v, 64)
        elif k in (b"format", b"kind", b"title_id", b"keys", b"files", b"bytes"):
            raise ReportError("a value of the wrong type")
    if seen & 63 != 63:
        raise ReportError("a required key missing")
    return m


def _read_qstr(v, size):
    """read_qstr: (bytes, the rest after the closing quote), or None."""
    if v[:1] != b'"':
        return None
    out, i = bytearray(), 1
    while i < len(v) and v[i] != 0x22:
        if v[i] == 0x5C and i + 1 < len(v):
            i += 1
        if len(out) + 1 >= size:
            return None
        out.append(v[i])
        i += 1
    if i >= len(v):
        return None
    return bytes(out), v[i + 1 :]


def _line_done(v):
    v = v.lstrip(b" \t")
    return not v or v[:1] == b"#"


class Manifest:
    def __init__(self):
        self.s = {}
        self.game = self.host_os = self.note = ""
        self.chain = []


def report_manifest_parse(text):
    """report_manifest_parse: game, host_os, note and chain here, every
    other line to the saves manifest's parser."""
    if len(text) > SZ_MANIFEST_MAX:
        raise ReportError("too many lines")
    m, rest, chain = Manifest(), bytearray(), False
    sizes = {b"game": 64, b"host_os": 32, b"note": 256}
    # Lines end at "\n" only, as in C (saves_zip.c): a lone "\r" is text.
    for line in re.findall(rb"[^\n]*\n|[^\n]+", text):
        le = line[:-1] if line.endswith(b"\n") else line
        k = le.lstrip(b" \t")
        key = re.match(rb"[^= \t]*", k).group()
        v = k[len(key) :].lstrip(b" \t")
        if v[:1] == b"=":
            v = v[1:]
        v = v.lstrip(b" \t")
        if v.endswith(b"\r"):
            v = v[:-1]
        if key in sizes:
            got = _read_qstr(v, sizes[key])
            if not got or not _line_done(got[1]):
                raise ReportError("a value it cannot read")
            s = bytes(c for c in got[0] if c >= 0x20 and c != 0x7F)
            setattr(m, key.decode(), s.decode("utf-8", "replace"))
        elif key == b"chain":
            if v[:1] != b"[":
                raise ReportError("a chain that is not a list")
            v, m.chain = v[1:], []
            while True:
                v = v.lstrip(b" \t")
                if v[:1] == b"]" and not m.chain:
                    break
                if len(m.chain) == REPORT_CHAIN_MAX:
                    raise ReportError("a chain of more than 8 recordings")
                got = _read_qstr(v, SZ_PATH_MAX)
                if not got:
                    raise ReportError("a chain it cannot read")
                m.chain.append(got[0].decode("utf-8", "replace"))
                v = got[1].lstrip(b" \t")
                if v[:1] == b",":
                    v = v[1:]
                    continue
                if v[:1] == b"]":
                    break
                raise ReportError("a chain it cannot read")
            if not _line_done(v[1:]):
                raise ReportError("a chain it cannot read")
            chain = True
        else:
            rest += line
    m.s = saves_manifest_parse(bytes(rest))
    if not chain or not m.chain:
        raise ReportError("no chain")
    return m


def shown_text(s):
    """Text from a zip, safe for the terminal: control bytes and ESC
    sequences shown as "?"."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", "?", s)


def report_pad_file(entry):
    """The file name a chain entry imports as: "pad/<pos>-" taken off."""
    s = entry[len(REPORT_PAD_DIR) :] if entry.startswith(REPORT_PAD_DIR) else entry
    m = re.match(r"[0-9]+-", s)
    return s[m.end() :] if m and len(s) > m.end() else s


def saves_zip_rest(name, tid):
    """(the path below hdd/<tree>/<tid>/, the tree), or (None, 0)."""
    if not name.startswith("hdd/"):
        return None, 0
    name = name[4:]
    if name.startswith("UDATA/"):
        tree = TREE_UDATA
    elif name.startswith("TDATA/"):
        tree = TREE_TDATA
    else:
        return None, 0
    name = name[6:]
    t = "%08x" % tid
    if name[:8].encode("utf-8").lower() != t.encode() or name[8:9] != "/":
        return None, 0
    return name[9:], tree


def report_zip_check(entries, tid):
    """report_zip_check: (Manifest, trees), or ReportError."""
    me = find(entries, SZ_REPORT)
    if not me or me.is_dir:
        raise ReportError("This zip is not a bug report (no %s)" % SZ_REPORT)
    if me.size > SZ_MANIFEST_MAX:
        raise ReportError("This zip's %s is too big" % SZ_REPORT)
    try:
        m = report_manifest_parse(me.data)
    except ReportError as e:
        raise ReportError("This zip's %s has %s" % (SZ_REPORT, e)) from None
    if m.s["kind"] != "report":
        raise ReportError('This zip is not a bug report (kind "%s")' % m.s["kind"])
    if m.s["format"] > REPORT_FORMAT:
        raise ReportError("This report comes from a newer build; update the game first")
    if m.s["format"] < 1:
        raise ReportError("This zip's %s has a bad format" % SZ_REPORT)
    if m.s["title_id"] != tid:
        raise ReportError("This report is for another game (title %08x)" % m.s["title_id"])
    for i, c in enumerate(m.chain):
        e = find(entries, c)
        if not c.startswith(REPORT_PAD_DIR) or not e or e.is_dir:
            raise ReportError(
                "This report's chain names a recording it does not hold (%s)" % shown_text(c)
            )
        if c in m.chain[:i]:
            raise ReportError("This report's chain names %s twice" % shown_text(c))
    for e in entries:
        if not e.name.startswith(REPORT_PAD_DIR):
            continue
        rest = e.name[len(REPORT_PAD_DIR) :]
        if e.is_dir:
            if rest:
                raise ReportError("This report holds a folder inside pad/ (%s)" % e.name)
            continue
        if "/" in rest or len(rest.encode()) < 5 or not rest.endswith(".pad"):
            raise ReportError(
                "This report holds a file in pad/ that is not a recording (%s)" % e.name
            )
        if len(report_pad_file(e.name).encode()) < 5:
            raise ReportError("This report holds a recording with no name (%s)" % e.name)
        if e.size > REPORT_PAD_MAX:
            raise ReportError("This report's %s is over 4 MB" % e.name)
        if e.name not in m.chain:
            raise ReportError("This report holds %s, which its chain does not name" % e.name)
    trees, files, size = 0, 0, 0
    for e in entries:
        if e is me or e.name.startswith(REPORT_PAD_DIR):
            continue
        if e.is_dir and e.name in ("hdd/", "hdd/UDATA/", "hdd/TDATA/"):
            continue
        rest, tree = saves_zip_rest(e.name, tid)
        if rest is None:
            raise ReportError("This zip holds a file outside the game's saves (%s)" % e.name)
        trees |= tree
        if not e.is_dir:
            if not rest:
                raise ReportError("This zip is damaged (%s)" % e.name)
            files += 1
            size += e.size
    if files != m.s["files"] or size != m.s["bytes"]:
        raise ReportError(
            "This report is incomplete (its file count does not match %s)" % SZ_REPORT
        )
    return m, trees


# ---- saves under other console keys (saves_sign.c) ----


def _save_of(e, tid):
    """(rest below the title folder, sid lower-cased... as written, tree)."""
    rest, tree = saves_zip_rest(e.name, tid)
    if rest is None or tree != TREE_UDATA or "/" not in rest:
        return rest, "", tree
    return rest, rest.split("/", 1)[0][:SZ_NAME_MAX], tree


class Resign:
    """saves_resign_archive's result: entries (what goes in), trees, the
    saves [(sid, verdict, why)] and err (None of them can go in)."""

    def __init__(self):
        self.entries = []
        self.trees = 0
        self.saves = []
        self.err = None

    def lines(self, with_why=True):
        """saves_resign_lines."""
        out = []
        for sid, verdict, why in self.saves[:RESIGN_MAX_SAVES]:
            if verdict == RESIGNED:
                out.append("%s: %s [%s]" % (sid, SAID_RESIGNED, SAID_MARK))
            elif verdict == SKIPPED and with_why and why:
                out.append("%s: %s (%s)" % (sid, SAID_SKIPPED, why))
            elif verdict == SKIPPED:
                out.append("%s: %s" % (sid, SAID_SKIPPED))
        if len(self.saves) > RESIGN_MAX_SAVES:
            out.append("and %d more" % (len(self.saves) - RESIGN_MAX_SAVES))
        if any(v == SKIPPED for _, v, _ in self.saves):
            out.append(SAID_WITHOUT)
        return out


def resign_archive(entries, tid, trees, cfg):
    """Each save of entries re-signed for this build or skipped, as the
    game does when the report's keys are not its own: a save no recipe
    matches is skipped, never written unsigned (the runtime's rule, which
    the replay follows). cfg: saves.importer.Config."""
    from .saves import importer

    r = Resign()
    r.trees = trees
    slots, order = {}, []
    mode = cfg.signing if cfg.signing in ("none", "resign") else ""
    for e in entries:
        rest, sid, _ = _save_of(e, tid)
        if rest is None or not sid:
            continue
        key = sid.lower()
        if key not in slots:
            verdict = {"none": KEPT, "resign": RESIGNED}.get(mode, SKIPPED)
            why = "" if mode else "this build has no saves-signing.toml that says how"
            slots[key] = {"sid": sid, "verdict": verdict, "why": why, "matched": False}
            order.append(key)
        s = slots[key]
        if mode != "resign" or e.is_dir:
            continue
        recipes = importer.recipes_for(cfg, rest)
        if not recipes:
            continue
        s["matched"] = True
        for rc in recipes:
            why = ""
            if rc.get("key", "roamable") != "roamable":
                why = "its recipe is console-locked"
            elif rc["size"] != e.size:
                why = "%.40s is %u bytes, not %u" % (rest[len(sid) + 1 :], e.size, rc["size"])
            if why and s["verdict"] != SKIPPED:
                s["verdict"], s["why"] = SKIPPED, why
    left = 0
    for key in order:
        s = slots[key]
        if s["verdict"] == RESIGNED and not s["matched"]:
            s["verdict"], s["why"] = SKIPPED, "no recipe matches its files"
        if s["verdict"] != SKIPPED:
            left += 1
    r.saves = [(slots[k]["sid"], slots[k]["verdict"], slots[k]["why"]) for k in order]
    if not left:
        r.trees &= ~TREE_UDATA
    if not r.trees:
        r.err = "None of these saves can be re-signed for this build"
        return r
    for e in entries:
        rest, sid, tree = _save_of(e, tid)
        if rest is not None and tree == TREE_UDATA and not r.trees & TREE_UDATA:
            continue
        s = slots.get(sid.lower()) if rest is not None and sid else None
        if s and s["verdict"] == SKIPPED:
            continue
        if s and s["verdict"] == RESIGNED and not e.is_dir:
            recipes = importer.recipes_for(cfg, rest)
            if recipes:
                data = importer.resign(e.data, recipes)
                e = Entry(e.name, False, data, zlib.crc32(data))
        r.entries.append(e)
    return r


# ---- a report, read as the game reads it ----


class Report:
    """A checked report: its manifest, the entries that go in (re-signed
    when the keys differ), the trees, the chain's [(entry, bytes)], the
    re-sign (None when the keys match or it holds no saves)."""

    def __init__(self, path, m, entries, trees, chain, resign):
        self.path = path
        self.m = m
        self.entries = entries
        self.trees = trees
        self.chain = chain
        self.resign = resign


def read_report(path, tid, title, cfg):
    """The bundle at path checked as the game's import checks it (each
    recording through pad_file_check too) and its saves re-signed as the
    game would: Report, or ReportError with the game's words."""
    if os.path.getsize(path) > SZ_MAX_ZIP:
        raise ReportError("This zip is over 64 MiB, too big for saves")
    with open(path, "rb") as f:
        z = f.read()
    entries = sz_read(z)
    m, trees = report_zip_check(entries, tid)
    chain = []
    for c in m.chain:
        data = find(entries, c).data
        try:
            P.file_check(data, tid, title)
        except P.PadFileError as e:
            raise ReportError("%s: %s" % (report_pad_file(c), e)) from None
        chain.append((c, data))
    resign = None
    if trees and m.s["keys"] != KEYS_HERE:
        resign = resign_archive(entries, tid, trees, cfg)
        if resign.err:
            raise ReportError(resign.err)
        entries, trees = resign.entries, resign.trees
    return Report(path, m, entries, trees, chain, resign)


def _mod_key(key):
    """The mod a requires key switches on, or None. Only the keys the
    runtime counts as a mod's switch (enhance_padrec.c mod_of_key): the
    enable setting, mods.<mod>.enable by the toolkit's convention, and
    mods.<mod>. Any other mods. key is a setting, never turned on here."""
    m = re.fullmatch(r"mods\.([a-z0-9_]+)(?:\.enable)?", key)
    return m.group(1) if m else None


def chain_segments(rep, tid, title):
    """The chain as RECOMP_PAD_SCRIPT will play it (pad_session.c), its
    requires limited to what the replay can turn on."""
    files = [(c[len(REPORT_PAD_DIR) :], data) for c, data in rep.chain]
    try:
        return P.chain_check(files, tid, title, boot=True, req_on=lambda k: _mod_key(k) is not None)
    except P.PadFileError as e:
        msg = str(e)
        if msg.endswith(" on") and " needs " in msg:
            msg += " (the replay turns on a mod's switch, mods.<mod>.enable or mods.<mod>, and nothing else)"
        raise ReportError("the replay's chain: %s" % msg) from None


def _clock(c):
    return {0: "ms", 1: "flip", 2: "poll"}[c]


def _pad_lines(seg_name, info, header):
    h = header
    out = [
        "%s: %d step(s) on the %s clock, %d anchor(s), recorded from %s"
        % (seg_name, info.steps, _clock(info.script.clock), info.anchors, h.origin())
    ]
    for k in ("name", "kind", "start_point", "setup", "created"):
        if h.get(k):
            out.append("  %s: %s" % (k, h.get(k)))
    try:
        req = h.requires()
    except P.PadFileError as e:
        req = [str(e)]
    if req:
        out.append("  requires: %s" % ", ".join(req))
    if info.actions:
        out.append(
            "  actions: %s (fired by the replay only once confirmed)" % ", ".join(info.actions)
        )
    for w in info.script.warnings[:8]:
        out.append("  warning: %s" % w)
    if info.script.stopped:
        out.append("  stops at: %s" % info.script.stopped)
    return [shown_text(x) for x in out]


def inspect_report(path, tid, title, cfg, out):
    rep = read_report(path, tid, title, cfg)
    m = rep.m
    out("%s: a bug report the game would import" % path)
    if m.s["title"]:
        out("game:      %s (%08x)" % (m.s["title"], m.s["title_id"]))
    if len(m.s["created"]) >= 16:
        out("exported:  %s %s UTC" % (m.s["created"][:10], m.s["created"][11:16]))
    if m.host_os:
        out("made on:   %s" % m.host_os)
    if m.s["toolkit"]:
        out("toolkit:   %s" % m.s["toolkit"])
    if m.note:
        out("note:      %s" % m.note)
    out("keys:      %s" % (m.s["keys"] or "(none)"))
    for i, (c, data) in enumerate(rep.chain):
        info = P.file_check(data, tid, title)
        tag = "recording" if len(rep.chain) == 1 else "chain %d/%d" % (i + 1, len(rep.chain))
        lines = _pad_lines(c, info, info.header)
        out("%-10s %s" % (tag + ":", lines[0]))
        for x in lines[1:]:
            out("           %s" % x)
    sids = sorted(
        {
            _save_of(e, tid)[1].lower()
            for e in rep.entries
            if _save_of(e, tid)[1] and _save_of(e, tid)[2] == TREE_UDATA
        }
    )
    if not rep.trees:
        out("saves:     none in the report (the replay boots on an empty save)")
    else:
        files = sum(1 for e in rep.entries if e.name.startswith("hdd/") and not e.is_dir)
        out("saves:     %d save(s), %d file(s): %s" % (len(sids), files, ", ".join(sids) or "-"))
    if rep.resign:
        out("re-sign:   made under other console keys (%s):" % m.s["keys"])
        for x in rep.resign.lines():
            out("           %s" % x)
    try:
        segs = chain_segments(rep, tid, title)
        steps = sum(s.script.steps for s in segs)
        out("replay:    plays (%d step(s) over the chain, of %d)" % (steps, P.PAD_STEPS_MAX))
    except ReportError as e:
        out("replay:    refused: %s" % e)
        return 1
    return 0


def inspect_pad(path, tid, title, out):
    with open(path, "rb") as f:
        data = f.read(P.PAD_FILE_MAX + 1)
    try:
        info = P.file_check(data, tid, title)
    except P.PadFileError as e:
        raise ReportError("%s: %s" % (os.path.basename(path), e)) from None
    lines = _pad_lines(os.path.basename(path), info, info.header)
    out("%s: a recording the game would import" % path)
    for x in lines:
        out(x)
    try:
        P.chain_check([(os.path.basename(path), data)], tid, title, boot=True)
        out("as RECOMP_PAD_SCRIPT=@%s;: plays from boot" % os.path.basename(path))
    except P.PadFileError as e:
        out("as RECOMP_PAD_SCRIPT=@%s;: refused: %s" % (os.path.basename(path), e))
    return 0


# ---- replay ----


def extract(rep, run_dir, tid):
    """The report's saves into run_dir/hdd (UDATA/ always made, so the
    game never falls back to the game dir's), its chain into run_dir/pad.
    Names passed sz_name_ok and the tree rules, so every path stays under
    run_dir; checked again here all the same. Returns the pad paths in
    chain order."""
    hdd = os.path.join(run_dir, "hdd")
    pad = os.path.join(run_dir, "pad")
    os.makedirs(os.path.join(hdd, "UDATA"))
    os.makedirs(pad)
    real = os.path.realpath(run_dir)
    t = "%08x" % tid
    for e in rep.entries:
        if not e.name.startswith("hdd/") or e.name in ("hdd/",):
            continue
        name = e.name
        rest, tree = saves_zip_rest(name, tid)
        if rest is not None:
            # The title folder in the game's own spelling, as the in-game
            # import writes it (saves_store.c): a case-sensitive host would
            # miss an uppercase one.
            name = "hdd/%s/%s/%s" % ("UDATA" if tree == TREE_UDATA else "TDATA", t, rest)
        dst = os.path.realpath(os.path.join(run_dir, *name.rstrip("/").split("/")))
        if os.path.commonpath([dst, real]) != real:
            raise ReportError("This zip has an entry outside its folder (%s)" % e.name)
        if e.is_dir:
            os.makedirs(dst, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "xb") as f:
            f.write(e.data)
    paths = []
    for i, (_c, data) in enumerate(rep.chain):
        # <pos>.pad, never the bundle's name: RECOMP_PAD_SCRIPT splits on
        # ";", which a recording's name may hold.
        dst = os.path.join(pad, pad_name(i))
        with open(dst, "xb") as f:
            f.write(data)
        paths.append(dst)
    return paths


def required_mods(segs):
    """The mods the chain's requires keys switch on, in chain order."""
    mods = []
    for s in segs:
        for k in s.requires:
            m = _mod_key(k)
            if m and m not in mods:
                mods.append(m)
    return mods


def pad_name(i):
    """The run's file for chain position i (0-based)."""
    return "%d.pad" % (i + 1)


def config_text(segs):
    """The run's config.toml: each required mod on. The replay's own file
    (RECOMP_CONFIG), never the player's. Both lines, because a mod runs
    only with its switch and its enable setting on (mod.c
    xbox_mod_enabled); the enable setting is an "off"/"on" choice."""
    out = ["# report replay: the mods the recordings require", "[mods]"]
    for m in required_mods(segs):
        out.append("%s = true" % m)
        out.append('"%s.enable" = "on"' % m)
    return "\n".join(out) + "\n"


def replay_env(paths, run_dir, det=False, trace=""):
    """The game's RECOMP_ keys for the replay, with the harness's log keys
    (harness_log.HARNESS_LOG); paths in run_dir's spelling."""
    env = {
        "RECOMP_PAD_SCRIPT": "".join("@%s;" % p for p in paths),
        "RECOMP_HDD_DIR": os.path.join(run_dir, "hdd"),
        "RECOMP_SAVE_DIR": os.path.join(run_dir, "hdd"),
        "RECOMP_CONFIG": os.path.join(run_dir, "config.toml"),
        "RECOMP_DEBUG": "pad_quit" + (",deterministic" if det else ""),
        "RECOMP_MENU": "0",
    }
    if trace:
        env["RECOMP_TRACE"] = trace
    # The [PADREC] play ... ended line the replay's verdict reads.
    from .harness_log import harness_log

    return harness_log(env)


def confirm_actions(segs, yes, out, ask=input):
    acts = []
    for s in segs:
        acts += [a for a in s.actions if a not in acts]
    if not acts:
        return
    out("the recordings fire these actions: %s" % ", ".join(acts))
    if yes:
        return
    if not sys.stdin.isatty():
        raise ReportError(
            "the recordings fire actions (%s): pass --confirm-actions to replay them"
            % ", ".join(acts)
        )
    if ask("fire them? [y/N] ").strip().lower() not in ("y", "yes"):
        raise ReportError("not replayed: the actions were not confirmed")


def use_run_dir(G, stamp, out=None):
    """runs/report/<stamp>[-<n>]: a fresh folder, even for two replays in
    one second."""
    base = os.path.join(G.root, "runs", "report")
    os.makedirs(base, exist_ok=True)
    if out:
        r = subprocess.run(
            ["git", "-C", G.root, "check-ignore", "-q", "runs/report/x"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        if r.returncode == 1:
            out("warning: %s is not ignored by git; the report's saves land there" % base)
    n = 1
    while True:
        d = os.path.join(base, stamp if n == 1 else "%s-%d" % (stamp, n))
        try:
            os.mkdir(d)
            return d
        except FileExistsError:
            n += 1


ENDED_RE = re.compile(r"\[PADREC\] play .* ended \((?:ms|flip|poll) [0-9]+\)")


def end_verdict(log_dir, crash_tag, out, segs=1):
    """What the run's stdio says: a crash, the chain's play lines, the exit.
    The chain played to its end only when its last segment ended: every
    other segment's ended line goes on with "the next segment starts"
    (pad_session.c)."""
    p = os.path.join(log_dir, "game-stdio.log")
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        out("end: no game-stdio.log in %s" % log_dir)
        return 1
    for x in lines:
        if x.startswith("[PADREC] play") or "PAD: " in x and "chain" in x:
            out("  %s" % x.strip())
    crash = next((x for x in lines if x.startswith(crash_tag)), "")
    if crash:
        out("end: FAIL crashed: %s" % crash)
        return 1
    try:
        with open(os.path.join(log_dir, "exit-code"), encoding="utf-8") as f:
            rc = f.read().strip()
    except OSError:
        rc = "?"
    if any("is not played" in x for x in lines):
        out("end: FAIL the game refused the chain (exit %s)" % rc)
        return 1
    # A segment's name may be its header's, so the lines are counted: one
    # per segment, the last without "the next segment starts".
    ends = [x for x in lines if ENDED_RE.match(x)]
    ended = len(ends) >= segs and "next segment" not in ends[-1]
    out("end: exit %s%s" % (rc, ", the chain played to its end" if ended else ""))
    return 0 if ended and rc in ("0", "") else 1


def _replay_local(G, a, run_dir, env, nsegs, out):
    from . import golden_run, host

    os_name = host.host_os()
    exe = G.exe(G.build_dir(os_name), os_name)
    if not os.path.isfile(exe):
        raise ReportError("no %s: build the game first" % exe)
    full = {k: v for k, v in os.environ.items() if not k.startswith("RECOMP_")}
    full.update(env)
    if not a.window:
        full.update(RECOMP_HEADLESS="1", SDL_AUDIODRIVER="dummy", SDL_AUDIO_DRIVER="dummy")
    # A GPU backend, never the CPU rasteriser's default (a long run of it
    # looks like a hang). Linux has no GPU backend to name yet.
    backend = {"macos": "metal", "windows": "d3d11"}.get(os_name)
    if backend:
        full.setdefault("RECOMP_PB_BACKEND", backend)
    logp = os.path.join(run_dir, "game-stdio.log")
    out("replay: %s, logs in %s" % (exe, run_dir))
    with (
        golden_run.mac_lock("report replay %s" % a.zip, say=out)
        if os_name == "macos"
        else (_nolock())
    ):
        with open(logp, "wb") as log:
            p = subprocess.Popen(
                [exe], cwd=G.root, env=full, stdout=log, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            )  # fmt: skip
            try:
                rc = p.wait(a.secs)
            except subprocess.TimeoutExpired:
                # SIGINT first, as golden stops a run: the exit hooks run
                # and the logs end cleanly.
                if os.name == "nt":
                    p.terminate()
                else:
                    p.send_signal(signal.SIGINT)
                try:
                    rc = p.wait(15)
                except subprocess.TimeoutExpired:
                    p.kill()
                    rc = p.wait()
                rc = 124
    with open(os.path.join(run_dir, "exit-code"), "w", encoding="utf-8") as f:
        f.write("%d\n" % rc)
    return end_verdict(run_dir, G.m["bench"]["crash_tag"], out, nsegs)


class _nolock:
    def __enter__(self):
        return 0

    def __exit__(self, *exc):
        return False


def _replay_bench(G, a, run_dir, segs, out):
    """The replay on the bench's Windows host: the run dir's hdd/, pad/ and
    config.toml copied to <base>/report/<stamp>/ there, the game run by
    `bench`'s own run_game (ship, PC lock, logs back), the copy removed
    after unless --keep."""
    from .bench import Bench, BenchError, ConfigError
    from .bench import config as bench_config
    from .bench.hosts import KEEPALIVE, ps_quote

    try:
        cfg = bench_config.Config(G)
    except ConfigError as e:
        raise ReportError("bench: %s" % e) from None
    if not cfg.windows:
        raise ReportError(
            "report replay --bench runs on a Windows bench host (BENCH_HOST_OS=windows) "
            "only for now"
        )
    b = Bench(cfg)
    b.need_host()
    stamp = os.path.basename(run_dir)
    remote = "%s/report/%s" % (cfg.base, stamp)
    paths = ["%s/pad/%s" % (remote, pad_name(i)) for i in range(len(segs))]
    env = replay_env(paths, remote, a.det or _det(segs), a.trace)
    env = {k: v.replace(os.sep, "/") for k, v in env.items()}
    text = " ".join("%s=%s" % (k, shlex.quote(v)) for k, v in env.items())
    try:
        if b.host.powershell(
            "New-Item -ItemType Directory -Force -Path %s | Out-Null" % ps_quote(remote)
        )[0]:
            raise ReportError("bench: cannot make %s on %s" % (remote, cfg.host))
        s = shutil.which("scp")
        argv = [s, "-r", "-q", "-o", "BatchMode=yes"] + KEEPALIVE
        argv += [os.path.join(run_dir, n) for n in ("hdd", "pad", "config.toml")]
        argv.append("%s:%s/" % (b.host.target, remote))
        if subprocess.run(argv).returncode:
            raise ReportError("bench: copying the report to %s:%s failed" % (cfg.host, remote))
        stamp = b.run_game(
            [], bench_env=text, timeout=str(a.secs), frames="1" if a.frames else "0", defaults=True
        )
        log = os.path.join(cfg.game_dir, "bench-logs", stamp)
        if a.frames:
            _pull_frames(b, cfg, stamp, log, out)
        return end_verdict(log, G.m["bench"]["crash_tag"], out, len(segs))
    except BenchError as e:
        raise ReportError("bench: %s" % e) from None
    finally:
        if not a.keep:
            b.host.powershell(
                "Remove-Item -Recurse -Force -LiteralPath %s -ErrorAction SilentlyContinue"
                % ps_quote(remote)
            )


def _pull_frames(b, cfg, stamp, log, out, last=3):
    """The run's last few D3D11 dumps, beside its logs; once they are
    here, the run's frames/ on the host goes, as golden's do."""
    from .bench.hosts import ps_quote

    frames = "%s/bench-logs/%s/frames" % (cfg.remote_game, stamp)
    rc, text = b.host.powershell(
        "Get-ChildItem -LiteralPath %s -File | Where-Object { $_.Extension -in '.png','.bmp' } | "
        "Sort-Object Name | Select-Object -Last %d | ForEach-Object { $_.Name }"
        % (ps_quote(frames), last),
        capture=True,
    )
    # PNG from a toolkit with img_dump, BMP from an older one.
    names = [x.strip() for x in (text or "").splitlines() if x.strip().endswith((".png", ".bmp"))]
    if rc or not names:
        out("frames: none on the host in %s" % frames)
        return
    dest = os.path.join(log, "frames")
    os.makedirs(dest, exist_ok=True)
    missed = b.host.pull_frames(stamp, names, dest)
    got = [n for n in names if n not in missed]
    if got:
        out("frames: %s" % ", ".join(os.path.join(dest, n) for n in got))
    if not missed and b.host.prune([stamp]):
        out("frames: the run's dumps on the host could not be removed (%s)" % frames)


def _det(segs):
    return any(s.header.get_int("deterministic") == 1 for s in segs)


def replay(G, a, cfg, out):
    tid = G.m["xbe"]["title_id"]
    rep = read_report(a.zip, tid, G.name, cfg)
    segs = chain_segments(rep, tid, G.name)
    if rep.resign:
        out("saves made under other console keys (%s):" % rep.m.s["keys"])
        for x in rep.resign.lines():
            out("  %s" % x)
    confirm_actions(segs, a.confirm_actions, out)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = use_run_dir(G, stamp, out)
    try:
        paths = extract(rep, run_dir, tid)
        from .golden import SeedError, seed_dir

        try:
            seed_dir(os.path.relpath(os.path.join(run_dir, "hdd"), G.root), G.root, G.game_files)
        except SeedError as e:
            raise ReportError("the replay's hdd: %s" % e) from None
        with open(os.path.join(run_dir, "config.toml"), "w", encoding="utf-8") as f:
            f.write(config_text(segs))
        mods = required_mods(segs)
        if mods:
            out("the run's config.toml turns on: %s" % ", ".join(mods))
        out(
            "replay: %s, %d recording(s), %s"
            % (a.zip, len(paths), "%d save file(s)" % _files(rep) if rep.trees else "no saves")
        )
        if a.bench:
            return _replay_bench(G, a, run_dir, segs, out)
        env = replay_env(paths, run_dir, a.det or _det(segs), a.trace)
        from . import golden_run

        golden_run.use_hdd(env, os.path.join(run_dir, "hdd"))
        return _replay_local(G, a, run_dir, env, len(segs), out)
    finally:
        if not a.keep:
            _drop_trees(run_dir)


def _files(rep):
    return sum(1 for e in rep.entries if e.name.startswith("hdd/") and not e.is_dir)


def _drop_trees(run_dir):
    """The run's copies of the saves and recordings go; its logs stay."""
    for n in ("hdd", "pad"):
        shutil.rmtree(os.path.join(run_dir, n), ignore_errors=True)


# ---- the verb ----


def configure(p):
    sub = p.add_subparsers(dest="action", metavar="action")
    sub.required = True
    i = sub.add_parser(
        "inspect",
        description="what the game would say about a bug report zip or a .pad recording: "
        "its manifest, recordings, saves, re-sign and whether the replay plays it",
    )
    i.add_argument("path", help="a bug report zip (the menu's Export a bug report) or a .pad")
    r = sub.add_parser(
        "replay",
        description="a bug report's recordings played from boot on its saves, in a run of "
        "their own (runs/report/<stamp>/); the player's saves and config are never touched",
    )
    r.add_argument("zip", help="the bug report zip")
    r.add_argument("--bench", action="store_true", help="run it on the bench's Windows host")
    r.add_argument("--det", action="store_true", help="the deterministic mode (RECOMP_DEBUG)")
    r.add_argument("--window", action="store_true", help="a window and sound (local runs)")
    r.add_argument("--trace", default="", help="RECOMP_TRACE for the run, e.g. input")
    r.add_argument("--frames", action="store_true", help="--bench: D3D11 dumps, the last 3 kept")
    r.add_argument("--secs", type=int, default=REPLAY_SECS, help="the run's limit (default 600)")
    r.add_argument(
        "--keep", action="store_true", help="keep the extracted saves and recordings after"
    )
    r.add_argument(
        "--confirm-actions",
        action="store_true",
        help="fire the recordings' !actions without asking (they are listed first)",
    )


def run(a):
    from . import host
    from .saves import importer

    G = host.g()
    tid = G.m["xbe"]["title_id"]
    cfg = importer.Config.from_game(G)
    try:
        if a.action == "inspect":
            if a.path.lower().endswith(".pad"):
                return inspect_pad(a.path, tid, G.name, host.say)
            return inspect_report(a.path, tid, G.name, cfg, host.say)
        return replay(G, a, cfg, host.say)
    except ReportError as e:
        raise host.Refusal(str(e), "report") from e
    except OSError as e:
        raise host.Refusal(
            "%s: %s" % (getattr(a, "zip", None) or a.path, e.strerror), "report"
        ) from e
