"""Exact alpha after the upscale (`alpha_exact`): alpha 0 and 255
come back where the source samples exactly that, and nothing else moves.
Synthetic texels and a fake model with a model's near-0 film; no game data."""

import pytest

from xboxrecomp_cli.enhance import (
    alpha,
    bc3,
    build,
    classes,
    dds,
    edges,
    inventory,
    mips,
    pack,
    recolour,
    textures_cfg,
)
from xboxrecomp_cli.enhance.upscalers import Upscaler, get

OPAQUE = (200, 40, 40, 255)
CLEAR = (0, 0, 0, 0)


class Filmy(Upscaler):
    """A 4x RGB model as the split sees one: Lanczos, then the film a CNN
    leaves on a flat grey, +1 to +8 over black and -1 to -8 under white."""

    name = "filmy"
    kind = "command"
    scales = (4,)
    alpha = "rgb"

    def upscale_one(self, iw, ih, img, s, params):
        out = bytearray(get("lanczos").upscale_one(iw, ih, img, s, {}))
        for i in range(len(out)):
            if i % 4 == 3:
                continue
            k = 1 + (i // 4) % 8
            v = out[i]
            out[i] = min(255, v + k) if v < 128 else max(0, v - k)
        return bytes(out)


def image(w, h, at):
    return b"".join(bytes(at(x, y)) for y in range(h) for x in range(w))


def cutout(w=16, h=16):
    """An opaque square on clear: a hard 0 / 255 edge."""
    return image(w, h, lambda x, y: OPAQUE if 4 <= x < 12 and 4 <= y < 12 else CLEAR)


def glow(w=16, h=16):
    """A soft radial falloff from 255 at the centre to 0 at the rim."""

    def at(x, y):
        d2 = (2 * x + 1 - w) ** 2 + (2 * y + 1 - h) ** 2
        a = max(0, 255 - d2 * 255 // (w * w // 2))
        return (255, 220, 120, a)

    return image(w, h, at)


def run(src, w=16, h=16, up=None, **t):
    up = up or Filmy()
    t = dict({"scale": 4, "alpha": "split", "edges": "clamp"}, **t)
    job = build.make_job(up, w, h, src, t, {})
    return job, job.finish(up.upscale(job.images(), job.native))


def counts(src, w, h, out, s=4, wrap=False):
    return alpha.inexact(w, h, src[3::4], w * s, h * s, out, wrap, wrap)


def test_the_taps_are_the_bilinear_samples_neighbours():
    # 4x: each output centre sits a quarter or three quarters between two
    # texels; the first ones reach past the edge.
    assert alpha._taps(2, 8, False) == [(0, 0), (0, 0), (0, 1), (0, 1)] + [
        (0, 1),
        (0, 1),
        (1, 1),
        (1, 1),
    ]
    assert alpha._taps(2, 8, True)[:2] == [(1, 0), (1, 0)]
    # 3x: the middle pixel of a texel's three is on its centre: that texel alone.
    assert alpha._taps(3, 9, False)[4] == (1, 1)
    assert alpha._taps(3, 9, False)[3] == (0, 1)


def test_a_models_film_over_a_cutout_goes_and_its_edge_stays():
    w = h = 16
    src = cutout(w, h)
    off_job, (_, _, raw) = run(src, alpha_exact=False)
    job, (uw, uh, out) = run(src)
    assert not off_job.exact and job.exact
    c, co, f, fo = counts(src, w, h, raw)
    assert co > 0 and fo > 0, "the fake model must leave a film to take away"
    assert counts(src, w, h, out) == (c, 0, f, 0)
    # Only the pixels the source samples as exact moved: the edge band, where
    # bilinear mixes 0 and 255, is the model's.
    bands = alpha.exact_bounds(w, h, src[3::4], uw, uh)
    for y, (lo, hi) in enumerate(bands):
        for x in range(uw):
            i = (y * uw + x) * 4
            assert out[i : i + 3] == raw[i : i + 3]
            if hi[x] != 0 and lo[x] != 255:
                assert out[i + 3] == raw[i + 3]
    assert job.seconds["exact alpha"] > 0


def test_a_soft_glow_keeps_its_gradient():
    w = h = 16
    src = glow(w, h)
    _, (_, _, raw) = run(src, alpha_exact=False)
    _, (uw, uh, out) = run(src)
    a_raw, a_out = raw[3::4], out[3::4]
    changed = [i for i in range(uw * uh) if a_raw[i] != a_out[i]]
    # Moved only where the source is exactly clear (the corners) or exactly opaque.
    bands = [v for lo, hi in alpha.exact_bounds(w, h, src[3::4], uw, uh) for v in zip(lo, hi)]
    assert all(bands[i][1] == 0 or bands[i][0] == 255 for i in changed)
    # The ramp between is the model's, every level of it.
    soft = {a_out[i] for i in range(uw * uh) if bands[i][1] != 0 and bands[i][0] != 255}
    assert len(soft) > 100


def test_alpha_0_with_colour_keeps_its_colour():
    # A blend mask whose clear texels hold an image (colour_defined): the
    # colour stays the upscaler's, only alpha moves.
    w = h = 16
    src = image(w, h, lambda x, y: (x * 16, y * 16, (x * y) % 256, 255 if x < 8 else 0))
    assert alpha.colour_defined(src)
    _, (_, _, raw) = run(src, alpha_exact=False)
    job, (uw, uh, out) = run(src)
    assert job.keep_colour
    assert alpha.colour_image(out) == alpha.colour_image(raw)
    assert counts(src, w, h, out)[1::2] == (0, 0)


def dxt1_cutout():
    """An 8x8 DXT1 texture in its 1-bit-alpha mode: the left half colour, the
    right half index 3, transparent black."""
    red = (31 << 11).to_bytes(2, "little")
    block = red + red + (0).to_bytes(4, "little")
    clear = red + red + (0xFFFFFFFF).to_bytes(4, "little")
    # c0 == c1 puts the block in the three-colour mode: index 3 is clear.
    data = (block + clear) * 2
    return dds.decode_level(b"DXT1", 8, 8, data)


def test_dxt1_one_bit_alpha_comes_back_exact_through_bc3():
    src = dxt1_cutout()
    assert set(src[3::4]) == {0, 255}
    job, (uw, uh, out) = run(src, 8, 8)
    assert counts(src, 8, 8, out)[1::2] == (0, 0)
    # The encode keeps both: BC3's endpoints are a block's least and greatest.
    back = dds.decode_level(b"DXT5", uw, uh, bc3.encode(uw, uh, out))
    assert counts(src, 8, 8, back)[1::2] == (0, 0)


def test_the_mips_of_an_exact_base_stay_exact_over_whole_areas():
    w = h = 16
    src = cutout(w, h)
    _, (uw, uh, out) = run(src)
    levels = mips.chain(uw, uh, out, "full")
    for lw, lh, lv in levels[1:4]:
        a = lv[3::4]
        # The corners are clear for the whole chain down to 8x8.
        assert a[0] == 0 and a[lw - 1] == 0 and a[(lh - 1) * lw] == 0


def test_binary_thresholds_after_the_exact_values():
    w = h = 16
    src = cutout(w, h)
    _, (uw, uh, out) = run(src, alpha="binary")
    assert set(out[3::4]) <= {0, 255}
    assert counts(src, w, h, out)[1::2] == (0, 0)


def test_wrap_samples_across_the_edge():
    # Clear on the left column, opaque elsewhere: under wrap the right edge
    # mixes with it, so it is not snapped there; under clamp it is.
    w = h = 8
    src = image(w, h, lambda x, y: CLEAR if x == 0 else OPAQUE)
    for edges_, wrap in (("wrap", True), ("clamp", False)):
        _, (uw, uh, out) = run(src, w, h, edges=edges_)
        assert counts(src, w, h, out, wrap=wrap)[1::2] == (0, 0)
        right = [out[(y * uw + uw - 1) * 4 + 3] for y in range(uh)]
        if wrap:
            assert alpha.inexact(w, h, src[3::4], uw, uh, out, False, False)[3] > 0
        else:
            assert set(right) == {255}


def wheel():
    """64x64 as Auto Modellista's wheels: the left half the face (opaque), the
    right half the rim, a ring on clear, which the hub cap samples just right
    of the seam (u 0.52 to 0.55), where stock reads alpha 0."""

    def at(x, y):
        if x < 32:
            return (90, 90, 90, 255)
        d2 = (2 * (x - 32) - 31) ** 2 + (2 * y - 63) ** 2
        # The rim: a ring 6 to 10 texels out, clear inside and out.
        return (160, 160, 170, 255) if 12**2 <= d2 <= 20**2 else (0, 0, 0, 0)

    return image(64, 64, at)


@pytest.mark.parametrize("cells", [False, True])
def test_the_wheel_hub_reads_clear_without_binary(cells):
    src = wheel()
    t = {"scale": 2, "alpha": "split", "edges": "clamp"}
    if cells:
        t.update(edges="cells", cell=[32, 64])
    up = Filmy()
    for exact, want in ((False, False), (True, True)):
        job = build.make_job(up, 64, 64, src, dict(t, alpha_exact=exact), {})
        uw, uh, out = job.finish(up.upscale(job.images(), job.native))
        # The cap's samples: u 0.52 to 0.55 at mid-height, as the probe read them.
        hub = [
            out[(y * uw + x) * 4 + 3]
            for y in range(uh * 3 // 8, uh * 5 // 8)
            for x in range(uw * 52 // 100, uw * 56 // 100)
        ]
        assert (set(hub) == {0}) is want


def test_alpha_exact_is_a_class_and_rule_key_in_the_listing_key_and_record():
    doc = {"rule": {"*glow*": {"alpha_exact": False}}}
    textures_cfg.validate(doc)
    with pytest.raises(textures_cfg.ConfigError, match="alpha_exact = 0: true or false"):
        textures_cfg.validate({"rule": {"*glow*": {"alpha_exact": 0}}})
    e = {
        "hash": "7BCA82FF6D6CE324",
        "class": "world",
        "names": ["fx/glow_00"],
        "origins": [{"name": "fx/glow_00"}],
        "facts": [],
        "width": 64,
        "height": 64,
    }
    t = classes.treatment(e, doc)
    assert t["alpha_exact"] is False
    assert "alpha_exact" not in classes.treatment(
        dict(e, names=["x"], origins=[{"name": "x"}]), doc
    )
    on = build.input_key([(e, dict(t, alpha_exact=True))], [], {}, None, {})
    off = build.input_key([(e, t)], [], {}, None, {})
    assert on["entries"] != off["entries"]
    rows = build.listing([e], "all", doc, classes.game_config({}))
    assert "alpha_exact=false" in rows[0]
    entry = pack.PackEntry(0x7BCA82FF6D6CE324, 2, 2, bytes(16), name="fx/glow_00")
    ctx = {
        "tool": "t",
        "scale": 2,
        "text_scale": 2,
        "preset": "all",
        "xbe_sha256": "",
        "pack_sha256": "",
        "config_path": "",
        "config_sha256": "",
        "scope": "any",
        "languages": [],
        "only": [],
        "upscalers": {},
    }
    entry.sharpen = None
    assert "alpha_exact" not in build.record_text([entry], ctx)
    entry.alpha_exact = False
    assert "alpha_exact = false" in build.record_text([entry], ctx)


class Dimming(Filmy):
    """An RGBA model that pulls every alpha to 250."""

    alpha = "rgba"

    def upscale_one(self, iw, ih, img, s, params):
        out = bytearray(super().upscale_one(iw, ih, img, s, params))
        out[3::4] = b"\xfa" * (len(out) // 4)
        return bytes(out)


def test_an_opaque_texture_comes_back_opaque():
    w = h = 8
    src = image(w, h, lambda x, y: OPAQUE)
    up = Dimming()
    off, (_, _, raw) = run(src, w, h, up=up, alpha="native", alpha_exact=False)
    job, (_, _, out) = run(src, w, h, up=up, alpha="native")
    assert set(raw[3::4]) == {250}
    assert job.exact and set(out[3::4]) == {255}
    assert alpha.colour_image(out) == alpha.colour_image(raw)


def test_mirror_clamps_at_the_edge():
    w = h = 16
    src = cutout(w, h)
    _, (uw, uh, out) = run(src, edges="mirror")
    assert counts(src, w, h, out)[1::2] == (0, 0)


def test_a_sheet_with_a_partial_edge_cell_is_exact_per_cell():
    # 40 wide in cells of 16: the last column of cells is 8 wide.
    w, h, cw = 40, 16, 16
    src = image(w, h, lambda x, y: OPAQUE if 2 <= x % 16 < 10 and 3 <= y < 12 else CLEAR)
    job, (uw, uh, out) = run(src, w, h, edges="cells", cell=[cw, 16])
    assert len(job._tiles()) == 3
    for x, y, tw, th in job._tiles():
        s = 4
        tile = edges.crop(w, h, src, x, y, tw, th)
        got = edges.crop(uw, uh, out, x * s, y * s, tw * s, th * s)
        assert alpha.inexact(tw, th, tile[3::4], tw * s, th * s, got)[1::2] == (0, 0)


def test_a_npot_image_through_the_shrink_is_exact():
    # 12x20 at 3x by a 4x model: the Lanczos shrink after it rings too.
    w, h = 12, 20
    src = image(w, h, lambda x, y: OPAQUE if 3 <= x < 9 and 5 <= y < 15 else CLEAR)
    _, (_, _, raw) = run(src, w, h, scale=3, alpha_exact=False)
    job, (uw, uh, out) = run(src, w, h, scale=3)
    assert (uw, uh) == (36, 60) and job.native == 4
    assert counts(src, w, h, raw, s=3)[1] > 0
    assert counts(src, w, h, out, s=3)[1::2] == (0, 0)


CLEAR_RED = [0x00000000, 0xFFC82828]


def test_the_plane_path_and_the_exact_path_agree():
    # One P8 picture: index 0 clear, index 1 an opaque square. Its recolour
    # entry takes alpha from the palette through index pairs; its exact
    # entry through the restore. Both read clear where stock does.
    w = h = 16
    idx = bytes(1 if 4 <= x < 12 and 4 <= y < 12 else 0 for y in range(h) for x in range(w))
    colours = [(0, 0, 0, 0), (200, 40, 40, 255)]
    up = Filmy()
    t = {"scale": 4, "alpha": "split", "edges": "clamp", "mips": "none"}
    rj = build.RecolourJob(up, w, h, idx, colours, t, {})
    uw, uh, probes = rj.finish(up.upscale(rj.images(), rj.native))
    _, payload, _, _, _ = rj.encode(uw, uh, probes, {"levels": 1}, t)
    plane_alpha = bytes(c >> 24 for c in recolour.recolour(payload[: uw * uh * 4], CLEAR_RED))
    src = recolour.probes(w, h, idx, colours)[0]
    assert set(src[3::4]) == {0, 255}
    _, (_, _, exact) = run(src, w, h, **t)
    zero = alpha.inexact(w, h, src[3::4], uw, uh, exact)
    assert zero[1::2] == (0, 0)
    plane = bytearray(exact)
    plane[3::4] = plane_alpha
    assert alpha.inexact(w, h, src[3::4], uw, uh, bytes(plane))[1::2] == (0, 0)


def palette_pair(name="hud/cockpit.bin/6", source="afs", size=64):
    """A P8 picture's recolour entry, named by its file, and one of its
    palettes' exact entries, which only a dump saw."""
    plane = {
        "hash": "1111111111111111",
        "recolour": True,
        "origins": [{"name": name, "source": source, "levels": 3}],
        "width": 64,
        "height": 64,
        "format": "P8",
        "palettes": ["2222222222222222"],
    }
    exact = {
        "hash": "2222222222222222",
        "origins": [],
        "plane": "1111111111111111",
        "width": size,
        "height": size,
        "format": "P8",
    }
    return plane, exact


def cfg_of(**tex):
    hud = tex.pop("hud", {})
    return classes.game_config({"enhance": {"textures": tex, "hud": hud}})


def classed(cfg, pair):
    for e in pair:
        classes.classify(e, cfg)
    return pair


def test_an_unnamed_exact_palette_entry_takes_its_planes_class_and_rules():
    cfg = cfg_of(classes={"ui": ["hud/*"]})
    plane, exact = classed(cfg, palette_pair())
    assert plane["class"] == "ui" and exact["class"] == "world"
    # An inventory written before: classified again from the plane's origins.
    assert inventory.inherit_planes([plane, exact], cfg) == 1
    assert exact["plane_origins"] == [{"source": "afs", "name": "hud/cockpit.bin/6"}]
    assert exact["class"] == "ui"
    doc = {"rule": {"hud/cockpit*": {"upscaler": "nearest"}}}
    assert classes.treatment(exact, doc)["upscaler"] == "nearest"
    # Classing only: no origin, so no file texels.
    assert exact["origins"] == []


def test_a_hash_rule_still_wins_over_the_inherited_names():
    cfg = cfg_of(classes={"ui": ["hud/*"]})
    plane, exact = classed(cfg, palette_pair())
    inventory.inherit_planes([plane, exact], cfg)
    doc = {
        "rule": {
            "hud/cockpit*": {"upscaler": "nearest"},
            "hash:2222222222222222": {"upscaler": "xbr", "alpha_exact": False},
        }
    }
    t = classes.treatment(exact, doc)
    assert t["upscaler"] == "xbr" and t["alpha_exact"] is False


def test_the_exact_entry_takes_its_planes_language():
    cfg = cfg_of(hud={"languages": {"en": ["en_arc"], "jp": ["jp_arc"]}})
    plane, exact = classed(cfg, palette_pair("menu/title.bin/2", "jp_arc"))
    assert plane["language"] == "jp" and exact["language"] == ""
    inventory.inherit_planes([plane, exact], cfg)
    assert exact["language"] == "jp" and exact["class"] == plane["class"] == "text"
    # Not shipped with another language picked.
    t = classes.treatment(exact, {"coverage": {"languages": ["en"]}})
    assert t["skip"] == "language jp not picked"


def test_the_exact_entry_of_the_font_atlas_is_a_font():
    cfg = cfg_of(hud={"font_atlas": "font/font.bin/0"})
    plane, exact = classed(cfg, palette_pair("font/font.bin/0"))
    assert plane["class"] == "font" and exact["class"] == "world"
    inventory.inherit_planes([plane, exact], cfg)
    assert exact["class"] == "font"


def test_the_world_list_excludes_an_exact_entry_by_its_planes_names():
    cfg = cfg_of(classes={"world": ["stage/*"]})
    plane, exact = classed(cfg, palette_pair("other/thing.bin/1"))
    assert plane["skip"] == "excluded" and exact["skip"] == ""
    inventory.inherit_planes([plane, exact], cfg)
    assert exact["skip"] == "excluded"


def test_a_named_exact_entry_or_another_size_keeps_its_own_class():
    cfg = cfg_of(classes={"ui": ["hud/*"]})
    plane, exact = classed(cfg, palette_pair())
    exact["origins"] = [{"name": "stage/sky.bin/0", "source": "afs"}]
    assert inventory.inherit_planes({e["hash"]: e for e in (plane, exact)}, cfg) == 0
    assert "plane_origins" not in exact
    plane, exact = classed(cfg, palette_pair(size=32))
    assert inventory.inherit_planes([plane, exact], cfg) == 0
    assert exact["class"] == "world"


def test_the_inventory_build_gives_the_exact_entry_its_planes_class(d):
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from test_enhance_recolour import p8_tga, put
    from test_enhance_textures import dump_texture

    from xboxrecomp_cli.enhance import swizzle, texhash
    from xboxrecomp_cli.enhance.sources import DumpSource, LooseSource
    from xboxrecomp_cli.enhance.sources.dump import hash_text

    data, idx = p8_tga()
    plane = hash_text(texhash.tex_hash(swizzle.swizzle(idx, 8, 8, 1)))
    put(os.path.join(d, "files", "hud", "a.tga"), data)
    feeder = LooseSource(os.path.join(d, "files"), ["hud/*.tga"], extensions=(".tga",))
    dumpd = os.path.join(d, "dump")
    dump_texture(dumpd, "00000000000000AB", 8, 8, "P8", plane_hash=plane)
    cfg = cfg_of(classes={"ui": ["hud/*"]})
    doc = inventory.build(cfg, [feeder], [DumpSource(dumpd)])
    rows = {e["hash"]: e for e in doc["entries"]}
    assert rows[plane]["class"] == "ui"
    exact = rows["00000000000000AB"]
    assert exact["origins"] == [] and exact["class"] == "ui"
    assert [o["name"] for o in exact["plane_origins"]] == ["hud/a.tga"]
