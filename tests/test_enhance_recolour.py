"""Recolour entries (pack v5): the payload, its decomposition from two
probes, the dump's .xti, the paired source and the inventory's plane
entries, on files the tests build themselves.

  uv run pytest tests/test_enhance_recolour.py
"""

import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_cli import fake_tree, write  # noqa: E402
from test_enhance import write_archive  # noqa: E402
from test_enhance_build import WORLD_TOML, build_args, payloads  # noqa: E402
from test_enhance_raw import palette32, tga_file  # noqa: E402
from test_enhance_textures import dump_texture, game_with, inv_args  # noqa: E402

from xboxrecomp_cli.enhance import (  # noqa: E402
    build,
    classes,
    inventory,
    pack,
    paired,
    recolour,
    swizzle,
    texhash,
    textures,
)
from xboxrecomp_cli.enhance.sources import DumpSource, LooseSource, SourceError  # noqa: E402
from xboxrecomp_cli.enhance.sources.dump import XTD_HEADER, hash_text, read_xti  # noqa: E402

PALETTE = [0xFF000000, 0xFFFFFFFF, 0x80FF0000]

# (payload texel, the runtime's colour under PALETTE): the toolkit's own
# vector (tests/tex_pack), so the two sides blend alike.
VECTOR = [
    (b"\x00\x01\x00\x00", 0xFF000000),
    (b"\x00\x01\xff\x00", 0xFFFFFFFF),
    (b"\x00\x01\x80\x00", 0xFF808080),
    (b"\x02\x02\x40\x00", 0x80FF0000),
    (b"\x00\x03\x00\x00", 0xFF000000),
    (b"\x03\x00\x00\x00", 0xFFFF00FF),
]


def test_recolour_matches_the_runtimes_vector():
    payload = b"".join(t for t, _ in VECTOR)
    assert recolour.recolour(payload, PALETTE) == [c for _, c in VECTOR]


def test_a_v5_pack_holds_a_recolour_entry(d):
    path = os.path.join(d, "t.pack")
    payload = b"".join(t for t, _ in VECTOR)[:16]
    e = pack.PackEntry(0xAB, 2, 2, payload, kind=pack.KIND_WORLD, recolour=True)
    pack.write(path, [e], 2, version=pack.VERSION_RECOLOUR)
    version, *_, rows = pack.read_index(path)
    assert version == 5 and rows[0][4] & pack.FLAG_RECOLOUR
    assert payloads(path)[0xAB][4] == payload


def test_a_recolour_entry_needs_v5_and_no_blocks(d):
    path = os.path.join(d, "t.pack")
    e = pack.PackEntry(0xAB, 4, 4, bytes(64), recolour=True)
    with pytest.raises(ValueError, match="version 5"):
        pack.write(path, [e], 2, version=pack.VERSION_DETILE)
    e = pack.PackEntry(0xAB, 4, 4, bytes(16), recolour=True, bc1=True)
    with pytest.raises(ValueError, match="block"):
        pack.write(path, [e], 2, version=pack.VERSION_RECOLOUR)


def colours(n=32):
    return [c for c in palette32()][:n]


def test_decompose_at_1x_gives_each_texel_its_own_index():
    w, h = 8, 8
    idx = bytes((x * 3 + y) % 7 for y in range(h) for x in range(w))
    # Two indices of one colour: the grey probe tells them apart.
    cols = colours(7)
    cols[5] = cols[2]
    f, g = recolour.probes(w, h, idx, cols)
    out = recolour.decompose(w, h, idx, cols, w, h, f, g, "wrap", "wrap")
    assert out[0::4] == idx and out[1::4] == idx and out[2::4] == bytes(w * h)


def test_decompose_reads_a_blend_back_as_a_pair():
    # One texel, between index 0 and 1 of a two-colour plane, half of each.
    idx = bytes((0, 1))
    cols = [(0, 0, 0, 255), (200, 100, 50, 255)]
    f = bytes((100, 50, 25, 255)) * 2
    g = bytes((0, 0, 0, 255)) + bytes((1, 1, 1, 255))
    out = recolour.decompose(2, 1, idx, cols, 2, 1, f, g, "clamp", "clamp")
    i0, i1, w8 = out[0], out[1], out[2]
    assert {i0, i1} == {0, 1} and abs((w8 if i1 == 1 else 255 - w8) - 128) <= 2


