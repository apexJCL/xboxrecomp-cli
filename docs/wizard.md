# The build wizard

A player who owns the game downloads one small program from the game's
release page, points it at their disc image or dump folder, picks a few
options and gets the game installed. The program is the **build wizard**:
a front end over the game's own CLI. It never builds anything itself; it
fetches what the CLI needs to start (uv, and git on Windows), clones the
game at the release tag, and runs `<game> package <target> --dump DUMP
--out OUT --plain` there, the same command a developer runs.

The wizard is generic Go in this repository's `wizard/` module. What makes
it one game's is a JSON config that `xbr wizard build` reads from
`game.toml`'s `[wizard]` table at a release tag and embeds in the binary.
A game without the table has no wizard.

Players: see [For players](#for-players).

## What the player sees

The wizard has two paths, chosen on Welcome and kept for the next run:

- **Fresh build**: the complete installer (`package --full`), for a
  first install, a new device or a start over. Its steps are Your game,
  Platforms, Options and Review, between Welcome and Building and Done.
- **Update build**: a small update for a device that already has a
  build made with the wizard (`package --patch-from`). Its steps are
  Device (which picks the platform too), Changes, Your game only when
  the build folder lacks the game files, and Review.

The window opens at 780 by 640 and lays the page out no narrower than
720 (a smaller window scrolls). Every page shares one frame: at the top
the game's icon and name over the path ("Play · Fresh build"), the
getting-ready chip and Get help; then a stepper (one segment per step,
filled up to the current one, with "Step n of m" for a reader who cannot
see the fills) and the page's heading. At the foot are Back, the credits
button and the moving-on button (Start, Next, Build, Quit), which Cancel
replaces while the build runs, with the wizard's version under it. The
theme follows the system's light or dark setting. Only the footer's
Next button, under each label it takes (Start on Welcome, Next, Build on
Summary, Quit on Done), is the darker blue (#1c5cab). Every other control and link
keeps the primary (#296ff6), including Try again, Install now, Apply on
this computer and Make a Fresh build instead. Cards, pills and the state
colours keep at least 4.5:1 contrast on both grounds. Light link text is
the exception: #296ff6 on white is 4.47:1. The developers' `--patch-from`
starts on Update with that build chosen.

There is no Checks page any more: getting ready (the tools, the game's
source code, then `<game> doctor --json`) starts when the player leaves
Welcome and runs while they pick the game. The chip in the header says
where it is: a spinner while it runs, "Your computer is ready", "One
thing needs you", or "Getting ready stopped".

1. **Welcome**: what the wizard does and what it never does, the path,
   and under "Folders and updates" (closed unless the output folder
   clashes) the build folder and the output folder (both changeable and
   remembered), the box for the newer-release check and, on a Mac, the
   unsigned-app note. What it never does
   is one row of three short statements (no game inside, downloads only
   what it needs, sends nothing), each with its own icon and an info
   glyph; the sentence behind each opens in a tip when the pointer is
   over it or the statement is tapped (a second tap closes a tapped one,
   for a touch screen such as the Steam Deck). The tip's box and words
   take the theme's overlay and text colours each time it is drawn, so
   they follow a light or dark switch; the dark overlay is a step above
   the cards, so a tip over one reads by its fill. The path is two cards in
   a row, each with a radio, an icon, its name and what it makes: one
   chosen at a time, framed in the theme's primary colour; none until the
   player picks or the settings remember one), and the line under them
   says what the chosen one makes. The check goes
   out only when the player leaves this page with the box ticked, so
   nothing is sent before they have seen it; a newer release shows as a
   note then. A build folder
   that already holds the wizard's clone gets a line under it, from the
   clone's mark alone ("Build folder found: BLiNX 2 v1 (1a2b3c4). This
   release will reuse it."); whether the clone is clean is checked at
   Checks.
2. **Getting ready** (no page of its own; its outcome shows on Your
   game, on Platforms and in the chip): uv (downloaded by sha256 when missing or older than 0.5.31),
   git (MinGit on Windows; the Command Line Tools on macOS, with Homebrew's
   installer offered for the libraries; the distribution's package hint on
   Linux), 15 GB free, then the clone at the tag and `<game> doctor --json`.
   The list of what the build depends on (build tools, game source, one
   row per target) is Platforms' "What was checked", closed until opened
   or until getting ready stops, with a line counting the downloads
   checked against their known checksums. The game
   files are the next page's, and the host's own lines (host, gen/, next)
   are information; both appear only in the raw log. The host's limits
   reach the page as each target's blockers, and a failed setup (no git,
   too little disk) as one "Getting ready" row. A failure the wizard has
   no plain words for says "Something went wrong while getting ready."
   and where `wizard.log` is, with Copy error, Copy log path and Open the
   log folder; the error's own words go to the log, never the row. Each
   row leads with an
   icon for what it is about: a platform row has a small original glyph
   for its kind of computer (a window, a laptop, a handheld; a monitor for
   a target the wizard does not know), not a vendor logo. The state's icon
   and colour sit with the status (green ready, amber needs something, red
   failed; darker shades on a light background). Each row opens to a plain explanation, its fix button and the CLI's own lines; a
   target `doctor` reports blockers for says what it needs there. The full
   output is in a collapsible log pane, whose last line turns red when the
   checks stop.
3. **Your game**: a drop zone for the disc image or folder (dropped on
   the window, or picked with "Choose a disc image" and "Choose a
   folder", or typed). A path that does not exist, a folder without
   `default.xbe` or a compressed archive (`.7z`, `.zip`, `.rar`, `.tar`,
   `.gz`: "Unpack it first") is refused in plain words under it. Once
   the path passes, the "Your game checked" card lists what it is, that
   the space is enough and, while getting ready still runs, what it
   waits for ("Waiting for the build tools to finish downloading");
   then `package --plan --json` names the game and its release and Next
   waits until it has. A release or code the CLI warns about asks once
   per path. Next
   checks the free space for the build in the build folder and for the
   bundle (the game files and about 1 GB) in the output folder, as one
   sum when both are on one disk.
4. **Platforms**: one card per platform, each with its glyph, a sub-line
   (this computer, or copy it over after the build) and a pill (Ready,
   Needs the step above, Not on this computer). When something is
   missing, one notice above the cards names the first thing to fix
   ("One thing first: …") with its button; when getting ready stopped,
   the notice says so with Check again and Get help. The cards are for the
   targets `[wizard] targets` offers that this host can
   package (Windows and macOS natively; SteamOS on Linux, a Steam Deck
   included). On a fresh build each is a checkbox, this host's ticked
   first, and the last ticked one stays ticked: one run makes an
   installer for each. The prerequisites run once, then one `package`
   per platform in the config's order; the CLI reuses the import, the
   generated code and (Windows and SteamOS) the compile tree. A change to
   the hook slots or the port's names reruns only `hooks` and `recomp`
   (the plan's `generate` row lists them). The first build after the
   CLI update that brought these per-stage keys regenerates in full
   once: the generation key's layout changed.
   "Rebuild everything" cleans once a session: `--clean` goes on the
   first `package` run, and once a run has printed its `plan:` line (the
   CLI cleans before it) no later platform and no Retry cleans again; a
   run that stopped before that leaves the clean to the next. A platform
   that fails in its package stage lets the next run. One that fails to
   compile skips the later platforms on the same compile tree (Windows
   and SteamOS share one, macOS has its own), which would fail the same
   way, and lets the others run. A failure in a prerequisite, before the
   plan line (the toolkit fetch, a refused config or seed), in import,
   setup or generate, or a `refused: disk` stops the rest.
   The ticked platforms are saved as `targets` (a list; a single string
   reads as one). Update has no Platforms page: Device picks its one
   platform.
5. **Options**: one card, a row per option, and "Reset to recommended"
   beside the intro, which puts every option back to its default. One
   control per `[[wizard.option]]`: a checkbox for a
   bool, radio buttons for a choice of up to three values and a drop-down
   for more, a slider for a range with its value and label beside it
   and the labels of its two ends under it,
   and the option's hint and hint link under it. A link ends in an
   external-link glyph (Tabler, in the link's colour), which says the
   browser opens; the glyph is tappable too but takes no focus, so the
   link's words stay the one control. An option with `font_hint` asks
   `<game> wizard font --json` each time the page opens: while the
   game's font is missing, or the wizard cannot tell (no checks yet, a
   CLI pinned before the command), the sentence and the link show; once
   found they give way to "<font> is installed." in the success colour.
   A note at the foot names the chosen platform's `config.toml` (its
   data folder plus `config/config.toml`) for the settings the page
   leaves out; when the config has `reads_config` false (a toolkit that
   reads no `config.toml`), it says the game has no settings file instead.
   A choice whose `flag` is `--texture-preset` (the game's texture
   presets) gets an estimate under it, from the `textures` figures of
   `package --plan --json`: minutes and size per preset, "from the
   archives only" while no runtime dump fed the inventory, the upscalers
   not timed on this computer yet, or "not measured yet" before the first
   inventory. *Configure…*, enabled once the checks passed and the game
   files are chosen (a line says which one it waits for), runs
   `enhance preview --no-browser --exit-on-stdin-eof` and opens the
   address it prints in the browser; the session token stays out of the
   log. When the page writes `config/enhance-textures.toml` in the clone,
   "Saved:" shows and the estimate is asked again. Leaving Options or
   closing the wizard stops the page: `/quit` first, so it closes its
   files, then an interrupt and a kill, each after a grace; a second
   close waits for the first. The page's stdin is a pipe the wizard holds
   and never writes, so a wizard that crashes or is force-quit takes the
   page with it too. A note says the CNN upscalers need a
   tool the owner installs, while the built-in filters need nothing. A
   bundle carries one pack, so a preset takes the place of the HUD pack;
   a note under the HUD option says so. Summary and Build name the preset
   and the config's sha256 ("the game's defaults" with no config), and
   the build's checklist shows the textures stage with its estimate.
   *Device* (Update only, "Which build is on the device?") opens with a
   segmented switch of the platforms: the chosen one filled in the
   primary, and, once getting ready's report is in, the ones this
   computer cannot build disabled and the choice moved to one it can.
   Getting ready's notice ("One thing first" or "Getting ready stopped",
   with its buttons) sits under it. While getting ready runs, the page
   says what it waits for ("Waiting for the build tools to finish
   downloading; …") with the download's bar, and Next waits; its end
   asks the builds. A switch drops the build chosen and asks again
   (while getting ready runs it only drops it: the end asks), and a list for an earlier platform that comes late is dropped. The page
   lists, from
   `package T --full --plan --json`, this computer's install when the
   target is the host's own platform (the plan's `output.installed`,
   with its folder as the `--patch-from`), the bundles this folder made
   for the target (version and date; the `--patch-from` is the record's
   sha256 prefix), each a radio card, and "Not listed? Pick a file from
   the device…", a card that opens the system's file dialog for a
   `manifest.json` (where each platform keeps it is its sub-line; a
   picked file becomes its title; on SteamOS `./install.sh status`
   shows the update ID too). Each card shows its update ID (the first 8 hex of the
   manifest's sha256, which the appliers print), its tweaks ("Sharper
   HUD, 4x" or "no tweaks") and the update's size. A build that cannot
   take the update is shown disabled with the plan's reason in plain
   words, chosen by its `why_codes` (the data layout changed, the update
   would be most of the full installer, it was made from other game
   files, the update would remove game files). A build that is this
   version already stays pickable: its update can still change a tweak,
   and the Summary's plan says when nothing changed. The host's own
   install, or the one bundle made here, is chosen for the player.
   "Make a Fresh build instead" goes to the Fresh path, keeping the
   target and the folders: a quiet link under the cards, or the
   moving-on button when nothing is listed once getting ready ended.

   *Changes* (Update only, "What should the update change?") shows what
   the chosen build has as pills ("On the device now:", its version and
   its tweak or "no tweaks"), and in one card the
   options that are tweaks (`--hud-pack`, `--texture-preset`): ticked,
   or a preset chosen, makes a new one; unticked or off keeps the
   build's (`--keep-hud-pack`, `--keep-texture-pack`) or leaves none.
   Under a rule in the card, "Want the device back to how the game
   shipped?" with a quiet "Clear previous tweaks" button (shown only
   when the build has one; it reads "Keep previous tweaks" while on),
   which passes the clear flag of the build's pack (`--clear-hud-pack`,
   `--clear-texture-pack`) and unticks the others. The page asks the plan
   without the disc on every change: its `import.needed` decides
   whether Your game follows (a failed ask asks for the disc), and an
   answer a later ask overtook is dropped. The status is a line: a
   green one when the game is not needed, an amber one when the next
   page asks for it. A
   picked file's tweaks come from that plan's `output.base`, and the
   plan is asked again with the flags they call for. The page names the
   device's `config.toml`, which an update never changes; on the host's
   own platform a `textures.pack` line there that overrides the build's
   choice is named (the plan's `config_overrides`), and for another
   device a static note says the installer will tell.
6. **Review**: a list of Game (name, version and the dump), For (the
   platforms), Settings (the changed options, or "As shipped") and
   Finished game (the output folder), each with Change, which goes back
   to that step (Finished game opens the folder picker). Under
   "Advanced", the build's jobs and "Rebuild everything". Then from
   `package --plan --json`: on Fresh "Makes: the full
   installer" with its size (a line and a plan per platform when
   several are ticked, and a data folder line each). With several
   ticked, the plans' `disk` lists are summed per volume as one run
   writes them: the import, setup, generate and HUD stages once (the
   largest), a compile per tree, and staging and a bundle per platform;
   when that is more than is free, a line says to untick a platform or
   free space. A plan without a `disk` list (an older CLI) adds nothing,
   so the sum can be low, and each run's own disk check still refuses
   before it writes. On Update the build it updates (version
   and update ID), what it keeps and changes, the update's size, and how many game
   files it removes when it removes any: the list's rows on Update are
   Device (platform, version and update ID, or the file), Changes
   (Keeps / Changes), Your game only when the update needs it, and
   Finished update (the output folder), each with its Change, and the
   size and removals sit under the list. When the plan's output is `none` (the update cannot be made), the
   Summary says why, Build waits, and "Make a Fresh build instead" is
   offered. "Rebuild everything" passes `--clean` and asks the plan
   again. Under "Technical details", the wizard, release, CLI and
   toolkit versions, every command the build will run, and the plan's
   stages.
