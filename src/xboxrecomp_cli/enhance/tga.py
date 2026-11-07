"""Colour-mapped TGA files: 8-bit indices and their colour map, which a game
may load as a P8 texture with the map for its palette.

What the guest's hash folds (nv2a_stage_hash): the swizzled indices, rows top
to bottom, and the palette as the D3DCOLOR words the game handed the GPU, one
per entry (B, G, R, A bytes). A 24-bit map has no alpha: the load makes it
opaque, and may key one entry transparent (BLiNX 2 keys the last one on some
files, measured against its dumps). Which a game does is its loader's
choice, so these hashes only name a dumped texture, never stand alone: the
game may also hand the GPU another palette altogether (a player's colours).

Header (Truevision TGA 2.0, little-endian): u8 id length, u8 colour map type
(1), u8 image type (1: colour-mapped, uncompressed), u16 first map entry, u16
map length, u8 map entry bits, u16 x and y origin, u16 width and height, u8
bits a pixel (8), u8 descriptor (bit 5: rows top to bottom; bit 4: right to
left). Then the id, the map, the indices.
"""

import struct

HEADER = struct.Struct("<BBBHHBHHHHBB")
# The palette sizes the GPU's register can say (nv2a: 32, 64, 128, 256).
PALETTE_SIZES = (32, 64, 128, 256)


class TgaError(Exception):
    pass


class Indexed:
    """`indices` rows top to bottom; `colors` [(r, g, b, a)] of the map."""

    __slots__ = ("width", "height", "indices", "colors")

    def __init__(self, width, height, indices, colors):
        self.width = width
        self.height = height
        self.indices = indices
        self.colors = colors


def parse_indexed(data):
    """An Indexed, or TgaError saying why the file is not one this reads."""
    if len(data) < HEADER.size:
        raise TgaError("a TGA too short for its header")
    idl, cmt, kind, first, n, bits, _, _, w, h, bpp, desc = HEADER.unpack_from(data, 0)
    if cmt != 1 or kind != 1 or bpp != 8:
        raise TgaError("a TGA: the format it loads as is the game's choice")
    if first or n not in PALETTE_SIZES or bits not in (24, 32):
        raise TgaError("a colour-mapped TGA of %d %d-bit entries from %d" % (n, bits, first))
    if desc & 0x10:
        raise TgaError("a TGA stored right to left")
    if not w or not h:
        raise TgaError("empty texture")
    eb = bits // 8
    off = HEADER.size + idl
    cmap = data[off : off + n * eb]
    off += n * eb
    idx = data[off : off + w * h]
    if len(cmap) != n * eb or len(idx) != w * h:
        raise TgaError("TGA data truncated")
    colors = [
        (cmap[i + 2], cmap[i + 1], cmap[i], cmap[i + 3] if eb == 4 else 255)
        for i in range(0, n * eb, eb)
    ]
    if not desc & 0x20:
        # Bottom to top on disk, the format's default.
        idx = b"".join(idx[y * w : (y + 1) * w] for y in range(h - 1, -1, -1))
    return Indexed(w, h, bytes(idx), colors)


def keyed(colors, key):
    """The colours with entry `key` made transparent; `key` None: as they are."""
    if key is None:
        return list(colors)
    out = list(colors)
    r, g, b, _ = out[key]
    out[key] = (r, g, b, 0)
    return out


def keys(t):
    """The palettes tried for a file, by the entry each keys: none, the last."""
    return [None, len(t.colors) - 1]


def guest_palette(colors):
    """The palette's bytes as the guest holds them: B, G, R, A per entry."""
    return b"".join(bytes((b, g, r, a)) for r, g, b, a in colors)
