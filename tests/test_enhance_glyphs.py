"""xbr enhance glyphs (enhance/glyphs.py): the layouts, the text scan, the
level ramp, the glyph file, the font fetch (mocked) and a draw with the
fetched font when a developer's machine has it."""

import hashlib
import json
import os
import struct
import tempfile

import pytest

from xboxrecomp_cli.enhance import font as fontlib
from xboxrecomp_cli.enhance import glyphs, scaler
from xboxrecomp_cli.enhance.texhash import tex_hash


def cfg(**kw):
    c = {
        "afs": ["a.afs"],
        "page": [256, 256],
        "cell": [22, 22],
        "glyph": [20, 20],
        "bpp": 2,
        "max_index": 3,
        "ramp": [0, 1, 2, 3],
        "scales": [2, 3],
        "set": [
            {
                "name": "latin",
                "entry": "*/f.bin",
                "layout": "utf8-paged",
                "header": 0x1100,
                "half_cap": 12,
                "half_baseline": 17,
                "half_centre": 5.0,
            }
        ],
    }
    c.update(kw)
    return c


def test_decode_bits_msb_first():
    assert glyphs.decode_bits(bytes([0b00011011, 0b11000000]), 0, 5, 2) == bytes([0, 1, 2, 3, 3])
    assert glyphs.decode_bits(bytes([0b10100000]), 0, 4, 1) == bytes([1, 0, 1, 0])


def test_utf8_paged_codes_inverts_the_lookup():
    # Page 1 for 0x00xx, page 2 for 0x26xx: 'A' is glyph 33, U+2605 glyph 212.
    t = bytearray(0x1100)
    t[0x00] = 1
    t[0x26] = 2
    struct.pack_into("<H", t, (1 * 256 + 0x41) * 2 - 256, 34)
    struct.pack_into("<H", t, (2 * 256 + 0x05) * 2 - 256, 213)
    # A second code to the same glyph: the lowest is kept.
    struct.pack_into("<H", t, (1 * 256 + 0x61) * 2 - 256, 34)
    assert glyphs.utf8_paged_codes(bytes(t), 0x1100) == {33: 0x41, 212: 0x2605}


def test_jis_chars():
    assert glyphs.jis_char(0x24, 0x22) == ord("あ")
    assert glyphs.jis_char(0x30, 0x21) == ord("亜")
    assert glyphs.jis_char(0x23, 0x41) == ord("Ａ")
    assert glyphs.jis_char(0x2B, 0x21) is None  # unassigned in cp932


def test_jis_codes_x0201_rows():
    n = 0x2B * 94
    codes = glyphs.jis_codes(n, roman_row=0x29, kana_row=0x2A)
    k = (0x29 - 0x21) * 94
    assert codes[k] == (ord("!"), "half")
    assert codes[k + 0x5C - 0x21] == (0xA5, "half")  # yen
    assert codes[k + 0x7E - 0x21] == (0x203E, "half")  # overline
    k = (0x2A - 0x21) * 94
    assert codes[k] == (0xFF61, "half")  # half-width full stop
    assert codes[k + 0x5F - 0x21] == (0xFF9F, "half")
    assert k + 0x60 - 0x21 not in codes
    assert codes[(0x24 - 0x21) * 94 + 1] == (ord("あ"), "full")


def test_text_chars_takes_runs_with_kana():
    data = (
        b"\x00"
        + "車を選んでください".encode("cp932")
        + b"\x00"
        + "漢字".encode("cp932")
        + b"\x00"  # no kana: noise, left out
        + "ＯＫ ボタン".encode("cp932")
        + b"\x00"
    )
    got = glyphs.text_chars(data)
    assert ord("車") in got and ord("選") in got and ord("ボ") in got and ord("Ｏ") in got
    assert ord("漢") not in got


