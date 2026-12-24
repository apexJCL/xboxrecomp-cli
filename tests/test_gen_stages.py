"""Stage-scoped regeneration: the generation key's groups, the stages a
change reruns (pipeline.gen_plan), the gen/ a partial rerun leaves being
the one a full analyze and recomp give, the slot file kept when its bytes
do not change, and ccache, off by default.

The tools are fakes whose outputs are a function of what they read, so a
stage that reads something a partial rerun did not refresh would show in
gen/.

  uv run pytest tests/test_gen_stages.py
"""

import hashlib
import json
import os

import pytest
from test_cli import fake_tree, write
from test_hooks import BASE, CALLERS, FUNCS, edit_toml, listing, runtime_header, use_mods

from xboxrecomp_cli import build, host, pipeline, toolkit
from xboxrecomp_cli import package as pkg
from xboxrecomp_cli.host import CliError


def _read(p):
    try:
        with open(p, "rb") as f:
            return f.read()
    except OSError:
        return b"absent"


def _h(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(p if isinstance(p, bytes) else p.encode())
        h.update(b"\0")
    return h.hexdigest()


def _put(path, text):
    """Write only when the bytes differ, as the translator's split writer."""
    if _read(path) != text.encode():
        write(path, text)


def _arg(args, flag):
    return args[args.index(flag) + 1] if flag in args else ""


def fake_tools(cmds):
    G = host.g()
    for _kind, what, args in cmds:
        if what == "xbe_parser":
            _put(_arg(args, "--json"), _h(_read(G.xbe)))
        elif what == "disasm":
            listing(os.path.dirname(_arg(args, "-o")), FUNCS, CALLERS)
            # One function disasm could not name, for the symbol map.
            funcs = os.path.join(_arg(args, "-o"), "functions.json")
            table = json.loads(_read(funcs))
            table[0]["name"] = "sub_%08X" % BASE
            write(funcs, json.dumps(table))
            seeds = [_read(args[i + 1]) for i, a in enumerate(args) if a == "--seed-functions"]
            _put(os.path.join(_arg(args, "-o"), "seeds.txt"), _h(*seeds))
        elif what == "func_id":
            _put(os.path.join(_arg(args, "-o"), "ids.json"), _h(_read(_arg(args, "--functions"))))
        elif what == "abi_analysis":
            funcs = os.path.join(_arg(args, "--disasm-dir"), "functions.json")
            ids = os.path.join(_arg(args, "--func-id-dir"), "ids.json")
            _put(
                os.path.join(_arg(args, "--output-dir"), "abi_functions.json"),
                _h(_read(funcs), _read(ids)),
            )
        elif what == "recomp":
            gen = _arg(args, "--gen-dir")
            funcs = os.path.join(_arg(args, "--disasm-dir"), "functions.json")
            abi = os.path.join(_arg(args, "--abi-dir"), "abi_functions.json")
            argv = pipeline._placeholders(json.dumps([a for a in args if a != "-v"]))
            # One chunk per input, so a stale one shows by name.
            _put(os.path.join(gen, "recomp_0000.c"), "/* %s */\n" % _h(argv))
            _put(os.path.join(gen, "recomp_0001.c"), "/* %s */\n" % _h(_read(funcs), _read(abi)))
            _put(
                os.path.join(gen, "recomp_0002.c"),
                "/* %s */\n" % _h(_read(_arg(args, "--exclude-manual"))),
            )
            _put(
                os.path.join(gen, "recomp_0003.c"), "/* %s */\n" % _h(_read(_arg(args, "--names")))
            )
            # Annotated by a symbol map: a function's name lands in gen/.
            names = sorted(e["name"] for e in json.loads(_read(funcs)))
            _put(os.path.join(gen, "recomp_funcs.h"), "".join("// %s\n" % n for n in names))
        elif os.path.basename(what) == "merge_names.py":
            # Ghidra's names onto the starts it names, as --apply does.
            funcs = _arg(args, "--functions-json")
            export = json.loads(_read(os.path.join(_arg(args, "--export-dir"), "functions.json")))
            table = json.loads(_read(funcs))
            for e in table:
                e["name"] = export.get(e["start"], e["name"])
            write(funcs, json.dumps(table))
        elif what in G.names_hooks:
            # A game's names hook: a name the host's libc owns is renamed.
            table = json.loads(_read(args[0]))
            for e in table:
                if e["name"] == "fileno":
                    e["name"] = "fileno_game"
            write(args[0], json.dumps(table))
        else:
            raise AssertionError("no fake for %s" % what)


@pytest.fixture
def tools(monkeypatch):
    monkeypatch.setattr(pipeline, "run_cmds", fake_tools)
    pipeline._flag_probe.clear()
    yield
    pipeline._flag_probe.clear()


def snapshot(G):
    """gen/ and the analysis as {path: bytes}: what a rerun leaves."""
    out = {}
    for top in (G.gen, G.out):
        for dirpath, _dirs, files in os.walk(top):
            for n in files:
                p = os.path.join(dirpath, n)
                out[os.path.relpath(p, G.root)] = _read(p)
    return out


def mtimes(G):
    return {n: os.stat(os.path.join(G.gen, n)).st_mtime_ns for n in sorted(os.listdir(G.gen))}


def regenerate():
    steps, why = pipeline.gen_plan()
    pipeline.regenerate(steps)
    assert pipeline.gen_plan() == ([], [])
    return steps, why


def partial_equals_full(G):
    """Run what gen_plan plans, then a full analyze and recomp of the same
    inputs: the trees must match byte for byte. Returns the steps."""
    steps, _ = pipeline.gen_plan()
    pipeline.regenerate(steps)
    partial = snapshot(G)
    pipeline.regenerate(pipeline.full_steps())
    assert snapshot(G) == partial
    return steps


FULL = ["parse", "disasm", "funcid", "abi", "names"]


def test_hooks_only_change(d, tools):
    with fake_tree(d) as (root, tk):
        runtime_header(tk)
        G = use_mods(root, '[mods]\nhook_functions = ["0x00011020"]')
        steps, why = regenerate()
        assert steps == FULL + ["hooks", "recomp"] and why == ["no key"]
        G = edit_toml(root, '["0x00011020"]', '["0x00011020", "0x00011010"]')
        steps, why = pipeline.gen_plan()
        assert steps == ["hooks", "recomp"] and why == ["game.toml [mods] changed"]
        assert pipeline.gen_stale_reasons() == why
        assert partial_equals_full(G) == ["hooks", "recomp"]
        assert b"sub_00011010" in snapshot(G)["src/recomp/gen/recomp_hook_slots.c"]


def test_first_hook_slot(d, tools):
    """No slot to one: hooks and recomp, not the analysis, though recomp's
    --exclude-manual moves from the manual file to the scan file."""
    with fake_tree(d) as (root, tk):
        runtime_header(tk)
        G = host.g()
        regenerate()
        argv = pipeline.group_argv()
        G = use_mods(root, '[mods]\nhook_functions = ["0x00011010"]')
        assert "exclude_manual.c" in json.dumps(pipeline.recomp_cmds())
        assert pipeline.group_argv()["recomp"] == argv["recomp"]
        steps, why = pipeline.gen_plan()
        assert steps == ["hooks", "recomp"], why
        assert partial_equals_full(G) == ["hooks", "recomp"]
        # And back: the last slot gone reruns recomp, which drops the file.
        G = edit_toml(root, '["0x00011010"]', "[]")
        # The manual file left the hooks group, but did not change.
        assert pipeline.gen_plan() == (
            ["recomp"],
            [
                "config/hook_functions.json changed",
                "game.toml [mods] changed",
                "stage commands changed",
            ],
        )
        assert partial_equals_full(G) == ["recomp"]
        assert not os.path.exists(os.path.join(G.gen, "recomp_hook_slots.c"))


NAMES = """
[[name]]
name = "hook_me"
kind = "function"
addr = 0x%08X
""" % (BASE + 0x10)


def with_port_names(root, text=NAMES):
    """config/names.toml, named in game.toml (use_mods reloads it), and a
    toolkit whose recomp takes --names."""
    write(os.path.join(root, "config", "names.toml"), text)
    flag = 'parser.add_argument("--names", metavar="JSON")\n'
    write(os.path.join(toolkit.toolkit_dir(), "tools", "recomp", "names_flag.py"), flag)
    pipeline._flag_probe.clear()
    if host.g().m["pipeline"]["names"]:
        return use_mods(root, "")
    return edit_toml(root, "[pipeline]\n", '[pipeline]\nnames = "config/names.toml"\n')


def test_names_only_change(d, tools):
    """A [[name]] row: hooks (a name: entry resolves through the names)
    and recomp, not the names stage nor the analysis."""
    with fake_tree(d) as (root, tk):
        runtime_header(tk)
        with_port_names(root)
        G = use_mods(root, '[mods]\nhook_functions = ["name:hook_me"]')
        regenerate()
        G = with_port_names(
            root, NAMES + '\n[[name]]\nname = "more"\nkind = "global"\naddr = 0x9\n'
        )
        steps, why = pipeline.gen_plan()
        assert steps == ["hooks", "recomp"] and why == ["config/names.toml changed"]
        assert partial_equals_full(G) == ["hooks", "recomp"]
        # Without a name: entry, recomp alone.
        edit_toml(root, '["name:hook_me"]', '["0x00011010"]')
        regenerate()
        G = with_port_names(root, NAMES + "\n# edit\n")
        assert pipeline.gen_plan()[0] == ["recomp"]
        assert partial_equals_full(G) == ["recomp"]


def test_seeds_by_name_put_the_names_in_the_analysis(d, tools):
    with fake_tree(d) as (root, _tk):
        G = with_port_names(root)
        write(G.seeds[0], json.dumps([{"name": "hook_me"}]))
        regenerate()
        with_port_names(root, NAMES + "\n# edit\n")
        assert pipeline.gen_plan()[0] == FULL + ["recomp"]


MAP = (
    """
[[symbol]]
addr = 0x%08X
name = "menu_main"
kind = "function"
"""
    % BASE
)


def with_map(root, text=MAP):
    write(os.path.join(root, "config", "symbols.toml"), text)
    if host.g().m["pipeline"]["symbols"]:
        return use_mods(root, "")
    return edit_toml(root, "[pipeline]\n", '[pipeline]\nsymbols = "config/symbols.toml"\n')


def test_symbol_map_change(d, tools):
    """The map: recomp alone, which applies it again. A map dropped:
    everything, since only a fresh disasm takes its names out of
    functions.json."""
    with fake_tree(d) as (root, _tk):
        G = with_map(root)
        regenerate()
        assert b"// menu_main\n" in snapshot(G)["src/recomp/gen/recomp_funcs.h"]
        G = with_map(root, MAP.replace("menu_main", "t"))
        steps, why = pipeline.gen_plan()
        assert steps == ["recomp"] and why == ["config/symbols.toml changed"]
        assert partial_equals_full(G) == ["recomp"]
        assert b"// t\n" in snapshot(G)["src/recomp/gen/recomp_funcs.h"]
        edit_toml(root, 'symbols = "config/symbols.toml"\n', "")
        assert pipeline.gen_plan()[0] == FULL + ["recomp"]


def test_symbol_map_edit_with_ghidra_and_a_names_hook(d, tools):
    """A Ghidra export and a names hook that renames a name the game
    reserves and the map gives (one past the CLI's own baseline): merge_names and the hook rerun over a functions.json that
    holds the map's names would keep the hook's name; recomp alone gives
    what a full run does."""
    with fake_tree(d) as (root, _tk):
        G = host.g()
        write(G.ghidra_export, json.dumps({"0x%08X" % (BASE + 0x20): "flt_ghidra"}))
        G = with_map(root, MAP.replace("menu_main", "fileno"))
        regenerate()
        h = snapshot(G)["src/recomp/gen/recomp_funcs.h"]
        assert b"// fileno\n" in h and b"// flt_ghidra\n" in h
        G = with_map(root, MAP.replace("menu_main", "fileno") + "note = 'edited'\n")
        assert pipeline.gen_plan() == (["recomp"], ["config/symbols.toml changed"])
        assert partial_equals_full(G) == ["recomp"]
        assert b"// fileno\n" in snapshot(G)["src/recomp/gen/recomp_funcs.h"]


def test_manual_file_with_slots(d, tools):
    """The slots are checked against the manual file: an edit there with
    slots reruns hooks and recomp; without slots, recomp alone."""
    with fake_tree(d) as (root, tk):
        runtime_header(tk)
        G = host.g()
        regenerate()
        write(G.recomp_manual, "/* edited */")
        assert pipeline.gen_plan() == (["recomp"], ["src/recomp_manual.c changed"])
        assert partial_equals_full(G) == ["recomp"]
        G = use_mods(root, '[mods]\nhook_functions = ["0x00011020"]')
        regenerate()
        write(G.recomp_manual, "/* edited again */")
        assert pipeline.gen_plan() == (["hooks", "recomp"], ["src/recomp_manual.c changed"])
        assert partial_equals_full(G) == ["hooks", "recomp"]


def test_release_map_change(d, tools, monkeypatch):
    """The release map this dump selects: recomp, and hooks with a name:
    entry; the analysis is reused."""
    from test_names import NAMES as PORT_NAMES
    from test_names import PAL, pal_verdict

    from xboxrecomp_cli import fingerprint

    with fake_tree(d) as (root, _tk):
        monkeypatch.setattr(fingerprint, "current", lambda: pal_verdict())
        with_port_names(root, PORT_NAMES)
        pal = os.path.join(root, "config", "releases", "pal-v3.toml")
        write(pal, PAL)
        G = host.g()
        regenerate()
        write(pal, PAL + "\n# reviewed\n")
        assert pipeline.gen_plan() == (["recomp"], ["config/releases/pal-v3.toml changed"])
        assert partial_equals_full(G) == ["recomp"]
        # With a name: entry, the slots resolve through the map too.
        use_mods(root, '[mods]\nhook_functions = ["name:gfx_sphere_visible"]')
        assert "config/releases/pal-v3.toml" in json.dumps(pipeline.group_inputs()["hooks"])
        steps, _ = pipeline.gen_plan()
        assert steps == ["hooks", "recomp"]


def test_cli_generator_code_is_keyed(d, tools, monkeypatch):
    """The CLI's own code that writes into gen/ stales it, the toolkit
    unchanged: hooks (with slots) and recomp."""
    srcs = []
    for n in ("hooks.py", "names.py"):
        p = os.path.join(d, "src", n)
        write(p, "# %s\n" % n)
        srcs.append(p)
    monkeypatch.setattr(pipeline, "CLI_GEN_SOURCES", srcs)
    with fake_tree(d) as (root, tk):
        runtime_header(tk)
        regenerate()
        write(srcs[1], "# names.py, edited\n")
        assert pipeline.gen_plan() == (["recomp"], ["stage commands changed"])
        regenerate()
        use_mods(root, '[mods]\nhook_functions = ["0x00011020"]')
        regenerate()
        with open(srcs[0], "wb") as f:
            f.write(b"# hooks.py\r\n# edited\r\n")
        assert pipeline.gen_plan() == (["hooks", "recomp"], ["stage commands changed"])
        regenerate()
        # Line endings alone are no change.
        with open(srcs[0], "wb") as f:
            f.write(b"# hooks.py\n# edited\n")
        assert pipeline.gen_plan() == ([], [])


@pytest.mark.parametrize(
    "change, why",
    [
        (lambda G: write(G.seeds[0], "[1]"), "config/seed_functions.json changed"),
        (lambda G: write(G.xbe, "xbe2"), "the XBE changed"),
        (lambda G: write(pipeline.icall_db(), "{}"), "stage commands changed"),
        (lambda G: write(G.ghidra_export, "{}"), "Ghidra export appeared or went"),
    ],
)
def test_analysis_inputs_rerun_everything(d, tools, change, why):
    with fake_tree(d):
        G = host.g()
        regenerate()
        change(G)
        steps, got = pipeline.gen_plan()
        assert steps[:4] == FULL[:4] and steps[-1] == "recomp" and why in got


def test_split_reruns_recomp_alone(d, tools, monkeypatch):
    with fake_tree(d):
        regenerate()
        monkeypatch.setenv("SPLIT", "100")
        assert pipeline.gen_plan() == (["recomp"], ["stage commands changed"])


def test_recomp_inputs_rerun_recomp(d, tools):
    with fake_tree(d):
        G = host.g()
        regenerate()
        write(G.spin_waits, '{"auto": true}')
        assert pipeline.gen_plan() == (["recomp"], ["config/spin_waits.json changed"])
        assert partial_equals_full(G) == ["recomp"]
        pipeline.begin_stage("recomp", ["--x"])
        pipeline.write_gen_key()
        assert pipeline.gen_plan() == (["recomp"], ["a stage ran with extra arguments"])
        pipeline.begin_stage("funcid", ["--x"])
        pipeline.begin_stage("recomp", [])
        pipeline.write_gen_key()
        assert pipeline.gen_plan()[0] == FULL + ["recomp"]


def test_old_key_and_lost_analysis(d, tools):
    with fake_tree(d):
        G = host.g()
        regenerate()
        with open(G.gen_key, encoding="utf-8") as f:
            rec = json.load(f)
        assert rec["version"] == pipeline.GEN_KEY_VERSION == 3
        assert set(rec["groups"]) == set(pipeline.GROUPS)
        write(G.gen_key, json.dumps(dict(rec, version=2)))
        assert pipeline.gen_plan() == (FULL + ["recomp"], ["key format changed"])
        pipeline.write_gen_key()
        write(G.spin_waits, "{1}")
        os.remove(os.path.join(G.out, "abi", "abi_functions.json"))
        assert pipeline.gen_plan() == (FULL + ["recomp"], ["config/spin_waits.json changed"])


def test_package_runs_the_partial_plan(d, tools, monkeypatch, capsys):
    with fake_tree(d) as (root, tk):
        runtime_header(tk)
        use_mods(root, '[mods]\nhook_functions = ["0x00011020"]')
        regenerate()
        edit_toml(root, '["0x00011020"]', '["0x00011020", "0x00011010"]')
        ran = []
        for n in ("parse", "disasm", "funcid", "abi"):
            monkeypatch.setattr(pipeline, "stage_" + n, lambda n=n: ran.append(n))
        real_hooks = pipeline.stage_hooks
        monkeypatch.setattr(pipeline, "stage_hooks", lambda: (ran.append("hooks"), real_hooks()))
        monkeypatch.setattr(pkg.setup, "setup_needs", lambda t, s=False: [])
        plan = pkg.package_plan(
            type(
                "A",
                (),
                {"target": "macos", "no_setup": True, "no_build": False, "system_tools": False},
            )()
        )
        assert plan[0] == ("generate", "hooks and recomp only: game.toml [mods] changed")
        pkg.run_plan_prefix(None, plan)
        assert ran == ["hooks"]
        assert "generate: hooks and recomp only" in capsys.readouterr().out
        assert pipeline.gen_plan() == ([], [])


def test_plan_row_lists_the_steps():
    """--plan --json: a generate that reruns some stages names them, and
    its estimate is theirs."""
    from xboxrecomp_cli.package import plan as plan_mod

    p = plan_mod.Plan({"hooks": 0.5, "recomp": 70.0, "disasm": 9.0})
    p.add("generate", ["x changed"], ["hooks", "recomp"], runs=["hooks", "recomp"])
    p.add("icon", [], runs=None)
    assert p.rows[0]["steps"] == ["hooks", "recomp"] and p.rows[0]["estimate_s"] == 70.5
    assert "steps" not in p.rows[1]


# ── 2.1: the slot file and the change count ─────────────────────────────


def test_repeat_recomp_keeps_every_mtime(d, tools, capsys):
    """Without a map: the slot file keeps its mtime when its bytes do not
    change; with one, no file in gen/ does, and the count says so."""
    with fake_tree(d) as (root, tk):
        runtime_header(tk)
        G = use_mods(root, '[mods]\nhook_functions = ["0x00011020"]')
        regenerate()
        before = mtimes(G)
        assert "recomp_hook_slots.c" in before
        os.utime(os.path.join(G.gen, "recomp_hook_slots.c"), ns=(1, 1))
        before["recomp_hook_slots.c"] = 1
        capsys.readouterr()
        pipeline.stage_recomp()
        assert mtimes(G) == before
        assert "src/recomp/gen/: 0 of 6 file(s) changed" in capsys.readouterr().out

        G = with_map(root)
        pipeline.stage_recomp()
        # The renamed function: its chunk and the header.
        out = capsys.readouterr().out
        assert "2 of 6 file(s) changed (recomp_0001.c, recomp_funcs.h)" in out
        before = mtimes(G)
        pipeline.stage_hooks()
        pipeline.stage_recomp()
        assert mtimes(G) == before
        assert "0 of 6 file(s) changed" in capsys.readouterr().out


def test_changed_line():
    assert pipeline.changed_line({"a": 1, "b": 2}, {"a": 1, "b": 3}) == "1 of 2 file(s) changed (b)"
    assert (
        pipeline.changed_line({"a": 1, "x": 0}, {"a": 2, "b": 2, "c": 2, "d": 2, "e": 2})
        == "5 of 5 file(s) changed, 1 removed"
    )


# ── 2.3: ccache ──────────────────────────────────────────────────────────


def test_ccache_off_by_default(d):
    with fake_tree(d):
        assert host.g().m["build"]["ccache"] == "off"
        assert build.ccache_launcher() is None
        assert build.ccache_launcher("auto", which=lambda n: None) is None
        assert build.ccache_launcher("auto", which=lambda n: "/x/ccache") == "/x/ccache"
        assert build.ccache_launcher("on", which=lambda n: "/x/ccache") == "/x/ccache"
        with pytest.raises(CliError, match="no ccache on PATH"):
            build.ccache_launcher("on", which=lambda n: None)
        with pytest.raises(CliError, match=r"\[build\] ccache is 'yes'"):
            build.ccache_launcher("yes")


def test_ccache_args(d):
    bdir = os.path.join(d, "b")
    cache = os.path.join(bdir, "CMakeCache.txt")
    mark = build.ccache_mark(bdir)
    assert build.ccache_args(bdir, None) == []  # off passes no launcher
    on = build.ccache_args(bdir, "/x/ccache")
    assert on == [
        "-DCMAKE_C_COMPILER_LAUNCHER=/x/ccache",
        "-DCMAKE_CXX_COMPILER_LAUNCHER=/x/ccache",
    ]
    build.record_ccache_mark(bdir, on)
    assert os.path.isfile(mark)
    write(cache, "CMAKE_C_COMPILER_LAUNCHER:STRING=/x/ccache\n")
    assert build.ccache_state(bdir, (3, 1)) == "on 3/1" and build.ccache_state(bdir) == "on"
    # Turned off after a --ccache build: the launcher it set is cleared.
    off = build.ccache_args(bdir, None)
    assert off == ["-DCMAKE_C_COMPILER_LAUNCHER=", "-DCMAKE_CXX_COMPILER_LAUNCHER="]
    build.record_ccache_mark(bdir, off)
    assert not os.path.exists(mark)
    write(cache, "CMAKE_C_COMPILER_LAUNCHER:STRING=\n")
    assert build.ccache_args(bdir, None) == [] and build.ccache_state(bdir) == "off"
    # A developer's own ccache launcher, set by hand (no mark), stays.
    write(cache, "CMAKE_C_COMPILER_LAUNCHER:STRING=/usr/bin/ccache\n")
    assert build.ccache_args(bdir, None) == []
    # A launcher in the build's own CMake arguments wins either way.
    own = ["-DCMAKE_C_COMPILER_LAUNCHER=/x/sccache"]
    assert build.ccache_args(bdir, "/x/ccache", own) == []
    build.record_ccache_mark(bdir, on)
    assert build.ccache_args(bdir, None, own) == []
    # A Windows path, with the slashes CMake's list reads.
    assert build.ccache_args(bdir, "C:\\tools\\ccache.exe")[0].endswith("=C:/tools/ccache.exe")


def test_ccache_moves_the_compile_key(d, monkeypatch):
    """package: an exe built through ccache is not reused by a build
    without it, nor the other way; off keeps the key it had."""
    import types

    from test_resources import PKG2, game2_tree

    from xboxrecomp_cli.package import incr, plib

    with game2_tree(d) as (G, _tk):
        G.m["package"] = dict(PKG2, targets=["windows"])
        bdir = os.path.join(d, "b")
        monkeypatch.setattr(incr, "toolchain", lambda t, st: {"clang": "1"})
        lib = plib()
        keys = {}
        for mode in (None, "off", "on"):
            a = types.SimpleNamespace(
                system_tools=False, allow_nonstock=False, allow_debug=False, ccache=mode
            )
            keys[mode] = incr.compile_inputs("windows", a, lib, [], bdir)
        assert "ccache" not in keys[None] and keys[None] == keys["off"]
        assert keys["on"]["ccache"] == "on"
        assert build.ccache_wanted("auto", which=lambda n: None) is False
        assert build.ccache_wanted("auto", which=lambda n: "/x/ccache") is True


def test_ccache_env_and_stats(d):
    with fake_tree(d) as (root, tk):
        env = build.ccache_env({"PATH": "p"}, os.path.join(d, "b"))
        assert env["CCACHE_DIR"] == os.path.join(d, "b", "ccache")
        assert env["CCACHE_MAXSIZE"] == "3G"
        # The common parent of the game and the toolkit (and the mods folder).
        assert env["CCACHE_BASEDIR"] == os.path.realpath(d) or env["CCACHE_BASEDIR"] == d
        env = build.ccache_env({}, os.path.join(d, "b"), also=["/"])
        assert "CCACHE_BASEDIR" not in env
    assert build.ccache_base_dir(["/a/b/c", "/a/b/d"]) == "/a/b"
    assert build.ccache_base_dir(["/a", "/b"]) is None
    out = "direct_cache_hit\t5\npreprocessed_cache_hit\t1\ncache_miss\t7\nstats_updated_timestamp\t9\n"
    stats = build.ccache_stats("/x/ccache", {}, run=lambda cmd, env, stderr: out)
    assert stats["cache_miss"] == 7
    before = {"direct_cache_hit": 2, "cache_miss": 3}
    assert build.ccache_counts(before, stats) == (4, 4)
    assert build.ccache_counts({}, {}) is None
    assert build.ccache_stats(None, {}) == {}
