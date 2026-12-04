"""Uncompressed and P8 texels the way the runtime decodes them, the swizzle's
inverse and colour-mapped TGAs, on synthetic texels."""

import struct

import pytest

from xboxrecomp_cli.enhance import inventory, raw, swizzle, texhash, tga


def words(*vs):
    return struct.pack("<%dH" % len(vs), *vs)


@pytest.mark.parametrize(
    "fmt,data,want",
    [
        # Channels widen as v * 255 / (2^n - 1).
        ("A4R4G4B4", words(0x8F42), (255, 68, 34, 136)),
        ("A1R5G5B5", words(0x7C1F), (255, 0, 255, 0)),
        ("A1R5G5B5", words(0x8000 | 1 << 5), (0, 8, 0, 255)),
        ("X1R5G5B5", words(0x001F), (0, 0, 255, 255)),
        ("R5G6B5", words(0x07E0), (0, 255, 0, 255)),
        ("R5G6B5", words(0x0020), (0, 4, 0, 255)),
        # Y low, A high.
        ("A8L8", words(0x8040), (0x40, 0x40, 0x40, 0x80)),
        ("G8B8", words(0x2010), (0x10, 0x20, 0x10, 0x20)),
        ("V8U8", words(0x2010), (0x10, 0x20, 0x10, 0x20)),
        ("R8B8", words(0x2010), (0x20, 0x10, 0x10, 0x20)),
        ("L8", b"\x30", (0x30, 0x30, 0x30, 255)),
        ("A8", b"\x30", (255, 255, 255, 0x30)),
        ("AL8", b"\x30", (0x30, 0x30, 0x30, 0x30)),
        # B, G, R, A in memory.
        ("A8R8G8B8", bytes((1, 2, 3, 4)), (3, 2, 1, 4)),
        ("X8R8G8B8", bytes((1, 2, 3, 4)), (3, 2, 1, 255)),
        ("LIN_A8R8G8B8", bytes((1, 2, 3, 4)), (3, 2, 1, 4)),
    ],
)
def test_a_texel_decodes_as_the_toolkit_does(fmt, data, want):
    assert raw.decode_level(fmt, 1, 1, data) == bytes(want)


def test_p8_reads_its_palette_and_magenta_past_its_end():
    pal = [(10, 20, 30, 255), (40, 50, 60, 0)]
    got = raw.decode_level("P8", 3, 1, bytes((1, 0, 7)), palette=pal)
    assert got == bytes((40, 50, 60, 0, 10, 20, 30, 255)) + bytes(raw.MAGENTA)
    with pytest.raises(ValueError, match="palette"):
        raw.decode_level("P8", 1, 1, b"\0")


def test_what_has_no_decoder_or_too_few_bytes_says_so():
    assert raw.bytes_per_texel("DXT1") == 0 and raw.bytes_per_texel("LIN_R5G6B5") == 2
    with pytest.raises(ValueError, match="no decoder"):
        raw.decode_level("YUY2", 2, 2, bytes(8))
    with pytest.raises(ValueError, match="2 of 8 bytes"):
        raw.decode_level("R5G6B5", 2, 2, bytes(2))


@pytest.mark.parametrize("w,h,bpp", [(1, 1, 4), (8, 8, 1), (16, 4, 2), (4, 32, 4)])
def test_unswizzle_undoes_swizzle(w, h, bpp):
    rows = bytes(i * 7 & 0xFF for i in range(w * h * bpp))
    s = swizzle.swizzle(rows, w, h, bpp)
    assert swizzle.unswizzle(s, w, h, bpp) == rows
    if w * h > 4:
        assert s != rows


def test_the_one_byte_order_cache_holds_small_sizes_compactly():
    big = bytes(i & 0xFF for i in range(512 * 512))
    small = big[: 64 * 64]
    swizzle._ORDER.clear()
    assert swizzle.unswizzle(swizzle.swizzle(big, 512, 512, 1), 512, 512, 1) == big
    assert swizzle.unswizzle(swizzle.swizzle(small, 64, 64, 1), 64, 64, 1) == small
    assert list(swizzle._ORDER) == [(64, 64)]
    assert swizzle._ORDER[(64, 64)].itemsize == 4


def test_unswizzle_refuses_what_it_cannot_hold():
    with pytest.raises(ValueError, match="powers of two"):
        swizzle.unswizzle(bytes(12), 6, 2, 1)
    with pytest.raises(ValueError, match="needs 16"):
        swizzle.unswizzle(bytes(4), 4, 4, 1)


