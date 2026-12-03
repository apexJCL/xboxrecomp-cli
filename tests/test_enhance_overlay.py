"""xbr enhance overlay: the solver's mirror and the palette, on synthetic
colours and textures the tests make themselves. No test reads game files.

The pinned seeds are the toolkit's tests/overlay_theme rows: the C solver
is the authority, and the two pins together keep the mirror on it.

  uv run pytest tests/test_enhance_overlay.py
"""

import os
import struct
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_cli import fake_tree, raises  # noqa: E402

from xboxrecomp_cli import build, host, main, manifest  # noqa: E402
from xboxrecomp_cli.enhance import dds, overlay, png  # noqa: E402

# accent, tint -> accent, surface, sel_fill, line, text, text_dim,
# on_accent, warn, good, bad; the fallback bits. The same rows as the toolkit's
# tests/overlay_theme/test_main.c k_seeds.
B = {
    name: 1 << i
    for i, name in enumerate(
        ("accent", "text", "text_dim", "line", "warn", "bad", "good", "keycap_ink")
    )
}
PINS = [
    (
        0xFFFF00,
        0xFFFF00,
        (0xD0D000, 0x131302, 0x40410A, 0x898A72, 0xECEDE6, 0xAEAF9F, 0x000000, 0xFFBA55, 0x4AA761)
        + (0xFF8685,),
        0,
    ),
    (
        0x3A7BD5,
        0xFFFFFF,
        (0x4A8CE7, 0x121212, 0x273343, 0x7C7C7C, 0xECECEC, 0xADADAD, 0x000000, 0xFFB84F, 0x4AA761)
        + (0xFF7A7A,),
        0,
    ),
    (
        0x808080,
        0x808080,
        (0x8C8C8C, 0x121212, 0x333333, 0x7C7C7C, 0xECECEC, 0xADADAD, 0x000000, 0xFFB84F, 0x4AA761)
        + (0xFF7A7A,),
        0,
    ),
    (
        0x4FB3FF,
        0x101418,
        (0x4FB3FF, 0x0E1216, 0x253A4B, 0x7D8288, 0xE8EDF2, 0xA9AEB4, 0x000000, 0xFFB84F, 0x4AA761)
        + (0xFF7A7A,),
        0,
    ),
    (
        0xE0533A,
        0x5A3020,
        (0xE95B42, 0x1E0C05, 0x4F251B, 0x8D746B, 0xF2EBE8, 0xBAA9A3, 0x000000, 0xFFB84F, 0x4AA761)
        + (0xFF7A7A,),
        0,
    ),
    (
        0x203080,
        0x203080,
        (0x6C87DF, 0x0C1121, 0x283150, 0x737B91, 0xEAECF2, 0xA8ADBC, 0x000000, 0xFFB84F, 0x4AA761)
        + (0xFF7A7A,),
        0,
    ),
]
PIN_TOKENS = (
    "accent",
    "surface",
    "sel_fill",
    "line",
    "text",
    "text_dim",
    "on_accent",
    "warn",
    "good",
    "bad",
)


@pytest.mark.parametrize("accent,tint,want,fell", PINS)
def test_solver_matches_the_toolkit(accent, tint, want, fell):
    t, got_fell, lines = overlay.solve(accent, tint)
    assert tuple(overlay.rgb_of(t[k]) for k in PIN_TOKENS) == want
    assert got_fell == fell
    names = {k for k, bit in B.items() if fell & bit}
    for k in names:
        assert any(line.startswith("theme: %s falls back to stock" % k) for line in lines), lines
    assert all("seed accent #%06X tint #%06X" % (accent, tint) in line for line in lines)