def test_text_chars_keeps_kanji_beside_half_width_kana():
    # One line: kana, then half-width ｶﾞｿﾘﾝ (one byte each), then kanji. The
    # half-width bytes no longer cut the kanji off from the line's kana.
    line = "を入れてｶﾞｿﾘﾝ給油"
    data = b"\x00" + line.encode("cp932") + b"\x00" + "漢字".encode("cp932") + b"\x00"
    got = glyphs.text_chars(data)
    assert ord("給") in got and ord("油") in got and ord("入") in got
    assert ord("漢") not in got
    # Half-width kana alone are not text: they are too common in binary data.
    assert glyphs.text_chars(b"\x00" + "ｶﾞｿﾘﾝ給油".encode("cp932") + b"\x00") == set()


def test_levels_ramp():
    out = glyphs.levels(bytes([0, 0, 0, 1, 255, 128]), bytes([0, 255, 128, 255, 255, 255]))
    assert out[0] == 0
    assert out[1] == 127 and 1 <= out[2] < 127
    assert out[3] == 128 and out[4] == 255 and 128 < out[5] < 255


def test_config_problems():
    assert glyphs.config_problems(cfg()) == []
    bad = cfg(scales=[3, 2], page=[200, 256])
    bad["set"][0]["layout"] = "sjis"
    msgs = "\n".join(glyphs.config_problems(bad))
    assert "scales" in msgs and "page" in msgs and "layout" in msgs
    jis = cfg()
    jis["set"] = [{"name": "j", "entry": "x", "layout": "jis", "codes": "text"}]
    msgs = "\n".join(glyphs.config_problems(jis))
    assert "full_ref" in msgs
    utf = cfg()
    utf["set"][0]["codes"] = "text"
    assert any("text" in m for m in glyphs.config_problems(utf))


def test_write_read_round_trip():
    c = cfg()
    per = [22 * s * 22 * s for s in c["scales"]]
    g = {
        0x9000000000000001: [bytes([7]) * per[0], bytes([8]) * per[1]],
        0x0000000000000002: [bytes([1]) * per[0], bytes([2]) * per[1]],
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "g.xrgl")
        glyphs.write(path, c, g)
        with open(path, "rb") as f:
            d = f.read()
        assert d[:4] == b"XRGL" and struct.unpack_from("<I", d, 4)[0] == 1
        assert struct.unpack_from("<IIIIIIIIII", d, 8)[:9] == (256, 256, 0x0B, 22, 22, 20, 20, 3, 2)
        assert struct.unpack_from("<4II", d, 44) == (2, 3, 0, 0, 2)
        assert d[64:68] == bytes([0, 1, 2, 3]) and d[68:80] == bytes(12)
        hdr, back = glyphs.read(path)
        assert back == g and hdr["scales"] == [2, 3] and hdr["ramp"] == [0, 1, 2, 3]
        # Sorted by key.
        assert struct.unpack_from("<Q", d, 80)[0] == 2
        with pytest.raises(glyphs.GlyphError):
            glyphs.write(path, c, {1: [b"x", b"y"]})


# The real font, from the cache a developer's machine has; the drawing
# tests skip without it (tests never touch the network).
REAL_FONT = os.environ.get("XBR_TEST_GLYPH_FONT") or next(
    (
        p
        for p in (
            os.path.expanduser("~/Library/Fonts/BIZUDGothic-Bold.ttf"),
            os.path.join(
                os.path.dirname(__file__), "..", "third_party", "fonts", glyphs.DEFAULT_FONT
            ),
        )
        if os.path.isfile(p)
    ),
    None,
)
need_font = pytest.mark.skipif(not REAL_FONT, reason="no BIZ UDGothic Bold on this machine")


def real_font():
    return glyphs.load_font(REAL_FONT)[0]


class FakeDownload:
    """fetch.download's stand-in: writes the given bytes per URL, or
    raises as an offline host does."""

    def __init__(self, files=None, fail=None):
        self.files = files or {}
        self.fail = fail
        self.calls = []

    def __call__(self, url, dest, want, timeout=None):
        self.calls.append((url, timeout))
        if self.fail:
            raise self.fail
        data = self.files[url]
        if hashlib.sha256(data).hexdigest() != want:
            from xboxrecomp_cli.host import CliError

            raise CliError("%s: checksum mismatch" % os.path.basename(dest))
        with open(dest, "wb") as f:
            f.write(data)


