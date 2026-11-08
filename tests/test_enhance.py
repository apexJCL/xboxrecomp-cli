"""xbr enhance hud and its parts, on fixtures the tests build themselves:
IPK1 archives (with an LZSS encoder of the test's own), DXT textures, a
TrueType font of rectangles, and packs. No test reads game files.

  uv run pytest tests/test_enhance.py
"""

import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_cli import A, fake_tree, raises, write  # noqa: E402

from xboxrecomp_cli import host, manifest  # noqa: E402
from xboxrecomp_cli import package as pkg  # noqa: E402
from xboxrecomp_cli.enhance import (  # noqa: E402
    atlas,
    bc3,
    dds,
    font,
    hud,
    ipk,
    pack,
    scaler,
    texhash,
    xpr,
)

# ---- fixtures ---------------------------------------------------------------


def lzss_encode(src):
    """Okumura LZSS the way ipk.lzss_decode reads it: greedy longest match
    in the last 512 ring positions, never reading what the copy itself
    writes."""
    ring = bytearray(ipk.RING)
    r = ipk.RING - ipk.MATCH_MAX
    out = bytearray()
    i = 0
    n = len(src)
    while i < n:
        flags = 0
        items = bytearray()
        for bit in range(8):
            if i >= n:
                break
            best = (0, 0)
            for back in range(1, 513):
                pos = (r - back) & (ipk.RING - 1)
                length = 0
                while (
                    length < ipk.MATCH_MAX
                    and i + length < n
                    and ((pos + length - r) & (ipk.RING - 1)) >= ipk.MATCH_MAX
                    and ring[(pos + length) & (ipk.RING - 1)] == src[i + length]
                ):
                    length += 1
                if length > best[0]:
                    best = (length, pos)
            length, pos = best
            if length > ipk.THRESHOLD:
                items += bytes([pos & 0xFF, ((pos >> 4) & 0xF0) | (length - ipk.THRESHOLD - 1)])
                for k in range(length):
                    ring[r] = src[i + k]
                    r = (r + 1) & (ipk.RING - 1)
                i += length
            else:
                flags |= 1 << bit
                items.append(src[i])
                ring[r] = src[i]
                r = (r + 1) & (ipk.RING - 1)
                i += 1
        out.append(flags)
        out += items
    return bytes(out)


def write_archive(directory, name, entries):
    """entries: [(name, data, compressed)] -> <dir>/<name>.iph + .ipk."""
    body = bytearray()
    recs = bytearray()
    for n, data, comp in entries:
        stored = lzss_encode(data) if comp else data
        recs += ipk.ENTRY.pack(
            n.encode("latin-1"), ipk.FLAG_LZSS if comp else 0, len(stored), len(body), len(data)
        )
        body += stored + b"\0" * (-len(stored) % 16)
    with open(os.path.join(directory, name + ".iph"), "wb") as f:
        f.write(ipk.HEADER.pack(ipk.MAGIC, 16, len(entries), len(body)) + recs)
    with open(os.path.join(directory, name + ".ipk"), "wb") as f:
        f.write(body)


