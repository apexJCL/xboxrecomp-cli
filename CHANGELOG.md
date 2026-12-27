# Changelog

All notable changes to xboxrecomp-cli are listed here, newest first. The
format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
the versions follow [Semantic Versioning](https://semver.org/). A game pins
a release by its tag in `game.toml`'s `[cli]` table.

## [Unreleased]

## [0.31.0] - 2026-12-27

### Added
- `[[pipeline.middleware]]`: a game declares third-party library ranges
  (a prefix, address ranges, sections and the library's own name stems).
  Inside a range, unnamed functions get `<prefix>_XXXXXXXX` placeholders,
  names in the library's own spelling stay bare and the game's own names
  carry the prefix, so gen shows which functions belong to the middleware
  (docs/symbols.md). `derive` keeps the library spelling on thunks,
  wrappers and aliases, `gen_diff --prefix` folds the placeholders, the
  generation key covers the ranges, and maps may not use names shaped
  like a placeholder.

### Changed
- The `config.default.toml` that `new` writes carries `[det] pipe = false`,
  the toolkit's new deterministic-mode option (off is stock).

## [0.30.0] - 2026-12-25

### Added
- `derive [--peer DIR] [--check]`: names for functions nothing else names,
  from middleware error strings, thunks, tail-jump entries, wrappers,
  named function tables and another game of the same engine (both ways,
  with a call-sequence pass for changed functions), each with a tier
  (exact, likely, guess; a guess ends in `_guess`), into the new
  `[pipeline] derived_symbols`, read below every other names file and
  never a port name (docs/derive.md).
- `xdklib [--lib DIR] [--check]`: XDK library names by exact match of the
  XDK release `.lib` files you point it at (relocated bytes masked), into
  `[pipeline] xdk_symbols`. Only names, addresses and notes are written,
  never library bytes; ties go by the callees that tell candidates apart,
  C runtime copies get `crt_`, and compiler labels are never names
  (docs/xdklib.md).
- `xbsdb [--check]`: XDK library names from XbSymbolDatabase (MIT), built
  at a pinned commit, into `[pipeline] imported_symbols`, below xdklib's
  (docs/xbsdb.md). Names rank hand > port > xdklib > xbsdb > derived.
- `python -m xboxrecomp_cli.gen_diff OLD NEW --map MAP`: checks that a
  regeneration changed names and comments only, or with `--functions`
  only added functions; `--old-map` for names that moved.
- `python -m xboxrecomp_cli.cross_match`: runs the release matcher on two
  games of one engine and writes the high-confidence names one gives the
  other, with the medium pairs listed for review.

### Changed
- `[pipeline] names` may point at the symbol map itself, so every name
  the map learns works as `XBR_FN(name)`, a `name:` hook or a seed by
  name; a game with both files gets `names.toml`'s functions, globals and
  sites added to the map. Host C library names (`read`, `write`, `exit`
  off Windows, ...) are refused as gen function names for the map and
  the port names alike.

## [0.29.0] - 2026-12-24

### Added
- `det replay RECORD [--ref LOG]`: runs the build headless and silent on
  an empty hdd in the toolkit's deterministic mode with state hashes and
  `pad_quit`, and with `--ref` compares the per-poll hashes against a
  reference run through the toolkit's `tools/det/compare.py`.
  `det compare A B` compares two logs. Both exit 0 only on a full match:
  a timeout, a run with no polls or a gap in either log fails. This is
  the gate for online co-op's cross-host determinism (Mac, Windows,
  Linux).

### Fixed
- The macOS wizard opened from Finder finds Homebrew. A Finder launch
  gets launchd's PATH, so every formula read as missing, the re-check
  kept macOS blocked, and repeated taps started `brew install`s that
  fought over Homebrew's lock. One helper now looks brew up (PATH, then
  `/opt/homebrew/bin` and `/usr/local/bin`) for `doctor`, macOS
  packaging and the Ghidra lookup; the wizard adds brew's folder to its
  children's PATH and keeps the install buttons disabled while an
  install or the checks run.
- `report` reads deflated save zips, the way the toolkit's saves import
  now does, with the same caps (on the declared sizes, before inflating),
  bounded output, size and CRC checks, and trailing bytes counted as
  damage, so both give the same verdict.
- Windows downloads that fail Python's certificate check
  (`CERTIFICATE_VERIFY_FAILED` on SourceForge and GitHub with valid
  chains) retry through Windows' own `curl.exe` (Schannel), https only,
  with every file still checked against its pinned sha256 and size.
  When every source fails on TLS, the error names the likely causes and
  the manual step. Every download gets a default timeout, and setup
  tries the pinned NSIS before a `makensis` on PATH.

## [0.28.0] - 2026-12-07

