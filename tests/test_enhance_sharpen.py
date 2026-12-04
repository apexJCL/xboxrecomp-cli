"""The sharpen pass (`sharpen`): the integer unsharp mask on hand-computed
images, against a plain 2D convolution, and in the build's Job, whose pad
gives the mask the address mode's texels."""

import random

import pytest

from xboxrecomp_cli.enhance import build, sharpen, textures_cfg
from xboxrecomp_cli.enhance.upscalers import get


def grey(w, h, f, a=255):
    out = bytearray()
    for y in range(h):
        for x in range(w):
            v = f(x, y)
            out += bytes((v, v, v, a))
    return bytes(out)


def at(w, rgba, x, y, c=0):
    return rgba[(y * w + x) * 4 + c]


def spot(x, y):
    """A 5x5 of 64 with 192 in the middle."""
    return 192 if (x, y) == (2, 2) else 64


def test_radius_1_by_hand():
    # The kernel is 1 4 6 4 1 each way over 256: the centre weighs 36, a side
    # neighbour 4 * 6 = 24, a diagonal 16, a corner two away 1.
    img = grey(5, 5, spot, a=200)
    out = sharpen.apply(5, 5, img, 1, 128)  # amount 0.5
    # Centre: blur 64 + 128 * 36 / 256 = 82, d = 110, 192 + (128 * 110 + 128) >> 8.
    assert at(5, out, 2, 2) == 192 + 55
    # Side: blur 64 + 12 = 76, d = -12: 64 + (-1536 + 128) >> 8 = 64 - 6.
    assert at(5, out, 3, 2) == 58 and at(5, out, 2, 1) == 58
    # Diagonal: blur 72, d = -8: (-1024 + 128) >> 8 = -4.
    assert at(5, out, 1, 1) == 60
    # Corner: blur (64 * 256 + 128 + 128) >> 8 = 65, d = -1, and at amount 0.5
    # the half rounds away from zero as it would for +1: -1; at amount 1, -1.
    assert at(5, out, 0, 0) == 63
    assert at(5, sharpen.apply(5, 5, img, 1, 256), 0, 0) == 63
    # Every channel alike, and alpha as it came.
    assert all(
        at(5, out, x, y, c) == at(5, out, x, y) for x in range(5) for y in range(5) for c in (1, 2)
    )
    assert out[3::4] == img[3::4]


def test_amount_1_clips_and_threshold_spares_small_differences():
    img = grey(5, 5, spot)
    full = sharpen.apply(5, 5, img, 1, 256)
    assert at(5, full, 2, 2) == 255  # 192 + 110, held to 255
    kept = sharpen.apply(5, 5, img, 1, 128, threshold=10)
    # |d| 12 is over the threshold, 8 is not.
    assert at(5, kept, 3, 2) == 58 and at(5, kept, 1, 1) == 64


def test_flat_and_zero_change_nothing():
    flat = grey(9, 7, lambda x, y: 117, a=33)
    for r in sharpen.RADII:
        assert sharpen.apply(9, 7, flat, r, 512) == flat
    noisy = grey(9, 7, lambda x, y: (x * 37 + y * 11) % 256)
    assert sharpen.apply(9, 7, noisy, 2, 0) == noisy


def _reference(w, h, rgba, radius, amount, threshold=0):
    """The mask spelled out: a 2D binomial convolution of alpha-weighted
    colour, edges repeated."""
    n = sharpen.PASSES[radius]
    k = [1]
    for _ in range(n):
        k = [a + b for a, b in zip([0] + k, k + [0])]
    r = n // 2
    out = bytearray(rgba)
    for y in range(h):
        for x in range(w):
            for c in range(3):
                s = 0
                sa = 0
                for j, wy in enumerate(k):
                    yy = min(max(y + j - r, 0), h - 1)
                    for i, wx in enumerate(k):
                        xx = min(max(x + i - r, 0), w - 1)
                        a = rgba[(yy * w + xx) * 4 + 3]
                        s += wy * wx * a * rgba[(yy * w + xx) * 4 + c]
                        sa += wy * wx * a
                p = rgba[(y * w + x) * 4 + c]
                if not sa or not rgba[(y * w + x) * 4 + 3]:
                    continue
                d = p - (2 * s + sa) // (2 * sa)
                m = (amount * abs(d) + 128) >> 8
                v = p if abs(d) <= threshold else p + (m if d > 0 else -m)
                out[(y * w + x) * 4 + c] = min(max(v, 0), 255)
    return bytes(out)