7. **Build**: a checklist of the build's parts, in order, under a
   heading per platform when several are ticked. The wizard
   knows its own commands (each prerequisite, such as `import` and
   `enhance hud`, then `package`); `package`'s row reads "Build the
   game" until its `plan:` line names the stages, which then take its
   place (an open log stays open on the first stage). A stage the plan
   did not name gets a row when it starts, one jumped over reads "not
   needed", and with no plan line the row becomes the first stage that
   starts, or stands for the whole command when none does. Each row has a glyph for its kind, the
   part in the player's words ("Translate the game's code" for
   `generate`), and its state as a glyph, a colour and words: waiting,
   running (a spinner, the CLI's step, its percentage or `[i/n]`, and
   the part's clock), done, failed or stopped with its time, not
   needed, or not run after a stop. The running row has a thin bar
   that pulses while its step prints no percentage. "Log" opens a
   row's own lines in place, selectable, with Copy; a failed row opens
   by itself with what it said. Above the rows, "Part 3 of 6 · 42% ·
   12:40 in all" and the overall bar tick every second; below them the
   Details pane still holds every line of the build together, with the
   CLI's heartbeat on its collapsed line. Cancel asks first ("Are you
   sure?", "Go back" or a red "Cancel Build", no default button; the
   dialog is 420 wide, narrower in a narrower window, and follows a
   resize), then stops the whole process tree. The next build reuses most of what
   finished: the dump, the tools, a finished `gen/` and every compiled
   object; the HUD pack and the staging are redone, and an interrupted
   recomp starts over.