### Added
- Mod packages (docs/mods.md): `mods list|show|add|remove|exclude|include|
  enable|disable|check|generate|new|update`, with `--json` (schema 1). A
  package is a folder with `mod.toml` (schema 1), `README.md` and C
  sources; third-party packages live in a mods folder outside the game's
  tree (default `<git-dir>/xbr/mods/`, `--mods-dir`, `XBR_MODS_DIR`) and
  come from a folder, a zip or a git URL. The build merges the game's
  built-in packages and the third-party ones into the pipeline's names,
  release maps, seeds and hook slots (the game wins a clash; a package
  `analyze` refuses is left out in a second pass of `hooks`), writes
  `<out>/mods/xbr_mods.{c,cmake}` for the toolkit's `xboxrecomp_mods()`
  and passes `-DXBR_MODS_CMAKE`. A build records its mods beside the exe
  (`xbr_mods.json`) and in `manifest.json` (`mods`); third-party packages
  enter the version's `-o` digest, the bundle record says `modded`, and
  `package --plan --json` lists `output.mods` (packages, skipped,
  dropped). `golden run` refuses a build with a third-party package
  unless `--allow-user-mods`. `--no-user-mods` builds the game's own
  only; `bench` builds never take third-party packages. A game with no
  package builds, keys and versions exactly as before. Before the link,
  the build compiles the third-party packages' objects for the target and
  refuses one with start or exit code (constructor or destructor
  sections, read with the target's objdump); a check that cannot run
  refuses the build. A package refused in the `hooks` stage that seeded
  the analysis has the analysis run again without it, and its refusal is
  keyed on the game's own analysis inputs and the rest of the build set.
  A third-party `st0`/`no_st0` on a slot it does not own must match the
  slot. Staleness and source checks see the build set first.
- `features`: the `mods` row (a game with built-in packages needs
  `xboxrecomp_mods()` in its CMake). A game without that call leaves its
  third-party packages out (`XBR_MODS_UNCOMPILED_OK=1` takes them anyway,
  with a warning).
- The wizard's headless `--prepare --game=DISC --data DIR` and `--play
  --data DIR`, for RecompLauncher: the window's default build of this
  computer's platform into `DIR/game` (the build folder in
  `DIR/cache/work`), with `progress F STAGE`,
  `wrong-input game REASON` and `build.json` written last (a rerun with
  the same release, CLI, toolkit, disc and options prints `progress 1
  Already built`), and the game started with `[data] dir_env` at
  `DIR/saves` (exec'd on macOS, in a kill-on-close job on Windows).
  `RECOMPLAUNCHER=1` skips the wizard's update check. The wizard config
  carries `data_env`. `wizard build` still leaves `recomplauncher.json`
  out of the archives until a release-candidate run under RecompLauncher;
  then it goes in the macOS and Windows archives only.
- `enhance textures stock`: the stock transcode cache, the game's own DXT
  textures as ASTC at their own size, for a GPU without BC (a phone's
  GLES; the runtime's `textures.stock`, toolkit pack format v7). Keyed by
  level 0 like a pack from the files; `--astc` for mipped textures
  and `--astc-flat` for one-level ones (both default 4x4),
  `--quality`, `--check` records each texture's error against the RGBA
  decode. The encoder is Arm's astcenc 5.7.1, pinned by sha256 in
  `android/pins.json` and fetched into `third_party/` on first use
  (`--astcenc PATH` for one of yours). Made from your game files: never
  share it. `pack.py` reads and writes v7 (`FLAG_ASTC`, the footprint in
  bits 10-12). The golden check fails a run whose cache loaded, the
  manifest knows `textures.stock`, and `layout.py` refuses
  `textures-stock.toml` in a repository.
- `build android --debuggable`: a debuggable APK, for run-as, simpleperf
  and `android run --env`. Without it, `build android` (and `package
  android`) makes a release APK, so SDL's Java side runs compiled on the
  player's phone. The choice is passed on every build, so a tree built
  once with `--debuggable` goes back to a release APK on the next build
  without it. `android run --env` warns when the installed APK is a
  release one, which ignores the `xbr.env` extra.

### Fixed
- The wizard builds in a folder on a drive that records no owner (FAT32
  or exFAT on Windows). git cloned the game there, then refused the clone
  as "dubious ownership", and the wizard said the release tag had moved
  and to download it again. Its git and the CLI it runs now get
  `safe.directory` for the build folder's clones (also as git resolves
  the folder, for a mapped or subst drive), and a clone git cannot read
  stops with git's error, not a moved tag or a broken clone. The game's
  bootstrap likewise says git's error, not that its CLI clone is not at
  the pin.
- docs: a linux bundle takes patches like steamos (manifest.md said
  "always a full bundle").
- `enhance textures`: alpha 0 and 255 come back exact after the upscale. A
  pixel whose bilinear sample of the source reads only clear texels gets
  alpha 0, only opaque ones 255; edges and soft falloffs keep the
  upscaler's alpha, and colour is untouched. The split path's models left
  1 to 8 over clear areas (a film under blends, and Auto Modellista's hub
  cap drawn dark over the wheel's logo) and 247 to 254 inside opaque ones.
  On by default, so a rebuild changes every entry with alpha;
  `alpha_exact = false` in a class or rule keeps the old output, and the
  record and `--list` say so.
- `enhance textures`: an exact palette entry only a dump saw takes its
  index plane's file origins (`plane_origins`) for its class, language,
  font atlas and the rules, so a HUD or text picture's palette is no longer
  built as `world`, nor a language archive's palette shipped in every
  language. A build,
  `--list` or `estimate` fills them in on an older inventory.

### Removed
- `add_to_tar_gz`: the Linux wizard archive is never rewritten on the
  host, so the builder image's `gzip -n -9` makes all of its bytes.

## [0.27.0] - 2026-12-04

### Added
- `enhance textures`: level-0 keys. A mipped file's pack entry
  goes under the hash of its level 0 alone, which the runtime looks up after
  an exact miss, so a pack built from the game's files matches the chains
  the game rebuilds on load with no dump. The inventory joins a dump to its
  file by the sidecar's `top_hash`, or by level 0's decoded texels for an
  older dump (`by: top`), so name rules reach those textures. Level-0 keys
  shared by files of other names make one entry, picked by rule order, and
  the record lists them (`[[shared_top]]`); a key a skipped texture also
  holds is left out (`[[dropped_top]]`). A `reencodes_small_levels` chain
  is no longer `needs_dump`. A `hash:` rule also matches the level-0 key.
- `golden run` and `play` take `--backend gles`, the toolkit's OpenGL ES 3
  backend. `check`, the flip-log reader and the pacing stats read its
  `[GLES] flip N` lines. A gles run is judged with each limit raised to a
  floor (`compare.backends.gles` in `golden.json`, else `pixel_tol` 24,
  `mae` 3.0, `bad` 3%, `tile` 25%): the references come from Metal, D3D11
  or the CPU path, and another GPU rounds differently. A floor only
  loosens; the other backends are unchanged.
- `package android`, the Android target of `package`: the import, setup
  with `--android`, generate, `build android`, then the signed APK in the
  output folder as `<app>-<version>-android.apk` (the two newest kept).
  `--plan --json` gives the plan the wizard reads. The flags an APK cannot
  use yet (`--patch-from`, the pack flags, `--seed-config`, `--no-build`,
  `--archive`) are refused.
- The wizard's Android target, on a game whose `[wizard] targets` lists
  `android`: an "Android phone or tablet" card on Platforms, the Android
  SDK licence as a required tick on Review (never saved), and a Done card
  that finds the phone (`android devices --json`) and installs the app and
  the game files (`android install`, then `android push-files`). The
  Android tools stay in the build folder's `tools/`, and the debug
  keystore stays one per user in `~/.android`.
- The wizard's `--headless --target T --dump D`: the window's build with
  no window, each line timed from the start, for a host reached over ssh
  and for CI. `--target android --install` then installs on the first
  ready phone.
- `android devices [--json]`: every attached device and its state.
- `android --keep-server` and `android stop-server`: a server a command
  starts can be kept for a session and recorded in the build folder, and
  `stop-server` stops only a server so recorded in this boot. The wizard
  keeps one for its session, so a phone's one-time Allow lasts from "Look
  for my phone" to the install.
- `setup --android --dry-run`: what setup would fetch or build, with
  nothing changed.

### Changed
- `setup --android` and `build android` run on Windows x86_64 and Linux
  x86_64 as well as macOS on Apple silicon, every download pinned per
  host with its sha256. Setup fetches cmdline-tools 22.0 (the last real
  sdkmanager), the pinned Temurin 21 JDK when the host has no JDK 17 to
  27, and the pinned `rustup-init` when there is no rustup (on Windows the
  GNU host toolchain, which needs no Visual Studio). The dsp56300 crate
  links with the NDK's clang on every host, and the NDK's `llvm-dlltool`
  stands in as `dlltool`. The SDK root defaults to each host's standard
  place.
- adb: a running server that no installed adb speaks to is refused,
  never restarted, and a server a command starts is stopped when the
  command ends, so nothing keeps the build folder's `adb.exe` open on
  Windows. A fresh server's device list is retried for up to 5 s.
- `android push-files` judges the phone's files by content: a manifest of
  sha256s on the phone (`files/xbr-push.json`), removed before any push.
  It skips when every file matches, and sends only the changed files when
  64 or fewer differ.

## [0.26.0] - 2026-12-04

### Changed
- The generation key keeps its inputs, commands and extra arguments per
  group of stages (analysis, names, hooks, recomp), so `package` reruns
  only the stages whose inputs moved: a `[mods]` change or a game's first
  hook slot runs `hooks` and `recomp`, a change to the port's names
  `hooks` (with `name:` entries) and `recomp`, the symbol map `recomp`
  alone. The CLI's own code that writes into `gen/` (the slot table, the
  slot and scan files, the names header, the comments) is part of the key.
  `--plan --json`'s `generate` row lists the stages in `steps`. The key's
  format changed, so every build folder regenerates in full once.
- `recomp` writes `recomp_hook_slots.c` only when its bytes change, and
  ends with the count of `gen/` files whose bytes changed (after the
  symbol map's comments): the files the next build recompiles.

### Added
- `--ccache` on `build`, `all` and `package`, and `[build] ccache`
  (`"off"`, the default, `"auto"` or `"on"`): compiles go through ccache,
  its cache in that build folder (3 GB cap per build folder) and its base
  dir above the game and the toolkit; the build record's `ccache` column
  gets the hits and misses. `package`'s compile key includes it, so a
  ccache exe and a plain one are never taken for each other.
- `enhance textures`: an `afs` source for CRI AFS archives (the name table
  names each entry), with an optional entry `codec` (`lz16w`, an LZ over
  16-bit words) and `split` (`offsets`, a u32 offset table) in
  `[enhance.textures]`.
- `enhance textures` reads TIM2 pictures (8- and 4-bit, 16/24/32-bit CLUTs,
  CSM1 order): a recolour entry per plane and an exact entry under the
  file's colours, with `tim2_alpha` and `tim2_clut16` for the port's reading
  of the CLUT.
- `swizzle` of a one-byte texture through a cached order: a plane's hash
  costs a fraction of the per-texel loop.
- `enhance textures build`: `sharpen = { radius, amount, threshold }` on
  a class or a rule, an unsharp mask on the colour after the shrink to the
  class's scale and before `dering`, for a model that keeps plain surfaces
  plain but soft. Binomial kernels (radius 1 or 2) and the amount in
  256ths, so packs stay byte-identical across machines; an alpha-weighted
  blur (no ring from a cut-out's clear texels); alpha untouched; recolour
  probes left plain;
  the pad gives it the address mode's texels past the edge. The input key
  and the record carry it, and `--list` shows it.
- The Android target (CPU renderer; arm64, Android 11+): `setup --android`
  (the pinned SDK, NDK, SDL3, a local dsp56300 build, the launcher icon and
  the debug keystore; the SDK licence only with
  `--accept-android-sdk-license`), `build android` (a signed APK through
  the toolkit's `xboxrecomp_android_app`), `game.toml [android]` (package,
  label) and `build.android_dir`, and `android
  install|push-files|run|stop|logs|screenshot` over adb. `doctor` reports
  the SDK, NDK, JDK and rustup.

### Fixed
- The `realesrgan-ncnn-vulkan` and `upscayl-bin` presets pass the models
  folder (`-m {model_dir}`): their macOS builds look for a relative
  `models` folder in the working directory only and crashed with a bare
  "exit -11" when started from a game's. `model_dir` defaults to the
  folder that holds the model (the working directory's, the tool's, or
  the one beside the tool's folder, as in the Upscayl app). A failed or
  crashed tool now names itself, its model and that folder.

## [0.25.0] - 2026-12-03

### Added
- `enhance overlay`: the toolkit overlay's game colour theme from the
  owner's dump. It clusters the menu textures `[overlay.theme] textures`
  names in OKLab, picks an accent and a tint, runs a mirror of the
  toolkit's contrast solver and prints every colour for review; it writes
  `dist/enhance/overlay/theme.toml` for the runtime. `--seeds` reviews a
  preset, `--swatch` draws one.
- `game.toml [overlay.theme]` (optional): `accent` and `tint`, a reviewed
  preset that `build` passes to the toolkit (`XBOXRECOMP_OVERLAY_THEME`),
  and `textures`, the patterns `enhance overlay` reads.
- `setup --ios` builds the SDL3 source tarball that `[toolchain] sdl3`
  pins, static for iPadOS (arm64, iOS 17.0), into
  `external/sdl3-ios/{iphoneos,iphonesimulator}/`. It checks the sha256
  first, skips a prefix whose stamp matches, and refuses without Xcode.
  This is the SDL3 that a game's iOS build links (the iPadOS port).
- `setup --ios` also writes the iOS app icon, `build-ios-icon/AppIcon.png`:
  the PC packages' icon from the XBE's title image, as one 1024x1024 opaque
  square, cached on the XBE's sha256. The toolkit's iOS app uses it.
- `hud-map` knows the HUD table's `[[projection]]` and `[[split]]` rows and
  a group's `full`, as the toolkit's layer parser reads them. `emit
  --check` accepted no table that had them ("unknown key"); it now refuses
  what the parser refuses in each row, and reports a projection or split
  function without a `[mods] hook_functions` slot. The merge, `propose`
  and the capture's copy of the table keep the rows.
- A `[[split]]` row's optional `count_at` (the mesh record's vertex count,
  a multiple of 4 in 0..0xFFFC) passes `hud-map emit --check`, as the
  toolkit's parser reads it.
- Launcher listings from `game.toml`. Every `public export` writes a
  `.decompbuddy.json` (DecompBuddy) from the optional
  `[public.decompbuddy]` and its defaults. The defaults are the title, a
  one-line description, and install notes that say the wizard builds from
  the player's own disc. `public decompbuddy` prints, writes or checks it.
  `wizard launcher` prints or checks the `recomplauncher.json`
  (RecompLauncher) that the optional `[wizard.launcher]` makes. That
  table holds Redump `dumps`; the CLI never invents one. `wizard build`
  embeds it at the top of each archive once the wizard has its headless
  `--prepare` and `--play`. Doctor notes a public game with neither
  table.
- `enhance textures unpack PACK` and `enhance textures repack DIR`: a
  pack's entries as `<hash>.png` at the pack's size, and the whole pack
  again with the edited ones re-encoded and the rest copied byte for byte,
  so an owner customises the pack `build` made without losing it.
  `enhance hud --import` on an unpacked folder repacks it.
- `enhance textures repack DIR --edits`: only the edited entries, as an
  edit pack the runtime layers over the pack (`textures.edits`), so a
  round of edits costs a few MB instead of the whole pack.
  The golden check counts `textures.edits` as a toolkit key whose stock
  value is `none`.
- Doctor notes the template's `config.default.toml` rows a game's file
  leaves out, commented rows included, and a `src/env/recomp_env_game.h`
  that `[game] env_header` does not name.
- `golden run`, `bench golden` and `bench` flag unresolved indirect
  calls: one WARNING line names each distinct `[ICALL] Failed to resolve
  VA` address and its count, and marks addresses outside the image as not
  code (a game's own null pointers such as 0x100). A function the
  disassembler missed no longer waits for a bug hunt; the verdict is
  unchanged.

### Changed
- `golden` refuses a `golden.json` whose `env` does not pin
  `RECOMP_MENU=0`, `RECOMP_OVERLAY_STATS=0` and `RECOMP_CONFIG=none`, or
  a scenario that sets one of them: a ported game ships the menu on, so a
  golden must turn it off itself.
- The wizard's macOS asset is `<slug>-wizard-<tag>-macos-arm64.zip` (was
  `-macos.zip`): launchers pick a release file by its OS and CPU words,
  and the games build for Apple silicon only. The wizard's update check
  compares tags, not asset names, so older wizards still find the new
  release. The README template names the new asset; a game's existing
  README keeps the old name until it is edited by hand.

### Fixed
- `setup` no longer stops when SourceForge sends the NSIS download to a
  broken mirror. Its pick depends on where the player is, and freefr's
  certificate expired in February 2026, so Windows builds in France
  failed with `CERTIFICATE_VERIFY_FAILED`. When the pinned link fails,
  the same file is asked for from four named mirrors, each checked
  against the same sha256. When every source fails, the error names each
  one instead of showing a traceback. Existing `setup-pins.json` files
  need no refresh.

## [0.24.0] - 2026-12-01

### Added
- `[[xbe.variant]]` in `game.toml`: a known dump one patch away from a
  listed one (BLiNX 1's clean retail XBE, whose listed dump carries a
  ripper's one-byte disc-check patch). `fingerprint` calls it known;
  `import`, `analyze`, `build` and `package` write the patch into
  `game_files/`, so one generated tree and one set of goldens cover
  both, and `import --check` still matches it to its source. `import
  --link` refuses one, since the patch would write into the player's
  folder.
- `[mods] hook_functions` takes `name:<name>`, a function in `[pipeline]
  names`: analyze places the slot at the name's address in the dump's
  release, and a release whose map leaves the name unplaced gets no slot.
  A VA or a single signature cannot cover two releases whose code differs
  (BLiNX 1's NTSC and PAL). A name the manual file defines or wraps as
  `XBR_FN(name)` or `XBR_GEN(name)` is refused, like a `sub_X` one.
  Such a list resolves per release, so analyze writes it to
  `<out>/hooks/hook_functions.json`, not the tracked `config/` file: an
  analyze of the other release leaves the clone clean for the wizard and
  bench integrate.
- `xbr extract --placements` ships a Godot editor plugin with the
  export: move, remove and copy placed entities, set a focus point, and
  save a per-stage placement delta under `edits/`. `xbr extract
  delta-check` validates a delta the way the game's runtime does
  (release, record checks, finite numbers, caps, 8-digit hex ids), so a
  file it passes is a file the mod applies.

## [0.23.0] - 2026-11-27

### Added
- `.recomp.json` for [recomp.fyi](https://recomp.fyi/spec): a game's
  `[public.recomp]` table says what the project is (game, system, type,
  status, targets, toolchain and the rest of the v1 fields), and
  `public export` writes the file at the public tree's root from it. The
  manifest does not load unless the file passes the v1 schema, checked
  with the standard library only. `public recomp` prints it, `--write`
  puts it in a history-mode tree, `--check [FILE]` checks any file. The
  layout block notes a published game without the table, and refuses a
  hand-kept copy beside it. The `new` template has the table, commented.
- `doctor` warns (`warning: menu:`) when a game's in-game menu setup drifts
  from the one every game ships: the menu left off, Back+L3 or F3 missing
  where the toolkit lacks them as defaults, a dropped source, or the
  template's comments reworded. The `new` template writes out the
  `[input.actions]` lines `menu.open` (F10, Guide+A, paddle1, Back+L3 held
  0.4 s) and `overlay.stats` (F3).
- `disc run` and `disc list`, for maintainers: the game's disc image from
  its 7z backup into a temp dir, checked (one image in the listing, 7-Zip
  CRC, title ID, fingerprint verdict), handed to `import --check`/`--replace`
  or a command (`{disc}`, `$XBR_DISC`, the game's new `[data] disc_env`),
  then removed, also on Ctrl-C, SIGTERM and SIGHUP. It runs on the Windows
  PC by default (`--on pc`, over ssh, in a required `*-bench` folder) and
  locally only with `--on local` and the disk floor. An owner file lets a
  later run skip a live run's dir and name a dead one's for benchdb. The backup
  location is the workspace's `benchdb.toml` `[disc]` table; the CLI has
  no default host or share.
- `pwsh.py`: one PowerShell quoting for every script sent to the PC; it
  also doubles the typographic single quotes PowerShell ends a string at.
- Native Linux bundles ship `librashader.so`, the shader presets and the
  MPL licence, so presets work as on Windows. `package linux` refuses a
  build without the library, and the ELF check reads the plugins and their
  symbol versions, so a library newer than the Steam Runtime's glibc fails
  the bundle.
- Native Linux bundles get an `install.sh` like the SteamOS one (versions,
  patches, rollback, the Steam shortcut) and a copy-only migration from the
  Proton install (saves, config, textures, launch options), so a Deck game
  can leave Proton without losing anything. A Deck game started outside
  Steam warns that Steam's desktop layout turns the pad into keys (off in
  harness runs).
- The `new` template's `config.default.toml` lists the toolkit's
  `audio.volume` (0 to 100, 100 = stock) and `present.vsync`
  (`stock`, `on`, `off`). `present.vsync` is an enhance key: a golden run
  with vsync forced on or off is refused.
- The `linux` build and package target: a native Linux exe (dxvk-native,
  no Proton) cross-built with clang and lld against a Steam Runtime sniper
  sysroot, packaged with its libraries in `lib/` (RUNPATH `$ORIGIN/lib`)
  and a `launch.sh` that puts them ahead of Steam's `LD_LIBRARY_PATH`. An
  ELF check refuses an unknown or GPL-only dependency, a non-`$ORIGIN`
  RPATH entry or an unreachable library; `doctor` and `setup` report the
  sysroot and vkd3d-shader. A game turns it on in `[build]` and `[package]`.
- `BENCH_PROTON_SEH=1`: Proton's log with Proton's own `WINEDEBUG`
  (`+seh`, `+unwind`, `+debugstr`), the old default.
- CRI ADX detection: `xbr new` and `analyze` look for CRI's ADX manager
  (`adxm_` strings) or Sofdec's sections (`PSGSFD*`, `PSFD*`) in the XBE.
  On several host cores ADX's priority lock races and the port hangs or
  starves its audio. `new` gives an ADX title `D(GUEST_LOCK, "1")` and
  `D(GUEST_SCHED, "1")` in a new `src/env/recomp_env_game.h`, with its
  CMake lines and `docs/env.md`. `analyze` writes `middleware.json` and,
  when the game's defaults have neither row, prints what to try; it never
  edits them. `[pipeline] adx_notice = false` turns the notice off for a
  game that settled on another choice.
- The toolkit pin check: `build`, every pipeline stage (`analyze`,
  `recomp`, `all`), `bench build`, `bench integrate` and `bench buildhost`
  refuse a toolkit clone whose HEAD is not `game.toml`'s `[toolkit]` pin.
  The message names both commits and the fix (`<game> setup`). Before,
  only `setup` and `package` moved such a clone, and a build after a game
  update compiled the new code on the old toolkit with no warning. The
  check judges only clones this CLI marked (`.xbr-pin`), the same rule as
  `setup`. `XBOXRECOMP_DIR` naming another toolkit is an override and is
  not checked; naming the game's own clone (as `bench` does) is checked.
  A HEAD ahead of the pin is a mismatch. Files changed by hand at the pin
  are not; `doctor` warns about them, and it names the override.
- `xbr wt new NAME REPO...`: an agent's worktree set under the workspace's
  wt root, one worktree per repo on its own branch, made with absolute
  paths whatever the cwd. A game repo gets its `game_files`, `third_party`
  and `.venv*` linked and its `pipeline.out` and `pipeline.gen` cloned
  (clonefile, else a copy); untracked top-level symlinks are re-made with
  absolute targets; `[wt.repos.<repo>]` in `benchdb.toml` adds links,
  clones and a base. Every check runs before the first write (existing
  dir, a set inside a main checkout, a bad branch name, a branch held by
  a worktree, an unknown repo or base, a bare `--base` that would override
  a configured one, a `--base` an existing branch would ignore, the
  `[disk]` floor); `--dry-run` prints the plan; `--add` grows a set. A
  failure part way prints how to remove what was made and leaves no empty
  folder. `xbr wt repos`
  lists the repos found. Removal stays with `git worktree remove` and
  benchdb.
- `xbr wt new --detach`: each worktree detached at its base's commit, with
  no branch, for read-only bench and golden runs (before, they needed a
  throwaway `--branch` that stayed behind). It refuses `--branch`
  (`detach-branch`); the printed `git worktree remove` lines are the same.
- `benchdb plan --slim`: only the bulk of the runs topics (`[clean.slim]`
  suffixes, default `.bmp .img .f32 .bgra .rec`, and `dump-*` dirs; at
  least 1 MiB, 7 days old). The topic's write-ups and small evidence stay;
  each row names the topic pin it overrides. Golden references (also
  spelled from the topic down), live citations of a path below the topic
  (a `dump-*` dir with one inside stays whole), pins from started work,
  live topics, open files, never paths and runs being written still keep.
  For the `[clean] orchestrator` only, with the tracker read; `clean` of
  the plan runs as that agent too.
- `benchdb plan --pressure`: plans again with 1-day ages and says per row
  what the normal plan refused; it takes those rows only in a local root
  with a budget, oldest first until the root is under it, and refuses them
  elsewhere. The task lists' Backlog pins and the fail-safe pins go only
  for the names given to `--release-failsafe`. Golden references, open
  work, unknown items, live topics and a failing run's day of evidence
  still hold. Orchestrator only, `clean` included.
- Root budgets: `budget_gb` and `budget_exclude` in `[roots.<name>]`. A
  budget bounds `--pressure` and shows in plans' `BUDGET:` lines; alone
  it changes nothing a plan selects.
- `benchdb status [--json]`: each deletable root's use against its budget,
  the disk's free space against the `[disk]` floor, the largest entries and
  the next steps for a root over budget.
- A free-space floor for developer machines: `[disk] min_free_gb` (default
  20 GB) and `light_min_free_gb` (2 GB) in the workspace's `benchdb.toml`.
  `build`, `all`, `package`, `extract`, `golden run` and `play`, and the
  bench verbs refuse to start under it (`refused: low-disk`) and list the
  five largest entries in the workspace with the `benchdb plan` line for
  them; `--low-disk-ok` runs one command anyway. A bench verb whose build
  runs on `BENCH_BUILD_HOST` only needs the light floor here. No workspace
  config, no floor.
- `benchdb plan`: build outputs as their own items. A CMake tree in a
  worktree (`wt/<name>/<checkout>/build*`, `*-ctest`) goes a day after its
  last write with no merge check; a `kind = "outputs"` root over a checkout
  takes its CMake trees and `dist/.stage-*` and nothing else. One item of a
  session's scratchpad may go while the session lives. None of them goes
  while git tracks a file in it or a process has one open, nor a
  worktree's tree while its worktree is live; `wt/build-matrix` and its
  reused trees are never planned, however a root reaches them.
- `benchdb plan --release-failsafe NAME...`: the named fail-safe pins may
  go when they cite no work or only closed work (never open work, an
  unknown item or a spec not on main), for the agent `[clean]
  orchestrator` names in `BENCHDB_AGENT` only, with the tracker read; the
  plan records who, what was asked, released and kept.
- Neighbour aprons in `enhance textures build`: a picture cut into tiles the
  game draws edge to edge (a loading screen) is padded at each joint with the
  next tile's texels, corners too, so no line is baked in at the joints. The
  pairs are read from the names and texels. On by default for packs built
  with dumps, for entries drawn 2D (`seams = true` takes entries no dump saw,
  `seams = false` turns it off); such a tile keeps the game's mip levels.
- `tone = "flatten"` and `tone_strength` on a texture class or rule: the
  build divides a tiling texture's low-frequency tone out before its upscale,
  so the blotches that show its repeat flatten while the texels keep their
  detail and mean colour. Only on textures that wrap both ways; off unless a
  row asks; strength 0.7 by default. `--list` shows it, and the preview
  renders it.
- `enhance textures build --no-fallback`: refuse the build when a rule's
  upscaler is not installed here.
- `detile = "hex"` on a texture class or rule: the build marks the world
  tile `XRTP_FLAG_DETILE_HEX` (texture pack version 4, written only when an
  entry is marked), and the runtime samples it hex-tiled with
  `textures.detile` on, hiding its repeat. The build refuses the mark on a
  tile with lines across it (bricks, planks), one that is not opaque, a
  non-world or non-wrapping entry, and one the trace does not see repeat
  both ways (or does not see at all). `--list` and the manifest show it; the
  pack reader takes version 4. A runtime without `textures.detile` refuses a
  version 4 pack.

### Changed
- The bench's Proton log no longer traces guest exceptions. With
  `PROTON_LOG=1` and no `WINEDEBUG` in the run's env, `run_game.sh` sets
  `WINEDEBUG=+timestamp,+pid,+tid,+threadname,+loaddll,+mscoree`. Proton's
  own adds `+seh` and `+unwind`, a line per exception: 163 MB in 90 s of
  JSRF, 772 MB in one Burnout 3 run. It also adds `+debugstr`, the game's
  `OutputDebugString` lines, which the bench drops too. symbolize's
  `+loaddll` lines stay.
  `run-info.txt` gets a `wine:` line with both values.
- Every harness run (`bench run`, `golden`, `pacing`, `golden run`,
  `golden play`, `hud-map`, `report replay`, `bench-matrix`) sets
  `RECOMP_LOG=info`, `RECOMP_LOG_KERNEL_FILE=1` and `RECOMP_LOG_MAX_MB=0`
  unless `BENCH_ENV` or the scenario sets them, so the runs keep today's
  lines and `xbox_kernel.log` once the toolkit's player default turns
  quiet. Older toolkits ignore the keys.
- `xbr new`'s `packaging/config.default.toml` gains the toolkit's scene AO
  keys at its defaults: `render.ao = false` (off, as stock) and
  `render.ao_suited = true`. A game whose art AO does not suit (cel-shaded)
  sets `ao_suited = false` in its own file. doctor's `defaults:` line
  compares them too.
- `package` cleans up after itself: a successful run removes its
  `dist/.stage-<target>/` once the bundle is made (`--keep-stage`, no
  longer hidden, keeps it for in-place reuse; a failed run always keeps
  it), the `--hud-pack` or `--texture-pack` is cloned or hard linked into
  the stage (a copy only across volumes, counted in the disk check), and
  the bundles pruned past `--keep-bundles` (default 2) as the wrap
  finishes take their `.package-record.json` with them when the record
  reached benchdb (its db or this host's inbox). `--keep-bundles all`
  prunes nothing. A windows patch's zip and record no longer count as
  bundles of their own.
- `benchdb plan`: a citation of a Backlog item no longer pins (nobody works
  on it, and its runs waited months), except in a main checkout's
  `TASKS.md` or `RESUME*.md`, which keep runs for later on purpose. A
  worktree other than the main checkout adds only what it wrote to the
  refs (its `openspec/changes/`, golden files, pipeline inputs, changed and
  untracked files, and `../notes`): its unchanged `TASKS.md`, `RESUME*.md`
  and docs are stale copies of main's; a git failure refuses the plan. An
  empty `wt/<topic>` left by a removed worktree no longer keeps its runs
  topic live; one holding notes not yet copied to `notes/<topic>/` does.
- A rule's upscaler this machine lacks (its tool or plugin not installed,
  or its model file not named or not there) no longer refuses a build: the
  rule's entries get their class's upscaler, and keep the rule's other keys.
  The summary says which fell back and why, and the record counts them
  (`fell_back`) and marks each (`fell_back_from`). The input key follows what
  ran, so the fallen-back pack and the real one never pass for each other. A
  class's own upscaler, or a tool that is here but wrong, still refuses.
- `enhance textures build`: the world textures padded as `wrap` because no
  dump recorded an address mode for them are an encode note now: `--notes`
  names each, entries left out of the pack are no longer counted, and the
  texture-pack doc says why `wrap` stays the fallback (a trace span reading
  "once" does not prove a texture can clamp).
- `enhance hud`: a redrawn font glyph's ink keeps the clear space the stock
  glyph's ink had to its slot's left and right edges, so it no longer
  reaches the edge, where the neighbour's quad picked it up as a speck at
  render scale 2 and 3. `[enhance.hud] font_gap` caps the kept space per
  side in stock texels (`0` is the old fit, the whole slot); with no key all
  of it is kept, and a note names the key when that shrinks glyphs more
  than 8%. With `font_margin` and no `font_gap` the fit is unchanged.

### Fixed
- `xbr wt new` clones a game's gen key (`gen.key.json`, beside
  `pipeline.gen`) with gen. Without it `bench build` in the worktree saw
  gen as stale and wanted a regeneration.
- `xbr wt new` links `bench-logs` in every game repo, also when the main
  checkout keeps it as a real folder and not as a link to a
  shared store. Before, only an untracked symlink was re-made,
  so a worktree's runs landed in a folder of their own. A game with
  `[bench]` and no `bench-logs` in its main checkout gets a warning.
- The new-game `config.default.toml` now holds every key the toolkit
  reads at its default, as its header says: the number keys
  `render.ao_strength` (1.5), `render.ao_radius` (20.0) and
  `overlay.ui_scale` (1.0) were missing. The defaults test reads the
  toolkit's float keys too, and doctor treats `20` and `20.0` as the same
  value.
- `enhance preview`: a `dering` rule now clamps a crop smaller than the
  texture, and a dering render and a plain one of the same crop are cached
  apart, as are renders of two `cell` sizes. Before, the crop's padded
  window ran without the clamp, and the cache could hand back the other
  render. The preview still pads without the `seams` aprons, so next to a
  seamed edge it can differ from the build.
- `bench golden` on a native Windows host (`BENCH_HOST_OS=windows`): the
  hdd seeds and pad script files now go by scp, sent again only when
  their sha256 changes, and `run_game.ps1` boots each run on its own copy
  of the seed and resolves `@seed:` pad scripts. Before, they went by
  rsync with a POSIX shell command, which cmd.exe refused, so a golden
  with a seed could not run there.

## [0.22.0] - 2026-11-07

### Added
- The game README standard (`docs/readme.md`): one player-first
  README for every game repo, in a fixed section order, with the parts that
  restate `game.toml` (the wizard downloads, the supported release, the
  wizard's options) between `<!-- xbr:readme:NAME -->` marks, a mods table
  (each mod's menu name, page, effect and default, from the build's
  descriptor dump) with an on/off pair or an origin note per mod, settings
  named only as the in-game menu shows them, the image rules and a
  checklist. `templates/readme/` holds the skeleton and a GitHub
  issue form (`.github/ISSUE_TEMPLATE/bug_report.yml`, `config.yml`) with
  `@TOKEN@` slots. No command uses them yet: `<slug> readme` is planned.
- Port names (`[pipeline] names`, `docs/names.md`): the hand-written
  code and seeds name the functions, globals and values they use, and the CLI
  resolves the names per release. `analyze` and `recomp` pick the map for the
  dump in `game_files` by its fingerprint, write `gen/recomp_names.h`
  (`XBR_FN`, `XBR_GEN`, `XBR_VA`, `XBR_VAL`, `XBR_HAVE`), resolve seeds by
  name and pass recomp `--names`. A name a release lacks leaves out the code
  under `#if XBR_HAVE(name)` (the plain one-name form only); any other use,
  and a name in `XBR_HAVE` that `names.toml` lacks, stops `analyze`,
  `recomp` and `build` by name. A dump a map lists by sha256 gets that map;
  a header-patched or data-modded reference keeps `names.toml`. The
  reference's generated code is unchanged. It needs a toolkit whose recomp
  takes `--names` with its `have` list.
- `match PATH`: a release map for another release of the game
  (`config/releases/<id>.toml`), from the release matcher. Each row records
  the reference address it came from (`ref`); rows a person marked
  `reviewed` are kept when it runs again, unless `names.toml` moved them.
- `features`: the shared toolkit features every game gets, and whether this
  one has them (the toolkit's code, the staging, the
  `packaging/config.default.toml` row and the README mods-table row); exits
  1 on a gap. `doctor` lists the same gaps, and `public audit` and `public
  export` refuse them. The first row is `present.shader`. The bench ship and
  the build-host pull now carry `shaders/`, so shader presets no longer show
  missing on bench runs, and the scaffold's stock build turns the
  enhancements layer on.
- `enhance textures`: `inventory` and `estimate` over a game's archives and
  the runtime's texture dumps, joined on the texel hash (a dump alone is
  enough, so packs work for games with no archive reader); `export` to PNG;
  `build` an owner's texture pack with upscaler plugins, BC1/BC3 encoding
  and mip chains; `compare` the upscalers on the same crops; `pick` and
  `backend`. Textures are classed from the dump's `drawn_2d`, bump and
  render-target facts, and the owner's own rules outrank them. `package
  --texture-pack` and `--texture-preset` ship the pack. See
  `docs/texture-pack.md`. A pack is owner-generated and never published.
- `enhance hud --import` packs only the PNGs that changed, `--from-dumps`
  upscales from a run's dump with xBR and `--misses` reads the misses a run
  logged; an imported entry the index classes as world is kind world.
- Upscale services (`docs/upscale-service.md`): an upscaler on another
  machine, AUTOMATIC1111 or ComfyUI, and `enhance serve`, which serves any
  registered backend. Tokens come from an environment variable, are never
  stored and never cross plain http off loopback; serve binds loopback by
  default and caps bodies and images.
- `enhance preview`: a local page on 127.0.0.1 to pick upscalers, register a
  service, set coverage per class and rule, compare results on crops of
  real textures and save the config. Every route needs the session token.

### Changed
- `benchdb plan` and `clean`: a merged worktree dir (every checkout in it a
  clean linked worktree whose work is on its repo's integration branch, no
  stray git data, no live process or tracker item) passes the dirty and age
  guards without `--force-dirty` or `--force-young`. Its notes and scripts
  are copied to `notes/<name>/` first.

## [0.21.0] - 2026-11-04

### Added
- `[system] languages` in `game.toml`: the languages a title's copy ships
  in. The CLI passes them to the toolkit as `XBOXRECOMP_LANGUAGES`, so the
  in-game menu's language setting offers only those; a dropped table is
  cleared at build time, and a toolkit too old to read it is refused with
  an error naming the `[toolkit]` pin. `package` rebuilds the stage when
  the list changes.
- `extract --collision`: a shaded collision view. Faces are shaded by
  direction and get crease and open-edge lines in their own mesh; F
  colours faces by their angle off flat or vertical (under 0.1, 2 and 10
  degrees, above, and slivers) and O makes them opaque. C, E, F and O are
  independent toggles that fade meshes and never touch `visible`, so the
  Scene dock's eye still wins. Lines and flat copies never become
  collision shapes.
- `saves list` and `saves import --from SRC`: a player's own saves from a
  folder or zip (another install, a console's or Cxbx-Reloaded's copy, the
  in-game menu's saves export) into the installed game. The save root is
  found by its layout; names follow the FATX rules the menu's zip checks;
  links are never followed. It refuses while the game (or the emulator
  whose disk the source is on) runs, backs the saves there up first as a
  menu saves zip in `config/exports/save-backups/`, stages each save and
  renames it in, skips saves already there unless `--replace`, and
  re-signs the files `[[saves.signed]]` names under the zero key.
  `--dry-run` and `--json` show the plan.
- `[saves]` in `game.toml`: `title_ids`, `signing`, `tdata` and
  `[[saves.signed]]` recipes, checked on load.
- The release gate: `[xbe] region`, `version`, `title` and
  `alt_title_ids` record the reference release (`fingerprint --toml` prints
  them, with the `sha256` as a comment and `alt_title_ids` commented out).
  A dump whose certificate title ID, region or version differs is another
  release (a listed `sha256` never is, a truncated dump claims none):
  the warning, `doctor`, `fingerprint` and the plan say "another release: PAL, version 2, where this port was made from
  NTSC-U, version 6" instead of "modded code", and the build wizard asks
  before building such a dump (or an unknown one); the plan's `xbe` gains
  `release`, `region`, `version`, `reference_release` and `other_release`;
  the `stamp_env` value ends in `release=<region>,v<version>` (plus
  `,id=0x<title id>` for another title ID). A failed `recomp` adds the
  dump's warning and the `fingerprint` command. The verdict values are
  unchanged; with neither `sha256` nor `sections`, such a dump
  is `unknown`.

### Changed
- `import` and `package` take a dump with another title ID as another
  release, with a warning, when one certificate's alternate title IDs name
  the other's title ID (both IDs of one publisher) or its title matches
  `[xbe] title` (else the game's name). Any other title is still refused.

## [0.20.0] - 2026-11-03

### Added
- `frames compact [--dry-run] [--jobs N] [--pins FILE]... [--no-pins] DIR...`
  (also `xbr frames compact`): turns kept frame dumps into lossless PNG,
  checked by decoding back, without clobbering. Alpha is kept unless it is
  0 everywhere; BMPs with another header than the 40-byte one, and files
  the game's reference text cites, stay BMP. `bench golden`, `golden run`
  and `hud-map capture` and `check` compact the frames they keep on their
  own; `--bmp-frames` (`XBR_FRAMES_BMP=1`) keeps BMP. Every frame reader
  takes both formats. `bench golden` and `golden run` warn when a git
  worktree's `bench-logs/` is a folder rather than a link to the shared
  store.
- `[[extract.collision_class]]`: names for collision surface classes (a
  value under a mask, a name and an optional debug colour). `extract
  --collision` names a matched class's node `col_<name>_0x<rrggbb>` and
  adds the name to `collision.json`. Names that are or end in a Godot
  import hint, and rows an earlier row covers, are errors. The stage scene now keeps the collision instance's
  children editable, so each class can be hidden in Godot's Scene dock,
  and `C` hides the collision glTF's top node, which leaves those
  per-class choices alone (they live in the stage's `.tscn`, so a rerun
  of the extract drops them).

### Changed
- `extract --collision` names the class nodes `col_0x<rrggbb>` (was
  `col_<rrggbb>`), also for a game with no `[[extract.collision_class]]`
  rows. Godot strips a name's trailing digits and `_` before it looks for
  an import hint, so a skipped class such as `col_rigid_000000` imported
  as a body; no hint ends in the `x`.

### Fixed
- `extract`: a texture mirrored on an axis whose UVs leave [0, 1] is
  written as a copy twice as long on that axis (image, then mirror image)
  with its UVs halved there, and repeats. Godot cannot mirror and keeps
  one wrap per material, so mirror on one axis with repeat on the other
  was listed as unsupported, and any mirror was drawn as plain repeat.
  A mirrored or clamped axis inside [0, 1] on a material that repeats is
  doubled the same way, so its edges no longer bleed the opposite edge
  in; two mirrors inside [0, 1] are written as clamp. The texture count
  includes the copies; a texture only read through copies is no longer
  written.
- The build wizard on Windows: a stock PC (ANSI code page cp1252, git's
  `core.autocrlf=true`) can build again. Every text file the CLI writes is
  UTF-8 (ruff's PLW1514 keeps it so) and the runner sets `PYTHONUTF8=1`,
  so a non-ASCII character no longer stops the hook scan with
  UnicodeEncodeError. Clones take `core.autocrlf=false`, an older CRLF
  clone is turned back to LF (resumable, files the player edited are left
  alone) and staged shader copies that differ only in line endings take
  the toolkit's bytes, so `package` no longer refuses
  `shaders/param-kinds.toml`. An unchanged `hook_functions.json` is no
  longer rewritten, so Retry no longer fails with "has local changes".
- `bench build` and `bench buildhost build` take `--stale-gen-ok` (and
  `bench all` passes it on) instead of handing it to cmake.
- A game with no `[package]` table imports (`<game> PATH`), cleans, and
  `doctor` names `build` as the next step rather than `package`.

## [0.19.0] - 2026-11-01

### Added
- `[pipeline] symbols`: a game's symbol map (`docs/symbols.md`). `names`
  writes its function names into functions.json, so recomp uses them as
  gen's identifiers, and runs with a map even without a Ghidra export.
  After `recomp`, the map's notes go in each function's doc block and its
  globals, fields and labels in trailing comments; a file whose bytes come
  out the same keeps its mtime. Hooks, seeds and the runtime stay keyed by
  address. A game without the key keeps its gen key and gen. Names the
  lifter or runtime use (C keywords, x86 registers, `_`, `g_`, `recomp_`,
  `sub_`/`loc_`) are refused.
- `extract --collision`: a stage's collision trees, the ones the game
  tests the player against and never draws, baked into
  `<name>_col.gltf` with one node per surface class, plus
  `collision.json`, so the walls and floors can be checked in Godot next
  to the render meshes. Stages name their roots with `collision`;
  `[extract] collision_skip` leaves out classes the game never tests.
- `extract --placements`: what each stage spawns at load (enemies, items,
  gimmicks, emitters, props), read from the tables named in
  `[[extract.placement_set]]` and drawn with the models in
  `[[extract.placement_model]]`, or a marker where none is known, into
  `<stage>_placements.gltf` and `placements.json` (each record's raw
  bytes too). The scene instances them as a `placements` node.
  `placement_world = "-y"` puts the game's half turn on that node, as its
  draw code does. A per-stage `placement_layers` table covers stages that
  load other layers than the set's own, and `--list` shows the layers
  each stage reads. Unreadable records are reported and skipped.
  Without either flag the output is unchanged.

### Changed
- `xbr new`'s `packaging/config.default.toml` gains the keys the toolkit's
  `blinx2-v0.12.0` release reads: `render.snap_2d`, `display.movie`,
  `display.overscan`, `display.hud_aspect`, `display.hud_margin` and
  `present.shader_lines` at their stock values, and `present.shader`,
  `present.profile` and `present.shader_lib` as commented lines (their stock
  is unset or `"none"`). doctor's `defaults:` line compares them too.
- That template also ships `[menu] enabled = true`, as every game does,
  while the toolkit's default stays off. doctor's `defaults:` line names a
  game that turns the menu off against the ports' value
  (`menu.enabled = false (new games true)`).

### Fixed
- `extract`: a texture that repeats on one axis and clamps on the other
  no longer smears its opposite edge across the surface in bands. Godot
  takes one repeat flag per material, so the clamped axis is now cut into
  the mesh at the edge texels; stages without such a texture come out
  byte for byte the same.

## [0.18.0] - 2026-10-31

### Added
- `extract`: Ninja's additive blend (source alpha, one) exports with the
  extra `xbr_blend=add`, and a tool script on each stage's glTF instance
  makes those materials additive in Godot, so glows draw as glows.
- `extract`: `[[extract.stage]]` roots take an optional transform (scale,
  translation) about the world origin in the game's axes, for mirrored
  copies such as a reflected sky or floor. A mirrored root can carry
  `backdrop = [r,g,b]`, an unlit box open on the mirror plane, so a
  reflection's open side shows the game's clear colour.
- `extract`: `[extract] textured_colour = "white"` colours textured and
  environment-mapped strips white, as a chunk drawer that ignores the
  material diffuse does; the default `"diffuse"` keeps stock output.
- `extract`: a per-stage `texture_alpha` table makes named textures
  translucent, for floors alpha-blended over a reflection. Names that
  match no texture are reported.

### Changed
- `bench`: the `RECOMP_HDD_DIR` comment names the toolkit's per-title
  default disk.

### Fixed
- `extract`: an opacity of 1 no longer forces BLEND, and accessor bounds
  come from the stored float32 values.

## [0.17.0] - 2026-10-30

### Added
- `extract`: the owner's stages, from the game's own XBE sections, as a
  local Godot 4 project (glTF models with decoded textures, one scene per
  stage). The game's constants come from its `[extract]` table. Texture
  wraps Godot can show, sphere-map UVs for environment-mapped strips,
  translucent floors, and a `report.json` per stage and `report.txt` per
  run listing what is approximated. Nothing it writes is shared.
- `hud-map`: capture, propose, review, emit and check the per-game HUD
  anchor table that the toolkit's HUD layer reads, from a mapping capture.
- `[mods] hook_functions`: mods hook recompiled functions through slots
  the generated code declares. `hooks` (and analyze's hooks stage) resolve
  them by VA or `sig:` into `config/hook_functions.json`, and recomp wraps
  each one and writes `gen/recomp_hook_slots.c`. An empty list leaves the
  generated code byte-identical.
- `enhance hud` reads textures from a game's own archives through a
  manifest-declared hook script, and the pack writer streams its payloads,
  so packs of several GB fit.
- `golden check` fails a run whose `[ENHANCE] mods=` token names a mod at
  work; a stock run logs `mods=none`, and a toolkit without the token logs
  no line, which stays stock.

### Changed
- New games build the dsp56300 APU JIT by default, from one shared
  tarball cache instead of a download per tree.
- `new` writes `[storage] ram_cache = true` in the game's
  `config.default.toml`: the cache partition in memory, the toolkit's
  default for every game from blinx2-v0.10.0.
  doctor no longer reports it as drift.

### Fixed
- `bench` on a Windows host takes the PC's one lock, `D:/xbr/.bench-lock`
  (`PC_LOCK`, also benchdb's), whatever `BENCH_DIR` or `BENCH_BUILD_DIR`
  names or which drive they are on. Only an explicit `BENCH_LOCK` or
  `BENCH_BUILD_LOCK` moves it, and when the run host is the build host an
  explicit `BENCH_LOCK` is the build lock too. A scratch `BENCH_DIR` used
  to put the lock beside itself, so its runs ran alongside other
  sessions'. A run's leftover-task sweep now removes only a
  task whose run is gone: each task carries its run's lock text, and an
  older CLI's task goes only once it has stopped. A drive root
  (`BENCH_DIR=D:/`) is refused with a clear error.
  Rollout: a game pinned to an older CLI still takes the private lock and
  still sweeps every `xbr-bench-*` task, live or not. Move every game's
  `[cli]` pin to this release together; until then, set
  `BENCH_LOCK=D:/xbr/.bench-lock` by hand in the command's environment.

## [0.16.0] - 2026-10-29

### Added
- The macOS app ships the licences of the dylibs it bundles: each one's
  Homebrew keg licence (and NOTICE) in `Resources/LICENSES`, SDL's
  vendored yuv2rgb BSD-3-Clause notice, and `BUNDLED-LIBRARIES.md` with
  their versions. The build stops when a bundled dylib has no licence,
  two kegs share a formula, a name would clash or the toolkit did not
  stage librashader's MPL text.
- benchdb's `[pending]` table (or `plan --states FILE`): a citation pins a
  run only while the work it belongs to is open. Each citation is matched
  to the tracker items and OpenSpec changes of its table row, list item
  or paragraph, its headings and its file's path; one that maps to no item
  keeps pinning. `golden.json` always pins. `[clean] guard_hours` gives
  unpinned passing runs a shorter age (the runs root keeps 24 hours at
  least), and `plan --frames` plans only the frame dumps of passed runs.

### Changed
- A passing `golden run` or `bench golden` drops its frame dumps, since a
  clean pass needs none to diagnose it (`--keep-frames` or
  `BENCH_KEEP_FRAMES` keeps them). A pass with known divergences keeps
  the images its check read, and a failure keeps all.

### Fixed
- The Windows installer's finish page shows its whole text: the install
  folder, the saves path and the private-copy notice each sit on their
  own line, wrapped at spaces, also at 150% scaling.

## [0.15.0] - 2026-10-29

### Added
- Packages and patches carry a game's present shaders: the `shaders/`
  tree (the slang presets and librashader's licence) and the librashader
  library that the build put beside the exe. On macOS `shaders/` goes to
  `Resources/` and the dylib to `Frameworks/`; on Windows and SteamOS both
  sit beside the exe. A build without them ships neither. They are part
  of the stage key, so a changed preset restages the package.
- `present.shader` is a built-in stock key (stock `none`): a golden run
  with a present shader on fails the stock check.

### Fixed
- SteamOS patches built on a Windows build host name their tar entries
  with `/`. With `\` every file two folders deep was left out of the
  patch.

## [0.14.0] - 2026-10-28

### Added
- A native Windows build host: with `BENCH_BUILD_HOST` (and
  `BENCH_BUILD_DIR`), bench commands build the Windows exe on that PC under
  its own lock instead of cross-building on the Mac, then pull it and check
  its sha256. The game, toolkit and CLI travel as git bundles, and gen/
  only when its digest moved. `bench buildhost build` and
  `bench buildhost run ARGS [--pull REL]` drive it directly.

### Fixed
- `build` reconfigures a configured tree (a new pool depth, or extra cmake
  args) with `-S` as well as `-B`. With `-B` alone CMake took the working
  directory as the source tree, so a build run from anywhere but the game
  root failed there: BLiNX 1's first build on the PC build host, which runs
  the CLI from its ssh home, stopped there: that home "does not appear to
  contain CMakeLists.txt". The bench host's `build.sh` and `tests.sh`
  name `-S .` on their reconfigures too.

## [0.13.0] - 2026-10-28

### Added
- A golden scenario can boot on a seeded hdd: `RECOMP_HDD_DIR=@seed:PATH`
  in its env names an hdd tree under the game root (private and gitignored,
  like the reference frames). `golden run` copies it into the run's `hdd/`
  and points `RECOMP_SAVE_DIR` at the copy's `UDATA/`. `bench golden`
  rsyncs it once to the host's `<base>/golden-seeds/PATH`, and
  `run_game.sh` copies it into each run and deletes the copy however the
  run ends. A missing seed stops both before any run. Every seed path is
  checked first: relative, no `..`, inside the game root and outside the
  game files, with a `UDATA/` and no symlinks.
- `dump_slack` takes `[before, after]` as well as one flip count, for a
  host that reaches an anchored frame only early or only late.
- Flip-timed pad scripts in golden scenarios (`f<flip>` steps, from the
  toolkit's pad recorder). `load_golden` parses every scenario's script
  with the runtime's grammar (decimal only, stick values `lx=<v>` and the
  like) and refuses an unknown button.
- `golden play SCEN --record FILE`: plays the scenario's boot in a window,
  with the keyboard and the host's sound, on a copy of its hdd seed (never
  the player's own saves) under the Mac run lock, and records the pads.
  `--no-script` starts at the title.
- `golden pad FILE [--from F] [--to F] [--shift N]`: turns a recording
  into a scenario's pad script.
- A scenario can name its script as a file, `RECOMP_DEBUG=pad_script=@PATH`
  (or the older `RECOMP_PAD_SCRIPT=@PATH`), with PATH under the game root
  and kept private like a seed. `bench golden` ships it to the host's
  `golden-seeds/PATH`, and `run_game.sh` hands Wine the copy as a `Z:`
  path. A path that is absolute, starts with `~` or leaves the root is
  refused at load.
- `NOREF`: a frame with no reference yet is INCOMPLETE, never a pass, and
  the run still dumps it so `golden reference` can record one.
- `golden check` compares the runtime's `PAD: script of N step(s)` with
  the CLI's count of the scenario's script. A different count FAILs, and
  a missing line is INCOMPLETE.
- `--backend` on `golden dumpat`, `frames` and `pulls`: frames that
  `skip_backends` leaves out are no longer dumped, pulled or waited for.
  `golden run` and `bench golden` (d3d11) plan per backend.

### Changed
- `menu.enabled` and `overlay.stats` are built-in stock keys (stock `off`):
  the golden check fails a run with the in-game menu or the stats strip on
  without any `game.toml` row, and `golden.enhance_stock` rows for them are
  refused.
- A golden run with no seed gets an empty `hdd/` of its own, removed after,
  instead of the runtime's default hdd root (the player's own disk), unless
  the scenario sets a plain `RECOMP_HDD_DIR`. `golden play` does the same.
- The input pins that `golden play` drops come from `game.toml`
  (`[input] play_unset`). The CLI keeps only `RECOMP_HEADLESS`.
- The pace check judges a run against the references of its own backend
  (a label of `metal` or `metal-...`), or all of them when none of those is
  paced. A frame that paces differently per backend is no longer a
  mismatch against the other backend's reference.

### Fixed
- benchdb records builds from every host and verb. A top-level `host` key
  in `benchdb.toml` names the writer's host; its records go to that host's
  inbox (a relative inbox is relative to the config). `all` times its
  recomp. Ingest fills the build host of older runs from their shipped,
  built-on and synced lines, and leaves an unknown name empty.

## [0.12.0] - 2026-10-24

### Added
- Native Windows bench hosts (`BENCH_HOST_OS=windows`) for `bench golden`
  and `bench run`: the controller ships the exe and changed runtime files
  over ssh to a per-run directory and drives the game through PowerShell
  (`bench/host/windows/`). The host's lock, `.bench-lock` beside
  `BENCH_DIR` by default, records the holder's pid and start time; a lock
  whose holder is gone is taken over in place, and that run's game is
  ended. The D3D11 shader cache lives at `<base>/shader-cache`, so it stays
  warm across runs.
- `known_divergence` on a golden frame: a host-scoped, known difference
  (with the item that tracks it) reads KNOWN on that host instead of FAIL.
  It applies only to an ordinary outside-limits compare; a size mismatch,
  a missing reference or a gross failure stays FAIL. A scenario whose only
  failures are KNOWN reads `pass-with-known`, never `pass`, and keeps its
  frames through every prune. The public export drops these entries.
- `golden-sessions.tsv` lines end with the host's OS (`host=posix` or
  `host=windows`).

### Changed
- `recomp` passes `--back-edge-yield` when the toolkit's recomp defines it
  (upstream xboxrecomp v0.16.0 and the fork after its v0.16 merge). There
  the flag is off by default. Without it a loop back edge no longer checks
  the guest scheduler, and a guest thread spinning on another's store holds
  the one guest CPU. The fork's toolkits before that merge yield with no flag
  and get none, so their `gen/` is unchanged.

### Fixed
- `bench run` no longer records `flips: 0` for a run without the flip
  trace. `run-info.txt` falls back to the D3D11 backend's last
  `[d3d11] present #N` line (logged at the first present and every
  300th) and marks the
  count as a floor (`at least`). `bench run` now prints the run's flips/s.
  Under `min_flips`, a floor count within 299 of the minimum is
  INCONCLUSIVE; one further below fails as before.

