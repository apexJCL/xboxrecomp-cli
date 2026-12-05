"""The texture pack file (toolkit docs/formats/texture-pack.md, "XRTP") and
the manifest written beside it for people.

  header  "XRTP", u32 version 2, u32 count, u32 scale, u64 index offset,
          u32 text scale (0: the header scale), u32 reserved 0
  index   count x 32 bytes sorted by hash: u64 hash, u32 w, u32 h,
          u32 levels, u32 flags, u64 payload offset
  payload per entry, one u32 A8R8G8B8 texel per pixel, little-endian:
          the bytes B, G, R, A in memory, as the runtime uploads them; or,
          with FLAG_BC3, BC3 blocks of one level, rows of blocks top down

The flags carry the entry's kind in bits 0-1 (art, font, text), which the
runtime switches off per kind, and FLAG_BC3. Version 1 had no flags and no
text scale; read_header still accepts it.

Version 3 (write's version=3) adds the kind `world`, FLAG_BC1, chains of any
of the three encodings (level 0 first, each level halving, floor, minimum 1;
a level under 4x4 is still whole blocks) and turns the reserved u32 into
`classes`, one bit per kind present, which the runtime only logs. `xbr enhance
hud` keeps writing version 2, its bytes unchanged.

Version 4 adds FLAG_DETILE_HEX, on world entries only: the runtime samples a
marked entry hex-tiled when the player turns textures.detile on. The build
writes version 4 only when some entry is marked, so a pack without marks
keeps its version 3 bytes.

Version 5 adds FLAG_RECOLOUR: the entry is a P8 index plane's (recolour.py),
keyed by the plane hash, its payload (i0, i1, w, 0) bytes per texel that the
runtime turns into colours with the palette bound at the upload. Never with
a block flag. The build writes version 5 only when it holds such an entry.

Version 6 adds FLAG_MIP_BLEND: under a guest texture of one level the
runtime blends the entry's chain between levels, half a level sharp, instead
of taking the nearest. The build marks the chains of `mips = "guest"` and
writes version 6 only when an entry is marked.

Version 7 adds FLAG_ASTC: the payload is ASTC LDR blocks, 16 bytes each, of
the square footprint in bits 10-12 (ASTC_SIDES), each level's last row and
column of blocks padded; the sides need not be whole blocks. The stock
transcode cache (stock.py, the runtime's textures.stock) is made of these,
for GPUs without BC. Never with a BC flag or recolour.
"""

import contextlib
import hashlib
import json
import os
import struct

MAGIC = b"XRTP"
VERSION = 2
VERSION_CHAINS = 3
VERSION_DETILE = 4
VERSION_RECOLOUR = 5
VERSION_BLEND = 6
VERSION_ASTC = 7
VERSIONS = (1, 2, 3, 4, 5, 6, 7)
HEADER = struct.Struct("<4sIIIQQ")
ENTRY = struct.Struct("<QIIIIQ")

KIND_ART, KIND_FONT, KIND_TEXT, KIND_WORLD = 0, 1, 2, 3
KINDS = ("art", "font", "text")
ALL_KINDS = KINDS + ("world",)
KIND_MASK = 0x3
FLAG_BC3 = 0x10
FLAG_BC1 = 0x20
FLAG_DETILE_HEX = 0x40
FLAG_RECOLOUR = 0x80
FLAG_MIP_BLEND = 0x100
FLAG_ASTC = 0x200
ASTC_SHIFT = 10
ASTC_MASK = 0x7 << ASTC_SHIFT
# The footprints a v7 reader takes, by their field value.
ASTC_SIDES = (4, 5, 6, 8)
MAX_SIDE = 16384
MAX_COUNT = 1 << 20