def dxt5_blocks(w, h, ink):
    """DXT5 blocks of a white texture whose alpha is 255 where ink(x, y)
    and 0 elsewhere."""
    out = bytearray()
    for by in range(h // 4):
        for bx in range(w // 4):
            bits = 0
            for k in range(16):
                if not ink(bx * 4 + (k & 3), by * 4 + (k >> 2)):
                    bits |= 1 << (3 * k)
            out += bytes([255, 0]) + bits.to_bytes(6, "little")
            out += struct.pack("<HHI", 0xFFFF, 0xFFFF, 0)
    return bytes(out)


def dxt1_blocks(w, h, idx=0):
    """DXT1 blocks: c0 red, c1 blue (four-colour mode), every texel idx."""
    n = ((w + 3) // 4) * ((h + 3) // 4)
    sel = sum(idx << (2 * k) for k in range(16))
    return struct.pack("<HHI", 0xF800, 0x001F, sel) * n


def dds_file(w, h, fourcc, data, mips=0):
    hdr = bytearray(dds.HEADER)
    hdr[0:4] = dds.MAGIC
    flags = 0x1007 | (dds.DDSD_MIPMAPCOUNT if mips else 0)
    struct.pack_into("<IIII", hdr, 4, 124, flags, h, w)
    struct.pack_into("<I", hdr, 28, mips)
    struct.pack_into("<II4s", hdr, 76, 32, dds.DDPF_FOURCC, fourcc)
    return bytes(hdr) + data


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]


# The test font: rectangles, so every ink box is exact. H is the cap
# height reference (700 units); i has a dot; " is two marks.
GLYPHS = {
    "H": [rect(0, 0, 600, 700)],
    "I": [rect(0, 0, 200, 700)],
    "i": [rect(0, 0, 200, 500), rect(0, 600, 200, 700)],
    "o": [rect(0, 0, 500, 500)],
    '"': [rect(0, 500, 150, 700), rect(250, 500, 400, 700)],
}


def name_table(full):
    """A name table with the full name (ID 4) as a Windows UTF-16 record."""
    raw = full.encode("utf-16-be")
    return struct.pack(">HHH", 0, 1, 18) + struct.pack(">6H", 3, 1, 0x409, 4, len(raw), 0) + raw


def ttf(glyphs=GLYPHS, upem=1000, name=None):
    """A TrueType font of all-on-curve contours: glyph 0 empty, then one
    per character in code point order; cmap format 4, long loca; a name
    table when name is given."""
    chars = sorted(glyphs)
    outlines = [[]] + [glyphs[c] for c in chars]
    glyf = bytearray()
    loca = [0]
    for contours in outlines:
        if contours:
            pts = [p for c in contours for p in c]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            g = struct.pack(">hhhhh", len(contours), min(xs), min(ys), max(xs), max(ys))
            ends, end = [], -1
            for c in contours:
                end += len(c)
                ends.append(end)
            g += struct.pack(">%dH" % len(ends), *ends) + struct.pack(">H", 0)
            g += bytes([1] * len(pts))  # on-curve, int16 deltas
            px = py = 0
            dx, dy = b"", b""
            for x, y in pts:
                dx += struct.pack(">h", x - px)
                dy += struct.pack(">h", y - py)
                px, py = x, y
            g += dx + dy + b"\0" * (-len(dx + dy + g) % 4)
            glyf += g
        loca.append(len(glyf))
    n = len(outlines)
    head = bytearray(54)
    struct.pack_into(">H", head, 18, upem)
    struct.pack_into(">h", head, 50, 1)
    maxp = struct.pack(">IH", 0x00005000, n)
    hhea = bytearray(36)
    struct.pack_into(">hh", hhea, 4, 800, -200)
    struct.pack_into(">H", hhea, 34, n)
    hmtx = b"".join(struct.pack(">Hh", 600, 0) for _ in range(n))
    segs = [(ord(c), (i + 1 - ord(c)) & 0xFFFF) for i, c in enumerate(chars)] + [(0xFFFF, 1)]
    sc = len(segs)
    sub = struct.pack(">HHHHHHH", 4, 16 + 8 * sc, 0, sc * 2, 0, 0, 0)
    sub += struct.pack(">%dH" % sc, *[c for c, _ in segs]) + b"\0\0"
    sub += struct.pack(">%dH" % sc, *[c for c, _ in segs])
    sub += struct.pack(">%dH" % sc, *[d for _, d in segs])
    sub += struct.pack(">%dH" % sc, *([0] * sc))
    cmap = struct.pack(">HHHHI", 0, 1, 3, 1, 12) + sub
    tables = [
        (b"cmap", cmap),
        (b"glyf", bytes(glyf)),
        (b"head", bytes(head)),
        (b"hhea", bytes(hhea)),
        (b"hmtx", hmtx),
        (b"loca", struct.pack(">%dI" % len(loca), *loca)),
        (b"maxp", maxp),
    ]
    if name is not None:
        tables.append((b"name", name_table(name)))
    off = 12 + 16 * len(tables)
    directory, body = b"", b""
    for tag, data in tables:
        directory += struct.pack(">4sIII", tag, 0, off + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    return struct.pack(">IHHHH", 0x00010000, len(tables), 0, 0, 0) + directory + body


def ttc(faces):
    """A collection of the given single fonts: each face's directory moves
    to its place in the file and its table offsets with it (a collection's
    offsets are from the start of the file)."""
    head = 12 + 4 * len(faces)
    out, offsets = bytearray(), []
    for f in faces:
        base = head + len(out)
        offsets.append(base)
        g = bytearray(f)
        for i in range(struct.unpack_from(">H", g, 4)[0]):
            off = struct.unpack_from(">I", g, 12 + 16 * i + 8)[0]
            struct.pack_into(">I", g, 12 + 16 * i + 8, off + base)
        out += g
    return (
        struct.pack(">4sHHI", b"ttcf", 1, 0, len(faces))
        + struct.pack(">%dI" % len(faces), *offsets)
        + bytes(out)
    )


# The synthetic stock atlas, 32x32: two bands of rectangles. Boxes are
# (left, top, right, bottom), right and bottom exclusive, in stock pixels.
ATLAS_W = ATLAS_H = 32
STOCK = {
    "H": [(2, 2, 8, 11)],
    "I": [(10, 2, 12, 11)],
    '"': [(14, 2, 15, 5), (17, 2, 18, 5)],
    "i": [(2, 20, 4, 28), (2, 16, 4, 18)],
    "o": [(6, 20, 12, 28)],
    "z": [(14, 18, 20, 28)],  # not in the test font
    atlas.KEEP: [(22, 18, 28, 28)],
}
ROWS = ['HI"', "ioz" + atlas.KEEP]


def stock_ink(x, y):
    return any(
        x0 <= x < x1 and y0 <= y < y1 for boxes in STOCK.values() for x0, y0, x1, y1 in boxes
    )


def stock_box(char):
    boxes = STOCK[char]
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def stock_atlas():
    return dds.decode(
        dds.parse(dds_file(ATLAS_W, ATLAS_H, b"DXT5", dxt5_blocks(ATLAS_W, ATLAS_H, stock_ink)))
    )


# ---- ipk --------------------------------------------------------------------


def test_lzss_round_trip():
    data = (b"abcabcabcabcXYZ" * 20 + bytes(range(256)) + b"\0" * 100) * 2
    enc = lzss_encode(data)
    assert len(enc) < len(data)
    assert ipk.lzss_decode(enc, len(data)) == data
    with pytest.raises(ipk.ArchiveError, match="ended after"):
        ipk.lzss_decode(enc[: len(enc) // 2], len(data))


def test_archive_read(d):
    a = b"stored entry " * 10
    b = b"compressed entry " * 40
    write_archive(d, "media", [("DDS\\A.dds", a, False), ("dds\\B.DDS", b, True)])
    arc = ipk.Archive(d, "media")
    assert [e.path for e in arc.entries] == ["dds/a.dds", "dds/b.dds"]
    assert [e.compressed for e in arc.entries] == [False, True]
    assert arc.read(arc.entries[0]) == a
    assert arc.read(arc.entries[1]) == b
    assert arc.entries[1].stored < len(b)


def test_index_errors():
    with pytest.raises(ipk.ArchiveError, match="not an IPK1"):
        ipk.read_index(b"IPK2" + b"\0" * 12)
    with pytest.raises(ipk.ArchiveError, match="truncated"):
        ipk.read_index(ipk.HEADER.pack(ipk.MAGIC, 16, 3, 0) + b"\0" * 80)


# ---- dds --------------------------------------------------------------------


def test_dds_parse_and_extent():
    assert dds.extent(b"DXT1", 16, 8, 1) == 4 * 2 * 8
    assert dds.extent(b"DXT5", 16, 16, 3) == 16 * 16 + 16 * 4 + 16
    t = dds.parse(dds_file(16, 8, b"DXT1", dxt1_blocks(16, 8) + b"tail"))
    assert (t.width, t.height, t.levels, t.fourcc, len(t.data)) == (16, 8, 1, b"DXT1", 64)
    t = dds.parse(dds_file(16, 16, b"DXT5", b"\0" * dds.extent(b"DXT5", 16, 16, 3), mips=3))
    assert t.levels == 3 and len(t.data) == dds.extent(b"DXT5", 16, 16, 3)
    with pytest.raises(dds.DdsError, match="truncated"):
        dds.parse(dds_file(16, 8, b"DXT1", b"\0" * 10))
    with pytest.raises(dds.DdsError, match="not a DDS"):
        dds.parse(b"PNG" + b"\0" * 200)
    raw = dds.parse(
        dds_file(4, 4, b"\0\0\0\0", b"\1" * 64).replace(b"\x04\0\0\0", b"\x40\0\0\0", 1)
    )
    assert not raw.dxt


def test_dxt_decode():
    w, h, rgba = dds.decode(dds.parse(dds_file(8, 4, b"DXT1", dxt1_blocks(8, 4, 1))))
    assert (w, h) == (8, 4) and rgba[:4] == bytes((0, 0, 255, 255))
    w, h, rgba = stock_atlas()
    assert rgba[(2 * ATLAS_W + 2) * 4 : (2 * ATLAS_W + 2) * 4 + 4] == bytes((255, 255, 255, 255))
    assert rgba[3] == 0
    assert atlas.ink_box(w, rgba, 0, 9, 0, 14) == (2, 2, 8, 11)


# ---- hash, scaler, pack -----------------------------------------------------


def test_tex_hash_vectors():
    """The vectors the toolkit's tests/tex_pack checks."""
    assert texhash.tex_hash(b"") == 0x40500CA3D9E617F3
    assert texhash.tex_hash(b"\0" * 64) == 0x69597731194007AB
    assert texhash.tex_hash(bytes(range(256)) * 4 + b"xboxrecomp") == 0x0B060D91FB09F186


def test_scaler():
    flat = bytes((10, 20, 30, 255)) * 16
    up = scaler.scale(4, 4, flat, 4)
    assert len(up) == 16 * 16 * 4 and set(up[i : i + 4] for i in range(0, len(up), 4)) == {flat[:4]}
    # A diagonal edge: xBR smooths it, nearest does not. (A checkerboard
    # is no edge to xBR, which keeps it as it is.)
    diag = b"".join(
        bytes((255, 255, 255, 255)) if x > y else bytes((0, 0, 0, 255))
        for y in range(4)
        for x in range(4)
    )
    a = scaler.scale(4, 4, diag, 2)
    assert a == scaler.scale(4, 4, diag, 2) and len(a) == 8 * 8 * 4
    assert a != scaler.scale_nearest(4, 4, diag, 2)
    assert scaler.scale_nearest(2, 1, bytes((1, 2, 3, 4, 5, 6, 7, 8)), 2) == bytes(
        (1, 2, 3, 4, 1, 2, 3, 4, 5, 6, 7, 8, 5, 6, 7, 8) * 2
    )


def test_pack_write_and_read(d):
    p = os.path.join(d, "hud.pack")
    e1 = pack.PackEntry(0x20, 2, 1, pack.rgba_to_argb(bytes((1, 2, 3, 4, 5, 6, 7, 8))), name="a")
    e2 = pack.PackEntry(0x10, 1, 1, b"\0\0\0\xff", name="b", source="xbr", guest=(1, 1))
    sha = pack.write(p, [e1, e2], 4)
    assert len(sha) == 64
    assert pack.read_header(p) == (2, 4)
    with open(p, "rb") as f:
        data = f.read()
    hashes = [pack.ENTRY.unpack_from(data, pack.HEADER.size + 32 * i)[0] for i in range(2)]
    assert hashes == [0x10, 0x20]
    off = pack.ENTRY.unpack_from(data, pack.HEADER.size + 32)[5]
    assert data[off : off + 8] == bytes((3, 2, 1, 4, 7, 6, 5, 8))
    with pytest.raises(ValueError, match="two entries"):
        pack.write(p, [e1, e1], 4)
    write(os.path.join(d, "bad.pack"), "not a pack at all, really not, and long enough to say so")
    with pytest.raises(ValueError, match="bad magic"):
        pack.read_header(os.path.join(d, "bad.pack"))
    text = pack.manifest_text([e1, e2], 4, "k", "t", "x" * 64, {"name": "f.ttf", "sha256": "s"})
    assert 'font = "f.ttf"' in text and text.count("[[entry]]") == 2
    assert text.index('hash = "0000000000000010"') < text.index('hash = "0000000000000020"')


def test_pack_v2_kinds_and_bc3(d):
    """v2: the kind in flag bits 0-1, FLAG_BC3, the text scale in the
    header; a BC3 entry must be whole blocks; v1 still reads."""
    p = os.path.join(d, "hud.pack")
    art = pack.PackEntry(0x30, 1, 1, b"\0\0\0\xff", name="art")
    fnt = pack.PackEntry(0x20, 1, 1, b"\0\0\0\xff", name="font", kind=pack.KIND_FONT)
    txt = pack.PackEntry(
        0x10, 4, 4, bytes(16), name="text", source="xbr", kind=pack.KIND_TEXT, bc3=True
    )
    pack.write(p, [art, fnt, txt], 4, 2)
    with open(p, "rb") as f:
        data = f.read()
    magic, version, count, scale, index_off, text_scale = pack.HEADER.unpack_from(data)
    assert (version, count, scale, text_scale) == (2, 3, 4, 2)
    flags = [pack.ENTRY.unpack_from(data, index_off + 32 * i)[4] for i in range(3)]
    assert flags == [pack.KIND_TEXT | pack.FLAG_BC3, pack.KIND_FONT, pack.KIND_ART]
    assert len(data) == index_off + 3 * 32 + 16 + 4 + 4
    assert pack.read_header(p) == (3, 4)
    odd = pack.PackEntry(1, 6, 4, bytes(32), kind=pack.KIND_TEXT, bc3=True, name="odd")
    with pytest.raises(ValueError, match="BC3 entry odd is 6x4"):
        pack.write(p, [odd], 4)
    v1 = bytearray(data)
    struct.pack_into("<I", v1, 4, 1)
    write(os.path.join(d, "v1.pack"), "")
    with open(os.path.join(d, "v1.pack"), "wb") as f:
        f.write(v1)
    assert pack.read_header(os.path.join(d, "v1.pack")) == (3, 4)
    struct.pack_into("<I", v1, 4, 6)
    with open(os.path.join(d, "v6.pack"), "wb") as f:
        f.write(v1)
    with pytest.raises(ValueError, match="version 6"):
        pack.read_header(os.path.join(d, "v6.pack"))
    text = pack.manifest_text([art, fnt, txt], 4, "k", "t", "x" * 64, None, 2, ["us"])
    assert 'languages = ["us"]' in text
    assert "[kinds.text]\nentries = 1\nscale = 2\nbc3 = 1\nbytes = 16\n" in text
    assert "[kinds.art]\nentries = 1\nscale = 4\nbc3 = 0\nbytes = 4\n" in text
    assert 'kind = "text"\nbc3 = true' in text
    assert pack.kind_stats([art, fnt, txt]) == {
        "art": (1, 0, 4),
        "font": (1, 0, 4),
        "text": (1, 1, 16),
    }


# The block vector the toolkit's tests/tex_pack decodes too: RGBA texels in
# row order, the encoder's 16 bytes, and what the DXT5 decoder draws.
BC3_P = bytes.fromhex(
    "0aff00002ff2031f54e50c2f79d81b3f9ecb304fc3be4b00e8b16c6f0da4937f"
    "3297c08f578af39f7c7d2cafa1706bbfc663b0cfeb56fbdf10494cef353ca3ff"
)
BC3_B = bytes.fromhex("ff00f9ed94e42601ffe98017d5efbbb2")
BC3_D = bytes.fromhex(
    "10f3000010f3002410f300245ab655485ab655485ab65500a479aa6d5ab65591"
    "5ab65591a479aa915ab655b6a479aab6a479aadaef3cffda5ab655ffa479aaff"
)


def test_bc3_vector():
    assert bc3.encode(4, 4, BC3_P) == BC3_B
    assert dds.decode_level(b"DXT5", 4, 4, BC3_B) == BC3_D
    # Flat blocks: equal endpoints, every index 0.
    flat = bytes((200, 100, 50, 255)) * 16
    blk = bc3.encode(4, 4, flat)
    assert blk[0:2] == bytes((255, 255)) and blk[2:8] == bytes(6) and blk[12:] == bytes(4)
    assert dds.decode_level(b"DXT5", 4, 4, blk) == bytes((198, 101, 49, 255)) * 16
    # Four-colour mode always: c0 > c1 when the colours differ.
    ramp = b"".join(bytes((i * 16, 0, 0, 255)) for i in range(16))
    c0, c1 = struct.unpack_from("<HH", bc3.encode(4, 4, ramp), 8)
    assert c0 > c1
    # Anti-aliased white text: alpha within one step of the eight-value table.
    aa = b"".join(bytes((255, 255, 255, (i * 17) & 255)) for i in range(16))
    out = dds.decode_level(b"DXT5", 4, 4, bc3.encode(4, 4, aa))
    assert max(abs(a - b) for a, b in zip(aa[3::4], out[3::4])) <= 19
    assert out[0::4] == bytes((255,)) * 16
    # Edge blocks repeat the last row and column; the size is whole blocks.
    assert bc3.size(6, 2) == 32 and len(bc3.encode(6, 2, bytes(6 * 2 * 4))) == 32
    with pytest.raises(ValueError, match="needs 64 RGBA bytes"):
        bc3.encode(4, 4, bytes(8))


# ---- font and atlas ---------------------------------------------------------


def coverage_box(cov, width, height):
    """(left, top, right, bottom) of the coverage at alpha >= INK."""
    rgba = bytearray(width * height * 4)
    rgba[3::4] = cov
    return atlas.ink_box(width, rgba, 0, width, 0, height)


def test_font_reader_and_rasteriser():
    f = font.Font(ttf())
    assert f.upem == 1000 and f.cap_height() == 700
    assert f.glyph_index(ord("H")) and not f.glyph_index(ord("Z"))
    assert f.bbox(f.glyph_index(ord("i"))) == (0, 0, 200, 700)
    # H at 10 px per em, origin (2, 9): a 6x7 block whose edges are exact.
    cov = f.render(f.glyph_index(ord("H")), 10, 10, 2, 9, 12, 12)
    box = coverage_box(cov, 12, 12)
    assert box == (2, 2, 8, 9), box
    assert cov[4 * 12 + 4] == 255 and cov[0] == 0
    # Condensed: half as wide, as tall.
    cov = f.render(f.glyph_index(ord("H")), 5, 10, 2, 9, 12, 12)
    assert coverage_box(cov, 12, 12) == (2, 2, 5, 9)
    with pytest.raises(font.FontError):
        font.Font(b"OTTO" + b"\0" * 100)


def test_font_collection_and_names(d):
    regular = ttf(name="Test Sans")
    narrow = ttf(GLYPHS, 2000, name="Test Sans Narrow Bold")
    assert font.full_name(regular) == "Test Sans" and font.full_name(ttf()) == ""
    data = ttc([regular, narrow])
    offsets = font.face_offsets(data)
    assert len(offsets) == 2 and font.face_offsets(regular) == [0]
    assert [font.full_name(data, o) for o in offsets] == ["Test Sans", "Test Sans Narrow Bold"]
    path = os.path.join(d, "test.ttc")
    with open(path, "wb") as f:
        f.write(data)
    # Picked by full name, case and spacing aside; the outlines are the face's.
    f = font.load(path, "test sans  narrow bold")
    assert f.name == "Test Sans Narrow Bold" and f.upem == 2000
    assert f.bbox(f.glyph_index(ord("i"))) == (0, 0, 200, 700)
    with pytest.raises(font.FontError, match=r"2 faces \(Test Sans, Test Sans Narrow Bold\); name"):
        font.load(path)
    with pytest.raises(font.FontError, match="none of them 'Other'"):
        font.load(path, "Other")
    # A one-font file is taken whatever its name: the user pointed at it.
    single = os.path.join(d, "one.ttf")
    with open(single, "wb") as f:
        f.write(regular)
    assert font.load(single, "Other").name == "Test Sans"
    assert font._file_names(path) == ["Test Sans", "Test Sans Narrow Bold"]


def test_font_find(d):
    a, b = os.path.join(d, "user"), os.path.join(d, "system", "sub")
    os.makedirs(a)
    os.makedirs(b)
    write(os.path.join(a, "broken.ttf"), "not a font")
    write(os.path.join(a, "notes.txt"), "Test Sans Narrow Bold")
    with open(os.path.join(a, "regular.ttf"), "wb") as f:
        f.write(ttf(name="Test Sans"))
    with open(os.path.join(b, "family.TTC"), "wb") as f:
        f.write(ttc([ttf(name="Test Sans"), ttf(name="Test Sans Narrow Bold")]))
    dirs = [a, os.path.join(d, "system"), os.path.join(d, "absent")]
    assert font.find("Test Sans Narrow Bold", dirs) == os.path.join(b, "family.TTC")
    assert font.find("Test Sans", dirs) == os.path.join(a, "regular.ttf")
    assert font.find("Nothing", dirs) is None


def test_group_runs():
    runs = [(2, 8), (10, 12), (14, 15), (17, 18)]
    assert atlas.group_runs(runs, [7.7, 2.6, 5.1]) == [(2, 8), (10, 12), (14, 18)]
    # A glyph with no run is allowed, at the cost of its width.
    assert atlas.group_runs([(2, 8)], [6.0, 2.0]) == [(2, 8), None]
    assert atlas.group_runs([], []) == []
    # A narrow glyph is not swallowed into its neighbour when each has a
    # run: at the width alone, skipping the 1-wide one would cost 1 + 2.
    assert atlas.group_runs([(0, 4), (6, 10)], [1.0, 8.0]) == [(0, 4), (6, 10)]


def test_atlas_fit():
    """Measure, then draw: the font's glyphs in their slots, U+FFFD and the
    glyph the font lacks untouched, the i's dot a mark of its own."""
    w, h, rgba = stock_atlas()
    f = font.Font(ttf())
    assert atlas.bands(w, h, rgba) == [(2, 11), (16, 28)]
    glyphs, metrics = atlas.measure(w, h, rgba, ROWS, f)
    assert [g.char for g in glyphs] == ["H", "I", '"', "i", "o", "z", atlas.KEEP]
    assert [g.box for g in glyphs] == [stock_box(g.char) for g in glyphs]
    assert metrics == [(11, 9), (28, 9)]
    fallback = scaler.scale_nearest(w, h, rgba, 4)
    out, n, notes = atlas.render((w, h, rgba), ROWS, f, 4, fallback, gap=0)
    assert n == 5 and len(notes) == 2, notes
    assert notes[0].startswith("font: cap 9 px, one proportional scale; 0 glyphs shrunk")
    assert "'z'" in notes[1]
    ow = w * 4
    for g in glyphs:
        sl, vt, sr, vb = g.slot
        if g.char in ("z", atlas.KEEP):
            # Untouched: the xBR pixels of the slot.
            for y in range(vt * 4, vb * 4):
                a, b = (y * ow + sl * 4) * 4, (y * ow + sr * 4) * 4
                assert out[a:b] == fallback[a:b]
        else:
            got = atlas.ink_box(ow, out, sl * 4, sr * 4, vt * 4, vb * 4)
            assert got is not None, g.char
    # The i's dot stays a separate mark: a gap row between dot and stem.
    sl, vt, sr, vb = glyphs[3].slot
    ys = [
        y
        for y in range(vt * 4, vb * 4)
        if any(out[(y * ow + x) * 4 + 3] >= atlas.INK for x in range(sl * 4, sr * 4))
    ]
    assert ys and len(ys) < ys[-1] - ys[0] + 1
    assert out[((2 * 4 * ow) + 2 * 4) * 4 : ((2 * 4 * ow) + 2 * 4) * 4 + 4] == bytes(
        (255, 255, 255, 255)
    )


# A one-band atlas for the fit: H sets the cap (7 px, so 28 at 4x and 0.04
# px per unit); I and l are the same outline in boxes of different widths;
# N and M overrun their 6 px boxes by 5% and 25%. Gaps of 3 px leave each
# slot wider than its box.
FIT_GLYPHS = {
    "H": [rect(0, 0, 600, 700)],
    "I": [rect(0, 0, 200, 700)],
    "l": [rect(0, 0, 200, 700)],
    "N": [rect(0, 0, 630, 700)],
    "M": [rect(0, 0, 750, 700)],
}
FIT_STOCK = {
    "H": (2, 2, 8, 9),
    "I": (11, 2, 14, 9),
    "l": (17, 2, 22, 9),
    "N": (25, 2, 31, 9),
    "M": (34, 2, 40, 9),
}
FIT_W, FIT_H = 44, 12


def fit_render(margin=None, gap=0):
    """The fit atlas at 4x: (out, notes, {char: pack ink box}); `gap` 0
    (the whole slot) unless a test is about the guard."""

    w, h, rgba = fit_stock()
    f = font.Font(ttf(FIT_GLYPHS))
    glyphs, metrics = atlas.measure(w, h, rgba, ["HIlNM"], f)
    assert [g.box for g in glyphs] == list(FIT_STOCK.values())
    assert metrics == [(9, 7)]
    fallback = scaler.scale_nearest(w, h, rgba, 4)
    out, n, notes = atlas.render((w, h, rgba), ["HIlNM"], f, 4, fallback, margin, gap=gap)
    assert n == 5
    boxes = {}
    for g in glyphs:
        sl, vt, sr, vb = g.slot
        boxes[g.char] = atlas.ink_box(w * 4, out, sl * 4, sr * 4, vt * 4, vb * 4)
    return out, notes, boxes


def size(box):
    return box[2] - box[0], box[3] - box[1]


def test_atlas_one_weight():
    """One outline in boxes of different widths draws the same: the scale
    is the font's, not the box's."""
    _, notes, boxes = fit_render()
    assert size(boxes["I"]) == size(boxes["l"]) == (8, 28)
    # Centred on the stock box across, the bottom on the baseline.
    for c in "HIlNM":
        left, _t, right, b = boxes[c]
        x0, _y0, x1, _y1 = FIT_STOCK[c]
        assert abs((left + right) / 2 - (x0 + x1) * 2) <= 1, c
        assert b == 9 * 4, c
    # Nothing overruns its slot: no shrink, the natural sizes.
    assert size(boxes["H"]) == (24, 28)
    assert size(boxes["M"]) == (30, 28)
    assert notes == [
        "font: cap 7 px, one proportional scale; 0 glyphs shrunk within 8% to fit their slot"
    ]


def test_atlas_overrun_shrinks_proportionally():
    """Held to the stock ink box: 5% over shrinks silently, 25% over is
    named; both keep their proportions and the baseline."""
    _, notes, boxes = fit_render([0, 0, 0, 0])
    # N: 25.2 px into 24, f = 0.952, so 26.7 px tall.
    w, h = size(boxes["N"])
    assert w == 24 and abs(h - 28 * 24 / 25.2) <= 1
    assert boxes["N"][3] == 36 and boxes["N"][0] == 25 * 4
    # M: 30 px into 24, f = 0.80.
    w, h = size(boxes["M"])
    assert w == 24 and abs(h - 28 * 0.8) <= 1 and boxes["M"][3] == 36
    assert notes[0].startswith("font: cap 7 px, one proportional scale; 1 glyphs shrunk within 8%")
    assert notes[1:] == [
        "'M': shrunk 0.80 to stay in its stock ink box and margin "
        "(more than 8%: it is thinner and shorter)"
    ]
    # No glyph is enlarged toward its box.
    assert size(boxes["I"]) == (8, 28)


def outline_ratio(contours):
    pts = [p for c in contours for p in c]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (max(xs) - min(xs)) / (max(ys) - min(ys))


def test_atlas_no_distortion():
    """Ink width over height is the outline's, wherever the box is and
    whichever way the glyph is fitted."""
    for margin in (None, [0, 0, 0, 0], [1, 0, 1, 0]):
        _, _, boxes = fit_render(margin)
        for c in "HIlNM":
            ratio = outline_ratio(FIT_GLYPHS[c])
            w, h = size(boxes[c])
            assert abs(w - h * ratio) <= 1 + ratio, (margin, c, w, h)
    _, boxes = vfit_render()
    for c, (_slot, box) in boxes.items():
        ratio = outline_ratio(VFIT_GLYPHS[c])
        w, h = size(box)
        assert abs(w - h * ratio) <= 1 + ratio, (c, w, h)


def test_atlas_margin():
    """font_margin sets the region: the stock ink box grown by it, not the
    slot; without it, the slot."""
    _, _, slot = fit_render()
    _, _, tight = fit_render([0, 0, 0, 0])
    _, notes, grown = fit_render([1, 0, 1, 0])
    assert size(slot["M"]) == size(grown["M"]) == (30, 28)
    assert size(tight["M"])[0] == 24
    assert all("shrunk 0" not in x for x in notes)


def fit_stock(aa=False):
    """The fit atlas, decoded. `aa` adds what BLiNX 2's stock atlas has
    past its ink: a faint anti-aliased column each side of a
    glyph (alpha 40, under INK) and DXT5 noise (alpha 5) everywhere else,
    up to the slot edges."""
    if not aa:

        def ink(x, y):
            return any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in FIT_STOCK.values())

        return dds.decode(
            dds.parse(dds_file(FIT_W, FIT_H, b"DXT5", dxt5_blocks(FIT_W, FIT_H, ink)))
        )
    rgba = bytearray(b"\xff" * (FIT_W * FIT_H * 4))
    for y in range(FIT_H):
        for x in range(FIT_W):
            a = 5
            for x0, y0, x1, y1 in FIT_STOCK.values():
                if y0 <= y < y1 and x0 <= x < x1:
                    a = 255
                elif y0 <= y < y1 and x in (x0 - 1, x1):
                    a = max(a, 40)
            rgba[(y * FIT_W + x) * 4 + 3] = a
    return FIT_W, FIT_H, bytes(rgba)


def pack_ink_span(out, ow, slot, scale=4):
    """(first, end) of the pack columns with ink (alpha >= INK) in a slot."""
    sl, vt, sr, vb = (v * scale for v in slot)
    cols = [
        x
        for x in range(sl, sr)
        if any(out[(y * ow + x) * 4 + 3] >= atlas.INK for y in range(vt, vb))
    ]
    return cols[0], cols[-1] + 1


def test_atlas_guard_keeps_stock_clearance():
    """No redrawn glyph's ink comes nearer its slot's edges than the stock
    ink does (the neighbours' quads sample up to them), or at
    most `gap` texels nearer; 0 is the whole slot. The stock atlas here
    is anti-aliased and noisy, as BLiNX 2's is, so the clearance is the
    ink's and not any coverage's. Its glyphs keep 2 px on the left and 1
    on the right (M 4); N and M are wider than their stock ink."""
    w, h, rgba = fit_stock(aa=True)
    f = font.Font(ttf(FIT_GLYPHS))
    glyphs, _ = atlas.measure(w, h, rgba, ["HIlNM"], f)
    assert [g.box for g in glyphs] == list(FIT_STOCK.values())
    fallback = scaler.scale_nearest(w, h, rgba, 4)
    sizes = {}
    for gap in (None, 1, 0.5, 0):
        out, n, notes = atlas.render((w, h, rgba), ["HIlNM"], f, 4, fallback, gap=gap)
        assert n == 5
        cap = float("inf") if gap is None else gap
        for g in glyphs:
            sl, _vt, sr, _vb = g.slot
            left, right = g.box[0] - sl, sr - g.box[2]
            first, end = pack_ink_span(out, w * 4, g.slot)
            assert first >= (sl + min(left, cap)) * 4, (gap, g.char, first)
            assert end <= (sr - min(right, cap)) * 4, (gap, g.char, end)
            sizes[gap, g.char] = end - first
        if gap is None:
            strict = notes
    # Held to the stock ink: N (25.2 px into 24) and M (30 into 24) shrink,
    # and the note names the knob that keeps less of the clearance.
    assert sizes[None, "N"] == sizes[None, "M"] == 24
    assert strict[1:] == [
        "'M': shrunk 0.80 to stay in its slot, clear of its neighbours "
        "(more than 8%: it is thinner and shorter)",
        "font: 1 glyph(s) shrunk more than 8% to keep the stock ink's clearance;"
        " [enhance.hud] font_gap keeps less of it",
    ]
    # Half a texel each side: both keep their natural size.
    assert sizes[0.5, "N"] == sizes[0, "N"] and sizes[0.5, "M"] == sizes[0, "M"] > 24


def test_atlas_guard_is_the_ink_box():
    """The guard is the stock ink box across and the slot down: faint
    coverage and noise up to the slot edge do not move it; `cap` bounds
    the clearance kept; ink that reaches the slot edge keeps the slot."""
    w, h, rgba = fit_stock(aa=True)
    glyphs, _ = atlas.measure(w, h, rgba, ["HIlNM"], font.Font(ttf(FIT_GLYPHS)))
    for g in glyphs:
        sl, vt, sr, vb = g.slot
        assert atlas.guard(g) == (g.box[0], vt, g.box[2], vb), g.char
        assert atlas.guard(g, 0) == g.slot
        assert atlas.guard(g, 0.5) == (
            min(g.box[0], sl + 0.5),
            vt,
            max(g.box[2], sr - 0.5),
            vb,
        )
    # Stock ink touching the slot's left edge, 2 texels clear on the right.
    g = atlas.Glyph("H", (0, 0, 9, 4), (0, 1, 7, 4), 0)
    assert atlas.guard(g) == (0, 0, 7, 4)
    assert atlas.guard(g, 1) == (0, 0, 8, 4)
    # Touching both: the guard is the slot whatever the cap.
    g = atlas.Glyph("H", (0, 0, 9, 4), (0, 0, 9, 4), 0)
    assert atlas.guard(g) == atlas.guard(g, 0.5) == (0, 0, 9, 4)


def test_atlas_margin_with_guard():
    """font_margin without font_gap is the slot cut to the stock ink box
    plus the margin, as before the guard; with font_gap the guard cuts it
    too."""
    # A margin wider than the slot slack: the slot alone, as gap 0 is.
    _, _, wide = fit_render([3, 0, 3, 0], gap=None)
    _, _, free = fit_render(None, gap=0)
    assert wide == free
    # With font_gap the guard applies under the margin too.
    _, _, both = fit_render([3, 0, 3, 0], gap=0.5)
    _, _, guarded = fit_render(None, gap=0.5)
    assert both == guarded
    # And a margin tighter than the guard wins: M held to its ink box.
    _, _, tight = fit_render([0, 0, 0, 0], gap=0.5)
    assert size(tight["M"])[0] == 24


# A one-band atlas for the other fits, 12 px tall with the baseline at 9:
# the slot has 36 px above the baseline at 4x and 12 below. V and W are
# H's outline in 3 px boxes, one with little slack on the left, one with
# none on the right; o's box is taller than the glyph; p's descender and
# I-acute's accent overrun the slot; _ and ' are drawn clear of the
# baseline, past the slot bottom and top.
VFIT_GLYPHS = {
    "H": [rect(0, 0, 600, 700)],
    "V": [rect(0, 0, 600, 700)],
    "W": [rect(0, 0, 600, 700)],
    "o": [rect(0, 0, 500, 500)],
    "p": [rect(0, -400, 200, 500)],
    "\u00cd": [rect(0, 0, 200, 1000)],
    "_": [rect(0, -350, 300, -250)],
    "'": [rect(0, 800, 200, 950)],
}
VFIT_STOCK = {
    "H": (1, 2, 7, 9),
    "V": (8, 2, 11, 9),
    "W": (17, 2, 20, 9),
    "o": (21, 2, 26, 9),
    "p": (28, 4, 30, 12),
    "\u00cd": (32, 0, 34, 9),
    "_": (36, 10, 39, 11),
    "'": (41, 0, 43, 2),
}
VFIT_ROW = "".join(VFIT_STOCK)


def vfit_render(glyphs=VFIT_GLYPHS, **options):
    """The second fit atlas at 4x, drawn from `glyphs` with the render's
    `options`: (notes, {char: (slot, pack ink box)})."""

    def ink(x, y):
        return any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in VFIT_STOCK.values())

    w, h, rgba = dds.decode(dds.parse(dds_file(48, 12, b"DXT5", dxt5_blocks(48, 12, ink))))
    f = font.Font(ttf(glyphs))
    measured, metrics = atlas.measure(w, h, rgba, [VFIT_ROW], f)
    assert [g.box for g in measured] == list(VFIT_STOCK.values())
    assert metrics == [(9, 7)]
    fallback = scaler.scale_nearest(w, h, rgba, 4)
    options.setdefault("gap", 0)
    out, n, notes = atlas.render((w, h, rgba), [VFIT_ROW], f, 4, fallback, **options)
    assert n == 8
    boxes = {}
    for g in measured:
        slot = tuple(v * 4 for v in g.slot)
        boxes[g.char] = (slot, atlas.ink_box(w * 4, out, slot[0], slot[2], slot[1], slot[3]))
    return notes, boxes


def test_atlas_shift_across():
    """A glyph wider than its stock box but not its slot moves inward at
    its natural size, from either side, and is not named."""
    notes, boxes = vfit_render()
    for c in "VW":
        slot, box = boxes[c]
        assert size(box) == (24, 28), c
        assert slot[0] <= box[0] and box[2] <= slot[2] and box[3] == 36, c
    # V's centre is 2 px right of its stock box's, W's 6 px left.
    assert boxes["V"][1][0] == boxes["V"][0][0] == 28
    assert boxes["W"][1][2] == boxes["W"][0][2] == 80
    assert not any("'V'" in x or "'W'" in x for x in notes)


def test_atlas_vertical_fit():
    """An accent past the slot top and a descender past its bottom shrink
    uniformly about the baseline; a mark drawn clear of the baseline moves
    instead; a box taller than its glyph does not enlarge it."""
    notes, boxes = vfit_render()
    # The accent: 40 px above the baseline into 36, f = 0.90.
    slot, box = boxes["\u00cd"]
    assert box[1] == slot[1] == 0 and box[3] == 36
    assert abs(size(box)[0] - 8 * 0.9) <= 1
    # The descender: 16 px below into 12, f = 0.75; the baseline stays at
    # 36, so 15 px of it above and 12 below.
    slot, box = boxes["p"]
    assert box[3] == slot[3] == 48 and box[1] == 36 - 15
    assert size(box)[0] == 6
    # The underscore and the quote: shifted 2 px into the slot, unshrunk.
    slot, box = boxes["_"]
    assert box[3] == slot[3] == 48 and size(box) == (12, 4)
    slot, box = boxes["'"]
    assert box[1] == slot[1] == 0 and size(box) == (8, 6)
    # o: 20 px tall in a 28 px stock box, on the baseline.
    assert size(boxes["o"][1]) == (20, 20) and boxes["o"][1][3] == 36
    assert notes == [
        "font: cap 7 px, one proportional scale; 0 glyphs shrunk within 8% to fit their slot",
        "'p': shrunk 0.75 to stay in its slot (more than 8%: it is thinner and shorter)",
        "'\u00cd': shrunk 0.90 to stay in its slot (more than 8%: it is thinner and shorter)",
    ]


def test_atlas_stretch():
    """font_stretch widens or narrows a glyph towards its stock ink width,
    by that percent at most, and counts the ones it stops."""
    # o drawn 16 px wide against a 20 px stock box; V and W 24 against 12.
    narrow_o = dict(VFIT_GLYPHS, o=[rect(0, 0, 400, 500)])
    notes, boxes = vfit_render(narrow_o)
    assert size(boxes["o"][1]) == (16, 20)
    notes, boxes = vfit_render(narrow_o, stretch=10)
    assert abs(size(boxes["o"][1])[0] - 16 * 1.1) <= 1 and size(boxes["o"][1])[1] == 20
    assert abs(size(boxes["V"][1])[0] - 24 * 0.9) <= 1 and size(boxes["V"][1])[1] == 28
    # H, p, I-acute, _ and ' match their stock widths: o, V and W stop.
    assert notes[1] == (
        "font: each glyph widened or narrowed towards its stock ink width; 3 stopped at 10%"
    )
    notes, boxes = vfit_render(narrow_o, stretch=30)
    assert size(boxes["o"][1]) == (20, 20) and boxes["o"][1][3] == 36
    # Never past the slot: V still shifts inside it.
    slot, box = boxes["V"]
    assert slot[0] <= box[0] and box[2] <= slot[2]


def test_atlas_full_height():
    """A font_full_height glyph spans its stock ink box top to bottom,
    unshrunk across, instead of sitting on the baseline."""
    notes, boxes = vfit_render(full="p")
    slot, box = boxes["p"]
    # The stock p: rows 4-12, 16-48 at 4x; the font's is 36 px tall at k.
    assert box[1] == 16 and box[3] == 48 and size(box)[0] == 8
    assert not any("'p'" in x for x in notes)


def test_atlas_glyph_without_run():
    """More glyphs than runs in a band: each one left over is named in the
    render's notes, not dropped silently."""
    w, h, rgba = stock_atlas()
    rows = ['HI"HI', ROWS[1]]
    runs = atlas.glyph_runs(w, rgba, *atlas.bands(w, h, rgba)[0])
    glyphs, _ = atlas.measure(w, h, rgba, rows, font.Font(ttf()))
    assert [g.char for g in glyphs][:5] == ["H", "I", '"', "H", "I"]
    assert sum(1 for g in glyphs[:5] if g.slot is None) == 5 - len(runs)
    fallback = scaler.scale_nearest(w, h, rgba, 4)
    _, _, notes = atlas.render((w, h, rgba), rows, font.Font(ttf()), 4, fallback)
    assert sum("no ink run of its own" in x for x in notes) == 5 - len(runs), notes


def test_atlas_rows_mismatch():
    w, h, rgba = stock_atlas()
    with pytest.raises(atlas.AtlasError, match="2 ink bands .rows 2-10, 16-27., font_rows names 3"):
        atlas.measure(w, h, rgba, ROWS + ["x"], font.Font(ttf()))


# ---- the command ------------------------------------------------------------

HUD_TOML = """
[enhance.hud]
archives = ["media"]
textures = ["dds/ui_*", "dds/font_*"]
scale = 2
max_texels = 1024
font_atlas = "dds/font_test.dds"
font_rows = ["HI\\"", "ioz\\uFFFD"]
"""


def hud_game(d):
    """The fake game with a media archive: an 8x4 DXT1 UI texture (stored),
    the 32x32 atlas (LZSS), a 64x64 one over max_texels, one that is no
    DDS, and one outside the patterns."""
    G = host.g()
    G.m["enhance"] = manifest.parse_text(
        open(os.path.join(G.root, "game.toml"), encoding="utf-8").read() + HUD_TOML
    )["enhance"]
    atlas_dds = dds_file(ATLAS_W, ATLAS_H, b"DXT5", dxt5_blocks(ATLAS_W, ATLAS_H, stock_ink))
    write_archive(
        G.game_files,
        "media",
        [
            ("dds\\ui_bar.dds", dds_file(8, 4, b"DXT1", dxt1_blocks(8, 4)), False),
            ("dds\\font_test.dds", atlas_dds, True),
            ("dds\\ui_big.dds", dds_file(64, 64, b"DXT1", dxt1_blocks(64, 64)), False),
            ("dds\\other.dds", dds_file(4, 4, b"DXT1", dxt1_blocks(4, 4)), False),
            ("dds\\ui_notes.dds", b"hello, not a texture", False),
        ],
    )
    return G


def hud_args(**kw):
    a = A(scale=None, out=None, font=None, jobs=1, only=[], list=False, language=[])
    a.__dict__.update(kw)
    return a


def test_hud_list_and_pack(d, capsys):
    with fake_tree(d):
        G = hud_game(d)
        assert hud.run(hud_args(list=True)) == 0
        out = capsys.readouterr().out
        assert "dds/ui_bar.dds" in out and "DXT1 8x4" in out
        assert "dds/ui_big.dds" in out and "over max_texels" in out
        assert "dds/ui_notes.dds" in out and "skipped: not a DDS" in out
        assert "dds/other.dds" not in out
        assert "4 entries, 2 usable" in out
        font_path = os.path.join(d, "test.ttf")
        with open(font_path, "wb") as f:
            f.write(ttf())
        assert hud.run(hud_args(font=font_path)) == 0
        out = capsys.readouterr().out
        assert "5 glyphs rendered" in out and "'z': not in the font" in out
        p = os.path.join(G.dist, "enhance", "hud", "hud.pack")
        assert pack.read_header(p) == (2, 2)
        with open(os.path.join(G.dist, "enhance", "hud", "hud-pack.toml"), encoding="utf-8") as f:
            man = f.read()
        assert 'font = "test.ttf"' in man and "font (5 glyphs)" in man
        assert 'name = "media:dds/ui_bar.dds"' in man and "guest = [8, 4]" in man
        assert "size = [16, 8]" in man
        # The same bytes again, from one process or several, into another dir.
        hud.run(hud_args(font=font_path, out=os.path.join(d, "again"), jobs=2))
        assert open(p, "rb").read() == open(os.path.join(d, "again", "hud.pack"), "rb").read()
        capsys.readouterr()
        # No font: the hint, and the atlas goes through xBR.
        hud.run(hud_args(out=os.path.join(d, "nofont")))
        out = capsys.readouterr().out
        assert "no font" in out and "glyphs rendered" not in out
        raises(hud.run, hud_args(font=os.path.join(d, "missing.ttf")), match="no such file")
        # game.toml's font, found in the host's font folders, by its name.
        fonts = os.path.join(d, "fonts")
        os.makedirs(fonts)
        with open(os.path.join(fonts, "family.ttc"), "wb") as f:
            f.write(ttc([ttf(name="Test Sans"), ttf(name="Test Narrow")]))
        G.m["enhance"]["hud"]["font"] = "Test Narrow"
        old = font.font_dirs
        font.font_dirs = lambda: [fonts]
        try:
            assert hud.run(hud_args(out=os.path.join(d, "byname"))) == 0
            out = capsys.readouterr().out
            assert "font: Test Narrow, " in out and "5 glyphs rendered from Test Narrow" in out
            man = open(os.path.join(d, "byname", "hud-pack.toml"), encoding="utf-8").read()
            assert 'font = "family.ttc"' in man and 'font_face = "Test Narrow"' in man
            # The same glyphs as the one-font file: the face is the same font.
            assert open(os.path.join(d, "byname", "hud.pack"), "rb").read() == open(p, "rb").read()
            # --font as a name; a name nothing has; game.toml's font missing.
            assert hud.run(hud_args(font="test sans", out=os.path.join(d, "n2"))) == 0
            raises(hud.run, hud_args(font="Nothing Sans"), match="no installed font")
            G.m["enhance"]["hud"]["font"] = "Absent Sans"
            hud.run(hud_args(out=os.path.join(d, "absent")))
            assert "install Absent Sans" in capsys.readouterr().out
        finally:
            font.font_dirs = old
        raises(hud.run, hud_args(only=["nothing*"]), match="no DXT texture matched")


def test_hud_refusals(d):
    with fake_tree(d):
        raises(hud.run, hud_args(), match="no [enhance.hud] table")
        G = hud_game(d)
        rows = G.m["enhance"]["hud"]["font_rows"]
        G.m["enhance"]["hud"]["font_rows"] = rows + ["extra"]
        font_path = os.path.join(d, "test.ttf")
        with open(font_path, "wb") as f:
            f.write(ttf())
        raises(hud.run, hud_args(font=font_path), match="font_rows names 3")
        G.m["enhance"]["hud"]["font_rows"] = rows
        write(font_path, "not a font")
        raises(hud.run, hud_args(font=font_path), match="not a TrueType font")
        os.remove(os.path.join(G.game_files, "media.iph"))
        raises(hud.run, hud_args(), match="media.iph")


def test_hud_dedupe(capsys):
    def item(path, w, h, data, h64=7):
        it = hud.Item(None, type("E", (), {"path": path})())
        it.dds = type("D", (), {"width": w, "height": h, "data": data})()
        it.hash = h64
        return it

    a, b = item("a.dds", 4, 4, b"x" * 8), item("b.dds", 4, 4, b"x" * 8)
    c = item("c.dds", 4, 4, b"y" * 8, h64=8)
    assert hud.dedupe([a, c, b]) == [a, c]
    assert "b.dds: same texels as a.dds, one copy kept" in capsys.readouterr().out
    # The font atlas is the copy kept, in the first copy's place.
    assert hud.dedupe([a, c, b], font_atlas="b.dds") == [b, c]
    assert "a.dds: same texels as b.dds, one copy kept" in capsys.readouterr().out
    raises(hud.dedupe, [a, item("z.dds", 4, 4, b"z" * 8)], match="hash alike")
    raises(hud.dedupe, [a, item("w.dds", 8, 2, b"x" * 8)], match="hash alike")


def mix_file(textures):
    """A MIXF with one XPR0 of textures [(name, colour format, w, h, data)
    and optionally (low format bits, size word)], laid out as the game's:
    names, then the XPR0 at a 0x800 boundary with its texels after a 0x800
    header. A name may be str or raw bytes."""
    n = len(textures)
    head = bytearray(b"MIXF" + struct.pack("<IIIIIII", 0x20, 32 * n, 0x800, 0, 0, 0, n))
    for name, *_ in textures:
        raw = name if isinstance(name, bytes) else name.encode("latin-1")
        head += raw.ljust(32, b"\0")
    head = head.ljust(0x800, b"\0")
    hdrs = bytearray()
    body = bytearray()
    for _, color, w, h, data, *extra in textures:
        low, size = extra if extra else (0x29, 0)  # 2D, as the game's
        fmt = (color << 8) | (1 << 16) | ((w.bit_length() - 1) << 20) | ((h.bit_length() - 1) << 24)
        hdrs += struct.pack("<5I", 0x00040001, len(body), 0, fmt | low, size)
        body += data
    hdrs += struct.pack("<I", 0xFFFFFFFF)
    xhead = bytearray(b"XPR0" + struct.pack("<II", 0x800 + len(body), 0x800)) + hdrs
    return bytes(head + xhead.ljust(0x800, b"\xad") + body)


def test_mix_parse():
    a, b = dxt1_blocks(8, 4), dxt5_blocks(4, 4, lambda x, y: x < 2)
    data = mix_file(
        [("mis_a", 0x0C, 8, 4, a), ("mis_b", 0x0F, 4, 4, b), ("mis_c", 0x06, 4, 4, b"\0" * 64)]
    )
    assert xpr.is_mix(data) and not xpr.is_mix(b"DDS ")
    (n0, d0, _), (n1, d1, _), (n2, d2, note) = xpr.parse_mix(data)
    assert (n0, d0.width, d0.height, d0.fourcc, d0.data) == ("mis_a", 8, 4, b"DXT1", a)
    assert (n1, d1.fourcc, d1.data) == ("mis_b", b"DXT5", b)
    assert n2 == "mis_c" and d2 is None and "not DXT (format 0x06)" in note
    # The runtime hashes the data block as the game uploads it.
    assert texhash.tex_hash(d0.data) == texhash.tex_hash(a)
    with pytest.raises(xpr.XprError, match="not a MIXF"):
        xpr.parse_mix(b"XPR0")
    with pytest.raises(xpr.XprError, match="no XPR0"):
        xpr.parse_mix(data[:0x800] + b"nope" + data[0x804:])


def test_mix_truncated(monkeypatch):
    """A cut-off or malformed MIX is an XprError, never a struct.error."""
    data = mix_file([("mis_a", 0x0C, 8, 4, dxt1_blocks(8, 4))])
    for cut in (0x10, 0x24, 0x40, 0x802, 0x806, 0x80A, 0x80C, 0x820, 0x1000, len(data) - 1):
        with pytest.raises(xpr.XprError):
            xpr.parse_mix(data[:cut])
    # An XPR0 header size under its 12 fixed bytes, or a header size or
    # total past the end.
    for hsize, total in ((4, 0x820), (0x10000, 0x820), (0x800, 0x10000)):
        bad = bytearray(data)
        struct.pack_into("<II", bad, 0x804, total, hsize)
        with pytest.raises(xpr.XprError):
            xpr.parse_mix(bytes(bad))
    # A MIX header size under 0x20 would put the name table in the header.
    bad = bytearray(data)
    struct.pack_into("<I", bad, 4, 0x10)
    with pytest.raises(xpr.XprError, match="header size"):
        xpr.parse_mix(bytes(bad))
    # The backstop: a short read that slips past the checks.
    monkeypatch.setattr(xpr, "parse_xpr", lambda *_: struct.unpack_from("<I", b""))
    with pytest.raises(xpr.XprError, match="MIXF truncated"):
        xpr.parse_mix(data)


def test_hud_corrupt_mix_skipped():
    """load_items notes a corrupt .mix as skipped and goes on."""
    good = dxt1_blocks(8, 4)
    blobs = {"mis/bad.mix": mix_file([("bad", 0x0C, 8, 4, good)])[:0x806], "mis/ok.mix": None}
    blobs["mis/ok.mix"] = mix_file([("ok", 0x0C, 8, 4, good)])
    arc = type("A", (), {"name": "lng", "read": lambda self, e: blobs[e.path]})()
    entries = [type("E", (), {"path": p, "name": p})() for p in blobs]
    bad, ok = hud.load_items([(arc, e) for e in entries])
    assert bad.dds is None and bad.note.startswith("skipped:") and bad.label == "mis/bad.mix"
    assert ok.dds is not None and ok.label == "mis/ok.mix/ok"


def test_mix_names_sanitised():
    """Names come from the dump: empty, unprintable or path-like ones become
    their index, repeats get one, and the label is lower case."""
    t = dxt1_blocks(4, 4)
    data = mix_file(
        [
            (b"", 0x0C, 4, 4, t),
            (b"a\x01b", 0x0C, 4, 4, t),
            (b"caf\xe9", 0x0C, 4, 4, t),
            (b"../up", 0x0C, 4, 4, t),
            (b"dir\\x", 0x0C, 4, 4, t),
            (b"Mis_A", 0x0C, 4, 4, t),
            (b"Mis_A", 0x0C, 4, 4, t),
            (b'q"uote', 0x0C, 4, 4, t),
        ]
    )
    names = [n for n, _, _ in xpr.parse_mix(data)]
    assert names == ["#0", "#1", "#2", "#3", "#4", "Mis_A", "Mis_A#6", 'q"uote']
    arc = type("A", (), {"name": "lng"})()
    it = hud.Item(arc, type("E", (), {"path": "mis/x.mix", "name": "MIS\\X.MIX"})(), "Mis_A")
    assert it.label == "mis/x.mix/mis_a" and it.name == "lng:MIS\\X.MIX/Mis_A"


def test_manifest_name_escaped():
    """A name with a quote stays a valid TOML string in hud-pack.toml."""
    import tomllib

    e = pack.PackEntry(1, 1, 1, b"\0\0\0\xff", name='lng:a\\b.mix/q"u\xe9', guest=(1, 1))
    text = pack.manifest_text([e], 4, "k", "t", "0" * 64)
    assert tomllib.loads(text)["entry"][0]["name"] == 'lng:a/b.mix/q"u\xe9'


def test_mix_not_2d_swizzled():
    """Cube maps, volumes and linear textures are left out."""
    t = dxt1_blocks(4, 4)
    data = mix_file(
        [
            ("cube", 0x0C, 4, 4, t, 0x2D, 0),
            ("vol", 0x0C, 4, 4, t, 0x39, 0),
            ("linear", 0x0C, 4, 4, t, 0x29, 0x1234),
            ("ok", 0x0C, 4, 4, t),
        ]
    )
    out = xpr.parse_mix(data)
    for name, d, note in out[:3]:
        assert d is None and "not a 2D swizzled texture" in note, name
    assert out[3][0] == "ok" and out[3][1] is not None


def test_mix_no_textures(d, capsys):
    """A MIX whose XPR0 holds no texture is one skipped item, so --list
    shows it."""
    assert xpr.parse_mix(mix_file([])) == [("", None, "skipped: no textures")]
    with fake_tree(d):
        G = hud_game(d)
        write_archive(G.game_files, "lng", [("mis\\empty.mix", mix_file([]), True)])
        cfg = G.m["enhance"]["hud"]
        cfg["archives"] = cfg["archives"] + ["lng"]
        cfg["textures"] = cfg["textures"] + ["mis/*"]
        assert hud.run(hud_args(list=True)) == 0
        out = capsys.readouterr().out
        assert "mis/empty.mix" in out and "skipped: no textures" in out


def test_hud_mix_textures(d, capsys):
    """Pre-rendered text in a .mix of a second archive joins the pack, one
    entry per texture, named after the MIX's name table."""
    with fake_tree(d):
        G = hud_game(d)
        text = dxt1_blocks(8, 4, idx=1)
        write_archive(
            G.game_files,
            "lng",
            [("mis\\mis_one.mix", mix_file([("mis_one", 0x0C, 8, 4, text)]), True)],
        )
        cfg = G.m["enhance"]["hud"]
        cfg["archives"] = cfg["archives"] + ["lng"]
        cfg["textures"] = cfg["textures"] + ["mis/*"]
        assert hud.run(hud_args(list=True)) == 0
        out = capsys.readouterr().out
        assert "%016X  mis/mis_one.mix/mis_one" % texhash.tex_hash(text) in out
        assert "5 entries, 3 usable" in out
        assert hud.run(hud_args()) == 0
        man = open(os.path.join(G.dist, "enhance", "hud", "hud-pack.toml"), encoding="utf-8").read()
        assert 'name = "lng:mis/mis_one.mix/mis_one"' in man


def read_pack(path):
    """{hash: (w, h, flags, payload)} of a pack."""
    with open(path, "rb") as f:
        data = f.read()
    _, _, count, _, index_off, _ = pack.HEADER.unpack_from(data)
    recs = [pack.ENTRY.unpack_from(data, index_off + 32 * i) for i in range(count)]
    out = {}
    for i, (h, w, hh, _, flags, off) in enumerate(recs):
        end = recs[i + 1][5] if i + 1 < count else len(data)
        out[h] = (w, hh, flags, data[off:end])
    return out


def kinds_game(d):
    """hud_game plus two language archives of .mix text, a picture .mix in
    media (art: a MIX alone is not text) and a baked-text .dds in media the
    text patterns name."""
    G = hud_game(d)
    us = dxt1_blocks(8, 4, idx=1)
    jp = dxt1_blocks(8, 4, idx=2)
    pic = dxt1_blocks(8, 8, idx=3)
    sm = dxt1_blocks(4, 4, idx=1)
    write_archive(
        G.game_files, "lng_us", [("mis\\m.mix", mix_file([("m_us", 0x0C, 8, 4, us)]), True)]
    )
    write_archive(
        G.game_files, "lng_jp", [("mis\\m.mix", mix_file([("m_jp", 0x0C, 8, 4, jp)]), True)]
    )
    write_archive(
        G.game_files,
        "media",
        [
            ("dds\\ui_bar.dds", dds_file(8, 4, b"DXT1", dxt1_blocks(8, 4)), False),
            (
                "dds\\font_test.dds",
                dds_file(ATLAS_W, ATLAS_H, b"DXT5", dxt5_blocks(ATLAS_W, ATLAS_H, stock_ink)),
                True,
            ),
            ("dds\\ui_pic.mix", mix_file([("pic", 0x0C, 8, 8, pic)]), True),
            ("dds\\ui_sm_go.dds", dds_file(4, 4, b"DXT1", sm), False),
        ],
    )
    cfg = G.m["enhance"]["hud"]
    cfg["archives"] = ["media", "lng_us"]
    cfg["textures"] = cfg["textures"] + ["mis/*"]
    cfg["languages"] = {"us": ["lng_us"], "jp": ["lng_jp"]}
    cfg["text"] = ["dds/ui_sm_*"]
    return G, {"us": us, "jp": jp, "pic": pic, "sm": sm}


def test_hud_kinds_and_languages(d, capsys):
    with fake_tree(d):
        G, tex = kinds_game(d)
        assert hud.run(hud_args(list=True)) == 0
        out = capsys.readouterr().out
        h = texhash.tex_hash
        assert "language jp (lng_jp): not picked" in out
        assert "%016X  %-40s %-7s DXT1" % (h(tex["us"]), "mis/m.mix/m_us", "text/us") in out
        assert "%016X  %-40s %-7s DXT1" % (h(tex["pic"]), "dds/ui_pic.mix/pic", "art") in out
        assert "%016X  %-40s %-7s DXT1" % (h(tex["sm"]), "dds/ui_sm_go.dds", "text") in out
        assert "dds/font_test.dds" in out and " font    DXT5" in out
        assert "m_jp" not in out
        assert "(2 art, 1 font, 2 text)" in out
        assert hud.run(hud_args(list=True, language=["jp"])) == 0
        out = capsys.readouterr().out
        assert "m_jp" in out and "text/jp" in out and "m_us" not in out
        assert hud.run(hud_args(list=True, language=["us", "jp"])) == 0
        out = capsys.readouterr().out
        assert "m_jp" in out and "m_us" in out and "not picked" not in out
        raises(hud.run, hud_args(language=["fr"]), match="languages has us, jp")
        # The pack: text at 2x in BC3, art and the atlas at the scale, raw.
        assert hud.run(hud_args()) == 0
        out = capsys.readouterr().out
        assert "(2 art, 1 font, 2 text)" in out
        p = os.path.join(G.dist, "enhance", "hud", "hud.pack")
        with open(p, "rb") as f:
            assert pack.HEADER.unpack_from(f.read())[5] == hud.TEXT_SCALE
        entries = read_pack(p)
        w, hh, flags, payload = entries[h(tex["us"])]
        assert (w, hh, flags) == (16, 8, pack.KIND_TEXT | pack.FLAG_BC3)
        assert len(payload) == bc3.size(16, 8)
        _, _, rgba = dds.decode(dds.Dds(8, 4, 1, b"DXT1", tex["us"]))
        assert payload == bc3.encode(16, 8, scaler.scale(8, 4, rgba, 2))
        assert entries[h(tex["pic"])][:3] == (16, 16, pack.KIND_ART)
        assert entries[h(tex["sm"])][2] == pack.KIND_TEXT | pack.FLAG_BC3
        assert entries[h(dxt5_blocks(ATLAS_W, ATLAS_H, stock_ink))][2] == pack.KIND_FONT
        man = open(os.path.join(G.dist, "enhance", "hud", "hud-pack.toml"), encoding="utf-8").read()
        assert (
            'languages = ["us"]' in man and "[kinds.text]\nentries = 2\nscale = 2\nbc3 = 2" in man
        )


def test_hud_art_payload_unchanged(d, capsys):
    """Without languages or text patterns every entry is art or the atlas,
    built as before: xBR at the scale, A8R8G8B8, no BC3 (the v1 payload
    bytes; only the header version and the kind flags differ)."""
    with fake_tree(d):
        G = hud_game(d)
        assert hud.run(hud_args()) == 0
        capsys.readouterr()
        p = os.path.join(G.dist, "enhance", "hud", "hud.pack")
        with open(p, "rb") as f:
            assert pack.HEADER.unpack_from(f.read())[5] == 0
        entries = read_pack(p)
        bar = dxt1_blocks(8, 4)
        _, _, rgba = dds.decode(dds.Dds(8, 4, 1, b"DXT1", bar))
        assert entries[texhash.tex_hash(bar)] == (
            16,
            8,
            pack.KIND_ART,
            pack.rgba_to_argb(scaler.scale(8, 4, rgba, 2)),
        )
        atlas_blocks = dxt5_blocks(ATLAS_W, ATLAS_H, stock_ink)
        _, _, rgba = dds.decode(dds.Dds(ATLAS_W, ATLAS_H, 1, b"DXT5", atlas_blocks))
        assert entries[texhash.tex_hash(atlas_blocks)] == (
            ATLAS_W * 2,
            ATLAS_H * 2,
            pack.KIND_FONT,
            pack.rgba_to_argb(scaler.scale(ATLAS_W, ATLAS_H, rgba, 2)),
        )


# ---- package --hud-pack -----------------------------------------------------


def test_package_hud_pack(d):
    with fake_tree(d):
        G = host.g()
        raises(pkg.hud_pack_path, None, match="make it with")
        p = os.path.join(G.dist, "enhance", "hud")
        os.makedirs(p)
        pack.write(os.path.join(p, "hud.pack"), [pack.PackEntry(1, 1, 1, b"\0\0\0\xff")], 4)
        info = pkg.hud_pack_path(None)
        assert info["entries"] == 1 and info["scale"] == 4
        assert pkg.hud_pack_path(p) == info
        write(os.path.join(d, "x", "hud.pack"), "nope nope nope nope nope nope nope")
        raises(pkg.hud_pack_path, os.path.join(d, "x"), match="bad magic")
        for target, rel in (
            ("windows", "enhance/hud.pack"),
            ("macos", "../Resources/enhance/hud.pack"),
        ):
            payload = os.path.join(d, "payload-" + target)
            write(os.path.join(payload, "config.default.toml"), "[render]\nscale = 1\n")
            os.makedirs(os.path.join(payload, "enhance"))  # a payload that has one
            staged = pkg.stage_hud_pack(payload, target, info)
            assert staged["path"] == rel and staged["entries"] == 1
            assert pack.read_header(os.path.join(payload, "enhance", "hud.pack")) == (1, 4)
            with open(os.path.join(payload, "config.default.toml"), encoding="utf-8") as f:
                text = f.read()
            assert text.startswith("[render]\nscale = 1\n") and "[textures]" in text
            assert 'pack = "%s"' % rel in text
            # The defaults file is read under the player's config.toml, so
            # the key applies to an upgrade; the comment says how to opt out.
            assert "applies to an upgrade" in text and 'pack = "none"' in text
            assert "config/config.toml" in text
            assert not os.path.exists(os.path.join(payload, "enhance.toml.default"))
            # The appended table parses: one [textures], the pack key in it.
            assert text.count("[textures]") == 2  # the header and the comment's mention
            assert text.rstrip().endswith('pack = "%s"' % rel)
        # A defaults file that already opens [textures] would get a second
        # header, and the layer would reject the whole file: refused.
        payload = os.path.join(d, "payload-dup")
        write(os.path.join(payload, "config.default.toml"), '[textures]\npack = "none"\n')
        raises(pkg.stage_hud_pack, payload, "windows", info, match="already has a")
        write(os.path.join(payload, "config.default.toml"), '# [textures]\n# pack = "x"\n')
        assert pkg.stage_hud_pack(payload, "windows", info)["entries"] == 1


# ---- archive sources: the hook, streaming, BLiNX 2 unchanged -----------------

# What CLI 5ae107c (before sources, exclude, pow2 and the spill file)
# made of hud_game's table without a font: a table that does not use the
# new keys must make the same pack, manifest and digest.
PIN_DIGEST = "e0f4d4219508fd44a38fca3c897dd7d124ed7ef64ee015cad77d30bc5580b022"
PIN_PACK = "c4466c6d4c08bf46a5050fcefab9b63775febac13bf7b2dd3a98ad853c43395e"
PIN_TOML = (
    "# Texture pack manifest, written by xbr enhance hud. The pack is made\n"
    "# from your own game files: keep it private.\nschema = 1\n"
    'tool = "xboxrecomp-cli 0.16.0"\nscale = 2\nkernel = "xbr-lv2-int"\n'
    'xbe_sha256 = "9410ab98ab7a3ef7346b85d11dd591cd101b8cd439bf72c0d07906de3148cf66"\n'
    "languages = []\nentries = 2\n"
    'pack_sha256 = "c4466c6d4c08bf46a5050fcefab9b63775febac13bf7b2dd3a98ad853c43395e"\n'
    "only = []\n"
    'config = "e0f4d4219508fd44a38fca3c897dd7d124ed7ef64ee015cad77d30bc5580b022"\n\n'
    "[kinds.art]\nentries = 1\nscale = 2\nbc3 = 0\nbytes = 512\n\n"
    "[kinds.font]\nentries = 1\nscale = 2\nbc3 = 0\nbytes = 16384\n\n"
    "[kinds.text]\nentries = 0\nscale = 2\nbc3 = 0\nbytes = 0\n\n"
    '[[entry]]\nhash = "32C9FCB162C88693"\nname = "media:dds/font_test.dds"\n'
    'source = "xbr"\nguest = [32, 32]\nsize = [64, 64]\nlevels = 1\nkind = "font"\n'
    'texels_sha256 = "515ea1f9157af05864a267b7005ab2133f2b3e2d68e1900dafd69c90956bf344"\n\n'
    '[[entry]]\nhash = "BB6EE74B73A7A453"\nname = "media:dds/ui_bar.dds"\n'
    'source = "xbr"\nguest = [8, 4]\nsize = [16, 8]\nlevels = 1\nkind = "art"\n'
    'texels_sha256 = "b8644ab9d0b2bf3b8464322a2ea0a0c8c7ec3509de362ae7e16044b032795f20"\n'
)


# The same from kinds_game at jobs 3: the BLiNX 2 text path (language
# archives, .mix pictures, BC3 text at 2x) and the worker pool.
PIN_TEXT_DIGEST = "d8baa1046239738b8075a809fe14c4060806af6929cfc4895f32b150a12a8d6d"
PIN_TEXT_PACK = "4dacd60257bc3208a0c72bf62ef0c92cead1fa002683b1427f7521d254b702ea"
PIN_TEXT_TOML = (
    "# Texture pack manifest, written by xbr enhance hud. The pack is made\n"
    "# from your own game files: keep it private.\n"
    "schema = 1\n"
    'tool = "xboxrecomp-cli 0.16.0"\n'
    "scale = 2\n"
    'kernel = "xbr-lv2-int"\n'
    'xbe_sha256 = "9410ab98ab7a3ef7346b85d11dd591cd101b8cd439bf72c0d07906de3148cf66"\n'
    'languages = ["us"]\n'
    "entries = 5\n"
    'pack_sha256 = "4dacd60257bc3208a0c72bf62ef0c92cead1fa002683b1427f7521d254b702ea"\n'
    "only = []\n"
    'config = "d8baa1046239738b8075a809fe14c4060806af6929cfc4895f32b150a12a8d6d"\n'
    "\n"
    "[kinds.art]\n"
    "entries = 2\n"
    "scale = 2\n"
    "bc3 = 0\n"
    "bytes = 1536\n"
    "\n"
    "[kinds.font]\n"
    "entries = 1\n"
    "scale = 2\n"
    "bc3 = 0\n"
    "bytes = 16384\n"
    "\n"
    "[kinds.text]\n"
    "entries = 2\n"
    "scale = 2\n"
    "bc3 = 2\n"
    "bytes = 192\n"
    "\n"
    "[[entry]]\n"
    'hash = "32C9FCB162C88693"\n'
    'name = "media:dds/font_test.dds"\n'
    'source = "xbr"\n'
    "guest = [32, 32]\n"
    "size = [64, 64]\n"
    "levels = 1\n"
    'kind = "font"\n'
    'texels_sha256 = "515ea1f9157af05864a267b7005ab2133f2b3e2d68e1900dafd69c90956bf344"\n'
    "\n"
    "[[entry]]\n"
    'hash = "4EA38A2101078B19"\n'
    'name = "media:dds/ui_pic.mix/pic"\n'
    'source = "xbr"\n'
    "guest = [8, 8]\n"
    "size = [16, 16]\n"
    "levels = 1\n"
    'kind = "art"\n'
    'texels_sha256 = "b2f91d553bdd408c5c859d9985b717003a0185b02aeeef35456f457d133f6102"\n'
    "\n"
    "[[entry]]\n"
    'hash = "728957F3030765A3"\n'
    'name = "lng_us:mis/m.mix/m_us"\n'
    'source = "xbr"\n'
    "guest = [8, 4]\n"
    "size = [16, 8]\n"
    "levels = 1\n"
    'kind = "text"\n'
    "bc3 = true\n"
    'texels_sha256 = "ea14f2795a3b60fc65c1bc42ed29d67f6d4db005977126f65eb19964e34b7175"\n'
    "\n"
    "[[entry]]\n"
    'hash = "BB6EE74B73A7A453"\n'
    'name = "media:dds/ui_bar.dds"\n'
    'source = "xbr"\n'
    "guest = [8, 4]\n"
    "size = [16, 8]\n"
    "levels = 1\n"
    'kind = "art"\n'
    'texels_sha256 = "b8644ab9d0b2bf3b8464322a2ea0a0c8c7ec3509de362ae7e16044b032795f20"\n'
    "\n"
    "[[entry]]\n"
    'hash = "C6255F5FD09BCFF6"\n'
    'name = "media:dds/ui_sm_go.dds"\n'
    'source = "xbr"\n'
    "guest = [4, 4]\n"
    "size = [8, 8]\n"
    "levels = 1\n"
    'kind = "text"\n'
    "bc3 = true\n"
    'texels_sha256 = "046d35e4d941316dbabcde145e4272ef583fb0c30e355842aef2b1b6bb73d0d6"\n'
)


def _tool_line(text):
    import re

    return re.sub(r'(?m)^tool = ".*"$', 'tool = "T"', text)


def test_hud_pinned_to_5ae107c(d):
    """A table without the new keys (manifest fills their defaults in)
    digests, packs and writes its manifest as CLI 5ae107c did, and package
    does not call a pack 5ae107c made changed."""
    from xboxrecomp_cli.package import tweaks

    with fake_tree(d):
        G = hud_game(d)
        cfg = G.m["enhance"]["hud"]
        assert cfg["source"] == "ipk" and cfg["pow2"] is False
        assert hud.config_digest(cfg) == PIN_DIGEST
        assert hud.run(hud_args()) == 0
        out = os.path.join(G.dist, "enhance", "hud")
        assert host.sha256_path(os.path.join(out, "hud.pack")) == PIN_PACK
        assert not os.path.exists(os.path.join(out, "hud.pack.payload.tmp"))
        with open(os.path.join(out, "hud-pack.toml"), encoding="utf-8", newline="") as f:
            assert _tool_line(f.read()) == _tool_line(PIN_TOML)
        made = {"pack_sha256": PIN_PACK, "only": [], "config": PIN_DIGEST}
        assert tweaks.remake_problem(made) == ("", None)
        cfg["pow2"] = True
        assert hud.config_digest(cfg) != PIN_DIGEST
        assert tweaks.remake_problem(made)[0] == "the HUD settings changed"


def test_hud_text_path_pinned_to_5ae107c(d):
    """Language archives, .mix entries and BC3 text, made by three workers,
    give 5ae107c's digest, pack and manifest."""
    with fake_tree(d):
        G, _ = kinds_game(d)
        cfg = G.m["enhance"]["hud"]
        assert hud.config_digest(cfg) == PIN_TEXT_DIGEST
        assert hud.run(hud_args(jobs=3)) == 0
        out = os.path.join(G.dist, "enhance", "hud")
        assert host.sha256_path(os.path.join(out, "hud.pack")) == PIN_TEXT_PACK
        with open(os.path.join(out, "hud-pack.toml"), encoding="utf-8", newline="") as f:
            assert _tool_line(f.read()) == _tool_line(PIN_TEXT_TOML)


def test_both_pack_writers_agree(d):
    """The spill-file writer gives the in-memory writer's bytes, whatever
    order the payloads were spilled in."""

    def entries():
        return [
            pack.PackEntry(9, 2, 1, b"\x01" * 8, name="b"),
            pack.PackEntry(3, 4, 4, bytes(range(64)), name="a", kind=pack.KIND_TEXT, bc3=True),
            pack.PackEntry(5, 1, 1, b"\x02\x03\x04\x05", name="c", kind=pack.KIND_FONT),
        ]

    mem = entries()
    a = pack.write(os.path.join(d, "a.pack"), mem, 4, 2)
    old = pack.COPY_CHUNK
    pack.COPY_CHUNK = 5  # several pieces per payload
    try:
        sp = pack.Spill(os.path.join(d, "spill.tmp"))
        meta = entries()
        for e in meta:
            sp.add(e, e.texels)
        sp.close()
        assert all(e.texels is None for e in meta)
        b = pack.write(os.path.join(d, "b.pack"), meta, 4, 2, spill=sp.path)
    finally:
        pack.COPY_CHUNK = old
    assert a == b
    assert (
        open(os.path.join(d, "a.pack"), "rb").read() == open(os.path.join(d, "b.pack"), "rb").read()
    )
    assert not os.path.exists(sp.path)
    assert pack.kind_stats(meta) == pack.kind_stats(mem)
    assert pack.manifest_text(meta, 4, "k", "t", "x" * 64) == pack.manifest_text(
        mem, 4, "k", "t", "x" * 64
    )


def test_failed_pack_write_leaves_no_tmp(d):
    """A spill file that ends early, or Ctrl-C mid-write, removes
    hud.pack.tmp and keeps the old pack."""
    path = os.path.join(d, "hud.pack")
    with open(path, "wb") as f:
        f.write(b"old")
    sp = pack.Spill(os.path.join(d, "spill.tmp"))
    e = pack.PackEntry(9, 2, 1, b"\x01" * 8, name="b")
    sp.add(e, e.texels)
    sp.close()
    e.spilled = (e.spilled[0], e.spilled[1] + 4, e.spilled[2])
    with pytest.raises(ValueError, match="spill file ends inside b"):
        pack.write(path, [e], 4, spill=sp.path)
    assert not os.path.exists(path + ".tmp")
    assert open(path, "rb").read() == b"old"

    old = pack._copy_range

    def interrupted(*a):
        raise KeyboardInterrupt

    pack._copy_range = interrupted
    try:
        e.spilled = (e.spilled[0], e.spilled[1] - 4, e.spilled[2])
        with pytest.raises(KeyboardInterrupt):
            pack.write(path, [e], 4, spill=sp.path)
    finally:
        pack._copy_range = old
    assert not os.path.exists(path + ".tmp")
    assert open(path, "rb").read() == b"old"


# A protocol 1 hook over the test's archive format: the payloads, then a
# JSON list of [name, offset, size], then its length as 8 ASCII digits.
HOOK = """\
import json, sys

assert sys.argv[1] == "index"
with open(sys.argv[2], "rb") as f:
    data = f.read()
n = int(data[-8:])
rows = json.loads(data[-8 - n : -8])
print(json.dumps({"xbr_archive_index": 1,
                  "entries": [{"name": a, "offset": b, "size": c} for a, b, c in rows]}))
"""


def write_dat(path, files):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    body, rows = bytearray(), []
    for name, data in files:
        rows.append([name, len(body), len(data)])
        body += data + b"\xee" * 3
    idx = __import__("json").dumps(rows).encode()
    with open(path, "wb") as f:
        f.write(bytes(body) + idx + b"%08d" % len(idx))


HOOK_TOML = """
[enhance.hud]
source = "hook"
hook = "scripts/dat_index.py"
archives = ["Data/data4.dat"]
textures = ["data/ui/*"]
exclude = ["data/ui/backup/*"]
pow2 = true
scale = 2
"""


def hook_game(d, hook=HOOK):
    """The fake game with a hook source: data/DATA4.DAT on disk (the table
    spells it Data/data4.dat) holding the 8x4 UI bar, an excluded copy, a
    12x4 texture pow2 skips, a mipped one and one outside the patterns."""
    G = host.g()
    G.m["enhance"] = manifest.parse_text(
        open(os.path.join(G.root, "game.toml"), encoding="utf-8").read() + HOOK_TOML
    )["enhance"]
    write(os.path.join(G.root, "scripts", "dat_index.py"), hook)
    bar = dds_file(8, 4, b"DXT1", dxt1_blocks(8, 4))
    write_dat(
        os.path.join(G.game_files, "data", "DATA4.DAT"),
        [
            ("Data\\UI\\Bar.dds", bar),
            ("data\\ui\\backup\\bar.dds", dds_file(8, 4, b"DXT1", dxt1_blocks(8, 4, 1))),
            ("data\\ui\\wide.dds", dds_file(12, 4, b"DXT1", dxt1_blocks(12, 4, 2))),
            ("data\\ui\\mip.dds", dds_file(8, 8, b"DXT1", dxt1_blocks(8, 8) * 2, mips=2)),
            ("data\\other.dds", dds_file(4, 4, b"DXT1", dxt1_blocks(4, 4))),
        ],
    )
    return G


def test_hud_hook_source(d, capsys):
    """The hook's index selects like an IPK1 one: exclude, pow2's own note,
    the same hash as the IPK1 fixture's bar; an edited hook remakes the
    pack, and the hook's sha256 is a stage input."""
    with fake_tree(d):
        G = hook_game(d)
        assert hud.run(hud_args(list=True)) == 0
        out = capsys.readouterr().out
        bar_hash = texhash.tex_hash(dxt1_blocks(8, 4))
        assert "%016X  data/ui/bar.dds" % bar_hash in out
        assert "backup" not in out and "data/other.dds" not in out
        assert "data/ui/wide.dds" in out and "12x4 is not a power of two (pow2)" in out
        assert "skipped: 2 mip levels" in out
        assert "3 entries, 1 usable" in out
        assert hud.run(hud_args()) == 0
        out_dir = os.path.join(G.dist, "enhance", "hud")
        got = read_pack(os.path.join(out_dir, "hud.pack"))
        assert list(got) == [bar_hash] and got[bar_hash][:2] == (16, 8)
        man = open(os.path.join(out_dir, "hud-pack.toml"), encoding="utf-8").read()
        assert 'name = "Data/data4.dat:Data/UI/Bar.dds"' in man
        st, (_key, inputs, _up) = hud.hud_record(hud_args(), G.m["enhance"]["hud"], 2, [], out_dir)
        hook_file = os.path.join(G.root, "scripts", "dat_index.py")
        assert inputs["source"] == "hook" and inputs["hook"] == host.sha256_path(hook_file)
        capsys.readouterr()
        hud.run(hud_args())
        assert "is current" in capsys.readouterr().out
        write(hook_file, HOOK + "# edited\n")
        hud.run(hud_args())
        assert "is current" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "doc,match",
    [
        ({"xbr_archive_index": 2, "entries": []}, "version 1"),
        ({"entries": []}, "version 1"),
        ({"xbr_archive_index": 1}, "no entries list"),
        ({"xbr_archive_index": 1, "entries": [5]}, "entry 0 is not an object"),
        ({"xbr_archive_index": 1, "entries": [{"name": "", "offset": 0, "size": 1}]}, "name"),
        ({"xbr_archive_index": 1, "entries": [{"name": 3, "offset": 0, "size": 1}]}, "name"),
        ({"xbr_archive_index": 1, "entries": [{"name": "a", "offset": True, "size": 1}]}, "offset"),
        ({"xbr_archive_index": 1, "entries": [{"name": "a", "offset": 0, "size": False}]}, "size"),
        ({"xbr_archive_index": 1, "entries": [{"name": "a", "offset": -1, "size": 1}]}, "offset"),
        ({"xbr_archive_index": 1, "entries": [{"name": "a", "offset": 1.0, "size": 1}]}, "offset"),
        (
            {"xbr_archive_index": 1, "entries": [{"name": "a", "offset": 90, "size": 11}]},
            "run past",
        ),
        (
            {
                "xbr_archive_index": 1,
                "entries": [
                    {"name": "A\\b.dds", "offset": 0, "size": 1},
                    {"name": "a/B.dds", "offset": 1, "size": 1},
                ],
            },
            "entry 1 .*same path as entry 0",
        ),
    ],
)
def test_hook_index_checks(doc, match):
    from xboxrecomp_cli.enhance import sources

    with pytest.raises(sources.SourceError, match=match):
        sources.check_index(doc, 100)


@pytest.mark.parametrize(
    "hook,match",
    [
        ("import sys\nsys.stderr.write('boom\\n')\nsys.exit(3)\n", "exited 3:\n  boom"),
        ("print('not json')\n", "not JSON"),
        ('print(\'{"xbr_archive_index": 1, "entries": 4}\')\n', "no entries list"),
        ("import time\ntime.sleep(30)\n", "no index after 1 s"),
        ("import sys\nsys.stdout.write('x' * (3 << 20))\n", "printed more than 1 MB"),
    ],
)
def test_hook_failures(d, hook, match, monkeypatch):
    from xboxrecomp_cli.enhance import sources

    monkeypatch.setattr(sources.hook, "TIMEOUT", 1)
    monkeypatch.setattr(sources.hook, "STDOUT_MAX", 1 << 20)
    with fake_tree(d):
        hook_game(d, hook)
        with pytest.raises(host.CliError, match="data4.dat.*hook scripts/dat_index.py.*" + match):
            hud.run(hud_args())


GRANDCHILD = """\
import subprocess, sys, time
# A child that inherits stdout and outlives the hook's own deadline.
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
sys.stdout.write(sys.argv[1] * int(sys.argv[2]))
sys.stdout.flush()
time.sleep(30)
"""


@pytest.mark.parametrize(
    "n, why", [("0", "no index after 1 s"), (str(3 << 20), "printed more than 1 MB")]
)
def test_hook_tree_killed_with_a_grandchild_on_stdout(d, n, why):
    """The timeout and the cap hold when a child of the hook keeps stdout
    open: the whole group goes, not only the hook."""
    import time

    from xboxrecomp_cli.enhance import sources

    script = os.path.join(d, "gc.py")
    write(script, GRANDCHILD)
    t0 = time.monotonic()
    rc, _, _, got = sources.run_hook([sys.executable, "-I", script, "x", n], timeout=1, cap=1 << 20)
    assert got == why
    assert rc != 0
    assert time.monotonic() - t0 < 10


def test_hook_tree_killed_on_interrupt(d, monkeypatch):
    """Ctrl-C while the hook runs kills its group too."""
    import threading
    import time

    from xboxrecomp_cli.enhance import sources

    script = os.path.join(d, "gc.py")
    write(script, GRANDCHILD)
    seen = {}
    real = sources._kill_tree

    def spy(p):
        seen["pid"] = p.pid
        real(p)

    monkeypatch.setattr(sources.hook, "_kill_tree", spy)
    real_join = threading.Thread.join

    def join(self, timeout=None):
        if timeout == 30:
            raise KeyboardInterrupt
        return real_join(self, timeout)

    monkeypatch.setattr(threading.Thread, "join", join)
    t0 = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        sources.run_hook([sys.executable, "-I", script, "x", "0"], timeout=30)
    assert time.monotonic() - t0 < 10
    if os.name != "nt":
        # The orphaned grandchild is reaped by init a moment later.
        for _ in range(50):
            try:
                os.killpg(seen["pid"], 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            raise AssertionError("the hook's group outlived the interrupt")


def test_hook_archive_not_a_file_or_unreadable(d):
    """An archive that is a folder is refused by name; one that cannot be
    read when a texture is read becomes that texture's skip note."""
    from xboxrecomp_cli.enhance import sources

    with fake_tree(d):
        G = hook_game(d)
        dat = os.path.join(G.game_files, "data", "DATA4.DAT")
        os.rename(dat, dat + ".x")
        os.makedirs(dat)
        with pytest.raises(host.CliError, match="(?i)data/data4.dat: not a file"):
            hud.run(hud_args())
        os.rmdir(dat)
        os.rename(dat + ".x", dat)
        cfg = dict(G.m["enhance"]["hud"])
        arc = sources.open_source(G.game_files, "Data/data4.dat", cfg, G.root)
        os.remove(dat)
        with pytest.raises(sources.SourceError, match="Bar.dds: .*No such file"):
            arc.read(arc.entries[0])


def test_hook_runs_isolated(d, capsys):
    """The hook runs with -I in a fresh folder, never the repo or the dump."""
    probe = (
        "import json, os, sys\n"
        "sys.stderr.write(json.dumps([os.getcwd(), sys.flags.isolated]))\n"
        "sys.exit(1)\n"
    )
    with fake_tree(d):
        G = hook_game(d, probe)
        try:
            hud.run(hud_args())
        except host.CliError as e:
            import json

            cwd, isolated = json.loads(str(e).split("\n  ", 1)[1])
        assert isolated == 1
        assert not os.path.exists(cwd)
        real = os.path.realpath(cwd)
        for top in (G.root, G.game_files):
            assert os.path.commonpath([real, os.path.realpath(top)]) != os.path.realpath(top)


def test_hook_path_refusals(d):
    from xboxrecomp_cli.enhance import sources

    with fake_tree(d):
        G = hook_game(d)
        outside = os.path.join(os.path.dirname(G.root), "outside.py")
        write(outside, HOOK)
        os.symlink(outside, os.path.join(G.root, "scripts", "link.py"))
        G.m["enhance"]["hud"]["hook"] = "scripts/link.py"
        with pytest.raises(host.CliError, match="resolves outside the repo"):
            hud.run(hud_args())
        G.m["enhance"]["hud"]["hook"] = "../outside.py"
        with pytest.raises(host.CliError, match="must not hold .."):
            hud.run(hud_args())
        G.m["enhance"]["hud"]["hook"] = "scripts/none.py"
        with pytest.raises(host.CliError, match="no such file"):
            hud.run(hud_args())
        G.m["enhance"]["hud"]["hook"] = "scripts/dat_index.py"
        G.m["enhance"]["hud"]["archives"] = ["Data/missing.dat"]
        with pytest.raises(host.CliError, match="no such file"):
            hud.run(hud_args())
        with pytest.raises(sources.SourceError, match="must not hold"):
            sources.HookArchive(G.game_files, "../x.dat", "scripts/dat_index.py", G.root)


def test_ipk_errors_unchanged(d):
    """An IPK1 failure reads as before the sources: the .iph path, the
    archive module's text."""
    with fake_tree(d):
        G = hud_game(d)
        write(os.path.join(G.game_files, "media.iph"), "XXXX" + "\0" * 12)
        with pytest.raises(host.CliError, match=r"media\.iph: not an IPK1 index"):
            hud.run(hud_args())
        os.remove(os.path.join(G.game_files, "media.iph"))
        with pytest.raises(host.CliError, match=r"media\.iph: .*No such file"):
            hud.run(hud_args())
