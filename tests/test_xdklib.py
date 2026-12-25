"""XDK library names from the XDK's .lib files (docs/xdklib.md): the COFF
archive reader, the name undecorator, the masked match, the names the
matches' relocations give, the file and its place between the hand names
and xbsdb's. Every archive and XBE here is synthetic, built by the helpers
below from made-up code: no SDK bytes.

  uv run pytest tests/test_xdklib.py
"""

import json
import os
import struct
import types

import pytest
from test_cli import fake_tree, raises, write

from xboxrecomp_cli import coff, host, manifest, pipeline, symbols, xbsdb, xdklib

# ── synthetic COFF ──────────────────────────────────────────────────────


def obj(sections, syms):
    """An i386 COFF object. sections: [(name, data, [(offset, symbol index,
    type)], flags)]; syms: [(name, value, section number, type, class)]."""
    nsec = len(sections)
    head = 20 + 40 * nsec
    blobs, rels, offs = b"", b"", []
    for _name, data, _relocs, _flags in sections:
        offs.append((head + len(blobs), len(data)))
        blobs += data
    rel_at = head + len(blobs)
    rel_offs = []
    for _name, _data, relocs, _flags in sections:
        rel_offs.append((rel_at + len(rels), len(relocs)))
        for off, sym, typ in relocs:
            rels += struct.pack("<IIH", off, sym, typ)
    symoff = rel_at + len(rels)
    strtab = b""
    symtab = b""
    for name, value, sec, typ, cls in syms:
        raw = name.encode()
        if len(raw) <= 8:
            field = raw.ljust(8, b"\0")
        else:
            field = struct.pack("<II", 0, 4 + len(strtab))
            strtab += raw + b"\0"
        symtab += field + struct.pack("<IhHBB", value, sec, typ, cls, 0)
    out = struct.pack("<HHIIIHH", coff.MACHINE_I386, nsec, 0, symoff, len(syms), 0, 0)
    for (name, _data, _relocs, flags), (ptr, size), (rptr, nrel) in zip(sections, offs, rel_offs):
        out += name.encode().ljust(8, b"\0")
        out += struct.pack("<6I2HI", 0, 0, size, ptr, rptr, 0, nrel, 0, flags)
    return out + blobs + rels + symtab + struct.pack("<I", 4 + len(strtab)) + strtab


def archive(members):
    """A MS archive: an empty first linker member, a long-name table when a
    name needs one, then the objects."""
    longnames = b""
    entries = []
    for name, data in members:
        raw = name.encode() + b"/"
        if len(raw) > 16:
            entries.append(("/%d" % len(longnames), data))
            longnames += raw + b"\n"
        else:
            entries.append((raw.decode(), data))

    def member(name, data):
        head = name.ljust(16) + "0".ljust(12) + "".ljust(6) + "".ljust(6) + "0".ljust(8)
        head += str(len(data)).ljust(10) + "`\n"
        return head.encode() + data + (b"\n" if len(data) & 1 else b"")

    out = b"!<arch>\n" + member("/", b"\0\0\0\0")
    if longnames:
        out += member("//", longnames)
    for name, data in entries:
        out += member(name, data)
    return out


CODE = coff.SCN_CNT_CODE | 0x60000000
FUNC = 0x20
EXT, STATIC = coff.CLASS_EXTERNAL, coff.CLASS_STATIC

