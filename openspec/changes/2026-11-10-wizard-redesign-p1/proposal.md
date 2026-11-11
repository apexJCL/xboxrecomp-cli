## Why

The build wizard grew page by page: a Checks page that is a table of
what the build depends on, a Dump page that is an entry and two buttons,
a Summary that is a column of sentences. Players read it as a form. A
redesign was drawn (the "Build wizard rework" boards, dark, 780 px wide,
on the xboxrecomp-cli design system) and reviewed; the user settled the
review's open questions:

- **Two blues.** The filled #1c5cab is for the button that moves the
  player on (Start, Next, Build, Install now, Try again); #296ff6, the
  theme's primary, stays for every other control (the stepper, rings,
  checks, sliders). Fyne fills a high-importance button with the
  primary, so the moving-on button needs its own styling.
- **Explore is out of scope**, and so is Add to Steam. Welcome draws
  only the Play section.
- **"Your game checked" waits for the tools.** The tools still download
  while the player picks the game, so the card under the game shows that
  download with its progress, and Next waits until the game itself is
  checked (the path, the free space and the CLI's verdict on its code).
- **The review's defaults stand for the rest:** a 780×640 window (at
  least 720×540), a generic row for the texture presets, and the undrawn
  states derived from the Fresh boards.

Two open items fold in: dump refusals in plain words (an archive, a
folder without the game's program, another release, modded code or
data, a truncated image) and a visible line that the downloads were
checked against their known checksums.

## What Changes

Phase 0 and phase 1 of the redesign, in `wizard/` only:

- **Phase 0, the frame and the parts.** The theme maps the design-system
  tokens on Fyne's colour names (ground, ink, ink-2, accent, surface,
  border) in light and dark, and adds the wizard's own: card, choice,
  drop, pills, tints, the icon tile and the moving-on blue. Generic
  widgets: `panel` (a themed rounded box, the base of the others),
  `card`, `choiceCard`, `chip`, `stepper`, `segmented`, `dropZone`,
  `badge`, and the moving-on button. A new header (icon tile, game,
  sub-line, status chip, Get help), a stepper of four named steps (Your
  game, Platforms, Options, Review), and a footer with Back, the credits
  and the moving-on button.
- **Phase 1, the Fresh path.** Welcome (Play, Fresh and Update as radio
  cards, the three statements and "How?", a "Folders and update check"
  disclosure), Your game (a drop zone, the two pickers, a typed path,
  the checked card with every dump state), Platforms (readiness cards,
  the one-at-a-time setup step, "Getting ready stopped", "What was
  checked"), Options (one card, Reset to recommended), Review (a
  definition list with Change links, Advanced, Technical details),
  Building (the parts as rows, the overall bar, Show what it's doing,
  Cancel), Done (a card per platform, Start over, Quit) and Failed (Try
  again, Back to review, the help card).
- **The checks become an engine.** The Checks page leaves the path: the
  wizard starts getting ready when the player leaves Welcome, the header
  chip says how it goes, Your game shows the download, and Platforms
  shows what the checks found. The Update path's own pages keep working
  on the new frame.
- **The CLI's verdict on the game moves forward.** `package --plan
  --json` is asked when the player leaves Your game, not on Review, so a
  modded or other-release game is questioned where it was chosen.

No CLI verb changes: every screen reads what `doctor --json`,
`package --plan --json`, `wizard font --json`, `clean --json` and
`wizard config --json` already print. The checksum count comes from the
wizard's own pins.

## Impact

- `wizard/internal/screens/`: the theme, the new widgets and the pages;
  their tests and the screenshot run.
- `docs/wizard.md`: "What the player sees" follows the new pages.
- Phases 2 (Update path redraw) and 3 (the help report) are later
  changes.
