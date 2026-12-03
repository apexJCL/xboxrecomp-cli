"""enhance textures unpack and repack, on a synthetic pack of every kind of
entry: an untouched folder repacks to the same bytes, an edit replaces one
entry and keeps the rest, and what cannot be unpacked is carried.

  uv run pytest tests/test_enhance_unpack.py
"""

import hashlib
import os
import struct
import sys
import zlib

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_cli import A, fake_tree  # noqa: E402

from xboxrecomp_cli import (
    host,  # noqa: E402
    resources,  # noqa: E402
)
from xboxrecomp_cli.enhance import bc1, bc3, dds, hud, imported, mips, pack, png, textures, unpack  # noqa: E402
from xboxrecomp_cli.host import CliError  # noqa: E402

RAW = "0000000000000010"  # art, one level, raw
WORLD = "0000000000000020"  # world, full chain, raw
BC3W = "0000000000000030"  # world, BC3, 3 of 6 levels, detile
BC1W = "0000000000000040"  # world, BC1, full chain
BLEND = "0000000000000050"  # art, raw chain, mip blend
FONT = "0000000000000060"  # font, BC3, one level
PLANE = "0000000000000070"  # recolour: index pairs, never unpacked


@pytest.fixture
def d(tmp_path):
    return str(tmp_path)


def gradient(w, h, alpha=255, seed=0):
    out = bytearray()
    for y in range(h):
        for x in range(w):
            out += bytes(
                ((x * 37 + seed) & 255, (y * 53 + seed) & 255, (x * y + seed) & 255, alpha)
            )
    return bytes(out)


def chain(w, h, rgba, levels, enc):
    parts = []
    for i in range(levels):
        if i:
            w, h, rgba = mips.down2(w, h, rgba)
        if enc == "bc3":
            parts.append(bc3.encode(w, h, rgba))
        elif enc == "bc1":
            parts.append(bc1.encode(w, h, rgba))
        else:
            parts.append(pack.rgba_to_argb(rgba))
    return b"".join(parts)


def entry(h, w, ht, levels, enc="raw", kind=pack.KIND_WORLD, seed=0, **kw):
    texels = chain(w, ht, gradient(w, ht, seed=seed), levels, enc)
    return pack.PackEntry(
        int(h, 16),
        w,
        ht,
        texels,
        levels=levels,
        kind=kind,
        bc3=enc == "bc3",
        bc1=enc == "bc1",
        **kw,
    )


