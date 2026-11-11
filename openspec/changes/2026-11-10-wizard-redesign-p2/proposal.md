## Why

Phase 1 of the wizard redesign (`2026-11-10-wizard-redesign-p1`) drew
the Fresh path and the frame. The Update path still has the old pages
behind the new frame: a Platforms page for one radio, a Base page of
bare radio groups with a Change button, a Changes page that is a column
of boxes, Review's sentences, and Done's Fresh card with an update's
note under it. The redesign's boards draw the Update path as three
steps (Device, Changes, Review) and its own Done page; the review's
phase plan sizes this as phase 2, M.

The user's decisions from phase 1 carry over: the moving-on blue
(#1c5cab) only for the buttons that move the player on, the primary
(#296ff6) for every other control; Explore out of scope; getting ready
shows its download while the player waits, and Next waits for it;
Start over as phase 1 left it; the undrawn Update, Failed and Mac
variants derived from the drawn boards.

## What Changes

Phase 2 of the redesign, in `wizard/` only:

- **The Update order** becomes Welcome, Device, Changes, (Your game when
  the build folder lacks the game files), Review, Building, Done. The
  Platforms page leaves it: an update is for one device, and the Device
  page picks it with a platform switch.
- **A `segmented` control**: a row of exclusive segments in one rounded
  box, the chosen one filled in the primary with its glyph, each
  segment disabled on its own.
- **Device** ("Which build is on the device?"): the platform switch
  (a platform this computer cannot build is disabled once getting ready
  says so), getting ready's notice (One thing first, or Getting ready
  stopped), the wait for the tools with its progress, the builds as
  radio choice cards (version and date; update ID, tweaks and size; a
  build that cannot take the update disabled with the reason), the
  "Not listed? Pick a file from the device…" card, and "Make a Fresh
  build instead".
- **Changes** ("What should the update change?"): the device's build as
  pills, one card with the tweak boxes and their sentences and, under
  a rule, "Want the device back to how the game shipped?" with a quiet
  "Clear previous tweaks" toggle; the status lines (the game not needed
  or needed, the settings on the device never changed).
- **Review on Update**: a definition list of Device, Changes, Your game
  (only when it is needed) and Finished update, each with its Change;
  the plan's size, removals and "cannot be made" with Fresh stay under
  it.
- **Done on Update**: "The update is ready", the device and the update
  ID with its size, a "Put it on the device" card of numbered steps per
  platform (the Mac's on the .dmg), "Apply on this computer" (moving
  on, only when the update is for this computer's own install) and
  "Open the folder", the
  line that another version refuses the update, and the notice.
- Tests for each behaviour, the stale answers and the wait included;
  screenshots of the new screens.

## Impact

- `wizard/internal/screens`: `paths.go`, `targets.go` (the Update
  branch of Platforms removed),
  `wizard.go` (Review and Done branches, the checks' end), `copy.go`, a
  new `segmented.go`; tests in `update_test.go`, the existing update
  tests follow the new widgets.
- `docs/wizard.md`: the Update path's pages.
- No CLI verb, no plan schema change, no game data. The CLI's Python is
  untouched. Packaging and the wizard skip goldens.
