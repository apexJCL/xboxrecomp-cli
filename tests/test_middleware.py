"""[[pipeline.middleware]]: third-party ranges whose functions carry a
prefix, in derive's names, in the symbol stage's placeholders and in
gen_diff's fold.

  uv run pytest tests/test_middleware.py
"""

import json

import pytest
from test_derive_names import fn, game
from test_gen_diff import tree
from test_manifest import MINIMAL, parse

from xboxrecomp_cli import derive_names as dn
from xboxrecomp_cli import gen_diff, manifest, middleware, symbols
from xboxrecomp_cli.host import CliError

CRI = [
    {
        "prefix": "cri",
        "ranges": [[0x2000, 0x3000]],
        "sections": ["PSFD_I"],
        "own": ["ADX", "SJ", "mw"],
    }
]


def test_rule():
    r = middleware.Rule(CRI)
    assert r and not middleware.Rule([])
    assert r.prefix(0x2000) == "cri" and r.prefix(0x2FFF) == "cri"
    assert r.prefix(0x3000) is None and r.prefix(0x1FFF) is None
    assert r.prefix(0x9000, "PSFD_I") == "cri"
    # The library's own spelling marks itself; any other name gets the
    # prefix, never twice, and outside a range never.
    assert r.name("ADXT_Create", 0x2100) == "ADXT_Create"
    assert r.name("mwRnaCreate_thunk", 0x9000, "PSFD_I") == "mwRnaCreate_thunk"
    assert r.name("xapi_close_handle_wrap", 0x2100) == "cri_xapi_close_handle_wrap"
    assert r.name("cri_snd_server", 0x2100) == "cri_snd_server"
    assert r.name("gfx_draw", 0x1000) == "gfx_draw"
    assert middleware.Rule([dict(CRI[0], own=[])]).name("ADXT_Create", 0x2100) == (
        "cri_ADXT_Create"
    )
    assert r.placeholder(0x2100) == "cri_00002100" and r.placeholder(0x1000) is None
    assert r.key() == "cri:00002000-00003000,cri:PSFD_I"


@pytest.mark.parametrize(
    "rows, error",
    [
        ([{"prefix": "CRI", "ranges": [[1, 2]]}], "prefix: a lower-case word"),
        ([{"prefix": "sub", "ranges": [[1, 2]]}], "generated names' own"),
        ([{"prefix": "cri"}], "needs ranges or sections"),
        ([{"prefix": "cri", "ranges": [[2, 1]]}], r"ranges\[0\]: \[start, end\]"),
        ([{"prefix": "cri", "ranges": [[1]]}], r"ranges\[0\]"),
        ([{"prefix": "cri", "ranges": [[1, 9]]}, {"prefix": "x", "ranges": [[5, 6]]}], "overlaps"),
        ([{"prefix": "cri", "sections": [""]}], "sections: a list of section names"),
        ([{"prefix": "cri", "ranges": [[1, 2]], "end": 3}], "unknown key end"),
        ([{"prefix": "cri", "ranges": [[1, 2]], "own": ["ADXT_", ""]}], "own: a list"),
        ([{"prefix": "cri", "ranges": [[1, 2]], "own": "ADXT_"}], "own: a list"),
    ],
)
def test_check_refuses(rows, error):
    errors = middleware.check(rows)
    assert len(errors) == 1 and __import__("re").search(error, errors[0]), errors


def test_manifest_key():
    text = MINIMAL + (
        '[[pipeline.middleware]]\nprefix = "cri"\nnote = "CRI ADX and Sofdec"\n'
        "ranges = [[0x2000, 0x3000]]\n"
    )
    m = parse(text)
    assert m["pipeline"]["middleware"][0]["ranges"] == [[0x2000, 0x3000]]
    assert parse(MINIMAL)["pipeline"]["middleware"] == []
    with pytest.raises(manifest.ManifestError, match="pipeline.middleware"):
        parse(text.replace("0x3000", "0x1000"))


def test_derive_prefixes_names_in_a_range(tmp_path):
    funcs = [
        fn(0x1000, 0x1100),  # quotes ADXT_Stop: outside the range
        fn(0x2000, 0x2100),
        fn(0x2100, 0x2105, ninsn=1),  # jmp 0x2000
        fn(0x2200, 0x2300),
        fn(0x2300, 0x2400, name="cri_svm_old"),  # a hand name, prefixed
        fn(0x2400, 0x2500, name="xapi_close"),  # an XDK name in the range
        fn(0x2500, 0x2505, ninsn=1),  # jmp 0x2400
    ]
    strings = [
        ("E02080804 ADXT_Create: parameter error", 0x2010),
        # The hand map calls the function cri_svm_old: a caller quoting
        # svm_old is not a second svm_old.
        ("E0301 svm_old: bad", 0x1010),
        ("E0302 svm_old: bad", 0x2210),
    ]
    xrefs = [(0x2100, 0x2000, "jump"), (0x2500, 0x2400, "jump")]
    g = game(tmp_path, "g", funcs, strings, xrefs=xrefs)
    g.rule = middleware.Rule(CRI)
    dn.derive([g])
    # The library's own names stay bare; a name from outside it is prefixed.
    assert g.name(0x2000) == ("ADXT_Create", "exact")
    assert g.name(0x2100) == ("ADXT_Create_thunk", "exact")
    assert g.name(0x2500) == ("cri_xapi_close_thunk", "exact")
    assert g.name(0x1000) == (None, None) and g.name(0x2200) == (None, None)
    # A guess keeps its suffix.
    assert g.add(0x2200, "SJ_Thing", "guess", "cross", "x", "s")
    assert g.name(0x2200) == ("SJ_Thing_guess", "guess")