def a_pack(d, name="textures.pack"):
    """A version 6 pack holding one entry of each sort, as build writes it."""
    plane = bytes((1, 2, 128, 0)) * (8 * 8)
    entries = [
        entry(RAW, 16, 8, 1, kind=pack.KIND_ART, seed=1),
        entry(WORLD, 16, 16, 5, seed=2),
        entry(BC3W, 32, 32, 3, "bc3", seed=3, detile=True),
        entry(BC1W, 16, 16, 5, "bc1", seed=4),
        entry(BLEND, 16, 16, 5, kind=pack.KIND_ART, seed=5, blend=True),
        entry(FONT, 16, 16, 1, "bc3", kind=pack.KIND_FONT, seed=6),
        pack.PackEntry(int(PLANE, 16), 8, 8, plane, kind=pack.KIND_WORLD, recolour=True),
    ]
    p = os.path.join(d, "hd", name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    pack.write(p, entries, 2, text_scale=2, version=pack.VERSION_BLEND)
    return p


def unpack_args(p, **kw):
    a = A(verb="unpack", pack=p, out=None, only=[], list=False, jobs=1, ignore_disk_space=True)
    a.__dict__.update(kw)
    return a


def repack_args(directory, **kw):
    a = A(
        verb="repack",
        dir=directory,
        out=None,
        base=None,
        list=False,
        jobs=1,
        ignore_disk_space=True,
    )
    a.__dict__.update(kw)
    return a


def hud_args(**kw):
    a = A(
        scale=None,
        out=None,
        font=None,
        jobs=1,
        only=[],
        list=False,
        language=[],
        import_dir=None,
        from_dumps=[],
        misses=[],
        mips="auto",
        ignore_disk_space=True,
    )
    a.__dict__.update(kw)
    return a


def read(path):
    with open(path, "rb") as f:
        return f.read()


def rows_of(path):
    """{hash: (w, h, levels, flags, payload)}."""
    data = read(path)
    _v, _s, _t, _c, rows = pack.read_index(path)
    return {
        "%016X" % r[0]: (r[1], r[2], r[3], r[4], data[r[5] : r[5] + pack.payload_bytes(*r[1:5])])
        for r in rows
    }


def dirs():
    G = host.g()
    return os.path.join(G.dist, "enhance", "unpack"), os.path.join(G.dist, "enhance", "repack")


# ---- unpack ------------------------------------------------------------------


def test_unpack_writes_level_0_of_each_entry_at_the_pack_size(d, capsys):
    with fake_tree(d):
        src = a_pack(d)
        assert textures.run(unpack_args(src)) == 0
        out, _ = dirs()
        names = sorted(os.listdir(out))
        assert names == sorted(h + ".png" for h in (RAW, WORLD, BC3W, BC1W, BLEND, FONT)) + [
            "index.json"
        ]
        assert png.read(os.path.join(out, RAW + ".png")) == (16, 8, gradient(16, 8, seed=1))
        # A BC entry is its blocks decoded, as the GPU would.
        w, h, rgba = png.read(os.path.join(out, BC3W + ".png"))
        assert (w, h) == (32, 32)
        blocks = rows_of(src)[BC3W][4][: bc3.size(32, 32)]
        assert rgba == dds.decode_level(b"DXT5", 32, 32, blocks)
        doc = unpack.read_index(out)
        row = doc["entries"][BC3W]
        assert (row["encode"], row["kind"], row["levels"], row["detile"]) == (
            "bc3",
            "world",
            3,
            True,
        )
        assert row["full_chain"] is False and doc["entries"][WORLD]["full_chain"] is True
        assert doc["entries"][BLEND]["mip_blend"] is True
        assert doc["entries"][FONT]["kind"] == "font"
        assert doc["entries"][PLANE]["carried"] == "recolour"
        assert doc["unpacked"]["version"] == 6 and doc["unpacked"]["text_scale"] == 2
        said = capsys.readouterr().out
        assert (
            "wrote 6 PNG" in said and "1 recolour entries" in said and "keep them private" in said
        )


def test_unpack_list_writes_nothing(d, capsys):
    with fake_tree(d):
        assert textures.run(unpack_args(a_pack(d), list=True)) == 0
        assert not os.path.exists(dirs()[0])
        said = capsys.readouterr().out
        assert "%s  32x32 x3 bc3 world" % BC3W in said and "carried (recolour)" in said


def test_unpack_refuses_a_file_that_is_no_pack(d):
    with fake_tree(d):
        p = os.path.join(d, "x.pack")
        with open(p, "wb") as f:
            f.write(b"nope" * 20)
        with pytest.raises(CliError, match="not a texture pack"):
            textures.run(unpack_args(p))


def test_unpack_refuses_an_export_folder(d):
    with fake_tree(d):
        out = os.path.join(d, "export")
        os.makedirs(out)
        with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as f:
            f.write('{"schema": 1, "textures": {}}')
        with pytest.raises(CliError, match="another tool"):
            textures.run(unpack_args(a_pack(d), out=out))


# ---- the round trip ------------------------------------------------------------


@pytest.mark.parametrize("jobs", [1, 2])
def test_an_untouched_folder_repacks_byte_for_byte(d, capsys, jobs):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src, jobs=jobs))
        out, rep = dirs()
        assert textures.run(repack_args(out, jobs=jobs)) == 0
        assert read(os.path.join(rep, "textures.pack")) == read(src)
        said = capsys.readouterr().out
        assert "0 edited, 6 as unpacked, 1 carried" in said and "byte for byte" in said


def test_a_hud_pack_keeps_its_name_and_version(d):
    with fake_tree(d):
        entries = [
            entry(RAW, 16, 8, 1, kind=pack.KIND_ART),
            entry(FONT, 16, 16, 1, "bc3", kind=pack.KIND_TEXT),
        ]
        src = os.path.join(d, "hud.pack")
        pack.write(src, entries, 2)
        textures.run(unpack_args(src))
        out, rep = dirs()
        textures.run(repack_args(out))
        assert read(os.path.join(rep, "hud.pack")) == read(src)


