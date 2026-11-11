## Context

Phase 3's D1 put the report in a dialog the size of the page, so the
page under it and a running build were left alone. The user wants a
page, with a Back that returns. Phase 3's D4 always suggested the last
card (the CLI's). Phase 1's D10 made Start over the path's first step
with the answers kept. The tip set its fill once, at show time, from
`theme.Color`, while the RichText resolves its ink when drawn.

## Decisions

### D1. The report is a page over the page, not a page change

The frame's body becomes a stack of the page and the report, and the
foot a stack of the nav row and the report's Back. Opening the report
hides the page and the nav, shows the report and its Back, sets the
heading to the report's (below), hides the stepper and disables
the header's Get help. `w.cur` does not change and no `leave` or
`enter` runs, so a running build goes on under it (its log, its parts
and its clock keep updating) and Back gives the page back as it is.
`render` re-applies the report's frame when it is open, so the build
ending (which shows Done) does not show through; the report is remade
then, as before, and Back lands on Done. Fyne drops are ignored while
the report covers Your game. The error box steps aside (hidden) when
its Get help opens the report, and Back shows it again. A second box
raised from inside the report (a link that would not open) remakes the
report for its error, and Back shows both boxes, the newer on top: each
way back is kept in order. Opening the report drops the keyboard focus,
so an entry under it cannot take keys the player cannot see. The heading
is "Get help with this build" when the report is about the build (it is
running, stopped or canceled, or the page is Building or Done), and "Get
help" for an error box's report or any other page, Welcome included. Save as a file… writes the
report as it is when the system's dialog answers, which is the remade
one if a build ended while the dialog was open.

Alternatives: a page in `order()` would run `leave` on Building, and its
Back would need the page history; a dialog is what the user turned down.

### D2. The suggested repo comes from the failure's stage

`buildFailure` gains `Stage` and `Label`, the CLI's stage and step the
progress named when the build stopped (the FAILED line's step, else the
running one). The game's repo is suggested when the stage is `build`
and the step is the compile, `build <target> (<dir>)`
(`compile_stage`). The CLI marks the `build` stage before its icon, the
dump's title check, the host refusals and the empty-`gen/` check, so
those failures carry the stage with no compile step and stay the CLI's.
The game's is also suggested when the report opens on Done over
a build that made its bundles, since the next trouble is the game itself
(the runtime). The order is the report's own: an error box, a running
build and a cancel come first, as the report's text does. The
CLI's repo is suggested for everything else: getting ready (downloads,
tools), the game files' check, `import`, `setup`, `generate` (analyze,
recomp), the `build` stage before its compile, `package`, a cancel, a running build, an error box and
a page with no build. With one repo (a private game, or a CLI url off
GitHub), that one is suggested.

`package` stages and checks the bundle the CLI made, so its failures are
the CLI's. A report opened mid-build suggests the CLI's: nothing has
failed yet. The cards read "Compiling or playing the game" and
"Downloads, translating or this wizard", so the suggestion reads true.

### D3. The Windows link limit stays at 2000 bytes

The user's word. No change.

### D4. Start over resets every answer

`startOver` replaces the state with `model.New` (the options' defaults,
the host's platform, no path, no game files, Automatic jobs), keeps an
update the wizard was opened for (`--patch-from` is the run's, not an
answer, so the path goes back to Update with that build), clears the saved path, platforms and jobs, drops what each page
found for the old answers (the game files' check and its warning answer,
the device builds, the changes, the plans, the last build's end) with
their run counters, and shows Welcome. The folders, the update check's
choice and getting ready's tools stay: they are settings and work done,
not answers.

### D5. The tip's colours follow the theme each time it is drawn

The bubble is a widget whose renderer sets the fill (OverlayBackground)
and rim (InputBorder) in `Refresh` from the bubble's own theme and the
current variant, and the text names Foreground as its colour, so fill
and ink always come from the same theme. The light palette gains
OverlayBackground and MenuBackground, as the dark one has. The dark
overlay moves to #2a2a2e, a step above the card's #202023, so a tip over
a card stands out by its fill and not only its rim; Fyne's dialogs share
the token. Welcome is the only screen with tips.

### D6. The blues stay

#1c5cab only for the footer's Next button (`primaryButton`), under each
label its page gives it: Start on Welcome, Next, Build on Summary, Quit
on Done. Every
other control is #296ff6 (Primary, `highButton` for a page's call to
act), as the user's rule says. That covers Try again, Install now, Apply
on this computer, Make a Fresh build instead and Copy report. The light
Hyperlink token moves from #1c5cab to #296ff6 too, so link text and the
cards' external-link glyph match.

**Open point for the user:** #296ff6 link text on white is 4.47:1, just
under the 4.5:1 AA limit for body text. It is kept, with no third blue,
until the user decides between accepting it and darkening light links.

## Risks

- A page that changes under the open report: `render` re-applies its
  frame, and a test covers the build ending under it.
- A theme switch with a tip open: the bubble refreshes with the canvas.