# Made-up functions. _Alpha@4 calls _Beta@8 (a REL32 at offset 7) and
# reads ?g_State@Dev@@3HA (a DIR32 at offset 12); _Beta@8 calls _memset
# (defined nowhere: the C runtime's).
ALPHA = bytes.fromhex("558bec 8b4508 e8 00000000 a1 00000000 5d c20400".replace(" ", ""))
BETA = bytes.fromhex("558bec 33c0 8b4d08 85c9 7405 e8 00000000 5d c20800 cccc".replace(" ", ""))
# Two functions of one body (the linker may fold them): ambiguous.
TWIN = bytes.fromhex("8b442404 8b4008 0faf442408 c20800".replace(" ", ""))
# Too few fixed bytes to match directly.
TINY = bytes.fromhex("e9 00000000".replace(" ", ""))
# Two scalar deleting destructors (??_G) of one body: they differ only in
# the destructor they call (offset 4), and share operator delete (17).
GDEL = bytes.fromhex(
    "56 8bf1 e8 00000000 f6442408 01 7407 56 e8 00000000 59 8bc6 5e c20400".replace(" ", "")
)
FOO_DTOR = bytes.fromhex("8b4104 85c0 7403 50 ffd0 c3".replace(" ", ""))
BAR_DTOR = bytes.fromhex("8b4108 85c0 7403 50 ffd0 c3".replace(" ", ""))
DELETE = bytes.fromhex("8b4c2404 85c9 7405 8b01 ff10 c3".replace(" ", ""))
# A static function: named in its object, matched like an external one.
HELPER = bytes.fromhex("33c0 40 8b4c2404 0fafc1 c3".replace(" ", ""))


def library():
    a = obj(
        [(".text", ALPHA, [(7, 2, coff.REL32), (12, 3, coff.DIR32)], CODE)],
        [
            ("_Alpha@4", 0, 1, FUNC, EXT),
            (".text", 0, 1, 0, STATIC),
            ("_Beta@8", 0, 0, FUNC, EXT),
            ("?g_State@Dev@@3HA", 0, 0, 0, EXT),
        ],
    )
    b = obj(
        [
            (".text", BETA, [(13, 1, coff.REL32)], CODE | coff.SCN_LNK_COMDAT),
            (".data", b"\0" * 4, [], 0xC0000040),
        ],
        [
            ("_Beta@8", 0, 1, FUNC, EXT),
            ("_memset", 0, 0, FUNC, EXT),
            ("?g_State@Dev@@3HA", 0, 2, 0, EXT),
        ],
    )
    c = obj(
        [(".text", TWIN + TWIN + TINY, [(len(TWIN) * 2 + 1, 2, coff.REL32)], CODE)],
        [
            ("?Get@CThing@Dev@@QAEHH@Z", 0, 1, FUNC, EXT),
            ("?Peek@CThing@Dev@@QAEHH@Z", len(TWIN), 1, FUNC, EXT),
            ("_Tiny@0", len(TWIN) * 2, 1, FUNC, EXT),
        ],
    )
    n = len(GDEL)
    at = [0, n, 2 * n, 2 * n + len(FOO_DTOR), 2 * n + len(FOO_DTOR) + len(BAR_DTOR)]
    at.append(at[4] + len(DELETE))
    g = obj(
        [
            (
                ".text",
                GDEL + GDEL + FOO_DTOR + BAR_DTOR + DELETE + HELPER,
                [
                    (4, 2, coff.REL32),
                    (17, 4, coff.REL32),
                    (n + 4, 3, coff.REL32),
                    (n + 17, 4, coff.REL32),
                ],
                CODE,
            )
        ],
        [
            ("??_GFoo@@QAEPAXI@Z", at[0], 1, FUNC, EXT),
            ("??_GBar@@QAEPAXI@Z", at[1], 1, FUNC, EXT),
            ("??1Foo@@QAE@XZ", at[2], 1, FUNC, EXT),
            ("??1Bar@@QAE@XZ", at[3], 1, FUNC, EXT),
            ("??3@YAXPAX@Z", at[4], 1, FUNC, EXT),
            ("_helper", at[5], 1, FUNC, STATIC),
        ],
    )
    return archive(
        [
            ("obj\\i386\\alpha.obj", a),
            ("obj\\i386\\a_long_object_name.obj", b),
            ("c.obj", c),
            ("g.obj", g),
        ]
    )


# ── a synthetic XBE ─────────────────────────────────────────────────────

