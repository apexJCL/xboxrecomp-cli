"""The `afs` source, the packed-entry codec and splitter, and TIM2 pictures,
on archives and pictures the tests build themselves (never a game's).

  uv run pytest tests/test_enhance_afs_tim2.py
"""

import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_cli import fake_tree  # noqa: E402
from test_enhance_build import build_args, payloads  # noqa: E402
from test_enhance_recolour import put  # noqa: E402
from test_enhance_textures import dump_texture, game_with, inv_args  # noqa: E402

from xboxrecomp_cli import manifest  # noqa: E402
from xboxrecomp_cli.enhance import (  # noqa: E402
    build,
    classes,
    inventory,
    pack,
    packed,
    swizzle,
    texhash,
    textures,
    tga,
    tim2,
)
from xboxrecomp_cli.enhance.sources import AfsSource, SourceError  # noqa: E402
from xboxrecomp_cli.enhance.sources.afs import read_index  # noqa: E402
from xboxrecomp_cli.enhance.sources.dump import hash_text  # noqa: E402

# ---- fixtures ---------------------------------------------------------------


def afs_file(entries, names=True, pair_at_end=True):
    """An AFS archive of [(name, bytes)], data 0x800-aligned."""
    n = len(entries)
    head = b"AFS\x00" + struct.pack("<I", n)
    off = 0x800
    table, blobs = b"", b""
    for _, data in entries:
        table += struct.pack("<II", off, len(data))
        pad = (-len(data)) % 0x800
        blobs += data + bytes(pad)
        off += len(data) + pad
    nt = b""
    if names:
        for name, data in entries:
            nt += name.encode().ljust(32, b"\x00") + struct.pack(
                "<6HI", 2003, 1, 2, 3, 4, 5, len(data)
            )
    nt_off = off if names else 0
    pair = struct.pack("<II", nt_off, len(nt))
    body = head + table + (pair if pair_at_end else bytes(8))
    body = body.ljust(0x800 - 8, b"\x00")
    body += pair if not pair_at_end else bytes(8)
    return body + blobs + nt


def lz16w_literal(data):
    """`data` (an even length) as an lz16w stream of literals, then the end."""
    assert len(data) % 2 == 0
    words = [data[i : i + 2] for i in range(0, len(data), 2)]
    out = b""
    items = words + [b"\x00\x00"]  # the end mark: a token with distance 0
    for g in range(0, len(items), 16):
        group = items[g : g + 16]
        flags = 0
        if g + len(group) == len(items):
            flags |= 0x8000 >> (len(group) - 1)
        out += struct.pack("<H", flags) + b"".join(group)
    return out


def offset_table(subs, slots=None):
    slots = slots or len(subs)
    first = 4 * slots
    offs, body, at = [], b"", first
    for s in subs:
        offs.append(at)
        body += s
        at += len(s)
    offs += [0xFFFFFFFF] * (slots - len(subs))
    return struct.pack("<%dI" % slots, *offs) + body


