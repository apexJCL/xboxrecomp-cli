"""P8 textures stored with their palettes in one file (the `paired` source):
Direct3D 8 resource headers, as the game hands them to the GPU, in a file
the game loads whole. Burnout 3's cars hold one 512x256 P8 and up to 8
palettes per .btv or .bgv; the game binds one of them per car colour, so
each (texture, palette) is a full hash the runtime computes, and the plane
alone the key of its recolour entry.

  texture  u32 Common (type 4 in bits 16-18, refcount in 0-15), u32 Data,
           u32 Lock (0), u32 Format (D3DFORMAT word: colour 0x0B, swizzled
           P8; levels in 16-19; log2 sides in 20-23 and 24-27), u32 Size (0)
  palette  u32 Common (type 3; bits 30-31 the size, D3DPALETTESIZE:
           256, 128, 64, 32 entries), u32 Data, u32 Lock (0); its
           D3DCOLOR words

The layout this reads, and nothing else: the headers sit in the file the
game loads, each Data offset counts from its texture header's place in
the file (measured on Burnout 3: index data at header + 0x80, each
palette's 0x40 past its header), and a palette pairs with the texture
before it: its header comes after the texture's, its data after the
texture's indices and inside the file. Anything else is a word that only
looks like a header and is dropped. A file with no texture that fits is
listed by the inventory as one it could not read, never guessed at.
"""

import struct

from . import texhash
from .sources.dump import hash_text

HEAD = struct.Struct("<5I")
PAL_HEAD = struct.Struct("<3I")
TYPE_PALETTE, TYPE_TEXTURE = 3, 4
COLOUR_SZ_P8 = 0x0B
# 256u >> code, as the GPU's palette register reads it (D3DPALETTESIZE).
PALETTE_ENTRIES = (256, 128, 64, 32)


class Texture:
    """One P8 texture header: its offset in the file, size, levels, index
    bytes (swizzled, every level) and [(offset, palette bytes)]."""

    __slots__ = ("offset", "width", "height", "levels", "indices", "palettes")

    def __init__(self, offset, width, height, levels, indices):
        self.offset = offset
        self.width = width
        self.height = height
        self.levels = levels
        self.indices = indices
        self.palettes = []

    @property
    def plane(self):
        """The plane hash: the key of its recolour entry."""
        return texhash.tex_hash(self.indices)

    def full_hash(self, palette):
        """The hash the runtime gives the texture under `palette` (bytes):
        nv2a_stage_hash folds the palette's hash in, times 31."""
        return self.plane ^ (texhash.tex_hash(palette) * 31 & texhash.MASK)

    def name(self, path, k=None):
        base = "%s/p8@%x" % (path, self.offset)
        return base if k is None else "%s/pal%d" % (base, k)


def _extent(w, h, levels):
    n = 0
    for _ in range(levels):
        n += w * h
        w, h = max(1, w // 2), max(1, h // 2)
    return n


def _texture(data, o):
    common, off, lock, fmt, size = HEAD.unpack_from(data, o)
    if (common >> 16) & 7 != TYPE_TEXTURE or common >> 19 or not common & 0xFFFF:
        return None
    if lock or size or (fmt & 0xF4) != 0x20 or (fmt >> 8) & 0xFF != COLOUR_SZ_P8:
        return None
    levels = (fmt >> 16) & 15
    w, h = 1 << ((fmt >> 20) & 15), 1 << ((fmt >> 24) & 15)
    n = _extent(w, h, levels)
    if not levels or levels > max(w, h).bit_length() or o + off + n > len(data) or off < 20:
        return None
    return Texture(o, w, h, levels, bytes(data[o + off : o + off + n]))


def _palette(data, o, t, end):
    """The palette bytes of a header at `o` paired with `t`, or None."""
    common, off, lock = PAL_HEAD.unpack_from(data, o)
    if (common >> 16) & 7 != TYPE_PALETTE or (common >> 19) & 0x7FF or not common & 0xFFFF:
        return None
    n = PALETTE_ENTRIES[common >> 30] * 4
    at = t.offset + off
    if lock or at % 4 or at < end or at + n > len(data):
        return None
    return bytes(data[at : at + n])


def textures(data):
    """Every P8 texture of a file with the palettes paired to it."""
    out = []
    for o in range(0, len(data) - HEAD.size + 1, 4):
        # Common's third byte is the type alone, its fourth 0.
        if data[o + 2] != TYPE_TEXTURE or data[o + 3]:
            continue
        t = _texture(data, o)
        if t is not None:
            out.append(t)
    for i, t in enumerate(out):
        end = out[i + 1].offset if i + 1 < len(out) else len(data)
        data_end = t.offset + HEAD.unpack_from(data, t.offset)[1] + len(t.indices)
        for o in range(t.offset + HEAD.size, min(end, len(data) - PAL_HEAD.size + 1), 4):
            if (data[o + 2] & 7) != TYPE_PALETTE:
                continue
            pal = _palette(data, o, t, data_end)
            if pal is not None:
                t.palettes.append((o, pal))
    return out


def hashes_of(t):
    """[(k, full hash text)] of a texture's palettes, in file order."""
    return [(k, hash_text(t.full_hash(p))) for k, (_, p) in enumerate(t.palettes)]