def test_a_resaved_unchanged_png_is_untouched(d):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, rep = dirs()
        # Other file bytes, the same texels: a tEXt chunk and another deflate level.
        p = os.path.join(out, WORLD + ".png")
        w, h, rgba = png.read(p)
        rows = b"".join(b"\0" + rgba[y * w * 4 : (y + 1) * w * 4] for y in range(h))
        data = (
            png.SIGNATURE
            + png._chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + png._chunk(b"tEXt", b"Software\0an editor")
            + png._chunk(b"IDAT", zlib.compress(rows, 1))
            + png._chunk(b"IEND", b"")
        )
        with open(p, "wb") as f:
            f.write(data)
        textures.run(repack_args(out))
        assert read(os.path.join(rep, "textures.pack")) == read(src)


def test_hud_import_of_an_unpacked_folder_repacks_it(d):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, _ = dirs()
        dest = os.path.join(d, "via-import")
        assert hud.run(hud_args(import_dir=out, out=dest)) == 0
        assert read(os.path.join(dest, "textures.pack")) == read(src)
        with pytest.raises(CliError, match="--only"):
            hud.run(hud_args(import_dir=out, only=[RAW]))


def test_edits_replace_their_entries_and_keep_the_rest(d, capsys):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, rep = dirs()
        # The world chain at twice the size, a BC3 entry at its own, a BC1
        # one given alpha, the blend chain at its own.
        png.write(os.path.join(out, WORLD + ".png"), 32, 32, gradient(32, 32, seed=9))
        png.write(os.path.join(out, BC3W + ".png"), 32, 32, gradient(32, 32, seed=8))
        png.write(os.path.join(out, BC1W + ".png"), 16, 16, gradient(16, 16, alpha=100, seed=7))
        png.write(os.path.join(out, BLEND + ".png"), 64, 64, gradient(64, 64, seed=6))
        assert textures.run(repack_args(out)) == 0
        before, after = rows_of(src), rows_of(os.path.join(rep, "textures.pack"))
        assert set(before) == set(after)
        for h in (RAW, FONT, PLANE):
            assert after[h] == before[h]
        # A full chain stays full at the new size, the kind stays world.
        w, ht, levels, flags, payload = after[WORLD]
        assert (w, ht, levels, flags) == (32, 32, 6, pack.KIND_WORLD)
        assert payload == chain(32, 32, gradient(32, 32, seed=9), 6, "raw")
        # A short chain keeps its length at the same size, its marks and encoding.
        w, ht, levels, flags, payload = after[BC3W]
        assert (w, ht, levels) == (32, 32, 3)
        assert flags == pack.KIND_WORLD | pack.FLAG_BC3 | pack.FLAG_DETILE_HEX
        assert payload == chain(32, 32, gradient(32, 32, seed=8), 3, "bc3")
        # BC1 cannot keep the alpha the edit added.
        assert after[BC1W][3] == pack.KIND_WORLD | pack.FLAG_BC3
        assert after[BLEND][:4] == (64, 64, 7, pack.KIND_ART | pack.FLAG_MIP_BLEND)
        said = capsys.readouterr().out
        assert "4 edited, 2 as unpacked, 1 carried" in said
        assert "uses alpha now, so BC3 instead of BC1" in said
        assert unpack.read_index(out) is not None


def test_a_short_chain_keeps_its_smallest_level():
    row = {"width": 32, "height": 32, "levels": 3, "full_chain": False}
    assert unpack.levels_after(row, 32, 32) == 3  # down to 8x8
    assert unpack.levels_after(row, 64, 64) == 4
    assert unpack.levels_after(row, 16, 16) == 2
    assert unpack.levels_after(dict(row, levels=1), 64, 64) == 1
    assert unpack.levels_after(dict(row, levels=6, full_chain=True), 64, 64) == 7


def test_another_aspect_is_refused(d):
    with fake_tree(d):
        textures.run(unpack_args(a_pack(d)))
        out, _ = dirs()
        png.write(os.path.join(out, RAW + ".png"), 16, 16, gradient(16, 16))
        with pytest.raises(CliError, match="compares the aspect exactly"):
            textures.run(repack_args(out))


