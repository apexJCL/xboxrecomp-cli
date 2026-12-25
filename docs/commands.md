# Command reference

Every command runs through the game's wrapper (`./mygame` on macOS and
Linux, `mygame` or `mygame.cmd` on Windows, `py -3 mygame.py` anywhere),
which passes it to `xbr` with the game's root and name. `./mygame --help`
prints the player and developer commands; `./mygame <command> --help` the
options of one. A game is a directory with a `game.toml`
([manifest.md](manifest.md)).

## Player commands

### `mygame PATH`

`mygame package <this computer's target> --dump PATH`: imports the disc
image or dump folder at `PATH` (as `import` below), then packages. Any
other `package` option follows the path (`mygame PATH --replace`,
`mygame PATH --hud-pack`). A command name wins over a folder of the same
name; a path that does not exist is an error, not a command. A game
whose `game.toml` has no `[package]` table only imports (`mygame import
PATH`); the package-only options (`--hud-pack` and the like) do not apply
there.

### `mygame import PATH`

Put the dump in `game_files/` from a disc image (`.iso`, `.xiso`, any
extension: the image is recognised by its XDVDFS descriptor, at any of the
usual partition offsets) or a folder holding `default.xbe` (the disc's
root). Before anything is written it checks the XBE's title ID against
`xbe.title_id` (another game is refused by name; another release of this
game, whose certificate names it by its alternate title IDs or its title,
is imported with an "another release" warning), every file name (one
Windows refuses, a directory loop, nesting deeper than 32) and the free
space. The files land in `game_files.partial/` first and are renamed into
place, so an interrupted import leaves the old `game_files/` as it was; the
next run tidies up. A folder is cloned on APFS (no extra space on the same
volume) and copied elsewhere.

`game_files/.xbr-dump.json` records the source, so running it again with
the same source is a size check and nothing more. A `game_files/` that
already holds the same files is adopted (the record is written, nothing is
copied). One that holds anything else is never replaced unasked:

| Option | Effect |
|---|---|
| `--replace` | replace a `game_files/` that holds another dump; the old one moves to `game_files.old/` and is removed once the new one is in place. Saves and the pipeline's files (`game_files_exclude` names) carry over, unless the source has its own |
| `--check` | compare the source with `game_files/` by name, size and sha256 and list the differences; writes nothing, exit 1 on a difference |
| `--link` | developers: make `game_files/` a link to the folder instead of a copy (no record, not on Windows); the pipeline then writes its analysis into that folder |

An archive (`.zip`, `.7z`, `.rar`) has to be extracted first, and a
`.cue`/`.bin` set is imported through its `.bin`.

### `mygame`

Package for this computer: `macos` on a Mac, `steamos` on Linux, `windows`
on Windows (the first of `package.targets` the host can make when the game
has no bundle for the host). Runs `setup`, the pipeline and the build first
when something is missing or out of date, after printing a plan of the
steps and why each runs.

### `mygame package <windows|steamos|macos|linux>`

A private bundle for one target in `dist/`. Needs `[package]` in `game.toml`.

| Option | Effect |
|---|---|
| `--dump PATH` | import the disc image or dump folder first, as `import PATH`; the plan shows it as its first step |
| `--replace` | with `--dump`: as `import --replace` |
| `--no-build` | package the existing build as it is |
| `--allow-debug` | package a non-Release build |
| `--allow-nonstock` | package with a non-stock CMake value (`build.nonstock_vars`, or the enhancements layer off); recorded in `manifest.json` |
| `--archive` | windows: also a stored `.zip` of the folder |
| `--hud-pack [DIR]` | put the HUD texture pack (default `dist/enhance/hud/`) in the bundle and enable it in its `config.default.toml`, which the game reads on first installs and upgrades alike |
| `--texture-pack [DIR]` | put your texture pack (default `dist/enhance/textures/`) in the bundle instead of a HUD pack, and enable it the same way; refused with `--hud-pack`. Over a base with a HUD pack it replaces it, and the plan says so |
| `--texture-preset NAME` | make the pack of this preset first (`enhance textures build`), then as `--texture-pack`; the plan's `textures` row gives the estimate |
| `--keep-texture-pack`, `--clear-texture-pack` | as `--keep-hud-pack` and `--clear-hud-pack`, except that a whole-game pack is never made again: a kept one comes from the store or `dist/enhance/textures/` |
| `--seed-config FILE` | a `config.toml` with the player's options (the build wizard writes it), staged as `config.seed.toml`; each installer copies it to the data folder's `config/config.toml` only when that file does not exist yet. Every key must be one `config.default.toml` has |
| `--out OUT` | output directory (default `dist/`) |
| `--plain` | plain line output, no live progress (also when not a terminal, or `CI=1`), and a heartbeat line every 20 s of silence (`  <step> ... m:ss | <last line>`) |
| `--verbose` | show every tool's output as it runs (implies `--plain`); it always goes to `build-logs/` too |
| `--no-setup` | never run `setup`, even when something is missing |
| `--reconfigure` | configure the packaging build tree afresh |
| `--system-tools` | use the host's cmake and ninja instead of the venv's |
| `--verify` | hash every recorded output and game file instead of trusting size and mtime (for a folder copied or restored from elsewhere) |
| `--plan [--json]` | only say which stages would be reused and which would run, and why, with estimates from `build-logs/timings.json`, and list the bundle records as `bases`; runs and records nothing |
| `--clean[=all]` | rebuild everything: drop the build state, `build-pkg-*/` and the staging trees first; `gen/` stays when its key is current. `--clean=all` also drops `gen/` and the analysis cache, which then rerun |
| `--keep-bundles N` | bundles of the target kept in the output folder (default 2; `all` deletes none) |
| `--keep-stage` | keep the staging tree `OUT/.stage-<target>/` after a successful run, so the next run reuses it in place (by default it is removed; a failed run always keeps it) |
| `--jobs N` | compile N jobs at once, and N HUD workers (default: as many as the free memory and the cores allow; see Build jobs below) |
| `--ccache` | compile through ccache (default: `[build] ccache`, off; see `build`) |
| `--ignore-disk-space` | build even when a volume looks too small: a warning instead of the `disk` refusal (for a filesystem that compresses or deduplicates) |

`package` builds in its own tree (`build-pkg-win/`, `build-pkg-macos/`,
`build-pkg-linux/`) with
the stock options from `build.stock_cmake`, so the developer's `build/`
keeps its settings. It refuses a missing or foreign dump (`xbe.title_id`),
an empty `gen/` (and, with `--no-build`, one being regenerated), and a Debug
or non-stock build without the override; a stale `gen/` is regenerated
first. A dump whose `default.xbe` is not in `xbe.sha256` packages with a
warning and `"xbe": "unknown"` in the manifest.

A second run reuses what is current. Each stage (import, generate, icon,
build, stage, wrap) records the key it ran with in
`$(git rev-parse --git-dir)/xbr/build-state.json` (`<game>/.xbr/` outside
git), never in the tree, so `git status` stays clean. A stage is skipped
when its key matches and its outputs are unchanged (size and mtime; sha256
when they differ or with `--verify`), and prints `current`; otherwise it
says why it runs. A toolchain change configures the build tree afresh. The
payload is staged in `dist/.stage-<target>/`, game files and a
`--hud-pack` or `--texture-pack` by clonefile (hard links where the
filesystem has no clones, copies only across volumes). A successful run removes the stage once
the bundle is made, and the next run stages afresh; `--keep-stage` keeps
it, updated in place by the next run. A failed run always keeps it, for
a look at what was staged. `manifest.json` is always written
again, and the bundle is remade only when it changed: a new commit with
the same files still gets a bundle that names it. The version and the
manifest's `built` take their time from `SOURCE_DATE_EPOCH`, else the
newest commit of the game and the toolkit, so two builds of the same
inputs agree. A build that is not stock (`--seed-config`, `--hud-pack`,
`--allow-debug` or `--allow-nonstock` on a tree that needs them) adds
`-o<6 hex>` to the version, a digest of those options and the CMake
values, so two builds of one commit with different options never share
a version; a stock build keeps the plain format.

Each wrap also copies its `manifest.json` to
`.git/xbr/bundles/<target>/<sha256>.json` (about 100 KB): the base a
patch is made against. The newest 2 bundles of the target stay in `dist/`
and older ones are deleted, and the same for patches (`--keep-bundles N`,
`all` for none; only when the output folder is inside the game folder,
only names the package makes, and only once the wrap has succeeded);
their manifest records stay. A deleted bundle's `.package-record.json`
goes with it when the record reached benchdb (a db or this host's inbox),
and stays as its only copy otherwise.

`--plan --json` prints one document: `stages` (each with `stage`,
`action` `reuse` or `run`, `why` and `estimate_s`, the step's last
duration on this machine, `null` when it has none yet; `enhance hud`
defaults to 6 s; a `generate` that runs also has `steps`, the pipeline
stages it reruns), the total `estimate_s`, `unknown` (stages that run
with no timing yet), `version` and `bases` (`version`, `made`, `sha256`,
`size`, `on_disk`, newest first). A stage that runs makes every stage
chained on it run; the wrap of an unchanged stage is judged by what its
manifest names (commits, built time), and the run decides by the
manifest's sha256.

When the game's `config.default.toml` sets `[present] pacing = "sleep"`,
the bundle's README.txt gets a paragraph saying that `"spin"` is the
console-original timing and how to switch to it, and `package` prints the
same as a `note:` after the `bundle:` line, before the PRIVATE notice. A
game that ships `"spin"` or omits the key gets neither; a defaults file
that is not valid TOML gets one `WARNING:` line and no note.

### Build jobs and disk space

`build`, `all` and `package` size the compile to the memory free when they
start. A generated `gen/` file can take more than a gigabyte to compile,
so the CLI keeps a reserve (10% of the RAM, 1 to 2 GiB) and fits as many
`gen/` jobs in the rest as it can, at least one and at most the cores.
With Ninja and CMake 3.24 or later the `gen/` objects go in a Ninja pool
of that depth and the small runtime files fill the remaining memory
(256 MiB each); otherwise the whole build runs at the `gen/` depth. When
the free memory is unknown it runs 4 jobs (or fewer cores). On Linux a
cgroup limit counts too. The per-job figure is the larger of
`build.resources.gen_job_mib` (else an estimate from the largest `gen/`
file) and the largest compile this folder has measured, which is kept in
`.git/xbr/resources.json`. `--jobs N` sets the count and warns when it is
more than the memory holds. The job count never changes the output: the
pool's values are not in the compile key, the version or the manifest.

The package log says the decision as the compile starts
(`build: 7 jobs, generated code 6 at a time (9.7 GB available, about 1.3
GB per job)`) and the largest compile after it. The analyze tools warn
before they run when the largest one (`build.resources.tool_mib`) does
not fit in the free memory. Nothing caps memory; low memory only lowers
the job count.

Before anything runs, `build`, `analyze`, `all`, `package` and `enhance
hud` add up what their stages will write, per volume: the import, what
`setup` fetches, the analysis and `gen/` (`build.resources.generate_mib`),
the build tree (`tree_mib`), a HUD pack, the bundle (the game files for a
full one, the payload for a patch), and 1 GiB of slack per volume. A
stage that is current counts nothing: `package` counts the stages its
`--plan` would run. Before the first import, doctor counts the game files
as `build.resources.game_files_mib`. When a volume has
less free space, the command stops with a `disk:` message that lists each
stage's share and how to free space, and `refused: disk`.
`--ignore-disk-space` builds anyway. `import` keeps its own check.

A developer machine can also keep a floor of free space, whatever one
build needs: `[disk]` in the workspace's private `benchdb.toml` (the one
`benchdb` reads; one per machine, never in a repo).

```toml
[disk]
min_free_gb = 80        # heavy commands (default 20; 0: no floor)
light_min_free_gb = 2   # light ones (default 2; 0: no floor)
```