@pytest.mark.parametrize("radius,amount,threshold", [(1, 192, 0), (2, 256, 0), (1, 384, 6)])
def test_the_separable_passes_are_the_2d_kernel(radius, amount, threshold):
    rnd = random.Random(7)
    w, h = 13, 9
    img = bytes(rnd.randrange(256) for _ in range(w * h * 4))
    got = sharpen.apply(w, h, img, radius, amount, threshold)
    assert got == _reference(w, h, img, radius, amount, threshold)
    # And opaque, the path that skips the weighting.
    img = bytearray(img)
    img[3::4] = bytes([255]) * (w * h)
    got = sharpen.apply(w, h, bytes(img), radius, amount, threshold)
    assert got == _reference(w, h, bytes(img), radius, amount, threshold)


def test_config_takes_the_table_and_refuses_the_rest():
    textures_cfg.validate({"class": {"world": {"sharpen": {"radius": 1, "amount": 0.75}}}})
    textures_cfg.validate({"rule": {"*x*": {"sharpen": {"amount": 2, "threshold": 4}}}})
    for bad in (
        {"radius": 3, "amount": 1.0},
        {"amount": 2.5},
        {"amount": -0.1},
        {"radius": 1},
        {"amount": 1.0, "sigma": 1},
        {"amount": True},
        {"amount": 1.0, "threshold": 256},
        0.75,
    ):
        with pytest.raises(textures_cfg.ConfigError, match="sharpen"):
            textures_cfg.validate({"class": {"world": {"sharpen": bad}}})
    assert sharpen.params({"amount": 0.75}) == (1, 192, 0)
    assert (
        textures_cfg._toml_value({"radius": 1, "amount": 0.75}) == "{ radius = 1, amount = 0.75 }"
    )