8. **Done**: Back reads "Start over" and goes back to Welcome with every
   answer at its default (no path, the host's platform, no game files,
   the options' defaults, Automatic jobs), and the saved path, platforms
   and jobs forgotten; the folders, the update check's choice and
   getting ready's tools stay. A wizard opened with `--patch-from` keeps
   it, so Start over lands on the Update path with that build chosen
   again. Per platform made, a card: its glyph and "Your
   build is ready.", the bundle, "Open the folder", and its install step
   ("Install now" on the host's own target: the Windows setup program,
   the `.dmg`, or `install.sh` in a terminal). An update (a bundle named
   `-patch-from-`) gets its own page, "The update is ready": a green
   check with the device, the update ID and the size from Review's plan,
   then a "Put it on the device" card of numbered steps per platform
   (copy the folder and double-click `apply.exe` on Windows; copy the
   `.dmg` and double-click `apply.command` in it on a Mac; unpack the
   `.tar` and run `./install.sh` on SteamOS; [bundle.md](bundle.md)),
   the bundle, "Apply on this computer" when the update is for this
   computer's own install, and "Open the folder", and a line that the update refuses another build
   and changes nothing. Under it, the
   build folder's size and "Free space", which asks first and then runs
   `clean --bundles --build`: the compiled program and the kept bundles
   go, the game files, the translated code and the output folder stay,
   and the next build compiles again. With several platforms and a
   failure, each platform's end comes first (ready, stopped at a step,
   or not built), then the made ones, then the failure. When the build fails: a
   red line naming the part it stopped at, the checklist as it ended with the failed row open
   on what it said (its last lines, from the Python traceback when there
   is one, in a box that can be selected and copied), the "Stuck? Send
   a help report" card, whose Make a help report opens the help report
   (below), then "Back to review" and "Try again"
   ("Try again runs the build again and reuses most of what already
   finished."); the same goes to `wizard.log` in
   the settings folder. When `package` refused an update the plan
   expected (its `refused: CODE` line: the strict `--patch-from`, or a
   HUD pack it cannot keep), the failure page offers "Make a Fresh build
   instead". A cancelled
   build says the player stopped it and
   shows the checklist. Every outcome ends with the notice that the bundle
   is for the player's own computers only.

The chosen config options are written as a small `config.toml` (the seed)
and passed as `package --seed-config`; each installer copies it to the data
folder's `config/config.toml` only when that file does not exist and no
earlier version's `config/enhance.toml` does (the runtime renames that one
to `config.toml` only while `config.toml` is missing), so a player's own
settings are never replaced. Flag options (`--hud-pack`) are passed to
`package`; `--hud-pack` also runs `import DUMP` and `enhance hud` first.

