"""xbr enhance glyphs: a game's run-time text, redrawn for the render scale.

Some games draw their text as they run. Each new character's bitmap is
copied from a glyph file on the disc into the next cell of a texture page,
and every character on screen is a quad over its cell. Auto Modellista does
this with 2-bit 20x20 glyphs in 22x22 cells of a 256x256 P8 page. No texture
pack can hold such a page, because its bytes depend on the text shown. The
toolkit's glyph-page compositor (textures.glyphs, docs/formats/glyph-pages.md
in the toolkit) instead keys each cell by the hash of its bitmap and draws
it from a glyph file at the render scale.

This command builds that file from game.toml's [enhance.glyphs]:

1. It reads each set's glyph file from the game's AFS archives. Each glyph
   is `glyph w x glyph h` indices at `bpp` bits, MSB first, which is what
   the game copies into a cell; the key is the toolkit's nv2a_tex_hash of
   those index bytes.
2. It maps each glyph to its character, by the set's layout:
   - `utf8-paged`: a `header`-byte page table. Byte `cp >> 8` names a page
     p, and the u16 at `(p * 256 + (cp & 255)) * 2 - 256` is the glyph
     index plus one.
   - `jis`: glyph k is JIS X 0208 row `0x21 + k // 94`, cell
     `0x21 + k % 94`. The rows named `roman_row` and `kana_row` hold JIS
     X 0201 (ASCII with 0x5C as the yen sign and 0x7E as the overline;
     half-width katakana from 0xA1), which the game uses for single-byte
     text.
3. It draws each character from an outline font at each scale. The font is
   BIZ UDGothic Bold, fetched on first use, unless --font names another.
   Each set uses one transform per kind of glyph, with no fitting per
   glyph:
   - half-width: the font's cap height scaled to `half_cap`, its baseline
     on `half_baseline`, the advance box centred on `half_centre`;
   - full-width: the reference character's ink scaled to `full_ink` tall
     and centred on `full_centre`.

   `squeeze` narrows the set, and `weight` thickens its strokes. A glyph is
   moved only when its ink and border would leave the cell. The style is the
   game's: a fill, a border one guest pixel wide around it (the coverage
   dilated by `border` guest pixels), and levels between them, so the
   runtime colours each pixel with the palette the game binds.
4. It writes dist/enhance/glyphs/glyphs.xrgl, plus a preview PNG per set.
   Both come from the game's own data: keep them on this machine.

The glyphs a `jis` set takes are its non-kanji rows (0x21 to 0x2F, the
JIS X 0201 rows among them), plus, with `codes = "text"`, the kanji of the
game's text: the Shift-JIS runs holding two or more kana in the `text`
files (default: the XBE) and the `text_entries` archive entries. All 7808
glyphs at 2x to 4x would be over 100 MB.
"""

import fnmatch
import hashlib
import math
import os
import struct

from .. import host
from ..host import CliError
from . import font as fontlib
from . import png
from .sources import AfsSource, SourceError
from .texhash import tex_hash

DEFAULT_FONT = "BIZUDGothic-Bold.ttf"
# The fonts fetched on first use, never shipped: google/fonts at a pinned
# commit (the bytes cannot change under the URL), each file checked against
# its sha256 and kept in the game's third_party/fonts/ with its licence.
FONT_COMMIT = "01ac47e0b1cddbc298334c69a5dfafb0205ffa28"
FONT_BASE = "https://raw.githubusercontent.com/google/fonts/%s/ofl/bizudgothic/" % FONT_COMMIT
FETCHED = {
    "BIZUDGothic-Bold.ttf": (
        FONT_BASE + "BIZUDGothic-Bold.ttf",
        "98a528b6b638463041968783cc0f63adaf4cdc26f5398afed68bab712d1113f3",
    ),
}
FONT_LICENCE = (
    "OFL.txt",
    FONT_BASE + "OFL.txt",
    "e753d7155d53c747d037a445e584c8ecfca6dd79846db610417e282a736b28bc",
)
FETCH_TIMEOUT = 60

MAGIC = b"XRGL"
VERSION = 1
HDR = 80
ROW = 16
MAX_SCALES = 4
MAX_GLYPHS = 65536
P8 = 0x0B

LAYOUTS = ("utf8-paged", "jis")
KINDS = ("half", "full")
CODES = ("all", "text")

