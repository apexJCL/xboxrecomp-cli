"""derive_names: names from strings, thunks, entries, wrappers, tables and
another game, each with a tier; the derive command and the pipeline layer.

uv run pytest tests/test_derive_names.py
"""

import json
import os
import struct
import types

from test_cli import fake_tree, raises, write
from test_xdklib import FUNCS, xbe_image

from xboxrecomp_cli import derive_names as dn
from xboxrecomp_cli import host, manifest, names, pipeline, symbols


def fn(va, end, name=None, method="call_target", ninsn=5):
    return {
        "start": "0x%08X" % va,
        "end": "0x%08X" % end,
        "size": end - va,
        "name": name or "sub_%08X" % va,
        "section": ".text",
        "detection_method": method,
        "num_instructions": ninsn,
        "calls_to": [],
        "called_by": [],
    }


def game(tmp_path, label, funcs, strings=(), xrefs=(), maps=""):
    d = tmp_path / label
    d.mkdir()
    (d / "functions.json").write_text(json.dumps(funcs))
    (d / "strings.json").write_text(
        json.dumps(
            [
                {
                    "address": "0x%08X" % (0x50000 + i),
                    "string": s,
                    "referenced_from": ["0x%08X" % r],
                }
                for i, (s, r) in enumerate(strings)
            ]
        )
    )
    (d / "xrefs.json").write_text(
        json.dumps([{"from": "0x%08X" % a, "to": "0x%08X" % b, "type": t} for a, b, t in xrefs])
    )
    paths = []
    if maps:
        (d / "map.toml").write_text(maps)
        paths.append(str(d / "map.toml"))
    g = dn.Game(label, str(d / "none.xbe"), str(d), paths)
    g._xbe = (0x10000, 0x10000, [])  # no data sections: no tables
    return g


def test_string_tokens():
    tok = dn.string_token
    assert tok("E02080804 ADXT_Create: parameter error") == "ADXT_Create"
    assert tok("E1122604 mwSfdPause; handle is invalid.") == "mwSfdPause"
    assert tok("1071201:SVM_SetCbSvrId:illegal id") == "SVM_SetCbSvrId"
    assert tok("E1212:mwlRnaStartTrans rna->sj=NULL") == "mwlRnaStartTrans"
    assert tok("cvFsClose #1:handle error") == "cvFsClose"
    assert tok("E9040822:'adxf' is NULL.(ADXF_Stop)") == "ADXF_Stop"
    assert tok("E1221:Illigal parameter(MAXNCH) in mwSndOpenPort") == "mwSndOpenPort"
    assert tok("E8101201 adxt_trap_entry: not enough data") == "adxt_trap_entry"
    # The callee that failed, a variable, a plain word: never a name.
    assert tok("E1234:IDirectSoundBuffer_Lock return error") is None
    assert tok("E301273 : chroma_format is invalid.") is None
    assert tok("E1205:Illegal parameter (MWRNA=NULL)") is None
    assert tok("E0092912:handl is null.") is None
    assert tok("media\\se\\se_hub.bin") is None


def test_strings_pass_claims_and_entries(tmp_path):
    funcs = [
        fn(0x1000, 0x1100),
        fn(0x1100, 0x1200),
        fn(0x1200, 0x1300),
        fn(0x1300, 0x1400),
        # A tail-jump entry inside 0x1300's body: its strings are 0x1300's.
        fn(0x1380, 0x1390, method="tail_jump_alias", ninsn=2),
        fn(0x1400, 0x1500, name="cvFsOpen"),
    ]
    strings = [
        ("E02080804 ADXT_Create: parameter error", 0x1010),
        ("E03100801 ADXT_Create: Too many handles.", 0x1020),
        # Two functions name one identifier: neither is proven.
        ("E1001 mwSndPlay: x", 0x1110),
        ("E1002 mwSndPlay: y", 0x1210),
        ("E0301 ADXT_Stop: bad", 0x1384),
        # A name a function already has is that function's callee.
        ("cvFsOpen #5:vtbl error", 0x1310),
    ]
    g = game(tmp_path, "g", funcs, strings)
    assert dn.pass_strings(g) == 2
    assert g.name(0x1000) == ("ADXT_Create", "exact")
    assert g.name(0x1100) == (None, None) and g.name(0x1200) == (None, None)
    assert g.name(0x1300) == ("ADXT_Stop", "exact")
    assert g.derived[0x1300]["source"] == "derive-names strings"