The Windows installer and the SteamOS `install.sh` do the copy
themselves. The macOS bundle has no installer: the game's own launcher
script (`packaging/macos/<App>.in`, which `package macos` puts in the app)
must copy `Resources/config.seed.toml` the same way. BLiNX 2's
`packaging/macos/BLiNX2.in` is the model; a CLI template for that launcher
is a follow-up.

## For players

1. Open the game's **Releases** page and download the wizard for your
   computer: the file whose name ends in `windows-x64.zip`, `macos-arm64.zip`
   or `linux-x64.tar.gz` (`SHA256SUMS` on the same page is optional: it
   lets you verify the download).
2. Open it (below, for your computer).
3. The wizard says what it will do, then checks your computer and fetches
   or offers to install what is missing: the build tools (each download
   checked against a known checksum) and, on a Mac, Apple's Command Line
   Tools and Homebrew (its installer asks for your password). It sends
   nothing of yours; if you leave the box ticked, it asks the releases
   page once whether a newer wizard exists.
4. Point it at your game dump: a disc image, or the folder with
   `default.xbe` in it.
5. Choose the target (usually the computer you are on) and the game's
   options (render scale, fullscreen and the like).
6. Build. This takes a while: BLiNX 2 takes about 20 to 40 minutes on the
   computers it was timed on. Closing the window stops the build; a later
   build reuses most of the work.
7. Press **Install now**, or open the output folder and copy the
   **bundle** (the installable game the wizard made from your dump) to
   the computer you play on: on Windows a setup program; on a Mac a `.dmg`
   (drag the app to Applications); on a Steam Deck or Linux PC a `.tar` to
   unpack, then `./install.sh --steam` in a terminal opened in the
   unpacked folder, with Steam open (the bundle's README explains the
   rest).

You need about 15 GB free for the build folder, plus room for the bundle
(your game files and about 1 GB more). The wizard shows both folders on
its first page and lets you change them; the bundle lands in a `dist`
folder beside the wizard.

### Opening the wizard

**Windows.** Unzip and run `<game>-wizard.exe`. SmartScreen warns because
the program is not signed: click *More info*, then *Run anyway*. The setup
program the build makes warns the same way.

**macOS.** Unzip, then move `<game>-wizard.app` out of Downloads (into your
home folder, say) before opening it; opened in place, macOS runs it from a
temporary location and the bundle goes to the build folder instead. The
first time, macOS refuses to open it because it is not signed: close the
message, open *System Settings > Privacy & Security*, click *Open Anyway*
near the bottom and confirm. Do the same once for the game's app after
installing it.