def test_chain_payload_is_a_level_of_pairs_each():
    w, h = 4, 4
    idx = bytes(i % 3 for i in range(16))
    cols = colours(3)
    f, g = recolour.probes(w, h, idx, cols)
    levels = [(4, 4, f), (2, 2, f[: 2 * 2 * 4]), (1, 1, f[:4])]
    greys = [(4, 4, g), (2, 2, g[:16]), (1, 1, g[:4])]
    out = recolour.chain_payload(w, h, idx, cols, levels, greys, "wrap", "wrap")
    assert len(out) == (16 + 4 + 1) * 4


def test_colours_of_a_sidecar_and_of_d3d_words():
    assert recolour.colours_of_argb("80FF0000FF000102") == [(255, 0, 0, 0x80), (0, 1, 2, 255)]
    assert recolour.colours_of_d3d(bytes((3, 2, 1, 4))) == [(1, 2, 3, 4)]


# ---- the dump's .xti --------------------------------------------------------


def write_xti(directory, w, h, data, levels=1, key=None):
    os.makedirs(directory, exist_ok=True)
    plane = texhash.tex_hash(data) if key is None else key
    head = XTD_HEADER.pack(
        b"XRTI", 1, plane, w, h, levels, 0, 0, 0, 0, XTD_HEADER.size, len(data), 0
    )
    path = os.path.join(directory, hash_text(plane) + ".xti")
    with open(path, "wb") as f:
        f.write(head + data)
    return hash_text(plane), path


def test_an_xti_is_read_and_checked(d):
    data = swizzle.swizzle(bytes(range(64)), 8, 8, 1)
    h, path = write_xti(d, 8, 8, data)
    x = read_xti(path, h)
    assert (x.width, x.height, x.levels, x.data) == (8, 8, 1, data)
    with pytest.raises(SourceError, match="header says"):
        read_xti(path, "0" * 16)
    _, bad = write_xti(os.path.join(d, "bad"), 8, 8, data, key=0x1234)
    with pytest.raises(SourceError, match="do not hash"):
        read_xti(bad, "0000000000001234")


def test_a_dump_lists_its_planes(d):
    data = bytes(64)
    h, path = write_xti(d, 8, 8, data)
    write(os.path.join(d, "0000000000000001.xti"), "XRTI")
    src = DumpSource(d)
    assert src.planes == {h: (path, 8, 8, 1)}
    assert any("0000000000000001.xti" in p for p in src.problems)


# ---- the paired source ------------------------------------------------------