class PackEntry:
    """`texels` is A8R8G8B8 little-endian bytes for every level, level 0
    first, or BC3 or BC1 blocks when `bc3` or `bc1`; `name` and `source` are
    for the manifest only. An entry Spill.add wrote has texels None and
    its payload's place in the spill file instead. `detile`: the entry
    carries FLAG_DETILE_HEX (a world entry of version 4); `recolour`
    FLAG_RECOLOUR (version 5), its texels index pairs; `blend`
    FLAG_MIP_BLEND (version 6)."""

    __slots__ = (
        "hash",
        "width",
        "height",
        "levels",
        "texels",
        "name",
        "source",
        "guest",
        "kind",
        "bc3",
        "bc1",
        "detile",
        "recolour",
        "blend",
        "spilled",
        "from_base",
        "sharpen",
        "astc",
        "alpha_exact",
    )

    def __init__(
        self,
        hash_,
        width,
        height,
        texels,
        levels=1,
        name="",
        source="",
        guest=(0, 0),
        kind=KIND_ART,
        bc3=False,
        bc1=False,
        detile=False,
        recolour=False,
        blend=False,
    ):
        self.hash = hash_
        self.width = width
        self.height = height
        self.levels = levels
        self.texels = texels
        self.name = name
        self.source = source
        self.guest = guest
        self.kind = kind
        self.bc3 = bc3
        self.bc1 = bc1
        self.detile = detile
        self.recolour = recolour
        self.blend = blend
        self.spilled = None  # (offset, length, sha256) in the spill file
        # spilled names a payload in write's base pack instead (a repack's
        # unchanged entry, copied as it is).
        self.from_base = False
        # The build's record: False for an entry built with `alpha_exact = false`.
        self.alpha_exact = True
        # The build's sharpen table, for the record only: never in the pack.
        self.sharpen = None
        # FLAG_ASTC's footprint side (4, 5, 6 or 8), 0 for none: version 7.
        self.astc = 0

    @property
    def flags(self):
        return (
            (FLAG_ASTC | ASTC_SIDES.index(self.astc) << ASTC_SHIFT if self.astc else 0)
            | self.kind
            | (FLAG_BC3 if self.bc3 else 0)
            | (FLAG_BC1 if self.bc1 else 0)
            | (FLAG_DETILE_HEX if self.detile else 0)
            | (FLAG_RECOLOUR if self.recolour else 0)
            | (FLAG_MIP_BLEND if self.blend else 0)
        )

    @property
    def nbytes(self):
        return self.spilled[1] if self.spilled else len(self.texels)

    @property
    def texels_sha256(self):
        return self.spilled[2] if self.spilled else hashlib.sha256(self.texels).hexdigest()


class Spill:
    """The payloads of a pack being made, appended in the order they are
    made, so the entries can drop their texels; write(spill=) copies them
    out in hash order."""

    def __init__(self, path):
        self.path = path
        self._f = open(path, "wb")
        self._off = 0

    def add(self, entry, texels):
        entry.spilled = (self._off, len(texels), hashlib.sha256(texels).hexdigest())
        entry.texels = None
        self._f.write(texels)
        self._off += len(texels)

    def close(self):
        if not self._f.closed:
            self._f.close()

    def discard(self):
        self.close()
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass


def rgba_to_argb(rgba):
    """RGBA bytes to the pack's texel bytes (B, G, R, A per pixel)."""
    out = bytearray(len(rgba))
    out[0::4] = rgba[2::4]
    out[1::4] = rgba[1::4]
    out[2::4] = rgba[0::4]
    out[3::4] = rgba[3::4]
    return bytes(out)


def _check_entry(e, version):
    """What the runtime's reader refuses, refused here with the entry's name."""
    if e.bc3 and e.bc1 or e.astc and (e.bc3 or e.bc1):
        raise ValueError("entry %s has two block formats" % e.name)
    if e.astc and e.astc not in ASTC_SIDES:
        raise ValueError("entry %s: ASTC %dx%d is not a footprint" % (e.name, e.astc, e.astc))
    if e.astc and e.recolour:
        raise ValueError("recolour entry %s is block-compressed" % e.name)
    if e.astc and version < VERSION_ASTC:
        raise ValueError("entry %s needs texture pack version %d (ASTC)" % (e.name, VERSION_ASTC))
    block = e.bc3 or e.bc1
    # The runtime refuses partial blocks: D3D11 creates BC textures in whole
    # blocks only.
    if block and (e.width % 4 or e.height % 4):
        raise ValueError(
            "%s entry %s is %dx%d x%d"
            % ("BC3" if e.bc3 else "BC1", e.name, e.width, e.height, e.levels)
        )
    if version < VERSION_CHAINS:
        if e.bc1 or e.kind == KIND_WORLD or (e.bc3 and e.levels != 1):
            raise ValueError(
                "entry %s needs texture pack version %d (BC1, world or a BC chain)"
                % (e.name, VERSION_CHAINS)
            )
    if e.detile and e.kind != KIND_WORLD:
        raise ValueError("entry %s: a detile mark on a non-world entry" % e.name)
    if e.detile and version < VERSION_DETILE:
        raise ValueError(
            "entry %s needs texture pack version %d (detile)" % (e.name, VERSION_DETILE)
        )
    if e.recolour and block:
        raise ValueError("recolour entry %s is block-compressed" % e.name)
    if e.recolour and version < VERSION_RECOLOUR:
        raise ValueError(
            "entry %s needs texture pack version %d (recolour)" % (e.name, VERSION_RECOLOUR)
        )
    if e.blend and version < VERSION_BLEND:
        raise ValueError(
            "entry %s needs texture pack version %d (mip blend)" % (e.name, VERSION_BLEND)
        )