**Linux and Steam Deck.** On the Deck, use Desktop Mode. Extract the
archive into a folder of its own, open a terminal there (Dolphin:
right-click > *Open Terminal Here*) and run `./<game>-wizard`
([The icon](#the-icon) has the lines for a menu entry). After the install
the game is in your Steam library; in Game Mode, pick the Gamepad template
in its controller settings.

### Logs

`wizard.log` is in the wizard's settings folder (`%APPDATA%\<game>-wizard`,
`~/Library/Application Support/<game>-wizard` or `~/.config/<game>-wizard`),
and the build's own logs are in `src/build-logs/` under the build folder;
a failed build's help report names the log and opens its folder. Any
other failure (a folder that
would not open, a setting that would not save) opens a box that says
something went wrong and where `wizard.log` is, with Copy error, Copy log
path, Open the log folder and Get help; the error's own words go to the
log and to Copy error. An error the wizard
wrote for the player (a dump folder with no `default.xbe`, too little
space for the bundle, an output folder inside the dump) shows its own
sentence in the box instead, over the same log path and buttons.

### Get help

Get help (the header, the stopped getting-ready card, the error box, and
the Failed page's "Make a help report") opens the help report as a page of
its own, "Get help with this build" on Building and Done or after a build stopped
("Get help" for an error box or any other page), in
the frame: no stepper, Get help disabled, the keyboard focus dropped,
and Back alone in the foot. Back returns to the page it covered
as that page is now: a build keeps running under the report, and Back
lands on Building, or on Done when the build ended meanwhile. Opened from
the error box, the box steps aside and comes back with Back; a second
box raised from inside the report remakes it for its error, and Back
shows both, the newer on top. The report is one text, built from what
the wizard already holds, asking the CLI nothing: the wizard, release,
CLI and toolkit pins; the computer (OS, arch, memory and what was free at
the check, cores); the path, platforms and the options that differ from
their defaults; how many downloads were checked; where it stopped (the
part, the platform, the exit status, the time in, the command and the
log, or getting ready's error, or the error box's), and the last lines in
a fenced block. Before it is shown, the home folder in the spellings
logs print it (either slash, doubled backslashes, MSYS's `/c/…`,
Windows' 8.3 short name) becomes `~`, the folder after any other
`Users` or `home` becomes `<user>`, the user, full and computer names
(three characters or more) become `<user>` and `<computer>`, e-mail
addresses `<email>` and 32 or more hex digits `<hash>`; it holds no file
of the game. The privacy line asks the player to read it before posting.
A report open when a build ends is remade with how it ended, and Save
as a file… writes the report as it is when its dialog answers.

Under the report are Copy report, Save as a file… and Open the log
folder, then a card per GitHub repo in the game's wizard config: the
game's (`release.repo`, not for a private game), "Compiling or playing
the game", and the CLI's (`cli.url`), "Downloads, translating or this
wizard". One is marked suggested by what went wrong: the game's when the
build stopped in its compile and link (the `build` stage's
`build <target> (<dir>)` step), or on Done over a build that was made,
since the next trouble is then the game itself. The CLI's is marked for
getting ready, the game files' check, `import`, `setup`, `generate`
(analyze, recomp), the `build` stage before its compile (the icon, the
dump's title check, the host refusals), `package`, a cancel, a running
build, an error box and any other page. With one repo, that one. A card opens the browser on that repo's new issue with the
title and the report filled in; the wizard itself posts and sends
nothing. A link longer than 8000 bytes (2000 on Windows, whose shell cuts
long links) carries a one-line body instead: the page says so first, and
every card then copies the report before the browser opens, for
pasting, with a note to paste it. Save as a file… waits for the system's
dialog off the window's loop, so a running build keeps drawing.
Attach the log, never the bundle or your game files. The messages and
their fixes: [troubleshooting.md](troubleshooting.md).

## Credits

The wizard credits the open-source projects it and the build rely on.
On every page, centred in the footer between Back and Next, an outline
button (no fill, a pink outline on light and dark) reads "♥️ Open-source"
and opens the list as a modal dialog, "Open-source credits":
two lines per project, the name as a link over its role and licence, then
"NOTICES.txt, which came with the wizard, holds each licence's full
text." The dialog is 560 by 520, smaller in a smaller window, and follows
a resize. Each link opens in the browser.

The CLI owns the list and its order (`credits.py`), and `wizard config`
puts it in the config as `credits`. My repos come first, then the
third-party projects:

1. the game's own repository (or repositories): its `[[wizard.credit]]`
   entries with `own = true`, in `game.toml`'s order;
2. xboxrecomp-cli, the toolkit fork and the toolkit's upstream;
3. the game's other `[[wizard.credit]]` entries (anything only the game
   uses, such as a font), in `game.toml`'s order. They lead the
   third-party projects rather than being sorted into them: the CLI's
   list is grouped by what uses each project, and a game's extra
   belongs to none of its groups;
4. the third-party projects the wizard and the build use directly: Go,
   Fyne, zenity, Tabler Icons; xemu, SDL, OpenSSL, libepoxy (in the
   game); Python, uv, Git, Homebrew, CMake, Ninja, llvm-mingw, NSIS,
   Capstone, pefile, umu-launcher (the build's tools).

A game that lists nothing gets the generic order, xboxrecomp-cli first.
A url is listed once, where it first comes in that order, so an entry
the game repeats is shown as the game wrote it. Transitive dependencies are not listed; their licences are in
NOTICES.txt. A config from a CLI older than the key has no `credits`, and
the wizard then shows its own short list (xboxrecomp-cli, Go, Fyne,
zenity, Tabler Icons).

## The build folder and the output folder

Everything the wizard fetches and builds goes in one folder, the **build
folder**, so deleting it removes all of it (the installed game and its
data folder are elsewhere):

| Path | What |
|---|---|
| `tools/uv/`, `tools/git/` | uv and MinGit when the host has none |
| `tools/uv-cache/`, `tools/python/` | uv's cache and the Python it installs (`UV_CACHE_DIR`, `UV_PYTHON_INSTALL_DIR` for every child) |
| `src/` | the clone at the tag, with its own `external/`, `.venv/`, build folders and `build-logs/` |

The clone is kept between releases, so a new release rebuilds only what
changed. The wizard marks it (`src/.git/xbr/wizard.json`: `origin`
`repo` or `local`, `ref`, `commit`, and `via` for a local source) and on
the next run fetches the new tag, checks it against the release's commit
and checks it out. A clone from before the mark (clean, origin the
game's repo, shallow, at a tag) is marked and kept. A clone with local
changes, or one that is not the wizard's, is refused with what to do,
never reset. A failed fetch leaves the old checkout as it was.

The default is `<slug>-recomp` under `%LOCALAPPDATA%`, `~/Library/Application
Support` or `$XDG_DATA_HOME` (`~/.local/share`). The wizard refuses a
folder that is, holds or sits inside the game's data folder for the host.
On Windows the children run with `core.longpaths` on (`GIT_CONFIG_*`), so
the clone and the CLI's toolkit clone work without the system-wide
`LongPathsEnabled`. On every host they also get `safe.directory` for the
build folder's clones (`<build folder>/*`, and the game's clone by name
for git before 2.46): a FAT32 or exFAT drive records no owner, and git
otherwise refuses the clone it has just made as "dubious ownership". Once
the clone is in place, `<parent of git's toplevel>/*` is added too: on
Windows git matches the `/*` form against the folder as typed (case
included), so a mapped or subst drive would miss the CLI's toolkit
clones under `src/external`.

The bundle goes to the **output folder** (`package --out`). Its default is
`dist` beside the wizard (beside the `.app` on a Mac), worked out again on
every run so a moved wizard is followed. That place is refused when it is
temporary (a zip's preview, macOS translocating a quarantined app), a
system folder (Program Files and the Windows folder, `/Applications` and
`/System`, `/usr` and `/opt`) or cannot be written; the default is then
the build folder's `dist`, and `wizard.log` says why
(`output folder: <why>; using <dir>`). A folder the player picks is kept
until changed; when it is no longer there as a folder (its drive
unplugged), the default applies, with a log line. The wizard refuses an
output folder that is, holds or sits inside the game's data folder, the
build folder's `src` or a dump folder.

Both choices live in the settings file (`settings.json` in the wizard's
settings folder: `root` for the build folder, a name kept from before the
output folder existed, and `out`, empty for the default).

The binary also takes `--dry` (print the plan, both folders included, and
exit, no window), `--root DIR` (the build folder), `--no-dialog`, `--no-update-check` and `--version`.
Developers run it on a checkout with `--game DIR` (no clone; the config
comes from `<game> wizard config --json --dev`) or `--config FILE`.

## The config

`<game> wizard config --json [--tag TAG | --dev]` prints what the binary
embeds: the game's names, the release (repo, tag, commit), the `[cli]` and
`[toolkit]` pins, the targets, the data folders, `[[wizard.fetch]]`, and
the options, each config option with the TOML literal of every value,
and the credits (see Credits). It
is read from the tag's tree (`git show TAG:game.toml`), never the working
tree: the binary clones that tag, so its options must be the tag's. The
checks, on top of `game.toml`'s own ([manifest.md](manifest.md#wizard)):

- `wizard.icon`, when set, is a PNG or an SVG in the tag's tree;
- each config option's key is in `<package.content>/config.default.toml`,
  with the option's default as its value there, and of the option's kind;
- each flag is a switch `package` takes, and not one the wizard sets
  itself (`--dump`, `--plain`, `--seed-config`, `--out`, `--replace`,
  `--verbose`).

A toolkit pin with no enhancements layer (no `src/enhance/CMakeLists.txt`
at that commit, as on upstream xboxrecomp) reads no `config.toml`, so the
config options are left out of `options` and listed under `omitted`, each
with its `key`, `config` and `why`; flag options stay. `reads_config`
says whether the build reads `config.toml` at all, so it is false on such
a pin even for a game whose options are all flags. The toolkit is read at
the pin whenever the game has a config option or a data folder: from the
local toolkit checkout's history when it has the commit, else by fetching
that one commit or tag's trees (no file contents). `wizard config` and
`wizard build` therefore need the toolkit checkout or the network, for a
game on the fork too.

With no `--tag`, the release is the one tag on HEAD of a clean checkout.
`--dev` reads the working tree with no tag; the binary then has no clone
step and takes `--game DIR`.

The toolkit layer is not enough on its own: a game whose
`build.stock_cmake` leaves `XBOXRECOMP_ENHANCE` off reads no
`config.toml` either, even on the fork, so its config options are omitted
the same way and `package` adds no `config.default.toml` to its bundles.

A game with `[wizard] private = true` gets `"private": true` and a
release with no `repo` (see For developers).

## For developers

Players never see this section's flags: they are not in the wizard's
window or its settings, only on the command line.

- `--game DIR` builds a checkout as it is (developer mode), with a config
  from `wizard config --json --dev`. A private game's wizard (`[wizard]
  private = true`) builds this way only: it has no repo to clone and no
  update check. `wizard build`, and with it the release workflow, refuses
  a private game, so its wizard binaries come from `go build` in
  `wizard/` with the game's config, never from a release.
- Provenance: every bundle's `manifest.json` (schema 2) records under
  `source` how the game tree came: `{"kind": "tag", "repo", "tag",
  "commit"}` for the wizard's release clone at its tag, `{"kind":
  "local", "via": "checkout"|"bundle", "commit", "ref"}` for the wizard's
  clone of a developer's checkout or git bundle, and `{"kind": "dev",
  "commit"}` for anything else (a developer's own checkout, or a clone
  moved off its marked commit or edited). The CLI fills it from the
  wizard's mark on its clone (`.git/xbr/wizard.json`); it never holds a
  path or a `file://` URL, and `package` refuses a manifest that would.
  `volatile` lists the fields two builds of the same inputs may differ
  in (`built`, the branch names).
- `--source PATH[#REF]` builds a developer's checkout or git bundle at
  REF (default HEAD of a checkout, a bundle's only head) through the
  player's path: the build folder's clone, Checks, the screens and
  package as a player gets them. The clone's origin is the checkout's
  `file://` URL (a bundle's plain path) and its mark says `local`; the
  config comes from `wizard config --json --dev` in a throwaway clone at
  that commit. Only commits are built: a checkout with uncommitted
  changes to tracked files gets a warning. Every screen, and `--dry`,
  shows "Local source: COMMIT, not a release; nothing is published",
  and with uncommitted changes "; uncommitted changes in PATH are not
  built". The newer-release check compares the release the binary
  embeds, so a game with a `repo` still gets it. The next run without
  `--source` sets origin back to the repo and checks out the release.
  `--source` and `--game` exclude each other.
- `--patch-from X` starts on the Update path with X chosen, and is
  passed to `package` as the patch's base (a
  `manifest.json`, an installed version folder, an `.app`, a bundle tar,
  or a bundle record's sha256 prefix; [bundle.md](bundle.md)).
- `--headless --target T --dump D [--root R] [--out O]
  [--accept-android-sdk-license] [--install]` runs the window's build with
  no window: getting ready (uv, git, the clone or `--source`/`--game`),
  `doctor --json`, then T's steps as Build runs them, each line printed
  with the time since the start. With `--target android --install` it
  then runs the Done card's install steps on the first ready phone. It
  is for a host reached over ssh, and for CI. An android build needs
  `--accept-android-sdk-license`.
- `--prepare` and `--play` are RecompLauncher's
  ([below](#recomplauncher)).
- None of these flags is saved in the settings, and `--help` leaves them
  out.

## RecompLauncher

[RecompLauncher](https://recomplauncher.com) installs the macOS or
Windows wizard archive and reads the `recomplauncher.json` at its top
([manifest.md](manifest.md#wizardlauncher); `wizard build` leaves the
file out until a release-candidate run under RecompLauncher's developer
tools passes). It runs the wizard with no window, twice:

- `--prepare --game=DISC --data DIR` builds the game from the disc image
  or its folder. It is the window's fresh build with every option at its
  default, for this computer's own platform. `DIR` holds `cache/work/`
  (the build folder: the tools, the clone and the build; RecompLauncher's
  backups and cloud saves leave `cache` folders out), `game/` (the built
  game, unpacked from the package step's stage with `--keep-stage`, with
  no installer or disk image), `saves/` (the game's data folder) and
  `build.json`, removed before the build and written last. On Windows,
  a `DIR` too deep for the build's paths under Windows' 260-character
  limit stops at once with an `error:` line that asks to move the game's
  folder to a shorter path.
- `--play --data DIR` starts `game/<App>.exe` or the app's launcher in
  `game/<App>.app` with `[data] dir_env` set to `DIR/saves`. On macOS
  the game replaces the wizard's process, so its exit code and the
  signals sent to it are the step's own. On Windows the wizard waits for
  the game in a job that ends the game when the wizard ends, and exits
  with the game's code.

`--prepare` prints these lines on stdout, among the CLI's own:

| Line | Meaning |
|---|---|
| `progress F STAGE` | F, from 0 to 1, is how far the build is; repeated at least once a minute |
| `progress 1 Already built` | `build.json` names this release, CLI, toolkit, disc (its sha256; a folder's file list and `default.xbe`) and options, and `game/` holds the program: nothing to do, exit 0 |
| `wrong-input game REASON` | the disc is missing, an archive, a folder with no `default.xbe`, or refused by `import DISC --check` (another title, not an Xbox disc); exit 1, and the last build stays as it was |
| `error: MESSAGE` | the last line of any other failure; exit 1 |

With `RECOMPLAUNCHER=1` in its environment the wizard skips its own
update check, as with `--no-update-check`: the launcher updates it. On
Linux both flags refuse to run with an `error:` line, as the Linux wizard
builds the Proton target. On macOS without the Command Line Tools,
`--prepare` stops with the window's message and its fix on the `error:`
line (`Run: xcode-select --install`).

## The build

`<game> wizard build [--tag TAG | --dev] [--only LIST] [--out DIR]` writes
to `dist/wizard/`:

| Asset | Built on | How |
|---|---|---|
| `<slug>-wizard-<tag>-macos-arm64.zip` | macOS | `go build` for arm64 and amd64, `lipo`, `fyne package` (the app bundle, its `.icns` from `Icon.png`), a zip with fixed dates. The app is universal, but the name says `arm64`: the games build for Apple silicon only, and launchers pick a file by its OS and CPU words |
| `<slug>-wizard-<tag>-windows-x64.zip` | macOS or Linux | `go build` with llvm-mingw's clang (`-H windowsgui`) and the icon as a resource (`llvm-windres` into `cmd/wizard/rsrc_windows_amd64.syso`), a zip with fixed dates |
| `<slug>-wizard-<tag>-linux-x64.tar.gz` | any host with Docker | `docker build --output` from `wizard/linux/Dockerfile` on the pinned builder image; no bind mounts. The tar holds the binary, `<slug>-wizard.png`, `<slug>-wizard.desktop` and `NOTICES.txt` |
| `SHA256SUMS` | | the archives |

Every archive carries `NOTICES.txt` (in the macOS app, under
`Contents/Resources/`): the wizard's MIT licence, then the licence of
everything its binaries contain, as published: the Go standard library,
the Tabler glyphs (`LICENSES/tabler-icons-MIT.txt`), the MinGW-w64
runtime that llvm-mingw links into the Windows program
(`wizard/notices/mingw-w64-runtime.txt`, a copy from the pinned
llvm-mingw that the Windows build checks it still matches) and each Go module that
any of the three binaries links (`go list -deps` for each target), Fyne's
font licences and GLFW's C sources included. The build gathers the files
from the module cache: the licence files at each module's root, and those
in each linked package's folder and in its folders that are no package of
their own, with every text in a REUSE-style `LICENSES/` folder at either
place. A linked module with no licence file stops the build. The file
is the same in all three archives and between two builds.

The module is staged into `<out>/.work/src` with the config in
`internal/gamecfg/config.json`; the CLI's checkout is never written. Every
build uses `-trimpath -ldflags="-s -w -buildid="`, `GOTOOLCHAIN=local`,
`GOFLAGS=-mod=readonly` and the module cache under `wizard/.tools/`; the
archives' dates are the tag commit's (`SOURCE_DATE_EPOCH`). Two builds of
the same tag give the same bytes. Each binary that this host can run is
started with `--dry` (the Linux one in the builder image).

Go and llvm-mingw come from `wizard/pins.json` into `wizard/.tools/` by
sha256 (`WIZARD_GO=DIR` uses another Go root of the pinned version). Go is
needed for every asset, the Linux one included, since the icons are
rendered on the host first. Only Docker is needed beyond that, and only
for the Linux asset.

## Android

A game whose `[wizard] targets` lists `android` gets an "Android phone or
tablet" card on Platforms, on every host the CLI's Android pins cover
(macOS on Apple silicon, Windows x86_64, Linux x86_64). It is never this
computer's platform and has no Update path: the app is always installed
whole, and `adb install -r` keeps the phone's game files and saves.

- Review shows "I accept the Android SDK License Agreement" with its link
  when the build makes Android; Build waits for the tick, which is never
  saved. Only then does `package android` get
  `--accept-android-sdk-license`.
- The Android line passes no pack flag and no seed: the APK carries
  neither yet.
- The children's environment keeps the Android tools in the build
  folder's `tools/`: `ANDROID_SDK_ROOT=tools/android-sdk` (the SDK, NDK
  and, when the computer has none, the JDK) unless the player's
  environment names an SDK, and `CARGO_HOME` and `RUSTUP_HOME` in
  `tools/` unless the player has rustup. The debug keystore stays in
  `~/.android`, one per user, so a rebuild in another folder still
  updates the installed app in place.
- Done shows the APK, Open folder and an "Install on your phone" card:
  the phone's steps (Developer options, USB debugging, the cable, Allow,
  the maker's USB driver on Windows), "Look for my phone" (`android
  devices --json`, each state in plain words) and "Install and copy the
  game" once a phone is ready (`android install --apk APK`, then
  `android push-files`), their lines in the log.
- The first Android build downloads about 2 GB and writes about 6 GB
  (the SDK and NDK, the JDK, Rust), on top of the game's own build.

## The icon

Without `[wizard] icon` the wizard carries the generic icon: Tabler Icons'
`device-gamepad-2` glyph (MIT, `LICENSES/tabler-icons-MIT.txt`) in white on
an original deep blue tile, `wizard/icon/wizard-icon.svg`
(`wizard/icon/README.md` says how it is made). A game sets its own with
`icon`, a PNG (512 pixels or more) or an SVG in its tree.

`wizard build` renders the set with the module's `cmd/icongen` (`go run
./cmd/icongen -in FILE -out DIR`, pure Go, no cgo): `icon-16.png` to
`icon-1024.png`, `wizard.ico` (PNG entries at 16, 24, 32, 48 and 256) and
`Icon.png` (1024). It draws at 1024 pixels with Fyne's software painter
and averages down to each size in integers, so two builds give the same
bytes. The Windows exe carries the `.ico` (Explorer, the taskbar, the
window), `fyne package` makes the macOS `.icns` from `Icon.png`, and the
Linux tar has the 256 PNG and a `.desktop` entry. The binary also sets its
window icon from an embedded 256 render (`wizard/internal/gamecfg/icon.png`,
the generic one, replaced by the game's in the staged copy), so X11 and
Wayland taskbars show it.

On Linux and the Steam Deck the wizard runs from the unpacked folder as it
is. For a menu entry, put the three files where the desktop looks:

    install -Dm755 <slug>-wizard ~/.local/bin/<slug>-wizard
    install -Dm644 <slug>-wizard.png ~/.local/share/icons/hicolor/256x256/apps/<slug>-wizard.png
    install -Dm644 <slug>-wizard.desktop ~/.local/share/applications/<slug>-wizard.desktop

## The pins

`wizard/pins.json` holds every download, by sha256 and size:

| Key | Used by | Moved by |
|---|---|---|
| `go` | the build (per build host) | hand, with `go.mod`'s `toolchain` line |
| `llvm_mingw` | the Windows asset | hand |
| `fyne_tool` | the macOS app bundle | hand |
| `builder` | the Linux asset: the base image digest, the Debian snapshot, the platform | hand |
| `uv`, `mingit` | the player (the binary embeds the file) | `xbr pins refresh --wizard` |
| `homebrew_install` | the player on macOS (the installer script at a commit) | hand |

A moved player pin reaches players with the next wizard build.

## The gates

`<game> wizard check [--tag TAG | --dev] [--no-build]` runs
`wizard/check.sh` on the pinned Go (`gofmt -l` empty, `go vet`, `go vet
-tags e2e` on the end-to-end test so it keeps compiling, `go test`,
`go test -race` where the host supports it, `staticcheck` when installed),
then builds every asset twice and compares
the sha256s of the archives and the binaries. The second build shares no
compiled output with the first: an empty `GOCACHE`, and the Linux asset
with `docker build --no-cache` and an empty `GOCACHE` inside (the builder
image itself is kept: its inputs are pinned).

## The game's release workflow

`xbr new` writes `.github/workflows/release-wizard.yml`; a game made before
copies it from
[src/xboxrecomp_cli/templates/new-game](../src/xboxrecomp_cli/templates/new-game)
with `@SLUG@` filled. On a `v*` tag push it builds the macOS and Windows
assets on `macos-15` and the Linux one on `ubuntu-24.04-arm` (the builder
image runs natively there, as on an Apple-silicon Mac), checks
`SHA256SUMS` against what each build printed, and attaches the four files
to the tag's release. A manual run takes the tag and attaches only when
`release` is ticked. Every action is pinned by commit.

The release notes are the tag's section of the game's `CHANGELOG.md`
(`## [1.0.0] - YYYY-MM-DD` for `v1.0.0`; `xbr new` writes the file with an
empty `[Unreleased]`). The first job, `notes`, takes that section from the
tagged commit and stops the run, before any build, when the tag has none
or it is empty, so the section belongs in the commit you tag.

The `notes`, build and `verify` jobs are read-only (`contents: read`,
checkouts with `persist-credentials: false`, setup-uv with no restored
cache). Only `release` can write, and it runs only on a tag push or a
ticked `release`. It checks the assets against `SHA256SUMS`, creates the
release as a draft with the notes (or, for a draft an earlier run of the
workflow left, gives it this run's title and notes), attaches the four
files by name, and publishes it last, so the release is never public with
files missing. A tag with `-rc.` in it is published as a pre-release.
A release this run did not draft (published, or made by hand) is left as
it is: its title, notes, pre-release mark and draft state stay. The job
attaches the four files only when the release has none of them; if any
name is there already it uploads nothing and warns with the names, so
`SHA256SUMS` never sits beside files from another build. The job tells
its own drafts by their author: a release made with the job's token
belongs to `github-actions[bot]`. A failure to read the release other
than "release not found" stops the job before it creates anything.