def test_thunks_aliases_wraps_and_tiers(tmp_path):
    funcs = [
        fn(0x1000, 0x1100, name="gfx_draw"),
        fn(0x1100, 0x1105, ninsn=1),  # jmp gfx_draw
        fn(0x1040, 0x1050, method="tail_jump_alias", ninsn=3),
        fn(0x1200, 0x1220, ninsn=6),  # only calls gfx_draw
        fn(0x1300, 0x1320, ninsn=6),  # calls gfx_draw, reads data
        fn(0x1400, 0x1405, ninsn=1),  # jmp to a guess
        fn(0x1500, 0x1600),
    ]
    xrefs = [
        (0x1100, 0x1000, "jump"),
        (0x1205, 0x1000, "call"),
        (0x1305, 0x1000, "call"),
        (0x1302, 0x9000, "data_read"),
        (0x1400, 0x1500, "jump"),
    ]
    g = game(tmp_path, "g", funcs, xrefs=xrefs)
    assert g.add(0x1500, "snd_mix", "guess", "cross", "a guess", "s")
    assert g.name(0x1500) == ("snd_mix_guess", "guess")
    assert g.derived[0x1500]["note"] == "guess: a guess"
    dn.derive([g])
    assert g.name(0x1100) == ("gfx_draw_thunk", "exact")
    assert g.name(0x1040) == ("gfx_draw_at_40", "exact")
    assert g.name(0x1200) == ("gfx_draw_wrap", "likely")
    assert g.derived[0x1200]["note"].startswith("likely: only calls gfx_draw")
    assert g.name(0x1300) == (None, None)
    # Built from a guess: a guess, the suffix once, at the end.
    assert g.name(0x1400) == ("snd_mix_thunk_guess", "guess")


def test_hand_tiers_carry_to_derived_names(tmp_path):
    # A likely hand name hands on likely names, a guess hand name guesses,
    # in this game and across to the other one.
    row = '[[symbol]]\naddr = 0x%08X\nname = "%s"\nkind = "function"\ntier = "%s"\n'
    maps = row % (0x1000, "gfx_blit", "likely") + row % (0x1200, "snd_tick_guess", "guess")
    a = game(
        tmp_path,
        "a",
        [
            fn(0x1000, 0x1100, name="gfx_blit"),
            fn(0x1040, 0x1050, method="tail_jump_alias", ninsn=3),
            fn(0x1100, 0x1105, ninsn=1),  # jmp gfx_blit
            fn(0x1200, 0x1300, name="snd_tick_guess"),
            fn(0x1300, 0x1305, ninsn=1),  # jmp snd_tick_guess
        ],
        xrefs=[(0x1100, 0x1000, "jump"), (0x1300, 0x1200, "jump")],
        maps=maps,
    )
    b = game(tmp_path, "b", [fn(0x2000, 0x2100)])
    assert a.name(0x1000) == ("gfx_blit", "likely")
    cross = FakeCross([(0x1000, 0x2000, "exact", 256, 256, 1.0, "high")])
    dn.derive([a, b], cross)
    assert a.name(0x1100) == ("gfx_blit_thunk", "likely")
    assert a.name(0x1040) == ("gfx_blit_at_40", "likely")
    assert a.derived[0x1100]["note"].startswith("likely: ")
    assert a.name(0x1300) == ("snd_tick_thunk_guess", "guess")
    assert b.name(0x2000) == ("gfx_blit", "likely")


def test_names_files_marks_are_not_analysis_names(tmp_path):
    # analyze wrote an earlier derive's name into functions.json: a rerun
    # must not take it for a name the game has.
    f = fn(0x1100, 0x1105, name="gfx_draw_thunk", ninsn=1)
    f["symbol_name"] = "gfx_draw_thunk"
    g = game(
        tmp_path, "g", [fn(0x1000, 0x1100, name="gfx_draw"), f], xrefs=[(0x1100, 0x1000, "jump")]
    )
    dn.derive([g])
    assert g.derived[0x1100]["name"] == "gfx_draw_thunk"


def test_add_refuses_taken_reserved_and_named(tmp_path):
    maps = '[[symbol]]\naddr = 0x00001100\nname = "lib_hle"\nkind = "function"\nin_gen = false\n'
    g = game(tmp_path, "g", [fn(0x1000, 0x1100, name="gfx_a"), fn(0x1100, 0x1200)], maps=maps)
    # An in_gen = false function's address is still taken.
    assert not g.add(0x1100, "gfx_b", "exact", "x", "", "s")
    assert not g.add(0x1000, "gfx_c", "exact", "x", "", "s")
    g2 = game(tmp_path, "h", [fn(0x1000, 0x1100), fn(0x1100, 0x1200)])
    assert not g2.add(0x1000, "read", "exact", "x", "", "s")
    assert not g2.add(0x1000, "sub_00001000", "exact", "x", "", "s")
    assert g2.add(0x1000, "gfx_c", "exact", "x", "", "s")
    assert not g2.add(0x1100, "gfx_c", "exact", "x", "", "s")


