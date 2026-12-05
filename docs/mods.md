# Mod packages

A mod package is a folder with a `mod.toml`, a `README.md` and C sources
under `src/`. The CLI compiles it into the game at the next build: there
is no plugin loader and no prebuilt binary. A package is either:

- **built-in**: one of the game's own mods, in `<game>/mods/<id>/`,
  tracked in the game's repo and always built;
- **third-party**: a player's mod, kept in a **mods folder** outside the
  game's tree and added with `mods add`. It is off until the player
  switches it on (`mods.<id> = true` in the config), and the golden
  checks refuse a build that holds one.

A third-party mod is native code from someone else. It runs with your
rights, with no sandbox, and its code is in the game even while it is off
(off, it is not started). Add only mods whose source you trust.

## The mods folder

Third-party packages live outside the game's tree, so a clone with mods
stays clean. By default the folder is `<git-dir>/xbr/mods/` (beside the
CLI's build records); `--mods-dir DIR` or `XBR_MODS_DIR` names another.
The first command that names one records it in `<git-dir>/xbr/mods-dir.toml`;
every later command without a name uses it, and a command that names
another is refused (`refused: mods_dir`) unless it adds `--mods-dir-move`.

`<mods-dir>/registry.toml` lists each package: `in_build`, `origin`
(`path`, `zip` or `git`), `source`, `ref` and `commit` for git, the
content `sha256`, when it was added, and `removed` (its folder is gone
but an install still holds its code). Only the CLI writes it.

A git package's clone is kept in `<mods-dir>/.cache/git/<id>/`; `mods
update` fetches into a copy of it rather than cloning again. The package
folder itself holds the commit's files without `.git/`. A clone that
grows past 256 MiB is stopped and refused.

The default mods folder lives in the checkout's git dir, so `git worktree
remove` on a worktree deletes that worktree's mods folder and registry
with it (a `--mods-dir` outside the worktree survives). In a game tree
that is no git checkout the default is `<root>/.xbr/mods/`, which the
generated list names by its absolute path, as any folder outside the
game's tree.

`mods add PATH` checks the folder before copying a byte: the caps below
(file count, size, total), links, and a folder that holds the mods folder
are refused. A source that exists on disk is taken by its whole name, so
`#` in an archive's name is no git ref; a source starting with `-` is
refused.

## mod.toml

Schema 1. Unknown keys are refused, so a typo is never silently ignored.

```toml
schema = 1

[mod]
id = "fixture_counter"          # C identifier: the folder, mods.<id>, <id>_mod
kind = "source"                 # the one kind this CLI builds
name = "Fixture counter"
version = "1.0.0"
authors = ["You"]
license = "MIT"                 # SPDX id or LicenseRef-...
description = "One line."
homepage = "https://..."        # third-party: required, where to report a problem
default = "off"                 # third-party: always "off"
# order = 100                   # registration order, 0..1000000; ties by id;
                                # third-party: 100 or more (after the built-ins)
# golden = "inert"              # built-ins: inert, stock-at-1x or reference
# enable = { key = "<id>.enable", kind = "bool" }   # built-ins: the switch, a key <id>.*

[game]
id = "blinx1"                   # the game's slug
# releases = ["ntsc-v6"]        # the releases it builds for (default: all)

[requires]
mod_api = 14                    # third-party packages need 14 or newer

[names]
uses = ["gfx_lens_flare"]       # game names its sources use
# optional = [...]              # used only under #if XBR_HAVE(name)

[[name]]                        # names the package adds to the game's
name = "fixture_counter_probe"
kind = "function"
addr = 0x000179E0

[hooks]
functions = ["name:fixture_counter_probe"]   # VA, sig:<name> or name:<name>
# skip = [...]                  # entries whose body the mod may skip
# st0 / no_st0 = [...]          # float return overrides
# seeds = [...]                 # function starts analyze misses

[build]
sources = ["src/fixture_counter.c"]
include_dirs = ["src"]
defines = ["FIXTURE_COUNTER_STEP=1"]   # NAME or NAME=VALUE, VALUE of [A-Za-z0-9_.+-]
# entry = "fixture_counter_mod" # the accessor (default <id>_mod; third-party: <id>_...)

[[env]]                         # third-party only
id = "FIXTURE_COUNTER_LOG"      # <ID> or <ID>_...
tier = "CONFIG"                 # CONFIG: RECOMP_<ID>[_...]; TRACE, DEBUG: <id>[_...] of [a-z0-9_]
name = "RECOMP_FIXTURE_COUNTER_LOG"
help = "1: log each counted call."   # no quote, backslash, control character or "??"
```

A third-party package lists each `[[env]]` row's name in its README;
`mods check` names a row the README lacks.

### What a package may hold

At its top: `mod.toml`, `README.md` (required), `LICENSE*`, other `.md`
and `.txt` files, `.gitignore` and `.gitattributes` (no other `.toml`). Below it:
`src/` (`.c`, `.h`), `releases/` and `examples/` (`.toml`, `.md`),
`tests/` (`.py`, `.toml`, `.json`) and `docs/` (`.md`, `.png`, `.jpg`).

Refused, each named: links, a path that leaves the package, a file over
1 MiB, more than 2,000 files, CMake files, shell, PowerShell and batch
scripts, Python outside `tests/`, files named like the game's data (`.xbe`,
`.iso`, `.xiso`, `.xpr`, `.xwb`, `.xsb`, `.xmv`, `.wmv`) and files whose
bytes look like it (an XBE header, an ISO 9660 or an Xbox disc image
signature). Nothing in a package runs while it is added or built, except
its C sources, compiled.

