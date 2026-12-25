# Derived names

The XDK side of a game gets its names from the libraries (`xdklib`,
`xbsdb`). The game's own code and its middleware stay `sub_XXXXXXXX`
until someone learns what each function does. `derive` names the part
of it that the analysis already explains, and gives every name a tier,
so a name that is only probable never reads as certain.

```toml
[pipeline]
derived_symbols = "config/symbols.derived.toml"
```

```
<game> derive                 # this game alone
<game> derive --peer ../other # with another game of the same engine
<game> derive --check         # fail when the file is stale
```

`derive` reads `analyze`'s output (`functions.json`, `xrefs.json`,
`strings.json`), the XBE and every other names file of the game (the
symbol map, the port names, xdklib's and xbsdb's files). It writes only
`derived_symbols`, a symbol map ([symbols.md](symbols.md)) with one more
key per row, `tier`. Run it again after `analyze` or after any names
file changes. `--check` fails on a stale file; it needs the peer's
analysis too, so a game runs it where both games are set up rather than
in its own unit tests.

## Where it sits

The pipeline reads `derived_symbols` after every other names file, so a
derived name only ever fills an address that is still `sub_`: a hand
name, a port name or an XDK name at the same address or with the same
name wins, and the derived row is left out. Derived names reach gen
(identifiers and doc blocks), Ghidra and crash reports like any other.

They are not port names ([names.md](names.md)): a later run may rename
or drop a row, so `XBR_FN`, `name:` hooks and seeds by name do not see
them. To use one in hand-written code, or to fix one, move the row to
the symbol map with a `source`; the next `derive` leaves it out.

## Tiers

| `tier` | meaning |
|---|---|
| `exact` | follows from the bytes or the strings with no judgement: the function's own error string names it, it is one `jmp` to a named function, the other game's function has equal masked bytes |
| `likely` | strong evidence, not proof: a 0.9 similar body in the other game, most of its strings naming one identifier, a small function whose only call goes to a named one |
| `guess` | weak evidence: a 0.6 similar body in the other game |

A guess name ends in `_guess`, so every call site in gen shows it; the
note of every row but an exact one starts with its tier (`likely: ...`),
and the note lands in gen's doc block above the function. A name built
from another name takes the weaker of the two tiers; a names file's row
counts at its own `tier` (none: exact), so a likely hand name only ever
hands on likely names.

## The passes

Each pass names only `sub_` functions, and they run in rounds until no
round adds a name, so one pass's name feeds the next (a middleware name
crosses to the other game, where its thunk then gets a name).

- **strings**: middleware writes its own function names into its error
  text (`E02080804 ADXT_Create: parameter error`, `cvFsClose #1:handle
  error`, `...is NULL.(ADXF_Stop)`). A function whose strings name one
  API-shaped identifier (a module prefix and a verb: `ADXT_Create`,
  `mwSfdPause`, `adxt_trap_entry`), that no other function's strings
  name and no function already has, takes it (exact; likely when most but
  not all of its strings agree). A name followed by `return`, `failed` or
  `function`, and a COM method (`IDirectSoundBuffer_Lock`), is the callee
  that failed, never the function. A string read inside a tail-jump entry
  belongs to the body around it.
- **thunk**: one `jmp` to a named function: `<name>_thunk`.
- **alias**: a tail-jump entry inside a named function's body:
  `<name>_at_<hex offset>`.
- **wrap**: at most 12 instructions, one callee, no data operand:
  `<name>_wrap` (likely: it may still shape the arguments).
- **table**: a run of function pointers in a data section starting at a
  global the maps name: `<table>_<index>`.
- **cross** (`--peer`): the release matcher (`match.py`) pairs the two
  games' functions, as `cross_match` does, and a call-sequence pass adds
  pairs inside changed functions: a pair's ordered callees are aligned
  with the paired ones as anchors, and runs of unpaired callees of equal
  length pair in order when `match.plausible` allows. Equal masked bytes
  of a function above the matcher's minimum size carry the donor's tier
  (a smaller equal pair proves little, so it is a guess); a 0.9 similar
  pair at most likely; a 0.6 similar pair a guess. Only names that say what a function is cross: a
  names file's, derived strings and cross names, and a disassembler or
  Ghidra label of more than one word (a bare C runtime label such as
  `inc` or `flush` could clash with a host's or the runtime's own name).
  Thunk, alias, wrap and table names are worked out again on each side.
- A name that ends in its own address (`atexit_002D5678`) gets the other
  game's address when it crosses.

The two games run in the order of their slugs, so `derive --peer` from
either game writes the same rows for both.

## Names

A middleware name keeps the middleware's spelling, like the XDK names
(`ADXT_Create`, `ADXT_Create_thunk`). In a `[[pipeline.middleware]]`
range ([symbols.md](symbols.md#middleware)) any name not in the
library's own spelling (its `own` prefixes) takes the range's prefix:
`cri_xapi_close_handle_wrap`. A function in a range is not named twice
when a names file already has the prefixed name.
A structural name extends the name it comes from. Both may break a
game's own naming convention (subsystem prefixes, lower case): a game's
tests check that convention on its hand map, not on this file. The CLI
refuses what `reserved()` refuses ([symbols.md](symbols.md)) and any
name already used.
