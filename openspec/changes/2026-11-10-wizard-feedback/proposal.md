## Why

The user tried the redesigned wizard (phases 1 to 3) and gave six
decisions. Two are bugs: the Welcome tips show white words on a white
box in dark mode, and Done's Start over keeps every answer, so it does
not start over. Two change the help report: it becomes a page of its
own instead of a dialog, and the repo it suggests follows what went
wrong instead of always the CLI's. Two keep what is there: the Windows
link limit stays at 2000 bytes, and the two-blue rule stays (#1c5cab
for Next and Start only, #296ff6 for every other control).

## What changes

- The help report is a full page in the frame, opened from the header,
  the stopped getting-ready card, the Failed page and the error box.
  Its Back returns to where it was opened, a running build included.
  Everything inside it stays: the scrubbing, Copy, Save, Open the log
  folder, the issue cards, the too-long fallback and the remake when a
  build ends.
- The suggested repo: the game's for a build that stopped compiling or
  linking (the CLI's `build` stage) and for a build that was made; the
  CLI's for downloads, tools, the game files' check, analyze and recomp,
  and everything else before. With one usable repo, that one. The cards
  are retitled to match.
- Start over returns to Welcome with every answer at its default and
  forgets the saved ones.
- The tip's box, rim and words take the theme's colours each time it is
  drawn, in both themes; the light palette names its overlay colour as
  the dark one does.

## Not changed

- The Windows URL cap (2000 bytes) and the other hosts' (8000).
- The blues and where each goes.
- No CLI verb, no toolkit change, no game data. Goldens skipped: the
  wizard is packaging.