## [0.11.0] - 2026-10-21

### Added
- `[toolchain] sdl3` in `game.toml`: the SDL3 release a game's toolkit is
  tested against. `pins refresh` pins its GitHub source tarball
  (`SDL3-<ver>.tar.gz`) under `sdl3` in `setup-pins.json`; a game without
  the key gets the same file as before.
- `doctor` on macOS prints an `sdl3:` line with the installed version
  (`pkg-config`, else Homebrew's keg) and the pin, and a warning when the
  installed major.minor is older. It never blocks the macos target.

### Changed
- `golden run` sets `SDL_AUDIO_DRIVER=dummy` (SDL3's name) as well as
  `SDL_AUDIODRIVER=dummy`, so a run stays silent on toolkits on either SDL.
  The old name goes once no game pins an SDL2 toolkit.
- `docs/porting.md` installs `sdl3` and names `SDL_AUDIO_DRIVER`.

## [0.10.1] - 2026-10-21

### Fixed
- `package` and `setup` move a toolkit clone this CLI made to the game's
  `[toolkit]` pin when an update moved it. Before, setup ran only for a
  missing toolkit, so an updated game was built against the toolkit its
  first setup cloned and could fail to compile. `doctor` reports such a
  clone as a problem (`toolkit not at the pin`). A developer's own
  checkout (no pin mark) is still left alone.
- A failed step prints the compiler's, linker's and Ninja's error lines
  before the log's last lines, and the wizard's failure excerpt leads with
  them: a compile with several errors no longer scrolls them out of view.

## [0.10.0] - 2026-10-21

### Added
- `public export --fresh-root OLD [--drop-tags]`: an approved history
  rewrite. The round's commit is a root replacing the public tip OLD, and
  a one-time allowance lets the guard pass exactly that push (and the
  listed tag deletes); the next plain export removes it.
- `public pr NAME [REF]`: a fork's upstream PR branch, audited commit by
  commit and put in `refs/public-pr/NAME`. The guard lets only it reach
  `pr/NAME`, rebased or deleted.
- `xbr new` writes `packaging/config.default.toml` with the toolkit's
  option defaults at the toolkit branch it pins (`[render]`, `[display]`
  and `[present]`, with `present.pacing = "sleep"`), so a new game no
  longer starts from another game's copy and its drift. The template is
  the one place the CLI holds those defaults.
- doctor's `defaults:` line names the keys a game's `config.default.toml`
  sets to another value than the toolkit's defaults (a note, never a
  problem).

### Changed
- The build wizard: a fresh build can tick several platforms (the shared
  work runs once, then one package run per platform); Welcome shows its
  statements as tiles with tooltips and Fresh and Update as two large
  tiles; the credits open from a footer button on every page; player
  errors keep their words, other errors point to the log with Copy error,
  Copy log path and Open the log folder.
- The `.gitignore` baseline anchors its top-level lines (`/build-*/`,
  `/external`), so a spec named `build-x` or a `src/external/` stays
  tracked, and matches the dump, `.venv*`, `third_party`, `external` and
  `bench-logs` without a trailing slash, so a worktree's symlinks are
  ignored. Existing games see the drift in doctor, and `public audit` and
  `export` fail on it until the game's `.gitignore` and
  `scripts/test_gitignore.py` take the new lines.
- The refusal list takes `third_party`, `external` and `.venv*` at the top,
  as folders or symlinks.
- The home-path checks (`public audit`, `scripts/audit-public.sh`) exempt
  a Wine prefix's own `drive_c/users/steamuser/` and `drive_c/users/public/`
  (also as `C:` and with backslashes) and GitHub's `github.com/users/`,
  which are no one's home; every other home path stays a hit, without
  case, in either separator. The script also checks drive-letter Windows
  paths, and prints a hit's line as committed. Path names get the
  built-in checks too.
- `doctor` on a plain clone of the public repo (HEAD on a public remote's
  branch) gives one note for the push guard instead of four problems; the
  maintainer's repo, `public audit` and `export` keep them.
- `public export` loads the rewrite file before fetching, and runs its
  `!fail` checks over the commit message too. `public audit` reads a tip
  that is not a fast-forward of its base whole only when an
  `--fresh-root` allowance approves it, and refuses it otherwise.
- `public init` writes the new guard: run it again in each maintainer repo.
  The guard needs git 2.31 or newer and refuses every push to the public
  repo on an older one.

### Fixed
- `bench run`, `pacing` and `all` start the game from the Windows
  package's `launch.env.default` (`<content>/launch.env.default.windows`),
  as the installed launchers do, with `BENCH_ENV` and a scenario's pins
  replacing its keys; the launcher-only keys (`LOG_KEEP`, `UMU_RUN`, ...)
  stay out. Without it the exe got no `RECOMP_PB_BACKEND`, fell
  back to the CPU rasteriser and looked hung. The bench warns when no
  backend is set. `golden` is unchanged: its scenarios pin their own env.
- `package` works on a game folder that is not a git repository, or a
  repo with no commits yet, and on a toolkit or CLI tree like that: the
  version names a digest of the tree's files (`cnogit<6>` or
  `cnocommit<6>` in place of the sha, always `-dirty`), the manifest's
  `sources` record it as `content`, and the README says which. It used to
  stop with a traceback after git's `fatal:` lines. A game folder inside
  another repo is named by its files, not that repo's commit. A real git
  error (dubious ownership, a corrupt repo) or an unreadable file stops
  package with git's message or the file's name. A normal repo's version
  is unchanged.
