Branch `feat/wizard-redesign-p1` off `xboxrecomp-cli` `main` 2285991,
committed with the noreply identity. Wizard only: no CLI verb, no
toolkit change, goldens skipped.

## 0. Theme and parts

- [x] 0.1 `palette.go`: the token table (D1) for light and dark, the
      `wiz…` colour names, `wizSmall` and `wizHeading`
- [x] 0.2 `panel.go`: `panel`, and `card`, `chip`, `badge`, `iconTile`
- [x] 0.3 `choice.go`: `choiceCard` (radio and check, focus, Space and
      Return, hover), grown from `pathTile`
- [x] 0.4 `stepper.go`: segments and labels; `segmented`
- [x] 0.5 `dropzone.go`: the drop zone and its two buttons
- [x] 0.6 The moving-on button (D2)
- [x] 0.7 `frame.go`: header, stepper row, footer; 780×640
- [x] 0.8 Tests: the palette's contrast on both grounds, the moving-on
      blue, the stepper's reached segments

## 1. The Fresh path

- [x] 1.1 Welcome: Fresh and Update cards, the statements and How?,
      the folders disclosure (found clone, newer-wizard note, unsigned)
- [x] 1.2 The engine: checks on leaving Welcome, the chip (D5)
- [x] 1.3 Your game: drop zone, pickers, typed path, the checked card
      and every state; the plan asked here (D6)
- [x] 1.4 Platforms: cards, the setup notice one at a time, Getting
      ready stopped, What was checked (D7)
- [x] 1.5 `Env.Checked` and the verified line (D9)
- [x] 1.6 Options: one card, Reset to recommended (D8)
- [x] 1.7 Review: the definition list, Advanced, Technical details
- [x] 1.8 Building: overall line, bar, parts card, footer (D10)
- [x] 1.9 Done and Failed: platform cards, Start over, Quit, Try
      again, Back to review, the help card
- [x] 1.10 The Update path's pages on the new frame
- [x] 1.11 Tests follow; the screenshot run covers the new states
- [x] 1.12 `docs/wizard.md`: What the player sees

## 2. Gates

- [ ] 2.1 `wizard/check.sh` with the pinned Go
- [ ] 2.2 `xbr wizard check` (the double build)
- [ ] 2.3 Screenshots, light and dark, outside the repo
