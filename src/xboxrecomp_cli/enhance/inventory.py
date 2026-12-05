"""The texture inventory (D1): what the feeders read and what the runtime
dumped, joined on the hash the runtime's pack looks up.

An archive entry gives a name and the bytes; the dump gives the authoritative
hash, the runtime's facts and the texels. Both: one `joined` entry. Archive
only: `not seen`, unused in the runs made or a hash the feeder got wrong, both
are listed. Dump only: `unnamed`, and still packable from the dumped texels,
which is all a game with no reader has.

The feeder reproduces the guest's bytes: DXT as the file's blocks, an
uncompressed DDS through the swizzle port (the game's D3DX swizzles it on
load), XPR0 data as it is (already in GPU layout). No format change and no
generated levels: a file with one level stays one level. The runtime hashes
only the levels it binds (it clamps to MAX_LOD + 1, and a no-mips run drops the
chain), so a mipped file has one hash per level prefix and the inventory keeps
those the dump confirms. A palettized texture folds the palette the frame
bound into its hash: a colour-mapped TGA is hashed with its own map (tga.py),
and that names a dumped texture only when the game bound that palette, the
origin's `key` saying which entry its load made transparent. Every other
palette only the dump knows.

Where the load changes the bytes, the file's hash is a guess: `not seen` proves
nothing and an entry built on it would never match. A DXT file whose sides are
not powers of two is one case, on every game: the GPU takes none, so the load
must resize it. A game's [enhance.textures] reencodes_small_levels names the
other, a DDS chain with a level under 4x4: its load re-encodes those levels
(measured on one game, where the decoded levels from 4x4 up agree with the file
within the decoders' rounding, those below differ by up to 6, and no such file's
bytes ever hash to a dumped texture; that game has no one-level file with a side
under 4, so none is flagged). A dump still names such a file, by comparing one
small decoded level and then level 0 (`by: content`), and the dump's hash is
then the real one.

A game's load often rebuilds the small levels of a chain (re-encodes those
under 4x4, generates the levels a short file lacks) and each draw's LOD clamp
decides how many levels are hashed, but level 0 stays the file's bytes. The
runtime looks a missed upload up once more by the hash of level 0 alone
(toolkit texture-pack.md, "Level-0 key"), so each file texture also has a
`top` key, its one-level prefix hash, which the pack uses for it. A dump the
exact hashes miss joins its file by that key (`by: top`): from the sidecar's
`top_hash`, or in a dump older than it by level 0's decoded texels.

inventory.json holds names, hashes, sizes, formats, classes, facts and use
counts, never a texel.
"""

import json
import os
import struct

from . import (
    classes,
    dds,
    edges,
    paired,
    raw,
    recolour,
    swizzle,
    texhash,
    tga,
    tiles,
    tim2,
    traced,
    xpr,
)
from .sources import AfsSource, DumpSource, HookArchive, IpkSource, LooseSource, SourceError
from .sources.dump import hash_text

SCHEMA = 1
JOINED, NOT_SEEN, UNNAMED = "joined", "not seen", "unnamed"
FILE_NAME = "inventory.json"
# A TIM2 file's options when the game names none (tim2.py): the PS2's.
TIM2_DEFAULTS = ("ps2", "5551")
# The facts a sidecar hands to the entry as they are. Dumps older than the
# draw facts have no `bump`, `rt` or `drawn_2d`, which reads as unknown.
SIDECAR_KEYS = (
    "format",
    "layout",
    "pitch",
    "wrap_u",
    "wrap_v",
    "min_filter",
    "mag_filter",
    "lod_min",
    "lod_max",
    "cube",
    "palette",
    "palette_len",
    "rt",
    "bump",
    "drawn_2d",
    "top_hash",
)

DDPF_ALPHA = 0x2
DDPF_PALETTE = 0x20
DDPF_LUMINANCE = 0x20000
DDPF_BUMPDUDV = 0x80000
DDSCAPS2_CUBEMAP = 0x200
# The level compared by content first: the largest with at most this many
# texels, cheap to decode in pure Python and enough to rule most textures out.
PROBE_TEXELS = 256
# Two DXT decoders agree within this per channel: rounding of the interpolants.
PROBE_TOLERANCE = 1

# (bits, r, g, b, a): the masks of the uncompressed formats a Direct3D 8
# title's DDS holds, and the guest's name for each.
DDS_MASKS = {
    (32, 0xFF0000, 0xFF00, 0xFF, 0xFF000000): "A8R8G8B8",
    (32, 0xFF0000, 0xFF00, 0xFF, 0): "X8R8G8B8",
    (16, 0xF800, 0x7E0, 0x1F, 0): "R5G6B5",
    (16, 0x7C00, 0x3E0, 0x1F, 0x8000): "A1R5G5B5",
    (16, 0x7C00, 0x3E0, 0x1F, 0): "X1R5G5B5",
    (16, 0xF00, 0xF0, 0xF, 0xF000): "A4R4G4B4",
    (8, 0xFF, 0, 0, 0): "L8",
    (8, 0, 0, 0, 0xFF): "A8",
    (16, 0xFF, 0, 0, 0xFF00): "A8L8",
    (16, 0xFF, 0xFF00, 0, 0): "G8B8",
}