# [[enhance.glyphs.set]] keys: name -> default (None: required).
SET_KEYS = {
    "name": None,
    "entry": None,
    "layout": None,
    "header": 0,
    "count": 0,
    "kind": "half",
    "codes": "all",
    "roman_row": 0,
    "kana_row": 0,
    "half_cap": 0.0,
    "half_baseline": 0.0,
    "half_centre": 0.0,
    "full_ref": "",
    "full_ink": 0.0,
    "full_centre": [0.0, 0.0],
    "squeeze": 1.0,
    "weight": 0.0,
    "border": 1.0,
    "text": [],
    "text_entries": [],
}


class GlyphError(Exception):
    pass


# ---- the set table --------------------------------------------------------


def set_problems(i, s):
    """Why the i-th [[enhance.glyphs.set]] row cannot be built (a list)."""
    name = "enhance.glyphs.set[%d]" % i
    if not isinstance(s, dict):
        return ["%s: a table" % name]
    out = []
    bad = sorted(set(s) - set(SET_KEYS))
    if bad:
        out.append("%s: unknown key %s" % (name, ", ".join(bad)))
    for k, d in SET_KEYS.items():
        if d is None and not s.get(k):
            out.append("%s.%s: required" % (name, k))
    if s.get("layout") and s["layout"] not in LAYOUTS:
        out.append("%s.layout: one of %s" % (name, ", ".join(LAYOUTS)))
    if s.get("kind", "half") not in KINDS:
        out.append("%s.kind: one of %s" % (name, ", ".join(KINDS)))
    if s.get("codes", "all") not in CODES:
        out.append("%s.codes: one of %s" % (name, ", ".join(CODES)))
    hdr = s.get("header", 0)
    if s.get("layout") == "utf8-paged" and isinstance(hdr, int) and hdr < 0x100:
        # The page table: one byte per high byte of a codepoint first.
        out.append("%s.header: 0x100 or more for utf8-paged" % name)
    if s.get("codes") == "text" and s.get("layout") != "jis":
        out.append('%s.codes: "text" only with layout = "jis"' % name)
    for k in ("header", "count", "roman_row", "kana_row"):
        v = s.get(k, 0)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            out.append("%s.%s: a whole number, 0 or more" % (name, k))
    for k in ("roman_row", "kana_row"):
        v = s.get(k, 0)
        if v and not 0x21 <= v <= 0x7E:
            out.append("%s.%s: a JIS row, 0x21 to 0x7E" % (name, k))
    for k in ("half_cap", "half_baseline", "half_centre", "full_ink", "squeeze"):
        v = s.get(k, SET_KEYS[k])
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
            out.append("%s.%s: a number, 0 or more" % (name, k))
    for k in ("weight", "border"):
        v = s.get(k, SET_KEYS[k])
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 4:
            out.append("%s.%s: a number from 0 to 4" % (name, k))
    fc = s.get("full_centre", [0.0, 0.0])
    if not (isinstance(fc, list) and len(fc) == 2 and all(isinstance(v, (int, float)) for v in fc)):
        out.append("%s.full_centre: [x, y]" % name)
    if s.get("squeeze", 1.0) == 0:
        out.append("%s.squeeze: more than 0" % name)
    kinds = {s.get("kind", "half")}
    if s.get("layout") == "jis":
        kinds = {"full"} | ({"half"} if s.get("roman_row") or s.get("kana_row") else set())
    if "half" in kinds and not (s.get("half_cap") and s.get("half_baseline")):
        out.append("%s: half-width glyphs need half_cap and half_baseline" % name)
    if "full" in kinds and not (s.get("full_ref") and s.get("full_ink")):
        out.append("%s: full-width glyphs need full_ref and full_ink" % name)
    if s.get("full_ref") and len(s["full_ref"]) != 1:
        out.append("%s.full_ref: one character" % name)
    for k in ("text", "text_entries"):
        t = s.get(k, [])
        if not (isinstance(t, list) and all(isinstance(v, str) and v for v in t)):
            out.append("%s.%s: a list of strings" % (name, k))
    return out