def write(path, entries, scale, text_scale=0, spill=None, version=VERSION, base=None):
    """Write the pack; returns its sha256. Entries are sorted by hash here,
    and two entries with one hash are an error (the index must be unique).
    `text_scale` is what text entries were upscaled by, 0 when it is
    `scale`; the runtime only logs it. spill: the closed Spill file the
    entries' payloads are in (each entry's `spilled`), copied in hash
    order in COPY_CHUNK pieces, then removed; the bytes are the same as
    from texels held in memory. version: 2, or 3 for what `build` makes (4
    when an entry is marked detile, 5 when one is a recolour entry, 6 when
    one is marked mip blend). base: a pack the entries marked from_base are
    copied from, each checked against its sha256 as it goes; never removed."""
    entries = sorted(entries, key=lambda e: e.hash)
    for a, b in zip(entries, entries[1:]):
        if a.hash == b.hash:
            raise ValueError("two entries with the hash %016X (%s, %s)" % (a.hash, a.name, b.name))
    for e in entries:
        _check_entry(e, version)
    index_off = HEADER.size
    payload_off = index_off + len(entries) * ENTRY.size
    h = hashlib.sha256()
    # A new file renamed over the old one, never the old one rewritten:
    # package's pack store may hold a hard link to it (a kept pack's bytes).
    tmp = path + ".tmp"
    try:
        word = text_scale
        if version >= VERSION_CHAINS:
            word |= _classes(entries) << 32
        _write_body(tmp, entries, scale, word, spill, h, index_off, payload_off, version, base)
        os.replace(tmp, path)
    except BaseException:
        # Disk full, a short spill file or Ctrl-C: a KUF-sized pack.tmp is
        # gigabytes, so it never outlives the failed write.
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    if spill is not None:
        os.remove(spill)
    return h.hexdigest()


def _classes(entries):
    bits = 0
    for e in entries:
        bits |= 1 << e.kind
    return bits


def _write_body(tmp, entries, scale, word, spill, h, index_off, payload_off, version, base=None):
    with open(tmp, "wb") as f:
        head = HEADER.pack(MAGIC, version, len(entries), scale, index_off, word)
        f.write(head)
        h.update(head)
        off = payload_off
        for e in entries:
            rec = ENTRY.pack(e.hash, e.width, e.height, e.levels, e.flags, off)
            f.write(rec)
            h.update(rec)
            off += e.nbytes
        with contextlib.ExitStack() as files:
            src = files.enter_context(open(spill, "rb")) if spill is not None else None
            old = files.enter_context(open(base, "rb")) if base is not None else None
            for e in entries:
                if e.from_base:
                    _copy_range(old, e.spilled[0], e.spilled[1], f, h, e.name, e.spilled[2])
                elif e.spilled is not None:
                    _copy_range(src, e.spilled[0], e.spilled[1], f, h, e.name)
                else:
                    f.write(e.texels)
                    h.update(e.texels)


COPY_CHUNK = 1 << 20


def _copy_range(src, off, n, dst, h, name, sha=None):
    """sha: what the bytes must hash to (a base pack's payload, which may have
    changed since it was read)."""
    src.seek(off)
    mine = hashlib.sha256() if sha else None
    while n:
        b = src.read(min(n, COPY_CHUNK))
        if not b:
            what = "the base pack" if sha else "spill file"
            raise ValueError("%s ends inside %s's payload" % (what, name))
        dst.write(b)
        h.update(b)
        if mine:
            mine.update(b)
        n -= len(b)
    if mine and mine.hexdigest() != sha:
        raise ValueError(
            "%s's payload in %s is not the one unpacked: the pack changed since"
            % (name, os.path.basename(src.name))
        )