- `doctor` says "no commits yet" for a repo before its first commit, and
  for both modes how package names the tree.
- The `xbr new` `.gitignore` ignores `.xbr/`, the stage records of a
  folder outside git.
- The HUD pack's stage key names the CLI's source folder, so an installed
  CLI keys it too.

## [0.9.0] - 2026-10-18

### Added
- The standard game repo layout: `[public]` and `[layout]` in `game.toml`
  describe a game repo. `public init` installs a pre-push guard, `public
  export` builds the scrubbed public history as one commit on the public
  tip, and `public audit` checks it; refs move only after the audit
  passes. `doctor` reports the layout, and `xbr new` scaffolds a game repo
  with `checks.yml` and the `.gitignore` baseline.
- The build wizard asks for a Fresh build or an Update of an installed
  one; an update is planned against the install's manifest, so the HUD
  pack can be added, kept or cleared without rebuilding from the disc.
- `package --hud-pack`, `--keep-hud-pack` and `--clear-hud-pack`, a pack
  store for kept packs, and a strict `--patch-from`. Each manifest records
  the game tree it was built from.
- Compile jobs are sized from free memory and cores (`--jobs` overrides);
  `package`, `build` and the import refuse before starting when the disk
  is short. `doctor` reports memory, cores, disk and jobs; the wizard
  shows a "This computer" check, a Build jobs choice and Retry after a
  disk refusal.