def test_odd_blocks_go_raw(d, capsys):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, rep = dirs()
        png.write(os.path.join(out, FONT + ".png"), 6, 6, gradient(6, 6))
        textures.run(repack_args(out))
        assert rows_of(os.path.join(rep, "textures.pack"))[FONT][:4] == (6, 6, 1, pack.KIND_FONT)
        assert "not whole blocks, kept raw" in capsys.readouterr().out


def test_repack_list_names_the_edits_and_writes_nothing(d, capsys):
    with fake_tree(d):
        textures.run(unpack_args(a_pack(d)))
        out, rep = dirs()
        png.write(os.path.join(out, RAW + ".png"), 32, 16, gradient(32, 16))
        assert textures.run(repack_args(out, list=True)) == 0
        assert not os.path.exists(rep)
        said = capsys.readouterr().out
        assert "%s  edited, 32x16 x1" % RAW in said and "1 edited, 5 as unpacked" in said


def test_a_deleted_png_keeps_its_entry(d, capsys):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, rep = dirs()
        os.remove(os.path.join(out, WORLD + ".png"))
        textures.run(repack_args(out))
        assert read(os.path.join(rep, "textures.pack")) == read(src)
        assert "1 PNG files are gone" in capsys.readouterr().out


def test_only_carries_the_rest_and_a_wider_unpack_keeps_edits(d):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src, only=[RAW]))
        out, rep = dirs()
        assert sorted(os.listdir(out)) == ["%s.png" % RAW, "index.json"]
        png.write(os.path.join(out, RAW + ".png"), 32, 16, gradient(32, 16, seed=3))
        textures.run(unpack_args(src, only=["*"]))
        assert png.read(os.path.join(out, RAW + ".png"))[:2] == (32, 16)
        assert len(os.listdir(out)) == 7
        textures.run(repack_args(out))
        after = rows_of(os.path.join(rep, "textures.pack"))
        assert after[RAW][:2] == (32, 16)
        assert {h: v for h, v in after.items() if h != RAW} == {
            h: v for h, v in rows_of(src).items() if h != RAW
        }


def test_a_lost_index_row_counts_the_pack_as_the_baseline(d):
    """An edit kept from before with no row: unpack must not take it as the
    untouched texels."""
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, rep = dirs()
        png.write(os.path.join(out, RAW + ".png"), 16, 8, gradient(16, 8, seed=77))
        os.remove(os.path.join(out, "index.json"))
        textures.run(unpack_args(src))
        textures.run(repack_args(out))
        assert rows_of(os.path.join(rep, "textures.pack"))[RAW][4] != rows_of(src)[RAW][4]


def test_a_changed_base_is_refused(d):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, rep = dirs()
        data = bytearray(read(src))
        data[-1] ^= 0xFF  # inside the last entry's payload; the index is the same
        with open(src, "wb") as f:
            f.write(data)
        with pytest.raises(CliError, match="changed since"):
            textures.run(repack_args(out))
        assert not os.path.exists(os.path.join(rep, "textures.pack"))


def test_another_pack_as_base_is_refused(d):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        other = os.path.join(d, "other.pack")
        pack.write(other, [entry(RAW, 16, 8, 1, kind=pack.KIND_ART)], 2)
        with pytest.raises(CliError, match="not the pack"):
            textures.run(repack_args(dirs()[0], base=other))


def test_a_moved_base_is_found_with_base(d):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        moved = os.path.join(d, "moved.pack")
        os.replace(src, moved)
        out, rep = dirs()
        with pytest.raises(CliError, match="--base"):
            textures.run(repack_args(out))
        textures.run(repack_args(out, base=moved))
        assert read(os.path.join(rep, "textures.pack")) == read(moved)


def test_repack_never_writes_over_its_base(d):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        with pytest.raises(CliError, match="write over"):
            textures.run(repack_args(dirs()[0], out=os.path.dirname(src)))


def test_repack_of_an_export_folder_points_to_import(d):
    with fake_tree(d):
        out = os.path.join(d, "export")
        os.makedirs(out)
        with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as f:
            f.write('{"schema": 1, "textures": {}}')
        with pytest.raises(CliError, match="enhance hud --import"):
            textures.run(repack_args(out))


