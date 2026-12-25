# XDK library names from your XDK: `xdklib`

A title links the XDK's libraries statically, so each library function it
uses sits in the XBE byte for byte, except the fields the linker filled in
(call targets, data addresses). `xdklib` reads the XDK's own release
`.lib` archives, masks those fields in each function, and matches the
result against the function starts `analyze` found. Where
[`xbsdb`](xbsdb.md) knows a few hundred signatures, this names most of the
library, D3DX8 and XGRAPHICS included.

It needs your own copy of the XDK libraries of the title's build. They are
never committed: the path comes from `--lib` or `XBR_XDK_LIBS`, and only the
names reach the repo.

```toml
[pipeline]
symbols = "config/symbols.toml"
imported_symbols = "config/symbols.xbsdb.toml"
xdk_symbols = "config/symbols.xdk.toml"
```

```
XBR_XDK_LIBS=~/xdk-libs mygame xdklib   # write config/symbols.xdk.toml
mygame xdklib --lib ~/xdk-libs --check  # fail when the file is not what a match writes
```

The folder holds `xapilib.lib`, `d3d8.lib`, `d3dx8.lib`, `dsound.lib` and
`xgraphics.lib`, either directly or in a subfolder named for the build
(`5849/`). The build is the XBE's XAPILIB version, so one folder with
`5558/` and `5849/` serves titles of both. Only the release archives are
read: retail titles link those, not the debug `*d.lib` ones (on BLiNX 2 the
debug set matches under a third as many functions, all small ones). Run it
after `analyze` and commit the file.

## How it matches

- **Archives:** the MS archive format (`!<arch>`, the linker and long-name
  members, then COFF objects). Short import objects are skipped.
- **Functions:** each function symbol (external or static) in a code
  section, up to the next function symbol in that section. A COMDAT section (`/Gy`) holds one
  function, so this splits both layouts. Trailing `int3`/`nop` padding is
  dropped. Every relocated byte is masked.
- **Exact match:** a function start whose bytes equal a library function's
  outside the masked fields. Functions with fewer than 8 fixed bytes (a
  `jmp` stub) are never matched directly.
- **Ties:** when one address matches two names, or one name matches two
  addresses (identical bodies), only the call fields where the candidates
  name different callees count: two `??_G` destructors differ in the
  destructor they call, not in the `operator delete` they share. The
  candidate with the most such calls landing on functions already named as
  its relocations say wins, but only if it beats every other candidate at
  that address and every other address that wants the name outright. A call
  that lands on a function named otherwise rules a candidate out. When
  nothing settles it, it is left out and listed.
- **Relocations:** each matched function's call fields (REL32) name the
  functions it calls, and its DIR32 fields name the globals it reads, when
  every caller agrees. That names C runtime helpers too (`memmove`,
  `_allmul`, `sprintf`); no archive defines those, so they get `crt_`. The
  calls also cross-check the direct matches. A call that lands on a function
  matched under another name is listed as folded (the linker merged two
  identical bodies). A library's own copy of a C runtime function (dsound's
  `log10`, `fabsf`) gets `crt_` too.

String literals, float constants, RTTI, kernel import slots (the toolkit
names those), compiler labels (`$L45066`: they still end the function
before them) and the game's own `main` are never named.

## The names

These follow xbsdb's `<lib>_<snake case>`, with the same prefixes and
rules ([xbsdb.md](xbsdb.md#the-names)), from the undecorated symbol:

| symbol | name |
|---|---|
| `_XInputGetState@8` (xapilib) | `xapi_xinput_get_state` |
| `?KickOff@CDevice@D3D@@QAEXXZ` (d3d8) | `d3d8_device_kick_off` |
| `?SetFence@D3D@@YGKK@Z` (d3d8) | `d3d8_set_fence` |
| `??0CIrql@DirectSound@@QAE@XZ` (dsound) | `dsound_irql_ctor` |
| `__SEH_prolog` (none: the C runtime) | `crt_seh_prolog` |

A C++ member is `Class_Name`, with the innermost scope as the class.
Constructors, destructors and operators get `ctor`, `dtor` and
`operator_add`. Overloads share a name, so the second and later ones get
`_2`, `_3`. Each row's note is the readable symbol
(`D3D::CDevice::KickOff`), its library and how it was found. The source is
`xdk-<build>`.

## Order of the names

Hand names, then port names, then `xdklib`, then `xbsdb`:

- an address that a hand entry (`symbols`, `names`) holds is left out, and
  is listed in the file's header beside the hand name;
- `xdk_symbols` is read before `imported_symbols`, so an exact match wins
  over a signature at the same address, and a name `xdklib` has is never
  given to another address;
- the header also lists every disagreement with xbsdb's file: the same
  address spelled otherwise, a name xbsdb puts elsewhere, and xbsdb names
  with no match here (those stay).

Put corrections in the symbol map. The next run rewrites this file.

## What stays private

The `.lib` files are the XDK's and stay on your machine. The CLI reads them
in memory and writes only names, notes and the XBE's sha256. Its tests use
synthetic archives. `--lib` and `XBR_XDK_LIBS` are read at run time, and a
game repo never commits the path.
