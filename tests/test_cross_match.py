"""cross_match: confidence per pair, and which names carry (BLX-1500).

uv run pytest tests/test_cross_match.py
"""

from test_match import release

from xboxrecomp_cli import cross_match, match


def test_confidence():
    assert cross_match.confidence("exact", 40, 40, 1.0) == "high"
    # A tiny exact pair (a thunk) is too generic to trust alone.
    assert cross_match.confidence("exact", 8, 8, 1.0) == "medium"
    assert cross_match.confidence("calls", 100, 110, 0.95) == "high"
    assert cross_match.confidence("calls", 100, 200, 0.95) == "medium"
    assert cross_match.confidence("order", 100, 100, 0.7) == "medium"
    assert cross_match.confidence("neighbours", 100, 100, 0.3) == "low"


def test_carry_skips_named_and_used():
    pairs = {
        0x100: (0x200, "exact", 1.0, "function"),
        0x110: (0x210, "exact", 1.0, "function"),
        0x120: (0x220, "exact", 1.0, "function"),
        0x130: (0x230, "global", None, "global"),
    }
    donor = {
        0x100: ("gfx_a", "function", "draws a"),
        0x110: ("gfx_b", "function", ""),
        0x120: ("gfx_c", "function", ""),
        0x130: ("sys_g", "global", "a flag"),
    }
    target = {0x210: ("gfx_other", "function", ""), 0x999: ("gfx_c", "function", "")}
    got, skipped = cross_match.carry(pairs, donor, target, "game2", "BLX-1")
    assert [(e["addr"], e["name"]) for e in got] == [(0x200, "gfx_a"), (0x230, "sys_g")]
    assert got[0]["note"] == "(game2 match 0x00000100, exact 1.00) draws a"
    assert got[0]["source"] == "cross-match game2 0x00000100; BLX-1"
    assert got[1]["note"] == "(game2 match 0x00000130, global) a flag"
    assert {s[0] for s in skipped} == {0x210, 0x220}


def test_score_on_two_releases():
    a, fa, _ = release(0x11000, 0x20000, 0, False)
    b, fb, _ = release(0x11000, 0x20400, 0x40, True)
    m = match.Match(a, b)
    m.run()
    rows = {r[0]: r for r in cross_match.score(m)}
    assert rows[fa[0]][2] == "exact" and rows[fa[0]][5] == 1.0
    # f2 changed (one more inc): found through the call, similar but under 1.
    assert rows[fa[2]][2] == "calls" and 0.5 < rows[fa[2]][5] < 1.0


def test_toml_text_is_the_cli_subset():
    text = cross_match.toml_text(
        [{"addr": 0x10, "name": "gfx_a", "kind": "function", "note": 'a "b" */', "source": "s"}]
    )
    assert "note = \"a 'b' * /\"" in text and "addr = 0x00000010" in text
