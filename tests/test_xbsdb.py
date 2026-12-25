"""XDK library names from XbSymbolDatabase (docs/xbsdb.md): the harness's
rows, the snake-case names, the plan under the hand names, the file, and the
imported names reaching the map, the port names and the generation key.
No fetch and no build: every test feeds the harness's output in.

  uv run pytest tests/test_xbsdb.py
"""

import json
import os
import types

import pytest
from test_cli import fake_tree, gen_inputs, raises, stage_argv, write

from xboxrecomp_cli import host, manifest, names, pipeline, symbols, xbsdb

# What xbr_xbsdb prints, trimmed to the cases that matter: an XAPI function
# a hand name holds, a C++ member and its interface wrapper, an alias at one
# address, a global, a reserved-looking name, a VA that is no function start.
HARNESS = """\
db\tc47d55e2
lib\tXAPILIB\t5849\t1
lib\tDSOUND\t5849\t1
lib\tD3D8\t5849\t1
sym\tXAPILIB\t3911\tfun\tstdcall\tCreateThread\t0x0029817f\tpsh lpThreadAttributes, psh dwStackSize
sym\tXAPILIB\t4242\tfun\tstdcall\tXUnmountMU\t0x0036810f\tpsh dwPort, psh dwSlot
sym\tXAPILIB\t3911\tfun\tstdcall\tXInputGetState\t0x00368347\tpsh hDevice, psh pState
sym\tDSOUND\t4134\tfun\tstdcall\tCDirectSound_CreateSoundBuffer\t0x00333bd1\tpsh this, psh pdsbd
sym\tDSOUND\t3911\tfun\tstdcall\tIDirectSound_CreateSoundBuffer\t0x00333c88\tpsh pThis, psh pdsbd
sym\tDSOUND\t4134\tfun\tstdcall\tDirectSoundCreate\t0x00333e52\tpsh pguidDeviceId
sym\tD3D8\t5028\tfun\tfastcall\tD3DDevice_SetRenderState_Simple\t0x002e25e0\tecx Method, edx Value
sym\tD3D8\t3911\tfun\tstdcall\tD3DDevice_SetRenderState_Simple_Alias\t0x002e25e0\t
sym\tD3D8\t3911\tvar\t-\tD3D_g_pDevice\t0x002f1fb8\t
sym\tD3D8\t3911\tvar\t-\tD3D_g_pDevice\t0x002f1fb8\t
sym\tD3D8\t3911\tfun\tthiscall\tCDevice_KickOff\t0x002e8130\tecx this
sym\tD3D8\t3911\tfun\tstdcall\tD3DDevice_Swap\t0x002e8000\tpsh Flags
sym\tXAPILIB\t3911\tfun\tstdcall\tExitThread\t0x00297ff3\tpsh dwExitCode
"""

FUNCS = {
    0x0029817F: "sub_0029817F",
    0x0036810F: "sub_0036810F",
    0x00368347: "sub_00368347",
    0x00333BD1: "sub_00333BD1",
    0x00333C88: "sub_00333C88",
    0x00333E52: "sub_00333E52",
    0x002E25E0: "sub_002E25E0",
    0x002E8130: "sub_002E8130",
    0x002E8000: "sub_002E8000",
}

HAND = [
    {"addr": 0x0029817F, "name": "lib_xapi_startup", "kind": "function"},
    # A hand name equal to a name xbsdb would give another address.
    {"addr": 0x00400000, "name": "d3d8_device_swap", "kind": "global"},
]