def config_problems(cfg):
    """Why game.toml's [enhance.glyphs] cannot be built (a list)."""
    out = []
    for k, n in (("page", 2), ("cell", 2), ("glyph", 2)):
        v = cfg.get(k, [])
        if not (
            isinstance(v, list) and len(v) == n and all(isinstance(x, int) and x > 0 for x in v)
        ):
            out.append("enhance.glyphs.%s: [width, height], positive" % k)
    if not out:
        pw, ph = cfg["page"]
        if pw & (pw - 1) or ph & (ph - 1) or pw > 4096 or ph > 4096:
            out.append("enhance.glyphs.page: powers of two up to 4096")
        if cfg["cell"][0] > pw or cfg["cell"][1] > ph:
            out.append("enhance.glyphs.cell: larger than the page")
        if cfg["glyph"][0] > cfg["cell"][0] or cfg["glyph"][1] > cfg["cell"][1]:
            out.append("enhance.glyphs.glyph: larger than the cell")
        if cfg["cell"][0] > 64 or cfg["cell"][1] > 64:
            # The runtime refuses such a file (nv2a_glyph_pages.c).
            out.append("enhance.glyphs.cell: 64x64 at most")
    if cfg.get("bpp", 2) not in (1, 2, 4, 8):
        out.append("enhance.glyphs.bpp: 1, 2, 4 or 8")
    elif not out and cfg["glyph"][0] * cfg["glyph"][1] * cfg.get("bpp", 2) % 8:
        # Glyphs are packed back to back: each must end on a byte.
        out.append("enhance.glyphs.glyph: width x height x bpp a multiple of 8 bits")
    mx = cfg.get("max_index", 3)
    if not isinstance(mx, int) or not 1 <= mx <= 255:
        out.append("enhance.glyphs.max_index: 1 to 255")
    ramp = cfg.get("ramp", [0, 1, 2, 3])
    if not (isinstance(ramp, list) and len(ramp) == 4 and all(isinstance(v, int) for v in ramp)):
        out.append("enhance.glyphs.ramp: four palette indices")
    elif isinstance(mx, int) and any(not 0 <= v <= mx for v in ramp):
        out.append("enhance.glyphs.ramp: each index 0 to max_index")
    sc = cfg.get("scales", [2, 3, 4])
    if (
        not isinstance(sc, list)
        or not 1 <= len(sc) <= MAX_SCALES
        or any(not isinstance(v, int) or not 2 <= v <= 16 for v in sc)
        or sorted(set(sc)) != sc
    ):
        out.append("enhance.glyphs.scales: 1 to 4 rising scales within 2..16")
    if not cfg.get("afs"):
        out.append("enhance.glyphs.afs: the archives holding the glyph files")
    sets = cfg.get("set", [])
    if not sets:
        out.append("enhance.glyphs.set: at least one [[enhance.glyphs.set]]")
    names = set()
    for i, s in enumerate(sets):
        out += set_problems(i, s)
        if isinstance(s, dict) and s.get("name") in names:
            out.append("enhance.glyphs.set[%d].name: %r twice" % (i, s["name"]))
        if isinstance(s, dict):
            names.add(s.get("name"))
    return out


def full_set(s):
    """A set row with its defaults filled."""
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in SET_KEYS.items()}
    out.update(s)
    return out


# ---- the game's glyphs ----------------------------------------------------