Heavy commands write gigabytes on this machine: `build`, `all`,
`package` (not `--plan`), `extract`, `golden run` and `golden play`, and
`bench build`, `all` and `integrate` when this machine compiles. Light
ones write logs, pulled frames or an exe: `bench run`, `golden`, `pacing`,
`logs`, `sync` and `buildhost`, any bench verb when `BENCH_BUILD_HOST` or
`BENCH_BUILD=host` compiles elsewhere, and `frames compact` (which frees
space). Under the floor the command stops before it starts with a `disk:`
message: the free space, the floor and its file, the five largest entries
two levels under the workspace, the `benchdb plan` line for them, and
`refused: low-disk`. `--low-disk-ok` runs that one command anyway, with a
warning. The check reads the machine that runs the command, so a build on
`BENCH_BUILD_HOST` driven from a machine under its heavy floor still
starts, and the build host's own `build` reads its own config. Without a
workspace config (a player's machine) there is no floor.

### `mygame doctor`

What this host has (uv, the venv, llvm-mingw, makensis, the toolkit and CLI
pins, the dump, `gen/`), which targets it can package, and `next:` the first
thing to do. A toolkit clone off its pin is a problem that names the
clone's HEAD and the pin (see [the toolkit pin
check](#the-toolkit-pin-check)), and a clone with files changed by hand
gets a warning. With `XBOXRECOMP_DIR` naming another toolkit, a line says
that the pin is not checked. `memory:`, `cores:`, `disk:` and `build jobs:` say what a
package on this host would run with (Build jobs above), with a warning
when memory or disk is low (never a problem: doctor builds nothing).
`features:` names what the toolkit checkout has of the fork's
parts and what it lacks: the env table, the enhancements layer (which
reads `config.toml`), the D3D11 and Metal renderers and recomp's
`--spin-waits`. Upstream xboxrecomp has none of them, so a build on its
pin runs on the CPU rasteriser with stock settings. A warning names a
build tree whose CMake cache keeps `XBOXRECOMP_ENHANCE` off while
`build.stock_cmake` turns it on (a tree configured before the game did:
`build` configures a tree once), with the `build -- -DXBOXRECOMP_ENHANCE=ON`
that turns it on. Exit 1 when the game's
steamos target is blocked, or when anything is missing for a game without
one.

`defaults:` compares the game's `config.default.toml` (under
`package.content`, else `packaging/`) with the toolkit's option defaults,
the file `new` writes, and names each key set to another value, such as
`present.pacing = "spin" (toolkit "sleep")`. A game may keep one on
purpose, so it is a note: it never changes `next:` or the exit status.
Keys the toolkit file lacks (the game's own, `[input]`) are not compared.
A second note names the template's rows the file leaves out, commented
rows included (`present.shader`, the `[textures]` table): the toolkit's
default holds for them, but a player reads the file for the options there
are, so each goes in, set or as a comment. The menu rows are left to the
`warning: menu:` lines.
Only a build with the enhancements layer (`-DXBOXRECOMP_ENHANCE=ON`) reads
the file; without it the line still checks the file the release ships.

`warning: menu:` lines follow in a game with the enhancements layer when
its in-game menu setup is not the one every game ships: no `menu.enabled`
(so the menu is off), a `menu.open` or `overlay.stats` line missing where
the toolkit beside the game lacks those defaults (Back+L3, F3), an
override that leaves out a source the template has (bindings compare as
the toolkit reads them: `F10` and `f10`, `left_thumb` and
`left_stick_click`, `guide+a` and `a+guide` are one input), or comments of
`[menu]` and `[input.actions]` worded otherwise than the template's. Like
`defaults:` they never change `next:` or the exit status.

`layout:` is the repo's drift from the standard layout
([layout.md](layout.md#doctors-layout-block)): missing entries, ignore
gaps, tracked data, a nested worktree, workflows off their templates, the
push guard. It is for maintainers: it never changes `next:` or the exit
status (`public audit` fails on it instead).

`--json` prints the same as data for the build wizard: `host`, `lines`,
`targets`, `blocked`, `problems`, `next`, `blockers`, for each package
target what a run that imports a dump cannot fetch itself (each with its
fix), `toolkit_features` (`{feature: true|false}`, null before
`setup`), and `resources`: `cores`, `mem_total`, `mem_available`,
`disk_free`, `disk_need` (bytes), `jobs`, `gen_jobs`, `gen_job_bytes`,
`gen_job_source` (`game`, `measured` or `estimate`) and `warnings`, with
`null` for what is unknown, and `layout`: `problems` and `notes`.

### `mygame fingerprint [PATH]`

The XBE's verdict against `game.toml`, for `game_files/` (the default), a
folder, a disc image or an XBE file. Each section's raw bytes are hashed and
compared with `[xbe.sections]`:

| Verdict | When |
|---|---|
| `known` | its sha256 is in `[xbe] sha256` |
| `header` | every section matches: another pressing of the same code |
| `data` | only data sections differ: modded data, the code is stock |
| `code` | a code section differs, is added or is missing: the generated code no longer matches, and the game may crash |
| `unknown` | `[xbe.sections]` is empty, or the section table cannot be read |

Code is what the pipeline disassembles: `.text` plus `[pipeline.disasm]
extra_sections` with `text_only`, else every executable section. No command
refuses a dump for its verdict: `import`, `analyze`, `build`, `all`,
`package` and `doctor` print the `data`, `code` or `unknown` warning and go
on. Only `bench golden` refuses an XBE whose sha256 is not listed, as its
references were recorded on those. `package` records the verdict in
`manifest.json` (`xbe`: `sha256`, `verdict`, `sections`), and with
`[package] stamp_env` set it ends the bundle's `launch.env.default` with
that key, for the game to print at boot. `package --plan --json` reports it
as `xbe`, and the build wizard asks before building modded code, an
unknown dump or another release.

The certificate tells the release apart from the verdict: its title ID,
region flags and version against `[xbe] title_id`, `region` and `version`.
A dump that differs in any is another release (another region or
revision; a listed `sha256` never is, and a truncated dump claims none). Its code sits at
other addresses than the ones the hand-written parts were written for, so
the warning says "another release: PAL, version 2, where this port was made
from NTSC-U, version 6" before the sections, the stamp ends in
`release=PAL,v2` (`,id=0x<title id>` added when the title IDs differ), and
with neither `sha256` nor `[xbe.sections]` such a dump
is `unknown` rather than `known`.

| Option | Effect |
|---|---|
| `--toml` | maintainers: print the `[xbe]` reference keys and the `[xbe.sections]` table for the XBE, to paste in `game.toml`: the sha256 as a comment (add it to the list), `region`, `version` and `title` (CLI v0.20.0 and earlier refuse them), and `alt_title_ids` commented out (keep only IDs of the same game) |
| `--json` | the verdict as JSON: `sha256`, `verdict`, `sections`, `note`, `why` (`truncated` or `""`), and the release: `release` (the dump's, in words), `region`, `version` (its certificate fields, `null` when unreadable), `reference_release` (`""` when `game.toml` records none) and `other_release` |

### `mygame saves <list|import>`

Brings a player's own saves into the installed game: from another install,
a dashboard or FTP copy of a console's `E:\UDATA`, Cxbx-Reloaded's
`EmuDisk\Partition1`, or the in-game menu's saves export. A source is a
folder or a zip (stored or deflated); the save root in it is found by its
layout, not its name:

- the shallowest folder holding `UDATA/` (an `E/` copy, an install's
  `hdd/`, the menu's zip with `xbr-saves.toml` and `hdd/`);
- a `UDATA` folder itself;
- else a title folder (8 hex digits) whose save folders hold
  `SaveMeta.xbx`, taken as `UDATA/<tid>`.

A save folder with no title folder above it is listed as "no title" and
left out; so are other games' title IDs. Every name follows the FATX rules
the menu's zip checks (42 bytes, no `..`, no `\ : * ? " < > |`, no
control characters, no trailing dot or space, no device names, at most 7
folders below the save root). Links and junctions are never followed, and
caps of 16 MiB a file, 64 MiB a save and in all, and 4096 entries bound
what a source can make it read. A save that breaks a rule is refused; the
others go in.

`saves list [--from SRC] [--to DIR] [--json]` shows the saves in a source,
or with no `--from` the ones the installed game has.

`saves import --from SRC` plans, then:

1. refuses while the game is running (Linux and macOS read the process
   list, Windows `tasklist`; when the list cannot be had it warns), while
   Cxbx-Reloaded or xemu runs and the source sits on its disk, a target
   inside an app bundle or the game files, and a link anywhere in the
   target's `UDATA/<tid>` or `TDATA/<tid>`;
2. backs up the saves there, one zip per title in the menu's format, to
   `<data>/config/exports/save-backups/<slug>-saves-backup-<UTC
   yyyymmdd-hhmmss>.zip` (`-2`, `-3` on a clash), and reads it back: the
   menu's **Import saves** restores it. A backup that fails stops the
   import;
3. takes `<target>/.save-import.lock` (a second import into the same
   target is refused while it is held; one left by a run that died on
   this host is taken over, and when the process list cannot be read it
   counts as held), writes every save whole in `<target>/.save-import-tmp/`,
   re-signs the files `[[saves.signed]]` names under the zero key, then
   renames each one in. With `--replace` the save there is renamed aside
   first. If any rename fails, every swap of the run is undone, newest
   first, and the saves there are as they were; if an undo fails too, the
   old copies stay in the staging folder with `UNDO-FAILED.txt`, and the
   next import refuses until they are moved back. A run killed between
   the two renames of one save gets that save put back on the next run;
   if that save's place is taken again, the next import refuses and
   names both copies rather than delete either.

The target is the installed game's hdd folder: `<data>/hdd`, with
`<data>` the `[data] dir_env` variable when it is set, else `[data]
windows`, `macos` or `steamos` (which must be installed; else pass `--to`).

| Option | Effect |
|---|---|
| `--from SRC` | the folder or zip |
| `--to DIR` | the hdd folder (the one holding `UDATA`) to import into |
| `--save ID` | only this save folder (repeatable) |
| `--replace` | overwrite saves and TDATA files already there (default: skip them) |
| `--with-tdata` | bring the title's `TDATA` too, when `[saves] tdata = "optional"` |
| `--dry-run` | print the plan, write nothing |
| `--json` | the plan (and the result) as JSON |

Conflicts are per save folder, by name in any case; TDATA per file. A
title folder's own files (`TitleMeta.xbx`, `TitleImage.xbx`) are written
only where absent. A game without `[saves]` imports its saves as they are,
with a warning ([manifest.md](manifest.md#saves)). Refusals end with
`refused: CODE` (`running`, `emulator`, `target`, `link`, `backup`,
`source`, `save`, `empty`, `write`, `busy`, `stage`).

### `mygame mods <verb>`

Mod packages ([mod packages](mods.md)): the game's own (`mods/<id>/`,
built-in) and a player's (third-party, in the mods folder outside the
game's tree). Every verb takes `--mods-dir DIR` (and `--mods-dir-move`)
and `--json` (schema 1; a refusal prints `{"ok": false, "code",
"message"}` and exits 1).

| Verb | What it does |
|---|---|
| `list` | Every package: origin, version, in build or not, the reason it cannot build here, licence, source, sha256 and `rebuild_cost` (`class` compile, recomp or analyze; `stages`; `estimate_s` from this folder's timings, null before a first run). |
| `show ID [--describe] [--exe P]` | One package: its manifest, hooks, names, problems and cost; `--describe` adds its settings from a built exe's descriptor. |
| `add SRC [--replace]` | A folder, a `.zip`, or a git URL (`https://`, `ssh://`, `user@host:path` or `file://`, with `#REF`) into the mods folder, checked before it takes its place; in the next build, off until switched on. Prints that a mod is native code with no sandbox. |
| `remove ID [--purge-config] [--yes]` | Deletes a third-party package; an install on this computer that holds it gets `mods.<id> = false` first (and its keys dropped with `--purge-config`), and the row stays as `removed` until an update without it applies. |
| `exclude ID`, `include ID` | Leave a third-party package out of the build, or put it back, keeping its folder. |
| `enable ID`, `disable ID [--unload]` | Switch a mod on or off in the config of this computer's install (`--target`) or a seed (`--seed FILE`): no build. |
| `check [ID\|DIR...] [--compile] [--describe] [--test]` | The static checks; exit 1 on any problem. |
| `generate [--builtin \| --out DIR] [--no-user-mods]` | The generated table without a build: the game's tracked `mods/xbr_mods.builtin.{c,cmake}`, or the build set's files in DIR for a hand configure. |
| `new ID [--builtin] [--out DIR]` | A package from the toolkit's mod template. |
| `update ID [--ref REF] [--yes]` | A git package at a ref: shows the manifest diff and the files added and removed; applies with `--yes`. |

`remove`, `exclude` and `include` refuse a built-in (`refused: builtin`):
it is part of the game; `disable --unload` stops it instead.

`build`, `all`, `analyze`, `package` and the pipeline stages take
`--mods-dir`, `--mods-dir-move` and `--no-user-mods` (the game's own mods
only). `golden run` refuses an exe built with a third-party package unless
`--allow-user-mods`, and marks its verdicts non-reference.

### `mygame enhance textures`

What a game's textures are and what a pack of them would cost; it builds nothing. Reads `[enhance.textures]` when `game.toml` has one. A dump alone is enough: a game with no archive reader gets a full inventory, its entries unnamed.

`inventory`: every texture of the sources and dumps, joined on the runtime's hash, into `dist/enhance/inventory.json` (names, hashes, sizes, classes; never texels). It prints the entries per class, those the sources hold and no dump saw, and those a dump holds and no source names.

| Option | Effect |
|---|---|
| `--dump DIR` | a directory a run wrote with `RECOMP_DEBUG=tex_dump=DIR`, one scene (repeatable) |
| `--source KIND` | read only this source: `archive`, `loose`, `hook`, `dump` (repeatable) |
| `--out FILE` | the inventory file |
| `--json` | print the inventory as JSON |
| `--list` | print every entry, and why a skipped one is skipped |
| `--propose R` | per entry, the scale the magnification trace (`RECOMP_TRACE=tex_mag`) proposes at render scale R, and the bytes it saves |
| `--untraced {class,skip}` | with `--propose`: what an entry the trace never saw gets (default: its class's scale) |
| `--write-rules FILE` | with `--propose`: write the proposals into this config as rules, in a block of their own |

`--write-rules` and `--untraced` need `--propose`, and `--json` refuses it. The rules go in a block before the config's own rules, which apply later and so win, and a hash the config already rules is left out.

Where a game's load changes a DDS's bytes, no hash of the file is what the runtime sees: a DXT file whose sides are not powers of two, and with `reencodes_small_levels` in `game.toml`, a mip chain with a level under 4x4. Such a file joins a dumped texture by comparing a decoded small level and then level 0, and stays `needs_dump` (left out of a pack) until a dump holds it.

A cube map is listed and never packable (the runtime looks up no cube in a pack), and neither is a sidecar with no usable `.xtd` that no source names (`no_texels`, even under a rule). A bad `.xtd` is reported as a problem of its dump.

`estimate`: the pack bytes per class and scale, the VRAM of each dumped scene, and the upscale minutes of a preset, from that inventory. An upscaler with no measured rate reads "not measured yet".

| Option | Effect |
|---|---|
| `--preset P` | `hud`, `ui`, `world`, `all`, `traced`, `custom` or one of the game's (default: the config's `preset`, else `all`) |
| `--config FILE` | the config to apply (default `config/enhance-textures.toml`, if there) |
| `--inventory FILE` | the inventory file |
| `--json` | print the estimate as JSON |
| `--jobs N` | the job count to divide the minutes by (default: the cores) |

`export`: a dump's textures as `<hash>.png` for `enhance hud --import` (below).

| Option | Effect |
|---|---|
| `--dump DIR` | a directory a run wrote with `RECOMP_DEBUG=tex_dump=DIR` (repeatable; required) |
| `--out DIR` | the folder (default `dist/enhance/export/`) |
| `--only HASH` | only this hash; wildcards work (repeatable) |
| `--misses LOG` | only the textures this `RECOMP_TRACE=tex_pack` log missed (repeatable) |

`unpack PACK`: a pack's entries as `<hash>.png` for `repack` (below), level 0 at the pack's own size, plus `index.json`. A PNG already in the folder is never overwritten.

| Option | Effect |
|---|---|
| `--out DIR` | the folder (default `dist/enhance/unpack/`) |
| `--only HASH` | only this hash; wildcards work (repeatable). The rest are carried as they are |
| `--list` | print each entry (size, levels, encoding, kind), write nothing |
| `--jobs N`, `--ignore-disk-space` | as `build` |

`repack DIR`: the whole pack again from a folder `unpack` wrote, into `dist/enhance/repack/` under the pack's own name (`textures.pack`, `hud.pack`). `enhance hud --import DIR` on such a folder does the same.

| Option | Effect |
|---|---|
| `--out DIR` | the output folder; never the unpacked pack's own |
| `--base PACK` | the pack the folder came from, when it has moved since |
| `--edits` | only the edited entries, as an edit pack (`textures.edits.pack`, `hud.edits.pack`, and a `textures-edits.toml` record naming the base) that the runtime layers over the pack: set `textures.edits` beside `textures.pack`. Nothing edited writes nothing |
| `--list` | print the edited entries, write nothing |
| `--jobs N`, `--ignore-disk-space` | as `build` |

```sh
mygame enhance textures unpack dist/enhance/textures/textures.pack
# edit some of dist/enhance/unpack/<hash>.png, at any size of the same aspect
mygame enhance textures repack dist/enhance/unpack
mygame package steamos --texture-pack dist/enhance/repack
# or keep the pack and write only the edits (a few MB):
mygame enhance textures repack dist/enhance/unpack --edits
# then in config/config.toml: textures.edits = ".../dist/enhance/repack/textures.edits.pack"
```

- Untouched entries are copied from the pack byte for byte: a folder with no edit repacks to the same file. "Untouched" is the PNG file as written, or the same texels re-saved by an editor. A deleted PNG keeps its entry.
- An edit keeps its entry's kind and its detile and mip-blend marks. Its encoding stays, except BC1 given alpha (BC3) and a size not in whole blocks (raw). A full mip chain stays full at the new size, a shorter one keeps its smallest level, one level stays one; the levels are made from the edit, as `build` makes them (straight, with the colour under alpha 0 kept, when that colour is an image).
- Carried, never unpacked: recolour entries (palette indices, not a picture) and what `--only` left out. A pack holds no cube map.
- Refused: another aspect than the entry's, over 16384 a side, a base whose index differs from the folder's, and a payload changed since the unpack. A PNG of a hash the pack lacks, or of a carried entry, is named and left out: new textures go in with `enhance hud --import`.

`build`: the owner's texture pack, from their game files and dumps, into `dist/enhance/textures/textures.pack` and `textures-pack.toml`. A pack is owner-generated and never published. See [texture-pack.md](texture-pack.md).

| Option | Effect |
|---|---|
| `--preset P` | as `estimate` |
| `--config FILE` | the config to apply (default `config/enhance-textures.toml`, if there) |
| `--inventory FILE` | the inventory file |
| `--dump DIR` | where entries only a dump holds are read (default: the dumps the inventory saw; repeatable) |
| `--out DIR` | the output folder |
| `--only PATTERN` | only entries matching this (repeatable) |
| `--language L` | text of this language (repeatable) |
| `--font FONT` | a font file or an installed font's name, for the font class's atlas |
| `--list` | print each entry's class, rule and reason; build nothing |
| `--jobs N`, `--ignore-disk-space` | as `build` |

`compare`: the same crops through every upscaler you have, into `dist/enhance/compare/<stamp>/`: `grid_<class>.png` (rows samples, columns upscalers, over a checkerboard), `full/`, `compare.json` (identities, licences, seconds per megatexel, whether two runs agreed) and a static `index.html`. Samples are the game's `preview` picks, then the busiest texture per size band, the same every run. A preset whose tool is absent is named and not run; a command that fails is one column marked failed. Keep the folder private: it holds your game's textures.

| Option | Effect |
|---|---|
| `--class C` | only this class (repeatable) |
| `--upscaler NAME` | only this upscaler: a built-in or an `[upscaler.NAME]` (repeatable) |
| `--scale S` | 2, 3 or 4 (default: each class's) |
| `--samples N` | samples per class |
| `--pick PATTERN` | also this texture, by name pattern or hash, first in its class (repeatable) |
| `--crop N` | the crop's side in source texels (default 128) |
| `--repeat N` | runs per upscaler, to check they agree (default 2) |
| `--out DIR`, `--config FILE`, `--inventory FILE`, `--dump DIR` | as `build` |

`pick CLASS UPSCALER [--scale S] [--config FILE]`: writes the class's row into the config, keeping its comments.

`backend [list]`: the built-in upscalers, the presets over tools you install (found or not, licence, homepage) and the models they know of; `--config FILE` adds the tools that config and its local file name, found or not, their model files and native scale. `backend install torch`: prints the line that installs the optional torch plugin on each platform. It runs nothing, and the CLI downloads no tool and no model.

### `mygame enhance serve`

An upscaler of this machine as a service, for the texture builds of another
(the xbr upscale service contract). Bound to 127.0.0.1 unless `--host`; off
loopback it needs a token. See [upscale-service.md](upscale-service.md).

| Option | Effect |
|---|---|
| `--backend NAME` | a built-in or an `[upscaler.NAME]` (default `xbr`); the torch plugin runs as one long-lived worker |
| `--port N` | default 8711 |
| `--host H` | default 127.0.0.1 |
| `--token-env VAR` | the variable holding the token clients send (required off loopback) |
| `--config FILE` | the config with the backend's table |

### `mygame enhance preview`

A local page over the texture pack's choices, opened in your browser; Ctrl-C or its Quit button stops it.

- **Upscalers**: the built-ins, the presets with whether their tool is here, a tool's settings and path, and a service you register (its URL and token's env var), with Test.
- **Coverage**: render scale, preset, per-class and per-rule rows, and per preset the pack size, the busiest dumped scene's VRAM and the build minutes; what the preset leaves out, and why.
- **Compare**: any texture, grouped by class; a crop you drag through each upscaler, side by side or as a wipe, with the seconds and bytes of each, BC1 and BC3 beside raw, the crop as drawn on screen at a magnification (the trace's or yours) and the render scale, the whole texture on request, and a rule from the texture.
- **Runtime**: a `RECOMP_TRACE=tex_pack` log's misses, joined to the inventory: what the pack lacks and why.

Save writes `config/enhance-textures.toml`, editing only the keys that changed so your comments stay, and puts tool paths, service URLs and token names in `enhance-textures.local.toml` only; it prints the `enhance textures build` line to run. A table written with dotted keys or inline (`class.world.scale = 2`, `hud = {scale = 2}`) is one Save cannot edit: it names it and writes nothing, and you edit it by hand.

| Option | Effect |
|---|---|
| `--config FILE` | the config (default `config/enhance-textures.toml`) |
| `--inventory FILE`, `--dump DIR` | as `build` |
| `--port N` | the port (default: a free one) |
| `--no-browser` | print the URL and open nothing |
| `--exit-on-stdin-eof` | stop when stdin closes: the wizard holds it open, so the page goes with the wizard even when it crashes |

The page listens on 127.0.0.1 only and takes a token in its URL, which the CLI prints to the terminal and writes nowhere. It refuses another host or origin and any POST that is not JSON. The page drops the token from the address bar once it has read it; to reload, open the printed URL again. Treat that URL like a shell: the page runs your local upscalers, templates included, so whoever has the token can run them. It shows your game's textures: keep it on this machine.

### `mygame enhance glyphs`

The game's run-time text, redrawn for the render scale (toolkit
`textures.glyphs`). Some games draw their text as they run. Each new
character's bitmap is copied from a glyph file on the disc into the next
cell of a texture page, and each character on screen is a quad over its
cell. No texture pack can hold such a page, because its bytes depend on the
text shown.

This command reads each `[[enhance.glyphs.set]]`'s glyph file from the
archives `[enhance.glyphs] afs` names, maps each glyph to its character
(see the set's `layout`), and draws it at each of `scales` from an outline
font. The font is BIZ UDGothic Bold (Morisawa, SIL OFL 1.1). The CLI does
not ship it: the first run fetches it from google/fonts at a pinned commit,
checks its sha256 and keeps it, with its OFL text, in the game's
`third_party/fonts/`; later runs use that copy with no network, and fetch
the OFL text again if it is missing. Offline with no copy, the command
stops and says what to download, where to put it and the sha256 it must
have. `--font` (or `[enhance.glyphs] font` set to a path) takes another
`.ttf`, read as it is, and fetches nothing; so does the default name when
a file of that name is in the current folder. Nothing in the CLI or a
build's archives carries the font or its licence.

Each set uses one size and placement per kind of glyph, from the stock
metrics game.toml gives:
- half-width: cap height, baseline, and the advance box centred on the
  stock ink centre;
- full-width: the ink height of a reference character, and its centre.

No glyph is fitted on its own. One is moved only when its ink and border
would leave the cell. The style is the game's: a fill, a border around it,
and the levels between, which the runtime colours with the palette the
game binds, so every text style keeps its colours.

It writes `dist/enhance/glyphs/glyphs.xrgl` (the toolkit's
`docs/formats/glyph-pages.md`) and a preview PNG per set. A `jis` set with
`codes = "text"` draws its non-kanji rows and the characters of the game's
Japanese text (the Shift-JIS runs holding kana in the XBE, or the `text`
files), not all 6000 kanji. A glyph not drawn is scaled by xBR at run time.

To use it, copy `glyphs.xrgl` to the textures folder beside `config/`, and
set `textures.glyphs = "glyphs.xrgl"` (or `RECOMP_TEXTURES_GLYPHS`).
`package` does not ship it: it is made from the game's glyphs, so keep it,
and the previews, on this machine.

| Option | Meaning |
|---|---|
| `--set NAME` | build only these sets (repeatable) |
| `--font PATH` | another outline font (`.ttf`) |
| `--out DIR` | the folder (default `dist/enhance/glyphs/`) |
| `--list` | print each set's glyph counts; draw nothing |

### `mygame enhance overlay`

The overlay's game colour theme from the owner's own dump (toolkit
`overlay.theme = "game"`). It reads the menu textures `[overlay.theme]
textures` names (or `--only`), crops each to the 640x480 the game draws
in, drops near-black, near-white and mostly clear texels, and clusters the
rest (k-means, k = 6, in OKLab, weighted by alpha). The accent is the
cluster with the most chroma times population at OKLab lightness .55 to
.85; the tint is the most populous cluster with a hue. A mirror of the
toolkit's contrast solver then prints every overlay colour the two seeds
give, each held to its guard over a white and a black frame, with any
colour it sent back to stock. It writes `dist/enhance/overlay/theme.toml`.

`package` does not ship it: a bundle never carries what was made from the
game's art. To use it, copy it by hand to `enhance/overlay/theme.toml` in
the folder that holds `config/` (the user's data folder), or beside the
executable in an installed bundle. The runtime reads it from there, after
`overlay.accent` and the game's preset, when `overlay.theme = "game"` (the
menu's Render page, Menu colours).

The printed seeds are for review: once a maintainer approves them, they go
in `game.toml` as `[overlay.theme] accent` and `tint`, the game's public
preset. The textures, the clusters, `theme.toml` and the swatch come from
the game's art: keep them on this machine.

| Option | Meaning |
|---|---|
| `--only PATTERN` | the textures to read (repeatable; default `[overlay.theme] textures`) |
| `--seeds ACCENT,TINT` | solve two `#RRGGBB` seeds and print what they give; reads and writes nothing (a preset's review) |
| `--swatch PNG` | also write a swatch: the clusters, and each colour over the panel on a white and a black frame |
| `--out DIR` | where `theme.toml` goes (default `dist/enhance/overlay/`) |
| `--list` | print the textures read, write nothing |

### `mygame enhance hud`

The HUD texture pack from the owner's own dump, into `dist/enhance/hud/hud.pack`.
Needs `[enhance.hud]` in `game.toml`.

| Option | Effect |
|---|---|
| `--scale {2,4}` | upscale factor (default: `game.toml`'s) |
| `--out OUT` | output directory (default `dist/enhance/hud/`) |
| `--font FONT` | a TrueType file (`.ttf`, `.ttc`) or an installed font's full name for the Latin atlas (default: `game.toml`'s `font`, if installed) |
| `--jobs N` | processes for the upscale (default: as many as the free memory and the CPUs allow) |
| `--ignore-disk-space` | write the pack even when the disk looks too small |
| `--only PATTERN` | narrow the set to matching entries (repeatable) |
| `--language LANG` | a language of `[enhance.hud] languages` to build the text of (repeatable; default: the first listed) |
| `--list` | print the set and its hashes, write nothing |

The archives are read by `[enhance.hud] source`: IPK1 pairs, or a hook
script in the game's repo that prints each archive's index
([manifest.md](manifest.md#enhancehud)). Each payload goes to
`hud.pack.payload.tmp` beside the pack as it is made and is copied into
`hud.pack` at the end, so memory holds the entries' metadata, not the
pack; the disk needs about three times the last pack.

#### A pack from a run's dump

A game needs no archive reader, and no `[enhance.hud]`, for these. The pack
goes to `dist/enhance/import/` (`--out` moves it), and `textures.pack` in
`config.toml` or `package --hud-pack dist/enhance/import` puts it to use.

```sh
RECOMP_DEBUG=tex_dump=scene mygame run         # play the scene to change
mygame enhance textures export --dump scene    # dist/enhance/export/<hash>.png
# edit or upscale a few of the PNG files
mygame enhance hud --import dist/enhance/export
```

| Option | Effect |
|---|---|
| `--import DIR` | the pack from this folder's `<hash>.png` files (not its subfolders), each at its own size. A folder `enhance textures unpack` wrote is repacked whole instead (`repack`, above) |
| `--from-dumps DIR` | a dump (repeatable). Alone: its packable textures upscaled with xBR at `--scale` (default 2). With `--import`: what the PNGs are checked against, when the folder has no `index.json` |
| `--misses LOG` | with `--from-dumps` alone: only the textures this log's `RECOMP_TRACE=tex_pack` lines miss (repeatable). The runtime records misses only while a pack is loaded |
| `--only HASH` | only this hash; wildcards work (repeatable) |
| `--mips {auto,full,none}` | the entry's mip levels, below |
| `--list` | print the set, write nothing |

`--import` stops on a PNG the runtime would ignore: another aspect than its
texture (the runtime compares them exactly), over 16384 a side, or the hash of
a cube map or a linear texture. The size to check against comes from
`index.json`, which `export` writes beside the PNGs, or from `--from-dumps`; a
hash neither knows is said, and goes in unchecked. PNG files still as exported
are left out, so a folder of a whole scene with three edits makes a pack of
three, and the game draws its own for the rest.

"As exported" compares decoded texels, alpha too, with what `index.json` recorded
or, with `--from-dumps`, with the dump. A PNG with neither behind it counts as an
edit and goes in the pack: the count and the names are said, since a folder of
hand-made PNG files is fair to import. With `index.json` lost, `export` run again
finds the unchanged ones. An editor that changes the colour under alpha 0 or
premultiplies makes an untouched PNG count as an edit; re-saves by `sips` and
files at other PNG depths and colour types are known to compare equal, but GIMP
and Photoshop have not been tried.

An entry the index classes as world is kind `world`, so `textures.world = "off"`
switches it off too. The others are kind `art`, which the runtime always draws. A
pack with no world entry stays version 2, for an older toolkit.

A mipped texture's levels are its old colours, so they are never kept: an
entry's chain is always made from its own level 0 (a 2x2 box weighted by alpha,
down to 1x1), and painted levels are not imported. With `auto`, an entry gets
that chain when its guest has mips, when nothing is known of its guest, and when
a one-level world texture grows, since it would shimmer at a distance without
one. A one-level texture at its own size and a HUD piece get one level. `full`
gives every entry the chain; `none` none, which shows no old colours but
shimmers on a mipped guest at a distance.

A texture the inventory or the export's `index.json` classes as world goes in as
kind `world`, which `textures.world` can turn off, and makes the pack version 3;
every other entry is kind `art`, and a pack with no world entry stays version 2.

One image can have several hashes: a palette variant, or the same file bound
with another level count, is a texture of its own, and each needs its PNG.
An editor that clears the colour under alpha 0 can change how a blend draws.

`mygame enhance textures export` writes each dumped texture's level 0, and never
overwrites a PNG already in the folder, so a second run from a longer dump only
adds textures. It leaves out what `--import` would refuse, and what changes every
frame.

A pack is made from game data and is never published; `package --hud-pack DIR`
copies `DIR/hud.pack` into the owner's private bundle, reads no `[enhance.hud]`,
and refuses when the file is not there. `package --plan` says the same.

### `mygame extract`

The owner's stages as a local Godot 4 project, into `dist/extract/`: one
glTF per stage (`stages/<name>/`, with its textures as PNG), a scene per
stage and a viewer that frames it. Needs `[extract]` in `game.toml`.

| Option | Effect |
|---|---|
| `--stage NAME` | extract only this stage (repeatable) |
| `--out OUT` | output directory (default: `[extract] out`) |
| `--collision` | also write each stage's collision trees (static bodies + shaded debug mesh, `C` toggles it, `E` its crease lines, `F` colours faces by how far off flat or vertical, `O` makes them opaque); off by default |
| `--placements` | also write each stage's placements (`[[extract.placement_set]]`): a named node per record, its rigid model or a marker box, plus `placements.json`, and the placement editor plugin (below); off by default |
| `--engine godot\|none` | `godot` (the default) writes the Godot project around the stages; `none` writes the stage files alone, no project and no plugin |
| `--import` | run Godot's headless import over the project and fail on any error line (log in `import.log`) |
| `--list` | print the stages, write nothing |
| `--scan SECTION` | list the object trees and texlists a section holds, to find a stage's `root` and `texlist` |

Each stage prints its meshes, triangles, materials and textures, then
what it met and did not convert (a chunk type, a blend mode), counted:
those are left out, never fatal. What is approximated is counted apart:

- an environment-mapped strip without UVs takes them from its
  model-space normals (a sphere map at a fixed view);
- Godot's importer keeps one texture repeat flag per material. When a
  texture's two wraps differ, an axis whose UVs stay inside [0, 1] takes
  the other axis's wrap (clamp when both stay inside); wraps that agree
  are kept, since repeat would bleed the opposite edge in. A clamped
  axis that leaves [0, 1] while the other repeats is cut into the mesh
  at its edge texels. Only a repeat turned into clamp inside [0, 1] and
  a cut axis are listed here: a mirrored or clamped axis turned into
  repeat is doubled (below), and wraps that differ per axis no longer
  remain;
- a texture whose alpha never reaches 0 but dips below 240 (glass)
  blends even without the strip's use-alpha flag.

What goes beyond plain glTF is listed as supported: glTF has no additive
blend, so a strip drawn with Ninja blend 0x21 (source alpha plus one: the
lamp glows) is written as alpha blend with the material extra
`"xbr_blend": "add"`, and the project's `stage.gd`, on every stage scene's
glTF instance, sets those materials to Godot's additive blend mode (in
the editor too). Opened without it, they blend as plain alpha.
Godot's 3D materials cannot mirror a texture either, and a material
that repeats one axis repeats both. Both are met with a copy of the
texture twice as long on an axis (the image, then its mirror image,
`textures/<name>.mirror-u.png`, `-v` or `-uv`), its UVs halved there and
written as repeat, listed as supported: a mirrored axis whose UVs leave
[0, 1] (one repeat of the copy is one mirrored pair), and a mirrored or
clamped axis inside [0, 1] on a material that repeats (each edge texel
then meets its own mirror image, as with clamp, rather than the
opposite edge). The texture count each stage prints is the images
its glTF names: the copies, and a plain texture only when some material
still samples it as it is.

The same lines go to `report.txt` in the project folder, and each stage
also gets `stages/<name>/report.json` with its trees and counts.

`--import` uses the pinned Godot (4.7.2), fetched once into
`third_party/` and checked by sha256, or the binary `XBR_GODOT` names
(its `--version` must be 4.7.2). The CLI never runs a Godot export. The
project is made from game data and is never published.

#### The placement editor

With `--placements` the project gets the `xbr_placements` editor plugin
(`addons/xbr_placements/`, enabled) and `addons/xbr_placements/game.json`,
its view of `game.toml`: the sets with their strides, layers and caps,
the stages with the entries each loads, and the dump's release. Open a
stage scene, then:

- move or turn a placement node with the usual gizmos;
- **Mark removed** hides one (again shows it), **Add copy** copies one
  next to itself, **Revert node** puts one back as the glTF has it;
- **Set focus here** records the editor camera as the point a restart
  lands on;
- saving the scene, or **Save delta**, writes `edits/<stage>.toml`;
- **Check** runs `xbr extract delta-check` on it.

The dock counts each capped set (or `cap_pool`) against its cap, and the
plugin refuses to save adds that take one past it. Opening the scene
again puts the nodes where the delta says, so the file, not the scene,
is the truth. `edits/` survives a new extract. Two things follow from
that: renaming a record's node makes it an add (its move is dropped),
and saving the scene while the plugin refuses the delta (past a cap)
leaves the scene and the file apart; opening the scene again frees the
copies the file does not hold.

The delta (`xbr-placement-delta` version 1) names records, never holds
their bytes. Each row gives the set, the entry (the stage's index plus
the layer: the absolute table index, which stages may share), the
record's index in it and `check`, the FNV-1a hash of the record's stride
bytes as the export read them. A move has `pos` (the game's world) and
`rot` (radians, X then Y then Z) when the turn changed; a remove has
`remove = true`; an add (`add = "a1"`) copies `from_entry`,
`from_index`, `from_check` and gives its `pos` and `rot`. A game's mod
reads it, compares each check with its memory and applies what matches.

### `mygame extract delta-check DELTA [--export DIR]`

Checks a placement delta against `game.toml` and the export it was made
over (default: the directory above the delta's `edits/`, else
`[extract] out`); exits 1 on any error. It refuses the whole file for
another format, game or release, or a newer version, and a row for a set,
entry or record the export does not hold, a check that differs, a bad
value, a record edited twice, an add id twice or adds that take a set
past its cap. Unknown keys, an entry another stage also loads and a
stock stage already past a cap are warnings.

The check is meant to be the stricter side: what it passes, the game's
mod takes. It counts caps per stage across a `cap_pool`; a mod may count
per entry and per set (BLiNX 2's `stage_edit` does, with no item pool),
so a shared pool's limit holds only here and in the plugin. A `pos`,
`rot` or `focus.pos` past the f32 range is refused, and so is an export
with no release (an XBE with no readable certificate), since the mod
refuses a file that names none.

### `mygame clean [--bundles] [--build] [--all] [--yes]`

Free space in the game folder. It lists each path with its size and
deletes only with `--yes`; with no category it prints the sizes of each.

| Option | Effect |
|---|---|
| `--bundles` | the bundles in `dist/` (their manifest records stay, so a patch against them can still be made) |
| `--build` | `build-pkg-*/`, `dist/.stage-*` and the build state: the next `package` rebuilds the program, in minutes |
| `--all` | both, plus `gen/`, its key and the analysis cache (`disasm/`, `func_id/`, `abi/`), and the rest of `.git/xbr/` except the wizard's mark `wizard.json` |
| `--yes` | delete; without it, only list |
| `--json` | `{"sizes": {category: bytes}, "total", "deleted"}` |

It never deletes the imported game files, the venv, setup's downloads or
a Ghidra export, and refuses any path outside the game folder (a `dist/`
that links elsewhere, for example).

### `mygame setup`

Fetch the pinned toolchain into the game's tree: `.venv/` from `uv.lock`
(CMake, Ninja, the toolkit's Python packages), llvm-mingw (and NSIS on
Windows) checked against `config/setup-pins.json`, and the toolkit at its
pin. A clone it made earlier (marked `.xbr-pin`) that is off the pin is
checked out at the pin. This is the fix that `build`, the pipeline and
`bench` name when they refuse one. Ends with `doctor`.

| Option | Effect |
|---|---|
| `--dev` | also the dev group: pytest, ruff and the toolkit's test dependencies |
| `--no-toolkit` | do not clone the toolkit |
| `--force` | fetch the toolchain again |
| `--ios` | also build SDL3 for iPadOS (macOS with Xcode only; see below) |
| `--android` | also the Android SDK, NDK, a JDK and rustup when missing, SDL3, dsp56300, icon and debug keystore (see below) |
| `--accept-android-sdk-license` | with `--android`: accept Google's Android SDK licence for the pinned packages |
| `--dry-run` | with `--android`: say what it would fetch or build, and change nothing |

`--ios` downloads the SDL3 source tarball that `[toolchain] sdl3` pins in
`config/setup-pins.json`, checks its sha256, and builds it static for arm64
with iOS 17.0 as the deployment target, once per SDK, into
`external/sdl3-ios/iphoneos/` and `external/sdl3-ios/iphonesimulator/`. A
game's iOS configure puts the prefix for its SDK on `CMAKE_PREFIX_PATH`.
iOS has no SDL3 package, so this is the only source. The step is
idempotent: a prefix whose `.sdl3-ios` stamp names the same version,
tarball hash and deployment target is skipped. `--force` rebuilds it. It
needs a full Xcode: `DEVELOPER_DIR` when that names one, else
`/Applications/Xcode.app`. The Command Line Tools have no iOS SDK.

`--ios` also writes the app icon to `build-ios-icon/AppIcon.png`: the
icon the PC packages get, from the XBE's title image (`[package] icon =
"xbe"`), as one 1024x1024 opaque RGB square, or the generic icon when there
is no XBE or no title image yet. The toolkit's `xboxrecomp_ios_app` makes
it the app's icon. It is game data, so it stays in the git-ignored
`build-*` folder; `icon.key` holds the XBE's sha256, so it is rewritten only
when the XBE changes (or with `--force`). Run `setup --ios` again after
`import`.

`--android` sets up everything `build android` needs, in user space or in
the game's ignored trees, each step skipped when it is in place. It runs
on macOS (Apple silicon), Windows x86_64 and Linux x86_64; every
download is pinned per host in `src/xboxrecomp_cli/android/pins.json`
with its sha256.

- Google's command-line tools for this host (sha256-checked) into the
  SDK root (`ANDROID_SDK_ROOT`, else `ANDROID_HOME`, else the host's
  standard place: `~/Library/Android/sdk`, `%LOCALAPPDATA%\Android\Sdk` or
  `~/Android/Sdk`; every Android command reads the same variables, so set
  one in the shell to use another root), then
  `sdkmanager` installs the pinned NDK, platform, build-tools and
  platform-tools (`src/xboxrecomp_cli/android/pins.json`), each checked
  against its pinned revision. The SDK licence is the user's to accept:
  without `--accept-android-sdk-license` setup never answers sdkmanager's
  prompt, and stops with the command that shows the licence.
- A JDK 17 to 27: `JAVA_HOME`, the JDK of `java` on `PATH`, Homebrew's
  openjdk@25 on macOS, else the pinned Temurin 21, which setup downloads
  (about 200 MB) into `<SDK root>/.xbr/jdk-<version>/`.
- SDL3 from the same pinned tarball, shared, with SDL's Java classes, into
  `external/sdl3-android/arm64-v8a/`.
- The dsp56300 JIT for `aarch64-linux-android`, built from the pinned
  source tag with the pinned Rust toolchain through rustup, packed into
  `third_party/dsp56300/` with its sha256. rustup is `CARGO_HOME`'s, else
  `~/.cargo`'s, else the one on `PATH`; with none, setup runs the pinned
  `rustup-init` into `CARGO_HOME` and `RUSTUP_HOME` (no `PATH` change; on
  Windows the GNU host toolchain, which needs no Visual Studio). The
  crate links with the NDK's own `clang --target=aarch64-linux-android30`
  on every host. When it fails, setup says why and the DSP stays off.
- The launcher icon in `build-android-icon/res/` (as `--ios`: game data,
  git-ignored, rebuilt when the XBE changes).
- The debug keystore `~/.android/debug.keystore` (`ANDROID_USER_HOME`),
  made with keytool when missing, never inside the game's tree. One key for
  every tree keeps `adb install -r` an in-place update.

`--dry-run` (with `--android`) prints each piece and what setup would do
with it (kept, fetched with its URL and size, built), touching nothing.

### `mygame package android`

The Android target of `package`, which the build wizard runs: the
import (`--dump`), setup with `--android` (no llvm-mingw or NSIS),
generate, `build android`, then the signed APK copied into the output
folder as `<app>-<version>-android.apk` (the two newest kept, as
`--keep-bundles`). Its `bundle:` line names the APK. There is no
installer: the APK goes on the phone with `android install`, and the
game files with `android push-files`. `--accept-android-sdk-license`
passes the licence's acceptance to setup. `--patch-from`, the pack flags,
`--seed-config`, `--no-build` and `--archive` are refused: the app is
always installed whole and carries no pack or seed yet. `--plan --json`
gives the plan the wizard reads (no bases, the output always full).

### `mygame android <devices|install|push-files|run|stop|logs|screenshot>`

The phone over adb (setup's platform-tools, else `adb` on `PATH`). The
device is `--serial`, else `ANDROID_SERIAL`, else the only one attached.
Nothing uninstalls: that would delete the game files and saves in
`Android/data/<package>/`.

The adb server is shared by every adb on the computer, and a client of
another version kills and restarts it when it connects. So with a server
already running (Android Studio's, a phone tool's, `ADB_SERVER_SOCKET`'s),
the command uses the adb that speaks its version (setup's, else the one
on `PATH`) and refuses when none does; that server is never stopped. A
server the command started itself is stopped (`adb kill-server`) when it
ends, so nothing keeps the build folder's `adb.exe` open on Windows. A
tool that starts using that server meanwhile loses it at the stop, as on
any `adb kill-server`; a failed stop never hides the command's error.
With a server it started, the command lists the devices again for up to
5 s while the phone is missing or still connecting or authorizing.

`--keep-server` leaves a server the command starts running and records
its address and the computer's boot time in
`build-android/.xbr-adb-server`, before the command starts the server.
`android stop-server` stops the server only when that record exists,
names the current address and comes from this boot, then deletes it (a
record from before a reboot is deleted with no stop: our server died
with the reboot): a server no `--keep-server` command started
(Android Studio's) is never stopped. The wizard passes `--keep-server`
to every command, so a phone allowed once (without "Always allow from
this computer") keeps its Allow from Look for my phone to Install. It
runs `stop-server` as it closes, after any android command, and once
when getting ready finishes, to clear what a crashed session left. One
window remains: if our server dies and another tool starts its own on
the same address before `stop-server`, the record still names that
address and the other tool's server is stopped.

Two wizards (or a wizard and a `--keep-server` command) on one build
folder share the record and the server: one closing stops the server the
other was using, whose next command starts a new one (a phone allowed
only once then asks again). stop-server never deletes a record that
another command rewrote while it ran. Run one wizard per build folder
when installing to a phone.

What changed for adb users (macOS and Linux too): adb used to start its
server and leave it running; a server started by these commands is now
stopped after each command. A running server that no installed adb
speaks to is a refusal (before, adb restarted it with its own version).
Only `tcp:HOST:PORT` in `ADB_SERVER_SOCKET` is understood (else
`ANDROID_ADB_SERVER_PORT`, else 5037): with another form (`localabstract:`,
`vsock:`) the running server is not seen, so it counts as not running
and is stopped after the command.

| Action | Effect |
|---|---|
| `devices [--json]` | every attached device and its state (`device`, `unauthorized`, `offline`, `no permissions`), from `adb devices -l`; `--json` for the wizard |
| `install [--apk APK]` | `adb install -r` the APK `build android` made |
| `push-files [--source DIR] [--force]` | push `game_files/` to `files/game_files/`; skipped when every file matches by size and content, only the changed files when 64 or fewer differ. Content is judged against `files/xbr-push.json`, the sha256 of every file the last push left; without one the whole folder goes |
| `run [--env K=V]... [--script S] [--seconds N] [--no-restart]` | `am start -S` the app with the keys in the `xbr.env` extra, then follow the new game log for N seconds; a release APK ignores the extra, which `run` warns of (`build android --debuggable`) |
| `stop` | `am force-stop` the app |
| `logs OUT [--all]` | pull the newest game log and the kernel log (or every log) |
| `screenshot OUT` | `adb exec-out screencap -p` to a PNG |

## Developer commands

### The pipeline

| Command | Stage |
|---|---|
| `mygame analyze` | with `[pipeline] names`, first the check that the code builds for this release ([names.md](names.md)); then `parse`, `disasm`, `funcid`, `abi`, `names` when a Ghidra export or a symbol map exists, then `hooks` when `[mods]` lists hook functions; `parse` also writes `middleware.json` (CRI ADX, [porting](porting.md#cri-adx)) |
| `mygame recomp` | lift x86 to C into `pipeline.gen` |
| `mygame all [--system-tools] [--jobs N]` | `analyze`, `recomp`, then `build` for the host's default target |
| `mygame parse\|disasm\|funcid\|abi\|ghidra\|names [-- ARGS]` | one stage; extra arguments go to the stage's tool |
| `mygame hooks` | resolve `[mods] hook_functions` into `config/hook_functions.json`, or `<out>/hooks/` with `name:` entries ([manifest](manifest.md#mods)) |

`src/recomp/gen.key.json` records what `gen/` was generated from (the XBE,
the toolkit's tools, the seed files, the stage commands). `build` refuses a
stale `gen/` and `package` regenerates it. Never edit `gen/` by hand: a
function the disassembler missed goes in a seed file (`pipeline.seeds`),
then `analyze` and `recomp` again (`recomp` alone misses new seeds).

The key keeps its inputs, commands and extra arguments in four groups, so
`package` reruns only the stages whose inputs moved:

| What changed | Stages `package` runs |
|---|---|
| the XBE, the toolkit's tools, a seed file, the icall database, the Ghidra export, `names_hooks`, the analysis commands (or the names when a seed file has rows by name) | all of them, as `analyze` then `recomp` |
| the symbol map (`pipeline.symbols`) | `recomp`, which applies the map again (a map removed: all of them) |
| `[mods]`, the hook table, the manual file with slots, and with `name:` entries the names and the release map | `hooks`, `recomp` |
| the manual file, `spin_waits`, the names and the release map, recomp's own command | `recomp` |
| the CLI's code that writes the slot table, the slot and scan files, the names header and the comments | `hooks` (with slots), `recomp` |

A game's first hook slot is a `[mods]` change: recomp's `--exclude-manual`
then names the scan file instead of the manual file, and the key holds what
the file says, not its path, so the analysis is reused. A partial rerun
leaves the same `gen/` as a full one. The `generate` row of `--plan --json`
lists the stages in `steps`, and the `plan:` line says "hooks and recomp
only". A key from an older CLI is a full regeneration once.

The Ghidra export's `symbols.json`, beside the `functions.json` the key
hashes, is not an input: only the `ghidra` stage writes it, and that
stage, like every stage, deletes the key, so a new export always
regenerates in full.

`recomp` ends with the count of `gen/` files whose bytes changed, after
the symbol map's comments: the files the next build recompiles.
`recomp_hook_slots.c` is written only when its bytes change.

#### The toolkit pin check

`build`, every pipeline stage (so `analyze`, `recomp` and `all`), `bench
build`, `bench integrate` and `bench buildhost` refuse a toolkit clone
whose HEAD is not `game.toml`'s `[toolkit]` pin, before they touch
`gen/`, its key or the build tree. The message names the clone's HEAD,
the pin and the fix, `mygame setup`, which checks the pin out. A game
update moves the pin but not the clone, so without the check the game's
new code built on the old toolkit with no warning.

- Only a clone this CLI made is judged: one with a `.xbr-pin` mark
  (`setup` writes it, or the old CLI's `.<slug>-pin`). This is the same
  rule `setup` uses to decide what it may move. A checkout of your own
  (no mark, such as a `../xboxrecomp` beside the game) is never refused.
- `XBOXRECOMP_DIR` naming another toolkit is an override, and nothing
  checks it: a toolkit worktree, or build-all's `TOOLKIT` and its
  `tk-<sha8>` trees. `XBOXRECOMP_DIR` naming the game's own clone, as
  `bench` sets it, is still checked.
- HEAD alone is judged. A HEAD behind, ahead of or off the pin's line is
  a mismatch, because `setup` would move it back. Tracked files changed
  by hand at the pin are not a mismatch: the build uses them as they
  are, and the generation key covers the ones `gen/` depends on.
  `doctor` warns about them.
- A tag-only pin whose tag is not in the clone's tags cannot be checked
  offline, so it passes.
- To build on a clone off its pin on purpose, point `XBOXRECOMP_DIR` at
  another toolkit checkout. You can also delete the clone's `.xbr-pin`
  to keep it as your own checkout.

### `mygame build [windows|macos|linux|android]`

Configure once, then compile incrementally: `build.windows_dir` (default
`build-win/`), `build.macos_dir` (default `build/`), `build.linux_dir`
(default `build-linux/`) or `build.android_dir` (default
`build-android/`). Default target: macos on a macOS host, windows
elsewhere.

`android` (after `setup --android`, on any host setup supports) configures with the
NDK's CMake toolchain for arm64-v8a at API 30, with no C++ STL, and names
what setup left: the SDK, SDL3, the JDK, the debug keystore and the
dsp56300 archive (without one, `XBOXRECOMP_APU_DSP=OFF`: the stub mix).
The title builds as `libmain.so`, and the toolkit's
`xboxrecomp_android_app` turns it into a signed APK,
`build-android/<[android] label>.apk`, with aapt2, javac, d8, zipalign and
apksigner. It draws with the CPU rasteriser until the OpenGL ES backend.
The APK is a release one (not `android:debuggable`): SDL's Java side runs
compiled rather than in the interpreter, and the app ignores the `xbr.env`
extra that `android run --env` sends. `--debuggable` makes a debuggable
one, for run-as, simpleperf and `android run --env`. The choice is passed
on every build, so the next build without `--debuggable` is a release APK
again. Both are signed with the same debug keystore, so `android install`
swaps one for the other in place and the app's files stay.

`linux` cross-builds from a Mac or Linux host with llvm-mingw's clang and
lld against the Steam Runtime 3.0 (sniper) sysroot and the toolkit's
`tools/linux/sniper-clang.cmake`, with `XBOXRECOMP_DXVK_NATIVE=ON`. Its
first build makes what is missing: the sysroot
(`third_party/sysroot-sniper-<digest>`, from the toolkit's
`tools/linux/Dockerfile.sysroot` through `docker build --output`) and
vkd3d-shader (`third_party/vkd3d-<version>-sniper`); `SNIPER_SYSROOT` and
`XBOXRECOMP_VKD3D_SHADER_DIR` name existing ones instead, taken as they
are. `doctor` reports both.

| Option | Effect |
|---|---|
| `--system-tools` | use the host's cmake and ninja instead of the venv's |
| `--stale-gen-ok` | build even when `gen/` is stale against its key |
| `--debuggable` | android: a debuggable APK (default: release) |
| `--jobs N` | compile N jobs at once (default: sized to the free memory) |
| `--ccache` | compile through ccache (default: `[build] ccache`, off) |
| `--ignore-disk-space` | build even when the disk looks too small |
| `-- ARGS` | extra CMake arguments |

With ccache (`--ccache`, or `[build] ccache = "auto"` when one is on
`PATH`) the compiles go through it as `CMAKE_C_COMPILER_LAUNCHER`, with the
cache in that build folder (`<build>/ccache`, capped at 3 GB per build
folder, so each build folder has its own cache and they share no hits) and
its `base_dir` the folder above the game and the toolkit, so the cache
holds paths relative to it. The build record's `ccache` column gets `on
<hits>/<misses>`. `package` keys its compile on ccache: an exe built with
it is never reused by a build without it, nor the other way. A build
without it clears the launcher an earlier `--ccache` build set (a mark in
`<build>/xbr/` says which); a launcher set by hand, or named in the
build's own CMake arguments, stays. It does not help a changed header:
every file that includes it misses. Goldens run on builds without ccache.

### `mygame features`

The features every game gets from the toolkit, and whether this one has them:
for each, the toolkit's code, the staging (the toolkit's own, or a call in the
game's CMake), the row in `packaging/config.default.toml` and the row in the
README's mods table. Exits 1 on a gap. `doctor` lists the same gaps as layout
problems, and `public audit` and `public export` refuse them. A game whose stock
build has no enhancements layer has nothing to check. The table is in
`src/xboxrecomp_cli/shared_features.py`: a new shared feature is one row.

### `mygame pins refresh`

Maintainers: rewrite `config/setup-pins.json` (the llvm-mingw and NSIS
downloads, by sha256) and `uv.lock`, and print the newest release or branch
head for each `[cli]` and `[toolkit]` pin. Needs the network.

`--wizard` instead rewrites the CLI's `wizard/pins.json` with the newest uv
and MinGit releases (the player's downloads, by sha256); the build's own
pins move by hand ([wizard.md](wizard.md#the-pins)).

### `mygame wizard <config|build|check|font|launcher>`

The player's build wizard for a release tag ([wizard.md](wizard.md)).
Needs `[wizard]` in `game.toml` and a CLI checkout (the bootstrap's).

| Action | Effect |
|---|---|
| `config --json` | print the config the binary embeds, read from the tag's tree |
| `build` | the macOS, Windows and Linux assets and `SHA256SUMS` in `dist/wizard/` |
| `check` | the Go module's gates, then two builds with equal sha256s |
| `font [--json]` | whether `[enhance.hud] font` is installed here, by `enhance hud`'s own lookup: `{"font", "found", "path"}` with `--json`; the wizard's `font_hint` reads it |
| `launcher` | print the `recomplauncher.json` ([RecompLauncher](https://recomplauncher.com)) that `[wizard.launcher]` and its defaults make at the tag; `--check FILE` checks any file instead. `build` will put it at the top of the macOS and Windows archives, for the wizard's headless `--prepare` and `--play`, once a release-candidate run under RecompLauncher passes (`launcher.WIZARD_HEADLESS`; [manifest.md](manifest.md#wizardlauncher)) |

| Option | Effect |
|---|---|
| `--tag TAG` | the release (default: the one tag on HEAD of a clean checkout) |
| `--dev` | the working tree as it is, no tag (developers) |
| `--only LIST` | `build`: a comma-separated subset of `macos,windows,linux` |
| `--out DIR` | `build`: the output folder (default `dist/wizard/`) |
| `--no-build` | `check`: the gates only |
| `--name NAME` | `font`: look for this full name instead (to try the missing case) |
| `--check FILE` | `launcher`: check FILE against the schema's rules; exit 1 on a problem |

### `mygame public <init|export|pr|audit|recomp|decompbuddy>`

Maintainers: the game's public repository, from `[public]`
([layout.md](layout.md#publishing) has the modes, the guard and the private
inputs). The CLI never pushes; `export` prints the push.

| Action | Effect |
|---|---|
| `init` | one remote for the public repo (`[public] remote`), its URL and push URL `[public] url`, no tags fetched; in export mode also the push refspec `refs/public/<branch>:refs/heads/<branch>` and the pre-push guard, which lets only the export, its tags and `public pr` branches reach the public repo |
| `export [REF]` | REF's tree (HEAD, the default and the only REF accepted) without the private set, rewritten and checked, as one commit on the public tip with `[public] author`; audited, then put in `refs/public/<branch>`, recorded in `<slug>.map`, and the push printed |
| `pr NAME [REF]` | a fork's upstream PR branch (needs `[public] upstream`): REF's commits upstream lacks (default HEAD), audited as history mode does, put in `refs/public-pr/NAME`, and the push to `pr/NAME` and its close printed |
| `audit [BASE..TIP]` | what the push would publish (default `<remote>/<branch>..refs/public/<branch>`): added lines, paths, messages, identities, new tags, the tree, the layout block and the `[cli]` and `[toolkit]` tags |
| `recomp` | prints the `.recomp.json` (the [recomp.fyi](https://recomp.fyi/spec) format) that `[public.recomp]` makes; exit 1 without the table |
| `decompbuddy` | prints the `.decompbuddy.json` (DecompBuddy's listing) that `[public.decompbuddy]` and its defaults make; every export writes it |

| Option | Effect |
|---|---|
| `--tag TAG` | `export`: also the annotated tag `refs/public-tags/TAG`, its message the tag's `CHANGELOG.md` section |
| `--message MSG` | `export`: the commit message (default `[public] message`, else `<name> static recompilation: <date> round`) |
| `--fresh-root OLD` | `export`: a root commit replacing the public history at OLD (its tip, 7+ hex digits); writes the guard's one-time allowance and prints an `--atomic --force-with-lease` push |
| `--drop-tags` | `export --fresh-root`: also delete the public repo's tags, through the same allowance |
| `--allow-dirty` | `export`: export HEAD although the working tree has changes |
| `--all` | `audit`: in export mode a dry-run export of HEAD, in history mode every tracked file and the whole history |
| `--write` | `recomp`: write the file at the game root for history mode to track; refused in export mode, which makes it in the public tree |
| `--check [FILE]` | `recomp`: check FILE (default the root's `.recomp.json`) against the v1 schema; exit 1 on a problem. Needs no `[public]` |
| `--write`, `--check [FILE]` | `decompbuddy`: the same, for `.decompbuddy.json` and DecompBuddy's rules |

Exit 1 on a hit (no ref moves), 2 when a check cannot run: no private
patterns, no network, an `XBR_PUBLIC_DIR` inside the work tree, no
`rewrite` file in export mode, or a layout block that could not be checked.

### `mygame match PATH [--release ID]`

Maintainers: a release map for another release of the game, from the
reference dump in `game_files` (analysed) and PATH, the other release's XBE
or its folder. It writes `config/releases/<id>.toml` with each name of
`[pipeline] names` placed and marked `sure` or `unsure`, and keeps the rows
already marked `reviewed`. `--release` sets the id; the default comes
from the certificate (`pal-v3`). Values are left for a person to fill in.
See [names.md](names.md).

### `mygame xbsdb [--check] [--harness-output FILE] [--harness EXE] [--work DIR]`

Maintainers: the XDK library names XbSymbolDatabase finds in the XBE,
written to `[pipeline] imported_symbols` below every hand name. It fetches
XbSymbolDatabase at the CLI's pinned commit and builds it with CMake (once,
in `~/.cache/xboxrecomp/xbsdb/`, or `--work`); `--harness` takes a built
scanner, `--harness-output` its rows from an earlier run. `--check` writes
nothing and fails when the committed file differs. See [xbsdb.md](xbsdb.md).

### `mygame xdklib [--lib DIR] [--check]`

Maintainers: XDK library names, by exact match of your XDK's release `.lib`
files (relocated bytes masked) against the function starts, written to
`[pipeline] xdk_symbols` below every hand name and above xbsdb's. The
libraries come from `--lib` or `XBR_XDK_LIBS` (the folder or its `<build>/`
subfolder) and never from a committed path. `--check` writes nothing and
fails when the committed file differs. See [xdklib.md](xdklib.md).

### `mygame derive [--peer DIR] [--check]`

Maintainers: names for functions nothing else names, from the analysis
(middleware error strings, thunks, tail-jump entries, wrappers, named
function tables) and, with `--peer`, from another game of the same engine,
both ways. Each row has a tier (exact, likely, guess; a guess name ends in
`_guess`). Written to `[pipeline] derived_symbols`, below every other names
file. `--check` writes nothing and fails when the committed file differs.
See [derive.md](derive.md).

### `mygame hud-map <capture|propose|review|emit|check>`

Developers: the game's HUD table for the toolkit's HUD layer, from runs of
the game ([manifest.md](manifest.md#hud) has `[hud]`). The table's schema
is the layer parser's (`src/enhance/hud_anchor.c` in the toolkit): version,
canvas, layout, wrappers, groups, sites, `[[projection]]` rows (a
screen-space 3D model's camera, moved with a left, right or centre group),
`[[split]]` rows (a static mesh widened about its centre) and
`[capture] draws`. `docs/runtime/config.md` in the toolkit documents each
row; `emit` writes the model rows after the sites, addresses in hex.

`[capture] draws` (level 0 of the toolkit's mapping capture) is either a
short list of VAs, `"0x..."` and `"sig:NAME"` strings, or
`[[capture.draws]]` rows, as the toolkit reads them:

```toml
[[capture.draws]]
fn = 0x0004A3C0      # or va = ...; "0x..." or "sig:NAME"; or sig = "NAME"
name = "draw_quad"
vtx = "stack:0"      # "ecx", "edx" or "stack:N" (bytes past the return
count = "stack:4"    # address, N a multiple of 4 below 4096); count and
stride = 28          # stride may be numbers 0..65535; vtx and count go
prim = 4             # together; prim 1..64
```

The toolkit skips a `sig:` draw (it needs the VA), so `capture` writes a
copy of the table into the capture dir (`capture-table.toml`) with each
`sig:` draw's VA from analyze's `hook_functions.json`, and runs with that.
The capture's format (`capture.jsonl`, a frame line after its sprites,
`[hud.capture] done:` on stderr) is the toolkit's (`docs/runtime/config.md`,
"The mapping capture"). A capture with no frame canvas (run without a
table) is refused; a frame with no picture shows grey in the sheets. An
unlisted level-0 sprite is named by the draw's own return address: its
chain is a stack scan that stale words can pass.

**Frames only.** Captures, proposals' evidence, sheets and frame dumps hold
the game's pixels: they stay on this machine, under `dist/hud-map/` by
default, never in the repo or a bundle. The table they lead to holds
addresses, names and kinds.

| Action | Effect |
|---|---|
| `capture SCENARIO` | runs the macOS build at 4:3, headless and silent, under the Mac run lock, and records each HUD sprite's call chain, box and frame (`capture.jsonl` and BMPs); SCENARIO is a `golden.json` scenario or `@preset` |
| `propose CAPTURE...` | a proposal (`proposal.toml` beside the capture): one site per address the layer names a sprite by, a kind from where its boxes sit while on the canvas (`stretch` spanning it, `world` moving freely past its edges, else the third it sits in), group candidates of touching boxes one function draws; every new row `proposed = true` with its evidence, rows the table has copied as they are |
| `review PROPOSAL` | a static HTML sheet beside the capture: each frame at 4:3 with boxes coloured by kind and labelled, and a preview at `--ratio` with each element moved by its kind |
| `emit [PROPOSAL]` | merges the proposal into `[hud] table`, keeping its comments, after the checks below; without PROPOSAL checks the table as it is |
| `check [SCENARIO...]` | per ratio, a run with the mod on (`RECOMP_TRACE=hud,aspect`) and one with it off, each dumping frames; a sheet per scenario and ratio (`check-WxH.html`) with the frames side by side and the trace's unlisted, skew and skip sites and lifted batches past the 4:3 columns |

emit's checks: everything the layer parser refuses (all errors, not the
first), then the row test against the analysis (`analyze` first): each
`ret_va` follows a direct call to a function in `[mods] hook_functions` or a
listed wrapper (a call reaching it through a thunk or a tail jump is
refused: the hook sees the thunk's return address, not the site's), and
none lies inside a wrapper's body; every wrapper, every `[[projection]]`
and `[[split]]` function (once, whatever rows share it) and every
`[capture] draws` entry is in `[mods] hook_functions`, each draw a row the
capture can use (the toolkit skips the others with a line); and the text is one
the toolkit's TOML reader takes (no inline tables, no nested arrays, no
`[[capture.draws]]` beside a `[capture]` table: draws given as tables are
written as `[[capture.draws]]` blocks). It refuses rows still
`proposed = true` that would change the table, unless `--accept-proposed`,
and refuses to write without the analysis (`disasm/`) unless
`--no-analysis`; `--check` then only warns. Comments in a changed block
stay where they are, a changed key keeps its trailing comment. The merge
splits the table at its header lines, so a table with a header-like line
inside a `"""` string, a quoted header or a dotted key before the first
header is refused with an error rather than merged.

A lifted batch in `check`'s sheet is explained when any row of the table
has the kind that would lift it there: the test is table-wide, not per
site, since the aspect trace's `[aspect.program]` line names no site.

| Option | Effect |
|---|---|
| `--level 0\|1` | `capture`: 1 (default) records through the game's HUD mod (`[hud] mod`); 0 runs it off and records at the table's `[capture] draws` |
| `--frames FROM:COUNT` | `capture`: the guest frames recorded, counted from 1 (default `600:120`, COUNT up to 10000) |
| `--ratio W:H` | `review`: the preview's ratio (default `16:9`) |
| `--capture DIR` | `review`: a capture to draw (repeatable; default the paths under the proposal's `Captures` line, one per line) |
| `--check` | `emit`: check only, write nothing |
| `--accept-proposed` | `emit`: take rows still marked proposed |
| `--no-analysis` | `emit`: write without `disasm/`, the row test skipped |
| `--ratios LIST` | `check`: default `16:9,16:10,21:9` |
| `--at FLIPS` | `check`: host flips to dump (default every 120 from 300, at most 12) |
| `--out PATH` | where the capture, proposal, sheet or check goes |
| `--exe PATH`, `--secs N`, `--lock-wait N` | `capture`, `check`: the executable (default the macOS build), the run's limit (default twice the scenario's seconds), the wait for the run lock |

Exit 1 when `capture` stops before its last frame, when `emit` refuses,
and when `check` finds a skip, an unexplained lifted batch or a run that
did not reach its last dump.

### `xbr new DIR`

Start another game: `game.toml`, the bootstrap and its wrappers, the tools
environment, `packaging/config.default.toml` with the toolkit's option
defaults (the CLI's `templates/new-game/packaging/`; read only by a build
with the enhancements layer), the toolkit's `templates/new-game/` with the
game's constants, the toolkit clone and the pins. Runs without a game
(`uvx --from git+https://github.com/apexJCL/xboxrecomp-cli xbr new mygame`,
or `mygame new DIR` from an existing game). Whatever it could not finish
(offline, or with no network) it names as the later command that does it:
`setup` for the toolkit clone (and the template copy that follows it),
`pins refresh` for the pins and the lock. `@<tag>` after the repository URL
pins a release, `@<sha>` a commit (`…/xboxrecomp-cli@v0.6.0 xbr new
mygame`); the no-pipe way is a clone and `uv run xbr new ../mygame`.

| Option | Effect |
|---|---|
| `--slug SLUG` | the command name, `[a-z0-9-]` (default: `DIR`'s name) |
| `--name NAME` | the game's name (default: the XBE certificate's title) |
| `--xbe DUMP` | read the title, title ID and entry point from your disc image (`.iso`, `.xiso`, any extension, as `import` judges it), the dump's folder or `default.xbe` (default: `DIR/game_files/default.xbe` if it is there); read in place, never copied. Without it `title_id` stays 0 and `import` refuses every dump until it is filled in. `new` also finds D3D's fence wait in the dump and writes the game's `xbox_Nv2aMirrorFence` line into `src/main.c`, or says why not (`porting.md`, "The D3D fence"), and lists the XDK libraries the title links |
| `--toolkit-url`, `--toolkit-branch`, `--toolkit-commit` | the toolkit pin (default: a checkout beside `DIR`, else the branch head) |
| `--cli-tag TAG`, `--cli-commit SHA` | the CLI pin (default: the release this CLI runs at, else its commit) |
| `--llvm-mingw TAG` | the llvm-mingw release |
| `--offline` | write the files only: no clone, no pins, no lock |
| `--license mit` | also a `LICENSE`: MIT, this year, "`<name>` static recompilation contributors" (default: none, the choice is the owner's; `doctor` reports it missing) |
| `--no-openspec` | skip `openspec/` (`config.yaml`, `specs/`, `changes/`), for a game that will have no `[public]` |

### `xbr wt new NAME REPO...`

An agent's worktree set: for each REPO, a worktree at
`<wt root>/NAME/<repo>` on its own branch (or detached at its base with
`--detach`), with the untracked state the
repo needs, linked or cloned from its main checkout. Runs without a game
(`xbr wt ...`, or `mygame wt ...`). The workspace is the folder of
`benchdb.toml` (`$BENCHDB_CONFIG`, else found walking up from the cwd) or
`--workspace DIR`; with neither it refuses (`no-workspace`).

- **Repos** are the workspace's main checkouts (a `.git` folder, not a
  worktree's `.git` file) one or two levels down, outside the wt root,
  named by their path from the workspace (`cat`, `jsrf/skates`). The set
  keeps that path (`wt/NAME/jsrf/skates`), so `../xboxrecomp` resolves
  inside it too. `xbr wt repos` lists them with their bases and rules.
- **Absolute paths only:** every command is `git -C <main> worktree add
  <abs path>`, whatever the cwd.
- **Base:** `--base REPO=BRANCH`, a bare `--base BRANCH`, `[wt.repos.<repo>]
  base`, `[clean.integration] <repo>`, else the branch the main checkout is
  on. A bare `--base` never overrides a configured base: it refuses
  (`base-conflict`) and asks for `--base REPO=BRANCH`, which the plan line
  then shows as `overriding <source> <base>`. **Branch:** `--branch
  REPO=BRANCH`, a bare `--branch BRANCH`, else NAME. A branch that exists
  and no worktree holds is checked out as it is; an explicit `--base` for
  it refuses (`base-unused`), since the branch would not start there. A
  dirty main checkout does not matter: the branch starts from the base
  ref. **`--detach`:** no branch; each worktree is `git worktree add
  --detach` at its base's commit, for read-only bench and golden runs
  that would otherwise leave empty branches behind. It refuses `--branch`
  (`detach-branch`). The base comes from the same rules, but an existing
  branch named NAME is not checked out and does not refuse `--base`
  (`base-unused`): the worktree sits at the base's commit. The worktrees
  are removed the same way.
- **Links** (to the main entry's real path, absolute): a game repo's
  (`game.toml` at its root) `data.game_files`, `third_party`, `.venv*` and
  `bench-logs`, the runs' store, whether the main checkout has it as a
  link or a real folder (a game with `[bench]` and no `bench-logs` there
  gets a warning: its runs would land inside the worktree, and so does a
  base that tracks `bench-logs` itself); every repo's untracked top-level
  symlinks (`bench-logs -> ../bench-logs` becomes a link to the
  workspace's `bench-logs`); `[wt.repos.<repo>] link`.
  `.venv*` is linked only in game repos: a repo that installs itself
  would share a venv that runs the main checkout's source. A link git does
  not ignore is warned about (`git add -A` would commit it).
- **Clones:** a game repo's `pipeline.out`, `pipeline.gen` and the gen key
  beside it (`gen.key.json`; without it `bench build` sees gen as stale),
  and
  `[wt.repos.<repo>] clone`; one `clonefile(2)` per entry, a folder in one
  call, where the filesystem has it (APFS: no space), else a plain copy.
  Symlinks inside a clone stay as they are; an entry that is itself a
  symlink becomes a link to its real path. A path the branch tracks in
  part is entered: only the missing children are linked or cloned, and a
  tracked file always wins. A rule inside another rule's whole link or
  clone is skipped with a warning (writing it would go through the link
  into the main checkout). No default rule names `build*/` (a CMake cache
  names its source tree); a game's `pipeline.out` may (Burnout 3's
  `build/xr`).
- **Disk:** the `[disk] min_free_gb` floor (`--low-disk-ok`); when a
  clone can only be a copy, also the floor after the copy.

Every check runs before the first write, and each refusal is listed:
`unknown-repo`, `bad-name` (NAME is `[A-Za-z0-9_.-]+`, and every branch,
the one NAME gives included, passes `git check-ref-format --branch`),
`wt-exists` (`wt/NAME` exists, unless `--add`; `wt/NAME/<repo>` always),
`wt-in-repo` (the worktree's real path is inside a main checkout: a `[wt]
dir` there, or a symlinked `wt/NAME`), `branch-in-use` (a worktree holds
the branch, the main checkout included, named), `no-base` (no base, or one
that is not a commit), `base-conflict`, `base-unused`, `detach-branch`,
`low-disk`. If git
fails half way, the worktrees made stay and the `git worktree remove` line
for each is printed; only the folders this run made that are still empty
are removed, so no empty `wt/NAME` is left, and any it keeps are named.
`[wt.repos]` keys, paths and rules are relative and have no `..`. There
is no `wt rm`:
removal is `git worktree remove` plus `benchdb plan` and `clean`, whose
guards check for open files, uncommitted work and pins.

| Option | Effect |
|---|---|
| `--base [REPO=]BRANCH` | the branch or commit a new branch starts from (repeatable) |
| `--branch [REPO=]BRANCH` | the branch name (repeatable; default NAME) |
| `--add` | add repos to an existing set |
| `--dry-run` | run every check and print the plan (each git command, link and clone); write nothing; exit 1 if a check refuses |
| `--workspace DIR` | the workspace (default: `benchdb.toml`'s folder) |
| `--low-disk-ok` | start under the `[disk]` floor, with a warning |

`benchdb.toml` can set the wt root and per-repo rules:

```toml
[wt]
dir = "wt"                       # default: the one worktrees root, else wt
[wt.repos.xboxrecomp]            # key: the repo's path from the workspace
base = "posix-host/portability"
link = ["third_party/llvm-mingw"]
clone = []
path = "xboxrecomp"              # a repo the scan does not find
```

### `mygame disc <list|run>`

For maintainers whose disc images live as backups (7z archives) rather
than in the workspace. `disc run` unpacks the game's backup into a temp dir
of its own, checks it, hands its path to a consumer and removes the dir,
also on failure and Ctrl-C. Its exit code is the consumer's.

```sh
mygame disc run --import check          # the backup against game_files/
mygame disc run --import replace        # game_files/ from the backup (--on local)
mygame disc run -- emulator --dvd_path {disc}   # any command, the path in {disc}
mygame disc run                         # only check the backup
mygame disc list                        # the source, its backups, the pick
```

- **Source:** a folder of `*.7z` backups (plain `*.iso`/`*.xiso` are
  copied): a mounted share, a UNC path on Windows or a local folder. The
  OS mounts it; the CLI has no network client and no default location.
- **Pick:** `--archive NAME`, else `[disc.archives] <slug>`, else the one
  backup whose name (letters and digits only, any case) holds the game's
  name or slug. None or several refuse (`disc-missing`, `disc-ambiguous`).
- **Checks**, before anything is unpacked: the archive's listing holds
  exactly one `*.iso`/`*.xiso` member, in any folder
  (`disc-not-one-image`), of at least an XDVDFS header's size; a backup
  with an archive inside it or no image at all refuses (`disc-not-image`).
  Then 7-Zip's CRC while unpacking that member only; the image's own
  format and the XBE's title ID as `import` checks them (a non-image is
  `disc-not-image`, another game refuses); the `fingerprint` verdict,
  printed (only a different title refuses).
- **Consumer:** `--import check|replace` runs `import` on the image in
  process; `-- CMD...` gets the path as `{disc}` in its arguments and as
  `$XBR_DISC` in its environment, plus every variable the game names in
  `game.toml` `[data] disc_env` (for a script that reads, say,
  `$XEMU_ISO`; names must be variable names, not the system's such as
  `PATH` or `HOME`, nor `XBR_*`/`XBOXRECOMP_*`). Not both. The command
  runs in a session of its own, detached from the terminal: a Ctrl-C or
  Ctrl-Z typed there reaches the CLI, not the command, and the CLI stops
  the command's whole group (SIGTERM, then SIGKILL after 10 s) before it
  removes the image. An interactive command cannot read the terminal's
  job control.
- **Which `game_files/`:** `--on local` checks or replaces this game's
  own (`[data] game_files`). `--on pc --import check` checks the PC
  tree's (`[disc.pc] root`/game). `--on pc --import replace` refuses
  (`disc-pc-replace`): that tree is the bench build host's, which its
  builds read under `D:/xbr/.bench-lock`, and this command does not take
  that lock.
- **Where:** `--on pc` (the default, `[disc] on`) runs the same `disc run
  --on local` on the Windows PC over ssh, in `[disc.pc] root` (the build
  host's tree, with a CLI that has this command), with the PC's own view
  of the share, in `[disc.pc] dir` (required: a `<name>-bench` folder,
  the pattern benchdb's scratch roots clean; there is no `%TEMP%`
  fallback), and this side's floor (`--min-free-gb`).
- **Disk floor:** before unpacking, `--on local` checks the free space on
  the scratch folder's disk: the image, plus its copy for `--import
  replace` when `game_files/` is on the same disk, must leave at least
  `--min-free-gb`, else `[disc] min_free_gb`, else `[disk] min_free_gb`,
  else 80 GB (`low-disk`). Free space it cannot read refuses too.
- **Scratch folder:** `--dir` (a relative one is the current folder's),
  else `[disc] dir` (absolute: a relative one refuses, and `disc list`
  reports it), else the system temp dir, resolved first. One inside
  the game, its `game_files/`, the workspace (the folder holding
  `benchdb.toml`) or any git work tree refuses.
- **Cleanup:** a run removes its own temp dir on success, failure,
  Ctrl-C, SIGTERM and SIGHUP; the consumer's group is stopped first, and
  a second signal once the cleanup has begun waits for it. Each run
  writes an owner file (`xbr-disc-owner.json`: pid, the process's start
  time, host) in its temp dir.
- **Leftovers** (`xbr-disc-<slug>-*` in the scratch parents, the system
  temp dir and `[disc] dir`): a live run's are skipped (owner on this
  host, same pid and start time). Every other one, whose owner is gone or
  cannot be checked, is named with `benchdb plan <dir>`; the CLI never
  deletes it, since derived data is removed only through benchdb, which
  journals each deletion. The PC's `*-bench` folder is a pattern
  benchdb's PC scratch root matches.
- **Limits:** a SIGKILL, a power cut or a crash of the CLI itself leaves
  the temp dir; on the PC, a Ctrl-C or a dropped ssh link ends ssh but
  not always the PC's run, and a run that dies there leaves its dir. It
  stays (the image is several GB) until `benchdb plan`/`clean` removes it;
  the next run there names it.

Refusals: `no-disc-source`, `no-disc-pc` (a `[disc.pc]` key unset),
`no-7zip`, `disc-missing`, `disc-ambiguous`, `disc-not-one-image`,
`disc-not-image`, `disc-pc-replace`, `low-disk`.

| Option | Effect |
|---|---|
| `--on pc\|local` | where it unpacks (default `[disc] on`, else `pc`) |
| `--archive NAME` | the backup's file name in the source |
| `--import check\|replace` | the consumer: `import --check` or `--replace` (`--on local`) on the image |
| `--min-free-gb N` | the floor left free after unpacking (default `[disc]`, else `[disk]`, else 80); sent to the PC with `--on pc` |
| `--source DIR` | `--on local`: the folder of backups (also `$XBR_DISC_SOURCE`) |
| `--dir DIR` | `--on local`: the temp dir's parent (default `[disc] dir`, else the system temp dir) |
| `--seven-zip BIN` | `--on local`: the 7-Zip binary (default `7zz`, `7z`, `7za`) |

The location is the machine's own: it goes in the workspace's
`benchdb.toml`, never in a repository.

```toml
[disc]
source = "/Volumes/<share>/games/xbox"  # this machine's view of the backups
on = "pc"                               # default --on
dir = ""                                # scratch parent, absolute, outside the workspace
seven_zip = ""                          # 7-Zip binary
min_free_gb = 80                        # --on local: floor after unpacking
[disc.archives]
mygame = "<file>.7z"                    # when the name match is not enough
[disc.pc]
ssh = "<alias>"                         # the PC's ssh target
root = "D:/.../{slug}"                  # holds game/ and xboxrecomp-cli/
source = '\\<host>\<share>\games\xbox'
dir = "D:/.../disc-bench"               # required: the PC's scratch, a *-bench folder
seven_zip = ""
```

### `mygame bench <command>`

Drive the Proton bench host: a Linux x86-64 machine reached over ssh that
runs the Windows build under Proton. By default (`BENCH_BUILD=local`) this
machine builds the exe, as `mygame build windows` does, and ships it with
the files beside it (PDB, `config.default.toml`, DLLs) to a run directory
of its own on the host, `$BENCH_DIR/<game>/runs/<id>/` (`<id>`: `BENCH_RUN`,
else the exe's sha256, 12 hex). A new run directory is seeded on the host
from the newest one, so rsync sends only the changed blocks; the ship
then deletes what this build lacks, so the exe's directory holds exactly
the files shipped. `run`, `golden` and `pacing` build nothing: they ship
the exe already built here (a snapshot of it, hashed) and the host checks
that sha256 again under the run lock, so a run never starts another ship's
exe (exit 76 there, an error here); one command runs one exe, so a
`build-win/` rebuilt during a `golden` stops it. Ships take no host lock:
keep a `BENCH_RUN` to one worktree. The shipped set is the exe and the
files beside it only, so a texture pack placed by hand beside the exe on
the host is deleted by the next ship. With
`BENCH_BUILD=host` the host compiles a synced tree in a distrobox, as
before. A host with `~/.recomp-no-build` refuses `build` and `tests`
(exit 78) whatever the controller asks. `mygame bench --help` is the full
text; the commands:

| Command | What it does |
|---|---|
| `setup` | once per host: umu-launcher and llvm-mingw (for symbolize); host mode also the build distrobox, cmake and ninja, which a no-build host refuses (exit 78) |
| `sync [--game-files[=reflink]]` | local: ship the exe built here. host: rsync the toolkit and the game to the host. `--game-files` sets up the host's one `game_files/` copy |
| `build [--stale-gen-ok] [-- CMAKE ARGS]` | local: build here, then ship. host: configure and compile `build-win/` on the host (shared run lock). `--stale-gen-ok` builds despite a stale `gen/`; host mode accepts and ignores it (no check there). `all` passes it on to its build |
| `buildhost build [--stale-gen-ok] [CMAKE ARGS]` \| `buildhost run ARGS [--pull REL]...` | (`BENCH_BUILD_HOST`) build on, or run `<slug> ARGS` in, the native Windows build host's tree |
| `run [GAME ARGS]` | (local: ship first when the host lacks this exe) launch the game under Proton, log to `bench-logs/<stamp>/`, pull the logs; fails on a crash or a present mismatch. The game starts from the Windows package's `launch.env.default` (`BENCH_ENV` wins), as do `pacing` and `all`; `golden` keeps its scenarios' own env |
| `golden [--record] [--only SCEN,...] [--tests]` | the golden-frame scenarios from `golden.json`, after `tests`; exit 1 on a regression, 3 when the host was busy (INCONCLUSIVE) |
| `tests` | host only (local refuses: they compile on the host): build and ctest the toolkit's Proton tests in `build-win/` under `PROTONPATH` (exclusive run lock); first restarts a box whose `/etc/resolv.conf` went stale |
| `pacing [--scen S] [--runs N] [--gate clock\|sleep] ["A env" "B env"]` | a frame-pacing A/B of one scenario under two environments |
| `logs [STAMP]` | symbolize a run's crash reports, then pull `bench-logs/` from the host |
| `symbolize [STAMP]` | name the native addresses in a run's crash reports, into `bench-logs/<stamp>/crash-symbols.txt` (default: the newest run) |
| `gc [--host] ...` | replaced by `benchdb plan` and `benchdb clean`: prints the `benchdb plan` call and exits 2 |
| `shell` | an ssh shell in the host's project directory |
| `all` | `sync`, `build`, `run` (local: build here, ship, run) |
| `integrate [--golden] [--dirty] [--stale-gen-ok]` | build the integration heads (local: here, with `gen/`'s digest the same before and after, then ship and check the host's exe sha256; host: sync and build there), then optionally `golden` |
| `doctor` | check ssh, rsync, the build mode and the host's `no-build:` marker, the host's umu-run and distrobox, a running box's `/etc/resolv.conf` (the `resolv:` line), the run lock's holder |

Flags shared by the commands that run the game: `--kill-game`
(`BENCH_KILL_GAME=1`) ends a game running outside the bench once the lock is
held; `--keep-frames` (`BENCH_KEEP_FRAMES=1`) keeps every frame dump of a
passing scenario, which otherwise drops them all once its verdict is
written (a failing or recording run always keeps them); `--bmp-frames`
(`XBR_FRAMES_BMP=1`) keeps a golden's kept frames as BMP rather than PNG
(`frames compact`); `--proton-log` (`BENCH_PROTON_LOG=full`) keeps Proton's
whole log.

Configuration comes from the environment or the game's `scripts/bench.env`
(`KEY=value` lines, never synced or committed; they win over the
environment). Quote a host path that starts with `~`.

| Variable | Meaning (default) |
|---|---|
| `BENCH_HOST` | ssh target, `user@host` (required) |
| `BENCH_DIR` | project root on the host (`~/xbox-recomp`) |
| `BENCH_BUILD` | `local`: build here and ship the exe; `host`: the host compiles a synced tree (`local`) |
| `BENCH_RUN` | the run directory's name instead of the exe's sha256 (letters, digits, `.`, `_`, `-`) |
| `BENCH_JOBS` | local builds: compile jobs (`0`, as the free memory allows) |
| `BENCH_BOX`, `BENCH_IMAGE` | distrobox name and image (`xbr-build`, `fedora:42`) |
| `LLVM_MINGW_ROOT`, `LLVM_MINGW_TAG` | llvm-mingw on the host (`$BENCH_DIR/llvm-mingw`; the tag from `game.toml`) |
| `PROTONPATH` | Proton for umu-run (`GE-Proton`, the latest GE) |
| `BENCH_PREFIX` | Wine prefix on the host (`$BENCH_DIR/prefix`) |
| `BENCH_GAME_FILES` | the host's single `game_files/` copy; every run directory (local) or other tree (host) links to it (local: `$BENCH_DIR/<game>/<game_files>`; host: `~/xbox-recomp/<checkout>/<game_files>`) |
| `BENCH_ENV` | `VAR=value` pairs for the game, split as shell words (quote a value with spaces) and passed as is (`;`, `$` and `` ` `` are plain text; an unquoted backslash is removed, so quote a Windows path: `'P=C:\games\x'`; an unbalanced quote is refused); `RECOMP_TRACE`/`RECOMP_DEBUG` entries add up with a scenario's; a key here replaces `launch.env.default`'s |
| `BENCH_TIMEOUT` | stop the game with SIGINT after this many seconds |
| `BENCH_FRAMES` | `1`: frame dumps into `bench-logs/<stamp>/frames/` on the host |
| `BENCH_HOLD_MAX` | pacing: the longest hold of the run lock if the command dies (14400 s) |
| `BENCH_PROTON_LOG` | Proton's log, `steam-default.log`: `cap` keeps its first and last 8 MiB, `full` all of it (`--proton-log`), `off` none (symbolize then needs the crash report's own load address) (`cap`) |
| `BENCH_PROTON_SEH` | `1` leaves `WINEDEBUG` to Proton, with `+seh` and `+unwind` (a line per guest exception, gigabytes on a title that traps often) and `+debugstr` (the game's `OutputDebugString` lines). Pair it with `BENCH_PROTON_LOG=cap` or `full` (`0`) |
| `BENCH_GAME_DIR` | the project tree to drive (this checkout) |
| `XBOXRECOMP_DIR` | the local toolkit checkout (`external/xboxrecomp`, else `../xboxrecomp`) |

What the harness adds to the game's env, unless `BENCH_ENV` or the
scenario sets the key. `golden run`, `golden play`, `hud-map`, `report
replay` and `bench-matrix` add the same log keys:

| Variable | Value | Why |
|---|---|---|
| `RECOMP_LOG` | `info` | the toolkit's log level: every line the checks read. A player's default is quieter; a toolkit older than the key ignores it |
| `RECOMP_LOG_KERNEL_FILE` | `1` | `xbox_kernel.log`, which `run_game.sh` pulls and benchdb ingests; players get none |
| `RECOMP_LOG_MAX_MB` | `0` | no cap on the log's size, so a long run keeps its last lines |
| `WINEDEBUG` | `+timestamp,+pid,+tid,+threadname,+loaddll,+mscoree` | Proton hosts, with Proton's log on and `BENCH_PROTON_SEH` not `1`: Proton's own adds `+seh` and `+unwind` (a line per guest exception) and `+debugstr` (`OutputDebugString` lines), which the bench drops. `+loaddll` keeps the exe's load address for symbolize. `run-info.txt`'s `wine:` line records it |

The run lock (`~/.recomp-run.lock` on the host) is taken by the host-side
scripts themselves: shared for builds, exclusive for runs and tests, waiting
up to an hour (exit 75). On a Windows host a lock file that cannot be
created at all (access denied for a minute, no holder to read) fails at
once instead (exit 77). Never wrap `bench` in an outer `flock`. With
`BENCH_BUILD=local` the host keeps one base, shared by every tree:
`$BENCH_DIR/prefix`, `llvm-mingw` (for symbolize), `xboxrecomp-cli` (only
`running_game.py`) and `$BENCH_DIR/<game>/runs/`, where `<game>` is
`[bench] remote_name`, else the game's slug, so every worktree of a game
shares it; each run directory links `game_files` to `BENCH_GAME_FILES`.
`sync --game-files` fills that copy from this tree's `game_files/` and
leaves it read-only: every run reads it, and the runtime keeps saves in
the game directory when `UDATA` or `TDATA` is there, so a ship refuses a
copy that holds either (saves then go to the save directory in the prefix).
With `BENCH_BUILD=host` the host keeps the toolkit at `$BENCH_DIR/xboxrecomp`
and the game at `$BENCH_DIR/<game>` (`remote_name`, else the checkout's
basename).
`run-info.txt` records the exe's sha256 and the commits it was built from;
a shipped exe's `provenance.txt` also names the `gen/` digest.

`bench golden` keeps, for a passing scenario, only the frames its check
read; each scenario's verdict is in its run's `golden.txt`, and every pass
adds a line to `bench-logs/golden-sessions.tsv`, ending in the host's OS
(`host=posix` or `host=windows`). On a Windows host a scenario whose only
failures are frames marked `known_divergence` there reads
`pass-with-known`, never `pass`, and keeps its frames. The toolkit's Proton tests
are skipped when the host's toolkit, the CLI, the toolchain and the Proton
and prefix versions are those of their last pass (`--tests` runs them
anyway), and when the host tree has no configured `build-win/` (a tree
synced for goldens only, with its exe copied in), since `sync` never ships
build trees, and with `BENCH_BUILD=local` (`tests=nobuild`); there `--tests`
fails. Old runs are deleted with `benchdb plan` and `benchdb clean`, which
spare runs named in `golden.json`, `TASKS.md`, `RESUME*.md`, `openspec/` or
`[bench.gc] refs` in any worktree, young runs and the runs D10 retention
keeps.

### `benchdb <verb>`

The bench results database: one SQLite file (WAL) that holds every
game's runs, golden sessions, verdicts, perf windows, builds and their
steps, releases and artifacts. `mygame bench db <verb>` is the same
command with `--game` set. Its path, the roots it indexes and the hosts are
workspace facts in a private `benchdb.toml` (`$BENCHDB_CONFIG`, else
found from the cwd), never in a game repo; the game's own settings are
`[bench.db]` in `game.toml` ([manifest.md](manifest.md#benchdb)). `bench`,
`golden`, `build`, `package` and the standalone `analyze` and `recomp`
write their rows as they finish when the db is there, and otherwise only
their record files, which `import` reads later. A failed write warns and
never changes a command's exit code.

| Verb | What it does |
|---|---|
| `init` | create or migrate the db, and load the roots and hosts from `benchdb.toml` |
| `import [PATH...] [--dry-run]` | import run dirs, session TSVs, tests-pass files, build records and inboxes (default: every root) |
| `releases` | the published releases per game and the builds that match each one |
| `show WHAT` | one run, build, session or release, with its child rows |
| `query NAME` or `query --sql SELECT` | a named query, or a read-only SELECT |
| `export` | the sessions as a TSV, or every table as JSONL |
| `pull [--host KEY]` | import the records in the hosts' inboxes, then delete them there |
| `pins [--refresh]` | the run stamps that `golden.json`, `TASKS.md`, `RESUME*.md`, `openspec/` and `[bench.gc] refs` cite in a main checkout, and that `golden.json`, `openspec/changes/`, the files a worktree changed or left untracked and its `../notes` cite in its other worktrees |
| `plan [TARGET...] [--older-than DAYS] [--states FILE] [--guard-hours H] [--frames \| --slim] [--pressure] [--release-failsafe NAME...] [--json]` | what may be deleted, why, and what is refused; it saves the plan and prints its id |
| `clean PLAN_ID [--large]` | delete what both the saved plan and a fresh plan hold, within the hour; `--large` allows over 100 GB or 20% of a disk |
| `status [--json]` | each local deletable root's size against its `budget_gb`, its disk's free space against the `[disk]` floor, and its five largest entries; it opens no db and writes nothing |
| `gc` | mark vanished artifacts missing, then optimise, rotate the backups and vacuum |
| `regress [--build B] [--against A \| --release TAG] [--runs-only \| --builds-only] [--strict] [--json]` | a build's runs and build times against its baseline |

With `[pending]` in `benchdb.toml` (or `plan --states FILE`), a citation
pins only while its work is open. `golden.json` always pins. Otherwise
each citation is matched to the work it belongs to: the refs of its table
row, list item or paragraph, of its headings (not for a table row; a `#`
line inside a code fence is no heading) and of the file's path (a
`blxNNN`, not BLiNX 1's slug, or a notes folder named as an `agent:<name>`
label), taken together. The work refs are tracker items (`BLX-n`) and
`openspec/changes/<name>` (archived as exactly `archive/YYYY-MM-DD-<name>`).
The citation pins while any of them is open, and stops pinning when all
are Done, Cancelled, in the Backlog (by state or group: nobody works on
it) or archived. A game main checkout's `TASKS.md` and `RESUME*.md` are
the exception: a Backlog item cited there still pins, because the task
list keeps runs on purpose for later (a capture of the user's, a run
that cannot be made again). With none, the refs anywhere in the
file can only keep it: a citation that maps to no item keeps pinning (fail
safe); the plan counts these in its `pins` field and `PINS:` line.
`plan --release-failsafe NAME...` lets the named ones go (`runs/<topic>`,
a stamp, or the plain name; put the targets before the flag), but only
when their verdict is `fail-safe: no item` or `fail-safe: only closed`:
a citation whose file names open work, an item the tracker does not hold
or a change not on main still pins, as do golden files. Only the agent
`[clean] orchestrator` names may pass it, by `BENCHDB_AGENT` (never
`$USER`), and only with the tracker states read; the plan file records
who passed it, the names asked, released and kept (`release_failsafe`),
and `clean` re-plans with it.

A worktree other than a game's main checkout adds only what it writes
itself: its `openspec/changes/`, its golden files, the pipeline's seed
and spin-wait inputs, the files it changed since its merge base with
main's HEAD (every tracked file when it shares no commit with main),
committed or not, and its untracked files, ignored ones included (`.md`,
`.json`, `.txt`, outside build trees), and the `[bench.gc] refs` that leave the
checkout (`../notes`: `wt/<name>/notes`, the agent's notes). Its
unchanged `TASKS.md`, `RESUME*.md` and docs are copies of main's from the
day it branched, and are not read. When git cannot list any of this
(a failure, a main checkout without a HEAD), the plan is refused.

```toml
[pending]
states = ["uv", "run", "-q", "--project", "<plane-agent>", "python", "notes/tracker_states.py"]
prefixes = ["BLX"]
cache_minutes = 10   # the states are cached in <store>/tracker-states.json

[clean]
guard_hours = 6
orchestrator = "lead"   # may pass --release-failsafe, --slim, --pressure
```

The states command prints `{"items": {"BLX-n": {"state": "Done", "group":
"completed", "labels": ["agent:x"]}}, "fetched": ISO}`; `states_file`
names a file instead. A doc with no items, or fetched over an hour ago, is
refused: the plan then runs as without a tracker (every item pins).
`[clean] guard_hours` (or `--guard-hours`, at least 1) replaces the
store's days for an unpinned run whose verdicts are all `pass` (or that
has none), and the runs root's 2 days with at least 24 hours, when the
tracker states were read. A run with any other verdict keeps the games'
`[bench.gc] days`, in the store and in the retention. A runs-root topic
stays while it is live: a `wt/<topic>` holds a checkout (a `.git` in it
or one level down; an empty dir a removed worktree left is not live), or
holds notes (`.md`, `.json`, `.txt`) not yet copied byte for byte to
`notes/<topic>/` (nothing reads them as refs there), or an item Ready, In
Progress, Blocked or In Review carries `agent:<topic>` or the topic's
`blxNNN`.

A worktree dir (`plan wt/<name>`) whose work is merged goes without
`--force-dirty` and at any age. Its notes, scripts and patches (`.md`,
`.markdown`, `.txt`, `.rst`, `.sh`, `.py`, `.ps1`, `.bat`, `.cmd`,
`.patch`, `.diff`, in any case, and extension-less files starting with
`#!`; outside a CMake build dir below a checkout root, one holding
`CMakeCache.txt`; each at most 8 MB, the ref files' limit) are copied to
`notes/<name>/<path in the dir>` first, unless a copy of the same bytes is
already there; `clean` deletes nothing when a copy cannot be made, and the
plan refuses a dir whose copy would land on a file with other bytes. Its
other untracked files (build trees, logs, results, saves) go with it; the
plan row counts them, their size and the first names. `.venv`,
`node_modules` and the other build output are regenerable wherever they
sit. Merged needs the tracker
states, a process list (`lsof`, else `/proc`), and for every checkout in
the dir, nested ones and those under an ignored dir included: a linked
worktree whose main checkout is outside the dir (a clone may hold the
only copy of its commits), no tracked edit, a HEAD the worktree made
itself (a commit, cherry-pick, revert, am, or a rebase that moved it; a
fresh worktree, or one that only caught up with main, is about to be
worked in), and that HEAD an ancestor of its repo's integration branch,
or a tip that a commit body there names (`tip <sha>`: 12 hex digits or
more, or a shorter prefix that names one object). A checkout detached
at an ancestor of the integration branch that made no commit there (a
test checkout) is merged only when nothing in the dir was written for a
day. No sha in a checkout's HEAD reflog may be out of reach of every
shared ref and of the branches' reflogs, which stay in the main repo (a
detached commit or merge left by a checkout, a reset or a switch back),
except an amend's predecessor and the picks and original tip of a rebase
that finished. A missing or empty HEAD reflog (deleted, expired, or
`core.logAllRefUpdates=false`) keeps the checkout. A checkout with an operation under way
(`rebase-merge/`, `rebase-apply/`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`,
`REVERT_HEAD`, `BISECT_LOG`, `sequencer/`) or locked (`git worktree
lock`) stays. Git data that no judged checkout accounts for keeps the dir: a `.git`
in any case, a dir that is a repository by its contents (a bare clone, a
`--separate-git-dir` target), a file starting with `gitdir:`, a
`*.bundle`, or a dir the walk cannot read. A dir with no checkout left
and none of these is merged. The plan row names each checkout's form. A worktree is refused while a process has any file
open in it (its cwd and executables included), or an item Ready, In
Progress, Blocked or In Review carries `agent:<name>` or its `blxNNN`.
The integration branch is `[clean.integration]` by main checkout, else a
game's `[bench] main_branch`, else `main`:

```toml
[clean.integration]
xboxrecomp = "posix-host/portability"
```

Build outputs go by their own rule: no merge check and no pin (they are
rebuilt from the sources), a day after their last write (`--older-than`,
or an outputs root's `days`, may change it), and never while git tracks a
file in them or a process has one open (a missing process list keeps
them). A worktree's build tree also waits while the worktree is live (a
process anywhere in `wt/<name>`, or a started item labelled
`agent:<name>`), and `wt/build-matrix` and its trees are never planned, by realpath (an
outputs root or link pointed into it too): the
build-all matrix reuses them, saved exes included. They are CMake trees (`build*` or `*-ctest`, holding
`CMakeCache.txt`) named as `wt/<name>/<tree>` or
`wt/<name>/<checkout>/<tree>`, and, in a `kind = "outputs"` root, the
CMake trees at its top and `dist/.stage-*`. An outputs root names a
checkout that the floor and `[never]` keep; for these outputs only, that
checkout's own entries do not refuse them, and everything else in it is
refused. A sweep (`plan <root>`) lists only those shapes:

```toml
[roots.cat-out]
path = "cat"
kind = "outputs"
pattern = ['build[^/]*', '[^/]+-ctest', 'dist/\.stage-[^/]+']
```

A scratch root's session dir is still an explicit-path delete as a
whole, but one item of its scratchpad (`<entry>/scratchpad/<name>`, or
`<entry>/<name>` when the pattern matches the scratchpad itself) may be
named alone: it goes by its own age while the session lives, and never
while a process has a file in it.

`plan --frames` plans only the `frames/` dirs of runs in
the db whose verdicts are all `pass`, when nothing pins them.

`plan --slim [TARGET...]` plans only the bulk of the runs roots' topics
(a runs root by name, or a path in one, which bounds it; no target is
every runs root): the files with a `[clean.slim] suffixes` suffix and
the dirs matching its `dirs` globs, taken whole, each of at least
`min_mb` MiB and not written for `days`. Everything else in the topic
(logs, json, png, verdicts, any file type not listed) stays. Slim
overrides the pin of the topic as a whole and the stamp pins of its
runs, and each row names the pins it kept for the rest. A golden file
that names the topic, or any path in it by its workspace path or from
the topic down (`<topic>/...`), keeps the whole topic. A live citation
of a path below the topic keeps that path and all under it (one frame
cited keeps that frame, not the dumps beside it), and a `dump-*` dir
with any cited path inside stays whole. A topic or stamp pinned by
started work (Ready, In Progress, Blocked, In Review) is not slimmed. A
live topic, a process with a file open in it (or no process list), a
never path, and a run dir with `run-info.txt` but no `exit-code` keep
the topic; a link is never a candidate. The plan's `slim` field and
`SLIM:` line count the topics, candidates and the small ones skipped.

```toml
[clean.slim]            # the defaults
suffixes = [".bmp", ".img", ".f32", ".bgra", ".rec"]
dirs = ["dump-*"]
days = 7                # at least 1
min_mb = 1
```

`plan --pressure` plans as usual, then again with every age capped at 1
day (`--older-than` still wins; a failing run's store evidence keeps its
own retention up to that day, even under `--guard-hours`). Pins hold as
in the normal plan: the Backlog pins of the main task lists and the
fail-safe pins let go only for the names given to `--release-failsafe`
(a Backlog one then shows `(released by --pressure)`; without the name
it says `--pressure releases it only by name`). Golden files, open work,
unknown items, specs not on main, live topics (asked of the tracker even
without `--guard-hours`), uncommitted worktree work, never paths, the
floor and the store's retention still hold. The plan is the normal
plan's rows plus the pressure-only ones, whose rule starts `pressure
(normally refused: <why>)` (one that covers normal rows replaces them).
Pressure frees space toward a budget, so only a local root with
`budget_gb` takes pressure-only rows: oldest first while the root, after
the plan, is over its budget; the rest are refused as `pressure: not
needed`. In a root with no budget, or on a remote host, the normal plan
stands and each such row is refused as `pressure: no budget_gb on the
<root> root; normally refused: <why>`. Worktree and scratch roots stay
explicit-path only. The plan's `pressure` field and `PRESSURE:` line
count them; `budgets` and a `BUDGET:` line per budgeted root show use,
budget, planned bytes and use after.

`--slim` and `--pressure` are for the `[clean] orchestrator` only, with
the tracker states read. `clean` re-plans with them, so it too runs as
`BENCHDB_AGENT=<orchestrator>` (the plan's hint line says so); under
pressure the re-plan sizes the roots again and deletes only the rows both
plans hold.

A local deletable root may carry a budget (decimal GB) and leave entries
out of its count. A budget alone changes nothing a plan selects: it bounds
`--pressure` and shows in `status`.

```toml
[roots.wt]
path = "wt"
kind = "worktrees"
pattern = ['[A-Za-z0-9_.-]+']
budget_gb = 40
budget_exclude = ["build-matrix"]   # top-level names
```

`regress` compares build B (by default the game's newest integration build)
with a baseline:
- **Runs**: by default, the builds of the release before B. Only clean runs
  count: stock, not busy, exact flip counts, and judged `pass`,
  `pass-with-known` or `REGRESSION` (an unjudged run counts when it exited
  0). It flags a drop in flips/s of 25% or more, or a frame-ms p50 or p95
  1.5 times higher or more, on D3D11 and Metal. Other backends are listed,
  never flagged.
- **Memory**: the same clean runs' `[MEM] exit` figures (the game's RAM
  peak and the GPU memory peak its backend reports), one `mem` line per
  host, backend and scenario. It flags a peak 1.25 times the baseline's
  or more (`mem_rise`), on every backend. `bench run` and the golden runs
  also print the run's figures (`mem: ram ... gpu ...`). A run killed
  before its exit line keeps its last sample as `mem_sample_*` metrics,
  which are never compared.
- **Build times**: against the median of the 5 newest comparable builds
  before B (the same host, target, kind, cold or warm, fresh `gen/`, jobs,
  ccache and toolchain). A measure is flagged at 1.5 times and 30 s
  longer, with at least 3 baselines. Cold and full builds are measured by
  their total and each step; package and patch by their steps; a fresh
  recomp or analyze by its step; an incremental build by seconds per edge.

The thresholds are `[bench.db.regress]` in `game.toml`. A flag is printed
and the exit code stays 0, unless you pass `--strict`. `bench integrate
--golden` prints regress for the build it shipped once the golden ends,
and `package` prints its own build times. Neither changes its exit code.

## Developer tools

Each tool takes the game's paths from `game.toml` and then its own
arguments; `mygame <tool> --help` prints them.

| Tool | What it does |
|---|---|
| `mygame golden <subcommand>` | the golden-frame compare: `plan`, `frames`, `diff`, `check`, `prune`, `record`, `reference`, `dumpat`, `anchors`, `pulls`, `refs`, and `run` |
| `mygame pacing-stats LOG...` | frame-pacing statistics from run logs (`RECOMP_TRACE=flip,pacing=all`): interval percentiles, flips/s, an A/B with `--arm` |
| `mygame bench-matrix <command>` | settings matrices: `plan`, `run`, `series`, `collect`, `analyse`, `compare`, `windows`, and `report` |
| `mygame audio-check WAV` | checks on an audio dump or an xemu reference capture; runs in the game's `.venv` (needs numpy) |
| `mygame wrapper --check` / `--print` | compare the game's bootstrap with this CLI's template, or print the template |
| `mygame workflow --check` / `--print` | compare `release-wizard.yml` (with `[wizard]`) and `checks.yml` (with `[public]`) with this CLI's templates, or print them |

`bench-matrix report RESULT [--scene TOML] [--baseline RESULT] [--out DIR]
[--public REPO]` renders an analysed result as `index.html` and
`report.json` (default `RESULT/report/`): per host the figures of its
sampler group, a radar per split value, the best settings by the scene's
`[report]` table and the hardware, run and build blocks. `--public` also
writes the radar SVGs and the README part between `<!-- xbr:bench SCENE
begin -->` and `<!-- xbr:bench SCENE end -->` into the game repo, from an
allow-list of fields, after a leak check with the repo's `audit-private`
patterns and the scene's host keys. It exits 1 and writes nothing when the
check finds a leak or the README has no markers (it prints the part then),
and 2 when no `audit-private` file exists. `run` and `series` take the
build from the exe's `manifest.json`, else `--build-version`,
`--game-sha` and `--toolkit-sha`, and refuse without one.

`golden check` fails a run whose `[ENHANCE]` line shows a non-stock value
for a toolkit key or one of the game's (`golden.enhance_stock`); `golden
prune SCEN=DIR` drops the flip dumps a passing check did not read.

`golden run [SCEN...] [--backend metal|cpu] [--secs S] [--exe PATH] [--out
DIR] [--keep-frames] [--bmp-frames] [--lock-wait S] [VAR=val...]` is the golden pass on a
Mac's own build: each scenario runs headless with dummy audio under the Mac
run lock (`~/.recomp-mac-run.lock`), dumps its frames by flip, stops once
the last frame its check reads is dumped, warns when the Mac is loaded (the
pace check then says INCOMPLETE), then checks and prunes as `bench golden`
does (its verdict does not weigh the D3D11 present check, so a present
mismatch keeps the frames of a pass). Each run is `bench-logs/<stamp>-<backend>-<scen>/` with its `golden.txt`.

### `mygame frames compact [--dry-run] [--jobs N] [--pins FILE]... [--no-pins] DIR...`

The toolkit's dumpers write BMP (a plain copy, so the game's timing is
untouched); the CLI turns the frames a command keeps into PNG once the run
is over. `bench golden` (after its pull, check and prune), `golden run`
(after the Mac run lock is released) and `hud-map capture` and `check` do
it on their own; `--bmp-frames` or `XBR_FRAMES_BMP=1` keeps the BMPs.
`frames compact` does the same to frames already on disk, and also works
outside a game (`xbr frames compact`).
`bench golden` and `golden run` warn when the game root is a git worktree
whose `bench-logs/` is a folder rather than a link to the shared store:
runs written there would go with the worktree.

Each `*.bmp` under DIR (no link followed, nothing outside DIR touched)
becomes a PNG of the same base name (`flip_01139.bmp` -> `flip_01139.png`):
filtered per row and deflated with the standard library, a quarter of the
BMP's size or less on the game's frames. The PNG is read back from disk by
a decoder of its own and compared with the BMP's pixels before the BMP is
removed; it takes the BMP's mtime. A mismatch, a BMP it does not take
(only uncompressed 24 and 32 bpp with the 40-byte header: a V4 or V5
header's colour space or ICC profile would be lost) or a PNG of that name
with other pixels keeps the BMP and is named on stderr (exit 1 for a
mismatch or conflict). The PNG is linked into place, so one made meanwhile
is never overwritten. A 32 bpp dump's fourth byte becomes an alpha channel
unless it is 0 in every pixel (as the dumpers write it); every reader reads
RGB.

Every frame reader (`golden`, `hud-map`) takes either: the PNG when there
is one, else the BMP. The golden compare gives the same metrics on both.

Pins: what the game's docs cite stays BMP, as benchdb would keep it.

- `golden.json` and each `--pins FILE` pin a file by its name or its path
  under DIR, as `golden reference` reads those dumps by name.
- The reference text benchdb reads (`golden.json`, `TASKS.md`,
  `RESUME*.md`, `openspec/`, the seeds and `[bench.gc] refs` less
  `refs_exclude`, in the main checkout and the current worktree) pins a
  file by a path to it (`runs/<topic>/shot.bmp`), every file in a folder it
  names by path (`runs/<topic>`, but never `runs/` or `bench-logs/`
  themselves, nor the game root or a folder above it), and every file of a
  run whose stamp (`YYYYMMDD-HHMMSS`) it names.

`--no-pins` drops both defaults. `--dry-run` converts in memory and checks,
then prints what each DIR would save and each file left as pinned; it
writes nothing.
`--jobs N` sets the worker processes (default the CPUs less one, at most 8).

A scenario that sets `RECOMP_HDD_DIR=@seed:PATH` in its `golden.json` env
boots on an hdd tree of its own: `PATH` (relative to the game root, and
gitignored like the reference frames, since it holds a save game) is copied
into each run's `hdd/`, and its `UDATA` is the save, so a scenario can start
from a save game. `golden run` clones it next to the run and removes the copy
afterwards (kept with `--keep-frames`); `bench golden` rsyncs it once to the
host's `<base>/golden-seeds/PATH` and each run copies it into its log dir and
deletes the copy when it exits, however it exits; `bench logs` never pulls an
`hdd/`. `RECOMP_SAVE_DIR` points at the copy too. A seed is checked before
any copy: a non-empty relative path with no `..`, inside the game root but
not the root itself or the game files, holding a `UDATA/`, with no symlink
in it. A missing or refused seed stops both before any run. Keep a fixture
read-only (`chmod -R a-w`): the copies, and the host's rsynced seed, are made
writable. A `golden run` scenario with no seed and no `RECOMP_HDD_DIR` of its
own boots on an empty `hdd/` of the run's own, never the runtime's default hdd
root (the player's disk).

A scenario's `dump_slack` is a flip count or `[before, after]`, how far an
anchored frame's dumps reach either side of its reference flip; the
pair suits a host that only ever runs early (or late) of the reference.
The pace check judges a run against its own backend's references (a label
`metal`, or `d3d11-b` for `d3d11`), or against all of them when it has none.

A scenario's input is the toolkit's scripted pad (`RECOMP_DEBUG=pad_script=`):
steps `<ms>:btn[+btn][:hold ms]`, timed from the first pad report, or
`f<flip>:btn[+btn][:hold flips]`, timed by the executor's flip count, in
decimal. A flip-timed step lands within about 1-2 flips of the same point on
a steady screen; loading screens and movies take a different number of flips
per host, so hold presses that wait on a screen generously. A stick can be set
to a value, `lx=-12000` (`ly`, `rx`, `ry`). `golden` checks every scenario's
script before a run. A recorded route is too long for one variable (Windows
allows 32767 characters), so a scenario names its file:
`RECOMP_DEBUG=pad_script=@PATH` (or the older `RECOMP_PAD_SCRIPT=@PATH`),
PATH relative to the game root, private and checked like an hdd seed (an
absolute or `~` PATH is refused). A check compares the runtime's
`PAD: script of N step(s)` with the CLI's own count of the script: a
different count is FAIL (the route did not play as written), no such line
INCOMPLETE. A frame with no reference yet is NOREF (INCOMPLETE), and a frame
a backend skips (`skip_backends`) gets no dumps on it and no wait for it.
`golden run` starts the game in the root, and
`bench golden` ships the file to the host's `golden-seeds/PATH`, where
`run_game.sh` hands it to Wine as a `Z:` path. `golden play SCEN --record FILE [--no-script]
[--secs S] [--backend metal|cpu] [--exe PATH] [--out DIR] [--lock-wait S]`
boots SCEN in a window with the host's sound (an agent sets
`SDL_AUDIODRIVER=dummy` and `SDL_AUDIO_DRIVER=dummy`) and the keyboard on, on
a copy of its hdd seed or an empty hdd of the run's own (never the player's),
under the Mac run lock, for a person to play while
`RECOMP_DEBUG=pad_record=FILE` writes the pads (script and person both) as
flip-timed steps, the sticks at their values. FILE cannot hold a comma.
`--no-script` drops every script the scenario names and starts at the title;
without it the recording holds the scenario's own presses too, so cut them
with `--from` before the recording goes after that script. Closing the game,
Ctrl-C, SIGTERM and SIGHUP all stop the game and remove the hdd copy. The
game's `[input] play_unset` in `game.toml` lists its own input pins that play
drops. `golden pad FILE [--from F] [--to F] [--shift N]` prints a recording's
steps, cut to flips `[F, T)` and moved by N flips, as the comma list a
scenario's `pad_script=` takes.