BASE = 0x10000
TEXT, DATA = 0x11000, 0x20000
A_VA, B_VA, T1, T2, MEMSET, STATE = 0x11000, 0x11040, 0x11080, 0x110C0, 0x11100, 0x20010
G_A, G_B, FOO, BAR, DEL, HELP = 0x11140, 0x11180, 0x111C0, 0x11200, 0x11240, 0x11280


def xbe_image(libs=(("XAPILIB", 5849),), alpha=ALPHA, foo=FOO_DTOR):
    text = bytearray(b"\xcc" * 0x400)

    def put(va, code, fix=()):
        b = bytearray(code)
        for off, value in fix:
            b[off : off + 4] = struct.pack("<I", value & 0xFFFFFFFF)
        text[va - TEXT : va - TEXT + len(b)] = b

    put(A_VA, alpha, [(7, B_VA - (A_VA + 11)), (12, STATE)])
    put(B_VA, BETA[:-2], [(13, MEMSET - (B_VA + 17))])
    put(T1, TWIN)
    put(T2, TWIN)
    put(MEMSET, b"\x8b\x4c\x24\x0c\xf3\xaa\xc3")
    put(G_A, GDEL, [(4, FOO - (G_A + 8)), (17, DEL - (G_A + 21))])
    put(G_B, GDEL, [(4, BAR - (G_B + 8)), (17, DEL - (G_B + 21))])
    put(FOO, foo)
    put(BAR, BAR_DTOR)
    put(DEL, DELETE)
    put(HELP, HELPER)
    head = bytearray(0x1000)
    head[:4] = b"XBEH"
    struct.pack_into("<I", head, 0x104, BASE)
    struct.pack_into("<I", head, 0x108, 0x1000)
    struct.pack_into("<I", head, 0x10C, 0x20000)
    struct.pack_into("<II", head, 0x11C, 2, BASE + 0x200)
    struct.pack_into("<II", head, 0x160, len(libs), BASE + 0x400)
    for i, (va, size, off, raw, name) in enumerate(
        ((TEXT, 0x400, 0x1000, 0x400, 0x600), (DATA, 0x100, 0x1400, 0x20, 0x608))
    ):
        struct.pack_into("<6I", head, 0x200 + i * 0x38, 0, va, size, off, raw, BASE + name)
    head[0x600:0x606] = b".text\0"
    head[0x608:0x60E] = b".data\0"
    for i, (lib, build) in enumerate(libs):
        struct.pack_into("<8s3HH", head, 0x400 + i * 16, lib.encode(), 1, 0, build, 0)
    return bytes(head) + bytes(text) + b"\0" * 0x20


FUNCS = {A_VA: "sub_00011000", B_VA: "sub_00011040", T1: "sub_00011080", T2: "sub_000110C0"}
FUNCS[MEMSET] = "sub_00011100"
FUNCS.update({va: "sub_%08X" % va for va in (G_A, G_B, FOO, BAR, DEL, HELP)})


def matched(tmp_path, alpha=ALPHA, foo=FOO_DTOR):
    p = tmp_path / "default.xbe"
    p.write_bytes(xbe_image(alpha=alpha, foo=foo))
    d = tmp_path / "libs" / "5849"
    d.mkdir(parents=True)
    (d / "xapilib.lib").write_bytes(library())
    image = xdklib.Image(str(p))
    funcs, defs = xdklib.load_libs(str(d))
    hits = xdklib.match(image, sorted(FUNCS), funcs)
    return image, xdklib.resolve(image, hits, funcs, xdklib.lib_for(defs))


# ── the reader ──────────────────────────────────────────────────────────


def test_archive_members_and_long_names():
    got = [n for n, _ in coff.members(library())]
    assert got == ["obj\\i386\\alpha.obj", "obj\\i386\\a_long_object_name.obj", "c.obj", "g.obj"]
    raises(coff.members, b"MZ\0\0", match="not a COFF archive")