def test_yellow_status_is_pushed_apart_not_dropped():
    """Stock's bad is under 4.5:1 on the yellow seed's sel_fill: bad climbs
    into warn, and warn is pushed up to the spacing; neither ships under
    its guard (the toolkit's test_status)."""
    t, fell, lines = overlay.solve(0xFFFF00, 0xFFFF00)
    assert fell == 0 and lines == []
    assert overlay.worst(t, t["bad"], t["sel_fill"]) >= 4.5
    assert overlay.worst(t, overlay.stock()["bad"], t["sel_fill"]) < 4.5
    ls = [overlay.to_ok(t[k])[0] for k in ("warn", "bad", "good")]
    assert min(abs(a - b) for i, a in enumerate(ls) for b in ls[i + 1 :]) >= overlay.STATUS_DL


def test_a_failed_status_set_fails_the_source(monkeypatch):
    """No 8-bit seed reaches it; a status guard made to fail sends the three
    back to stock and the seeds fall through (REJECT), with a line each."""
    real = overlay._status_ok
    monkeypatch.setattr(
        overlay, "_status_ok", lambda t, w, c, m=None: w != overlay.TOK_BAD and real(t, w, c, m)
    )
    t, fell, lines = overlay.solve(0xE0533A, 0x5A3020)
    assert fell == B["warn"] | B["bad"] | B["good"] and fell & overlay.REJECT
    assert all(t[k] == overlay.stock()[k] for k in ("warn", "bad", "good"))
    assert any("bad falls back to stock and fails the source: bad tops out" in x for x in lines)
    out = overlay.report(0xE0533A, 0x5A3020, t, fell, lines)
    assert any("falls through to its next source" in x for x in out)


def test_a_spacing_out_of_reach_fails_the_source(monkeypatch):
    """A gap no climb under L 1.0 reaches: REJECT, as the C rejects it,
    never a set shipped closer than the spacing."""
    monkeypatch.setattr(overlay, "STATUS_DL", 0.2)
    t, fell, lines = overlay.solve(0xE0533A, 0x5A3020)
    assert fell == B["warn"] | B["bad"] | B["good"] and fell & overlay.REJECT
    assert all(t[k] == overlay.stock()[k] for k in ("warn", "bad", "good"))
    assert any("OKLab dL under 0.20 at the top" in x for x in lines)


def test_a_fallback_says_when_stock_still_breaks(monkeypatch):
    """keycap_ink back at stock while stock fails too: the line says so."""
    monkeypatch.setattr(overlay, "_keycap_ok", lambda t, m=None: overlay._need(m, "cap", 1.0, 4.5))
    t, fell, lines = overlay.solve(0xE0533A, 0x5A3020)
    assert fell == B["keycap_ink"] and not fell & overlay.REJECT
    assert t["keycap_ink"] == overlay.stock()["keycap_ink"]
    assert any(
        x.startswith("theme: keycap_ink falls back to stock and still breaks") for x in lines
    )


@pytest.mark.parametrize("s", ["#1_2345", "#+12345", "#-00001", "#12345", "123456 ", "#12345G"])
def test_parse_hex_takes_only_rrggbb(s):
    assert overlay.parse_hex(s) is None
    assert overlay.parse_hex("#a1B2c3") == 0xA1B2C3


def _guards(t):
    """[(guard, ratio, min, tokens)] of D8 that fail, the panel over white
    and over black (the same list as the toolkit's ctest)."""
    out = []
    for fr in overlay.FRAMES:
        panel = overlay.over(t["surface"], fr)
        raised = overlay.over(t["surface_2"], panel)
        sel = overlay.over(t["sel_fill"], panel)
        hov = overlay.over(t["hover"], panel)
        acc = overlay.over(t["accent"], panel)
        rows = [
            ("text on surface", t["text"], panel, 7.0, {"text"}),
            ("text on surface_2", t["text"], raised, 7.0, {"text"}),
            ("text on sel_fill", t["text"], sel, 4.5, {"text", "accent"}),
            ("text on hover", t["text"], hov, 4.5, {"text"}),
            ("text_dim on sel_fill", t["text_dim"], sel, 4.5, {"text_dim", "accent"}),
            ("text_dim on surface", t["text_dim"], panel, 4.5, {"text_dim"}),
            ("accent on surface", t["accent"], panel, 4.5, {"accent"}),
            ("accent on surface_2", t["accent"], raised, 4.5, {"accent"}),
            ("ring on sel_fill", t["focus_ring"], sel, 3.0, {"accent"}),
            ("on_accent on accent", t["on_accent"], acc, 4.5, {"accent"}),
            ("line on surface", t["line"], panel, 3.0, {"line"}),
            ("warn on surface", t["warn"], panel, 4.5, {"warn"}),
            ("bad on sel_fill", t["bad"], sel, 4.5, {"bad", "accent"}),
            ("good on surface_2", t["good"], raised, 4.5, {"good"}),
        ]
        for name, fg, bg, mn, toks in rows:
            r = overlay.ratio(fg, bg)
            if r < mn:
                out.append((name, r, mn, toks))
    return out