def _nearest(w, h, rgba, s):
    out = bytearray()
    for y in range(h * s):
        for x in range(w * s):
            i = ((y // s) * w + x // s) * 4
            out += rgba[i : i + 4]
    return bytes(out)


def _tiled(w, h, rgba, n=3):
    """n x n copies: what wrap reads past each edge."""
    out = bytearray()
    for y in range(h * n):
        for x in range(w * n):
            i = ((y % h) * w + x % w) * 4
            out += rgba[i : i + 4]
    return bytes(out)


def _crop(w, rgba, x0, y0, cw, ch):
    out = bytearray()
    for y in range(y0, y0 + ch):
        out += rgba[(y * w + x0) * 4 : (y * w + x0 + cw) * 4]
    return bytes(out)


def _run_job(img, w, h, mode, sh, s=2):
    job = build.Job(w, h, img, s, s, "native", mode, mode, None, 8, False, None, sh)
    outs = [(pw * s, ph * s, _nearest(pw, ph, px, s)) for pw, ph, px in job.images()]
    return job.finish(outs)


def test_in_the_job_the_edges_follow_the_address_mode():
    rnd = random.Random(3)
    w = h = 8
    img = grey(w, h, lambda x, y: rnd.randrange(256))
    sh = (1, 256, 0)
    # Wrap: the texels past an edge are the far side's.
    uw, uh, got = _run_job(img, w, h, "wrap", sh)
    tiled = _nearest(w * 3, h * 3, _tiled(w, h, img), 2)
    big = sharpen.apply(w * 6, h * 6, tiled, *sh)
    assert (uw, uh) == (16, 16) and got == _crop(w * 6, big, 16, 16, 16, 16)
    # Clamp: the edge texel repeats.
    _, _, got = _run_job(img, w, h, "clamp", sh)
    assert got == sharpen.apply(16, 16, _nearest(w, h, img, 2), *sh)
    # The two differ at the edge, and without sharpen the job is the plain upscale.
    assert got != _run_job(img, w, h, "wrap", sh)[2]
    assert _run_job(img, w, h, "wrap", None)[2] == _nearest(w, h, img, 2)


def test_the_build_names_it_in_the_input_key_and_the_record():
    e = {"hash": "00000000000000AA", "class": "world", "width": 4, "height": 4}
    plain = {"upscaler": "lanczos", "scale": 2}
    sharp = dict(plain, sharpen={"radius": 1, "amount": 0.75})
    cfg = {"hud": {}}
    a = build.input_key([(e, plain)], [], {}, None, cfg)
    b = build.input_key([(e, sharp)], [], {}, None, cfg)
    assert a["entries"] != b["entries"]
    ent = build.pack.PackEntry(0xAA, 8, 8, bytes(256), name="t", source="dump")
    ent.sharpen = sharp["sharpen"]
    ctx = {
        "tool": "t",
        "scale": 2,
        "text_scale": 2,
        "preset": "world",
        "xbe_sha256": "",
        "pack_sha256": "",
        "config_path": "",
        "config_sha256": "",
        "scope": "any",
        "languages": [],
        "only": [],
        "upscalers": {},
    }
    text = build.record_text([ent], ctx)
    assert "sharpen = { radius = 1, amount_256ths = 192, threshold = 0 }" in text


def test_the_amount_step_rounds_the_same_both_ways():
    for amount in (64, 128, 192, 333):
        for d in range(1, 40):
            up, down = sharpen._move(128, d, amount, 0), sharpen._move(128, -d, amount, 0)
            assert up - 128 == 128 - down


def test_a_cut_out_edge_gets_no_ring_from_its_clear_texels():
    # A white glyph on clear texels whose colour is black: the plain blur
    # would read that black and brighten the glyph's edge (clipped at 255 here,
    # so the test uses grey 160); the weighted one sees only the glyph.
    w, h = 9, 9

    def px(x, y):
        inside = 2 <= x <= 6 and 2 <= y <= 6
        return bytes((160, 160, 160, 255)) if inside else bytes((0, 0, 0, 0))

    img = b"".join(px(x, y) for y in range(h) for x in range(w))
    for r in sharpen.RADII:
        out = sharpen.apply(w, h, img, r, 256)
        assert out == img
    # A soft edge (alpha 128) weighs in at half: still no ring from the clear.
    soft = bytearray(img)
    for y in range(2, 7):
        i = (y * w + 2) * 4
        soft[i + 3] = 128
    out = sharpen.apply(w, h, bytes(soft), 1, 256)
    assert out == bytes(soft)
    # Clear texels keep their colour, and a real edge inside the glyph still
    # sharpens.
    two = bytearray(img)
    for y in range(2, 7):
        i = (y * w + 4) * 4
        two[i : i + 3] = bytes((60, 60, 60))
    out = sharpen.apply(w, h, bytes(two), 1, 256)
    assert at(w, out, 4, 4) < 60 and at(w, out, 3, 4) > 160 and at(w, out, 0, 0) == 0


def test_the_recolour_probes_are_not_sharpened():
    t = {"scale": 2, "alpha": "split", "edges": "clamp", "sharpen": {"radius": 1, "amount": 1.0}}
    idx = bytes(1 if x < 4 else 2 for y in range(8) for x in range(8))
    colours = [(i, i, i, 255) for i in range(256)]
    job = build.RecolourJob(get("lanczos"), 8, 8, idx, colours, t, {})
    assert job.file.sharpen is None and job.grey.sharpen is None
    assert build.make_job(get("lanczos"), 8, 8, bytes(256), t, {}).sharpen