- `fingerprint [PATH]`: the XBE's verdict from its sections' hashes
  (`[xbe.sections]`): known, header only, modded data or modded code.
  `--toml` prints the table for `game.toml`.
- `manifest.json` records `xbe` (`sha256`, `verdict`, `sections`), and
  `[package] stamp_env` names a `launch.env.default` key the bundle sets
  to the verdict, for the game to print at boot.
- `package --plan --json` reports `xbe`; the build wizard asks once before
  building modded code.
- `doctor` prints an `assets:` line against `[data] reference_files`.

### Changed
- A patch built from other game files, or one that would delete game
  files, is refused: `game_files/` is shared across versions, so a
  rollback could not bring them back.
- In export mode, `public export` and `public audit` exit 2 when the
  rewrite file is missing, instead of running with no rewrite rules; the
  range audit also runs the rewrite file's `!fail` checks over added
  lines.
- A modded or unknown dump only warns, in `import`, `analyze`, `build`,
  `all`, `package` and `doctor`. `manifest.json`'s `xbe` was the string
  `"unknown"` for an unlisted dump and absent otherwise.

## [0.8.0] - 2026-10-17

### Added
- Incremental `package`: each stage (import, generate, icon, compile, HUD
  pack, stage, wrap) records its inputs in `.git/xbr/`, and a run redoes
  only the stages whose inputs changed. `--verify` hashes every input.
  `--clean` drops the build trees and the stage, and `--clean=all` drops
  gen/ too.
