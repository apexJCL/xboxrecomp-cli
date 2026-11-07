"""Uncompressed texels to RGBA, as the toolkit's nv2a_tex_decode_texel reads
them (src/kernel/nv2a_backend_common.h): what the runtime's dump would hold, so
a texture built from the game's files is the one a dump would have given.

`fmt` is the guest's name, as the inventory spells it; each texel is the
little-endian word of its size. A channel of n bits widens as v * 255 / (2^n
- 1), the toolkit's d3d8_expand_channel. P8 reads through a palette of RGBA
tuples; an index past it is the toolkit's magenta.

Images are (width, height, bytes) with 4 bytes RGBA per pixel, row-major.
"""

import struct

from . import swizzle

MAGENTA = (255, 0, 255, 255)


def _x(v, bits):
    return v * 255 // ((1 << bits) - 1)


def _a1r5g5b5(t):
    return (_x(t >> 10 & 31, 5), _x(t >> 5 & 31, 5), _x(t & 31, 5), 255 if t & 0x8000 else 0)


def _x1r5g5b5(t):
    return (_x(t >> 10 & 31, 5), _x(t >> 5 & 31, 5), _x(t & 31, 5), 255)


def _r5g6b5(t):
    return (_x(t >> 11 & 31, 5), _x(t >> 5 & 63, 6), _x(t & 31, 5), 255)


def _a4r4g4b4(t):
    return (_x(t >> 8 & 15, 4), _x(t >> 4 & 15, 4), _x(t & 15, 4), _x(t >> 12 & 15, 4))


def _a8l8(t):
    y = t & 0xFF
    return (y, y, y, t >> 8)


def _g8b8(t):
    # The toolkit's (R, G, R, G) of xemu's GL_RG8: low byte in R and B.
    lo, hi = t & 0xFF, t >> 8
    return (lo, hi, lo, hi)


def _r8b8(t):
    lo, hi = t & 0xFF, t >> 8
    return (hi, lo, lo, hi)


WORD16 = {
    "A1R5G5B5": _a1r5g5b5,
    "X1R5G5B5": _x1r5g5b5,
    "R5G6B5": _r5g6b5,
    "A4R4G4B4": _a4r4g4b4,
    "A8L8": _a8l8,
    "G8B8": _g8b8,
    "V8U8": _g8b8,
    "R8B8": _r8b8,
}
BYTE8 = {
    "L8": lambda v: (v, v, v, 255),
    "A8": lambda v: (255, 255, 255, v),
    "AL8": lambda v: (v, v, v, v),
}
FORMATS = {"A8R8G8B8": 4, "X8R8G8B8": 4, "P8": 1}
FORMATS.update(dict.fromkeys(WORD16, 2))
FORMATS.update(dict.fromkeys(BYTE8, 1))

_tables = {}


def _table(fmt):
    """bytes per texel value, built once per format: a lookup beats the
    arithmetic per texel in pure Python by an order of magnitude."""
    t = _tables.get(fmt)
    if t is None:
        f = WORD16.get(fmt) or BYTE8[fmt]
        t = _tables[fmt] = [bytes(f(v)) for v in range(1 << (8 * FORMATS[fmt]))]
    return t


def bytes_per_texel(fmt):
    """0 for a format with no decoder here."""
    return FORMATS.get(fmt.removeprefix("LIN_"), 0)


def decode_level(fmt, w, h, data, swizzled=False, palette=None):
    """One level to RGBA bytes. `swizzled`: the data is in the guest's layout
    (an XPR0 resource) and goes back to rows first; a DDS's is rows already."""
    fmt = fmt.removeprefix("LIN_")
    bpp = FORMATS.get(fmt)
    if not bpp:
        raise ValueError("no decoder for %s" % fmt)
    n = w * h * bpp
    if len(data) < n:
        raise ValueError("%s %dx%d: %d of %d bytes" % (fmt, w, h, len(data), n))
    data = bytes(data[:n])
    if swizzled:
        data = swizzle.unswizzle(data, w, h, bpp)
    if fmt in ("A8R8G8B8", "X8R8G8B8"):
        # B, G, R, A in memory: the pack's own order, swapped to RGBA.
        out = bytearray(n)
        out[0::4] = data[2::4]
        out[1::4] = data[1::4]
        out[2::4] = data[0::4]
        out[3::4] = data[3::4] if fmt == "A8R8G8B8" else b"\xff" * (w * h)
        return bytes(out)
    if fmt == "P8":
        if palette is None:
            raise ValueError("P8 with no palette")
        pal = [bytes(c) for c in palette]
        pal += [bytes(MAGENTA)] * (256 - len(pal))
        return b"".join(pal[i] for i in data)
    table = _table(fmt)
    if bpp == 1:
        return b"".join(table[i] for i in data)
    return b"".join(table[v] for (v,) in struct.iter_unpack("<H", data))