@pytest.mark.parametrize(
    "accent,tint", [(a, t) for a, t, _, _ in PINS] + [(0xFFFFFF, 0x000000), (0x000000, 0xFFFFFF)]
)
def test_every_guard_holds_or_falls_back(accent, tint):
    """Hostile seeds included (yellow, a white tint, grey, white, black):
    a guard that fails names a token that fell back."""
    t, fell, _ = overlay.solve(accent, tint)
    fallen = {k for k, bit in B.items() if fell & bit}
    for name, r, mn, toks in _guards(t):
        assert toks & fallen, (name, r, mn)
    assert t["surface"][3] >= overlay.OVL_SURFACE_ALPHA_MIN
    assert t["scrim"][3] == overlay.OVL_ALPHA_SCRIM and t["popup"][3] == 255


def test_stock_is_untouched():
    before = dict(overlay.STOCK)
    overlay.solve(0xFFFF00, 0xFFFFFF)
    assert overlay.STOCK == before
    assert overlay.stock()["accent"] == (0x4F, 0xB3, 0xFF, 255)


def _field(w, h, colour, a=255):
    return bytes(colour) + bytes([a])


def _image(w, h, regions):
    """(w, h, rgba): regions [(x0, y0, x1, y1, (r, g, b), a)], later on top."""
    px = bytearray(w * h * 4)
    for x0, y0, x1, y1, c, a in regions:
        for y in range(y0, y1):
            for x in range(x0, x1):
                i = (y * w + x) * 4
                px[i : i + 4] = bytes(c) + bytes([a])
    return w, h, bytes(px)


def test_palette_picks_accent_and_tint():
    """A dark teal field (the tint), an orange badge (the accent), and what
    is dropped: black, white, clear texels and the part past 640x480."""
    img = _image(
        704,
        64,
        [
            (0, 0, 704, 64, (0x20, 0x50, 0x58), 255),
            (0, 0, 64, 16, (0xF0, 0x80, 0x20), 255),
            (64, 0, 128, 64, (0, 0, 0), 255),
            (128, 0, 192, 64, (255, 255, 255), 255),
            (192, 0, 320, 64, (0xFF, 0x00, 0xFF), 8),
            (640, 0, 704, 64, (0x00, 0xFF, 0x00), 255),
        ],
    )
    hist = overlay.histogram([img])
    clusters = overlay.kmeans(hist)
    assert clusters and abs(sum(c[3] for c in clusters) - 1.0) < 1e-9
    accent, tint = overlay.seeds(clusters)
    # Orange and teal within a 5-bit bin's centre.
    assert abs((accent >> 16) - 0xF0) <= 8 and abs(((accent >> 8) & 255) - 0x80) <= 8
    assert abs((tint >> 16) - 0x20) <= 8 and abs(((tint >> 8) & 255) - 0x50) <= 8
    # No green (past 640) nor magenta (clear) in any cluster.
    for c in clusters:
        r, g, b, _ = overlay.from_oklch(
            c[0], (c[1] ** 2 + c[2] ** 2) ** 0.5, __import__("math").atan2(c[2], c[1])
        )
        assert not (g > 200 and r < 80), c
        assert not (r > 200 and b > 200 and g < 80), c


