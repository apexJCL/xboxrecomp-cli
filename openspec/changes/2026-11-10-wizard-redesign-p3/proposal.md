## Why

Phases 1 and 2 of the wizard redesign drew the Fresh and Update paths.
Get help is still the old box: where the wizard's log is, and buttons to
copy its path. A player who is stuck has to find the right log, know
which lines matter and know where to post them. The redesign's Help
report board replaces that with one text block that holds the technical
side (versions, computer, path, where it stopped, the command, the last
lines), and links that open a new GitHub issue with the report filled in.
The review's phase plan sizes this as phase 3, S to M.

The user's decisions carry over: the moving-on blue (#1c5cab) only for
Next and Start, the primary (#296ff6) for every other control, neutral
grey for pills and badges; Explore is phase 4. For the report: the
wizard never posts and never sends anything; the player sees and can
copy the report before a browser opens; no personal data (user name,
home path, the game's files, hashes the CLI does not show publicly); the
URL stays under GitHub's limits, and past them the report is copied
instead; the repos come from the game's wizard config.

## What Changes

Phase 3 of the redesign, in `wizard/` only:

- **The Help report** (`helpreport.go`): a report built from the state
  the wizard already holds (the pins, `doctor --json`'s host and
  resources, the path, platforms and options chosen, the verified
  downloads, and where it stopped: the failed build part with its exit
  status, clock, command and excerpt; getting ready's stop; an error
  box's error; or the page the player is on).
- **Scrubbing** before anything is shown: the home folder in every
  spelling becomes `~`, the user name, full name and computer name
  become placeholders, e-mail addresses and long hex runs are removed.
- **Get help** (the header, the Platforms "Getting ready stopped" card,
  the Failed page's new "Stuck? Send a help report" card, and a new
  button on the error box) opens the report: "Get help with this build",
  1 Copy the report (the scrolling text, the privacy line, Copy report,
  Save as a file…, Open the log folder), 2 Post it where it helps (one
  link card per GitHub repo in the config: the game's and the CLI's,
  the CLI's marked suggested), and a note under them: the browser opens
  with the report filled in, or, past the limit, that it is to be
  pasted.
- **The issue link**: `<repo>/issues/new?title=…&body=…`, built only for
  a `https://github.com/<owner>/<name>` repo. Past the length limit the
  link carries a one-line body and the report goes to the clipboard,
  and the page says so before the player taps.
- The old Get help box and its sentence are removed; the Failed page's
  help card becomes the board's card.
- Tests for the report, the scrubbing, the link and its fallback, the
  entry points; screenshots light and dark.

## Impact

- `wizard/internal/screens`: new `helpreport.go` and `helpreport_test.go`;
  `frame.go` (Get help), `wizard.go` (Done's help card, the error box,
  the dialog sizes), `copy.go`; the existing Done tests follow the card.
- `docs/wizard.md`: Get help.
- No CLI verb, no config schema change (the repos are `release.repo` and
  `cli.url`, which the config has), no game data, no new dependency. The
  CLI's Python is untouched. The wizard skips goldens.