def test_tables(tmp_path):
    maps = '[[symbol]]\naddr = 0x00020000\nname = "evt_handlers"\nkind = "global"\n'
    g = game(tmp_path, "g", [fn(0x1000, 0x1010), fn(0x1010, 0x1020), fn(0x1020, 0x1030)], maps=maps)
    data = struct.pack("<5I", 0x1000, 0x1010, 0x1020, 0, 0x1000)
    g._xbe = (0x10000, 0x20000, [(".text", 0x1000, b"\xcc" * 0x30), (".data", 0x20000, data)])
    assert dn.pass_tables(g) == 3
    assert g.name(0x1010) == ("evt_handlers_1", "exact")


class FakeCross:
    def __init__(self, rows):
        self.rows = rows


def test_cross_carries_both_ways_by_tier(tmp_path):
    a = game(
        tmp_path,
        "a",
        [
            fn(0x1000, 0x1100, name="stage_load"),
            fn(0x1100, 0x1200),
            fn(0x1200, 0x1300, name="atexit_00001200"),
            fn(0x1300, 0x1400),
            fn(0x1400, 0x1405, ninsn=1),
            fn(0x1500, 0x1600, name="inc"),
            fn(0x1600, 0x1700, name="write_char"),
        ],
        xrefs=[(0x1400, 0x1000, "jump")],
    )
    b = game(
        tmp_path,
        "b",
        [
            fn(0x2000, 0x2100),
            fn(0x2100, 0x2200, name="menu_open"),
            fn(0x2200, 0x2300),
            fn(0x2300, 0x2400),
            fn(0x2400, 0x2405, ninsn=1),
            fn(0x2500, 0x2600),
            fn(0x2600, 0x2700),
        ],
    )
    cross = FakeCross(
        [
            (0x1000, 0x2000, "exact", 256, 256, 1.0, "high"),
            (0x1100, 0x2100, "calls", 200, 210, 0.93, "high"),
            (0x1200, 0x2200, "exact", 64, 64, 1.0, "high"),
            (0x1300, 0x2300, "order", 100, 100, 0.65, "medium"),
            (0x1400, 0x2400, "exact", 5, 5, 1.0, "medium"),
            (0x1500, 0x2500, "exact", 64, 64, 1.0, "high"),
            (0x1600, 0x2600, "exact", 64, 64, 1.0, "high"),
        ]
    )
    a.add(0x1300, "snd_poll", "likely", "strings", "n", "s")
    # Map names and derived names cross; analysis labels stay home.
    a.mapped |= {0x1000, 0x1200}
    b.mapped |= {0x2100}
    dn.derive([a, b], cross)
    assert b.name(0x2000) == ("stage_load", "exact")
    assert a.name(0x1100) == ("menu_open", "likely")
    # A name that ends in its own address gets the other game's.
    assert b.name(0x2200) == ("atexit_00002200", "exact")
    assert b.name(0x2300) == ("snd_poll_guess", "guess")
    # The thunk name is not carried; b works out its own (none: no jmp).
    assert a.name(0x1400) == ("stage_load_thunk", "exact")
    assert b.name(0x2400) == (None, None)
    assert b.derived[0x2000]["source"] == "derive-names cross a 0x00001000"
    assert b.name(0x2500) == (None, None)
    assert b.name(0x2600) == ("write_char", "exact")


def test_render_is_a_symbol_map(tmp_path):
    g = game(tmp_path, "g", [fn(0x1000, 0x1100), fn(0x1100, 0x1200)])
    g.add(0x1000, "ADXT_Create", "exact", "strings", 'a "b"', "derive-names strings")
    g.add(0x1100, "snd_x", "guess", "cross", "c", "s")
    p = tmp_path / "out.toml"
    p.write_text(dn.render(g, None, "config/symbols.derived.toml"))
    rows = symbols.load(str(p))
    assert [(r["name"], r["tier"]) for r in rows] == [
        ("ADXT_Create", "exact"),
        ("snd_x_guess", "guess"),
    ]
    assert "2 rows: 1 exact, 1 guess" in p.read_text()