def pin(monkeypatch, font=b"font bytes", lic=b"licence"):
    url = glyphs.FETCHED[glyphs.DEFAULT_FONT][0]
    monkeypatch.setitem(
        glyphs.FETCHED, glyphs.DEFAULT_FONT, (url, hashlib.sha256(font).hexdigest())
    )
    name, lurl, _ = glyphs.FONT_LICENCE
    monkeypatch.setattr(glyphs, "FONT_LICENCE", (name, lurl, hashlib.sha256(lic).hexdigest()))
    return {url: font, lurl: lic}


def test_font_url_is_pinned_to_a_commit():
    url, sha = glyphs.FETCHED[glyphs.DEFAULT_FONT]
    assert "/" + glyphs.FONT_COMMIT + "/" in url and "/main/" not in url
    assert len(sha) == 64 and len(glyphs.FONT_COMMIT) == 40


def test_font_fetched_once_then_cached(monkeypatch):
    files = pin(monkeypatch)
    with tempfile.TemporaryDirectory() as cache:
        dl = FakeDownload(files)
        path = glyphs.fetch_font(glyphs.DEFAULT_FONT, cache, dl)
        assert open(path, "rb").read() == b"font bytes"
        assert os.path.isfile(os.path.join(cache, "OFL.txt"))
        assert len(dl.calls) == 2 and all(t == glyphs.FETCH_TIMEOUT for _, t in dl.calls)
        # A cache hit: no network at all.
        offline = FakeDownload(fail=AssertionError("no fetch on a cache hit"))
        assert glyphs.fetch_font(glyphs.DEFAULT_FONT, cache, offline) == path
        assert offline.calls == []


def test_font_sha_mismatch_is_refused(monkeypatch):
    files = pin(monkeypatch)
    url = glyphs.FETCHED[glyphs.DEFAULT_FONT][0]
    with tempfile.TemporaryDirectory() as cache:
        bad = dict(files)
        bad[url] = b"something else"
        with pytest.raises(glyphs.GlyphError, match="sha256"):
            glyphs.fetch_font(glyphs.DEFAULT_FONT, cache, FakeDownload(bad))
        # A cached file that is not the pinned one is refused, not used.
        with open(os.path.join(cache, glyphs.DEFAULT_FONT), "wb") as f:
            f.write(b"tampered")
        with pytest.raises(glyphs.GlyphError, match="not the pinned"):
            glyphs.fetch_font(glyphs.DEFAULT_FONT, cache, FakeDownload(files))


def test_font_offline_without_cache_says_what_to_get(monkeypatch):
    pin(monkeypatch)
    url, want = glyphs.FETCHED[glyphs.DEFAULT_FONT]
    with tempfile.TemporaryDirectory() as cache:
        dl = FakeDownload(fail=OSError("network is unreachable"))
        with pytest.raises(glyphs.GlyphError) as e:
            glyphs.fetch_font(glyphs.DEFAULT_FONT, cache, dl)
        msg = str(e.value)
        assert url in msg and want in msg and os.path.join(cache, glyphs.DEFAULT_FONT) in msg
        assert "--font" in msg


def test_explicit_font_path_never_fetches():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "mine.ttf")
        with open(path, "wb") as f:
            f.write(b"not a font")
        dl = FakeDownload(fail=AssertionError("no fetch for a path"))
        with pytest.raises(Exception) as e:
            glyphs.load_font(path, cache=d, download=dl)
        assert not isinstance(e.value, AssertionError) and dl.calls == []
    if REAL_FONT:
        font, label = glyphs.load_font(REAL_FONT, download=FakeDownload(fail=AssertionError()))
        assert label == REAL_FONT and font.glyph_index(ord("国"))