def test_functions_are_masked_and_split():
    fs = {f.name: f for f in coff.library(library())}
    assert set(fs) >= {
        "_Alpha@4",
        "_Beta@8",
        "?Get@CThing@Dev@@QAEHH@Z",
        "?Peek@CThing@Dev@@QAEHH@Z",
        "_Tiny@0",
    }
    a = fs["_Alpha@4"]
    assert a.mask[7:11] == b"\1" * 4 and a.mask[12:16] == b"\1" * 4 and sum(a.mask) == 8
    assert [(off, t.name, typ) for off, t, typ in a.relocs] == [
        (7, "_Beta@8", coff.REL32),
        (12, "?g_State@Dev@@3HA", coff.DIR32),
    ]
    # The int3 padding after a COMDAT function is not its code.
    assert fs["_Beta@8"].code == BETA[:-2]
    # Two functions of one section end where the next begins.
    assert fs["?Get@CThing@Dev@@QAEHH@Z"].code == TWIN
    assert set(coff.definitions(library())) >= {"_Alpha@4", "_Beta@8", "?g_State@Dev@@3HA"}


def test_short_import_objects_are_skipped():
    data = archive([("imp.obj", b"\0\0\xff\xff" + b"\0" * 16), ("c.obj", obj([], []))])
    assert coff.library(data) == []


@pytest.mark.parametrize(
    "sym, readable, short",
    [
        ("_XInputGetState@8", "XInputGetState", "XInputGetState"),
        (
            "@RtlFindFirstSetRightMember@4",
            "RtlFindFirstSetRightMember",
            "RtlFindFirstSetRightMember",
        ),
        ("_memset", "memset", "memset"),
        ("?KickOff@CDevice@D3D@@QAEXXZ", "D3D::CDevice::KickOff", "CDevice_KickOff"),
        ("?SetFence@D3D@@YGKK@Z", "D3D::SetFence", "D3D_SetFence"),
        ("??0CIrql@DirectSound@@QAE@XZ", "DirectSound::CIrql::ctor", "CIrql_ctor"),
        ("??1CIrql@DirectSound@@QAE@XZ", "DirectSound::CIrql::dtor", "CIrql_dtor"),
        ("??_H@YGXPAXIHP6EPAX0@Z@Z", "vector_ctor_iterator", "vector_ctor_iterator"),
        (
            "??HD3DXVECTOR3@@QBE?AU0@ABU0@@Z",
            "D3DXVECTOR3::operator_add",
            "D3DXVECTOR3_operator_add",
        ),
        ("?g_pDevice@D3D@@3PAVCDevice@1@A", "D3D::g_pDevice", "D3D_g_pDevice"),
        (
            "??$__AddRef@VCMcpxAPU@DirectSound@@@DirectSound@@YGPAVCMcpxAPU@0@PAV10@@Z",
            "__AddRef<CMcpxAPU>",
            "AddRef_CMcpxAPU",
        ),
        (
            "__ehhandler$?Optimize@XGRAPHICS@@YGJXZ",
            "XGRAPHICS::Optimize (exception handler)",
            "XGRAPHICS_Optimize_EhHandler",
        ),
    ],
)
def test_undecorate(sym, readable, short):
    assert xdklib.undecorate(sym) == (readable, short)


@pytest.mark.parametrize(
    "lib, symbol, want",
    [
        ("D3D8", "?KickOff@CDevice@D3D@@QAEXXZ", "d3d8_device_kick_off"),
        ("D3D8", "_Direct3D_SetPushBufferSize@8", "d3d8_set_push_buffer_size"),
        ("XAPILIB", "_XInputGetState@8", "xapi_xinput_get_state"),
        ("CRT", "__SEH_prolog", "crt_seh_prolog"),
        ("CRT", "__CIpow", "crt_cipow"),
    ],
)
def test_names_follow_xbsdb(lib, symbol, want):
    assert xbsdb.name_for(lib, xdklib.plan_name(lib, symbol))[0] == want


# ── the match ───────────────────────────────────────────────────────────


