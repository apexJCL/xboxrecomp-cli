"""Neighbour aprons (seams.py): a picture cut into tiles the game draws edge to
edge, padded with the next tile's texels, on synthetic texels."""

import os

import pytest

from xboxrecomp_cli.enhance import build, edges, pack, scaler, seams, textures_cfg
from xboxrecomp_cli.enhance.upscalers import Upscaler, get


def picture(w, h):
    """A busy opaque picture: every column and row differs from the next."""
    out = bytearray()
    for y in range(h):
        for x in range(w):
            out += bytes(((x * 37 + y * 11) % 200 + 20, (x * 5 + y * 23) % 180 + 40, 90, 255))
    return bytes(out)


def smooth(w, h, shift=0):
    """A picture with no repeat in it: each line continues the last by a few
    levels, so only the true neighbour continues an edge."""
    out = bytearray()
    for y in range(h):
        for x in range(w):
            out += bytes((20 + 5 * x, 20 + 5 * y, (20 + (x * y) // 6 + shift) % 256, 255))
    return bytes(out)


def cut(w, h, rgba, x0, cw):
    return (cw, h, edges.crop(w, h, rgba, x0, 0, cw, h))


def two_tiles(w=32, h=16):
    """The picture's left and right halves; the right one's far column black,
    as BLiNX 2's loading-screen tile whose wrap pad drew the line."""
    whole = picture(w, h)
    left = cut(w, h, whole, 0, w // 2)
    rw, rh, rgba = cut(w, h, whole, w // 2, w // 2)
    rgba = bytearray(rgba)
    for y in range(rh):
        o = (y * rw + rw - 1) * 4
        rgba[o : o + 4] = b"\x00\x00\x00\xff"
    return whole, left, (rw, rh, bytes(rgba))


def entry(h, name, **kw):
    return dict({"hash": h, "class": "world", "origins": [{"source": "media", "name": name}]}, **kw)


def test_a_family_is_the_name_but_its_last_part():
    a = seams.family(entry("A", "dds/h_b2_gasyan_y03.dds"))
    assert a == seams.family(entry("B", "dds/h_b2_gasyan_p00.dds")) == "media:dds/h_b2_gasyan"
    # A name with no part to drop is a picture of its own, not the directory's.
    assert seams.family(entry("C", "dds/title.dds")) is None
    assert seams.family({"hash": "D"}) is None
    assert seams.family(entry("E", "lng/x.ipk/media/a_1.dds")) != a
    # The tail is the name's: a source's own separator (load_a.xpr) is no tile's
    # place, so names without one never pool across sources.
    xpr = {"hash": "F", "origins": [{"source": "media/load_a.xpr", "name": "abc"}]}
    assert seams.family(xpr) is None
    xpr["origins"][0]["name"] = "abc_1"
    assert seams.family(xpr) == "media/load_a.xpr:abc"


def test_the_joint_pairs_the_tiles_and_nothing_else():
    _, left, right = two_tiles()
    tiles = {"L": left, "R": right}
    assert seams.neighbour(tiles, "R", "left") == "L"
    assert seams.neighbour(tiles, "L", "right") == "R"
    # The black column continues nothing; the top and bottom wrap to themselves.
    assert seams.neighbour(tiles, "R", "right") is None
    assert seams.neighbour(tiles, "L", "top") is None
    got = seams.aprons(tiles)
    assert set(got) == {"L", "R"} and set(got["R"]) == {"left"}
    assert got["R"]["left"] == seams.strip(left, "right")


def test_a_plain_a_repeating_or_an_ambiguous_edge_keeps_its_pad():
    w, h = 16, 16
    plain = (w, h, bytes((40, 50, 60, 255)) * (w * h))
    assert seams.neighbour({"A": plain, "B": plain}, "A", "left") is None
    # A texture that repeats continues its own far edge best: no neighbour.
    rep = (w, h, picture(w, h))
    other = cut(32, h, picture(32, h), 1, w)
    assert seams.neighbour({"A": rep, "B": other}, "A", "left") is None
    # Two textures that continue the edge as well as each other: no pick.
    _, left, right = two_tiles()
    assert seams.neighbour({"L": left, "L2": left, "R": right}, "R", "left") is None


def test_an_edge_two_tiles_pick_is_no_joint():
    # Frames of an animation share a border: each continues the same frame's
    # edge, and none is drawn beside it.
    _, left, right = two_tiles()
    tiles = {"L": left, "R": right, "S": right}
    assert seams.neighbour(tiles, "R", "left") == seams.neighbour(tiles, "S", "left") == "L"
    assert seams.aprons(tiles) == {}


def test_the_apron_makes_the_joint_the_whole_pictures():
    whole, left, right = two_tiles()
    up = get("lanczos")
    t = {"scale": 2, "alpha": "native", "edges": "wrap"}
    w, h = left[0] + right[0], left[1]

    def upscaled(tile, aprons=None):
        job = build.make_job(up, *tile, dict(t, aprons=aprons) if aprons else t, {})
        return job.finish(up.upscale(job.images(), job.native, {}))

    _, _, ref = upscaled((w, h, whole))
    aprons = seams.aprons({"L": left, "R": right})
    rw, _, alone = upscaled(right)
    _, _, fixed = upscaled(right, aprons["R"])

    def off(img, iw, x):
        """Mean change from the whole picture's upscale, every row (the end
        rows meet the corners), at column x past the joint."""
        rows = range(2 * h)
        refx = 2 * left[0] + x
        n = sum(
            abs(img[(y * iw + x) * 4 + c] - ref[(y * 2 * w + refx) * 4 + c])
            for y in rows
            for c in range(3)
        )
        return n / len(rows)

    # The far black column sits beside the joint under wrap; under the apron
    # the joint's texels are the whole picture's.
    assert max(off(alone, rw, x) for x in range(3)) > 4
    assert [off(fixed, rw, x) for x in range(6)] == [0.0] * 6


def test_the_apron_runs_on_into_the_corners():
    w, h, n = 4, 3, 2
    rgba = bytes(range(w * h * 4))
    strip = bytes(b for y in range(h) for _ in range(n) for b in (y, 7, 7, 255))
    pw, ph, plain = edges.pad(w, h, rgba, "wrap", "wrap", n)
    _, _, got = edges.pad(w, h, rgba, "wrap", "wrap", n, {"left": strip})
    for y in range(ph):
        for x in range(pw):
            o = (y * pw + x) * 4
            # The left columns, corners too: the strip's rows, wrapped down
            # as the tile's own rows are; the rest the mode's.
            want = bytes(((y - n) % h, 7, 7, 255)) if x < n else plain[o : o + 4]
            assert got[o : o + 4] == want
    # A corner between two aprons: the tile across both, when given.
    top = bytes((9, 9, 9, 255)) * (w * n)
    cell = bytes((5, 5, 5, 255)) * (n * n)
    _, _, got = edges.pad(
        w, h, rgba, "wrap", "wrap", n, {"left": strip, "top": top, "left-top": cell}
    )
    for y in range(n):
        assert got[y * pw * 4 : (y * pw + n) * 4] == bytes((5, 5, 5, 255)) * n
        assert got[(y * pw + n) * 4 : (y + 1) * pw * 4] == bytes((9, 9, 9, 255)) * (pw - n)


def test_a_grid_of_tiles_is_the_whole_pictures_corners_and_all():
    w, h = 32, 32
    whole = smooth(w, h)
    q = {
        (i, j): (16, 16, edges.crop(w, h, whole, 16 * i, 16 * j, 16, 16))
        for i in range(2)
        for j in range(2)
    }
    got = seams.aprons(q)
    assert set(got[1, 1]) == {"left", "top", "left-top"}
    assert got[1, 1]["left-top"] == seams.corner(q[0, 0], "right", "bottom")
    up = get("lanczos")
    t = {"scale": 2, "alpha": "native", "edges": "wrap"}

    def upscaled(tile, aprons=None):
        job = build.make_job(up, *tile, dict(t, aprons=aprons) if aprons else t, {})
        return job.finish(up.upscale(job.images(), job.native, {}))

    _, _, ref = upscaled((w, h, whole))
    _, _, fixed = upscaled(q[1, 1], got[1, 1])
    # The joint's rows and columns, nearest the corner: the whole picture's.
    for y in range(6):
        for x in range(6):
            o, r = (y * 32 + x) * 4, ((32 + y) * 64 + 32 + x) * 4
            assert fixed[o : o + 3] == ref[r : r + 3]


def test_a_one_sided_match_is_no_joint():
    # X's left edge continues L's right exactly, so L picks X; R's left still
    # continues L's right best, but L does not pick R: R is laid over, not
    # beside (BLiNX 2's save frame under its highlight).
    w, h = 16, 16
    whole = smooth(2 * w, h)
    left, right = cut(2 * w, h, whole, 0, w), cut(2 * w, h, whole, w, w)
    rgba = left[2]
    x = bytearray(smooth(w, h, shift=120))
    for y in range(h):
        x[y * w * 4 : y * w * 4 + 4] = rgba[(y * w + w - 1) * 4 : (y * w + w) * 4]
    tiles = {"L": left, "R": right, "X": (w, h, bytes(x))}
    assert seams.neighbour(tiles, "R", "left") == "L"
    assert seams.neighbour(tiles, "L", "right") == "X"
    assert "R" not in seams.aprons(tiles)
    # Nor one whose best match is a plain edge: a flat line under a busy one.
    n = 16

    def tile(col):
        return (n, n, b"".join(bytes(col(x, y)) for y in range(n) for x in range(n)))

    over = tile(lambda x, y: (60, 100 + 8 * (y % 2) if x < n - 1 else 0, 60, 255))
    flat = tile(lambda x, y: (60, 104 if x == n - 1 else 200, 60, 255))
    near = {"O": over, "F": flat}
    assert seams.neighbour(near, "O", "left") == "F"
    assert seams.busy(seams.line(flat, "right")) < seams.BUSY
    assert seams.aprons(near) == {}


def test_a_busy_edge_that_repeats_still_meets_its_neighbour():
    # The loading screen's y01 continues its own left edge as well as y03's
    # (1.32 against 1.37), so it picks nothing; y03's left still takes y01.
    w, h = 16, 16
    whole = smooth(2 * w, h)
    left, right = cut(2 * w, h, whole, 0, w), cut(2 * w, h, whole, w, w)
    lw, lh, rgba = left
    rep = bytearray(rgba)
    for y in range(lh):
        # Its left column is what its right continues into, as a repeat's.
        rep[y * lw * 4 : y * lw * 4 + 4] = right[2][y * lw * 4 : y * lw * 4 + 4]
    tiles = {"L": (lw, lh, bytes(rep)), "R": right}
    assert seams.neighbour(tiles, "L", "right") is None
    assert seams.neighbour(tiles, "R", "left") == "L"
    assert set(seams.aprons(tiles)["R"]) == {"left"}


def test_a_clear_edge_pairs_with_nothing():
    # DXT leaves noise under alpha 0; nothing draws it, so the edge is plain.
    _, left, right = two_tiles()

    def clear(tile):
        tw, th, rgba = tile
        return (tw, th, bytes(b if i % 4 != 3 else 0 for i, b in enumerate(rgba)))

    tiles = {"L": clear(left), "R": clear(right)}
    assert seams.busy(seams.line(tiles["R"], "left")) == 0
    assert seams.aprons(tiles) == {}


def test_a_crowded_name_is_named_and_gets_none():
    t = {"edges": "auto", "upscaler": "lanczos", "skip": "", "mips": "full"}
    many = {
        "%d" % i: (entry("%d" % i, "dds/big_%d.dds" % i, drawn_2d=True), t)
        for i in range(seams.FAMILY_MAX + 1)
    }
    assert seams.families(many) == {}
    assert seams.crowded(many) == {"media:dds/big": seams.FAMILY_MAX + 1}


def test_who_may_take_an_apron():
    t = {"edges": "auto", "upscaler": "lanczos", "skip": ""}
    e = entry("A", "dds/pic_y00.dds", drawn_2d=True)
    assert seams.candidate(e, t)
    # No dump saw it: only when a rule asks; a 3D draw never.
    assert not seams.candidate(dict(e, drawn_2d=None), t)
    assert seams.candidate(dict(e, drawn_2d=None), dict(t, seams=True))
    assert not seams.candidate(dict(e, drawn_2d=False), t)
    assert not seams.candidate(dict(e, drawn_2d=False), dict(t, seams=True))
    assert not seams.candidate(e, dict(t, edges="wrap"))
    assert not seams.candidate(e, dict(t, edges="cells"))
    assert not seams.candidate(e, dict(t, upscaler="atlas"))
    assert not seams.candidate(e, dict(t, seams=False))
    assert not seams.candidate(e, dict(t, skip="rule x"))
    assert not seams.candidate(dict(e, recolour=True), t)
    # A guest-sized chain (text) keeps it: an apron would cap it.
    assert not seams.candidate(e, dict(t, mips="guest"))


def test_a_tile_with_an_apron_keeps_the_guests_levels():
    assert seams.mips("full") == "keep"
    assert seams.mips("none") == "none" and seams.mips("keep") == "keep"


def test_seams_is_a_row_key():
    textures_cfg.validate({"rule": {"*pic*": {"seams": False}}}, "t")
    with pytest.raises(textures_cfg.ConfigError, match="seams"):
        textures_cfg.validate({"rule": {"*pic*": {"seams": 1}}}, "t")


class Batcher(Upscaler):
    """A batch backend (the esrgen path): the parent finishes its entries
    from the hash, not from the task that carried the apron."""

    name = "batcher"
    kind = "command"
    alpha = "rgb"
    scales = (2,)
    batch = 2

    def upscale(self, images, scale, params=None):
        return [
            (w * scale, h * scale, scaler.scale_nearest(w, h, px, scale)) for w, h, px in images
        ]


@pytest.mark.parametrize("upscaler", ["lanczos", "batcher"])
def test_a_build_pads_the_joint_and_keeps_the_input_key(tmp_path, monkeypatch, upscaler):
    _, left, right = two_tiles()
    t = {"scale": 2, "upscaler": upscaler, "alpha": "native", "edges": "auto"}
    t.update(mips="full", encode="raw", skip="", rules=[])
    picked = [
        (
            entry("%016X" % i, "dds/pic_%s.dds" % n, levels=1, width=16, height=16, drawn_2d=True),
            dict(t),
        )
        for i, n in ((1, "a"), (2, "b"), (3, "c"))
    ]
    # c: a plain tile of another picture's name: no apron, the class's chain.
    plain = (16, 16, bytes((40, 50, 60, 255)) * 256)
    picked[2][0]["origins"][0]["name"] = "dds/other_c.dds"
    src = dict(zip(("%016X" % 1, "%016X" % 2, "%016X" % 3), (left, right, plain)))

    def sources(by_hash, feeders, dumps):
        for h in sorted(by_hash):
            w, ht, rgba = src[h]
            yield (*by_hash[h], ("bgra", w, ht, pack.rgba_to_argb(rgba)))

    monkeypatch.setattr(build, "sources_of", sources)
    key = build.input_key(picked, [], {}, None, {"hud": {}})
    spill = pack.Spill(os.path.join(tmp_path, "p.tmp"))
    b = build.Build(picked, {}, {}, [], [], spill, 1, ups={"batcher": Batcher()})
    seen = []
    real = build.make_job
    monkeypatch.setattr(build, "make_job", lambda *a: seen.append(a[4]) or real(*a))
    try:
        b.run()
    finally:
        spill.discard()
    assert sorted(tuple(x["aprons"]) for x in seen if "aprons" in x) == [("left",), ("right",)]
    # The tiles with an apron keep the guest's one level, on either path; the
    # other keeps the class's whole chain (32 texels: six levels).
    assert {"%016X" % e.hash: e.levels for e in b.entries} == {
        "%016X" % 1: 1,
        "%016X" % 2: 1,
        "%016X" % 3: 6,
    }
    # The aprons ride a copy: the picked treatment, the input key's, holds no texels.
    assert all("aprons" not in tt and tt["mips"] == "full" for _, tt in picked)
    assert build.input_key(picked, [], {}, None, {"hud": {}}) == key


def test_a_guest_sized_chain_keeps_its_levels_and_blend(tmp_path, monkeypatch):
    # Text's chain (mips = "guest") is blended as it shrinks: no apron caps it.
    _, left, right = two_tiles()
    t = {"scale": 2, "upscaler": "lanczos", "alpha": "native", "edges": "auto"}
    t.update(mips="guest", encode="raw", skip="", rules=[])
    picked = [
        (
            entry("%016X" % i, "dds/pic_%s.dds" % n, levels=2, width=16, height=16, drawn_2d=True),
            dict(t),
        )
        for i, n in ((1, "a"), (2, "b"))
    ]
    src = {"%016X" % 1: left, "%016X" % 2: right}

    def sources(by_hash, feeders, dumps):
        for h in sorted(by_hash):
            w, ht, rgba = src[h]
            yield (*by_hash[h], ("bgra", w, ht, pack.rgba_to_argb(rgba)))

    monkeypatch.setattr(build, "sources_of", sources)
    spill = pack.Spill(os.path.join(tmp_path, "p.tmp"))
    b = build.Build(picked, {}, {}, [], [], spill, 1)
    try:
        b.run()
    finally:
        spill.discard()
    assert b.treats == {}
    # The base, one level down to the guest's size, and the guest's second.
    assert [(e.levels, e.blend) for e in b.entries] == [(3, True), (3, True)]