@need_font
def test_draw_keeps_the_stock_metrics():
    font = real_font()
    s = glyphs.full_set(cfg()["set"][0])
    placer = glyphs.Placer(font, s, (22, 22))
    gid = font.glyph_index(ord("H"))
    for scale in (2, 3):
        img = glyphs.draw(font, gid, placer.place(gid, "half"), scale, (22, 22), 1.0, 0.0)
        w = 22 * scale
        fill = [(i % w, i // w) for i, v in enumerate(img) if v >= 192]
        edge = [i for i, v in enumerate(img) if 0 < v < 128]
        assert fill and edge
        xs = [x for x, _ in fill]
        ys = [y for _, y in fill]
        # Cap 12 guest px with the baseline at 17 and the ink centred near 5.
        assert abs(min(ys) / scale - 5) <= 0.5 and abs((max(ys) + 1) / scale - 17) <= 0.5
        assert abs((min(xs) + max(xs) + 1) / 2 / scale - 5.0) <= 0.75


@need_font
def test_place_moves_a_glyph_back_into_the_cell():
    font = real_font()
    s = glyphs.full_set(cfg()["set"][0])
    placer = glyphs.Placer(font, s, (22, 22))
    gid = font.glyph_index(0x2605)  # a full-width star in a half-width set
    kx, ky, ox, oy = placer.place(gid, "half")
    b = font.bbox(gid)
    assert ox + b[0] * kx >= 1.0 - 1e-9


def test_set_glyphs_keys_and_skips():
    c = cfg()
    s = glyphs.full_set(c["set"][0])
    t = bytearray(0x1100)
    t[0] = 1
    struct.pack_into("<H", t, (256 + 0x41) * 2 - 256, 2)  # 'A' -> glyph 1
    g0 = bytes(100)  # empty
    g1 = bytes([0x55]) * 100  # all index 1
    g2 = bytes([0xFF]) * 100  # unmapped
    rows, skipped = glyphs.set_glyphs(c, s, bytes(t) + g0 + g1 + g2)
    assert [(cp, kind) for _, cp, kind, _ in rows] == [(0x41, "half")]
    assert rows[0][0] == tex_hash(bytes([1]) * 400)
    assert skipped == {"empty": 1, "unmapped": 1, "not in text": 0}


def test_text_lists_are_strings():
    c = cfg()
    c["set"][0]["text_entries"] = ["*/ask.bin", 3]
    assert any("text_entries" in m for m in glyphs.config_problems(c))


def test_utf8_paged_header_must_hold_the_page_table():
    c = cfg()
    c["set"][0]["header"] = 0x80
    assert any("0x100" in m for m in glyphs.config_problems(c))
    with pytest.raises(glyphs.GlyphError):
        glyphs.utf8_paged_codes(bytes(0x80), 0x1100)
    with pytest.raises(glyphs.GlyphError):
        glyphs.utf8_paged_codes(bytes(0x200), 0x80)
    # A file shorter than its table is a set error, never an IndexError.
    s = glyphs.full_set(cfg()["set"][0])
    with pytest.raises(glyphs.GlyphError):
        glyphs.set_glyphs(cfg(), s, bytes(200))


def test_glyph_stride_must_end_on_a_byte():
    assert any("multiple of 8" in m for m in glyphs.config_problems(cfg(glyph=[3, 3], bpp=1)))
    assert not any("multiple of 8" in m for m in glyphs.config_problems(cfg(glyph=[4, 2], bpp=1)))
    assert any("64x64" in m for m in glyphs.config_problems(cfg(cell=[80, 80], glyph=[20, 20])))


def test_font_cache_hit_without_licence_fetches_it(monkeypatch):
    files = pin(monkeypatch)
    lic_url = glyphs.FONT_LICENCE[1]
    with tempfile.TemporaryDirectory() as cache:
        glyphs.fetch_font(glyphs.DEFAULT_FONT, cache, FakeDownload(files))
        lic = os.path.join(cache, glyphs.FONT_LICENCE[0])
        for broken in (None, b"another text"):
            if broken is None:
                os.remove(lic)
            else:
                with open(lic, "wb") as f:
                    f.write(broken)
            dl = FakeDownload(files)
            glyphs.fetch_font(glyphs.DEFAULT_FONT, cache, dl)
            assert [u for u, _ in dl.calls] == [lic_url]
            assert open(lic, "rb").read() == b"licence"
        # Offline with the font cached but no licence: refused, saying what to get.
        os.remove(lic)
        with pytest.raises(glyphs.GlyphError, match="licence"):
            glyphs.fetch_font(glyphs.DEFAULT_FONT, cache, FakeDownload(fail=OSError("offline")))


def test_bare_font_name_that_is_a_file_is_that_file(monkeypatch):
    with tempfile.TemporaryDirectory() as d:
        monkeypatch.chdir(d)
        with open(glyphs.DEFAULT_FONT, "wb") as f:
            f.write(b"not a font")
        dl = FakeDownload(fail=AssertionError("no fetch for a file here"))
        with pytest.raises(Exception) as e:
            glyphs.load_font(glyphs.DEFAULT_FONT, cache=os.path.join(d, "cache"), download=dl)
        assert not isinstance(e.value, AssertionError) and dl.calls == []


def test_write_leaves_no_temp_file_on_failure(monkeypatch):
    c = cfg()
    per = [22 * s * 22 * s for s in c["scales"]]
    g = {1: [bytes(per[0]), bytes(per[1])]}
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "glyphs.xrgl")

        def full(*a):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(glyphs.os, "replace", full)
        with pytest.raises(OSError):
            glyphs.write(path, c, g)
        assert os.listdir(tmp) == []


class SquareFont(fontlib.Font):
    """A synthetic font: each glyph a box whose notch and quadratic corner
    move with the codepoint. Enough for the builder (cap height, bbox,
    advance, segments), with no font file."""

    def __init__(self):
        self.ascender = 800

    def glyph_index(self, cp):
        return cp if 0x21 <= cp <= 0x7E else 0

    def advance(self, gid):
        return 600

    def outline(self, gid, depth=0):
        if not gid:
            return []
        n = (gid * 37) % 200
        top = 700 if chr(gid) in "HIE" else 500 + n
        return [
            [
                (50, 0, True),
                (550, 0, True),
                (550, top - 100, True),
                (550, top, False),
                (450, top, True),
                (50 + n, top, True),
            ],
            [(200, 100, True), (200, 300, True), (300 + n // 2, 300, True), (300, 100, True)],
        ]


def test_build_is_deterministic():
    c = cfg(scales=[2, 3])
    s = glyphs.full_set(c["set"][0])
    rows = [
        (tex_hash(bytes([cp % 4]) * 399 + bytes([cp])), cp, "half", b"") for cp in range(0x41, 0x5B)
    ]
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for k in range(2):
            g, notes = glyphs.build(c, SquareFont(), [(s, rows)])
            assert notes[0][1] == len(rows)
            path = os.path.join(tmp, "g%d.xrgl" % k)
            glyphs.write(path, c, g)
            with open(path, "rb") as f:
                out.append(f.read())
            if not k:
                img = glyphs.read(path)[1][rows[0][0]][0]
    assert out[0] == out[1]
    # Level images with fill, border and AA in them, not blanks.
    assert 255 in img and any(0 < v < 255 for v in img)


XBR_VECTOR = os.path.join(os.path.dirname(__file__), "testdata", "xbr_vector.json")


def test_xbr_vector_matches_scaler():
    """The shared vector (the toolkit's tests/host_image/xbr_vector.h holds
    the same numbers): scaler.py must still give it exactly."""
    with open(XBR_VECTOR, encoding="utf-8") as f:
        v = json.load(f)
    rgba = bytearray()
    for i in v["cell"]:
        c = v["palette"][i]
        rgba += bytes(((c >> 16) & 255, (c >> 8) & 255, c & 255, c >> 24))
    for s, want in v["scales"].items():
        b = scaler.scale(v["w"], v["h"], bytes(rgba), int(s), level=v["level"])
        got = [b[i + 3] << 24 | b[i] << 16 | b[i + 1] << 8 | b[i + 2] for i in range(0, len(b), 4)]
        assert got == want, "scale %s" % s
    # Synthetic: four colours, none from a game.
    assert set(v["cell"]) == {0, 1, 2, 3} and len(v["cell"]) == v["w"] * v["h"]