def test_match_and_relocations(tmp_path):
    _image, res = matched(tmp_path)
    got = {va: (m.symbol, m.how) for va, m in res.functions.items()}
    assert got[A_VA] == ("_Alpha@4", "exact")
    assert got[B_VA] == ("_Beta@8", "exact")
    # memset is no XDK function: Beta's call names it, as the C runtime's.
    assert got[MEMSET] == ("_memset", "relocation")
    assert res.functions[MEMSET].lib == "CRT"
    # The twins match two names each, and nothing settles them.
    assert T1 not in got and T2 not in got
    assert [va for va, _ in res.ambiguous] == [T1, T2]
    assert res.ambiguous[0][1] == ["?Get@CThing@Dev@@QAEHH@Z", "?Peek@CThing@Dev@@QAEHH@Z"]
    # Alpha's DIR32 names the global; Alpha's call agrees with Beta's match.
    assert res.globals[STATE].symbol == "?g_State@Dev@@3HA"
    # Calls into exact matches: Alpha -> Beta, each ??_G -> its destructor
    # and the one operator delete.
    assert res.checks == (4, [])


def test_ties_go_by_discriminating_callees(tmp_path):
    _image, res = matched(tmp_path)
    got = {va: m.symbol for va, m in res.functions.items()}
    # Each ??_G is told apart by its destructor call, not the shared delete.
    assert got[G_A] == "??_GFoo@@QAEPAXI@Z" and got[G_B] == "??_GBar@@QAEPAXI@Z"
    assert got[DEL] == "??3@YAXPAX@Z"


def test_a_shared_callee_alone_settles_no_tie(tmp_path):
    # Foo's destructor is not in the game: G_B is still Bar's (its own
    # destructor call backs it), but nothing tells G_A apart, and the
    # shared operator delete does not.
    foo = bytearray(FOO_DTOR)
    foo[1] ^= 0xFF
    _image, res = matched(tmp_path, foo=bytes(foo))
    assert res.functions[G_B].symbol == "??_GBar@@QAEPAXI@Z"
    assert G_A not in res.functions
    assert G_A in [va for va, _ in res.ambiguous]


def test_static_functions_match(tmp_path):
    _image, res = matched(tmp_path)
    assert res.functions[HELP].symbol == "_helper"
    assert res.functions[HELP].how == "exact" and res.functions[HELP].lib == "XAPILIB"


def test_a_changed_byte_is_no_match(tmp_path):
    alpha = bytearray(ALPHA)
    alpha[1] ^= 0xFF
    _image, res = matched(tmp_path, bytes(alpha))
    assert A_VA not in res.functions
    # With Alpha gone, nothing names the global.
    assert STATE not in res.globals


# ── the command and the pipeline ────────────────────────────────────────


def with_xdk(root, tmp_path):
    G = host.g()
    write(
        os.path.join(root, "config", "symbols.toml"),
        '[[symbol]]\naddr = 0x00011040\nname = "dev_beta"\nkind = "function"\n',
    )
    m = G.m
    m["pipeline"]["symbols"] = "config/symbols.toml"
    m["pipeline"]["imported_symbols"] = "config/symbols.xbsdb.toml"
    m["pipeline"]["xdk_symbols"] = "config/symbols.xdk.toml"
    manifest.use(manifest.Game(root, m))
    G = host.g()
    with open(G.xbe, "wb") as f:
        f.write(xbe_image())
    fj = os.path.join(G.out, "disasm", "functions.json")
    write(fj, json.dumps([{"start": "0x%08X" % va, "name": n} for va, n in FUNCS.items()]))
    # xbsdb names Alpha otherwise, and Peek (an address xdklib leaves).
    scan = xbsdb.Scan(
        "1",
        [],
        [
            xbsdb.Hit("XAPILIB", 1, "fun", "stdcall", "AlphaSig", A_VA, ""),
            xbsdb.Hit("XAPILIB", 1, "fun", "stdcall", "Peek", T2, ""),
        ],
    )
    write(G.imported_symbols, xbsdb.render("x", scan, xbsdb.plan(scan, [], None), "0" * 64))
    d = tmp_path / "xdk" / "5849"
    d.mkdir(parents=True)
    (d / "xapilib.lib").write_bytes(library())
    return G, str(tmp_path / "xdk")


