"""tone.flatten: the low-frequency tone of a wrapping tile divided out."""

import math

import pytest

from xboxrecomp_cli.enhance import build, classes, textures_cfg, tone
from xboxrecomp_cli.enhance.upscalers import BUILTINS, get


def _img(w, h, f):
    out = bytearray()
    for y in range(h):
        for x in range(w):
            out += bytes((*f(x, y), 200))
    return bytes(out)


def _blotch(x, y, w=32):
    # One smooth blotch per tile: light on the left, dark on the right.
    tone_ = 120 + 50 * math.cos(2 * math.pi * (x - 8) / w)
    d = 20 if (x + y) % 2 else -20  # one-texel detail
    v = round(tone_ + d)
    return (v, v, v)


def _half_means(w, h, rgba, c=0):
    left = [rgba[(y * w + x) * 4 + c] for y in range(h) for x in range(w // 2)]
    right = [rgba[(y * w + x) * 4 + c] for y in range(h) for x in range(w // 2, w)]
    return sum(left) / len(left), sum(right) / len(right)


def test_blur_wrap_is_periodic_and_keeps_the_mean():
    w, h = 16, 8
    vals = [float((x * 7 + y * 3) % 11) for y in range(h) for x in range(w)]
    out = tone.blur_wrap(w, h, vals, 3.0)
    assert sum(out) == pytest.approx(sum(vals))
    # A shifted image blurs to the shifted blur: no edge is special.
    shifted = [vals[y * w + (x + 5) % w] for y in range(h) for x in range(w)]
    out2 = tone.blur_wrap(w, h, shifted, 3.0)
    assert out2 == pytest.approx([out[y * w + (x + 5) % w] for y in range(h) for x in range(w)])


def test_flatten_evens_a_blotch_and_keeps_detail_and_alpha():
    w = h = 32
    src = _img(w, h, _blotch)
    out = tone.flatten(w, h, src, strength=1.0)
    a0, b0 = _half_means(w, h, src)
    a1, b1 = _half_means(w, h, out)
    assert abs(a1 - b1) < abs(a0 - b0) / 2
    assert out[3::4] == src[3::4]
    # The checker survives: neighbours still differ.
    assert abs(out[0] - out[4]) > 10


def test_flatten_leaves_a_flat_tile_alone():
    src = _img(8, 8, lambda x, y: (90, 120, 30))
    assert tone.flatten(8, 8, src) == src


def test_applies_only_to_a_tile_that_wraps_both_ways():
    assert tone.applies("flatten", "wrap", "wrap")
    assert not tone.applies("flatten", "wrap", "clamp")
    assert not tone.applies("none", "wrap", "wrap")


def _spread(w, h, rgba):
    a, b = _half_means(w, h, rgba)
    return abs(a - b)


def test_strength_takes_out_a_share_of_the_tone():
    w = h = 32
    src = _img(w, h, _blotch)
    spreads = [_spread(w, h, tone.flatten(w, h, src, strength=s)) for s in (0.35, 0.7, 1.0)]
    # Each step flattens more, and the default keeps some of the tone.
    assert _spread(w, h, src) > spreads[0] > spreads[1] > spreads[2]
    assert tone.flatten(w, h, src) == tone.flatten(w, h, src, strength=tone.STRENGTH)
    assert 0 < tone.STRENGTH < 1


def test_tone_row_key_is_checked():
    textures_cfg._check_row("rule", {"tone": "flatten"})
    with pytest.raises(textures_cfg.ConfigError):
        textures_cfg._check_row("rule", {"tone": "blur"})


@pytest.mark.parametrize("v", [0.7, 1, 1.0, 0.05])
def test_tone_strength_accepts_a_share(v):
    textures_cfg._check_row("rule", {"tone": "flatten", "tone_strength": v})


@pytest.mark.parametrize("v", [0, -0.5, 1.5, True, "0.7"])
def test_tone_strength_refuses_what_is_not_a_share(v):
    with pytest.raises(textures_cfg.ConfigError):
        textures_cfg._check_row("rule", {"tone_strength": v})


def _entry():
    return {
        "hash": "709BFE2A90779575",
        "class": "world",
        "width": 32,
        "height": 32,
        "facts": [],
        "wrap_u": "wrap",
        "wrap_v": "wrap",
    }


def test_build_job_flattens_only_what_a_rule_asks_at_its_strength():
    w = h = 32
    src = _img(w, h, _blotch)
    e = _entry()
    config = {"render_scale": 2, "rule": {"hash:709BFE2A90779575": {"tone": "flatten"}}}
    up = get("lanczos")
    # No rule: the job's texels are the source's, byte for byte.
    t = classes.treatment(e, {"render_scale": 2})
    assert "tone" not in t
    assert build.make_job(up, w, h, src, t, e).rgba == src
    t = classes.treatment(e, config)
    assert build.make_job(up, w, h, src, t, e).rgba == tone.flatten(w, h, src)
    config["rule"]["hash:709BFE2A90779575"]["tone_strength"] = 1.0
    t = classes.treatment(e, config)
    assert build.make_job(up, w, h, src, t, e).rgba == tone.flatten(w, h, src, strength=1.0)
    # A clamped texture is drawn once: nothing repeats, nothing to flatten.
    t = dict(t, edges="clamp")
    assert build.make_job(up, w, h, src, t, e).rgba == src


def _weighted_mean(rgba, c):
    a = rgba[3::4]
    return sum(v * x for v, x in zip(rgba[c::4], a)) / sum(a)


def _stain(x, y):
    # A dark stain in one corner of a mid-grey noisy tile.
    d = ((x * 37 + y * 11) % 13) - 6
    v = 140 + d - (70 if x < 10 and y < 10 else 0)
    return (v, v // 2, 255 - v)


def _two_tone(x, y):
    return (200, 200, 200) if x < 16 else (40, 40, 40)


@pytest.mark.parametrize("f", [_stain, _two_tone])
@pytest.mark.parametrize("s", [0.7, 1.0])
def test_flatten_keeps_the_mean_colour(f, s):
    w = h = 32
    src = _img(w, h, f)
    out = tone.flatten(w, h, src, strength=s)
    for c in range(3):
        assert _weighted_mean(out, c) == pytest.approx(_weighted_mean(src, c), abs=0.5)


def test_flatten_weighs_by_alpha():
    # A clear black half under an even grey one: the colour no one sees must
    # not darken the half that is drawn.
    w = h = 64
    src = bytearray()
    for _y in range(h):
        for x in range(w):
            src += bytes((0, 0, 0, 0)) if x < 32 else bytes((150, 150, 150, 255))
    src = bytes(src)
    out = tone.flatten(w, h, src, strength=1.0)
    drawn = [out[(y * w + x) * 4] for y in range(h) for x in range(32, w)]
    assert min(drawn) == max(drawn) == 150
    assert out[3::4] == src[3::4]
    # Nothing drawn at all: nothing to weigh, the tile is left alone.
    clear = bytes((9, 9, 9, 0)) * 16
    assert tone.flatten(4, 4, clear) == clear


def test_flatten_weighs_half_alpha_like_opaque_tone():
    # Half alpha everywhere weighs evenly: the same flatten as alpha 255.
    w = h = 32
    src = _img(w, h, _blotch)
    half = bytearray(src)
    half[3::4] = bytes([128]) * (w * h)
    a = tone.flatten(w, h, src, strength=1.0)
    b = tone.flatten(w, h, bytes(half), strength=1.0)
    assert [x for i, x in enumerate(a) if i % 4 != 3] == pytest.approx(
        [x for i, x in enumerate(b) if i % 4 != 3], abs=1
    )


def test_a_tone_rule_changes_the_input_key():
    e = _entry()
    base = {"render_scale": 2}
    t0 = classes.treatment(e, base)
    flat = {"render_scale": 2, "rule": {"hash:709BFE2A90779575": {"tone": "flatten"}}}
    t1 = classes.treatment(e, flat)
    flat["rule"]["hash:709BFE2A90779575"]["tone_strength"] = 1.0
    t2 = classes.treatment(e, flat)
    keys = [build.input_key([(e, t)], [], {}, None, {})["entries"] for t in (t0, t1, t2)]
    assert len(set(keys)) == 3


def test_listing_shows_a_tone_rule_only_when_one_applies():
    e = dict(_entry(), path="x.dds", origins=[{"name": "rock"}])
    rule = {"tone": "flatten", "tone_strength": 0.5}
    config = {"render_scale": 2, "rule": {"hash:709BFE2A90779575": rule}}
    (row,) = build.listing([e], "world", config, classes.game_config({}))
    assert " tone=flatten:0.5 " in row
    (row,) = build.listing([e], "world", {"render_scale": 2}, classes.game_config({}))
    assert "tone=" not in row


def test_a_flattened_prep_task_pickles_whole():
    import pickle

    from xboxrecomp_cli.enhance import pack

    w = h = 32
    src = _img(w, h, _blotch)
    e = _entry()
    config = {"render_scale": 2, "rule": {"hash:709BFE2A90779575": {"tone": "flatten"}}}
    t = classes.treatment(e, config)
    task = (e, t, ("bgra", w, h, pack.rgba_to_argb(src)), get("lanczos"))
    got = pickle.loads(pickle.dumps(build._prep_task(task)))
    name, job, images, _ = got
    assert name == e["hash"]
    assert job.rgba == tone.flatten(w, h, src)
    assert images == job.images()


def test_preview_pads_a_small_crop_with_the_flattened_tile():
    from xboxrecomp_cli.enhance import edges, preview

    w = h = 32
    src = _img(w, h, _blotch)
    e = _entry()
    config = {"render_scale": 2, "rule": {"hash:709BFE2A90779575": {"tone": "flatten"}}}
    t = classes.treatment(e, config)
    up = next(u for u in BUILTINS if u.name == "nearest")
    crop = (4, 6, 8, 8)
    cw, ch, out, _, _ = preview.App._run(None, up, {}, e, t, (w, h, src), crop)
    flat = tone.flatten(w, h, src)
    want = edges.crop(w, h, flat, *crop)
    # Nearest at 2x: each output texel's source is the flattened one.
    got = b"".join(
        out[((2 * y) * cw + 2 * x) * 4 : ((2 * y) * cw + 2 * x) * 4 + 4]
        for y in range(8)
        for x in range(8)
    )
    assert (cw, ch) == (16, 16)
    assert got == want
