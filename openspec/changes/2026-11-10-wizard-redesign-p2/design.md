## Context

Phase 1 left the Update path working on the old pages: `order()` gave
Welcome, Platforms, Base, Changes, (Your game), Summary, Building,
Done; the Base and Changes pages ask the CLI's `package --plan --json`
off the UI thread with run counters (`baseRun`, `changesRun`), and
getting ready (D5 of phase 1) runs behind the pages from Welcome on.
This phase redraws those pages on the phase 1 parts (`card`,
`choiceCard`, `badge`, `stateLine`, `defList`, `primaryButton`) and
keeps their logic: the plan asks, the preselection, the file's tweaks,
Clear, the reasons in the player's words and Fresh on a refusal.

## Decisions

### D1. Device picks the platform; Platforms leaves the Update path

An update is for one device's build, so the Platforms page was one
radio row before the build list. The board puts the platform on the
Device page as a segmented switch, which also makes the build list
follow it in sight. `order()` on Update is Welcome, Device, Changes,
(Your game), Review, Building, Done, and the stepper Device, Changes,
(Your game), Review.

The Platforms page's Update branch (`fillTargets` with radio cards) is
removed: no player reaches it. `keepTargets` stays, with its Update
case: the Device page uses it for its choice when getting ready ends,
and the Fresh ticks are kept through a visit to Update.

### D2. `segmented`

Fyne has no segmented control and its RadioGroup.Horizontal draws
circles. `segmented` is a row of buttons in one `panel` (the card fill
and ring): the chosen one high-importance, filled in the primary
(#296ff6) with its glyph, the others low-importance with their glyphs.
The board fills the chosen one in the moving-on blue, but the user's
rule keeps that blue for the buttons that move the player on, and a
switch is a control. Each segment is disabled on its own. Tapping the
chosen one again does nothing.

### D3. The Device page waits for getting ready

The builds come from the CLI, which getting ready fetches. While it
runs the page shows the platform switch and "Waiting for the build
tools to finish downloading" with the same thin bar as Your game's
card (its own `baseBar`, set by the same step), and Next is off. The
switch is enabled for every platform until the doctor's report is in;
then the ones this computer cannot build are disabled, `keepTargets`
moves the choice to a buildable one, and the builds are asked. The end
of the run asks only when the page is shown, as the Platforms page's
refill did; entering the page later asks then.

A getting-ready answer for an earlier build folder is dropped by the
existing `checksRun` counter; a build list for an earlier platform by
`baseRun`, which a platform switch bumps (the old choice is dropped
with it: another platform's build cannot take this one's update). A
switch while getting ready runs asks nothing, since the CLI is being
fetched in the build folder: it drops the choice and the list, and the
end of getting ready asks. A Changes answer for a build picked before
is dropped by `changesRun`, which a new pick bumps.

Next needs a build chosen, getting ready finished without an error,
and the platform buildable here. While getting ready stopped, the
notice's Check again and Get help are on the page itself.

### D4. Builds as choice cards

Each row is a radio `choiceCard`: the title "This computer's install ·
version" or "version, made date", the sub "Update ID … · tweaks ·
update about …". A build that cannot take the update is a disabled
card whose sub is the reason (phase 1's D7 words). "Not listed? Pick a
file from the device…" is one more card, its sub where the device
keeps manifest.json; tapping it opens the file dialog and a picked
file turns it on with the file's path as its title. The Steam Deck
line (`install.sh status`) stays under the cards.

"Make a Fresh build instead" is a quiet link under the cards when
builds are listed, and the moving-on button when there are none (it is
then the only way on) and getting ready has ended.

### D5. Changes: one card, Clear as a quiet toggle

The device's build is a row of pills: its version and its tweak (or
"no tweaks"). The tweak boxes and selects keep their sentences under
them, in one card. Under a rule, "Want the device back to how the game
shipped?" with a low-importance button: "Clear previous tweaks" when
off, "Keep previous tweaks" when on, with the tweak's clear sentence
under it. Clear still stands alone (it turns the tweak boxes off and
disables them) and every change asks the plan again.

The status lines are `stateLine`s: OK for the game not needed, warning
for the game needed (the next page asks for it), info while asking and
for the settings line (the config path and an override the plan found).

### D6. Review on Update

The definition list's rows on Update: Device (platform, version and
update ID, or the file; Change → Device), Changes (Keeps / Changes;
Change → Changes), Your game (only when the update needs it; Change →
Your game), Finished update (the output folder; Change picks it). The
plan's lines under it lose the build and tweak lines, which the rows
now carry, and keep the size, the game files removed and, for `output:
none`, the reason with "Make a Fresh build instead".

### D7. Done on Update

When the build made an update (a bundle named `-patch-from-`), the
Done page is the update board: the title "The update is ready", a
green check with "For the Windows PC with update ID 1a2b3c4d · about
180 MB" (the ID and size from Review's plan), and the card "Put it on
the device" with numbered grey badges per platform: Windows copies the
folder and double-clicks `apply.exe`, the Mac copies the `.dmg` and
double-clicks `apply.command` in it, the Steam Deck or Linux PC
unpacks the `.tar` and runs `./install.sh`. Then the bundle path,
"Apply on this computer" (moving on) only when the update is for this
computer's own install (another build, even of this platform, refuses
it),
with "Open the folder", the refusal line (another version refuses and
changes nothing) as an info line, the config override note, and the
own-use notice. The footer is phase 1's: Start over, Quit.

A failed update keeps phase 1's failure page, Fresh offered after a
`refused:` line. A full installer built on the Update path (the plan
chose full) keeps the Fresh card.

## Risks

- **Dropping Platforms from Update**: a player who wanted another
  platform switches on the Device page; a platform this computer
  cannot build shows as disabled there, with the notice saying what
  is missing.
- **Copy**: "Device" for the step replaces "On the device", to match
  the board; the user may prefer the longer one.