- `package --plan [--json]` says what a run will do, each stage's reason,
  the time it will take, the bases it can patch from, and the output it
  predicts. `clean` frees the build folder (`--bundles`, `--build`,
  `--all`).
- Patches: `package` makes an update from the installed version (or from
  `--patch-from`) when it is under half the full bundle. SteamOS gets
  `install.sh patch`, Windows a versioned layout with `apply.exe` and
  rollback, and macOS a patch DMG with `apply.command`. Every applier
  checks the base first and changes nothing on a mismatch. See
  docs/bundle.md.
- Reproducible builds: the version and build times come from the commits
  (or `SOURCE_DATE_EPOCH`), and a non-stock build carries a `-o` options
  digest in its version.
- `[wizard] private`, and manifest schema 2 with the game tree's `source`
  and the `volatile` fields.
- The wizard keeps and updates its clone between releases, says what the
  build will make (an update or the full installer, with Change… and
  Rebuild everything), gives each update's apply step, and shows the
  build folder's size with Free space. Developers get `--source
  PATH[#REF]` and `--patch-from`.

### Changed
- A game whose stock build leaves the enhancements layer off reads no
  config file. Once a build exists, its CMake cache decides.

## [0.7.7] - 2026-10-17

### Changed
- The README is now for porters; the player's guide moved to
  docs/wizard.md, For players.

### Fixed
- The SteamOS bundle pins GE-Proton11-7 instead of GE-Proton11-9. Under
  11-9, winedevice crashes in hidclass.sys (`unimplemented function
  win32u.dll.__wine_send_input`), so winebus never starts and the game sees
  no controllers, in Desktop and Game Mode alike. 11-7 is the release the
  Proton benches and goldens run on. Updating downloads 11-7 once; the
  GE-Proton11-9 copy in compatibilitytools.d can then be deleted, and
  rolling back to an 11-9 bundle brings the missing controllers back.
- The SteamOS launcher pins its own sha256-checked umu and Proton: a
  `PROTONPATH` in the bundle's `launch.env.default` no longer overrides the
  pin (only the environment or `config/launch.env` do), so umu stops
  querying GitHub on every launch. A second launch while the game is
  starting or running says so instead of starting twice, and the
  runtime-update marker is cleared when the runtime is absent, so the
  "Checking the Steam Linux Runtime" notice shows once.

## [0.7.6] - 2026-10-16

### Added
- `doctor` names the toolkit's features (env table, enhancements, D3D11,
  Metal, spin waits) and what it lacks; `doctor --json` gives them as
  `toolkit_features`.