@pytest.mark.parametrize(
    "lib, symbol, want",
    [
        ("XAPILIB", "CreateThread", "xapi_create_thread"),
        ("XAPILIB", "XUnmountMU", "xapi_xunmount_mu"),
        ("XAPILIB", "XInputGetState", "xapi_xinput_get_state"),
        ("XAPILIB", "XapiThreadStartup", "xapi_thread_startup"),
        ("XAPILIB", "g_DeviceType_Gamepad", "xapi_device_type_gamepad"),
        ("XAPILIB", "IUsbInit_GetMaxDeviceTypeCount", "xapi_usb_init_get_max_device_type_count"),
        ("DSOUND", "CDirectSound_CreateSoundBuffer", "dsound_create_sound_buffer"),
        ("DSOUND", "IDirectSound_CreateSoundBuffer", "dsound_create_sound_buffer"),
        ("DSOUND", "DirectSoundCreate", "dsound_create"),
        ("DSOUND", "CDirectSoundBuffer_SetVolume", "dsound_buffer_set_volume"),
        ("DSOUND", "DSound_CMemoryManager_PoolAlloc", "dsound_memory_manager_pool_alloc"),
        ("DSOUND", "CMcpxVoiceClient_SetFilter", "dsound_mcpx_voice_client_set_filter"),
        ("D3D8", "D3DDevice_SetRenderState_Simple", "d3d8_device_set_render_state_simple"),
        ("D3D8", "D3D_g_pDevice", "d3d8_p_device"),
        ("D3D8", "D3DRS_CullMode", "d3d8_d3drs_cull_mode"),
        ("D3D8", "D3DVertexBuffer_Lock2", "d3d8_vertex_buffer_lock2"),
        ("D3D8", "CDevice_KickOff", "d3d8_device_kick_off"),
        ("D3D8LTCG", "D3DDevice_Swap", "d3d8_device_swap"),
        ("XGRAPHC", "XGWriteSurfaceOrTextureToXPR", "xgraphic_write_surface_or_texture_to_xpr"),
        ("XONLINES", "XOnlineLogon", "xonline_logon"),
        ("NEWLIB", "SomeThing", "newlib_some_thing"),
    ],
)
def test_names(lib, symbol, want):
    assert xbsdb.name_for(lib, symbol)[0] == want
    assert symbols.IDENT.match(want) and symbols.reserved(want) is None


def test_class_rank():
    assert xbsdb.snake("CDirectSound_CreateSoundBuffer")[1] == 0
    assert xbsdb.snake("CreateThread")[1] == 1
    assert xbsdb.snake("IDirectSound_CreateSoundBuffer")[1] == 2


def test_parse_refuses_a_bad_row():
    raises(xbsdb.parse, "db\t1\nsym\tD3D8\tx\n", match="line 2")
    raises(xbsdb.parse, "lib\tD3D8\t5849\t1\n", match="no db line")


def test_plan_under_the_hand_names():
    scan = xbsdb.parse(HARNESS)
    assert scan.db == "c47d55e2" and scan.libs[0] == ("XAPILIB", 5849, 1)
    p = xbsdb.plan(scan, HAND, FUNCS)
    got = {r["addr"]: r["name"] for r in p.rows}
    # The hand name holds its address: reported, not named here.
    assert 0x0029817F not in got
    assert p.hand == [(0x0029817F, "CreateThread", "lib_xapi_startup")]
    # The C++ member keeps the name; the interface wrapper gets a suffix.
    assert got[0x00333BD1] == "dsound_create_sound_buffer"
    assert got[0x00333C88] == "dsound_create_sound_buffer_iface"
    assert got[0x00333E52] == "dsound_create"
    # A name a hand entry holds elsewhere is never taken.
    assert got[0x002E8000] == "d3d8_device_swap_2"
    assert (0x002E8000, "D3DDevice_Swap", "d3d8_device_swap", "d3d8_device_swap_2") in p.renamed
    # Two symbols at one VA: the first kept; the repeated global once.
    assert got[0x002E25E0] == "d3d8_device_set_render_state_simple"
    assert p.aliases == [
        (0x002E25E0, "D3DDevice_SetRenderState_Simple", "D3DDevice_SetRenderState_Simple_Alias")
    ]
    assert [r for r in p.rows if r["addr"] == 0x002F1FB8][0]["kind"] == "global"
    # No function starts there.
    assert p.skipped == [(0x00297FF3, "ExitThread", "no function starts there")]
    assert len({r["name"] for r in p.rows}) == len(p.rows)
    row = got and [r for r in p.rows if r["addr"] == 0x0036810F][0]
    assert row == {
        "addr": 0x0036810F,
        "name": "xapi_xunmount_mu",
        "kind": "function",
        "note": "XUnmountMU: XDK XAPILIB, stdcall(dwPort, dwSlot)",
        "source": xbsdb.SOURCE,
    }
    # An offset, not an address, outside the image.
    tls = xbsdb.Hit("XAPILIB", 1, "var", "-", "_tls_array", 0x4, "")
    q = xbsdb.plan(xbsdb.Scan("1", [], [tls]), [], None, (0x10000, 0x500000))
    assert q.rows == [] and q.skipped == [(0x4, "_tls_array", "outside the XBE image")]
    # Without functions.json, nothing is skipped for lack of a start.
    assert xbsdb.plan(scan, HAND, None).skipped == []


