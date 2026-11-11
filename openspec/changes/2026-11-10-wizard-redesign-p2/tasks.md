Branch `feat/wizard-redesign-p2` off `xboxrecomp-cli` `main` 73ec2d8,
committed with the noreply identity. Wizard only: no CLI verb, no
toolkit change, goldens skipped.

## 2. The Update path

- [x] 2.1 `order()`: Device, Changes, (Your game), Review; the stepper
      names (D1)
- [x] 2.2 `segmented.go`: the segmented control (D2)
- [x] 2.3 Device: the platform switch, getting ready's notice and wait,
      the end of getting ready asking the builds (D3)
- [x] 2.4 Device: builds and the file as choice cards, Fresh (D4)
- [x] 2.5 Changes: the pills, the tweak card, Clear's toggle, the status
      lines (D5)
- [x] 2.6 Review's rows on Update (D6)
- [x] 2.7 Done on Update: heading, steps per platform, Apply on this
      computer (D7)
- [x] 2.8 `docs/wizard.md`: the Update path's pages

## Tests

- [x] The segmented control: one chosen, a disabled segment takes no tap
- [x] Device waits for getting ready, Next off; its end asks the builds
      and moves a platform this computer cannot build
- [x] A build list for an earlier platform is dropped; a switch drops
      the choice
- [x] Build cards: the reasons, disabled cards, the file card, Fresh
- [x] Changes: the pills, Clear's toggle asks again, a stale answer is
      dropped
- [x] Review on Update: the rows and their Change targets, Your game
      only when needed
- [x] Done on Update: the heading, the steps per platform, Apply only
      on this computer's platform
- [x] The existing update tests follow the new widgets
- [x] Review fixes: a Changes answer for the build picked before is
      dropped; a platform switch while getting ready runs asks nothing;
      the Platforms page's Update branch removed; the switch in the
      primary, the tweak pill and step badges grey; Apply only for this
      computer's install; a full installer on Update keeps the Fresh card

## Gates

- [x] `wizard/check.sh` on the pinned Go (gofmt, vet, vet -tags e2e,
      test, race, staticcheck v0.8.2)
- [x] The double build: equal sha256s (the macOS arm64 asset, two
      fresh caches; the Windows and Linux legs run with `wizard check`)
- [x] Screenshots of the new screens, light and dark