def decode_bits(data, off, n, bpp):
    """n indices of bpp bits, MSB first, from data[off:]."""
    per = 8 // bpp
    mask = (1 << bpp) - 1
    out = bytearray(n)
    for i in range(n):
        b = data[off + i // per]
        out[i] = (b >> (8 - bpp - bpp * (i % per))) & mask
    return bytes(out)


def glyph_count(data, header, size, count):
    """The glyphs a file holds: count when set, else as many as fit."""
    fit = max(0, (len(data) - header) // size)
    return min(count, fit) if count else fit


def utf8_paged_codes(data, header):
    """{glyph index: the lowest codepoint that maps to it} of a utf8-paged
    table (the game's lookup, inverted)."""
    if header < 0x100 or len(data) < header:
        raise GlyphError("a utf8-paged table needs a header of 0x100 or more, within the file")
    out = {}
    for hi in range(256):
        p = data[hi]
        if not p:
            continue
        for lo in range(256):
            at = (p * 256 + lo) * 2 - 256
            if at < 0 or at + 2 > header:
                continue
            g = struct.unpack_from("<H", data, at)[0]
            if g:
                out.setdefault(g - 1, hi << 8 | lo)
    return out


def x0201_roman(c):
    """JIS X 0201 roman: ASCII but 0x5C (yen) and 0x7E (overline)."""
    return {0x5C: 0xA5, 0x7E: 0x203E}.get(c, c)


def jis_char(row, cell):
    """The Unicode codepoint of JIS X 0208 (row, cell), through Shift-JIS
    (cp932), or None."""
    r = row - 0x21
    hi = 0x81 + r // 2
    if hi > 0x9F:
        hi += 0x40
    if r % 2 == 0:
        lo = cell + 0x1F
        if lo >= 0x7F:
            lo += 1
    else:
        lo = cell + 0x7E
    try:
        s = bytes((hi, lo)).decode("cp932")
    except UnicodeDecodeError:
        return None
    return ord(s) if len(s) == 1 else None


def jis_codes(n, roman_row=0, kana_row=0):
    """{glyph index: (codepoint, kind)} of a jis set of n glyphs."""
    out = {}
    for k in range(n):
        row, cell = 0x21 + k // 94, 0x21 + k % 94
        if row == roman_row:
            # Cell c holds byte 0x20 + c - 0x20 (cells 0x21..0x7E: '!'..'~').
            out[k] = (x0201_roman(cell), "half")
        elif row == kana_row:
            # Cell 0x21 is 0xA1 (the half-width full stop) .. 0x5F is 0xDF.
            if cell <= 0x5F:
                out[k] = (0xFF61 + cell - 0x21, "half")
        else:
            cp = jis_char(row, cell)
            if cp is not None:
                out[k] = (cp, "full")
    return out


def _kana(cp):
    # Full-width only: a half-width kana is one byte, and a quarter of all
    # byte values are one, so counting them lets binary noise pass as text
    # (AM: 1138 kanji become 4593).
    return 0x3041 <= cp <= 0x30FF


def text_chars(data, min_kana=2):
    """The characters of the Shift-JIS runs in data that hold min_kana kana
    or more: the game's Japanese text, with a little noise."""
    out = set()
    run = []
    i, n = 0, len(data)

    def flush():
        if sum(1 for c in run if _kana(c)) >= min_kana:
            out.update(run)
        run.clear()

    while i < n - 1:
        b = data[i]
        if (0x81 <= b <= 0x9F or 0xE0 <= b <= 0xEF) and 0x40 <= data[i + 1] <= 0xFC:
            if data[i + 1] != 0x7F:
                try:
                    s = data[i : i + 2].decode("cp932")
                except UnicodeDecodeError:
                    s = ""
                if len(s) == 1:
                    run.append(ord(s))
                    i += 2
                    continue
        if 0xA1 <= b <= 0xDF and run:
            # A half-width kana byte inside a line keeps it whole, so the
            # kanji past it stay with the line's kana (it is not counted
            # as one: see _kana).
            run.append(0xFF61 + b - 0xA1)
            i += 1
            continue
        if 0x20 <= b < 0x7F and run:
            i += 1  # ASCII inside a line keeps the run
            continue
        flush()
        i += 1
    flush()
    return out


# ---- drawing --------------------------------------------------------------


def _dilate(cov, w, h, r):
    """Max of cov (w x h bytes) over a disc of radius r texels."""
    if r <= 0:
        return bytes(cov)
    pw = w + 2 * r
    pad = bytearray(pw * (h + 2 * r))
    for y in range(h):
        pad[(y + r) * pw + r : (y + r) * pw + r + w] = cov[y * w : (y + 1) * w]
    out = bytes(len(pad))
    rr = (r + 0.5) * (r + 0.5)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx * dx + dy * dy > rr:
                continue
            s = dy * pw + dx
            if s >= 0:
                shifted = pad[s:] + bytes(s)
            else:
                shifted = bytes(-s) + pad[:s]
            out = bytes(map(max, out, shifted))
    res = bytearray(w * h)
    for y in range(h):
        res[y * w : (y + 1) * w] = out[(y + r) * pw + r : (y + r) * pw + r + w]
    return bytes(res)


def levels(fill, border):
    """The ramp levels (docs/formats/glyph-pages.md) of fill and border
    coverage: 0 none, 1..127 border over transparent, 128..255 fill over
    the border."""
    out = bytearray(len(fill))
    for i, (f, b) in enumerate(zip(fill, border)):
        if f:
            out[i] = 128 + (f * 127 + 127) // 255
        elif b:
            out[i] = max(1, (b * 127 + 127) // 255)
    return bytes(out)


class Placer:
    """One set's transforms from font units to guest pixels."""

    def __init__(self, font, s, cell):
        self.font = font
        self.s = s
        self.cell = cell
        self.half = None
        self.full = None
        sq = s["squeeze"]
        if s["half_cap"]:
            k = s["half_cap"] / font.cap_height()
            self.half = (k * sq, k, s["half_centre"], s["half_baseline"])
        if s["full_ink"]:
            gid = font.glyph_index(ord(s["full_ref"]))
            b = font.bbox(gid) if gid else None
            if not b:
                raise GlyphError("%s: the font has no %r" % (s["name"], s["full_ref"]))
            k = s["full_ink"] / (b[3] - b[1])
            cx, cy = s["full_centre"]
            self.full = (k * sq, k, cx, cy + (b[1] + b[3]) / 2 * k)

    def place(self, gid, kind):
        """(kx, ky, ox, oy) in guest pixels for glyph gid, or None."""
        t = self.half if kind == "half" else self.full
        if t is None:
            return None
        kx, ky, cx, base = t
        ox = cx - self.font.advance(gid) * kx / 2
        b = self.font.bbox(gid)
        if b:
            # Keep the ink and its border inside the cell: a move, not a
            # resize, and only for a glyph that would leave it.
            m = self.s["border"] + self.s["weight"] / 2
            for lo, hi, size, k_, flip in (
                (b[0], b[2], self.cell[0], kx, False),
                (b[1], b[3], self.cell[1], ky, True),
            ):
                if flip:
                    a, z = base - hi * k_, base - lo * k_
                else:
                    a, z = ox + lo * k_, ox + hi * k_
                shift = 0.0
                if a - m < 0:
                    shift = m - a
                elif z + m > size:
                    shift = max(size - (z + m), m - a)
                if flip:
                    base += shift
                else:
                    ox += shift
        return kx, ky, ox, base


def draw(font, gid, place, scale, cell, border, weight):
    """The level image (cell w x S by cell h x S bytes) of glyph gid."""
    kx, ky, ox, oy = place
    w, h = cell[0] * scale, cell[1] * scale
    segs = font.segments(gid, kx * scale, ky * scale, ox * scale, oy * scale)
    fill = fontlib.rasterize(segs, w, h)
    wr = int(round(weight * scale / 2))
    if wr:
        fill = _dilate(fill, w, h, wr)
    edge = _dilate(fill, w, h, int(round(border * scale)))
    return levels(fill, edge)


# ---- the file -------------------------------------------------------------


def header(cfg, count):
    pw, ph = cfg["page"]
    cw, ch = cfg["cell"]
    gw, gh = cfg["glyph"]
    sc = list(cfg["scales"]) + [0] * (MAX_SCALES - len(cfg["scales"]))
    hdr = struct.pack(
        "<4sIIIIIIIIII4II",
        MAGIC,
        VERSION,
        pw,
        ph,
        P8,
        cw,
        ch,
        gw,
        gh,
        cfg["max_index"],
        len(cfg["scales"]),
        *sc,
        count,
    )
    return hdr + bytes(cfg["ramp"]) + bytes(12)


def write(path, cfg, glyphs):
    """Write the glyph file: glyphs is {key: [image per scale]}."""
    keys = sorted(glyphs)
    if not keys or len(keys) > MAX_GLYPHS:
        raise GlyphError("%d glyphs (1 to %d)" % (len(keys), MAX_GLYPHS))
    off = HDR + ROW * len(keys)
    index = bytearray()
    body = []
    for k in keys:
        index += struct.pack("<QQ", k, off)
        imgs = glyphs[k]
        for img, s in zip(imgs, cfg["scales"]):
            if len(img) != cfg["cell"][0] * s * cfg["cell"][1] * s:
                raise GlyphError("glyph %016X: an image of %d bytes at %dx" % (k, len(img), s))
        body.append(b"".join(imgs))
        off += len(body[-1])
    tmp = path + ".tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(header(cfg, len(keys)))
            f.write(index)
            for b in body:
                f.write(b)
        os.replace(tmp, path)
    except BaseException:
        # A full disk or an interrupt: no half-written file left behind.
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def read(path):
    """(header fields, {key: [image per scale]}) of a glyph file: the
    runtime's checks, for the tests and --check."""
    with open(path, "rb") as f:
        d = f.read()
    if len(d) < HDR or d[:4] != MAGIC:
        raise GlyphError("not a glyph file")
    v = struct.unpack_from("<4sIIIIIIIIII4II", d, 0)
    (_, ver, pw, ph, fmt, cw, ch, gw, gh, mx, ns), sc, n = v[:11], list(v[11:15]), v[15]
    if ver != VERSION:
        raise GlyphError("version %d" % ver)
    scales = sc[:ns]
    hdr = {
        "page": [pw, ph],
        "format": fmt,
        "cell": [cw, ch],
        "glyph": [gw, gh],
        "max_index": mx,
        "scales": scales,
        "ramp": list(d[64:68]),
    }
    per = [cw * s * ch * s for s in scales]
    out = {}
    last = -1
    for i in range(n):
        key, off = struct.unpack_from("<QQ", d, HDR + ROW * i)
        if key <= last:
            raise GlyphError("index not sorted at row %d" % i)
        last = key
        imgs = []
        for p in per:
            if off + p > len(d):
                raise GlyphError("glyph %d past the end" % i)
            imgs.append(d[off : off + p])
            off += p
        out[key] = imgs
    return hdr, out


# ---- the command ----------------------------------------------------------


def font_cache():
    """Where fetched fonts live: the game's third_party/fonts/, beside the
    other pinned downloads (fetch.py)."""
    return os.path.join(host.g().third_party, "fonts")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_font(name, cache, download=None):
    """The path of fetched font `name` in cache: used as it is when its
    sha256 is the pinned one, else downloaded (with its licence) and
    checked. GlyphError says what to fetch by hand when that fails."""
    url, want = FETCHED[name]
    path = os.path.join(cache, name)
    lic_name, lic_url, lic_want = FONT_LICENCE
    lic_path = os.path.join(cache, lic_name)
    font_ok = False
    if os.path.isfile(path):
        got = _sha256(path)
        if got != want:
            raise GlyphError(
                "%s: sha256 %s, not the pinned %s; delete it and run again to fetch it"
                % (path, got, want)
            )
        font_ok = True
    # The licence goes with the font: a cache hit without it (or with
    # another text) fetches it again rather than using the font alone.
    lic_ok = os.path.isfile(lic_path) and _sha256(lic_path) == lic_want
    if font_ok and lic_ok:
        return path
    if download is None:
        from ..fetch import download
    try:
        os.makedirs(cache, exist_ok=True)
        if not font_ok:
            download(url, path, want, timeout=FETCH_TIMEOUT)
        if not lic_ok:
            download(lic_url, lic_path, lic_want, timeout=FETCH_TIMEOUT)
    except (CliError, OSError) as e:
        raise GlyphError(
            "could not fetch %s (%s). Download it from %s, check its sha256 is %s, and put it "
            "at %s with its licence (%s, sha256 %s, at %s); or pass --font with another .ttf"
            % (name, e, url, want, path, lic_url, lic_want, lic_path)
        ) from e
    return path


def load_font(path, cache=None, download=None):
    """(Font, label) of a font: a fetched font's name (from the cache, else
    downloaded and checked), or a path, which is read as it is. A bare
    name that is also a file here is that file."""
    name = os.path.basename(path)
    if not os.path.dirname(path) and name in FETCHED and not os.path.isfile(path):
        full = fetch_font(name, cache or font_cache(), download)
        with open(full, "rb") as f:
            return fontlib.Font(f.read()), name
    with open(path, "rb") as f:
        return fontlib.Font(f.read()), path


def entry_texts(src, pattern):
    """The decoded bytes of every AFS entry whose name matches pattern."""
    pat = pattern.lower().replace("\\", "/")
    for e in src.entries:
        if fnmatch.fnmatchcase(e.name.lower(), pat):
            for _, data in src.unpack(src.read(e)):
                yield data


def find_entry(src, pattern):
    """The bytes of the one AFS entry whose name matches pattern."""
    pat = pattern.lower().replace("\\", "/")
    hits = [e for e in src.entries if fnmatch.fnmatchcase(e.name.lower(), pat)]
    if not hits:
        raise GlyphError("no archive entry matches %r" % pattern)
    # The same file in several regions' archives: the first, by name.
    e = sorted(hits, key=lambda e: e.name)[0]
    return e.name, src.read(e)


def set_glyphs(cfg, s, data, text=None):
    """[(key, codepoint, kind, index bytes)] of the glyphs a set builds, and
    the counts skipped: {'empty': n, 'unmapped': n, 'not in text': n}."""
    gw, gh = cfg["glyph"]
    size = gw * gh * cfg["bpp"] // 8
    n = glyph_count(data, s["header"], size, s["count"])
    if s["layout"] == "utf8-paged":
        if len(data) < s["header"]:
            raise GlyphError("%s: shorter than its header" % s["name"])
        codes = {k: (cp, s["kind"]) for k, cp in utf8_paged_codes(data, s["header"]).items()}
    else:
        codes = jis_codes(n, s["roman_row"], s["kana_row"])
    skipped = {"empty": 0, "unmapped": 0, "not in text": 0}
    out = []
    for k in range(n):
        bits = decode_bits(data, s["header"] + k * size, gw * gh, cfg["bpp"])
        if not any(bits):
            skipped["empty"] += 1
            continue
        if k not in codes:
            skipped["unmapped"] += 1
            continue
        cp, kind = codes[k]
        if (
            s["codes"] == "text"
            and text is not None
            and kind == "full"
            and k // 94 >= 0x30 - 0x21
            and cp not in text
        ):
            skipped["not in text"] += 1
            continue
        out.append((tex_hash(bits), cp, kind, bits))
    return out, skipped


def build(cfg, font, sets, progress=None):
    """{key: [image per scale]} and per-set notes, from the sets' data:
    sets is [(set row, glyphs from set_glyphs)]."""
    glyphs = {}
    notes = []
    cell = cfg["cell"]
    for s, rows in sets:
        placer = Placer(font, s, cell)
        drawn = dup = nofont = 0
        for key, cp, kind, _ in rows:
            gid = font.glyph_index(cp)
            if not gid or not font.outline(gid):
                nofont += 1
                continue
            if key in glyphs:
                dup += 1
                continue
            pl = placer.place(gid, kind)
            if pl is None:
                nofont += 1
                continue
            glyphs[key] = [
                draw(font, gid, pl, sc, cell, s["border"], s["weight"]) for sc in cfg["scales"]
            ]
            drawn += 1
            if progress:
                progress(len(glyphs))
        notes.append((s["name"], drawn, dup, nofont))
    return glyphs, notes


def preview(path, cfg, images, cols=32):
    """A sheet of level images at one scale, white fill and blue-grey border
    on black (the game's main style)."""
    if not images:
        return
    cw, ch = len(images[0][1]), 1
    side = int(math.isqrt(cw))
    cw = ch = side
    rows = (len(images) + cols - 1) // cols
    w, h = cols * cw, rows * ch
    px = bytearray(w * h * 4)
    border, aa, fill = (0x5E, 0x69, 0x85), (0xD7, 0xD9, 0xE0), (0xFF, 0xFF, 0xFF)

    def mix(a, b, t):
        return tuple(int(x + (y - x) * t + 0.5) for x, y in zip(a, b))

    for n, (_, img) in enumerate(images):
        x0, y0 = (n % cols) * cw, (n // cols) * ch
        for y in range(ch):
            for x in range(cw):
                v = img[y * cw + x]
                if v == 0:
                    c = (0, 0, 0)
                elif v < 128:
                    c = mix((0, 0, 0), border, v / 127)
                else:
                    t = (v - 128) / 127
                    c = mix(border, aa, 2 * t) if t < 0.5 else mix(aa, fill, 2 * t - 1)
                o = ((y0 + y) * w + x0 + x) * 4
                px[o : o + 4] = bytes((*c, 255))
    png.write(path, w, h, bytes(px), alpha=False)


def configure(p):
    p.add_argument(
        "--out",
        help="the folder (default dist/enhance/glyphs/); copy glyphs.xrgl to the textures "
        'folder and set textures.glyphs = "glyphs.xrgl"',
    )
    p.add_argument(
        "--font",
        help="an outline font (.ttf) instead of %s, which is fetched on first use" % DEFAULT_FONT,
    )
    p.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="NAME",
        help="build only these sets (repeatable; default all of [enhance.glyphs])",
    )
    p.add_argument(
        "--list", action="store_true", help="print each set's glyph counts, draw nothing"
    )


def glyph_config(m):
    cfg = dict(m.get("enhance", {}).get("glyphs") or {})
    if not cfg:
        raise CliError("game.toml has no [enhance.glyphs]: nothing to build")
    cfg.setdefault("page", [256, 256])
    cfg.setdefault("cell", [22, 22])
    cfg.setdefault("glyph", [20, 20])
    cfg.setdefault("bpp", 2)
    cfg.setdefault("max_index", 3)
    cfg.setdefault("ramp", [0, 1, 2, 3])
    cfg.setdefault("scales", [2, 3, 4])
    cfg.setdefault("font", DEFAULT_FONT)
    cfg.setdefault("codec", "")
    cfg.setdefault("set", [])
    errs = config_problems(cfg)
    if errs:
        raise CliError("game.toml [enhance.glyphs]:\n  " + "\n  ".join(errs))
    cfg["set"] = [full_set(s) for s in cfg["set"]]
    return cfg


def run(a):
    G = host.g()
    cfg = glyph_config(G.m)
    want = set(a.set)
    sets = [s for s in cfg["set"] if not want or s["name"] in want]
    if want - {s["name"] for s in sets}:
        raise CliError("no set named %s" % ", ".join(sorted(want - {s["name"] for s in sets})))
    try:
        src = AfsSource(G.game_files, cfg["afs"], cfg.get("codec", ""))
    except SourceError as e:
        raise CliError("enhance glyphs: %s" % e) from e
    try:
        font, font_label = load_font(a.font or cfg["font"])
    except (OSError, GlyphError, fontlib.FontError) as e:
        raise CliError("enhance glyphs: font: %s" % e) from e
    loaded = []
    for s in sets:
        try:
            name, data = find_entry(src, s["entry"])
        except (GlyphError, SourceError) as e:
            raise CliError("enhance glyphs: set %s: %s" % (s["name"], e)) from e
        text = None
        if s["codes"] == "text":
            text = set()
            for p in s["text"] or [os.path.relpath(G.xbe, G.game_files)]:
                path = os.path.join(G.game_files, p)
                try:
                    with open(path, "rb") as f:
                        text |= text_chars(f.read())
                except OSError as e:
                    raise CliError("enhance glyphs: set %s: text: %s" % (s["name"], e)) from e
            for p in s["text_entries"]:
                found = False
                for blob in entry_texts(src, p):
                    found = True
                    text |= text_chars(blob)
                if not found:
                    raise CliError(
                        "enhance glyphs: set %s: text_entries: no entry matches %r" % (s["name"], p)
                    )
        rows, skipped = set_glyphs(cfg, s, data, text)
        host.say(
            "%s: %s, %d glyphs to draw (%s)"
            % (
                s["name"],
                name,
                len(rows),
                ", ".join("%d %s" % (v, k) for k, v in skipped.items() if v) or "all taken",
            )
        )
        loaded.append((s, rows))
    if a.list:
        return 0
    total = sum(len(r) for _, r in loaded)
    host.say(
        "drawing %d glyphs from %s at %s"
        % (total, font_label, ", ".join("%dx" % v for v in cfg["scales"]))
    )
    step = max(1, total // 10)

    def progress(n):
        if n % step == 0:
            host.say("  %d / %d" % (n, total))

    glyphs, notes = build(cfg, font, loaded, progress)
    for name, drawn, dup, nofont in notes:
        host.say(
            "%s: %d drawn%s%s"
            % (
                name,
                drawn,
                ", %d the same bitmap as an earlier glyph (the first kept)" % dup if dup else "",
                ", %d not in the font (scaled by xBR at run time)" % nofont if nofont else "",
            )
        )
    out = os.path.abspath(a.out) if a.out else os.path.join(G.dist, "enhance", "glyphs")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "glyphs.xrgl")
    try:
        write(path, cfg, glyphs)
    except GlyphError as e:
        raise CliError("enhance glyphs: %s" % e) from e
    host.say("wrote %s (%d glyphs, %d bytes)" % (path, len(glyphs), os.path.getsize(path)))
    s0 = cfg["scales"][0]
    for s, rows in loaded:
        imgs = [(k, glyphs[k][0]) for k, *_ in rows if k in glyphs]
        seen = set()
        imgs = [x for x in imgs if not (x[0] in seen or seen.add(x[0]))]
        sheet = os.path.join(out, "preview-%s-%dx.png" % (s["name"], s0))
        preview(sheet, cfg, imgs)
        host.say("preview: %s" % sheet)
    host.say(
        "both come from the game's glyphs: keep them on this machine. Copy glyphs.xrgl "
        'to the textures folder and set textures.glyphs = "glyphs.xrgl"'
    )
    return 0