class Candidate:
    """One texture a feeder found: its name and, per level prefix, the hash
    the guest's bytes would have. `hashes` is [(levels, hash text)], empty with
    `note` saying why when this feeder cannot reproduce the guest's bytes."""

    __slots__ = ("source", "name", "entry", "width", "height", "levels", "format", "layout")
    __slots__ += ("hashes", "note", "guess", "probe", "top", "palettes", "plane", "indices")
    __slots__ += ("top_key",)

    def __init__(self, source, name, entry=""):
        self.source = source
        self.name = name
        self.entry = entry
        self.width = self.height = 0
        self.levels = 1
        self.format = ""
        self.layout = ""
        self.hashes = []
        self.note = ""
        # The load re-encodes a level, so `hashes` are not the guest's;
        # `probe` is (level, its block bytes) to name it by content instead,
        # and `top` level 0's blocks, which have the last word.
        self.guess = False
        self.probe = None
        self.top = None
        # A P8 file's [(key, hash)], one per palette its load may give it:
        # a dump has to confirm one, so `hashes` stays empty (tga.py).
        self.palettes = []
        # An index plane's hash text, the key of its recolour entry, and
        # (its bytes, swizzled?) to name a dump's P8 by its colours.
        self.plane = ""
        self.indices = None
        # The level-0 key (the runtime's fallback) when level 0 is the
        # guest's bytes; `top` then holds those bytes while a dump without
        # `top_hash` may need them (scan).
        self.top_key = ""


def _prefix_hashes(data, extents):
    """[(levels, hash text)], one per prefix of `extents` (bytes per level)."""
    lengths = []
    n = 0
    for x in extents:
        n += x
        lengths.append(n)
    hs = texhash.tex_hash_prefixes(data, lengths)
    return [(i + 1, hash_text(h)) for i, h in enumerate(hs)]