def test_palette_is_deterministic():
    img = _image(
        32, 32, [(0, 0, 32, 32, (0x30, 0x40, 0x90), 255), (0, 0, 8, 8, (0xE0, 0xC0, 0x30), 255)]
    )
    a = overlay.kmeans(overlay.histogram([img]))
    b = overlay.kmeans(overlay.histogram([img]))
    assert a == b


def test_nothing_left_is_an_error():
    img = _image(8, 8, [(0, 0, 8, 8, (0, 0, 0), 255)])
    raises(overlay.seeds, overlay.kmeans(overlay.histogram([img])), match="no texel left")


def test_theme_toml_round_trip(tmp_path):
    import tomllib

    text = overlay.toml_text(0xE0533A, 0x5A3020)
    doc = tomllib.loads(text)
    assert doc == {"overlay": {"theme": {"accent": "#E0533A", "tint": "#5A3020"}}}
    assert "never commit" in text


def _rgb565(r, g, b):
    return (r >> 3) << 11 | (g >> 2) << 5 | b >> 3


def solid_dxt1(w, h, rgb):
    """DXT1 blocks whose every texel is c0 = rgb (565)."""
    n = ((w + 3) // 4) * ((h + 3) // 4)
    c0 = _rgb565(*rgb)
    # c0 > c1 keeps four-colour mode: index 0 is c0.
    return struct.pack("<HHI", c0 | 1, 0, 0) * n


def dds_file(w, h, fourcc, data):
    hdr = bytearray(dds.HEADER)
    hdr[0:4] = dds.MAGIC
    struct.pack_into("<IIII", hdr, 4, 124, 0x1007, h, w)
    struct.pack_into("<II4s", hdr, 76, 32, dds.DDPF_FOURCC, fourcc)
    return bytes(hdr) + data


THEME_TABLES = """
[enhance.textures]
sources = ["loose"]
loose = ["ui/*"]

[overlay.theme]
textures = ["ui/menu_*"]
"""


def _game(d):
    G = host.g()
    with open(os.path.join(G.root, "game.toml"), "a", encoding="utf-8") as f:
        f.write(THEME_TABLES)
    G = manifest.use(manifest.load(G.root))
    ui = os.path.join(G.game_files, "ui")
    os.makedirs(ui, exist_ok=True)
    # A teal menu panel with an orange title bar; a world texture the
    # patterns leave out.
    panel = bytearray(solid_dxt1(64, 64, (0x20, 0x50, 0x58)))
    with open(os.path.join(ui, "menu_bg.dds"), "wb") as f:
        f.write(dds_file(64, 64, b"DXT1", bytes(panel)))
    with open(os.path.join(ui, "menu_title.dds"), "wb") as f:
        f.write(dds_file(32, 8, b"DXT1", solid_dxt1(32, 8, (0xF0, 0x80, 0x20))))
    with open(os.path.join(ui, "world_grass.dds"), "wb") as f:
        f.write(dds_file(64, 64, b"DXT1", solid_dxt1(64, 64, (0x20, 0xF0, 0x20))))
    return G


def test_command_writes_theme_toml(d, capsys):
    with fake_tree(d):
        G = _game(d)
        images = overlay.collect(
            overlay._open_feeders(G, overlay.classes.game_config(G.m)), ["ui/menu_*"]
        )
        assert sorted(n for n, *_ in images) == ["ui/menu_bg.dds", "ui/menu_title.dds"]
        swatch = os.path.join(d, "shots", "swatch.png")
        assert main.main(["--game", G.root, "enhance", "overlay", "--swatch", swatch]) in (0, None)
        out = capsys.readouterr().out
        assert "seeds: accent #" in out and "[overlay.theme]" in out
        for k in overlay.TOKENS:
            assert "  %-12s #" % k in out
        path = os.path.join(G.root, "dist", "enhance", "overlay", "theme.toml")
        import tomllib

        with open(path, "rb") as f:
            doc = tomllib.load(f)["overlay"]["theme"]
        accent, tint = overlay.parse_hex(doc["accent"]), overlay.parse_hex(doc["tint"])
        assert accent >> 16 > 0xC0 and (tint >> 8) & 255 > tint >> 16
        w, h, _ = png.read(swatch)
        assert w == len(overlay.TOKENS) * overlay.SW and h == overlay.SH * 3


def test_command_seeds_and_list(d, capsys):
    with fake_tree(d):
        G = _game(d)
        assert main.main(
            ["--game", G.root, "enhance", "overlay", "--seeds", "#E0533A,#5A3020"]
        ) in (0, None)
        out = capsys.readouterr().out
        assert "  accent       #E95B42" in out
        assert not os.path.exists(os.path.join(G.root, "dist", "enhance", "overlay"))
        assert main.main(["--game", G.root, "enhance", "overlay", "--list"]) in (0, None)
        assert "ui/menu_title.dds  32x8" in capsys.readouterr().out
        raises(
            overlay.run,
            types.SimpleNamespace(seeds="#E0533A", only=[], out=None, swatch=None, list=False),
            match="--seeds",
        )


def test_command_needs_patterns(d):
    with fake_tree(d):
        raises(
            overlay.run,
            types.SimpleNamespace(seeds=None, only=[], out=None, swatch=None, list=False),
            match="no [overlay.theme] textures",
        )


MINIMAL_KEYS = ('[overlay.theme]\naccent = "#E0533A"\ntint = "#5A3020"\n',)


def test_manifest_overlay_theme(monkeypatch, tmp_path):
    from test_manifest import MINIMAL, parse

    assert "overlay" not in parse(MINIMAL)
    m = parse(MINIMAL + MINIMAL_KEYS[0])
    assert m["overlay"]["theme"] == {"accent": "#E0533A", "tint": "#5A3020", "textures": []}
    for bad, why in (
        ('[overlay.theme]\naccent = "#E0533A"\n', "accent and tint go together"),
        (
            '[overlay.theme]\naccent = "E0533A"\ntint = "#5A3020"\n',
            'overlay.theme.accent: a colour as "#RRGGBB"',
        ),
        ('[overlay.theme]\naccent = "#E0533A"\ntint = "#5A30"\n', "overlay.theme.tint"),
        ("[overlay.theme]\ncolour = 1\n", "overlay.theme.colour: unknown key"),
    ):
        with pytest.raises(manifest.ManifestError, match=why.replace("(", r"\(")):
            parse(MINIMAL + bad)
    # build passes the preset to the toolkit, and clears a cached one.
    monkeypatch.setattr(build.host, "g", lambda: types.SimpleNamespace(m=m))
    assert build.game_args() == ["-DXBOXRECOMP_OVERLAY_THEME=#E0533A,#5A3020"]
    (tmp_path / "CMakeCache.txt").write_text("XBOXRECOMP_OVERLAY_THEME:STRING=#E0533A,#5A3020\n")
    assert not build.pool_moved(str(tmp_path), build.game_args())
    m["overlay"]["theme"]["accent"] = m["overlay"]["theme"]["tint"] = ""
    assert build.game_args(str(tmp_path)) == ["-DXBOXRECOMP_OVERLAY_THEME="]
    # A toolkit without the game theme would only warn of the unused -D.
    m["overlay"]["theme"].update(accent="#E0533A", tint="#5A3020")
    raises(build.check_game_args, str(tmp_path), match="need a toolkit with the game theme")
    (tmp_path / "src" / "enhance").mkdir(parents=True)
    (tmp_path / "src" / "enhance" / "enhance_theme.c").write_text("")
    build.check_game_args(str(tmp_path))