def test_apply_names_placeholders(tmp_path):
    p = tmp_path / "functions.json"
    p.write_text(
        json.dumps(
            [
                {"start": "0x00001000", "name": "sub_00001000", "section": ".text"},
                {"start": "0x00002000", "name": "sub_00002000", "section": ".text"},
                {"start": "0x00002100", "name": "sub_00002100", "section": ".text"},
                {"start": "0x00002200", "name": "lib_ghidra", "section": ".text"},
                {"start": "0x00009000", "name": "sub_00009000", "section": "PSFD_I"},
            ]
        )
    )
    rows = [{"addr": 0x2100, "name": "ADXT_Create", "kind": "function"}]
    rule = middleware.Rule(CRI)
    renamed, _kept, _absent, ph = symbols.apply_names(str(p), rows, rule)
    assert renamed == [0x2100] and ph == [0x2000, 0x9000]
    got = {e["start"]: e["name"] for e in json.loads(p.read_text())}
    assert got == {
        "0x00001000": "sub_00001000",
        "0x00002000": "cri_00002000",
        "0x00002100": "ADXT_Create",
        "0x00002200": "lib_ghidra",
        "0x00009000": "cri_00009000",
    }
    # A rerun without the rule puts sub_ back, as for a dropped map name.
    symbols.apply_names(str(p), rows)
    got = {e["start"]: e["name"] for e in json.loads(p.read_text())}
    assert got["0x00002000"] == "sub_00002000" and got["0x00009000"] == "sub_00009000"


def test_map_may_not_give_a_placeholder_name(tmp_path):
    p = tmp_path / "functions.json"
    p.write_text(json.dumps([{"start": "0x00002100", "name": "sub_00002100"}]))
    rule = middleware.Rule(CRI)
    rows = [{"addr": 0x2100, "name": "cri_00002100", "kind": "function"}]
    with pytest.raises(CliError, match="placeholder's name.*cri_00002100"):
        symbols.apply_names(str(p), rows, rule)
    # Another prefix's shape, or a longer name, is a name like any other.
    assert rule.placeholder_names(["snd_00002100", "cri_00002100_x", "cri_snd"]) == []
    assert middleware.Rule([]).placeholder_names(["cri_00002100"]) == []


def test_gen_diff_folds_placeholders(tmp_path):
    old = tree(tmp_path, "old", {"a.c": "void sub_00002000(void) { sub_00002000_gen(); }\n"})
    new = tree(tmp_path, "new", {"a.c": "void cri_00002000(void) { cri_00002000_gen(); }\n"})
    assert gen_diff.compare(old, new, gen_diff.renames([])) != []
    assert gen_diff.compare(old, new, gen_diff.renames([], ["cri"])) == []
    # Only the prefix given, and only an address.
    names = gen_diff.renames([], ["cri"])
    assert "cri_ADXT_Create" not in names and "snd_00002000" not in names


def test_pipeline_key_and_placeholders_without_a_map(d):
    from test_cli import fake_tree, write

    from xboxrecomp_cli import host, pipeline

    with fake_tree(d) as (root, _tk):
        assert pipeline.symbols_cmds() == []
        m = host.g().m
        m["pipeline"]["middleware"] = CRI
        manifest.use(manifest.Game(root, m))
        # The prefixes rename functions: they are part of the key.
        assert pipeline.symbols_cmds()[0][2][-1] == "middleware=cri:00002000-00003000,cri:PSFD_I"
        G = host.g()
        fj = G.out + "/disasm/functions.json"
        write(fj, json.dumps([{"start": "0x00002000", "name": "sub_00002000"}]))
        pipeline.apply_symbols()
        assert json.loads(open(fj, encoding="utf-8").read())[0]["name"] == "cri_00002000"
        # Dropping the table with no names file still puts sub_ back.
        m["pipeline"]["middleware"] = []
        manifest.use(manifest.Game(root, m))
        pipeline.apply_symbols()
        assert json.loads(open(fj, encoding="utf-8").read())[0]["name"] == "sub_00002000"