def _level_sizes(w, h, levels):
    out = []
    for _ in range(levels):
        out.append((w, h))
        w, h = max(1, w // 2), max(1, h // 2)
    return out


def dds_format(data):
    """(format name, bytes a texel), a DXT's bytes a texel 0, or (None, why)."""
    pf_flags, fourcc, bits = struct.unpack_from("<I4sI", data, 80)
    if pf_flags & 0x4:
        if fourcc in dds.BLOCK_BYTES:
            return fourcc.decode(), 0
        return None, "format %s" % fourcc.decode("latin-1").strip("\0 ")
    if pf_flags & DDPF_PALETTE:
        return None, "P8: the hash folds a palette only a dump knows"
    r, g, b, a = struct.unpack_from("<IIII", data, 92)
    if not pf_flags & DDPF_ALPHA and not pf_flags & 0x1:
        a = 0
    name = DDS_MASKS.get((bits, r, g, b, a))
    if name is None and pf_flags & DDPF_BUMPDUDV and bits == 16:
        name = "V8U8"
    if name is None:
        return None, "format of %d bits, masks %08X %08X %08X %08X" % (bits, r, g, b, a)
    return name, bits // 8


def from_dds(c, data, reencodes=False):
    """Fill a candidate from a DDS, by the game's D3DX load rules only.
    `reencodes`: the game's load re-encodes a chain's levels under 4x4."""
    d = dds.parse(data)
    c.width, c.height, c.levels = d.width, d.height, d.levels
    if struct.unpack_from("<I", data, 112)[0] & DDSCAPS2_CUBEMAP:
        c.note = "a cube map"
        return
    name, bpp = dds_format(data)
    if name is None:
        c.note = bpp
        return
    c.format = name
    if d.dxt:
        c.layout = "dxt"
        sizes = _level_sizes(d.width, d.height, d.levels)
        bb = dds.BLOCK_BYTES[d.fourcc]
        ext = [((w + 3) // 4) * ((h + 3) // 4) * bb for w, h in sizes]
        c.hashes = _prefix_hashes(d.data, ext)
        npot = not swizzle.is_pow2(d.width) or not swizzle.is_pow2(d.height)
        small = d.levels > 1 and any(min(w, h) < 4 for w, h in sizes)
        c.top = d.data[: ext[0]]
        if npot or (reencodes and small):
            c.guess = True
            c.probe = _probe(d.data, sizes, ext)
        # A re-encode spares level 0; a resize does not.
        _set_top(c, not npot)
        return
    c.layout = "swizzled"
    if not swizzle.is_pow2(d.width) or not swizzle.is_pow2(d.height):
        c.note = "%dx%d is not a power of two: the game resizes it on load" % (d.width, d.height)
        return
    sizes = _level_sizes(d.width, d.height, d.levels)
    guest = []
    off = 0
    for w, h in sizes:
        n = w * h * bpp
        if off + n > len(d.data):
            c.note = "%s data truncated" % name
            return
        guest.append(swizzle.swizzle(d.data[off : off + n], w, h, bpp))
        off += n
    c.hashes = _prefix_hashes(b"".join(guest), [len(g) for g in guest])
    c.top = guest[0]
    _set_top(c, True)


def _set_top(c, ok):
    """The candidate's level-0 key, when its level 0 is the guest's bytes. A
    one-level file's hash is that key already, and still names the dumps of
    the chains the game generates under it."""
    if ok and c.hashes:
        c.top_key = c.hashes[0][1]


def from_tga(c, data):
    """A colour-mapped TGA's P8 hashes, one per palette tga.keys tries; any
    other TGA only with its size and why it has no hash."""
    if len(data) >= 16:
        c.width, c.height = struct.unpack_from("<HH", data, 12)
    try:
        t = tga.parse_indexed(data)
    except tga.TgaError as e:
        c.note = str(e)
        return
    c.format, c.layout = "P8", "swizzled"
    if not swizzle.is_pow2(t.width) or not swizzle.is_pow2(t.height):
        c.note = "%dx%d is not a power of two: the game resizes it on load" % (t.width, t.height)
        return
    h = texhash.tex_hash(swizzle.swizzle(t.indices, t.width, t.height, 1))
    c.plane, c.indices = hash_text(h), (t.indices, False)
    for key in tga.keys(t):
        pal = texhash.tex_hash(tga.guest_palette(tga.keyed(t.colors, key)))
        # nv2a_stage_hash: the palette's hash folded in, times 31.
        c.palettes.append((key, hash_text(h ^ (pal * 31 & texhash.MASK))))
    c.note = "a P8 TGA no dump confirms: the game may give it another palette"


def _probe(data, sizes, ext):
    """(level, its bytes): the level compared with a dumped one."""
    off = 0
    for i, (w, h) in enumerate(sizes):
        if w * h <= PROBE_TEXELS or i == len(sizes) - 1:
            return i, data[off : off + ext[i]]
        off += ext[i]
    return 0, b""


def _same_level(rgba, bgra, tol=PROBE_TOLERANCE):
    """Whether a decoded level is the dumped one, within the decoders' rounding
    (tol). A fully transparent texel's color means nothing."""
    if len(rgba) != len(bgra):
        return False
    for i in range(0, len(rgba), 4):
        if abs(rgba[i + 3] - bgra[i + 3]) > tol:
            return False
        if rgba[i + 3] == 0:
            continue
        if (
            abs(rgba[i] - bgra[i + 2]) > tol
            or abs(rgba[i + 1] - bgra[i + 1]) > tol
            or abs(rgba[i + 2] - bgra[i]) > tol
        ):
            return False
    return True


def _name_by_content(guesses, entries, texture_of):
    """Hand the guessed candidates the dumped textures their content matches.
    Returns the candidates left with no match."""
    wanted = {}
    for h, e in entries.items():
        if e["status"] == UNNAMED and e.get("layout") == "dxt" and h in texture_of:
            key = (e["width"], e["height"], e.get("format"), e["levels"])
            wanted.setdefault(key, []).append(e)
    level_of = {}
    left = []
    for c in guesses:
        rows = wanted.get((c.width, c.height, c.format, c.levels), ())
        hit = False
        if rows and c.probe:
            fmt = c.format.encode()
            level, blocks = c.probe
            w, h = _level_sizes(c.width, c.height, c.levels)[level]
            rgba = dds.decode_level(fmt, w, h, blocks)
            top = None
            for e in rows:
                key = (e["hash"], level)
                if key not in level_of:
                    level_of[key] = _dump_level(texture_of[e["hash"]], level)
                if not _same_level(rgba, level_of[key]):
                    continue
                # A small level can be one color or one shared detail; two
                # textures may agree there and nowhere else.
                if level:
                    if top is None:
                        top = dds.decode_level(fmt, c.width, c.height, c.top)
                    if not _same_level(top, _dump_level(texture_of[e["hash"]], 0)):
                        continue
                e["origins"].append(dict(_origin(c), by="content"))
                _keep_top(e, c)
                hit = True
        if not hit:
            left.append(c)
    for rows in wanted.values():
        for e in rows:
            if e["origins"]:
                e["status"] = JOINED
    return left


def _dump_level(tex, level):
    try:
        return tex.read().levels_bgra()[level][2]
    except (SourceError, IndexError):
        return b""


def _from_xpr_dds(c, t):
    """A texture out of an XPR0: in GPU layout already, hashed as it is."""
    c.width, c.height, c.levels = t.width, t.height, t.levels
    c.format = t.fourcc.decode()
    sizes = _level_sizes(t.width, t.height, t.levels)
    if t.dxt:
        c.layout = "dxt"
        bb = dds.BLOCK_BYTES[t.fourcc]
        ext = [((w + 3) // 4) * ((h + 3) // 4) * bb for w, h in sizes]
    else:
        c.layout = "swizzled"
        bpp = next(b for n, b in xpr.RAW_FORMATS.values() if n == t.fourcc)
        ext = [w * h * bpp for w, h in sizes]
    c.hashes = _prefix_hashes(t.data, ext)
    c.top = t.data[: ext[0]]
    _set_top(c, True)


def _from_paired(source, name, data):
    """A file's P8 textures with their palettes (paired.py): an exact
    candidate per (texture, palette), and the plane's own."""
    out = []
    for t in paired.textures(data):
        ext = [w * h for w, h in _level_sizes(t.width, t.height, t.levels)]
        lengths = [sum(ext[: i + 1]) for i in range(len(ext))]
        prefixes = texhash.tex_hash_prefixes(t.indices, lengths)
        for k, (_, pal) in enumerate(t.palettes):
            fold = texhash.tex_hash(pal) * 31 & texhash.MASK
            c = Candidate(source, t.name(name, k), name)
            c.hashes = [(i + 1, hash_text(p ^ fold)) for i, p in enumerate(prefixes)]
            out.append(c)
        c = Candidate(source, t.name(name), name)
        c.plane, c.indices = hash_text(t.plane), (t.indices, True)
        out.append(c)
        for c in out[-len(t.palettes) - 1 :]:
            c.width, c.height, c.levels = t.width, t.height, t.levels
            c.format, c.layout = "P8", "swizzled"
    if not out:
        # A glob that names another container: listed, not guessed at.
        c = Candidate(source, name, name)
        c.note = "no P8 texture in the paired layout (enhance/paired.py)"
        out.append(c)
    return out


def tim2_names(name, pics, skipped):
    """[(picture, its name)]: the file's own name for a lone picture, else
    `<file>/#<index>`."""
    if len(pics) + len(skipped) == 1:
        return [(t, name) for t in pics]
    return [(t, "%s/#%d" % (name, t.index)) for t in pics]


def _from_tim2(source, name, data, opts):
    """A TIM2 file's indexed pictures (tim2.py), each as the P8 a port that
    keeps the indices uploads: a recolour candidate under its plane, and an
    exact one, `<picture>/clut`, under the file's 256 colours when the
    options say the port binds those."""
    pics, skipped = tim2.pictures(data, *opts)
    out = []
    for t, pname in tim2_names(name, pics, skipped):
        group = []
        if not swizzle.is_pow2(t.width) or not swizzle.is_pow2(t.height):
            c = Candidate(source, pname, name)
            c.note = "%dx%d is not a power of two: the port resizes it" % (t.width, t.height)
            c.width, c.height = t.width, t.height
            out.append(c)
            continue
        plane = texhash.tex_hash(swizzle.swizzle(t.indices, t.width, t.height, 1))
        if t.exact and t.bits == 8 and len(t.colours) == 256:
            fold = texhash.tex_hash(tga.guest_palette(t.colours)) * 31 & texhash.MASK
            c = Candidate(source, pname + "/clut", name)
            c.hashes = [(1, hash_text(plane ^ fold))]
            group.append(c)
        c = Candidate(source, pname, name)
        c.plane, c.indices = hash_text(plane), (t.indices, False)
        group.append(c)
        for c in group:
            c.width, c.height, c.levels = t.width, t.height, 1
            c.format, c.layout = "P8", "swizzled"
        out += group
    for i, why in skipped:
        c = Candidate(source, "%s/#%d" % (name, i), name)
        c.note = why
        out.append(c)
    return out


def candidates(source, name, data, reencodes=False, tim2_opts=None):
    """The textures in one file, by what its bytes are; [] when it holds none.
    The `paired` source's files are read for their resource headers alone.
    `tim2_opts`: (tim2_alpha, tim2_clut16), the game's [enhance.textures]."""
    try:
        if source == "paired":
            return _from_paired(source, name, data)
        if tim2.is_tim2(data):
            return _from_tim2(source, name, data, tim2_opts or TIM2_DEFAULTS)
        if xpr.is_mix(data):
            return _from_container(source, name, xpr.parse_mix(data, raw=True))
        if data[:4] == xpr.XPR_MAGIC:
            rows = [("#%d" % i,) + t for i, t in enumerate(xpr.parse_xpr(data, 0, raw=True))]
            return _from_container(source, name, rows)
        if data[:4] == dds.MAGIC:
            c = Candidate(source, name)
            from_dds(c, data, reencodes)
            return [c]
        if name.endswith(".tga"):
            c = Candidate(source, name)
            from_tga(c, data)
            return [c]
    except (dds.DdsError, xpr.XprError, tim2.Tim2Error, struct.error, ValueError) as e:
        c = Candidate(source, name)
        c.note = str(e)
        return [c]
    return []


def _from_container(source, name, rows):
    out = []
    for sub, t, note in rows:
        c = Candidate(source, name + "/" + sub.lower() if sub else name, name)
        if t is None:
            c.note = note.removeprefix("skipped: ")
        else:
            _from_xpr_dds(c, t)
        out.append(c)
    return out


def _origin(c):
    o = {"source": c.source, "name": c.name}
    if c.entry:
        o["entry"] = c.entry
    if c.levels > 1:
        # The file's chain, which the dump's bound levels may stop short of.
        o["levels"] = c.levels
    return o


def _chain_texels(w, h, levels):
    return sum(a * b for a, b in _level_sizes(w, h, levels))


def _texels_of(meta):
    """Texels in a dumped texture's levels: a linear one has only level 0,
    and its pitch-based hash is of no use for anything else."""
    return _chain_texels(meta["width"], meta["height"], meta.get("levels") or 1)


def _dump_entry(h, tex, name, volatile):
    meta = tex.meta
    e = {
        "hash": h,
        "status": UNNAMED,
        "origins": [],
        "width": meta["width"],
        "height": meta["height"],
        "levels": meta.get("levels") or 1,
        "texels": _texels_of(meta),
        "scenes": {name: tex.uses},
        "uses": tex.uses,
        "has_texels": bool(tex.path),
        "volatile": h in volatile,
    }
    for k in SIDECAR_KEYS:
        if k in meta:
            e[k] = meta[k]
    # Traced runs only; written by RECOMP_TRACE=tex_mag beside the dump.
    mag = traced.figure_of(meta)
    if mag is not None:
        e["mag_scale1"] = mag
        e["draws"] = meta.get("mag_draws", 0)
    spans = tiles.spans_of(meta)
    if spans is not None:
        e.update(spans)
    return e


def _merge_dump(e, other, name, tex, volatile):
    """Another scene's sidecar of a hash already in: the figures add up."""
    e["scenes"][name] = e["scenes"].get(name, 0) + tex.uses
    e["uses"] += tex.uses
    e["has_texels"] = e["has_texels"] or bool(tex.path)
    e["volatile"] = e["volatile"] or other in volatile
    mag = traced.figure_of(tex.meta)
    if mag is not None:
        # The largest scene's p90, not a p90 of every scene's draws pooled.
        e["mag_scale1"] = max(e.get("mag_scale1", 0), mag)
        e["draws"] = e.get("draws", 0) + tex.meta.get("mag_draws", 0)
    spans = tiles.spans_of(tex.meta)
    if spans is not None:
        tiles.merge(e, spans)
    # 2D only if every scene that drew it says so: no `drawn_2d` is a scene
    # that only loaded the texture, which has no say. One read as slopes or
    # rendered to anywhere is that everywhere.
    if "drawn_2d" in tex.meta:
        e["drawn_2d"] = e.get("drawn_2d", True) and tex.meta["drawn_2d"]
    for k in ("bump", "rt"):
        if tex.meta.get(k):
            e[k] = True
    if e.get("bump") is True:
        # Read as slopes in this scene: no figure, as traced.figure_of.
        e.pop("mag_scale1", None)
        e.pop("draws", None)
    # It decides the build's padding, so not whichever scene came first.
    for k in ("wrap_u", "wrap_v"):
        if tex.meta.get(k):
            e[k] = edges.merged_address(e.get(k), tex.meta[k])


def _alpha_used(tex):
    """Whether the dumped texels use their alpha; None when they cannot say."""
    if not tex.path:
        return None
    try:
        return tex.read().alpha_used()
    except SourceError:
        return None


def _palette_variants(entries, dumps):
    """How many hashes each palettized image has: one address and size, one
    hash per palette the game bound there."""
    groups = {}
    for d in dumps:
        for h, t in d.textures.items():
            if t.meta.get("palette") or t.meta.get("format") == "P8":
                key = (t.meta.get("offset"), t.meta["width"], t.meta["height"])
                groups.setdefault(key, set()).add(h)
    for hs in groups.values():
        for h in hs:
            if h in entries:
                entries[h]["palette_variants"] = len(hs)


def join(cands, dumps):
    """(entries by hash, the candidates no hash could be made for)."""
    entries = {}
    volatile = set()
    for d in dumps:
        volatile |= d.volatile
    for d in dumps:
        for h, t in d.textures.items():
            if h in entries:
                _merge_dump(entries[h], h, d.name, t, volatile)
                continue
            entries[h] = _dump_entry(h, t, d.name, volatile)
            used = _alpha_used(t)
            if used is not None:
                entries[h]["alpha_used"] = used
    _palette_variants(entries, dumps)
    dumped = set(entries)
    unhashed = []
    texture_of = {}
    by_top = {}
    for d in dumps:
        for h, t in d.textures.items():
            if t.path:
                texture_of.setdefault(h, t)
            top = str(t.meta.get("top_hash") or "").upper()
            if top:
                by_top.setdefault(top, set()).add(h)
    rest = []
    guesses = []
    planes = []
    tops = []
    for c in cands:
        if c.plane:
            planes.append(c)
        if c.palettes:
            # A map whose last entry is transparent already keys to the same
            # palette: one origin per hash, the unkeyed one (listed first).
            hit = {}
            for k, h in c.palettes:
                if h in dumped:
                    hit.setdefault(h, k)
            for h, k in hit.items():
                e = entries[h]
                e["status"] = JOINED
                e["origins"].append(dict(_origin(c), key=k) if k is not None else _origin(c))
            if not hit and not c.plane:
                unhashed.append(c)
            continue
        if not c.hashes:
            if not c.plane:
                unhashed.append(c)
            continue
        hit = [h for _, h in c.hashes if h in dumped]
        for h in hit:
            e = entries[h]
            e["status"] = JOINED
            e["origins"].append(_origin(c))
            _keep_top(e, c)
        # Other chains of the same file (another draw's LOD clamp, levels the
        # game rebuilt) by the sidecar's level-0 key.
        for h in sorted(by_top.get(c.top_key, ())) if c.top_key else ():
            if h in hit:
                continue
            e = entries[h]
            e["status"] = JOINED
            e["origins"].append(dict(_origin(c), by="top"))
            _keep_top(e, c)
            hit.append(h)
        if c.top is not None:
            tops.append(c)
        if hit:
            continue
        (guesses if c.guess else rest).append(c)
    named = set(id(c) for c in _name_by_content(guesses, entries, texture_of))
    rest += [c for c in guesses if id(c) in named]
    # And by level 0's texels in a dump older than `top_hash`: every
    # candidate, since one a dump named exactly may have other chains too.
    joined = _join_by_top(tops, entries, texture_of)
    rest = [c for c in rest if id(c) not in joined]
    for c in rest:
        # Not seen: keyed by the whole chain, the prefixes kept so a later
        # dump, or whoever reads the list, can tell a wrong hash from an
        # unused texture.
        levels, h = c.hashes[-1]
        e = entries.get(h)
        if e is None:
            e = entries[h] = {
                "hash": h,
                "status": NOT_SEEN,
                "origins": [],
                "width": c.width,
                "height": c.height,
                "levels": levels,
                "format": c.format,
                "layout": c.layout,
                "texels": _chain_texels(c.width, c.height, levels),
                "scenes": {},
                "uses": 0,
                "has_texels": False,
            }
            if len(c.hashes) > 1:
                e["prefixes"] = [{"levels": lv, "hash": p} for lv, p in c.hashes]
            # A guess's chain is not the guest's, but a level 0 that is
            # keys the entry all the same.
            if c.guess and not c.top_key:
                e["hash_guess"] = True
            _keep_top(e, c)
        e["origins"].append(_origin(c))
    _plane_entries(entries, planes, dumps)
    return entries, unhashed


def _keep_top(e, c):
    """The entry's pack key: its file's level 0 (the runtime's fallback finds
    every chain of it), unless that is the entry's hash already."""
    if c.top_key and c.top_key != e["hash"] and "top" not in e:
        e["top"] = c.top_key


def _block_texels(fourcc, data, w, bx, by):
    """RGBA of one 4x4 DXT block of a level, with its (x, y) origin."""
    bb = dds.BLOCK_BYTES[fourcc]
    off = (by * ((w + 3) // 4) + bx) * bb
    return dds.decode_level(fourcc, 4, 4, data[off : off + bb], nv2a=True)


def _same_block(rgba, bgra, w, h, bx, by, tol=0):
    """Whether a decoded 4x4 block is the dumped level's there (_same_level)."""
    for k in range(16):
        x, y = bx * 4 + (k & 3), by * 4 + (k >> 2)
        if x >= w or y >= h:
            continue
        i, j = k * 4, (y * w + x) * 4
        if abs(rgba[i + 3] - bgra[j + 3]) > tol:
            return False
        if rgba[i + 3] == 0:
            continue
        if (
            abs(rgba[i] - bgra[j + 2]) > tol
            or abs(rgba[i + 1] - bgra[j + 1]) > tol
            or abs(rgba[i + 2] - bgra[j]) > tol
        ):
            return False
    return True


def _top_rgba(c):
    """Level 0 of a candidate kept for the comparison, as RGBA, or None."""
    if c.layout == "dxt":
        return dds.decode_level(c.format.encode(), c.width, c.height, c.top, nv2a=True)
    if not raw.bytes_per_texel(c.format):
        return None
    return raw.decode_level(c.format, c.width, c.height, c.top, True, None)


def _join_by_top(cands, entries, texture_of):
    """Join the unnamed mipped dumps that carry no `top_hash` (dumps older
    than it) to the file whose level 0 their level 0 decodes as, texel for
    texel with the runtime's own widening (dds nv2a): the load rebuilt only
    the small levels. Exact, not within the rounding _name_by_content
    allows: the join re-keys the entry to the file's level-0 key, so a near
    match would trade the dump's exact hit for a key the game's upload never
    has. Returns the ids of the candidates that joined one."""
    wanted = {}
    for h, e in entries.items():
        t = texture_of.get(h)
        if e["status"] == UNNAMED and t is not None and _wants_top(t):
            wanted.setdefault((e["width"], e["height"], e.get("format")), []).append(e)
    joined = set()
    if not wanted:
        return joined
    top_of = {}
    for c in cands:
        rows = wanted.get((c.width, c.height, c.format)) if c.top_key and c.top else None
        if not rows:
            continue
        w, h = c.width, c.height
        bw, bh = (w + 3) // 4, (h + 3) // 4
        # Five blocks of level 0 first, the corners and the centre: they rule
        # out nearly every other file before the whole level is decoded.
        spots = sorted({(0, 0), (bw - 1, 0), (0, bh - 1), (bw - 1, bh - 1), (bw // 2, bh // 2)})
        blocks = None
        rgba = None
        for e in rows:
            if e["status"] != UNNAMED:
                continue
            if e["hash"] not in top_of:
                top_of[e["hash"]] = _dump_level(texture_of[e["hash"]], 0)
            bgra = top_of[e["hash"]]
            if c.layout == "dxt":
                fourcc = c.format.encode()
                if blocks is None:
                    blocks = [_block_texels(fourcc, c.top, w, bx, by) for bx, by in spots]
                if not all(_same_block(b, bgra, w, h, *s) for b, s in zip(blocks, spots)):
                    continue
            if rgba is None:
                rgba = _top_rgba(c) or b""
            if not _same_level(rgba, bgra, 0):
                continue
            e["status"] = JOINED
            e["origins"].append(dict(_origin(c), by="top"))
            _keep_top(e, c)
            joined.add(id(c))
    return joined


def _same_colours(idx, words):
    """Whether one colour per index explains a dumped level: the plane is
    the texture's, under whatever palette the run bound."""
    seen = {}
    for i, c in zip(idx, words):
        if seen.setdefault(i, c) != c:
            return False
    return True


def _by_colours(planes, dumps):
    """{dump hash: plane hash} of the P8 textures a dump older than the
    plane hash holds, each named by the one plane of its size whose indices
    its colours follow. Two such planes name nothing."""
    by_size = {}
    for c in planes:
        if c.indices is not None:
            by_size.setdefault((c.width, c.height), {})[c.plane] = c
    out = {}
    idx_of = {}
    for d in dumps:
        for h, t in d.textures.items():
            m = t.meta
            if m.get("format") != "P8" or m.get("plane_hash") or not t.path or h in out:
                continue
            rows = by_size.get((m["width"], m["height"]))
            if not rows:
                continue
            try:
                w, ht, bgra = t.read().levels_bgra()[0]
            except (SourceError, IndexError):
                continue
            words = struct.unpack("<%dI" % (w * ht), bgra)
            if len(set(words)) < 2:
                # One colour fits every plane of the size: it names none.
                continue
            hits = []
            for p, c in rows.items():
                if p not in idx_of:
                    data, swz = c.indices
                    idx_of[p] = recolour.plane_indices(c.width, c.height, data, swz)
                if _same_colours(idx_of[p], words):
                    hits.append(p)
            if len(hits) == 1:
                out[h] = hits[0]
    return out


def _plane_entry(h, w, ht, levels):
    return {
        "hash": h,
        "status": NOT_SEEN,
        "origins": [],
        "width": w,
        "height": ht,
        "levels": levels,
        "format": "P8",
        "layout": "swizzled",
        "texels": _chain_texels(w, ht, levels),
        "scenes": {},
        "uses": 0,
        "has_texels": True,
        "recolour": True,
        "palettes": [],
    }


def _link(e, d, h, t):
    """A dumped palette of the plane: its hash listed, its run's facts the
    plane's, as _merge_dump folds scenes."""
    if h in e["palettes"]:
        return
    e["palettes"].append(h)
    e["palettes"].sort()
    e["scenes"][d.name] = e["scenes"].get(d.name, 0) + t.uses
    e["uses"] += t.uses
    m = t.meta
    for k in ("min_filter", "mag_filter", "lod_min", "lod_max"):
        if k in m and k not in e:
            e[k] = m[k]
    if "drawn_2d" in m:
        e["drawn_2d"] = e.get("drawn_2d", True) and m["drawn_2d"]
    for k in ("bump", "rt"):
        if m.get(k):
            e[k] = True
    for k in ("wrap_u", "wrap_v"):
        if m.get(k):
            e[k] = edges.merged_address(e.get(k), m[k])


def _plane_entries(entries, planes, dumps):
    """The recolour entries (D5): one per index plane a file or a dump's .xti
    holds, keyed by the plane hash, with the palettes the dumps saw it under
    and their facts. A plane only a sidecar names has no indices to build
    from: its palettes keep their exact entries, and no more."""
    out = {}
    for c in planes:
        e = out.get(c.plane)
        if e is None:
            e = out[c.plane] = _plane_entry(c.plane, c.width, c.height, c.levels)
        elif (e["width"], e["height"]) != (c.width, c.height):
            # The same bytes at another size: the first plane keeps the key,
            # and this one is no origin of it.
            continue
        e["origins"].append(_origin(c))
    for d in dumps:
        for h, (_, w, ht, levels) in d.planes.items():
            e = out.get(h)
            if e is None:
                e = out[h] = _plane_entry(h, w, ht, levels)
                e["status"] = UNNAMED
            elif e["status"] == NOT_SEEN:
                e["status"] = JOINED
    named = _by_colours(planes, dumps)
    for d in dumps:
        for h, t in d.textures.items():
            p = str(t.meta.get("plane_hash") or named.get(h, "")).upper()
            if not p:
                continue
            if h in entries:
                entries[h]["plane"] = p
            e = out.get(p)
            if e is None:
                continue
            if e["status"] == NOT_SEEN:
                e["status"] = JOINED
            _link(e, d, h, t)
    for h, e in out.items():
        if h in entries:
            # The hash is of the bytes, not the format: a flat plane can hold
            # the bytes of a one-colour texture of another format and size.
            # The exact entry keeps the key, and says so; a flat plane has
            # nothing to upscale.
            entries[h]["plane_clash"] = [o["name"] for o in e["origins"]] or [h]
            continue
        entries[h] = e


def inherit_planes(entries, cfg=None):
    """Each exact palette entry with no name of its own (only a dump saw it)
    takes its index plane's file origins as `plane_origins`, so it is classed
    as that file is (class, language, font atlas, rules): unnamed, it fell to
    `world`, and a HUD picture's exact entry went through the world class's
    model while its plane's entry was `ui` (Auto Modellista's cockpit and
    meter). Only a plane of the entry's own size counts: the hash names
    bytes, and another size is another picture. The origins never feed the
    texels: those stay the dump's. With `cfg`, such entries are classified
    again, for an inventory written before this. `entries` is a list or a
    {hash: entry}; returns how many took origins."""
    rows = list(entries.values()) if isinstance(entries, dict) else entries
    planes = {e["hash"]: e for e in rows if e.get("recolour")}
    n = 0
    for e in rows:
        p = planes.get(e.get("plane", ""))
        if e.get("recolour") or e.get("origins") or p is None or not p.get("origins"):
            continue
        if (p.get("width"), p.get("height")) != (e.get("width"), e.get("height")):
            continue
        keep = ("source", "name", "entry")
        origins = [{k: o[k] for k in keep if o.get(k)} for o in p["origins"]]
        if e.get("plane_origins") != origins:
            e["plane_origins"] = origins
            if cfg is not None:
                classes.classify(e, cfg)
        n += 1
    return n


def open_sources(cfg, kinds, dump_dirs, game_files, repo):
    """(feeders, dumps) of the kinds in order; SourceError or OSError when one
    cannot be opened."""
    feeders, dumps = [], []
    for kind in kinds:
        if kind == "dump":
            dumps += [DumpSource(d) for d in dump_dirs]
        elif kind == "archive":
            feeders += [IpkSource(game_files, a) for a in cfg["archives"]]
        elif kind == "hook":
            feeders += [HookArchive(game_files, a, cfg["hook"], repo) for a in cfg["archives"]]
        elif kind == "loose":
            feeders.append(LooseSource(game_files, cfg["loose"]))
        elif kind == "paired":
            feeders.append(LooseSource(game_files, cfg["paired"], "paired", ()))
        elif kind == "afs":
            feeders.append(AfsSource(game_files, cfg["afs"], cfg["codec"], cfg["split"]))
    for f in feeders:
        f.tim2 = cfg.get("tim2", TIM2_DEFAULTS)
    return feeders, dumps


def _wants_top(t):
    """Whether a dumped texture may join a file by level 0's decoded texels:
    mipped, its texels dumped, and no `top_hash` to join by."""
    m = t.meta
    return (
        bool(t.path)
        and (m.get("levels") or 1) > 1
        and not m.get("top_hash")
        and not m.get("cube")
        and m.get("layout") in ("dxt", "swizzled")
        and m.get("format") != "P8"
    )


def scan(feeders, dumps=(), reencodes=False):
    """Every candidate of the feeders, in their order. A candidate keeps its
    level 0 bytes only if a dump may be compared with it: a guess when a dump
    holds its shape, a mipped file when a dump without `top_hash` has its size
    and format. A game has thousands, and every file's level 0 would stay in
    memory."""
    shapes = set()
    tops = set()
    for d in dumps:
        for t in d.textures.values():
            if t.path:
                m = t.meta
                shapes.add((m["width"], m["height"], m.get("format"), m.get("levels") or 1))
                if _wants_top(t):
                    tops.add((m["width"], m["height"], m.get("format")))
    out = []
    for src in feeders:
        for path, data in src.items():
            for c in candidates(src.name, path, data, reencodes, getattr(src, "tim2", None)):
                guess = c.guess and (c.width, c.height, c.format, c.levels) in shapes
                if c.guess and not guess:
                    c.probe = None
                if not guess and not (c.top_key and (c.width, c.height, c.format) in tops):
                    c.top = None
                out.append(c)
    return out


def build(cfg, feeders, dumps):
    """The inventory document."""
    entries, unhashed = join(scan(feeders, dumps, cfg["reencodes_small_levels"]), dumps)
    inherit_planes(entries)
    rows = [classes.classify(entries[h], cfg) for h in sorted(entries)]
    return {
        "schema": SCHEMA,
        "sources": [s.name for s in feeders],
        "dumps": [
            {
                "name": d.name,
                "textures": len(d.textures),
                "volatile_addresses": d.volatile_addresses,
                "bad_facts": d.bad_facts,
                "problems": d.problems,
            }
            for d in dumps
        ],
        "entries": rows,
        "unhashed": [
            {
                "source": c.source,
                "name": c.name,
                "width": c.width,
                "height": c.height,
                "why": c.note,
            }
            for c in unhashed
        ],
    }


def not_seen(doc):
    return [e for e in doc["entries"] if e["status"] == NOT_SEEN]


def unnamed(doc):
    return [e for e in doc["entries"] if e["status"] == UNNAMED]


def counts(doc):
    """{class: {entries, packable, texels}} and {skip reason: entries}."""
    per = {c: {"entries": 0, "packable": 0, "texels": 0} for c in classes.CLASSES}
    skipped = {}
    for e in doc["entries"]:
        r = per[e["class"]]
        r["entries"] += 1
        r["texels"] += e["texels"]
        if e["skip"]:
            skipped[e["skip"]] = skipped.get(e["skip"], 0) + 1
        else:
            r["packable"] += 1
    return per, skipped


def write(doc, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def load(path):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise ValueError("not an inventory of schema %d" % SCHEMA)
    return doc
