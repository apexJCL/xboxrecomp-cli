# game.toml

A game's manifest. It holds everything the CLI needs to know about one
game, at the game's root, beside its bootstrap (`<slug>.py`). The CLI
reads and validates it on every command:
- An unknown key or table is an error, so a typo never falls back to a
  default without a word.
- A missing required key is an error, and so is a value of the wrong type.
  The error names the key.
- Paths are relative to the game root, written with `/`, and must stay
  inside it.
- Tables other than `[package]`, `[enhance]`, `[extract]`, `[wizard]`,
  `[public]` and `[layout]` are always present in effect: a table you
  leave out takes its defaults.

The CLI never writes this file, except once: `xbr new DIR` writes a starter
one (every required key filled in, the defaults written out with their
comments) and never touches it again.

Three tables are also read by the bootstrap and by the help that prints
without uv, using a line parser instead of a TOML parser: `[cli]` (`tag`,
`commit`, `url`), `[game]` (`name`, `slug`) and `[build]` (`windows_dir`,
`macos_dir`). Write those keys as plain one-line strings: `key = "value"`.

BLiNX 2's manifest is the full example
([blinx2-recomp/game.toml](https://github.com/apexJCL/blinx2-recomp/blob/main/game.toml)).

## Top level

| Key | Default | Meaning |
|---|---|---|
| `schema` | required | The manifest format; this CLI reads `1`. |

## [game]

| Key | Default | Meaning |
|---|---|---|
| `name` | required | The name players see: help, installer, app, README. |
| `slug` | required | The command and prog name, `[a-z0-9-]`: the bootstrap is `<slug>.py`. |
| `env_header` | `""` | The game's `recomp_env` keys. Reserved: doctor names it. |
| `env_doc` | `""` | Their documentation. Reserved, like `env_header`. |

## [xbe]

| Key | Default | Meaning |
|---|---|---|
| `path` | `<data.game_files>/default.xbe` | The dumped executable. |
| `title_id` | required | `import` and `package` refuse an XBE with another title ID, unless it is another release of this game (`title`, `alt_title_ids`). `fingerprint` calls such a dump another release, as for `region`. |
| `sha256` | `[]` | The known dumps, the ones the goldens were recorded on. Another dump still builds, packages and plays, with the warning its fingerprint calls for (below), but `bench golden` refuses it. An empty list turns the check off. |
| `sections` | `{}` | A table, `[xbe.sections]`: each section's name and the sha256 of its raw bytes, for the dumps `sha256` lists (`xbr fingerprint --toml` prints it). It classifies an unlisted XBE: `header` when every section matches (no warning), `data` when only data sections differ ("modded data, code stock"), `code` when a section the pipeline translates (`.text` and `[pipeline.disasm] extra_sections`, or every executable section without `text_only`) differs ("modded code, unsupported, may crash", naming them). Empty: an unlisted XBE is `unknown`. `manifest.json` records `xbe` = `{sha256, verdict, sections}`. Nothing refuses but `bench golden`. |
| `region` | not recorded | The reference dump's certificate game region flags (`0x1` NTSC-U, `0x2` NTSC-J, `0x4` PAL, `0x7` region-free; `0x80000000` marks a manufacturing disc), as `xbr fingerprint --toml` prints them. A dump with other flags is another release: its warning says so and names both, before any section verdict, and with neither `sha256` nor `sections` it is `unknown` rather than `known`. Record `sections` with it: a stock dump whose region flags alone were patched has the same sections, so with them it reads `header` (no warning), without them it reads another release. CLI v0.20.0 and earlier refuse `region`, `version`, `title` and `alt_title_ids` as unknown keys. |
| `version` | not recorded | The reference dump's certificate version; another one is another release, as for `region`. |
| `title` | `game.name` | The reference certificate's title. `import` and `package` take a dump with another title ID whose title matches it (case, spaces and punctuation aside) as another release, with a warning. |
| `alt_title_ids` | `[]` | The reference certificate's alternate title IDs, only those of this same game (other regions): a sequel may list its prequel's, so `fingerprint --toml` prints them commented out. A dump whose title ID is among them, or whose own alternate title IDs hold `title_id`, is another release too, when both IDs have the same publisher (the high 16 bits). |
| `variant` | `[]` | `[[xbe.variant]]`: a known dump that is a listed one (`sha256`) but for a few bytes, such as a clean disc whose listed dump carries a ripper's disc-check patch. Each has `sha256` (the file as it comes off the disc, not in the `sha256` list), `why` (what it is, said whenever it is patched) and `patch`, 1 to 64 `{ offset = <file offset>, from = <its byte>, to = <the listed dump's byte> }`. `fingerprint` judges it as the dump it patches into (`known`, JSON `variant` = `why`). `import`, `analyze`, `build` and `package` write the bytes into `game_files/` before they read it (a new file renamed over the old, so a clone of the player's copy keeps its bytes), so the generated code, the gen key and `bench golden` see the listed dump; `import --check` takes the patched XBE as matching its source. `import --link` refuses one, and a linked `game_files/` holding one is refused before the build. A byte that is not `from`, or a result the `sha256` list lacks, is refused as a mistake in `game.toml`. CLI v0.23.0 and earlier refuse the table as unknown. |

## [cli]

| Key | Default | Meaning |
|---|---|---|
| `tag` | `""` | The xboxrecomp-cli release this game is tested with (`v0.2.0`). The bootstrap clones and checks out that tag; `pins refresh` names a newer `v*` release. |
| `commit` | `""` | The commit (40 hex). Alone, it is the pin. With `tag`, it locks the tag: a tag that names another commit (moved, or re-pushed) is refused. `doctor` compares the running CLI with it. |
| `url` | `""` | Where the bootstrap clones the CLI from, when it finds none ([bootstrap.md](bootstrap.md#search-order)). |

`tag` or `commit` is required; both is the safe form. A tag alone trusts
the tag: the bootstrap fetches it when the clone lacks it, and a clone that
already has it uses its own copy (a tag moved on the remote is never
fetched over it). `tag` needs xboxrecomp-cli 0.2.0 or newer: an older CLI
stops on `cli.tag: unknown key`, so pin a 0.2.0+ release (or commit) when
you add it. A `url` may not start with `-`.

## [toolkit]

| Key | Default | Meaning |
|---|---|---|
| `url` | required | The toolkit repository `setup` clones: the fork (`https://github.com/apexJCL/xboxrecomp.git`) or upstream (`https://github.com/sp00nznet/xboxrecomp.git`). |
| `tag` | `""` | The toolkit release (`blinx2-v0.1.0`). `setup` clones and checks out that tag; `pins refresh` names a newer release with the same prefix. |
| `branch` | `""` | Its branch; `pins refresh` prints that branch's head. Required without `tag`. |
| `commit` | `""` | The pinned toolkit commit (40 hex). Required without `tag`; with it, it locks the tag as in `[cli]`. |

`$XBOXRECOMP_DIR` names another checkout and wins over the pin: the CLI
uses it as it is. On upstream's pin the parts only the fork has degrade
(`doctor`'s `features:` line): recomp gets no `--spin-waits` (one warning),
and the wizard leaves out the config options (see
[wizard.md](wizard.md#the-config)).

## [toolchain]

| Key | Default | Meaning |
|---|---|---|
| `llvm_mingw` | `""` | The llvm-mingw release tag. The windows target and the bench need it. |
| `nsis` | `"3.13"` | The NSIS version, used on Windows build hosts only. |
| `sdl3` | `""` | The SDL3 release the toolkit is tested against, such as `"3.4.18"`. `pins refresh` pins its source tarball, which `setup --ios` builds for iPadOS, and `doctor` on macOS warns when the installed SDL3 is an older major.minor. Leave it empty for a toolkit still on SDL2. |

## [pipeline]

| Key | Default | Meaning |
|---|---|---|
| `game_name` | required | `recomp --game-name`. It is written into every generated file, so it is fixed for the life of the game. |
| `gen` | required | The generated code. `gen.key.json` and the regeneration marker sit beside it. |
| `out` | `"analysis"` | Every intermediate. |
| `analysis_json` | `""` | Where `parse` writes the XBE analysis. Empty writes it beside the XBE (`<stem>_analysis.json`); a game whose dump is read-only, such as a link to the player's own copy, names a path under its tree (`parse` makes the directory). |
| `seeds` | `[]` | `--seed-functions` files for disasm. |
| `icall_seeds` | `true` | Seed from the toolkit's icall_feedback database, when there is one. |
| `spin_waits` | `""` | `recomp --spin-waits`. Empty passes no flag; so does a toolkit whose recomp has no such flag (upstream xboxrecomp), with one warning. |
| `trace_stores` | `""` | The default ranges of `recomp --trace-stores` (`LO+LEN` or `LO-HI`, comma-separated), a debug lift that logs every guest store into them. Used only when that flag is given; `RECOMP_TRACE=stores=...` overrides it at run time. |
| `exclude_manual` | `""` | `recomp --exclude-manual`. Empty passes no flag. |
| `split` | `250` | Functions per generated file. `SPLIT` in the environment overrides it. |
| `names_hooks` | `[]` | Scripts run after `names`, given the functions.json path. |
| `ghidra` | `true` | Whether the optional Ghidra stage is offered. |
| `symbols` | `""` | A symbol map ([docs/symbols.md](symbols.md)): its function names become gen's identifiers, and its notes, globals, fields and labels become comments. Empty leaves gen as it was. |
| `imported_symbols` | `""` | Names a tool wrote ([docs/xbsdb.md](xbsdb.md): `xbsdb` writes XDK library names): read like the symbol map, below every name in `symbols` and `names`, which win. |
| `xdk_symbols` | `""` | XDK library names `xdklib` matched from your XDK's `.lib` files ([docs/xdklib.md](xdklib.md)): read below `symbols` and `names` and above `imported_symbols`. |
| `derived_symbols` | `""` | The names `derive` worked out, with a tier each ([docs/derive.md](derive.md)): read below every other names file, so a derived name only fills an address still called `sub_`. Not port names. |
| `names` | `""` | The port's names ([docs/names.md](names.md)): the functions, globals and values the hand-written code and seeds use, at the reference's addresses. `analyze` and `recomp` write `gen/recomp_names.h` for the release in `game_files` and pass recomp `--names`. Empty changes nothing. |
| `releases` | `"config/releases"` | The release maps `match` writes: one `<id>.toml` per other release, giving the names its addresses. Read only with `names`. |
| `middleware` | `[]` | `[[pipeline.middleware]]`: third-party code linked into the game (CRI's ADX and Sofdec, say), one table per library: `prefix` (a lower-case word), `ranges` (`[[start, end], ...]`, guest addresses, end exclusive, of function starts), `sections` (whole sections), `own` (the library's own name prefixes, such as `"ADXT_"`: a name starting with one marks itself) and an optional `note`. Every function there reads as the library's in gen: `derive` prefixes the names it gives unless they are in the library's own spelling, and a function nothing names is `<prefix>_XXXXXXXX` instead of `sub_XXXXXXXX` ([docs/symbols.md](symbols.md#middleware)). Hand names carry the prefix in the map, unless they are in the library's own spelling; a map name shaped like a placeholder is refused. Part of the generation key. |
| `adx_notice` | `true` | Whether `analyze` prints the CRI ADX notice: for an XBE that links CRI ADX, when the game's `RECOMP_ENV_GAME_DEFAULTS` has neither a `GUEST_LOCK` nor a `GUEST_SCHED` row (a game with either has made its choice), it says what to try ([porting.md](porting.md#cri-adx)). `false` for a game that measured its own choice. The detection is recorded in `<out>/middleware.json` either way. |

### [pipeline.disasm]

| Key | Default | Meaning |
|---|---|---|
| `text_only` | `false` | `--text-only` when true. The default sweeps every executable section except the PE data sections (`.data`, `.rdata`, `.idata`, `.reloc` …, which are skipped by name whatever their flags), as Burnout 3 does: the XDK libraries (D3D, DSOUND, XGRPH, XPP, ...) sit in sections of their own, and with `.text` alone they have no function boundaries, so every call inside them becomes a stub that returns without running. Upstream's README passes `--text-only`, which is why a title made that way stubs its libraries. Set it true when the XBE flags data sections executable (BLiNX 2's model sections), which would otherwise be swept into phantom functions, and list the code sections in `extra_sections`. |
| `extra_sections` | `[]` | `--extra-sections`: code sections swept besides `.text`. Read with `text_only = true` (BLiNX 2 lists the XDK libraries and its middleware), or for a section the sweep would otherwise skip. |

## [mods]

The functions a mod may hook (the toolkit's mod API, `hook()`). The
recompiler cannot put a hook check in every function, so the game lists
the ones it offers; each gets a slot that costs one load and a predicted
branch while no mod hooks it. An empty list (the default) generates the
same code as a game without this table.

| Key | Default | Meaning |
|---|---|---|
| `hook_functions` | `[]` | Each entry is a function's VA (`"0x0003B180"`), `"sig:<name>"`, a row of `[mods.signatures]`, or `"name:<name>"`, a function in `[pipeline] names` at its address in the dump's release. The order is the slot order. |
| `st0`, `no_st0` | `[]` | `hook_functions` entries that return a float in st0, or do not. Use them for the entries whose float return `analyze` cannot work out. An entry named here is not checked. |

### [mods.signatures]

One table per signature, named by the `sig:<name>` entries that use it.

| Key | Default | Meaning |
|---|---|---|
| `pattern` | required | The function's first bytes, as hex pairs with `??` for any byte: `"55 8B EC 83 E4 F8 ?? ?? ?? ?? 56"`. |
| `section` | required | The XBE section searched (`".text"`). The pattern must match exactly once there. |

`analyze` resolves the list into `config/hook_functions.json` (the `hooks`
stage, which runs only when the list is not empty) and fails when an entry:
- is a signature that matches no place, or more than one, in its section;
- is a name that `names.toml` does not list as a function, or that the
  `exclude_manual` file defines or wraps as `XBR_FN(name)` or
  `XBR_GEN(name)`;
- is not a function start in the disassembly (seed it first), or starts
  inside another function, which could run it without calling it;
- names a function the `exclude_manual` file defines or wraps by hand: one
  function has one owner, so either a mod hooks it or the game's C does;
- has `ret n` instructions that pop different byte counts, since a skipped
  call must leave the stack as the body would;
- has a float return that the disassembly does not settle, and is not
  named in `st0` or `no_st0`. The x87 stack depth at its returns must agree,
  and no path may return straight after a call or jump that `analyze` cannot
  follow (an indirect call, a virtual call, or a jump into another function).
  A caller that uses st0 right after the call is taken as proof of a float
  return.

The file records each slot's VA, `ret_pop` (the `n` of its `ret n`),
whether it returns a float in st0 and whether that came from an override.
A `name:` entry that the dump's release map leaves unplaced gets no slot,
with one line: the mod code under its `#if XBR_HAVE(name)` is left out of
that release too. Use `name:` for a game with more than one release, where
neither a VA nor one signature fits them all.
Without `name:` entries, commit the file with `game.toml`, like the seed
files: `recomp` reads it, and `analyze` warns when git does not track it.
With them, the slots differ by release, so `analyze` writes them to
`<out>/hooks/hook_functions.json` beside the disassembly, never to
`config/`: an analyze of another release leaves the clone unmodified. That
file also records the release and the entries it leaves unplaced, and
`recomp` refuses it for another release's dump. `analyze` warns when an
old `config/hook_functions.json` is still there. `recomp` then emits each listed
body as `sub_X_gen` and writes `gen/recomp_hook_slots.c`, where `sub_X` is
the slot (`RECOMP_HOOK_CALL` from the toolkit's `src/kernel/recomp_hook.h`;
`recomp` fails on a toolkit without it). Both the file and the `[mods]`
table are inputs of the generation key, so a changed list, signature or
override stales `gen/` until `analyze` and `recomp` run again.

With mod packages in the build ([mod packages](mods.md)), the table the
pipeline reads is the game's merged with theirs: their hooks after the
game's, an entry the game already lists the same slot, their signatures
namespaced `<id>.<name>`. A package that adds a hook moves the slot file
to `<out>/hooks/hook_functions.json` (the game's own file is never
rewritten), and its `[[name]]` rows, release rows and seeds join the
game's in `<out>/mods/`. The game's `[mods]` table here stays the game's
own; `mods list` shows what each package adds.

```toml
[mods]
hook_functions = ["0x0003B180", "sig:hud_draw", "0x00041A20"]

# A virtual call ends 0x00041A20, so analyze cannot tell its return.
no_st0 = ["0x00041A20"]

[mods.signatures.hud_draw]
pattern = "55 8B EC 83 E4 F8 ?? ?? ?? ?? 56"
section = ".text"
```

## [android]

Optional. The Android app `build android` makes (the APK is self-built
and never published).

| Key | Default | Meaning |
|---|---|---|
| `package` | `"com.example.<slug>"` (`-` as `_`) | The Android package id: dot-separated Java identifiers. |
| `label` | `[package] app`, else the slug | The launcher label and the APK's file name. |

## [build]

| Key | Default | Meaning |
|---|---|---|
| `exe` | required | The CMake target and file name (`.exe` on Windows). |
| `exe_dir` | `""` | Where the exe lands inside the build dir, if not at its top. |
| `targets` | `["windows"]` | The build targets this game supports: `windows`, `macos`, `linux`, `android`. `build` with no target builds this host's own (`macos` on a Mac, else `windows`) when it is listed, else the first listed. `linux` is the native Linux build (Direct3D 11 over Vulkan through DXVK-native), cross-built against the Steam Runtime 3.0 (sniper) sysroot; see `linux` below. |
| `windows_dir`, `macos_dir`, `linux_dir`, `android_dir` | `"build-win"`, `"build"`, `"build-linux"`, `"build-android"` | The developer build dirs. |
| `toolchain_file` | `""` | The CMake toolchain file for the windows target. Empty uses the CLI's own `src/xboxrecomp_cli/cmake/llvm-mingw-x86_64.cmake`, locally and on the bench host. |
| `stock_cmake` | `["-DXBOXRECOMP_ENHANCE=ON", "-DXBOXRECOMP_APU_DSP=ON"]` | Passed on every packaging configure, so that a cache cannot keep a non-stock value. It is also the stock rule: `package` refuses a cache whose `VAR` differs from a `-DVAR=VALUE` here (booleans by CMake's truth), without `--allow-nonstock`. Without `-DXBOXRECOMP_ENHANCE=ON` here the game is built without the enhancements layer even on a toolkit that has it: `package` then stages no `config.default.toml` (none is needed) and the wizard offers no config options. `-DXBOXRECOMP_APU_DSP=ON` builds the APU's DSP JIT (dsp56300), which the exe runs by default; the toolkit then downloads its pinned archive on the first configure, into `third_party/dsp56300`, which the CLI names on a packaging configure and on a tree's first configure, so every build dir it configured that way shares it; a tree configured before (or by hand) keeps its own `_deps/dsp56300` until its next packaging or fresh configure. A configure without network fails there unless `XBOXRECOMP_DSP56300_ARCHIVE` names an offline copy. |
| `nonstock_vars` | `[]` | Cache variables `package` refuses without `--allow-nonstock`. |
| `icon_var` | `""` | The CMake variable that compiles the icon into the exe. |
| `ccache` | `"off"` | Compile through ccache: `"off"`, `"auto"` (when one is on `PATH`) or `"on"` (one must be). `--ccache` turns it on for one build ([commands](commands.md)). |

### [build.resources]

What a build of this game needs, for the job count and the disk check
(commands.md, Build jobs and disk space). All optional; measured figures
raise them, never lower.

| Key | Default | Meaning |
|---|---|---|
| `gen_job_mib` | `0` | The peak memory of one compile of a generated file, in MiB. 0 estimates it from the largest `gen/` file (140 MiB per MB, at least 512). |
| `tool_mib` | `0` | The peak memory of the largest analyze tool, in MiB, for the warning before it runs. 0: no warning until one is measured. |
| `tool_step` | `""` | That tool's name in the warning (`disasm`). |
| `generate_mib` | `1024` | What the analysis and `gen/` take on disk, in MiB. |
| `tree_mib` | `512` | What a build tree takes on disk, in MiB. |
| `game_files_mib` | `0` | What the imported game files take on disk, in MiB. Doctor and the disk check count it before the first import, when there are no game files to measure. 0: unknown. |
| `gen_targets` | `[build.exe]` | The CMake targets whose objects go in the generated-code job pool. |

## [data]

| Key | Default | Meaning |
|---|---|---|
| `game_files` | `"game_files"` | The dumped disc. |
| `game_files_exclude` | `["default_analysis.json", "UDATA", "TDATA"]` | Left out of a bundle; an import carries them into the new tree. |
| `reference_files` | `0` | The reference dump's file count, without `game_files_exclude` names: `doctor` prints the dump's count against it (`assets:`), for information only. `0`: no line. |
| `disc_env` | `[]` | Variables `disc run` sets to the disc image's path for its command, besides `$XBR_DISC`: the names the game's own tools read (an xemu capture script's `XEMU_ISO`, say). Variable names only; not the system's (`PATH`, `HOME`, ...) nor `XBR_*`/`XBOXRECOMP_*`. |
| `dir_env` | `<APP>_DATA_DIR` | The variable that moves the player's data. |
| `windows`, `steamos`, `macos` | `%LOCALAPPDATA%\<app>`, `~/Games/<app>`, `~/Library/Application Support/<app>` | The data folder on each target, as the bundle's README names it. The linux bundle keeps its data in the unpacked folder, or the folder `<SLUG>_ROOT` names. |

`import` writes `.xbr-dump.json` into `game_files` (where the dump came
from, its size and its XBE's sha256): it is never bundled, and like
`game_files_exclude` it does not count when a source is compared with the
folder. While it runs, `import` uses two folders beside `game_files`,
`<game_files>.partial` and `<game_files>.old`; a game's `.gitignore` (the
one `xbr new` writes has them) and the bench sync leave them out, as they
do `game_files`.

## [input]

| Key | Default | Meaning |
|---|---|---|
| `script_env` | `"RECOMP_INPUT_SCRIPT"` | The variable that holds a golden scenario's input script. |
| `presets` | `[]` | The `@name` presets the game compiles in. `bench golden` refuses a scenario that names any other. |
| `play_unset` | `[]` | The game's own input pins (a golden env's pad or keyboard off) that `golden play` drops, so a person can play. |

## [golden]

| Key | Default | Meaning |
|---|---|---|
| `json` | `""` | The golden scenarios. Empty means no golden, pacing or `golden` command. Its `env` pins `RECOMP_MENU=0`, `RECOMP_OVERLAY_STATS=0` and `RECOMP_CONFIG=none` (the menu, the stats strip and the player's config off, so every frame is stock), and no scenario's `env` may set them: `golden` refuses the file otherwise. |
| `frames` | `<json dir>/frames` | The reference frames, which are game output: keep them out of git. |
| `audio` | `""` | The audio thresholds. |
| `enhance_stock` | `{}` | The game's own enhancement keys and their stock values, e.g. `{ "fps.mode" = "lock30", "fx.glow" = "on" }`. The golden check fails a run whose `[ENHANCE]` line shows another value for one of them (`--allow-enhance KEY=VALUE` lets an evaluation run through), as it does for the toolkit's own keys (`render.scale`, `render.aniso`, `display.aspect`, `display.overscan`, `present.pacing`, `textures.pack`, `textures.edits`, `textures.font`, `textures.text`, `textures.world`, `menu.enabled`, `overlay.stats`: `manifest.TOOLKIT_ENHANCE_KEYS`), which it knows already and which may not be repeated here. Values that both read as numbers compare as numbers (`1` is `1.0`). |

## [package]

This table is optional. Without it, `package` says so.

| Key | Default | Meaning |
|---|---|---|
| `app` | required | The file, app and folder name (`BLiNX2`). |
| `product` | `<slug>-recomp` | `manifest.json`'s `product`. |
| `targets` | `["windows", "steamos"]` | The bundles: `windows`, `steamos`, `macos`, `linux`. `macos` and `linux` need `build.targets` to include them. The command with no arguments packages this host's own bundle when it is listed, else the first listed one this host can make. |
| `brew` | `[]` | The Homebrew formulae the macos target links. `doctor` checks them. |
| `dylib_companions` | `[]` | `NAME=brew:FORMULA`: libraries loaded with dlopen, bundled too. |
| `content` | `"packaging"` | The game's own packaging content: `launch.env.default.<windows\|macos\|linux>`, `config.default.toml` (the option defaults the game reads beside its executable; a game that still has `enhance.toml.default` is refused until it renames it; `[present] pacing = "sleep"` there, in a game with `[pipeline] spin_waits`, adds the frame pacing paragraph to README.txt and the note to `package`'s output; not staged, nor needed, when the toolkit at the pin has no enhancements layer, see "Capability blocks" below), `<target>/README.part` for windows and macos, and optionally `README.intro`. |
| `templates` | `""` | The game's own packaging templates: the macos ones (required for `macos`), and any copy of a CLI template that must differ, at the same path (`README.txt.in`, `windows/launcher.c`, `steamos/launch.sh`, ...), which then wins. |
| `icon` | `"xbe"` | The XBE's title image, or the generic icon. |
| `stamp_env` | `""` | A launch.env key: `package` ends the staged `launch.env.default` with `<key>=<sha256> <verdict>[ <sections>]`, the XBE the build was made from, for the game to print at boot. `""`: no line. |

### The CLI's templates

The installers, launchers and README frame are the CLI's own, for every
game, in [src/xboxrecomp_cli/package/templates](../src/xboxrecomp_cli/package/templates).
`package` fills their `@KEY@` placeholders from game.toml. A game overrides
one only if it must: its own copy at the same path under
`package.templates` wins (`README.part` and `README.intro` may also sit
under `package.content`).

- **README** (`README.txt.in`): the title line, the data folders and the
  saves section. Its first paragraphs, the PRIVATE notice and what built
  the bundle, come from `README.intro`: the CLI's names the game
  (`game.name`) and `package.product`; a game with its own wording puts
  `README.intro` in `package.content` (the same placeholders work there).
  The frame pacing paragraph (`@OPTION_NOTES@`) follows the options
  paragraph when `config.default.toml` sets `[present] pacing = "sleep"`
  and the game sets `[pipeline] spin_waits`: without spin waits the
  game's busy loops hold a core either way, so "sleep" saves nothing.
  The target's install section `<target>/README.part` follows.
- **windows** (`launcher.c`, `installer.nsi.in`, `app.rc.in`): the
  launcher `<app>.exe`, with the icon compiled in, sets the game's
  environment (`RECOMP_HDD_DIR`, `RECOMP_GAME_FILES`, `RECOMP_CONFIG`,
  `RECOMP_STDIO_LOG`) below `data.windows` (or the folder that the
  `data.dir_env` variable names, when set)
  and starts `build.exe`. `data.windows` must be a folder below
  `%LOCALAPPDATA%`. The per-user NSIS installer puts the program in
  `%LOCALAPPDATA%\Programs\<app>`; the Start Menu shortcut is `game.name`
  without the characters a file name cannot hold (`:` becomes ` -`).
- **steamos** (`install.sh`, `install_lib.py`, `launch.sh` and the
  install section `README.part`, whose Controls section points to
  `[input.bindings]` only when `config.default.toml` has that table):
  filled with the name, `package.app` and `product`, `build.exe`,
  `pipeline.game_name`, `data.steamos` (the install root), `<SLUG>_ROOT` (the variable that moves it), and the umu-launcher
  pin from `pins.py`. They run on a Steam Deck with stock SteamOS (the
  installer offers to download the pinned umu-launcher when umu-run is
  missing) and on a distribution that ships umu-run. The bundle also gets
  the CLI's `running_game.py` with `build.exe` baked in, for
  `install.sh status`.
- **linux** (`launch.sh`, `install.sh`, `README.part`, `LICENSES/`): a
  folder that runs where it is unpacked, and its tar
  `<app>-<version>-linux.tar`; an update against an install (the folder
  `<SLUG>_ROOT` names, default the steamos root with `-linux`) or a bundle
  record is a patch tar, as on steamos (`--patch-from`, `--full`). It holds `build.exe` (RUNPATH
  `$ORIGIN/lib`), `lib/` with DXVK-native, vkd3d-shader and the sniper
  libraries a SteamOS host lacks (SDL3, libepoxy, OpenSSL 1.1), taken from
  where the build linked them, and `launch.sh`, which sets the same
  environment as the steamos one below the folder (or `<SLUG>_ROOT`) and
  `DXVK_WSI_DRIVER=SDL3`, and puts `lib/` first in `LD_LIBRARY_PATH`
  (Steam sets one, and it outranks a RUNPATH). Staging reads every ELF in
  the folder (`package/elfcheck.py`, no readelf needed): a dependency that
  is neither a host library nor in `package/linux.py`'s `BUNDLED`, a
  library with no licence or credits entry, a RUNPATH entry not under
  `$ORIGIN`, a truncated ELF, or a GPL-only licence stops the package, as
  does a vkd3d-shader build with no valid `SOURCE` file.
  `LICENSES/BUNDLED-LIBRARIES.md` names each library's version, licence
  and exact source.
- **macos**: still the game's own, in `<package.templates>/macos/`.

### Capability blocks

A game may pin upstream xboxrecomp, which has no enhancements layer
(`src/enhance/`) and so reads neither `config.default.toml` nor
`config.toml`. `package` asks the toolkit it builds on: a developer's own
checkout (no pin mark, or `XBOXRECOMP_DIR`) from its working tree, a
clone setup made at game.toml's pin as the wizard does (`reads_config`).
Without the layer it stages no
`config.default.toml`, refuses `--hud-pack` and `--seed-config` before
building, and drops the text that describes those files.

That text sits in capability blocks, which work in `README.txt.in`,
`README.intro` and every `README.part`, the CLI's and a game's own. A
block opens with a line that holds only `@if enhance@` (kept when the
toolkit has the layer) or `@if !enhance@` (kept when it has none), and
closes with a line that holds only `@endif@` (spaces around a marker
are allowed):

```
@if enhance@
Options: copy a line from config.default.toml to config/config.toml.
@endif@
@if !enhance@
This build has no options file.
@endif@
```

The marker lines never reach the README, and text outside a block is
kept as it is, so a game pinned to the fork gets the same README as
before. Blocks do not nest; an unclosed block, a stray `@endif@` or an
unknown capability stops `package` with the file's name. `enhance` is the
one capability so far.

## [wizard]

This table is optional, and needs `[package]`. With it, `wizard build` makes
the player's build wizard for a release tag ([wizard.md](wizard.md)). Its
values are read at the tag, so a change reaches players with the next
release.

| Key | Default | Meaning |
|---|---|---|
| `repo` | required unless `private` | The game's public repository, `https://`: the wizard clones it at the release tag and asks its releases for a newer one. |
| `private` | `false` | `true` for a game with no public repository yet. `repo` may then be left out; `wizard config` names no repo, the wizard skips its update check and builds a checkout the developer names ([wizard.md](wizard.md#for-developers)), and `wizard build` refuses the game, so no wizard of it is published. With `private = false` a missing `repo` is an error, so a public game cannot lose it by accident. |
| `icon` | `""` | Optional; a PNG (512x512 or larger) or an SVG in the game's tree: the wizard's icon on every platform. The wizard's own gamepad icon otherwise. |
| `targets` | `package.targets` | The targets the wizard offers, each one of `package.targets`. |

`[[wizard.fetch]]`: archives the build needs beyond the clone (none for a
game whose `setup` fetches everything), each fetched by sha256 into the
clone before `package` runs.

| Key | Default | Meaning |
|---|---|---|
| `name` | required | A name for the progress lines, unique. |
| `url` | required | `https://` only. |
| `sha256` | required | The archive's. |
| `dest` | required | A path inside the clone, `/`-separated, every segment named (no empty, `.` or `..`). |
| `unpack` | `true` | Unpack the `.zip`, `.tar.gz` or `.tar` into the folder `dest`; `false` saves the download itself as the file `dest`. |
| `hosts` | all three | The player hosts that need it: `windows`, `macos`, `linux`. |

`[[wizard.option]]`: the options screen, one control each.

| Key | Default | Meaning |
|---|---|---|
| `key` | required | `[a-z][a-z0-9_]*`, unique. |
| `label` | required | What the player reads: short and plain. |
| `hint` | `""` | One line under the control, for a caveat that always holds. |
| `font_hint` | `""` | Words after the hint shown only while the game's font (`[enhance.hud] font`) is not installed on the player's computer, or the wizard cannot tell (`wizard font`); with it set, `hint_link` follows the same rule. Needs `[enhance.hud] font`. |
| `hint_link` | none | A link after the hint, `{ text = "...", url = "https://..." }`: both keys, words to show and an https address with no spaces or control characters (where to get that font). The page opens it in the browser. |
| `kind` | required | `bool` (a checkbox), `choice` (one of `values`: radio buttons up to three, a drop-down above) or `range` (a whole number from `min` to `max`: a slider). |
| `values` | `[]` | `choice`: two or more strings. |
| `default` | required | `bool`: `true` or `false`; `choice`: one of `values`; `range`: a whole number on a step. |
| `min`, `max` | none | `range` only, both required: whole numbers, `min` below `max`, at most 10000 apart. |
| `step` | `1` | `range` only: 1 or more, dividing `max - min`. |
| `labels` | none | `range` only: a table from a value (as a string) to what it means, shown beside the slider at that value: `labels = { "1" = "640×480, as on the Xbox", "6" = "about 4K" }`. Every key is a value of the range, written plainly (`"1"`, not `"01"`). |
| `config` | `""` | A dotted key of `<package.content>/config.default.toml` (`render.scale`): the choice goes in the seed config.toml (`package --seed-config`). The default must equal that file's value; a choice's values must read as its type, and a range's key must be a whole number there. |
| `flag` | `""` | An option of `package`. `kind = "bool"`: a switch (`--hud-pack`), passed when the box is ticked. `kind = "choice"`: an option taking a value (`--texture-preset`), passed as `flag VALUE`; the value `off` passes nothing. Not for `range`. |

Each option has exactly one of `config` and `flag`. `wizard config` checks
the icon, the config keys and the flags against the tag's tree; a
`--texture-preset` choice's values (other than `off`) must be presets the
tag's `game.toml` has (`hud` needs `[enhance.hud]`), as
`enhance textures build` would refuse them. CLI v0.21.0 and earlier
refuse `flag` on a choice.

`[[wizard.credit]]`: the game's own open-source credits
([wizard.md](wizard.md#credits)). Entries with `own = true` (the game's
repository) come first, before the CLI's own repos; the others (anything
only the game uses, such as a font) lead the third-party projects. No
two entries share a url.

| Key | Default | Meaning |
|---|---|---|
| `name` | required | The project's name, the link's words. |
| `role` | required | What it does for this game, in a few plain words. |
| `license` | required | An SPDX licence expression (`MIT`, `OFL-1.1`, `MIT OR Apache-2.0`). |
| `url` | required | Its page, `https://` with no spaces or control characters: the GitHub page when there is one. |
| `own` | `false` | `true` for the game's own repository: listed with my repos, first. |

## [wizard.launcher]

This table is optional. The keys add to the `recomplauncher.json` that
[RecompLauncher](https://recomplauncher.com) reads from the top of a
wizard archive (`wizard launcher` prints it, and `wizard launcher --check
FILE` checks any file). Every key has a default, so a game without the table
gets a complete file. The file asks the player for their disc, an Xbox disc
image (`.iso`, `.xiso`) or its extracted folder, and checks it for
`default.xbe`. The wizard is the one program it names: `prepare` runs its
headless `--prepare`, which builds the game from the disc into the
launcher's folder, and `start` runs `--play`
([wizard.md](wizard.md#recomplauncher)). The build keeps under
`{data}/cache`, which RecompLauncher's backups and cloud saves leave out.

`wizard build` does not put the file in any archive yet (the CLI's
`launcher.WIZARD_HEADLESS` is off): that waits for the disc check and a
release-candidate run under RecompLauncher's developer tools. Then it
goes at the top of the macOS and Windows archives only. The Linux
archive leaves it out: the Linux wizard builds the Steam Deck's Proton
target, which `--play` does not start yet.

| Key | Default | Meaning |
|---|---|---|
| `label` | `"Your <name> disc: an Xbox disc image (.iso) or its extracted folder"` | What the setup screen asks for. |
| `help` | `""` | A line under the label. |
| `dumps` | `[]` | `[[wizard.launcher.dumps]]`: `name` (required, "Matches the verified <name> disc"), `size` (bytes), `crc32` (required, 8 hex digits). Taken from Redump; never made up. A disc that matches gets the verified badge, and one that doesn't still works. |

Without dumps, doctor's layout block notes it for a public wizard.


## [public]

This table is optional. With it, the game has a public repository, and
`public init`, `public export` and `public audit` publish to it
([layout.md](layout.md#publishing)); doctor then also requires
`checks.yml` and `openspec/`. The table is published with the tree, so
nothing private goes in it: the patterns and rewrite rules live in
`$XBR_PUBLIC_DIR` ([layout.md](layout.md#private-inputs)).

| Key | Default | Meaning |
|---|---|---|
| `url` | required | The public repository, the ssh form `git@github.com:<owner>/<repo>.git`. `[wizard] repo` must name the same repo. |
| `remote` | `"public"` | The remote `public init` keeps for it. |
| `branch` | `"main"` | The public branch. |
| `mode` | `"export"` | `export`: one fresh commit per round, built from the private tree; `history`: the private branch itself is pushed, so every commit must be clean and carry `author`. |
| `author` | required | `"Name <email>"`: the export's author, committer and tagger, and the one identity the audit accepts. |
| `exclude` | `[]` | Globs on tracked paths never exported, beyond the private set (which they cannot shrink). |
| `allow` | `[]` | Globs for images and binaries allowed besides `docs/images/*.png`. |
| `upstream` | `""` | A fork's upstream ref (`origin/main`): its commits are public already, so the audit skips them, and the export adds the newest one REF contains as a second parent. |
| `upstream_files` | `[]` | Globs allowed while each file equals the upstream's blob (a fork's screenshots). |
| `message` | `""` | The export commit's message; empty is `<name> static recompilation: <YYYY-MM-DD> round`. |

## [public.recomp]

This table is optional. With it, the public tree carries a `.recomp.json`
at its root: what the project says about itself in the
[recomp.fyi](https://recomp.fyi/spec) format, read by sites that list
recompilation projects. `public export` writes the file from these keys,
so no game keeps a copy by hand (in history mode, `public recomp --write`
writes it and the layout block wants it current). The manifest does not
load unless the file it makes passes the v1 schema
([schema](https://recomp.fyi/schema/v1.json)); `public recomp` prints it and
`public recomp --check FILE` checks any file.

Every key is a field of the file. An empty key is left out, which the
spec reads as "not said". Put only what the repository can vouch for: an
external ID (`wikidata`) or a disc's `sha1` nobody checked against a
primary source stays empty.

| Key | Default | Meaning |
|---|---|---|
| `game` | `[game] name` | The game's title as it shipped. |
| `wikidata` | `""` | The game's Wikidata item, `Q` and digits. |
| `system` | `["Xbox"]` | The original binary's platform; one entry is written as a string. |
| `type` | `["recomp"]` | `recomp`, `port` or `decomp`; one entry is written as a string. |
| `original` | `[]` | `[[public.recomp.original]]` tables (`region`, `revision`, `serial`, `sha1`): the release a player must own. One is written as an object. |
| `project` | the `[public] url` repo's name | The project's own name. |
| `status` | `""` | `exploring`, `in-progress`, `playable`, `released`, `complete`, `paused` or `unknown`. |
| `targets` | `[package] targets` | Where the build runs, in the spec's spellings: `windows` is `Windows`, `steamos` `Steam Deck`, `linux` `Linux`, `macos` `macOS`. `[]` writes none. |
| `toolchain` | `["xboxrecomp"]` | The recompiler the project is built on; one entry is written as a string. |
| `approach` | `""` | The method in one line. |
| `started` | `""` | `YYYY-MM-DD`, when the work began, for a repo whose history starts later. |
| `maintainers` | `[]` | `[[public.recomp.maintainers]]`: `name`, optional `link` (`https://`). |
| `links` | `[]` | `[[public.recomp.links]]`: `url` (`https://`), optional `label`. Never a game file or where to get one. |
| `mirrors` | `[]` | Up to four `https://` copies of the repo on other hosts. |
| `launchers` | `[]` | Up to four `[[public.recomp.launchers]]`: `path`, `in` (`repo` or `release`), `format`. |
| `moved`, `previously` | `""` | `https://` addresses for a project that moved. |
| `help` | `[]` | Short phrases, one per thing the project would welcome a hand with. |
| `tags` | `[]` | Free tags. |
| `notes` | `""` | What works, what is next. |

Without the table, doctor's layout block notes it for a game with
`[public]`.

## [public.decompbuddy]

This table is optional. Every export writes a `.decompbuddy.json` at the
public tree's root, the listing [DecompBuddy](https://decompbuddy.com)
reads, from these keys and their defaults (in history mode `public
decompbuddy --write` writes it, and once the table exists the layout block
wants it current).
`public decompbuddy` prints it, and `public decompbuddy --check FILE`
checks any file. DecompBuddy ignores a file that breaks any rule, so the
manifest does not load unless the file passes. Every text is plain: no `<`
or `>`, no markdown links or headings. `discord` and `video` are
`https://`. Lengths count UTF-16 units, as the site does.

| Key | Default | Meaning |
|---|---|---|
| `title` | `[game] name` | 80 characters at most. |
| `description` | "A native port of <name> (original Xbox) for <`[wizard] targets`>, made by static recompilation." | 600 characters at most. |
| `art` | `""` (left out) | An image's path in the repo (`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`); the export refuses one that is not in the tree. |
| `install_notes` | the wizard builds the game from the player's own disc, and no game files are included | 1500 characters at most. |
| `discord` | `""` (left out) | `https://discord.gg/<code>` or `https://discord.com/invite/<code>`. |
| `video` | `""` (left out) | A YouTube link. |

Without the table, doctor's layout block notes it for a game with
`[public]`.

## [layout]

This table is optional: where the repo differs from the standard layout
([layout.md](layout.md)).

| Key | Default | Meaning |
|---|---|---|
| `main` | `"src/main.c"` | The main C source. |
| `extra` | `[]` | Top-level tracked names beyond the standard ones (a fork's upstream files, such as `regen.sh` or `tools`); doctor notes any other. |

## [extract]

This table is optional. Without it, `extract` says the game names no stages to extract. The project it makes is the owner's own (made from their game files, never distributed): keep `out` gitignored.

The stages are Ninja chunk-model trees (`NJS_OBJECT`) in the XBE's sections. The keys below are what tells one game's dialect of the format from another's; the CLI holds no game's values.

| Key | Default | Meaning |
|---|---|---|
| `out` | `"dist/extract"` | The Godot project's folder, relative to the game root (`--out` overrides). |
| `vertex_header` | `8` | Bytes from a vertex chunk's start to its first vertex: 8 or more, a multiple of 4. |
| `packed_normals` | `false` | The float-normal vertex types (41-47) carry one packed normal (11/11/10 bits) instead of three floats, so their stride is 8 bytes shorter. |
| `angles` | `"bams"` | How a node's rotation is stored: `"bams"` (three ints, 0x10000 a full turn) or `"radians"` (three floats). |
| `up` | `"y"` | The world's up axis: `"y"`, or `"-y"` for a world whose floors face -Y in the data, which turns each stage half a turn about X. A Y flip in the game's view matrix is not a Y-down world: check the floors' normals in the data, not the draws. |
| `textured_colour` | `"diffuse"` | The colour of a textured strip: `"diffuse"`, the material's diffuse times the texture (stock Ninja), or `"white"`, the texture alone, for an engine whose drawer gives a strip with UVs or an environment map its own constant colour (white, alpha included) and keeps the diffuse for the rest. Such a drawer may only know kinds 64 and 65; other kinds are coloured like the one of the two that matches their UVs, and `"white"` counts them under approximations in the report. |
| `texname_size` | `32` | Bytes per texture name in a texlist. |
| `collision_skip` | `[]` | Collision surface classes (`0xRRGGBB` diffuse colours) the game never tests, such as trigger volumes: `extract --collision` draws them in the debug mesh and gives them no shape. |
| `collision_class` | `[]` | Names for the collision surface classes: `[[extract.collision_class]]` rows, below. |
| `placement_world` | `"y"` | The game world the placements live in, against the stage trees' data: `"y"`, the same axes, or `"-y"`, the data turned half a turn about X (a game that pushes that turn before it draws its stage trees). Check it on the floors: an item's record should sit on a collision floor. With `"-y"` each placement is drawn as the game draws it: the position, then the half turn, then the record's rotation (`T · Rx(π) · R`), so the turn does not mirror the record's Y and Z angles. Only `extract --placements` reads it. |
| `textures` | required | Where a texlist name's DDS file is: a path under `data.game_files` with `{name}` (`"media/{name}.dds"`, matched case-insensitively), or `"ipk:<archive>:<entry>"` for an entry of an IPK1 pair (`"ipk:media:dds/{name}.dds"`). |

Each `[[extract.stage]]` is one stage:

| Key | Default | Meaning |
|---|---|---|
| `name` | required | The scene's name: letters, digits, `_` and `-`, unique. `--stage` picks by it. |
| `section` | `""` | The XBE section the stage lives in; shown by `--list`. |
| `root` | required | The root object's VA, or a list of VAs whose trees make up the stage. `extract --scan SECTION` lists candidates. |
| `texlist` | `0` | The stage texlist's VA, or a list with one VA per `root` when each tree draws with its own (0: no textures; strips keep their colours). |
| `transform` | none | A list with one table per `root`, each with an optional `scale` (three finite, non-zero numbers) and `translation` (three finite numbers), for a tree the game draws again under a matrix of its own, such as a sky mirrored in Y (`{scale = [1, -1, 1]}`). The scale is applied first, then the translation, both in the game's space, before the turn to Y up. `{}` leaves that tree as it is. A root may be listed twice, once per draw. A negative scale mirrors the tree. glTF keeps the vertex order and reads a negative determinant as clockwise front faces, and Godot follows that by inverting face culling for the instance, as the game flips its cull mode for the mirrored draw. A root may not be listed again with the same texlist and transform (`{}` and `scale = [1, 1, 1]` are the same), since that writes the same geometry twice. A mirrored tree the game draws into a render target may add `backdrop`, the target's clear colour (a linear RGB colour, as glTF's `baseColorFactor` takes it, three numbers from 0 to 1; it needs a `scale` that mirrors exactly one axis): the stage gets an unlit box of that colour around the tree's mirrored bounds, open on the mirror plane's side, so a floor that shows the reflection through shows the clear colour where the mirrored room has no surface (its open top) rather than whatever lies below. The report counts each box under approximations. |
| `texture_alpha` | none | A table of texlist texture names (any case) to an opacity from 0 to 1: strips with that texture blend at that opacity. For a surface the game covers with a blend pass of its own that a static scene cannot draw, such as a floor under a planar reflection rendered to a texture: list the reflected tree again with a mirroring `transform` and let the floor show it through (`texture_alpha = {floor01 = 0.4}`). The report counts these materials under approximations. An opacity of 1 changes nothing and leaves the strips' alpha mode as it is. A name that no strip of the stage draws with is listed in `report.json` under `texture_alpha_unmatched` and printed as a warning. |
| `collision` | none | The stage's collision trees: a VA or a list of VAs of Ninja object trees the game never draws, whose strips it bakes into world triangles and tests the player against; each strip's material diffuse is its surface class, and every strip with a diffuse is baked, textured or not. Only `extract --collision` reads them: it applies every node's transform whatever its eval flags (a collision root is usually hidden), always rotating X, then Y, then Z (the bake ignores the ZXY order) and writes `stages/<name>/<name>_col.gltf`, one node per class named `col_0x<rrggbb>-col`, or `col_<name>_0x<rrggbb>-col` when a `[[extract.collision_class]]` row names the class (Godot's importer makes each a `StaticBody3D` with a concave shape and keeps the mesh), a see-through debug mesh in the class's colour, each face shaded by its direction against one fixed light (baked into `COLOR_0`, still unlit), a child `<label>_edges` with darker lines along the creases (faces meeting at more than 20°) and open edges, a child `<label>_flat` with the same faces coloured by how far each is off exactly flat or exactly vertical after the turn to Y up (grey under 0.1°, yellow from 0.1°, orange from 2°, red from 10°), and `collision.json` with the triangle count, the edge line count, the faces per flatness band (`flat`, `near`, `tilted`, `slope`) and the name per class. In the scene `C` hides the faces and `E` the lines, each without the other, so `C` alone leaves a lines-only view; `F` shows the flatness colours in place of the class colours and `O` makes the faces opaque, both off by default. The scene keeps the collision instance's children editable, so the Scene dock lists the class nodes and each one's eye hides that class alone. Those choices are saved in the stage's `<name>.tscn`, which the next `extract` rewrites, so they are lost when the extract is rerun. A skipped class's node has no `-col`; the `0x` before the colour keeps every node name from reading as an import hint, since Godot strips trailing digits and `_` before it looks for one. |
| `placements` | none | The stage's index (0 or more) into the `[[extract.placement_set]]` tables (the number the game indexes them by, not its position in this list). Only `extract --placements` reads it. |
| `placement_layers` | none | Per set, the layer offsets this stage reads in place of the set's `layers`, for a game whose stages load different entries: `{gimmick = [0], enemy = [-2], emitter = []}`. A set it does not name keeps its own `layers`. An offset may be negative while `placements` plus it stays 0 or more, each offset appears once, and `[]` loads nothing of that set. Needs `placements`. `placements.json` (`layers`) and `--list` show the layers each set used. |

Each `[[extract.collision_class]]` names collision surface classes for `extract --collision`. The rows are tried in order and the first whose `value` equals the class under its `mask` wins; a class no row matches keeps its colour name. Shapes do not change: `collision_skip` still decides which classes get one.

```toml
[[extract.collision_class]]
value = 0xBFBFBF
name = "solid"
```

| Key | Default | Meaning |
|---|---|---|
| `value` | required | The class to match, `0xRRGGBB`, with no bits outside `mask`. |
| `mask` | `0xFFFFFF` | The class bits compared: a narrower mask names a family (`value = 0x7F0000, mask = 0xFF0000` names every class whose red byte is 0x7F). A row that an earlier row covers (a mask no wider than its own and a value that agrees on it, or anything after `mask = 0`) is an error: it could never match. |
| `name` | required | Lower-case letters, digits and `_`, neither a Godot import hint nor ending in one after `_` (`col`, `colonly`, `convcol`, `convcolonly`, `rigid`, `noimp`, `navmesh`, `vehicle`, `wheel`, `occ`, `occonly`, `loop`, `cycle`, `vcol`). The node is `col_<name>_0x<rrggbb>`: the colour stays, so classes that share a name, or that one masked row matches, still get a node each. |
| `colour` | the class | The debug mesh's colour, `0xRRGGBB`, when the class colour is hard to tell apart. |

Each `[[extract.placement_set]]` is one set of what a stage spawns at load (enemies, items, props), read by `extract --placements`. The CLI reads one record shape: a class dword whose byte 0 is the class, byte 1 the variant and byte 3 flags (non-zero flags select a model's `table_flagged`), a position of three f32 and a rotation of three f32 radians, X applied first. A game whose records differ needs that shape made configurable first.

| Key | Default | Meaning |
|---|---|---|
| `name` | required | The set's name: letters, digits, `_` and `-`, unique, and not ending in a Godot import hint (`-col`, `_rigid`, `-noimp`, `-navmesh`, `-vcol`, `-loop`, `-occ` and the like), which would turn its top node into a body or drop it. Its nodes are named `<name>_l<layer>_<index>_cls<class and variant, hex>`. |
| `table` | required | The VA of a table of u32 pointers indexed by the stage's `placements` index. Each non-zero entry points to a u32 record count and a u32 pointer to the records. |
| `stride` | required | Bytes per record. |
| `layers` | `[0]` | Offsets added to the stage's index, each once: the entries the game loads for one stage (an area's own list beside the stage's). |
| `class_at` | `0` | The class dword's offset. |
| `pos_at` | required | The position's offset: three floats. |
| `rot_at` | required | The rotation's offset: three floats in radians, X applied first, folded into one turn. |
| `size` | `4.0` | Half the edge of the marker box drawn where a record has no model drawn. |
| `colour` | by set order | The marker box's colour, `0xRRGGBB`. |
| `cap` | none | The most records of the set one stage may hold once a placement delta's adds and removes are counted (the game's object list or pool). The editor plugin shows it and `extract delta-check` refuses a delta past it; none, no limit is checked. |
| `cap_pool` | none | A name sets share when one pool holds them all (items and collectibles spawned into one item pool): their records count together against the smallest `cap` of the pool. Needs `cap`. |

Each `[[extract.placement_model]]` names the model one class of a set is drawn with: either a variant table (`table`, `stride` and the two offsets) or a fixed `object` and `texlist`. A weighted (skinned) model, one with `*_NF` vertex chunks or cached polygon lists, is not drawn: the record gets its set's marker and `skinned` in its extras.

| Key | Default | Meaning |
|---|---|---|
| `set` | required | The `[[extract.placement_set]]` set the class belongs to. |
| `class` | required | The class byte, 0 to 0xFF. |
| `table` | none | The VA of the variant table: the record for variant `v` is at `table + v * stride`. |
| `table_flagged` | none | The variant table for records whose flags byte is set (default `table`). Only with `table`. |
| `variants` | none | The variant table's record count: a record whose variant is past it gets a marker and `variant_out_of_range` in its extras. Only with `table`. |
| `stride` | `0` | Bytes per variant record; required with `table`. |
| `object_at`, `texlist_at` | `0`, `4` | Offsets of the `NJS_OBJECT` and texlist pointers in a variant record, inside `stride`. |
| `object`, `texlist` | none | A fixed `NJS_OBJECT` VA and texlist VA (0: none) instead of a table. |

VAs (`table`, `table_flagged`, `object`, `texlist`) are 0 or more.

`extract --placements` writes `stages/<name>/<name>_placements.gltf`: one top node per set, carrying the turn from `placement_world` and `up`, then one node per record with its position and rotation and its model or a marker box under it, and glTF `extras` with the set, layer, index, class, variant, flags, the raw rotation and the model's VAs. `placements.json` holds the same per record plus the record's bytes, the counts per set and the classes no `[[extract.placement_model]]` names. The scene instances the glTF as a `placements` node. A drawn model's nodes are named `obj_<va>` after their `NJS_OBJECT`, unique only under one parent: two placements of one model repeat the names, so address a model's nodes through its placement's node. A record whose position or rotation is not finite is `unreadable`: it keeps its bytes in `placements.json` (with `null` for those numbers), no transform and a marker. A table entry or record list that cannot be read is listed under its set's `errors` in `placements.json` and printed as a warning; the other sets and layers are still written.

## [system]

The title's console settings that the player may change.

| Key | Default | Meaning |
|---|---|---|
| `languages` | `[]` | The languages the game's disc carries, as dashboard codes in the game's order: `en` `ja` `de` `fr` `es` `it` `ko` `zh` `pt` (XC_LANGUAGE 1 to 9). `build` passes them to the toolkit (`-DXBOXRECOMP_LANGUAGES=en,ja,...`, compared with the cache on every build, so a new list reconfigures). The menu's Game page then offers these as `system.language`, and the runtime refuses any other code (English). Empty: no Language item, and `system.language` takes any of the nine. |

## [hud]

This table is optional: the game's HUD table for the toolkit's HUD layer,
and what `hud-map` needs to make and check it
([commands.md](commands.md#mygame-hud-map-captureproposereviewemitcheck)).
Without it, `hud-map` reads `config/hud.toml` and `capture` and `check`
need a `mod`.

| Key | Default | Meaning |
|---|---|---|
| `table` | `"config/hud.toml"` | The HUD table, relative to the game's root: what `emit` writes and checks, and what the capture loads (`hud_capture_table`; a copy with `sig:` draws resolved when it has any). |
| `scenarios` | `[]` | What `check` runs without a scenario argument: `golden.json` scenarios, or `@preset` input presets. |
| `mod` | `""` | The id of the game's HUD mod: the `mods.<id>` key in the player's config, which runs the mod's init (not a `hud.enabled` setting). `capture --level 1` runs with it on; `check` runs it on and off. Each run gets its own config file, so the player's never changes. |

## [saves]

This table is optional: what `saves import` needs to know of the game's
saves ([commands.md](commands.md#mygame-saves-listimport)). Without it the
game's `[xbe] title_id` is its title, saves go in as they are with a
warning, and TDATA is optional.

| Key | Default | Meaning |
|---|---|---|
| `title_ids` | `[xbe.title_id]` | The title IDs whose saves are this game's; any other is another game's, listed and left out. |
| `signing` | unset | `"resign"`: the files `[[saves.signed]]` names are re-signed under the runtime's zero key on import (a console's or emulator's save then loads; one this build wrote comes back byte for byte). `"none"`: the saves are not signed. Unset: not known; imported as they are, with a warning. |
| `tdata` | `"optional"` | The title's own data (`TDATA/<tid>`): `"ignore"` never imports it, `"optional"` only with `--with-tdata`, `"required"` always (the game keeps state there its saves need). |

### [[saves.signed]]

One signed block of a save file. Every key is required.

| Key | Meaning |
|---|---|
| `glob` | The file, as a pattern below `UDATA/<tid>/` (any case; `*/blinx2data.bin`). No `..`, `/` separators. |
| `size` | The file's size in bytes. A matching file of another size makes its save not importable. |
| `data` | `[start, end]`: the byte range the digest covers. |
| `digest` | Where the 20-byte HMAC-SHA1 goes. |
| `key` | `"roamable"`: the title's roamable signature (`XCalculateSignature`), which this runtime computes under its zero key. |

Several entries may share a glob (a file with more than one signed block):
they must share `size`, and no digest may sit inside any entry's data range
or overlap another digest.

```toml
[saves]
signing = "resign"
tdata = "ignore"

[[saves.signed]]
glob = "*/blinx2data.bin"
size = 81920
data = [0, 33972]
digest = 33972
key = "roamable"
```

## [enhance.textures]

This table is optional. Without it, `enhance textures` takes what it can from `[enhance.hud]`, and reads a dump with no other source.

| Key | Default | Meaning |
|---|---|---|
| `sources` | from `[enhance.hud]`, plus `"dump"`; else `["dump"]` | Where textures come from: `"afs"` (CRI AFS archives, through `codec` and `split`), `"archive"` (IPK1 pairs), `"hook"` (`[enhance.hud]`'s protocol), `"loose"` (files under `data.game_files`), `"paired"` (files holding P8 textures with their palettes), `"dump"` (a run's `RECOMP_DEBUG=tex_dump` directory). With no archive or hook, entries stay unnamed unless a loose file names them. |
| `archives` | `[enhance.hud]`'s and its languages' | The archives to read, as in `[enhance.hud]`. |
| `loose` | `[]` | fnmatch patterns of loose files, `/` separators. |
| `paired` | `[]` | fnmatch patterns of the files `"paired"` reads, whatever their extension: each P8 texture's resource header and its palettes make an exact entry per palette and a recolour entry for the plane ([texture-pack.md](texture-pack.md#palettized-textures)). |
| `afs` | `[]` | fnmatch patterns, `/` separators, of the CRI AFS archives under `data.game_files` that `"afs"` reads (required with it). An entry is named `<archive path>/<name>` from the archive's name table, else `#<index>` ([texture-pack.md](texture-pack.md#packed-archives)). |
| `codec` | `""` | The codec an `"afs"` entry goes through before it is read: `"lz16w"` (an LZ over 16-bit words), or none. An entry it cannot decode is read as stored. |
| `split` | `""` | How a decoded (or stored) entry splits into subfiles, `<entry>/<slot>`: `"offsets"` (a u32 offset table at its start), or none. |
| `tim2_alpha` | `"ps2"` | How a TIM2 picture's 32-bit CLUT alpha reads: `"ps2"` (0x80 is opaque, so it doubles) or `"as-is"` (a port that stores 0..255). |
| `tim2_clut16` | `"5551"` | How a TIM2 16-bit CLUT widens: `"5551"` (each field `(v << 3) \| (v >> 2)`, alpha 255 when its bit is set and 0 when clear), or `"none"` when the port widens them otherwise: such a picture gets its recolour entry only. |
| `hook` | `[enhance.hud]`'s | The hook script; required with `"hook"`. |
| `exclude` | `[]` | Patterns of entries left out of every pack. |
| `classes` | `{}` | Per class (`ui`, `text`, `font`, `world`, and `grid` for a sprite sheet's fact), the name patterns that make an entry of it. `world` is special: when set, a named entry that no pattern holds is excluded. |
| `presets` | `{}` | The game's own presets: a list of classes and name patterns. `hud` and `traced` cannot be redefined. |
| `preview` | `[]` | The game's picks for comparing upscalers: name patterns or hashes, first among `enhance textures compare`'s samples. |
| `reencodes_small_levels` | `false` | The game's load re-encodes the levels under 4x4 of a DDS mip chain. Such a file's chain hash is then a guess: it joins a dump by content. Its level 0 is not re-encoded, so its pack entry goes under the level-0 key and needs no dump (texture-pack.md, "Level-0 keys"). Set it when a dump shows it: chains of the game's DDS files with no hash match, while the rest match. |

The owner's choices are not here: `config/enhance-textures.toml` (classes, rules, upscalers) and its untracked `enhance-textures.local.toml` are theirs. See [texture-pack.md](texture-pack.md).

## [enhance.glyphs]

This table is optional. Without it, `enhance glyphs` says the game names no
glyph sets. It describes the glyph-cache pages a game writes as it runs,
and the glyph files they are copied from. The toolkit's
`docs/formats/glyph-pages.md` describes the file it builds.

| Key | Default | Meaning |
|---|---|---|
| `afs` | required | fnmatch patterns, `/` separators, of the CRI AFS archives under `data.game_files` that hold the glyph files, as `[enhance.textures] afs`. When several archives hold an entry, the first by name is read. |
| `codec` | `""` | As `[enhance.textures] codec`. |
| `page` | `[256, 256]` | The glyph-cache page's size, in guest texels: powers of two. The page is P8 and swizzled. |
| `cell` | `[22, 22]` | One character's cell on the page. Cells fill the page row by row from its top-left. |
| `glyph` | `[20, 20]` | The glyph box at the top-left of a cell. The rest of the cell, the gutter, stays 0. |
| `bpp` | `2` | Bits per glyph texel in the glyph files, MSB first: 1, 2, 4 or 8. |
| `max_index` | `3` | The highest palette index a glyph uses. |
| `ramp` | `[0, 1, 2, 3]` | The palette indices of transparent, border, anti-aliasing and fill. |
| `scales` | `[2, 3, 4]` | The render scales drawn, 1 to 4 of them, rising within 2..16. At any other scale the runtime uses xBR. |
| `font` | `"BIZUDGothic-Bold.ttf"` | The font: this name is fetched on first use from google/fonts at a pinned commit, checked against its sha256 and kept in `third_party/fonts/` with its licence; any other value is a path to a `.ttf`, read as it is (no fetch). `--font` overrides it. |
| `set` | required | One `[[enhance.glyphs.set]]` per glyph file, as below. |

Each `[[enhance.glyphs.set]]` has these keys:

| Key | Default | Meaning |
|---|---|---|
| `name` | required | The set's name, for `--set` and the preview. |
| `entry` | required | An fnmatch pattern for the glyph file's entry name (`"*/cleb1020.bin"`). |
| `layout` | required | How a glyph maps to its character. `"utf8-paged"`: a `header`-byte table, where byte `cp >> 8` names a page p and the u16 at `(p * 256 + (cp & 255)) * 2 - 256` is the glyph index plus one. `"jis"`: glyph k is JIS X 0208 row `0x21 + k / 94`, cell `0x21 + k % 94`, read through Shift-JIS. |
| `header` | `0` | Bytes before the first glyph. |
| `count` | `0` | Glyphs in the file. 0 means as many as fit. |
| `kind` | `"half"` | A `utf8-paged` set's glyphs: `"half"` or `"full"` width. |
| `codes` | `"all"` | `"text"` (only with `"jis"`): draw the kanji rows' glyphs only for characters in the game's text. |
| `text` | the XBE | With `codes = "text"`: the files under `data.game_files` scanned for Shift-JIS runs that hold two kana or more. |
| `text_entries` | `[]` | With `codes = "text"`: fnmatch patterns of archive entries (from `afs`, decoded by `codec`) scanned the same way, for text kept in the archives (`"*/ask.bin"`). |
| `roman_row`, `kana_row` | `0` | With `"jis"`: the rows that hold JIS X 0201 roman (ASCII, with 0x5C as ¥ and 0x7E as ‾) and half-width katakana (from 0xA1), as half-width glyphs. |
| `half_cap`, `half_baseline`, `half_centre` | `0` | The half-width glyphs' stock cap height, baseline row and ink centre, in guest texels. The font's cap height is scaled to `half_cap`, its baseline goes on `half_baseline`, and each glyph's advance box is centred on `half_centre`. |
| `full_ref`, `full_ink`, `full_centre` | `""`, `0`, `[0, 0]` | The full-width glyphs' reference character, its stock ink height, and its centre `[x, y]`. Every full-width glyph takes the transform that maps the reference's outline to that box. |
| `squeeze` | `1.0` | A horizontal factor on the whole set. |
| `weight` | `0` | Extra stroke width, in guest texels. |
| `border` | `1.0` | The border's width, in guest texels: the fill dilated by it. |

## [enhance.hud]

This table is optional. Without it, `enhance hud` says the game names no HUD set. The pack it makes is the owner's own (made from their game files, never distributed; `package --hud-pack` puts it in their private bundle).

| Key | Default | Meaning |
|---|---|---|
| `source` | `"ipk"` | The archive reader. `"ipk"`: IPK1 pairs. `"hook"`: a script in the game's repo prints each archive's index (below). |
| `hook` | `""` | With `source = "hook"` (required there, refused otherwise): the script's path, relative to the game's root with `/`, no `..`. After symlinks it must be a regular file inside the repo. |
| `archives` | required | The archives to scan. With `"ipk"`, basenames under `data.game_files` (`["media"]` reads `media.iph` and `media.ipk`). With `"hook"`, paths under `data.game_files` with `/` (`["Data/data4.dat"]`), matched case-insensitively part by part, since a dump copied from a disc or a Windows folder may spell `Data` or `data`. Never absolute, never `..`. |
| `textures` | required | fnmatch patterns, `/` separators, lower case, of the entry names to upscale (`"dds/font_*"`). An entry is a DDS file, or a MIXF container (`.mix`) whose XPR0 textures each become an entry named `<entry>/<name in the MIX>`. Only DXT1/3/5 textures without mip chains are taken; the rest are listed as skipped. |
| `exclude` | `[]` | Patterns like `textures`'; an entry they match is dropped even when `textures` matched it (`"data/interface/font_backup/*"`). |
| `pow2` | `false` | Skip textures whose sides are not powers of two, with their own note in the report. The NV2A samples DXT only at power-of-two sizes, so a game that loads a 380x256 file resizes it before upload and the guest copy never hashes like the file: a pack entry for it would never hit. |
| `scale` | `4` | The upscale factor, 2, 3 or 4 (`--scale` overrides). |
| `max_texels` | `0` | Entries over this many guest texels are left out; 0 is no limit. Full-screen backgrounds are not HUD, and a 1024x512 one at 4x is 32 MB of texels. |
| `font_atlas` | `""` | The Latin font atlas's entry name. With a font (`font` or `--font`), it is re-rendered from the font instead of upscaled, at one scale for the whole font (the stock cap height times `scale`) so every glyph keeps the font's proportions and stroke weight. Each glyph is centred across on its stock ink box, on the stock baseline; a descender keeps it too. One that would leave the region its quad samples (`font_margin`) is shifted inside it, or shrunk by one factor on both axes; it is never enlarged. A mark the font draws clear of the baseline (a dash, an underscore, a quote) may move up or down instead. `enhance hud` names any glyph shrunk by more than 8%. `font_stretch` and `font_full_height` trade some of the even weight for the stock spacing and brackets. |
| `font_rows` | `[]` | Required with `font_atlas`: one string per band of ink rows in the atlas, the glyphs of that band in atlas order (spaces are ignored; `\uFFFD` keeps the stock glyph, for an icon the game draws at a code). Read off the dump. |
| `font_margin` | `[]` | How far past each glyph's stock ink box the game's quads sample, in stock atlas texels (guest px when the game draws its text at 1:1): `[left, top, right, bottom]`. A redrawn glyph stays inside that box, clipped to its slot (the space up to the middle of the gaps to its neighbours). Empty means the slot. Measure it on the running game (an atlas painted in rings around each ink box shows which ring each quad reaches). |
| `font_gap` | none | The most clearance, in stock atlas texels, a redrawn glyph keeps from its slot's edges where the stock glyph keeps more. The game's quads sample a glyph's slot up to its edge, and at render scales over 1 the filter there picks up a neighbour's ink that reaches the edge: dark specks at the top of the next glyph. Unset, no glyph's ink comes nearer a neighbour than the stock ink does (its stock ink box, alpha 64 or more, spans the columns it may fill; fainter columns are noise or anti-aliasing), which shrinks a font wider than the stock one; a cap such as `0.5` keeps at most that much and shrinks less; `0` is the whole slot. A cap that is not a whole number of pack pixels (0.5 at 3x is 1.5 px) puts the edge between pixels, and the fit takes it as it is. With `font_margin` it applies only when set. |
| `font_stretch` | `0` | The most, in percent, a redrawn glyph is widened or narrowed towards its stock ink width. The game advances by each glyph's slot, so a font whose `E` is narrower than the stock one opens the gaps around it; a stretch closes them, and keeps the stems within that percent of each other. 0 keeps the font's own widths. |
| `font_full_height` | `""` | Glyphs, usually the brackets (`()[]{}`), drawn to span their stock ink box from top to bottom instead of sitting on the baseline at the font's height. Typefaces disagree on how far a bracket reaches above the capitals and below the baseline; one taller than the stock one sits low against the text it encloses. |
| `font` | `""` | The font the atlas is redrawn from, by its full name (`"PT Sans Narrow Bold"`): `enhance hud` looks for it in the host's font folders (a `.ttf`, or a face of a `.ttc` collection) when `--font` is not given. `--font` takes a file or another installed font's full name; in a collection file it picks this face. The user installs the font: the CLI ships no font, and `enhance hud` fetches none (`enhance glyphs` fetches its own default on first use; see `[enhance.glyphs] font`). |
| `languages` | `{}` | Per language, the archives holding its text: `{ us = ["lng_us"], jp = ["lng_jp"] }`. `enhance hud --language us` (repeatable; default the first listed) picks the languages built; an archive named here is read only when its language is picked, whether or not `archives` lists it. Every entry of a picked language's archives is text. |
| `text` | `[]` | fnmatch patterns over `<entry>` or `<entry>/<name in the MIX>`, lower case, of baked text outside the language archives (`"dds/sm_*"`). A `.mix` is not text by itself: games keep pictures in them too. |

**Hook protocol 1.** `enhance hud` runs `<its Python> -I <repo>/<hook> index <absolute archive path>` once per archive, in a fresh temporary folder (never the dump nor the repo), in isolated mode (no user site-packages, no `PYTHON*` variables): the hook may import only the standard library, and not the modules beside it either, since isolated mode leaves the script's folder off `sys.path`: keep a hook to one file. It prints one JSON object:

```json
{"xbr_archive_index": 1,
 "entries": [{"name": "data\\interface\\efont.dds", "offset": 1234, "size": 524416}]}
```

Each name is non-empty and unique once lower-cased with `\` turned into `/` (the form the patterns match); each offset and size is a whole number, not negative, and the range lies inside the archive. The CLI reads the ranges itself. The hook has 60 s and 64 MB of output; a nonzero exit, either limit or a bad entry stops `enhance hud` with the hook's name and the end of its stderr. The hook's sha256 is an input of the pack: an edited hook makes it again.

Each pack entry has a kind the runtime switches off on its own (`textures.font`, `textures.text`): the `font_atlas` entry is **font**, the language archives' entries and the `text` patterns' are **text**, the rest is **art**. Text is built at 2x in BC3 (a quarter of the raw bytes; the sources are DXT already), art and the atlas at `scale` as A8R8G8B8. `hud-pack.toml` beside the pack gives per kind the entries, scale, BC3 count and bytes.

## [overlay.theme]

This table is optional: the toolkit overlay's game colour theme
(`overlay.theme = "game"` in the player's config; the default stays
`"stock"`). See `enhance overlay` in [commands.md](commands.md).

| Key | Default | Meaning |
|---|---|---|
| `accent` | `""` | The reviewed preset's accent, `"#RRGGBB"`. `build` passes it with `tint` to the toolkit (`-DXBOXRECOMP_OVERLAY_THEME=#RRGGBB,#RRGGBB`, compared with the cache on every build), and refuses a toolkit without the game theme (`src/enhance/enhance_theme.c`). Commit only values a maintainer reviewed from `enhance overlay`'s printout. |
| `tint` | `""` | The preset's tint, `"#RRGGBB"`: its hue tints the panels, and its chroma caps theirs. Set with `accent` or not at all. |
| `textures` | `[]` | fnmatch patterns, `/` separators, lower case, of the menu textures `enhance overlay` takes the colours from, by the names `enhance textures` gives them (`"dds/pause_*"`). Read through `[enhance.textures]`'s sources (or `[enhance.hud]`'s archives). |

## [bench]

| Key | Default | Meaning |
|---|---|---|
| `remote_name` | `""` | The project's directory on the bench host. Empty uses the game's slug with `BENCH_BUILD=local` (one base per game) and the checkout's basename with `BENCH_BUILD=host`. |
| `main_branch` | `"main"` | `integrate` refuses any other branch. |
| `toolkit_branch` | `""` | `integrate` warns when the toolkit is on another branch. |
| `toolkit_tests` | `true` | `golden` runs the toolkit's Proton tests first. |
| `pacing_scenario` | `""` | `pacing`'s default scenario. Empty uses the first in golden.json. |
| `sync_excludes` | `[]` | More rsync excludes for `sync`, after the ones every game has: the game's own local output (rsync does not read `.gitignore`). |
| `crash_tag` | `"[CRASH]"` | The start of the line the game's crash handler prints. `run`, `golden` and `symbolize` fail or symbolize a run whose `game-stdio.log` has a line starting with it. Symbolizing reads BLiNX 2's report format (`RIP=`, `[i] 0x...` frames); another format's report keeps its tagged lines only. |

## [bench.gc]

What `bench gc` reads to decide which bench runs are still named somewhere. Every game's `golden.json`, `audio.json`, `TASKS.md`, `OPEN_QUESTIONS.md`, `RESUME*.md` and `openspec/` are read anyway, in every worktree of the game's repository.

| Key | Default | Meaning |
|---|---|---|
| `refs` | `[]` | More files or directories whose `.md`, `.json` and `.txt` files name runs, relative to the game root. Unlike every other path here, these may leave the root with `../` (a workspace's notes beside it). In the main checkout each one must exist, or gc refuses to run. |
| `refs_exclude` | `[]` | Glob patterns, relative to the game root, of files under `refs` not to read: inventories that list every run (a cleanup log), which would protect them all. |
| `keep` | `3` | The newest runs kept per scenario and kind (golden, pacing, plain). |
| `days` | `7` | Runs younger than this many days are kept. |

## [bench.db]

What `benchdb` keeps of this game's runs and builds ([commands.md](commands.md#benchdb-verb)). The db path, the roots and the hosts are workspace facts in the private `benchdb.toml`, never here.

| Key | Default | Meaning |
|---|---|---|
| `keep_releases` | `2` | The newest published releases (not withdrawn) whose builds' runs keep their large files: the current and the previous one. |
| `internal_keep` | `3` | The newest internal builds since the last release whose runs keep their large files. The newest integration build is one of them and is never pushed out by branch builds. |
| `heavy_log` | `1048576` | A log over this many bytes is a large file. Frames and disk images always are. |
| `hash_max` | `1048576` | Files up to this many bytes get a sha256 in the artifacts table. |

## [bench.db.regress]

The thresholds of `benchdb regress`.

| Key | Default | Meaning |
|---|---|---|
| `flips_drop` | `0.25` | A run group is flagged when its median flips/s is at most `1 - flips_drop` times the baseline's. |
| `ms_rise` | `1.5` | A run group is flagged when its median frame-time p50 or p95 is at least this many times the baseline's. |
| `mem_rise` | `1.25` | A run group is flagged when its median RAM peak or GPU memory peak (the game's `[MEM] exit` line) is at least this many times the baseline's. |
| `build_rise` | `1.5` | A build value is flagged when it is at least this many times the median of the comparable builds before it... |
| `build_min_secs` | `30` | ...and at least this many seconds longer. |
| `build_window` | `5` | How many comparable builds before it make the median. |
| `build_min_baselines` | `3` | Fewer comparable builds are printed with their count and never flagged. |
| `build_min_edges` | `20` | An incremental build is compared by seconds per Ninja edge only when it ran at least this many edges. |

## [release]

Which builds belong to a published version (`benchdb releases`).

| Key | Default | Meaning |
|---|---|---|
| `tag_glob` | `"v*"` | The public tags that are releases. |
| `inputs` | `[]` | The paths, relative to the game root, whose changes make a different build. A release commit that touches none of them (a changelog, docs) still matches the build benched before it. Empty is `src/`, `config/` and the `[pipeline]` and `[build]` paths. The `[toolkit]` and `[cli]` tables of `game.toml` are always inputs. |

Host settings are not part of the manifest: `BENCH_HOST`, `BENCH_DIR` and
the rest come from the environment or the game's `scripts/bench.env`
(`<game> bench --help`).
