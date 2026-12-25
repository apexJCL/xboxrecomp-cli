# XDK library names: `xbsdb`

Most of a title's code that is not the game is the XDK's libraries,
linked in: D3D8, DirectSound, XAPI, XGRAPHICS, the C runtime. The symbol
map ([symbols.md](symbols.md)) names what a person has learnt;
`xbsdb` names the library functions that
[XbSymbolDatabase](https://github.com/Cxbx-Reloaded/XbSymbolDatabase)
(Cxbx-Reloaded's signature database, MIT) recognises, with no XDK files of
your own.

```toml
[pipeline]
symbols = "config/symbols.toml"
imported_symbols = "config/symbols.xbsdb.toml"
```

```
mygame xbsdb            # scan game_files' XBE, write config/symbols.xbsdb.toml
mygame xbsdb --check    # fail when the committed file is not what a scan writes
```

Run it after `analyze`, so the scan's addresses are checked against the
function starts, and commit the file. Builds read the file and never run
the scan: XbSymbolDatabase is fetched (a shallow fetch of the commit
pinned in `xbsdb.py`) and built with its own CMake, under a small scanner
in `xbsdb_harness/`, only on the machine that runs `xbsdb`. It needs git,
CMake and a C compiler; the wizard and player builds need none of it.

## What it covers

Only what an HLE emulator patches: about 260 D3D8, 340 DirectSound, 100
XAPI and a dozen XGRAPHICS signatures, plus XACTENG, XNET and XONLINE for
the titles that link them. Nothing of D3DX8 or the C runtime. On BLiNX 2
that is about 250 functions and 50 globals of some 5,800 library
functions: the D3D and DSOUND entry points, the XAPI thread, file and
device calls. The rest of the library stays `sub_`.

## The names

`<lib>_<snake case>`, the library's prefix from the XBE library it was
found in (`xapi`, `d3d8`, `dsound`, `xgraphic`, `xacteng`, `xnet`,
`xonline`):

| XbSymbolDatabase | name |
|---|---|
| `CreateThread` (XAPILIB) | `xapi_create_thread` |
| `XInputGetState` (XAPILIB) | `xapi_xinput_get_state` |
| `CDirectSound_CreateSoundBuffer` (DSOUND) | `dsound_create_sound_buffer` |
| `IDirectSound_CreateSoundBuffer` (DSOUND) | `dsound_create_sound_buffer_iface` |
| `D3DDevice_Swap` (D3D8) | `d3d8_device_swap` |
| `D3D_g_pDevice` (D3D8, a global) | `d3d8_p_device` |

A C++ class's letter (`CDevice`, `IDirectSound`) and the words that repeat
the library (`D3D`, `DirectSound`, `Xapi`, a global's `g_`) are dropped.
When two symbols would share a name, the class member keeps it, an
interface wrapper gets `_iface`, and any other gets `_2`, `_3`; a name a
hand entry or another function already has is never taken. The note of
each entry is XbSymbolDatabase's own name, library, calling convention and
arguments, and lands in gen's doc block like any map note.

## Hand names win

Every name in `[pipeline] symbols` and `[pipeline] names` wins over the
imported file:

- an address a hand entry holds is left out of the imported names, and
  `xbsdb` lists it in the file's header (XbSymbolDatabase's name beside
  the hand name), so a wrong hand name is easy to spot;
- an imported row whose name a hand entry holds is dropped when the names
  are read.

Put a correction in the symbol map, never in the imported file: the next
scan rewrites it. Names that `xdklib` matched from your XDK's own `.lib`
files ([xdklib.md](xdklib.md)) also win over this file.

## Where the names go

Exactly where the symbol map's go: function names into functions.json and
gen's identifiers (definitions, calls, the dispatch table), notes into the
doc blocks, globals into the trailing comments ([symbols.md](symbols.md)).
As port names ([names.md](names.md)) they work in `XBR_FN(name)`, `name:`
hook entries, seeds by name and the mods' names, for the reference
release only: a release map places `names.toml`'s rows, and an imported
name is the reference's alone. The file is part of the generation key.

## Licence

XbSymbolDatabase is MIT (`LICENSES/XbSymbolDatabase-MIT.txt`). No code of
it is in the CLI or the games; the scanner links it on the maintainer's
machine. The names it reports are the XDK's identifiers.