def test_command_writes_ranks_and_checks(d, tmp_path, monkeypatch):
    with fake_tree(d) as (root, _tk):
        G, libs = with_xdk(root, tmp_path)
        monkeypatch.setenv(xdklib.ENV, libs)
        a = types.SimpleNamespace(lib=None, check=False)
        xdklib.run(a)
        text = open(G.xdk_symbols, encoding="utf-8").read()
        assert 'xdk_build = "5849"' in text and 'source = "xdk-5849"' in text
        # The hand name holds Beta; xbsdb's other spelling is listed.
        assert "0x00011040 Beta: dev_beta" in text
        assert "0x00011000 xapi_alpha: xapi_alpha_sig" in text
        rows = {r["name"]: r["addr"] for r in symbols.load_imported(G.xdk_symbols)}
        assert rows["xapi_alpha"] == A_VA and rows["crt_memset"] == MEMSET
        assert rows["xapi_dev_g_state"] == STATE
        # No code reaches the file: names and notes only.
        assert ALPHA.hex() not in text and "558bec" not in text
        # Hand > xdklib > xbsdb: Alpha is xdklib's, Peek stays xbsdb's.
        got = {e["name"]: e["addr"] for e in pipeline.symbol_entries()}
        assert got["dev_beta"] == B_VA and got["xapi_alpha"] == A_VA
        assert "xapi_alpha_sig" not in got and got["xapi_peek"] == T2
        a.check = True
        xdklib.run(a)
        write(G.xdk_symbols, text + "# edit\n")
        raises(xdklib.run, a, match="not what xdklib writes now")


def test_command_needs_the_libraries_and_the_key(d, tmp_path, monkeypatch):
    with fake_tree(d) as (root, _tk):
        G, libs = with_xdk(root, tmp_path)
        monkeypatch.delenv(xdklib.ENV, raising=False)
        a = types.SimpleNamespace(lib=None, check=False)
        raises(xdklib.run, a, match="XBR_XDK_LIBS")
        a.lib = str(tmp_path)
        raises(xdklib.run, a, match="no XDK .lib files")
        G.m["pipeline"]["xdk_symbols"] = ""
        manifest.use(manifest.Game(root, G.m))
        raises(xdklib.run, a, match="xdk_symbols")


def test_missing_xdk_file(d, tmp_path):
    with fake_tree(d) as (root, _tk):
        G, _libs = with_xdk(root, tmp_path)
        raises(pipeline.symbol_entries, match="xdklib writes it")


def test_c_runtime_copies_and_compiler_labels():
    # A library's own copy of a C runtime function is the C runtime's.
    assert xdklib.crt_or("DSOUND", "_log10") == "CRT"
    assert xdklib.crt_or("DSOUND", "_fabsf@4") == "CRT"
    assert xdklib.crt_or("DSOUND", "_log10f@4") == "CRT"
    assert xdklib.crt_or("DSOUND", "?log10@@YAMM@Z") == "CRT"
    assert xdklib.crt_or("DSOUND", "?Stream@CThing@DirectSound@@QAEXXZ") == "DSOUND"
    assert xdklib.crt_or("D3DX8", "_deflate") == "D3DX8"
    assert xdklib.crt_or("XAPILIB", "_XapiInitProcess@0") == "XAPILIB"
    # A compiler label ends the function before it but is never a name.
    code = bytes(range(1, 17))
    label = coff.Function("$L45066", code, bytes(16), [], "x.obj")
    label2 = coff.Function("_$E1", code, bytes(16), [], "x.obj")
    real = coff.Function("_Real@0", code, bytes(16), [], "x.obj")
    assert [
        f.name for _lib, f in xdklib.candidates([("X", label), ("X", label2), ("X", real)])
    ] == ["_Real@0"]