def test_the_record_beside_the_repack_names_the_edits(d):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, rep = dirs()
        png.write(os.path.join(out, RAW + ".png"), 32, 16, gradient(32, 16))
        textures.run(repack_args(out))
        text = open(os.path.join(rep, "textures-pack.toml"), encoding="utf-8").read()
        sha = hashlib.sha256(read(os.path.join(rep, "textures.pack"))).hexdigest()
        assert 'pack_sha256 = "%s"' % sha in text and 'edited = ["%s"]' % RAW in text
        assert d not in text  # no path


# ---- review fixes ---------------------------------------------------------------


def test_another_packs_unpack_into_the_folder_writes_nothing(d):
    """Pack B's unpack into pack A's folder: refused before any PNG, so a PNG
    A's owner deleted never comes back as B's texture (an edit at A's repack)."""
    with fake_tree(d):
        a = a_pack(d)
        textures.run(unpack_args(a))
        out, _ = dirs()
        os.remove(os.path.join(out, RAW + ".png"))
        before = {f: read(os.path.join(out, f)) for f in os.listdir(out)}
        b = os.path.join(d, "b.pack")
        data = bytearray(read(a))
        data[-1] ^= 0xFF  # the same rows, one payload differs
        with open(b, "wb") as f:
            f.write(data)
        other = os.path.join(d, "c.pack")
        pack.write(other, [entry(RAW, 16, 8, 1, kind=pack.KIND_ART)], 2)
        for p in (b, other):
            with pytest.raises(CliError, match="another pack"):
                textures.run(unpack_args(p))
            assert {f: read(os.path.join(out, f)) for f in os.listdir(out)} == before


def test_repack_streams_edits_to_the_spill(d, monkeypatch):
    """Each edit goes to the spill as its result comes, not after all of them:
    a pack of large edits would otherwise sit whole in memory."""
    with fake_tree(d):
        textures.run(unpack_args(a_pack(d)))
        out, _ = dirs()
        for h in (RAW, WORLD, BLEND):
            w, ht = png.size(os.path.join(out, h + ".png"))
            png.write(
                os.path.join(out, h + ".png"), w * 2, ht * 2, gradient(w * 2, ht * 2, seed=40)
            )
        given, seen = [0], []
        real = imported._results

        def counted(fn, tasks, jobs):
            for r in real(fn, tasks, jobs):
                given[0] += 1
                yield r

        real_add = pack.Spill.add

        def add(self, e, texels):
            seen.append(given[0])
            return real_add(self, e, texels)

        monkeypatch.setattr(imported, "_results", counted)
        monkeypatch.setattr(pack.Spill, "add", add)
        textures.run(repack_args(out))
        assert seen == [1, 2, 5]  # RAW, WORLD, BLEND in hash order, as each came


def test_results_keep_order_with_a_window():
    got = list(imported._results(abs, [-i for i in range(40)], 3))
    assert got == list(range(40))


def test_a_colour_defined_edit_keeps_its_colour_under_alpha_0(d):
    """As build: a colour under alpha 0 that is an image (Burnout 3's grass
    verge) is kept by the BC3 encoder, never blacked or flattened."""
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, rep = dirs()
        # A clear column per block whose colour is an image, over grey: the
        # encoder that ignores clear texels fits the grey and loses it.
        rgba = bytearray()
        for y in range(32):
            for x in range(32):
                clear = x % 4 == 0
                rgba += bytes((x * 8, 255 - x * 8, y * 8, 0) if clear else (128, 128, 128, 255))
        rgba = bytes(rgba)
        png.write(os.path.join(out, BC3W + ".png"), 32, 32, rgba)
        textures.run(repack_args(out))
        payload = rows_of(os.path.join(rep, "textures.pack"))[BC3W][4]
        got = dds.decode_level(b"DXT5", 32, 32, payload[: bc3.size(32, 32)])
        diff = [
            abs(got[i + c] - rgba[i + c])
            for i in range(0, len(rgba), 4)
            if rgba[i + 3] == 0
            for c in range(3)
        ]
        assert sum(diff) / len(diff) < 12  # 64 with the clear texels ignored
        assert payload[: bc3.size(32, 32)] == bc3.encode(32, 32, rgba, keep_colour=True)