### Changed
- A game can pin upstream xboxrecomp (`sp00nznet/xboxrecomp`) instead of
  the fork. When the toolkit's recomp has no `--spin-waits`, `recomp`
  leaves the flag out with one warning, so `gen/` is what the toolkit's
  own commands give.
- When the toolkit at the pin has no enhancements layer, the wizard leaves
  out the options that set a `config.toml` key, which nothing would read,
  and `wizard config --json` lists them under `omitted` with the reason.
  The config's new `reads_config` key says whether the build reads
  `config.toml`; when false, the Options page says the game has no
  settings file instead of pointing at it. `wizard config` and
  `wizard build` now read the toolkit at its pin, so they need the toolkit
  checkout or the network, for a game on the fork too.
- The README links Burnout 3 to its releases at apexJCL/burnout3-recomp.
- `golden` treats `render.aniso` as a non-stock key, so goldens run with
  anisotropic filtering off, and the manifest lists it as a toolkit
  enhancement key.
- README text can depend on the toolkit: a line holding only
  `@if enhance@` or `@if !enhance@` opens a block that `@endif@` closes, in
  `README.txt.in`, `README.intro` and any `README.part`. The first is kept
  when the toolkit at the pin has the enhancements layer, the second when
  it has none (docs/manifest.md, "Capability blocks"). A game on the fork
  gets the same README as before.