## The build set

`build`, `all`, `analyze`, `package` and the pipeline stages take the
game's built-in packages plus the third-party packages `in_build` in the
registry (`--no-user-mods`: the built-ins alone). `bench` always builds
without third-party packages, so its builds and goldens are the game's
own. A game whose CMake has no `xboxrecomp_mods()` call compiles no
package in: its third-party packages are left out with that reason (no
names, slots, version or record of theirs), unless a developer sets
`XBR_MODS_UNCOMPILED_OK=1`, which takes them anyway with a warning. In
`(order, id)` order:

- a package for another game or release, or one that needs a newer mod
  API, is left out, with the reason (`mods list` shows it);
- its `[[name]]` rows join the game's names in `<out>/mods/names.toml`,
  its `releases/<id>.toml` rows the game's release maps in
  `<out>/mods/releases/`, and its seeds `<out>/mods/seeds.json`; the
  game's own files are never written;
- its hooks join the game's `[mods] hook_functions`; when it adds one,
  the merged slot file goes to `<out>/hooks/hook_functions.json`;
- an entry two packages (or the game and a package) both list is one
  slot; only one package may skip a function's body, and st0 overrides
  must agree;
- a third-party package's `st0` or `no_st0` on an entry it does not own
  (the game's, or an earlier package's) must say what the slot already
  is (the stack walk's result, or the owner's override); one that would
  change it is a clash;
- where a third-party package clashes with the game (a name, a hook on a
  function the game's C defines, an env row), the game wins: the package
  is left out with the reason, and the rest builds. A built-in that
  clashes stops the build.

A clash only `analyze` can see (a hook on a function that is not a
function start, say) leaves the package out in a second pass of the
`hooks` stage. When that package had added seeds or names, the analysis
runs again without it in the same run, so `gen/` and its key never hold
anything of a package left out. The reason is kept in
`<out>/mods/refused.json`, keyed on the package's bytes, the game's own
analysis inputs (the XBE, the toolkit's tools, the seeds, names, release
maps, manual file and `[mods]`) and the rest of the build set: removing
the package it clashed with brings it back.

The build set is merged before any staleness or source check (`build`,
`bench`, `package android`), so a `gen/` made with the built-ins' hooks
and seeds is judged with them. When `gen/` was generated with third-party
packages the build set now lacks, the stale message says so and names
`--no-user-mods` for the regenerate.

`<out>/mods/` holds the merged files of the last build set that ran.
`bench` builds without third-party packages, so a bench and a modded
build in the same tree rewrite each other's merged files (and `gen/`, when
the packages add hooks or seeds): each run regenerates what the other
left, and the stale check says why.