def tim2_file(w=8, h=8, bits=8, clut=3, ncol=256, idx=None, colours=None, pictures=1):
    """A TIM2 of `pictures` indexed pictures, aligned to 0x10. `colours`
    [(r, g, b, a)] in index order; written in CSM1 order for 256."""
    n = w * h
    idx = idx if idx is not None else bytes((x + y) % ncol for y in range(h) for x in range(w))
    if bits == 8:
        img = bytes(idx)
    else:
        img = bytes((idx[i] & 15) | (idx[i + 1] & 15) << 4 for i in range(0, n, 2))
    colours = colours or [(i, 255 - i, i // 2, 0x80) for i in range(ncol)]
    stored = list(colours)
    if ncol == 256:
        for base in range(0, 256, 32):
            stored[base + 8 : base + 16] = colours[base + 16 : base + 24]
            stored[base + 16 : base + 24] = colours[base + 8 : base + 16]
    if clut == 3:
        raw = b"".join(bytes(c) for c in stored)
    else:
        raw = b"".join(
            struct.pack("<H", r >> 3 | (g >> 3) << 5 | (b >> 3) << 10 | (0x8000 if a else 0))
            for r, g, b, a in stored
        )
    hdr = 0x30
    total = hdr + len(img) + len(raw)
    pic = struct.pack(
        "<IIIHHBBBBHH",
        total,
        len(raw),
        len(img),
        hdr,
        ncol,
        0,
        1,
        clut,
        5 if bits == 8 else 4,
        w,
        h,
    )
    pic = pic.ljust(hdr, b"\x00") + img + raw
    return b"TIM2" + bytes((4, 0)) + struct.pack("<H", pictures) + bytes(8) + pic * pictures, idx


def guest_hashes(idx, w, h, colours):
    plane = texhash.tex_hash(swizzle.swizzle(idx, w, h, 1))
    fold = texhash.tex_hash(tga.guest_palette(colours)) * 31 & texhash.MASK
    return plane, plane ^ fold


# ---- lz16w and offsets --------------------------------------------------------


def test_lz16w_literals_and_the_end_mark():
    data = bytes(range(64))
    assert packed.lz16w(lz16w_literal(data)) == data


def test_lz16w_short_long_and_overlapping_tokens():
    # "ab", then 3 words from 1 word back (overlap), then a long token of 20
    # words from 4 back, then the end.
    short = (3 << 11) | 1
    long_ = 4
    stream = struct.pack("<H", 0x7000) + b"ab" + struct.pack("<HHHH", short, long_, 20, 0)
    want = b"ab" * 4
    want += (want[-8:] * 10)[:40]
    assert packed.lz16w(stream) == want


@pytest.mark.parametrize(
    "stream, why",
    [
        (struct.pack("<HH", 0x8000, (1 << 11) | 1), "back"),
        (struct.pack("<H", 0x0000) + b"ab", "no end mark"),
        (struct.pack("<HH", 0x4000, 0) + b"ab", "back"),
    ],
)
def test_lz16w_refuses_a_bad_stream(stream, why):
    with pytest.raises(packed.PackedError, match=why):
        packed.lz16w(stream)


def test_offsets_split_by_slot_and_skip_unused():
    data = offset_table([b"one!", b"two two!"], slots=4)
    assert packed.offsets(data) == [(0, b"one!"), (1, b"two two!")]


@pytest.mark.parametrize(
    "data",
    [
        b"\x00",
        struct.pack("<I", 0x40000),
        struct.pack("<II", 8, 4) + b"xx",
        struct.pack("<II", 12, 8),
    ],
)
def test_offsets_refuse_what_is_not_a_table(data):
    with pytest.raises(packed.PackedError):
        packed.offsets(data)


# ---- the afs source ---------------------------------------------------------


@pytest.mark.parametrize("pair_at_end", [True, False])
def test_afs_index_reads_names_from_either_place(d, pair_at_end):
    path = os.path.join(d, "a.afs")
    put(path, afs_file([("one.bin", b"1111"), ("two.bin", b"22")], pair_at_end=pair_at_end))
    with open(path, "rb") as f:
        rows = read_index(f, os.path.getsize(path))
    assert [(n, s) for n, _, s in rows] == [("one.bin", 4), ("two.bin", 2)]


def test_afs_without_names_or_with_repeats_names_by_index(d):
    put(os.path.join(d, "a.afs"), afs_file([("x", b"1"), ("x", b"2")]))
    put(os.path.join(d, "b.afs"), afs_file([("y", b"1")], names=False))
    src = AfsSource(d, ["*.afs"])
    assert [e.path for e in src.entries] == ["a.afs/x", "a.afs/#1", "b.afs/#0"]


def test_afs_refuses_a_file_that_is_not_one(d):
    put(os.path.join(d, "a.afs"), b"NOPE" + bytes(12))
    with pytest.raises(SourceError, match="not an AFS"):
        AfsSource(d, ["*.afs"])
    with pytest.raises(SourceError, match="no AFS archive"):
        AfsSource(d, ["*.none"])


def test_afs_decodes_splits_and_keeps_what_does_neither(d):
    t, _ = tim2_file()
    stored = offset_table([b"head", t], slots=4)
    packed_entry = lz16w_literal(offset_table([t, b"tail"], slots=2))
    put(
        os.path.join(d, "src", "g.afs"),
        afs_file([("raw.bin", stored), ("lz.bin", packed_entry), ("bare.bin", t)]),
    )
    src = AfsSource(d, ["src/*.afs"], codec="lz16w", split="offsets")
    got = dict(src.items())
    assert got["src/g.afs/raw.bin/1"] == t
    assert got["src/g.afs/lz.bin/0"] == t and got["src/g.afs/lz.bin/1"] == b"tail"
    assert got["src/g.afs/bare.bin"] == t
    assert src.read(src.entries[2]) == t


def test_afs_a_stored_table_splits_before_the_codec_runs(d):
    # A stored offsets table is tried as it is first: lz16w is lenient enough
    # to "decode" many byte strings, so codec-first would turn a stored table
    # into garbage. Pinned with a codec that would decode anything.
    t, _ = tim2_file()
    table = offset_table([b"head", t], slots=2)
    put(os.path.join(d, "g.afs"), afs_file([("a.bin", table)]))
    src = AfsSource(d, ["*.afs"], codec="lz16w", split="offsets")
    calls = []

    def codec(data):
        calls.append(data)
        return offset_table([b"decoded"], slots=1)

    src._codec = codec
    assert src.unpack(table) == [("/0", b"head"), ("/1", t)] and not calls
    assert src.unpack(b"not a table") == [("/0", b"decoded")] and calls == [b"not a table"]


# ---- TIM2 ---------------------------------------------------------------------


def test_tim2_8bit_32bit_clut_undoes_csm1_and_alpha():
    colours = [(i, 2 * i % 256, 3 * i % 256, 0x80 if i else 0x40) for i in range(256)]
    data, idx = tim2_file(colours=colours)
    (t,), skipped = tim2.pictures(data, "ps2")
    assert not skipped and t.indices == idx and t.exact
    assert t.colours[9] == (9, 18, 27, 255) and t.colours[0][3] == 0x80
    (t,), _ = tim2.pictures(data, "as-is")
    assert t.colours[9] == (9, 18, 27, 0x80)


def test_tim2_16bit_clut_widens_or_is_left_to_the_plane():
    colours = [(248, 8 * (i % 32), 0, 255) for i in range(256)]
    data, _ = tim2_file(clut=1, colours=colours)
    (t,), _ = tim2.pictures(data, "ps2", "5551")
    assert t.exact and t.colours[1] == (255, 8, 0, 255)
    (t,), _ = tim2.pictures(data, "ps2", "none")
    assert not t.exact and t.colours is not None


def test_tim2_without_a_clut_is_skipped_not_listed():
    data, _ = tim2_file()
    data = bytearray(data)
    data[0x10 + 18] = 0  # the picture's CLUT type: none
    pics, skipped = tim2.pictures(bytes(data))
    assert pics == [] and skipped == [(0, "no CLUT")]


def test_tim2_4bit_expands_low_nibble_first():
    idx = bytes(i % 16 for i in range(64))
    data, _ = tim2_file(bits=4, ncol=16, idx=idx)
    (t,), _ = tim2.pictures(data)
    assert t.bits == 4 and t.indices == idx and len(t.colours) == 16


def test_tim2_refuses_a_bad_header_and_bad_options():
    with pytest.raises(tim2.Tim2Error):
        tim2.pictures(b"TIM2" + bytes(4))
    data, _ = tim2_file()
    with pytest.raises(tim2.Tim2Error, match="tim2_alpha"):
        tim2.pictures(data, "half")
    with pytest.raises(tim2.Tim2Error, match="sizes"):
        tim2.pictures(data[:-8])


def test_tim2_candidates_are_one_exact_and_one_plane():
    colours = [(i, i, i, 0x80) for i in range(256)]
    data, idx = tim2_file(16, 16, colours=colours)
    cands = inventory.candidates("afs", "g.afs/a.bin/0", data, tim2_opts=("as-is", "5551"))
    assert [c.name for c in cands] == ["g.afs/a.bin/0/clut", "g.afs/a.bin/0"]
    plane, full = guest_hashes(idx, 16, 16, colours)
    assert cands[0].hashes == [(1, hash_text(full))]
    assert cands[1].plane == hash_text(plane) and not cands[1].hashes
    rows = build.name_rows(data, "g.afs/a.bin/0", "afs", ("as-is", "5551"))
    assert [n for n, _ in rows] == [c.name for c in cands]
    assert rows[1][1].plane_source()[0] == "plane"


def test_tim2_many_pictures_are_numbered_and_16bit_none_has_no_exact():
    data, _ = tim2_file(clut=1, pictures=2)
    cands = inventory.candidates("afs", "f", data, tim2_opts=("ps2", "none"))
    assert [c.name for c in cands] == ["f/#0", "f/#1"]


def test_a_tim2_npot_picture_says_why():
    data, _ = tim2_file(12, 8)
    (c,) = inventory.candidates("afs", "f", data)
    assert "power of two" in c.note


# ---- the manifest and the config --------------------------------------------

BASE = """schema = 1
[game]
name = "G"
slug = "g"
[xbe]
title_id = 0x12345678
[cli]
commit = "0123456789abcdef0123456789abcdef01234567"
[toolkit]
url = "https://example.invalid/tk.git"
branch = "main"
commit = "0123456789abcdef0123456789abcdef01234567"
[pipeline]
game_name = "g"
gen = "src/gen"
[build]
exe = "g"
[enhance.textures]
"""


def test_manifest_takes_the_afs_keys_and_names_bad_ones():
    m = manifest.parse_text(
        BASE + 'sources = ["afs"]\nafs = ["*.afs"]\ncodec = "lz16w"\nsplit = "offsets"\n'
        'tim2_alpha = "as-is"\ntim2_clut16 = "none"\n'
    )
    cfg = classes.game_config(m)
    assert cfg["afs"] == ["*.afs"] and cfg["codec"] == "lz16w" and cfg["tim2"] == ("as-is", "none")
    for bad, key in (
        ('sources = ["afs"]\n', "enhance.textures.afs"),
        ('codec = "zip"\n', "enhance.textures.codec"),
        ('tim2_alpha = "half"\n', "enhance.textures.tim2_alpha"),
    ):
        with pytest.raises(manifest.ManifestError, match=key):
            manifest.parse_text(BASE + bad)


# ---- end to end -----------------------------------------------------------------

AFS_TOML = """
[enhance.textures]
sources = ["afs", "dump"]
afs = ["src/*.afs"]
codec = "lz16w"
split = "offsets"
tim2_alpha = "as-is"
[enhance.textures.classes]
world = ["*/tex.bin/*"]
"""


def test_an_afs_tim2_builds_its_exact_entry_and_its_plane(d, capsys):
    with fake_tree(d):
        G = game_with(AFS_TOML)
        colours = [(i, 255 - i, (7 * i) % 256, 255) for i in range(256)]
        t, idx = tim2_file(16, 16, colours=colours)
        entry = lz16w_literal(offset_table([t], slots=2))
        put(os.path.join(G.game_files, "src", "g.afs"), afs_file([("tex.bin", entry)]))
        plane, full = guest_hashes(idx, 16, 16, colours)
        dumpd = os.path.join(d, "dump")
        dump_texture(dumpd, hash_text(full), 16, 16, "P8", plane_hash=hash_text(plane))
        assert textures.run(inv_args(dump=[dumpd])) == 0
        doc = inventory.load(os.path.join(G.dist, "enhance", inventory.FILE_NAME))
        by = {e["hash"]: e for e in doc["entries"]}
        assert by[hash_text(full)]["origins"][0]["name"] == "src/g.afs/tex.bin/0/clut"
        assert by[hash_text(full)]["status"] == inventory.JOINED
        assert by[hash_text(plane)]["recolour"]
        capsys.readouterr()
        assert textures.run(build_args(preset="all")) == 0
        rows = payloads(os.path.join(G.dist, "enhance", "textures", "textures.pack"))
        assert rows[plane][3] & pack.FLAG_RECOLOUR
        assert full in rows and not rows[full][3] & pack.FLAG_RECOLOUR
        capsys.readouterr()