- The release workflow `xbr new` writes edits and publishes only a draft
  the workflow made. A release a maintainer made by hand, or one already
  published, keeps its title, notes, pre-release mark and draft state; the
  job attaches the assets only when the release has none of them, and
  otherwise uploads nothing and names the clashing files. It creates a
  release only when gh says there is none; any other error stops the job.
  Games made before this version copy the new workflow from the template.

### Fixed
- `build` and `package` configure a build tree afresh when its cache names
  another toolkit than the current one (a move between the upstream and
  fork pins, or a new `XBOXRECOMP_DIR`), and say so in one line. The tree
  kept the old toolkit, so `build macos` linked the fork's `gen/` against
  upstream libraries and failed on an undefined `g_xbox_spin_sleep`.
- On a toolkit pin with no enhancements layer, `package` no longer tells
  players about files the game does not read. It stages no
  `config.default.toml` (a game needs none), README.txt no longer says the
  game makes `config.toml` or lists the options, and the SteamOS section
  drops the gamescope scaling and key binding text. `--hud-pack` and
  `--seed-config` are refused before the build. A developer's own toolkit
  checkout (no pin mark, or `XBOXRECOMP_DIR`) answers from its working
  tree, offline, as that is what gets built. A clone made by setup is
  checked at the pin with the wizard's check, from the clone's history;
  that needs the network only when the clone lacks the pinned commit or
  there is no toolkit yet (when setup needs it anyway). Each pin is read
  once per run.

## [0.7.5] - 2026-10-15

### Added
- A plain README with a Getting started for players.
- `CHANGELOG.md`, and `scripts/release-notes.py` to print one version's
  notes for its GitHub release.
- `xbr new` writes a starter `CHANGELOG.md`.

### Changed
- The release workflow `xbr new` writes publishes the release with the
  tag's `CHANGELOG.md` section as its notes, once all assets are
  attached, marks `-rc.` tags as pre-releases, and stops before building
  when the tag has no notes.

## [0.7.4] - 2026-10-15

### Added
- The wizard's Building page lists the build's parts in order, each with
  its own state, progress, clock and log; Details keeps the combined log.
- The wizard asks for an output folder (beside the wizard by default),
  checks it can write there and has the space, and passes it to `package`.
- When a build fails, the wizard shows the step, its exit status, an
  excerpt of the log and the log folder.
- The font hint on the Options page appears only while the font the HUD
  pack needs is missing (`xbr wizard font` does the lookup).
- Credits for the game, the CLI, the toolkit and the third-party projects
  (`[[wizard.credit]]`), and a `NOTICES.txt` with their licences in every
  wizard archive.
- Every wizard binary carries a gamepad icon, so `[wizard] icon` is now
  optional.

### Changed
- `package --plain` prints a heartbeat after 20 seconds of silence and
  writes step logs as it goes, so a long recompile no longer looks stuck.
- Stopping a build asks for confirmation and says what a re-run reuses.
- Links that open the browser are marked as external.

### Fixed
- The leak check before a public push also catches Windows paths and
  JSON-escaped paths.
- `bench` no longer copies the CLI's ignored caches (the wizard's Go
  module cache) to the bench host, where the sync failed.

## [0.7.3] - 2026-10-15

### Fixed
- `package windows` now completes on a Windows host: the host name lookup
  works there, the installer finds its files, and the installer's space
  estimate includes the game files that setup copies.

## [0.7.2] - 2026-10-15

### Added
- `[wizard]` options can be a `range` (a slider with a label per value)
  and carry a `hint` and a `hint_link`.

### Changed
- The wizard's pages are written for players rather than developers: a
  step bar, a Welcome page that says what the wizard downloads and sends,
  and a Checks page with one plain row per dependency, fix buttons and a
  log that opens on demand.
- The update check waits until the player leaves the Welcome page and
  honours its checkbox.
- Light mode uses darker status colours, for readable contrast.
- Homebrew runs with analytics off.

### Fixed
- Links open on Windows.

## [0.7.1] - 2026-10-15

### Added
- `xbr new` finds D3D's fence wait in the dump and writes the game's
  fence-mirror line, so a fresh scaffold no longer hangs at its first
  fence wait.

## [0.7.0] - 2026-10-15

### Added
- The player build wizard: a generic desktop app that a game configures
  through a `[wizard]` table in `game.toml` and publishes, one download
  per platform, that turns a player's own dump into an installable build.
- `xbr wizard config`, `wizard build` and `wizard check` to configure,
  build reproducibly and gate the wizard.
- `doctor --json`, `package --seed-config` (the chosen options become the
  first install's settings) and `pins refresh --wizard`.
- `xbr new` writes a release workflow that builds the wizard on a tag.

### Changed
- New games disassemble every code section by default
  (`text_only = false`), so calls into the XDK libraries are no longer
  stubs. Games that set the key keep their behaviour.

## [0.6.7] - 2026-10-14

### Changed
- `xbr new` lists both the Windows and macOS build targets when the
  toolkit's template supports the Mac, and the Mac builds natively.

## [0.6.6] - 2026-10-14

### Added
- `xbr new --xbe` accepts a disc image or a dump folder as well as
  `default.xbe`.

### Changed
- The SteamOS README's Controls section says where the bindings live and
  recommends the Gamepad template on the Steam Deck.
- `bench integrate` keeps the mouse off, as the goldens do.

### Fixed
- The quick start's `new` then `import` no longer rejects every dump for a
  wrong title ID.
- `xbr --help` works outside a game and says how to start one.

## [0.6.5] - 2026-10-13

### Added
- A game that ships sleep-based frame pacing gets a note in its bundle
  README and in `package`'s output on how to switch back to the
  console-original pacing.

### Fixed
- A defaults file that is not valid UTF-8 gives a warning instead of a
  traceback.

## [0.6.4] - 2026-10-13

### Added
- `bench` runs the toolkit's audio voice tests (`apu_voice_mask`,
  `apu_voice_lock`) under Proton.

## [0.6.3] - 2026-10-12

### Added
- `[enhance.hud]` keys `font_margin`, `font_stretch` and
  `font_full_height` to fine-tune the re-rendered font atlas.

### Changed
- The font atlas uses one proportional scale for the whole font, so text
  has an even weight, and descenders stay on the baseline.

## [0.6.2] - 2026-10-12

### Added
- Golden anchors can start after another anchor (`"after"`), so a chain
  of screens is found at any pace.
- A golden frame can set a `verdict_window` for screens that animate on
  their own clock.

### Fixed
- Unknown or cyclic anchor chains are reported when the golden file
  loads, not mid-run.

## [0.6.1] - 2026-10-12

### Fixed
- The SteamOS launcher tells the game when it runs under gamescope, so
  Steam's scaling filter (FSR) works in Game Mode.

## [0.6.0] - 2026-10-11

### Added
- `<game> import PATH` builds `game_files/` from a disc image (`.iso`,
  `.xiso`) or an extracted folder in one step, with `--check` and `--link`.
- `package <target> --dump PATH`, and `<game> PATH` as its shorthand.

## [0.5.1] - 2026-10-11

### Fixed
- The SteamOS installer installs the bundle's subdirectories, so a HUD
  pack reaches the installed game, and repairs a damaged install.
- The Windows installer removes a HUD pack left by an earlier install.

## [0.5.0] - 2026-10-11

### Changed
- Games ship their stock settings as `config.default.toml` and players
  keep only their own changes in `config/config.toml`, so new settings
  reach existing installs. A game that still ships
  `enhance.toml.default` is told to rename it.
- The README is a short reference; the long form moved to `docs/`.

## [0.4.0] - 2026-10-11

### Added
- Version 2 HUD packs: art, font and text can be switched off separately,
  text is encoded at 2x as BC3, and text is taken from the game's language
  archives. Version 1 packs still load.

## [0.3.1] - 2026-10-11

### Added
- `enhance hud` also replaces pre-rendered text kept in MIXF/XPR0
  containers, such as mission objectives.

## [0.3.0] - 2026-10-10

### Added
- `xbr enhance hud` makes a private, upscaled HUD texture pack from the
  owner's own dump, optionally re-rendering the font from a TrueType font
  the owner supplies.
- `package --hud-pack` adds that pack to a bundle.

## [0.2.0] - 2026-10-10

### Added
- `game.toml` can pin the CLI and the toolkit by release tag. With a
  commit as well, a tag that moved is refused rather than run.
- `pins refresh` reports the newest release for a tag pin, and `new`
  pins the release it runs from.

## [0.1.0] - 2026-10-10

### Added
- First release: the toolchain CLI extracted from BLiNX 2 as `xbr`, driven
  by a game's `game.toml`, so any game can use it.
- `new`, `setup`, `doctor`, `analyze`, `recomp`, `build`, `all` and
  `pins refresh` to start a game and build it.
- `package windows|steamos|macos` for private bundles, including a
  SteamOS installer that works on a stock Steam Deck.
- The bench and golden tools for testing under Proton and on the Mac.
- `scripts/audit-public.sh` for checking a push before it goes public.

[Unreleased]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.31.0...HEAD
[0.31.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.30.0...v0.31.0
[0.30.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.29.0...v0.30.0
[0.29.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.28.0...v0.29.0
[0.28.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.27.0...v0.28.0
[0.27.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.26.0...v0.27.0
[0.26.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.25.0...v0.26.0
[0.25.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.24.0...v0.25.0
[0.24.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.10.1...v0.11.0
[0.10.1]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.7.7...v0.8.0
[0.7.7]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.7.6...v0.7.7
[0.7.6]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.7.5...v0.7.6
[0.7.5]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.7.4...v0.7.5
[0.7.4]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.7.3...v0.7.4
[0.7.3]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.7.2...v0.7.3
[0.7.2]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.7.1...v0.7.2
[0.7.1]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.6.7...v0.7.0
[0.6.7]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.6.6...v0.6.7
[0.6.6]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.6.5...v0.6.6
[0.6.5]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.6.4...v0.6.5
[0.6.4]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.6.3...v0.6.4
[0.6.3]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.6.2...v0.6.3
[0.6.2]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/apexJCL/xboxrecomp-cli/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/apexJCL/xboxrecomp-cli/releases/tag/v0.1.0
