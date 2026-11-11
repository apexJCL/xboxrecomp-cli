Branch `feat/wizard-redesign-p3` off `xboxrecomp-cli` `main` cd995f1,
committed with the noreply identity. Wizard only: no CLI verb, no
toolkit change, goldens skipped.

## 3. The Help report

- [x] 3.1 `helpreport.go`: the report's lines (D2)
- [x] 3.2 The scrubber (D3)
- [x] 3.3 The issue link, the limit and the clipboard fallback (D4)
- [x] 3.4 The dialog: Copy report, Save as a file…, Open the log
      folder, the link cards (D1, D5)
- [x] 3.5 Get help from the header, Platforms' stopped card, the Failed
      card and the error box (D5, D6); the old box removed
- [x] 3.6 `docs/wizard.md`: Get help

## Tests

- [x] The report's lines for a failed build, getting ready stopped, an
      error box, a running build and a plain page
- [x] The scrubber: every home spelling, case folding, names as words,
      short names left, e-mail, long hex, the public pins kept
- [x] The link: GitHub only, `.git` dropped, the body round-trips, the
      limit per OS, the fallback copies the report
- [x] The dialog: its buttons, the cards per config (private game, no
      CLI url), Save writes the report, the Failed card opens it
- [x] The existing Done tests follow the new card
- [x] Review fixes: the 8.3 home and the Users/home backstop, hex after
      `_`, the Deck's names, `.`/`..` repos, one too-long decision per
      page and its note, the report remade at the build's end, the
      softer privacy line, Save off the UI loop; tests for each, the
      titles, several platforms and the time, `hostScrubber`, a
      multibyte title in the fallback

## Gates

- [x] `wizard/check.sh` on the pinned Go (gofmt, vet, vet -tags e2e,
      test, race, staticcheck v0.8.2)
- [x] `go test -race -count=3 ./internal/screens`
- [x] The double build: equal sha256s (macOS arm64)
- [x] Screenshots, light and dark
