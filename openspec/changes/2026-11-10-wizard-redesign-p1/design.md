## Context

The wizard is Go and Fyne 2.8 (`wizard/internal/screens`): a list of
pages behind one frame, each a `page{title, obj, enter, leave, ready,
next}`, moved through by `order()`. The redesign's boards are drawn in
HTML on the design system's tokens; Fyne cannot draw everything they
do (no dashed strokes, no inset rings, no per-button colours), so this
design says what each board becomes in Fyne and what is approximated.

## Decisions

### D1. The tokens on Fyne's colour names

`palette` keeps wrapping the base theme and picks the token set by the
base's own background (`isLight`), as it does for the state colours:

| Fyne name | dark | light | token |
|---|---|---|---|
| Background | #171718 | #ffffff | wizard-ground |
| Foreground | #f0efec | #0b0b0b | ink |
| PlaceHolder | #c3c2b7 | #52514e | ink-2 |
| Hyperlink | #86b6ef | #1c5cab | accent |
| Primary | #296ff6 | #296ff6 | fyne-primary |
| Button | #28292e | #ececea | fyne-button |
| InputBackground | #202023 | #f4f4f2 | fyne-input-background |
| InputBorder | #39393a | #d6d6d2 | fyne-input-border |
| Separator | white 10% | ink 11% | border |
| Success, Warning, Error | #43f436, #ff9800, #f44336 | #1b7a30, #9a5600, #c62828 | wizard-* |

The wizard's own names (`wiz…`) cover what Fyne has no name for: the
card (#202023 / #f4f4f2), the choice card (#1d1d20 / #f7f7f5), the drop
zone (#1c1c1f / #f9f9f7), the card ring (white 10% / ink 11%), the icon
tile (#1e4d6b), the three pills' fill and ink, the running and failed
row tints (#296ff6 at 10%, #f44336 at 8%), the notice fill and the
moving-on blue. Sizes: `wizSmall` 13 (sub-lines, statuses) and
`wizHeading` 22 (a page's h1; 26 on Welcome).

### D2. The moving-on button

Fyne fills a high-importance button with the theme's primary. The
moving-on button stays a `*widget.Button` (the tests and the keyboard
use it as before) inside a `container.ThemeOverride` whose theme
answers Primary with #1c5cab, ForegroundOnPrimary with white and the
disabled fill with #26262a and #8f8e88. Every other control keeps
#296ff6. `primaryButton` makes one for Install now and Try again too.

### D3. One themed box

`panel` is a widget with a rounded rectangle under its content: fill,
ring colour and width, radius and padding are theme names and numbers,
re-read on every Refresh so light and dark both draw right. Card,
choice card, chip, badge, drop zone, the setup notice, the icon tile
and the tinted build rows are all panels. Fyne strokes only solid
lines, so the drop zone's dashed frame is a solid ring in the input
border colour, and inset rings are drawn as strokes.

### D4. The frame

- **Header:** the icon tile (the window's icon, 32 px), the game's
  name in bold, a sub-line ("Build wizard v…" on Welcome, "Play · Fresh
  build" or "Play · Update build" after), the status chip, and Get help
  (low importance), which opens the log's path and buttons. A local
  source adds its banner line under the header.
- **Stepper:** below the header on every page but Welcome, Building
  and Done: one segment and one label per step of the chosen path,
  reached segments in the primary, the current label bold. Fresh's
  steps are Your game, Platforms, Options, Review; Update's are
  Platforms, On the device, Changes, (Your game), Review. "Step n of m"
  stays as the stepper's text for a screen reader.
- **Footer:** Back (or Start over, Back to review), the credits
  button centred, and the moving-on button (or Cancel while
  building). The version line stays under it.
- **Window:** 780×640, and the content's minimum width keeps it at
  720 or more; Fyne has no window minimum, so the page column is laid
  out to 720 at least.

### D5. Getting ready becomes an engine

The Checks page leaves both paths' `order()`. `runChecks` starts when
the player leaves Welcome (once; again after Check again or a changed
build folder). The header chip says where it is: "Getting your
computer ready…" with a spinner, "Your computer is ready", "One thing
needs you", or "Getting ready stopped". The table of rows and its log
pane move into Platforms' "What was checked" disclosure, under the
verified line (D9). The page stays in the list (its index is kept) for
the tests and a later phase.

### D6. Your game checks itself

Picking, dropping or typing a path (Enter, or leaving the entry)
checks it at once, not on Next:

1. The wizard's own checks, in order: nothing there; an archive
   (.7z, .zip, .rar, .tar, .gz): refused, unpack it first; a folder
   without default.xbe: refused; the free space for the build and the
   bundle: refused; the output folder inside it: refused.
2. Then the CLI's verdict, `package --plan --json` for the ticked
   platforms, once the tools are ready. Until then the card shows the
   download: "Getting your computer ready: <what>" over the thin bar.
3. The verdict: fine ("This is <game>", the source's kind and "the
   game's own code (not modded)"), another release, unknown or
   truncated files, modded data (a note), modded code (warn).

Refused states disable Next; warn states keep it and ask the question
(`modCodeDialog`) on Next, once for that path. Review does not ask
again for a path asked about here. The card's lines: what it is, and
"Enough free space for the build and the finished game".

### D7. Platforms

A card per target the config offers, in a grid of up to three: its
glyph, its name, a sub ("This computer", "Copy it over after the
build", "A Mac app is built on a Mac"), and its status: Ready, Needs
the step above, or Not on this computer (disabled). A ticked card has
the primary ring and a check badge. Update keeps one choice: the cards
act as radios.

Blockers come one at a time: the first fix the checks found (a
NeedError's action, else the host target's first blocker with an
action) is the notice card "One thing first: …" with its button; when
it is done the checks run again and the next one shows. A failed
getting-ready without an action is the "Getting ready stopped" card
with Check again and Get help.

### D8. Options, Review

Options is one card of rows split by separators; a slider row shows
its value at the right, its ends' labels under it when the option has
labels for them. Reset to recommended sets every option to its
default. The texture preset row is the generic choice control plus the
existing estimate lines.

Review is a definition list in a card: Game, For, Settings, Finished
game (the output folder), each with a Change link to its page; a disk
line; "Advanced" (Build jobs, Rebuild everything) and "Technical
details" as disclosures. Its moving-on button reads Build.

### D9. The verified line

`Prepare` counts the downloads it checked against a pinned sha256
(uv, MinGit and each fetch entry, fetched or found), into `Env.Checked`.
"What was checked" and the Building page's Get the tools row's note say
"n downloads checked against their known checksums."

### D10. Building, Done, Failed

Building: the overall line ("Part n of m · mm:ss so far"), the bar 8
px, the note, the parts in a card. The footer holds "Show what it's
doing" (the log pane), the credits and Cancel. Done and Failed stay
one page (pDone): Done is a card per made platform with Open the
folder and Install now (this computer) or the install text; Start
over (back to Your game with the folders and the path kept) and Quit.
Failed: the red heading "The build stopped at “<part>”", the help card
with the log's buttons, the parts, Back to review and Try again; after
an update's `refused:`, Make a Fresh build instead; cancelled says so.

## Risks

- **Test churn.** Many tests reach widgets by field; the fields stay
  where they can (`next`, `dumpEntry`, `checksRows`, `targetChecks`), and
  the frame tests follow the new header.
- **Fyne limits.** No dashed lines or inset shadows; drop needs
  `Window.SetOnDropped`, which the test driver lacks, so the drop
  handler is a method the tests call.