def test_a_swizzled_level_reads_back_as_rows():
    rows = words(*range(16 * 8))
    s = swizzle.swizzle(rows, 16, 8, 2)
    assert raw.decode_level("R5G6B5", 16, 8, s, swizzled=True) == raw.decode_level(
        "R5G6B5", 16, 8, rows
    )


def tga_file(w, h, rows, colors, bits=24, desc=0x08, idl=0):
    """A colour-mapped TGA: `rows` the indices top to bottom, `colors`
    (r, g, b[, a]); stored bottom to top unless desc says otherwise."""
    head = struct.pack("<BBBHHBHHHHBB", idl, 1, 1, 0, len(colors), bits, 0, 0, w, h, 8, desc)
    cmap = b"".join(bytes((c[2], c[1], c[0]) + tuple(c[3:4] if bits == 32 else ())) for c in colors)
    if not desc & 0x20:
        rows = b"".join(rows[y * w : (y + 1) * w] for y in range(h - 1, -1, -1))
    return head + b"i" * idl + cmap + rows


def palette32(seed=0):
    return [((i * 8 + seed) & 0xFF, i * 3, 255 - i, 255) for i in range(32)]


def test_tga_reads_rows_top_down_and_its_map():
    rows = bytes(range(8))
    cols = [c[:3] for c in palette32()]
    for desc in (0x08, 0x28):
        t = tga.parse_indexed(tga_file(4, 2, rows, cols, desc=desc, idl=3))
        assert (t.width, t.height, t.indices) == (4, 2, rows)
        assert t.colors[1] == (8, 3, 254, 255)
    t = tga.parse_indexed(tga_file(4, 2, rows, palette32(), bits=32))
    assert t.colors == palette32()
    assert tga.keys(t) == [None, 31]
    assert tga.keyed(t.colors, 31)[31][3] == 0 and tga.keyed(t.colors, None) == t.colors
    assert tga.guest_palette([(1, 2, 3, 4)]) == bytes((3, 2, 1, 4))


@pytest.mark.parametrize(
    "data,match",
    [
        (b"\0" * 5, "too short"),
        (struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, 4, 4, 32, 8), "game's choice"),
        (struct.pack("<BBBHHBHHHHBB", 0, 1, 1, 0, 20, 24, 0, 0, 4, 4, 8, 8), "20 24-bit"),
        (struct.pack("<BBBHHBHHHHBB", 0, 1, 1, 0, 32, 24, 0, 0, 4, 4, 8, 0x18), "right to left"),
        (struct.pack("<BBBHHBHHHHBB", 0, 1, 1, 0, 32, 24, 0, 0, 4, 4, 8, 8), "truncated"),
    ],
)
def test_a_tga_this_does_not_read_says_why(data, match):
    with pytest.raises(tga.TgaError, match=match):
        tga.parse_indexed(data)


def p8_hash(t, key=None):
    """nv2a_stage_hash of a P8 texture: indices, then the palette times 31."""
    h = texhash.tex_hash(swizzle.swizzle(t.indices, t.width, t.height, 1))
    pal = texhash.tex_hash(tga.guest_palette(tga.keyed(t.colors, key)))
    return inventory.hash_text(h ^ (pal * 31 & texhash.MASK))


def test_a_p8_hash_matches_the_runtimes_formula():
    # nv2a_stage_hash worked in C: tex_hash of the 4x4 indices swizzled by
    # hand (0 1 4 5 2 3 6 7 8 9 12 13 10 11 14 15) xor tex_hash of the 32
    # B,G,R,A entries times 31, entry 31's alpha 0 in the keyed one.
    data = tga_file(4, 4, bytes(range(16)), [c[:3] for c in palette32()])
    (c,) = inventory.candidates("media", "t/a.tga", data)
    assert c.palettes == [(None, "875DB5203BD74052"), (31, "4F5DB5203BD74052")]


def test_a_p8_tga_hashes_once_per_palette_tried():
    data = tga_file(16, 8, bytes(i & 31 for i in range(128)), [c[:3] for c in palette32()])
    (c,) = inventory.candidates("media", "t/a.tga", data)
    t = tga.parse_indexed(data)
    assert (c.format, c.layout, c.width, c.height) == ("P8", "swizzled", 16, 8)
    assert c.palettes == [(None, p8_hash(t)), (31, p8_hash(t, 31))]
    assert not c.hashes and "palette" in c.note
    (npot,) = inventory.candidates("media", "t/b.tga", tga_file(6, 2, bytes(12), palette32()))
    assert not npot.palettes and "power of two" in npot.note
