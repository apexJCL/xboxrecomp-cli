"""TIM2 pictures, Sony's PS2 texture container, which some Xbox ports keep.

  file     "TIM2", u8 version, u8 alignment (1: pictures start at 0x80,
           else at 0x10), u16 picture count, 8 reserved bytes
  picture  u32 total size, u32 CLUT size, u32 image size, u16 header size,
           u16 CLUT colours, u8 picture format, u8 mip levels, u8 CLUT
           type, u8 image type, u16 width, u16 height, the GS registers;
           then the image, then the CLUT

Only indexed pictures are read: image type 5 (8-bit indices) and 4 (4-bit,
low nibble first), with a 16-bit (CLUT type 1: R5 G5 B5 A1 from bit 0),
24-bit (2) or 32-bit (3: R, G, B, A bytes) CLUT. A 256-colour CLUT is in
CSM1 order unless its type has bit 7 set: in each 32 entries, 8..15 and
16..23 are swapped, and `colours` undoes that.

What a port does with them at load is the game's, so two facts are options
(game.toml [enhance.textures]):

  tim2_alpha   "ps2": alpha 0x80 is opaque, so alpha doubles (at most 255);
               "as-is": the port keeps alpha 0..255 in the file
  tim2_clut16  "5551": each 5-bit field widens as (v << 3) | (v >> 2), the
               alpha bit set to 255 and clear to 0; "none": the port widens them some other
               way, so a 16-bit CLUT picture has no exact hash and gets its
               recolour entry only (its colours, widened as 5551, still serve
               as the recolour probe's palette)

A port that uploads the indices as P8 hashes them swizzled: `indices` is the
plane, rows top down, one byte a texel (a 4-bit picture's expanded).
"""

import struct

MAGIC = b"TIM2"
HEAD = struct.Struct("<IIIHHBBBBHH")
INDEXED = {4: 4, 5: 8}
ALPHA_MODES = ("ps2", "as-is")
CLUT16_MODES = ("5551", "none")


class Tim2Error(ValueError):
    pass


class Picture:
    """One indexed picture: `index` in its file, `width`, `height`, `levels`,
    `bits` (4 or 8), `indices` (one byte a texel, rows top down), `colours`
    [(r, g, b, a)] in index order, `exact` whether those are the colours the
    port binds (the options say), and `clut_type`."""

    __slots__ = ("index", "width", "height", "levels", "bits", "indices", "colours", "exact")
    __slots__ += ("clut_type",)


def _widen5(v):
    return (v << 3) | (v >> 2)


def _clut(raw, ctype, count, alpha):
    kind = ctype & 0x3F
    out = []
    if kind == 1:
        for i in range(count):
            v = struct.unpack_from("<H", raw, 2 * i)[0]
            a = 255 if v & 0x8000 else 0
            out.append((_widen5(v & 31), _widen5(v >> 5 & 31), _widen5(v >> 10 & 31), a))
        return _csm1(out, ctype)
    if kind == 2:
        for i in range(count):
            r, g, b = raw[3 * i : 3 * i + 3]
            out.append((r, g, b, 255))
        return _csm1(out, ctype)
    if kind == 3:
        for i in range(count):
            r, g, b, a = raw[4 * i : 4 * i + 4]
            if alpha == "ps2":
                a = min(255, a * 2)
            out.append((r, g, b, a))
        return _csm1(out, ctype)
    return None


def _csm1(colours, ctype):
    if len(colours) != 256 or ctype & 0x80:
        return colours
    out = list(colours)
    for base in range(0, 256, 32):
        out[base + 8 : base + 16] = colours[base + 16 : base + 24]
        out[base + 16 : base + 24] = colours[base + 8 : base + 16]
    return out


def is_tim2(data):
    return data[:4] == MAGIC


def pictures(data, alpha="ps2", clut16="5551"):
    """([Picture], [(index, why)]): the indexed pictures, and why each other
    one is left out. Tim2Error when the file header is not one."""
    if alpha not in ALPHA_MODES:
        raise Tim2Error("tim2_alpha %r: one of %s" % (alpha, ", ".join(ALPHA_MODES)))
    if clut16 not in CLUT16_MODES:
        raise Tim2Error("tim2_clut16 %r: one of %s" % (clut16, ", ".join(CLUT16_MODES)))
    if len(data) < 16 or data[:4] != MAGIC:
        raise Tim2Error("not a TIM2 file")
    count = struct.unpack_from("<H", data, 6)[0]
    p = 0x80 if data[5] == 1 else 0x10
    out, skipped = [], []
    for i in range(count):
        if p + HEAD.size > len(data):
            raise Tim2Error("picture %d: its header runs past the end" % i)
        total, clut_size, img_size, hdr, ncol, _fmt, mips, ctype, itype, w, h = HEAD.unpack_from(
            data, p
        )
        if total < hdr + img_size + clut_size or p + total > len(data) or hdr < HEAD.size:
            raise Tim2Error("picture %d: sizes that do not fit the file" % i)
        if itype not in INDEXED:
            skipped.append((i, "image type %d is not indexed" % itype))
            p += total
            continue
        bits = INDEXED[itype]
        n = w * h
        need = n if bits == 8 else (n + 1) // 2
        if not (w and h and img_size >= need):
            raise Tim2Error(
                "picture %d: %dx%d needs %d image bytes, has %d" % (i, w, h, need, img_size)
            )
        img = data[p + hdr : p + hdr + need]
        if bits == 8:
            idx = bytes(img)
        else:
            idx = bytes(x for c in img for x in (c & 15, c >> 4))[:n]
        width = {1: 2, 2: 3, 3: 4}.get(ctype & 0x3F, 0)
        if not width:
            # CLUT type 0 (or one this reader does not know): indices with no
            # colours, which neither a hash nor a recolour probe can use.
            skipped.append((i, "no CLUT"))
            p += total
            continue
        if width * ncol > clut_size:
            skipped.append((i, "a CLUT of %d colours in %d bytes" % (ncol, clut_size)))
            p += total
            continue
        start = p + hdr + img_size
        t = Picture()
        t.index, t.width, t.height, t.levels, t.bits = i, w, h, max(1, mips), bits
        t.indices = idx
        t.colours = _clut(data[start : start + clut_size], ctype, ncol, alpha)
        t.exact = t.colours is not None and not ((ctype & 0x3F) == 1 and clut16 == "none")
        t.clut_type = ctype
        out.append(t)
        p += total
    return out, skipped
