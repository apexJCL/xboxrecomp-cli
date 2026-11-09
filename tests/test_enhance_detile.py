"""detile: the hex-tile mark on world tiles, its guard and pack version 4."""

import pytest

from xboxrecomp_cli.enhance import build, classes, detile, pack, textures_cfg
from xboxrecomp_cli.enhance.upscalers import get


def _img(w, h, f):
    out = bytearray()
    for y in range(h):
        for x in range(w):
            out += bytes((*f(x, y), 255))
    return bytes(out)


def _sand(x, y):
    # Grain noise of one scale everywhere: no row stands out.
    v = 150 + ((x * 73 + y * 151 + (x * y) * 29) % 41) - 20
    return (v, v - 20, v - 50)


def _bricks(x, y):
    # 16x8 bricks, offset every course, one-texel mortar lines.
    off = 8 if (y // 8) % 2 else 0
    if y % 8 == 0 or (x + off) % 16 == 0:
        return (200, 200, 190)
    v = 120 + ((x * 7 + y * 13) % 9) - 4
    return (v, v // 2, v // 3)


def _planks(x, y):
    # Boards 8 texels wide down the tile, a dark joint between them.
    if x % 8 == 0:
        return (40, 25, 10)
    v = 140 + ((y * 5 + x) % 7) - 3
    return (v, v * 3 // 4, v // 2)


def _entry(**kw):
    e = {
        "hash": "709BFE2A90779575",
        "class": "world",
        "width": 32,
        "height": 32,
        "facts": [],
        "wrap_u": "wrap",
        "wrap_v": "wrap",
        # A traced tile: the mark needs one.
        "uv_span_u": 4.0,
        "uv_span_v": 4.0,
        "uv_span_u_max": 6.0,
        "uv_span_v_max": 6.0,
    }
    e.update(kw)
    return e


def test_the_guard_takes_noise_and_refuses_lines():
    w = h = 32
    assert not detile.lines(w, h, _img(w, h, _sand))
    assert not detile.lines(w, h, _img(w, h, lambda x, y: (90, 120, 30)))
    assert detile.lines(w, h, _img(w, h, _bricks))
    across, down = detile.line_ratios(w, h, _img(w, h, _planks))
    # A joint down the tile shows in the columns, not the rows.
    assert down > detile.LINE_RATIO > across


def test_decide_says_why_it_refuses():
    w = h = 32
    sand = _img(w, h, _sand)
    e = _entry()
    assert detile.decide("none", "world", "wrap", "wrap", e, w, h, sand) == (False, None)
    assert detile.decide("hex", "world", "wrap", "wrap", e, w, h, sand) == (True, None)
    for args in (
        ("hex", "ui", "wrap", "wrap", e, w, h, sand),
        ("hex", "world", "wrap", "clamp", e, w, h, sand),
        ("hex", "world", "wrap", "wrap", e, w, h, _img(w, h, _bricks)),
        ("hex", "world", "wrap", "wrap", e, 4, 4, sand[: 4 * 4 * 4]),
    ):
        mark, why = detile.decide(*args)
        assert not mark and why.startswith("detile: ")


def test_decide_needs_a_traced_tile():
    w = h = 32
    sand = _img(w, h, _sand)
    assert detile.decide("hex", "world", "wrap", "wrap", _entry(), w, h, sand)[0]
    # Drawn once on v: a strip, nothing to hide there.
    once = _entry(uv_span_v=1.0, uv_span_v_max=1.0)
    mark, why = detile.decide("hex", "world", "wrap", "wrap", once, w, h, sand)
    assert not mark and "strip-u" in why
    # No spans: not taken on the row's word.
    bare = {k: v for k, v in _entry().items() if not k.startswith("uv_span")}
    mark, why = detile.decide("hex", "world", "wrap", "wrap", bare, w, h, sand)
    assert not mark and "untraced" in why


def test_decide_refuses_alpha():
    w = h = 32
    sand = bytearray(_img(w, h, _sand))
    assert detile.opaque(bytes(sand))
    # One cutout texel: an alpha test's edge would move with the copies.
    sand[3] = 0
    mark, why = detile.decide("hex", "world", "wrap", "wrap", _entry(), w, h, bytes(sand))
    assert not mark and "opaque" in why
    # A soft blend layer too.
    soft = bytes(b if i % 4 != 3 else 200 for i, b in enumerate(_img(w, h, _sand)))
    assert not detile.decide("hex", "world", "wrap", "wrap", _entry(), w, h, soft)[0]


def test_detile_row_key_is_checked():
    textures_cfg._check_row("rule", {"detile": "hex"})
    textures_cfg._check_row("rule", {"detile": "none"})
    for v in ("stochastic", True, 1):
        with pytest.raises(textures_cfg.ConfigError):
            textures_cfg._check_row("rule", {"detile": v})


def test_make_job_marks_only_what_a_rule_asks_and_keeps_the_texels():
    w = h = 32
    src = _img(w, h, _sand)
    e = _entry()
    up = get("lanczos")
    job = build.make_job(up, w, h, src, classes.treatment(e, {"render_scale": 2}), e)
    assert (job.detile, job.detile_note) == (False, None)
    config = {"render_scale": 2, "rule": {"hash:709BFE2A90779575": {"detile": "hex"}}}
    job = build.make_job(up, w, h, src, classes.treatment(e, config), e)
    assert job.detile and job.rgba == src
    bricks = _img(w, h, _bricks)
    job = build.make_job(up, w, h, bricks, classes.treatment(e, config), e)
    assert not job.detile and "lines" in job.detile_note


def test_a_worker_hands_the_mark_back():
    w = h = 32
    e = dict(_entry(), levels=1)
    t = dict(
        classes.treatment(e, {"render_scale": 2}),
        detile="hex",
        mips="none",
        encode="raw",
        upscaler="lanczos",
    )
    r = build._work((e, t, ("bgra", w, h, pack.rgba_to_argb(_img(w, h, _sand))), "lanczos", {}))
    assert r[10] == (True, None)


def _world(h, detile_=False, kind=pack.KIND_WORLD):
    return pack.PackEntry(h, 4, 4, bytes(64), name="e%d" % h, kind=kind, detile=detile_)


def test_pack_v4_round_trip(tmp_path):
    path = str(tmp_path / "t.pack")
    pack.write(path, [_world(1, True), _world(2)], 2, version=pack.VERSION_DETILE)
    version, _, _, _, rows = pack.read_index(path)
    assert version == 4
    assert [r[4] for r in rows] == [pack.KIND_WORLD | pack.FLAG_DETILE_HEX, pack.KIND_WORLD]
    assert pack.read_header(path)[0] == 2


def test_pack_refuses_a_mark_it_cannot_carry(tmp_path):
    path = str(tmp_path / "t.pack")
    with pytest.raises(ValueError, match="version 4"):
        pack.write(path, [_world(1, True)], 2, version=pack.VERSION_CHAINS)
    with pytest.raises(ValueError, match="non-world"):
        pack.write(path, [_world(1, True, pack.KIND_ART)], 2, version=pack.VERSION_DETILE)


def test_read_index_refuses_the_mark_on_v3_and_on_art(tmp_path):
    path = str(tmp_path / "t.pack")
    pack.write(path, [_world(1)], 2, version=pack.VERSION_CHAINS)
    raw = bytearray(open(path, "rb").read())
    flags_at = pack.HEADER.size + 20
    raw[flags_at] |= pack.FLAG_DETILE_HEX
    open(path, "wb").write(raw)
    with pytest.raises(ValueError, match="flags"):
        pack.read_index(path)
    # The same mark on art, in a v4 file.
    raw[4] = 4
    raw[flags_at] = pack.FLAG_DETILE_HEX | pack.KIND_ART
    open(path, "wb").write(raw)
    with pytest.raises(ValueError, match="non-world"):
        pack.read_index(path)


def test_manifest_names_the_mark():
    text = pack.manifest_text([_world(1, True), _world(2)], 2, "k", "t", "0" * 64)
    assert text.count('detile = "hex"') == 1


def test_pack_v6_blend_mark_round_trip_and_refusals(tmp_path):
    path = str(tmp_path / "t.pack")
    font = pack.PackEntry(1, 4, 4, bytes(64), name="f", kind=pack.KIND_FONT, blend=True)
    pack.write(path, [font, _world(2)], 2, version=pack.VERSION_BLEND)
    version, _, _, _, rows = pack.read_index(path)
    assert version == 6
    assert [r[4] for r in rows] == [pack.KIND_FONT | pack.FLAG_MIP_BLEND, pack.KIND_WORLD]
    assert "mip_blend = true" in pack.manifest_text([font], 2, "k", "t", "0" * 64)
    with pytest.raises(ValueError, match="version 6"):
        pack.write(path, [font], 2, version=pack.VERSION_RECOLOUR)
    # The mark in a v5 file is a flag that version does not know.
    pack.write(path, [_world(1)], 2, version=pack.VERSION_RECOLOUR)
    raw = bytearray(open(path, "rb").read())
    raw[pack.HEADER.size + 21] |= pack.FLAG_MIP_BLEND >> 8
    open(path, "wb").write(raw)
    with pytest.raises(ValueError, match="flags"):
        pack.read_index(path)


def test_guest_mips_bytes_and_row_key():
    e = {"width": 8, "height": 8, "levels": 1}
    assert classes.pack_bytes(e, 4, "raw", "guest") == (32 * 32 + 16 * 16 + 8 * 8) * 4
    assert classes.pack_bytes(e, 2, "raw", "guest") == (16 * 16 + 8 * 8) * 4
    textures_cfg._check_row("class", {"mips": "guest"})
    with pytest.raises(textures_cfg.ConfigError):
        textures_cfg._check_row("class", {"mips": "half"})


def test_guest_chain_follows_the_runtime_scale():
    # An exact multiple up to 15 is the runtime's scale; past it, or off a
    # multiple, the runtime samples at scale 1, so no chain is built or sized.
    assert classes.pack_scale(32, 8) == 4
    assert classes.pack_scale(30, 8) == 1
    assert classes.pack_scale(16 * 8, 8) == 1
    assert classes.pack_scale(32, 0) == 1
    e = {"width": 8, "height": 8, "levels": 1}
    assert classes.pack_bytes(e, 16, "raw", "guest") == 128 * 128 * 4