def test_plan_avoids_reserved_and_function_names():
    hit = xbsdb.Hit("XAPILIB", 1, "fun", "stdcall", "CreateThread", 0x1000, "")
    scan = xbsdb.Scan("1", [], [hit])
    p = xbsdb.plan(scan, [], {0x1000: "sub_00001000", 0x2000: "xapi_create_thread"})
    assert p.rows[0]["name"] == "xapi_create_thread_2"


def test_plan_keeps_a_functions_own_name():
    # An earlier run put the name on this very function, or put an
    # imported name on another one: neither blocks it.
    hit = xbsdb.Hit("XAPILIB", 1, "fun", "stdcall", "CreateThread", 0x1000, "")
    scan = xbsdb.Scan("1", [], [hit])
    p = xbsdb.plan(scan, [], {0x1000: "xapi_create_thread"})
    assert p.rows[0]["name"] == "xapi_create_thread"
    p = xbsdb.plan(
        scan,
        [],
        {0x1000: "sub_1000", 0x2000: "xapi_create_thread"},
        imported={"xapi_create_thread"},
    )
    assert p.rows[0]["name"] == "xapi_create_thread"


def test_render_loads_as_a_symbol_map(tmp_path):
    scan = xbsdb.parse(HARNESS)
    p = xbsdb.plan(scan, HAND, FUNCS)
    text = xbsdb.render("config/symbols.xbsdb.toml", scan, p, "ab" * 32)
    assert "#   0x0029817F CreateThread: lib_xapi_startup" in text
    assert "d3d8_device_swap -> d3d8_device_swap_2" in text
    f = tmp_path / "x.toml"
    f.write_text(text)
    rows = symbols.load_imported(str(f))
    assert len(rows) == len(p.rows) and all(r[symbols.IMPORTED] for r in rows)
    assert {r["source"] for r in rows} == {xbsdb.SOURCE}
    assert "xbsymboldb 20eced5" == xbsdb.SOURCE


def test_below_never_overwrites():
    hand = [
        {"addr": 0x10, "name": "hand_a", "kind": "function"},
        {"name": "ent_hp", "kind": "field", "struct": "e", "offset": 4},
    ]
    rows = [
        {"addr": 0x10, "name": "xapi_a", "kind": "function"},
        {"addr": 0x20, "name": "hand_a", "kind": "function"},
        {"addr": 0x30, "name": "xapi_c", "kind": "global"},
    ]
    kept, dropped = symbols.below(rows, hand)
    assert [r["name"] for r in kept] == ["xapi_c"]
    assert [(r["addr"], why) for r, why in dropped] == [(0x10, "hand_a"), (0x20, "hand_a")]


# ── the pipeline ────────────────────────────────────────────────────────

MAP = """
[[symbol]]
addr = 0x00012000
name = "menu_title_main"
kind = "function"
"""


def with_import(root, text=None):
    G = host.g()
    write(os.path.join(root, "config", "symbols.toml"), MAP)
    write(
        os.path.join(root, "config", "names.toml"),
        '[[name]]\nname = "gfx_cull"\nkind = "function"\naddr = 0x00013000\n',
    )
    m = G.m
    m["pipeline"]["symbols"] = "config/symbols.toml"
    m["pipeline"]["names"] = "config/names.toml"
    m["pipeline"]["imported_symbols"] = "config/symbols.xbsdb.toml"
    manifest.use(manifest.Game(root, m))
    if text is None:
        scan = xbsdb.Scan(
            "1",
            [],
            [
                xbsdb.Hit("XAPILIB", 1, "fun", "stdcall", "CreateThread", 0x12000, ""),
                xbsdb.Hit("XAPILIB", 1, "fun", "stdcall", "XGetDevices", 0x14000, ""),
                xbsdb.Hit("D3D8", 1, "var", "-", "D3D_g_pDevice", 0x500000, ""),
            ],
        )
        text = xbsdb.render("x", scan, xbsdb.plan(scan, [], None), "0" * 64)
    write(os.path.join(root, "config", "symbols.xbsdb.toml"), text)
    return host.g()