def read_header(path):
    """(count, scale) of a pack, or a ValueError naming what is wrong: the
    package step's check before it copies a pack into a bundle."""
    with open(path, "rb") as f:
        head = f.read(HEADER.size)
    if len(head) < HEADER.size:
        raise ValueError("too short for a texture pack")
    magic, version, count, scale, index_off, _ = HEADER.unpack(head)
    if magic != MAGIC:
        raise ValueError("not a texture pack (bad magic)")
    if version not in VERSIONS:
        raise ValueError("texture pack version %d, this CLI reads 1 to 7" % version)
    return count, scale


def level_sizes(w, h, levels):
    out = []
    for _ in range(levels):
        out.append((w, h))
        w, h = max(1, w // 2), max(1, h // 2)
    return out


def payload_bytes(w, h, levels, flags=0):
    """Bytes of an entry's chain: whole blocks at every level, however small."""
    n = 0
    if flags & FLAG_ASTC:
        side = ASTC_SIDES[(flags & ASTC_MASK) >> ASTC_SHIFT]
        for lw, lh in level_sizes(w, h, levels):
            n += ((lw + side - 1) // side) * ((lh + side - 1) // side) * 16
        return n
    for lw, lh in level_sizes(w, h, levels):
        blocks = ((lw + 3) // 4) * ((lh + 3) // 4)
        n += blocks * 16 if flags & FLAG_BC3 else blocks * 8 if flags & FLAG_BC1 else lw * lh * 4
    return n


def read_index(path):
    """(version, scale, text scale, classes, rows) by the runtime's reader's
    rules (nv2a_tex_pack.c), or a ValueError naming the first it breaks. A row
    is (hash, w, h, levels, flags, payload offset). The build checks what it
    wrote with this before saying it is done."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(HEADER.size)
        if len(head) < HEADER.size:
            raise ValueError("too short for a texture pack")
        magic, version, count, scale, index_off, word = HEADER.unpack(head)
        if magic != MAGIC or version not in VERSIONS:
            raise ValueError("bad magic or version %d" % version)
        text_scale, classes = word & 0xFFFFFFFF, word >> 32
        if version == 2 and classes:
            raise ValueError("version 2 with a reserved word set")
        if count > MAX_COUNT or index_off < HEADER.size:
            raise ValueError("count %d or index offset %d out of range" % (count, index_off))
        if index_off + count * ENTRY.size > size:
            raise ValueError("the index runs past the end")
        f.seek(index_off)
        raw = f.read(count * ENTRY.size)
    rows = []
    prev = None
    kinds = 4 if version >= VERSION_CHAINS else 3
    known = (
        KIND_MASK
        | FLAG_BC3
        | (FLAG_BC1 if version >= VERSION_CHAINS else 0)
        | (FLAG_DETILE_HEX if version >= VERSION_DETILE else 0)
        | (FLAG_RECOLOUR if version >= VERSION_RECOLOUR else 0)
        | (FLAG_MIP_BLEND if version >= VERSION_BLEND else 0)
        | (FLAG_ASTC | ASTC_MASK if version >= VERSION_ASTC else 0)
    )
    for i in range(count):
        h, w, ht, levels, flags, off = ENTRY.unpack_from(raw, i * ENTRY.size)
        where = "entry %016X" % h
        if prev is not None and h <= prev:
            raise ValueError("%s: the index is not strictly ascending" % where)
        prev = h
        if not (1 <= w <= MAX_SIDE and 1 <= ht <= MAX_SIDE):
            raise ValueError("%s: %dx%d" % (where, w, ht))
        if not 1 <= levels <= max(w, ht).bit_length():
            raise ValueError("%s: %d levels of %dx%d" % (where, levels, w, ht))
        if flags & ~known or (flags & KIND_MASK) >= kinds:
            raise ValueError("%s: flags 0x%x" % (where, flags))
        if flags & FLAG_BC3 and flags & FLAG_BC1:
            raise ValueError("%s: two block formats" % where)
        if flags & FLAG_ASTC and flags & (FLAG_BC3 | FLAG_BC1):
            raise ValueError("%s: two block formats" % where)
        if flags & ASTC_MASK and not flags & FLAG_ASTC:
            raise ValueError("%s: an ASTC footprint without FLAG_ASTC" % where)
        if flags & FLAG_ASTC and (flags & ASTC_MASK) >> ASTC_SHIFT >= len(ASTC_SIDES):
            raise ValueError("%s: an unknown ASTC footprint" % where)
        if flags & FLAG_RECOLOUR and flags & (FLAG_BC3 | FLAG_BC1 | FLAG_ASTC):
            raise ValueError("%s: a recolour entry with a block format" % where)
        if flags & FLAG_DETILE_HEX and (flags & KIND_MASK) != KIND_WORLD:
            raise ValueError("%s: a detile mark on a non-world entry" % where)
        if flags & (FLAG_BC3 | FLAG_BC1) and (w % 4 or ht % 4):
            raise ValueError("%s: block-compressed, not a multiple of 4" % where)
        if off < HEADER.size or off + payload_bytes(w, ht, levels, flags) > size:
            raise ValueError("%s: its payload runs past the end" % where)
        rows.append((h, w, ht, levels, flags, off))
    return version, scale, text_scale, classes, rows


def kind_stats(entries):
    """{kind name: (entries, bc3 entries, payload bytes)} for every kind a
    version 2 pack holds, and `world` when an entry has it."""
    stats = {k: [0, 0, 0] for k in KINDS}
    for e in entries:
        s = stats.setdefault(ALL_KINDS[e.kind], [0, 0, 0])
        s[0] += 1
        s[1] += 1 if e.bc3 else 0
        s[2] += e.nbytes
    return {k: tuple(v) for k, v in stats.items()}


def manifest_text(
    entries,
    scale,
    kernel,
    tool,
    xbe_sha256,
    font=None,
    text_scale=0,
    languages=(),
    made=None,
):
    """hud-pack.toml: what the pack holds, for the owner (the runtime never
    reads it). Names archive entries and hashes; no texels. made: the
    pack's sha256 and the settings package records as the pack's
    made_with, to make the same pack again ({pack_sha256, only, config})."""
    lines = [
        "# Texture pack manifest, written by xbr enhance hud. The pack is made",
        "# from your own game files: keep it private.",
        "schema = 1",
        'tool = "%s"' % tool,
        "scale = %d" % scale,
        'kernel = "%s"' % kernel,
        'xbe_sha256 = "%s"' % xbe_sha256,
    ]
    if font:
        lines.append('font = "%s"' % font["name"])
        if font.get("face"):
            lines.append('font_face = "%s"' % font["face"].replace('"', "'"))
        lines.append('font_sha256 = "%s"' % font["sha256"])
    lines.append("languages = [%s]" % ", ".join('"%s"' % x for x in languages))
    lines.append("entries = %d" % len(entries))
    if made:
        lines.append('pack_sha256 = "%s"' % made["pack_sha256"])
        lines.append("only = [%s]" % ", ".join(json.dumps(x) for x in made.get("only", ())))
        lines.append('config = "%s"' % made["config"])
    lines.append("")
    stats = kind_stats(entries)
    # Each kind a v2 pack holds, then `world` when an entry has it.
    for k, (n, bc3, size) in stats.items():
        lines.append("[kinds.%s]" % k)
        lines.append("entries = %d" % n)
        lines.append("scale = %d" % (text_scale or scale if k == "text" else scale))
        lines.append("bc3 = %d" % bc3)
        lines.append("bytes = %d" % size)
        lines.append("")
    for e in sorted(entries, key=lambda e: e.hash):
        lines.append("[[entry]]")
        lines.append('hash = "%016X"' % e.hash)
        # The name holds bytes from the dump (MIX names): an escaped JSON
        # string is a valid TOML basic string.
        lines.append("name = %s" % json.dumps(e.name.replace("\\", "/"), ensure_ascii=True))
        lines.append('source = "%s"' % e.source)
        lines.append("guest = [%d, %d]" % e.guest)
        lines.append("size = [%d, %d]" % (e.width, e.height))
        lines.append("levels = %d" % e.levels)
        lines.append('kind = "%s"' % ALL_KINDS[e.kind])
        if e.bc3:
            lines.append("bc3 = true")
        if e.detile:
            lines.append('detile = "hex"')
        if e.recolour:
            lines.append("recolour = true")
        if e.blend:
            lines.append("mip_blend = true")
        lines.append('texels_sha256 = "%s"' % e.texels_sha256)
        lines.append("")
    return "\n".join(lines)
