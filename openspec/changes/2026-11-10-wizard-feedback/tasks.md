Branch `feat/wizard-feedback-1107` off `xboxrecomp-cli` `main` 3c1ff5b,
committed with the noreply identity. Wizard only: no CLI verb, no
toolkit change, goldens skipped.

## 1. The help report as a page (D1)

- [x] 1.1 The frame's body and foot stack the report and its Back
- [x] 1.2 `showHelpFor(err, back)`, `closeHelp`, the frame re-applied in
      `render`; the dialog, its size and its resize removed
- [x] 1.3 The error box steps aside and comes back; drops ignored under
      the report

## 2. The suggested repo (D2)

- [x] 2.1 `buildFailure.Stage`, set from the progress
- [x] 2.2 `helpLinks` suggests by the stage; the cards retitled

## 3. Start over (D4)

- [x] 3.1 `startOver`: the defaults, the saved answers forgotten, Welcome

## 4. The tip (D5)

- [x] 4.1 The bubble's renderer reads its colours from the theme
- [x] 4.2 The light palette's overlay and menu colours

## 5. Docs

- [x] 5.1 `docs/wizard.md`: Get help, the suggestion, Start over, the tip

## 6. Review fixes

- [x] 6.1 The game's repo only for the `build` stage's compile step;
      `buildFailure.Label`; the step-only fallback removed
- [x] 6.2 #1c5cab on the footer's Next alone; Try again, Install now,
      Apply on this computer and Make a Fresh build instead on
      `highButton`; the light link #296ff6 (4.47:1, open for the user)
- [x] 6.3 Error boxes from inside the report kept in order; Save writes
      the report as it is then; focus dropped under the report; the plain
      heading before a build; the dark overlay above the card

## Tests

- [x] The report as a page: its frame, Back to the page, Back during a
      build, the build ending under it, the error box's way back
- [x] The suggestion for each stage (the `build` stage with no compile
      step included), a bare error, getting ready, a made build, a
      cancel, a private game and a game-only config
- [x] Only Next takes `primaryButton`; the light link's blue
- [x] Two error boxes under the report, Save after the build ended,
      the focus and the heading
- [x] Start over: Welcome, the state equal to a new one, the saved
      answers gone, the next run on the defaults
- [x] The tip's contrast in both themes, after a switch with it open
- [x] The light and dark shots