def test_imported_names_follow_the_hand_names(d):
    with fake_tree(d) as (root, _tk):
        with_import(root)
        got = {e["name"]: e["addr"] for e in pipeline.symbol_entries()}
        # The hand name keeps 0x12000; the import names what is free.
        assert got["menu_title_main"] == 0x12000 and "xapi_create_thread" not in got
        assert got["xapi_xget_devices"] == 0x14000 and got["d3d8_p_device"] == 0x500000
        assert got["gfx_cull"] == 0x13000
        assert "xapi_xget_devices" not in {
            e["name"] for e in pipeline.symbol_entries(imported=False)
        }


def test_imported_names_reach_gen_and_the_port_names(d):
    with fake_tree(d) as (root, _tk):
        G = with_import(root)
        fj = os.path.join(G.out, "disasm", "functions.json")
        write(
            fj,
            json.dumps(
                [
                    {"start": "0x00012000", "name": "sub_00012000"},
                    {"start": "0x00014000", "name": "sub_00014000"},
                ]
            ),
        )
        pipeline.apply_symbols()
        with open(fj, encoding="utf-8") as f:
            got = {e["start"]: e["name"] for e in json.load(f)}
        assert got == {"0x00012000": "menu_title_main", "0x00014000": "xapi_xget_devices"}
        sel = names.reference(G)
        assert sel.names["xapi_xget_devices"].addr == 0x14000
        assert sel.names["gfx_cull"].addr == 0x13000
        assert "xapi_create_thread" not in sel.names


def test_imported_file_is_a_key_input(d):
    with fake_tree(d) as (root, _tk):
        with_import(root)
        assert gen_inputs()["$ROOT/config/symbols.xbsdb.toml"] != "absent"
        assert "$ROOT/config/symbols.xbsdb.toml" in stage_argv()
        pipeline.write_gen_key()
        with open(os.path.join(root, "config", "symbols.xbsdb.toml"), "a", encoding="utf-8") as f:
            f.write("\n# edit\n")
        assert "config/symbols.xbsdb.toml changed" in pipeline.gen_stale_reasons()


def test_missing_import(d):
    with fake_tree(d) as (root, _tk):
        with_import(root)
        os.remove(os.path.join(root, "config", "symbols.xbsdb.toml"))
        raises(pipeline.symbol_entries, match="xbsdb writes it")


def test_bad_import_is_refused(d):
    with fake_tree(d) as (root, _tk):
        with_import(root, '[[symbol]]\naddr = 0x14000\nname = "close"\nkind = "function"\n')
        raises(pipeline.symbol_entries, match="close is reserved")


def test_command_writes_and_checks(d, tmp_path):
    with fake_tree(d) as (root, _tk):
        G = with_import(root, "")
        head = bytearray(0x110)
        head[:4] = b"XBEH"
        head[0x104:0x108] = (0x10000).to_bytes(4, "little")
        head[0x10C:0x110] = (0x400000).to_bytes(4, "little")
        with open(G.xbe, "wb") as f:
            f.write(bytes(head))
        out = tmp_path / "harness.tsv"
        out.write_text(HARNESS)
        a = types.SimpleNamespace(harness_output=str(out), harness=None, work=None, check=False)
        xbsdb.run(a)
        text = open(G.imported_symbols, encoding="utf-8").read()
        assert 'commit = "%s"' % xbsdb.COMMIT in text
        assert 'xbe_sha256 = "%s"' % host.sha256_path(G.xbe) in text
        a.check = True
        xbsdb.run(a)  # current: no error
        write(G.imported_symbols, text + "# edit\n")
        raises(xbsdb.run, a, match="not what xbsdb writes now")


def test_command_needs_the_key(d):
    with fake_tree(d) as (_root, _tk):
        a = types.SimpleNamespace(harness_output=None, harness=None, work=None, check=False)
        raises(xbsdb.run, a, match="imported_symbols")