def test_call_sequences_pair_inside_changed_functions():
    class Rel:
        def __init__(self, calls):
            self.calls = calls
            self.by_start = {va: va for va in calls} | {c: c for cs in calls.values() for c in cs}

        def masked(self, start):
            return b"", [
                types.SimpleNamespace(kind="call", va=c) for c in self.calls.get(start, [])
            ]

    class M:
        def __init__(self):
            self.ref = Rel({0x100: [0x200, 0x300, 0x400, 0x500]})
            self.other = Rel({0x1100: [0x1200, 0x1250, 0x1300, 0x1400, 0x1500]})
            self.fn, self.rev = {0x100: 0x1100, 0x200: 0x1200, 0x500: 0x1500}, {}
            self.rev = {v: k for k, v in self.fn.items()}

        def plausible(self, a, b):
            return True

        def pair(self, a, b, how):
            self.fn[a], self.rev[b] = b, a
            return True

    m = M()
    # 0x300/0x400 against 0x1250/0x1300/0x1400: unequal runs pair nothing.
    assert dn.call_sequences(m) == 0
    m.other.calls[0x1100] = [0x1200, 0x1300, 0x1400, 0x1500]
    m.other.by_start.pop(0x1250)
    assert dn.call_sequences(m) == 2
    assert m.fn[0x300] == 0x1300 and m.fn[0x400] == 0x1400


# ── the command and the pipeline ────────────────────────────────────────


def with_derived(root):
    G = host.g()
    write(
        os.path.join(root, "config", "symbols.toml"),
        '[[symbol]]\naddr = 0x00011040\nname = "dev_beta"\nkind = "function"\n',
    )
    m = G.m
    m["pipeline"]["symbols"] = "config/symbols.toml"
    m["pipeline"]["names"] = "config/symbols.toml"
    m["pipeline"]["derived_symbols"] = "config/symbols.derived.toml"
    manifest.use(manifest.Game(root, m))
    G = host.g()
    with open(G.xbe, "wb") as f:
        f.write(xbe_image())
    funcs = [
        {
            "start": "0x%08X" % va,
            "end": "0x%08X" % (va + 0x40),
            "name": n,
            "section": ".text",
            "detection_method": "call_target",
            "num_instructions": 1 if va == 0x11080 else 9,
        }
        for va, n in FUNCS.items()
    ]
    disasm = os.path.join(G.out, "disasm")
    write(os.path.join(disasm, "functions.json"), json.dumps(funcs))
    # sub_00011080 is one jmp to dev_beta.
    write(
        os.path.join(disasm, "xrefs.json"),
        json.dumps([{"from": "0x00011080", "to": "0x00011040", "type": "jump"}]),
    )
    write(os.path.join(disasm, "strings.json"), "[]")
    return G


def test_command_writes_checks_and_ranks_last(d):
    with fake_tree(d) as (root, _tk):
        G = with_derived(root)
        a = types.SimpleNamespace(peer=None, check=False)
        dn.run(a)
        rows = symbols.load_imported(G.derived_symbols)
        assert [(r["addr"], r["name"], r["tier"]) for r in rows] == [
            (0x11080, "dev_beta_thunk", "exact")
        ]
        got = {e["name"]: e["addr"] for e in pipeline.symbol_entries()}
        assert got["dev_beta"] == 0x11040 and got["dev_beta_thunk"] == 0x11080
        # A hand name at the same address wins; the derived row drops out.
        write(
            G.symbols,
            open(G.symbols, encoding="utf-8").read()
            + '\n[[symbol]]\naddr = 0x00011080\nname = "dev_jump"\nkind = "function"\n',
        )
        got = {e["name"]: e["addr"] for e in pipeline.symbol_entries()}
        assert got["dev_jump"] == 0x11080 and "dev_beta_thunk" not in got
        # derive's names are not port names.
        write(G.symbols, '[[symbol]]\naddr = 0x00011040\nname = "dev_beta"\nkind = "function"\n')
        assert "dev_beta_thunk" not in {r["name"] for r in names.game_rows(G)}
        a.check = True
        dn.run(a)
        text = open(G.derived_symbols, encoding="utf-8").read()
        write(G.derived_symbols, text + "# edit\n")
        raises(dn.run, a, match="not what derive writes now")
        G.m["pipeline"]["derived_symbols"] = ""
        manifest.use(manifest.Game(root, G.m))
        raises(dn.run, a, match="derived_symbols")


def test_missing_derived_file(d):
    with fake_tree(d) as (root, _tk):
        with_derived(root)
        raises(pipeline.symbol_entries, match="derive writes it")