def test_pngs_of_carried_entries_are_named(d, capsys):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src, only=[RAW]))
        out, rep = dirs()
        png.write(os.path.join(out, PLANE + ".png"), 8, 8, gradient(8, 8))
        png.write(os.path.join(out, WORLD + ".png"), 16, 16, gradient(16, 16, seed=30))
        textures.run(repack_args(out))
        said = capsys.readouterr().out
        assert "2 PNG files are of entries the pack keeps as they are" in said
        assert PLANE + ".png" in said and WORLD + ".png" in said
        assert read(os.path.join(rep, "textures.pack")) == read(src)


def test_the_disk_need_counts_larger_edits(d, monkeypatch):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, _ = dirs()
        png.write(os.path.join(out, WORLD + ".png"), 64, 64, gradient(64, 64))
        needs = []
        monkeypatch.setattr(resources, "check_disk", lambda n, ignore=False: needs.extend(n))
        textures.run(repack_args(out))
        assert needs[0].n == 2 * (os.path.getsize(src) + 64 * 64 * 16 // 3)


# ---- repack --edits: an edit pack over the base -----------------------------------


def test_repack_edits_writes_only_the_edited_entries(d, capsys):
    with fake_tree(d):
        src = a_pack(d)
        textures.run(unpack_args(src))
        out, rep = dirs()
        png.write(os.path.join(out, WORLD + ".png"), 32, 32, gradient(32, 32, seed=9))
        png.write(os.path.join(out, BC1W + ".png"), 16, 16, gradient(16, 16, alpha=100, seed=7))
        assert textures.run(repack_args(out, edits=True)) == 0
        edits = os.path.join(rep, "textures.edits.pack")
        said = capsys.readouterr().out
        assert "an edit pack of 2 entries over textures.pack" in said
        assert 'textures.edits = "%s"' % edits in said
        got = rows_of(edits)
        assert set(got) == {WORLD, BC1W}
        # The same entries a full repack writes, header scales and version kept.
        assert textures.run(repack_args(out, out=os.path.join(d, "full"))) == 0
        full = rows_of(os.path.join(d, "full", "textures.pack"))
        for h in got:
            assert got[h] == full[h]
        assert pack.read_index(edits)[:3] == pack.read_index(src)[:3]
        assert not os.path.exists(os.path.join(rep, "textures.pack"))
        with open(os.path.join(rep, "textures-edits.toml"), encoding="utf-8") as f:
            record = f.read()
        assert "edits = true" in record and 'base = "textures.pack"' in record
        assert 'edited = ["%s", "%s"]' % (WORLD, BC1W) in record
        assert unpack._head_sha256(src) in record


def test_repack_edits_with_nothing_edited_writes_nothing(d, capsys):
    with fake_tree(d):
        textures.run(unpack_args(a_pack(d)))
        out, rep = dirs()
        assert textures.run(repack_args(out, edits=True)) == 0
        assert "no edit pack written" in capsys.readouterr().out
        assert not os.path.exists(os.path.join(rep, "textures.edits.pack"))
        assert not [f for f in os.listdir(rep) if f.endswith(".tmp")]


def test_repack_edits_of_a_hud_pack_names_its_files(d):
    with fake_tree(d):
        entries = [
            entry(RAW, 16, 8, 1, kind=pack.KIND_ART),
            entry(FONT, 16, 16, 1, "bc3", kind=pack.KIND_TEXT),
        ]
        src = os.path.join(d, "hud.pack")
        pack.write(src, entries, 2)
        textures.run(unpack_args(src))
        out, rep = dirs()
        png.write(os.path.join(out, RAW + ".png"), 32, 16, gradient(32, 16, seed=3))
        assert textures.run(repack_args(out, edits=True)) == 0
        assert set(rows_of(os.path.join(rep, "hud.edits.pack"))) == {RAW}
        assert os.path.exists(os.path.join(rep, "hud-edits.toml"))


def test_edit_records_are_refused_for_publishing():
    from xboxrecomp_cli import layout

    assert "textures-edits.toml" in layout.REFUSED_NAMES
    assert "hud-edits.toml" in layout.REFUSED_NAMES
    assert unpack.edits_name("textures.pack") == "textures.edits.pack"
    assert unpack.edits_name("hud.pack") == "hud.edits.pack"