def paired_file(w=8, h=8, idx=None, pals=(1,), code=3):
    """A texture header, a palette header per palette (D3DPALETTESIZE
    `code`: 256 >> code entries), the indices (one level, swizzled) at
    header + 0x80, then each palette's words."""
    idx = (
        idx
        if idx is not None
        else bytes((x // 4 + 2 * (y // 4)) for y in range(h) for x in range(w))
    )
    guest = swizzle.swizzle(idx, w, h, 1)
    fmt = 0x29 | (0x0B << 8) | (1 << 16) | ((w.bit_length() - 1) << 20)
    fmt |= (h.bit_length() - 1) << 24
    out = bytearray(struct.pack("<5I", 1 | (4 << 16), 0x80, 0, fmt, 0))
    at = 0x80 + len(guest)
    words = []
    n = 256 >> code
    for seed in pals:
        words.append(
            b"".join(
                struct.pack("<I", 0xFF000000 | (seed * 0x10101 * i & 0xFFFFFF)) for i in range(n)
            )
        )
        out += struct.pack("<3I", 1 | (3 << 16) | (code << 30), at, 0)
        at += n * 4
    out += bytes(0x80 - len(out)) + guest + b"".join(words)
    return bytes(out), idx, guest, words


def test_paired_pairs_a_texture_with_its_palettes():
    data, _, guest, words = paired_file(pals=(1, 2))
    (t,) = paired.textures(data)
    assert (t.width, t.height, t.levels, t.indices) == (8, 8, 1, guest)
    assert [p for _, p in t.palettes] == words
    assert t.plane == texhash.tex_hash(guest)
    full = t.plane ^ (texhash.tex_hash(words[1]) * 31 & texhash.MASK)
    assert paired.hashes_of(t)[1] == (1, hash_text(full))


@pytest.mark.parametrize("code, entries", [(0, 256), (1, 128), (2, 64), (3, 32)])
def test_a_palette_is_as_long_as_its_size_code_says(code, entries):
    # 256 >> code, as the runtime's palette register reads it: the full
    # hash folds in exactly those bytes.
    data, _, guest, words = paired_file(pals=(1, 2), code=code)
    (t,) = paired.textures(data)
    assert [len(p) for _, p in t.palettes] == [entries * 4] * 2
    assert [p for _, p in t.palettes] == words
    full = texhash.tex_hash(guest) ^ (texhash.tex_hash(words[0]) * 31 & texhash.MASK)
    assert paired.hashes_of(t)[0] == (0, hash_text(full))


def test_a_palette_running_past_the_file_is_dropped():
    data, _, _, _ = paired_file(code=1)
    (t,) = paired.textures(data[:-4])
    assert t.palettes == []


def test_a_paired_glob_naming_another_container_is_listed_not_guessed():
    cands = inventory.candidates("paired", "cars/a.btv", b"XPR0" + bytes(252))
    assert len(cands) == 1 and not cands[0].hashes and not cands[0].plane
    assert "paired layout" in cands[0].note
    assert build.name_rows(b"XPR0" + bytes(252), "cars/a.btv", "paired") == []


def test_a_palette_header_pointing_into_the_indices_is_dropped():
    data, _, _, _ = paired_file()
    data = bytearray(data)
    struct.pack_into("<I", data, 0x18, 0x80)  # the palette's data at the indices
    (t,) = paired.textures(bytes(data))
    assert t.palettes == []


def test_paired_candidates_are_exact_per_palette_and_one_plane(d):
    data, _, guest, words = paired_file(pals=(1, 2))
    cands = inventory.candidates("paired", "cars/a.btv", data)
    assert [c.name for c in cands] == [
        "cars/a.btv/p8@0/pal0",
        "cars/a.btv/p8@0/pal1",
        "cars/a.btv/p8@0",
    ]
    plane = texhash.tex_hash(guest)
    assert cands[0].hashes == [
        (1, hash_text(plane ^ (texhash.tex_hash(words[0]) * 31 & texhash.MASK)))
    ]
    assert cands[2].plane == hash_text(plane) and not cands[2].hashes
    rows = build.name_rows(data, "cars/a.btv", "paired")
    assert [n for n, _ in rows] == [c.name for c in cands]
    src = rows[2][1].plane_source()
    assert src[0] == "plane" and src[3] == recolour.plane_indices(8, 8, guest, True)


# ---- the inventory's plane entries -----------------------------------------


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def p8_tga(w=8, h=8):
    idx = bytes((x // 4 + 2 * (y // 4)) for y in range(h) for x in range(w))
    return tga_file(w, h, idx, [c[:3] for c in palette32()]), idx


def test_a_tga_plane_is_a_recolour_entry_and_a_dump_links_its_palette(d):
    data, idx = p8_tga()
    plane = hash_text(texhash.tex_hash(swizzle.swizzle(idx, 8, 8, 1)))
    put(os.path.join(d, "files", "a.tga"), data)
    feeder = LooseSource(os.path.join(d, "files"), ["*.tga"], extensions=(".tga",))
    dumpd = os.path.join(d, "dump")
    dump_texture(dumpd, "00000000000000AB", 8, 8, "P8", plane_hash=plane, wrap_u="clamp")
    entries, unhashed = inventory.join(inventory.scan([feeder]), [DumpSource(dumpd)])
    e = entries[plane]
    assert e["recolour"] and e["status"] == inventory.JOINED and e["origins"][0]["name"] == "a.tga"
    assert e["palettes"] == ["00000000000000AB"] and e["wrap_u"] == "clamp"
    assert entries["00000000000000AB"]["plane"] == plane
    assert unhashed == []


def test_an_old_dump_is_linked_by_its_colours(d):
    data, idx = p8_tga()
    plane = hash_text(texhash.tex_hash(swizzle.swizzle(idx, 8, 8, 1)))
    put(os.path.join(d, "files", "a.tga"), data)
    feeder = LooseSource(os.path.join(d, "files"), ["*.tga"], extensions=(".tga",))
    dumpd = os.path.join(d, "dump")
    # The run's palette: other colours, the same indices.
    run = [(i * 9, 255 - i * 9, i, 255) for i in range(4)]
    texels = b"".join(bytes((run[i][2], run[i][1], run[i][0], 255)) for i in idx)
    dump_texture(dumpd, "00000000000000CD", 8, 8, "P8", texels=texels)
    # A plane of another shape, its colours one per texel: names nothing.
    noise = bytes(range(64))
    dump_texture(dumpd, "00000000000000CE", 8, 8, "P8", texels=noise * 4)
    entries, _ = inventory.join(inventory.scan([feeder]), [DumpSource(dumpd)])
    assert entries[plane]["palettes"] == ["00000000000000CD"]
    assert "plane" not in entries["00000000000000CE"]


def test_a_one_colour_dump_names_no_plane(d):
    data, idx = p8_tga()
    plane = hash_text(texhash.tex_hash(swizzle.swizzle(idx, 8, 8, 1)))
    put(os.path.join(d, "files", "a.tga"), data)
    feeder = LooseSource(os.path.join(d, "files"), ["*.tga"], extensions=(".tga",))
    dumpd = os.path.join(d, "dump")
    dump_texture(dumpd, "00000000000000CD", 8, 8, "P8", texels=bytes((9, 9, 9, 255)) * 64)
    entries, _ = inventory.join(inventory.scan([feeder]), [DumpSource(dumpd)])
    assert entries[plane]["palettes"] == []
    assert "plane" not in entries["00000000000000CD"]


def test_a_plane_whose_hash_an_exact_entry_holds_is_marked_on_it(d):
    # A flat plane's bytes are a one-colour texture of another format: the
    # exact entry keeps the key and names the plane it shadows.
    flat = bytes(64)
    put(os.path.join(d, "files", "a.tga"), tga_file(8, 8, flat, [c[:3] for c in palette32()]))
    feeder = LooseSource(os.path.join(d, "files"), ["*.tga"], extensions=(".tga",))
    plane = hash_text(texhash.tex_hash(swizzle.swizzle(flat, 8, 8, 1)))
    dumpd = os.path.join(d, "dump")
    dump_texture(dumpd, plane, 4, 4, "A8R8G8B8", texels=flat)
    entries, _ = inventory.join(inventory.scan([feeder]), [DumpSource(dumpd)])
    e = entries[plane]
    assert e["format"] == "A8R8G8B8" and not e.get("recolour")
    assert e["plane_clash"] == ["a.tga"]
    with fake_tree(d):
        cfg = classes.game_config(game_with(WORLD_TOML).m)
        doc = {"entries": [classes.classify(e, cfg)], "dumps": [], "unhashed": []}
        out = textures._summary(doc, "inv.json", False)
    assert "  recolour planes whose hash an exact entry keeps: 1" in out
    assert "    %s a.tga" % plane in out


def test_planes_of_one_hash_and_two_sizes_keep_the_first(d):
    # 64 zero bytes are an 8x8 plane and a 16x4 one alike.
    for name, w, h in (("a.tga", 8, 8), ("b.tga", 16, 4)):
        put(
            os.path.join(d, "files", name),
            tga_file(w, h, bytes(64), [c[:3] for c in palette32()]),
        )
    feeder = LooseSource(os.path.join(d, "files"), ["*.tga"], extensions=(".tga",))
    entries, _ = inventory.join(inventory.scan([feeder]), [])
    (e,) = [e for e in entries.values() if e.get("recolour")]
    assert (e["width"], e["height"]) == (8, 8)
    assert [o["name"] for o in e["origins"]] == ["a.tga"]


def test_a_plane_only_a_dump_holds_is_unnamed_and_one_with_no_xti_is_not_an_entry(d):
    dumpd = os.path.join(d, "dump")
    guest = swizzle.swizzle(bytes(i % 4 for i in range(64)), 8, 8, 1)
    plane, _ = write_xti(dumpd, 8, 8, guest)
    dump_texture(dumpd, "00000000000000AB", 8, 8, "P8", plane_hash=plane)
    dump_texture(dumpd, "00000000000000AC", 8, 8, "P8", plane_hash="00000000000000FF")
    entries, _ = inventory.join([], [DumpSource(dumpd)])
    assert entries[plane]["status"] == inventory.UNNAMED and entries[plane]["has_texels"]
    assert "00000000000000FF" not in entries


# ---- the build --------------------------------------------------------------


def test_a_p8_tga_builds_a_recolour_entry_with_no_dump(d, capsys):
    with fake_tree(d):
        G = game_with(WORLD_TOML)
        w = h = 16
        idx = bytes(1 if x < 8 else 2 for y in range(h) for x in range(w))
        data = tga_file(w, h, idx, [c[:3] for c in palette32()])
        write_archive(G.game_files, "media", [("world\\pal.tga", data, False)])
        assert textures.run(inv_args()) == 0
        capsys.readouterr()
        assert textures.run(build_args(preset="all")) == 0
        path = os.path.join(G.dist, "enhance", "textures", "textures.pack")
        assert pack.read_index(path)[0] == pack.VERSION_RECOLOUR
        plane = texhash.tex_hash(swizzle.swizzle(idx, w, h, 1))
        pw, ph, levels, flags, payload = payloads(path)[plane]
        assert flags & pack.FLAG_RECOLOUR and (pw, ph) == (32, 32) and levels > 1
        # The middle of each half takes its own index alone; another palette
        # recolours it whole.
        row = (ph // 2) * pw * 4
        assert payload[row + 4 * 4 : row + 4 * 4 + 3] == bytes((1, 1, 0))
        assert payload[row + 28 * 4 : row + 28 * 4 + 3] == bytes((2, 2, 0))
        other = [0xFF000000 | i for i in range(256)]
        assert recolour.recolour(payload[row + 16 : row + 20], other) == [0xFF000001]
        record = open(
            os.path.join(G.dist, "enhance", "textures", "textures-pack.toml"), encoding="utf-8"
        ).read()
        assert "recolour = true" in record


def test_a_pack_with_no_recolour_entry_stays_v3(d, capsys):
    with fake_tree(d):
        G = game_with(WORLD_TOML)
        dumpd = os.path.join(d, "dump")
        dump_texture(dumpd, "00000000000000AB", 16, 16, "A8R8G8B8", texels=bytes(16 * 16 * 4))
        write_archive(G.game_files, "media", [("x.dds", b"not", False)])
        assert textures.run(inv_args(dump=[dumpd])) == 0
        assert textures.run(build_args(preset="all")) == 0
        path = os.path.join(G.dist, "enhance", "textures", "textures.pack")
        assert pack.read_index(path)[0] == pack.VERSION_CHAINS
        capsys.readouterr()


PAIRED_TOML = """
[enhance.textures]
sources = ["paired", "dump"]
paired = ["cars/*"]
[enhance.textures.classes]
world = ["cars/*"]
"""


def test_a_paired_file_builds_its_exact_entries_and_its_plane(d, capsys):
    with fake_tree(d):
        G = game_with(PAIRED_TOML)
        # 16x16: at 8 texels or fewer a texture is read as a table.
        data, _, guest, words = paired_file(16, 16, pals=(1, 2), code=1)
        put(os.path.join(G.game_files, "cars", "a.btv"), data)
        plane = texhash.tex_hash(guest)
        full = [plane ^ (texhash.tex_hash(p) * 31 & texhash.MASK) for p in words]
        dumpd = os.path.join(d, "dump")
        dump_texture(dumpd, hash_text(full[1]), 16, 16, "P8", plane_hash=hash_text(plane))
        assert textures.run(inv_args(dump=[dumpd])) == 0
        doc = inventory.load(os.path.join(G.dist, "enhance", inventory.FILE_NAME))
        by = {e["hash"]: e for e in doc["entries"]}
        assert by[hash_text(full[1])]["origins"][0]["name"] == "cars/a.btv/p8@0/pal1"
        assert by[hash_text(plane)]["palettes"] == [hash_text(full[1])]
        capsys.readouterr()
        assert textures.run(build_args(preset="all")) == 0
        rows = payloads(os.path.join(G.dist, "enhance", "textures", "textures.pack"))
        assert rows[plane][3] & pack.FLAG_RECOLOUR
        assert full[1] in rows and not rows[full[1]][3] & pack.FLAG_RECOLOUR
        capsys.readouterr()


@pytest.mark.parametrize("xti", [None, b"XRTI" + bytes(12)])
def test_a_missing_or_broken_xti_leaves_the_exact_entry_alone(d, capsys, xti):
    with fake_tree(d):
        G = game_with(WORLD_TOML)
        write_archive(G.game_files, "media", [("x.dds", b"not", False)])
        dumpd = os.path.join(d, "dump")
        plane = "00000000000000EF"
        texels = bytes((10, 20, 30, 255)) * 256
        dump_texture(dumpd, "00000000000000AB", 16, 16, "P8", texels=texels, plane_hash=plane)
        if xti is not None:
            put(os.path.join(dumpd, plane + ".xti"), xti)
        assert textures.run(inv_args(dump=[dumpd])) == 0
        out = capsys.readouterr().out
        assert (".xti" in out) == (xti is not None)
        assert textures.run(build_args(preset="all")) == 0
        path = os.path.join(G.dist, "enhance", "textures", "textures.pack")
        rows = payloads(path)
        assert list(rows) == [0xAB] and not rows[0xAB][3] & pack.FLAG_RECOLOUR
        capsys.readouterr()