The build writes `<out>/mods/xbr_mods.c` (the table), `xbr_mods.cmake`
(the list, the toolkit's schema 1) and, when a third-party package has
`[[env]]` rows, `recomp_env_mods.h`, each only when its bytes change, and
passes `-DXBR_MODS_CMAKE=<out>/mods/xbr_mods.cmake` to CMake. The game's
CMake compiles them in with the toolkit's `xboxrecomp_mods(<exe>)`; a game
without that call builds, with a warning that its packages are not
compiled in. Before the link, the build compiles the third-party
packages' objects with the target's own compiler and flags (Ninja), then
reads their sections with an objdump that reads the target's format
(llvm-objdump: llvm-mingw's for Windows and Linux, the NDK's for Android):
a package with code that runs at program start or exit (`.init_array*`,
`.fini_array*`, `.ctors*`, `.dtors*`, `.preinit_array`, `.init`, `.fini`,
`.CRT$XC*`/`$XD*`/`$XI*`/`$XP*`/`$XT*`/`$XL*`, `__mod_init_func`,
`__mod_term_func`, `__init_offsets`) is refused. A check that cannot run
(no Ninja build tree, a package with no objects in it, no such objdump)
refuses the build while a third-party package is in it. The check reads
section names: it stops a package that starts code by accident, not one
written to hide it (a Mach-O section of another name with the init type,
say). A third-party mod is code you trust, as said above.

A configure that never runs the CLI (an IDE) reads the game's tracked
built-in table, `mods/xbr_mods.builtin.{c,cmake}`, written by
`mods generate --builtin`.

### What a build records

- `xbr_mods.json` beside the exe: the build set (`id`, `version`,
  `origin`, `sha256`, `third`) and what was left out. `golden` reads it:
  a build with a third-party package is refused unless
  `--allow-user-mods`, and its verdicts are then marked non-reference. An
  exe with no record (built before mod packages) runs as the game's own
  build, with a note.
- `manifest.json` in a bundle: `mods`, the same rows. A bundle record
  says `modded` when one is third-party.
- The version's options digest (`-o<6 hex>`) includes the third-party
  packages (`id`, `version`, `sha256`); a build without any keeps its
  version.
- `package --plan --json`: `output.mods` with `packages`, `skipped` (left
  out, with the reason) and `dropped` (third-party mods the base or the
  install has that this build drops); each base row has its `mods`.

## Switching a mod on and off

`mods enable ID` and `mods disable ID` write one line in the config of
this computer's install (or `--seed FILE`): no build. A third-party
package's switch is `mods.<id>`; a built-in's is its `[mod] enable` key
(a bool, or an enum's `on`/`off` value). `disable --unload` writes
`mods.<id> = false`, so the mod is not even started. A built-in whose
switch follows `display.aspect` is refused (`refused: aspect`): set the
aspect instead. A mod's own settings are flat keys under `[mods]`
(`"fixture_counter.step" = 2`), never a `[mods.<id>]` table, which would
clash with the switch. A missing config is seeded from the install's
`config.seed.toml`; the old one is kept as `config.toml.bak`.

## Rebuild cost

Each package's `rebuild_cost` says what adding or removing it reruns:
`compile` (the build only), `recomp` (it adds names, hooks or release
rows: `hooks`, `recomp`, build) or `analyze` (it adds seeds: the whole
pipeline). `estimate_s` sums this folder's own timings
(`build-logs/timings.json`), or is null before a first run.

## Writing one

`mods new ID --out DIR` writes a package from the toolkit's mod template
(`--builtin` for one of the game's own, in `mods/`), outside the game's
tree. `mods check DIR` runs every static check; `--compile` builds its
objects against the toolkit's headers and the game's `gen/recomp_names.h`
and checks its exports (a third-party package's start with `<id>_`, none
shared with another package or the game) and, on host objects, start
code (an early warning: the build's own check reads the target's); `--describe`
compares `default` and `[mod] enable` with a built exe's descriptor;
`--test` runs its `tests/` (third-party packages only when named) under pytest with `XBR_GAME_ROOT`,
`XBR_TOOLKIT_DIR`, `XBR_CLI_DIR` and `XBR_MOD_DIR` set.
