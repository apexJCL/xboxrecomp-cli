## Context

Get help today is a box over any page: the wizard's log path, Copy log
path and Open the log folder. The Failed page has a help card with the
exit status, the logs' folder and the same buttons. The board
(HelpReport) is a page of its own with Back and Close, reached from the
header's Get help and from the Failed page's "Make a help report".

Everything the report needs is already in the wizard: `pinsText` (the
wizard, release, CLI and toolkit pins), `doctor --json` (host OS and
arch, `resources.mem_total`, `mem_available`, `cores`), the model (path,
platforms, options), `Env.Checked` (the verified downloads), the build's
failure (`buildFailure`: step, command, error, tail, log) and getting
ready's error and log pane.

## Decisions

### D1. The report opens as a dialog the size of the page

The board draws a page with Back and Close, both of which return. Get
help is in the header of every page, the Building page included, and a
page change would run the current page's `leave` and redraw the
stepper. A dialog over the page (sized like the credits dialog, and
resized with the window) leaves the page and a running build alone, and
its Close is the board's Close and Back in one.

### D2. One report, built when it opens, from state only

`helpReport(err)` reads the wizard's state on the UI goroutine and
asks the CLI nothing: no second pipeline, no wait, nothing to go stale
while it runs. While a build runs it reads only what is safe there
(the clock and the log pane's tail, both owned by the UI or locked),
not the build's progress, which its goroutine feeds. Its lines, in the
board's order:

- `### <game> build wizard report`
- the pins (`pinsText`);
- `Computer:` the OS and arch, memory with what was free at the check,
  the cores (doctor's, or Go's `runtime` before the check);
- `Path:` Fresh or Update, the platforms, the options that differ from
  their defaults (`key=value`, a bool on as its key);
- `Downloads:` the number checked against their checksums;
- where it stopped, one of: `Stopped at: <step> · <platform> · exit
  status N · m:ss in` (the step as the failure names it, `stage: part`;
  the platform only when the run built several; the error's text when
  there is no exit code), then `Command:` and `Log:`; `Stopped at: the
  player stopped the build`;
  `Stopped at: getting ready` with the error; `Error:` an error box's
  error with the page; `Building: m:ss in` while it runs; else `Page:`;
- `Last lines:` in a fenced block: `failureExcerpt` of the failed
  part's tail, getting ready's log, or the build log while it runs.

The text the player sees is the text that is copied, saved and put in
the link: one string. A report open when the build ends is remade
(`refreshHelp` from `buildEnded`), so its copy, file and links carry the
failure, not the building lines.

### D3. Scrubbing

The whole report goes through one scrubber before it is shown:

- the home folder (`os.UserHomeDir`) in each spelling (as is, with the
  other slash, with doubled backslashes as Python prints them, MSYS's
  `/c/...`, and on Windows its 8.3 short form from `GetShortPathName`,
  which `%TEMP%` often uses) becomes `~`, ignoring case where the host's
  file names do;
- then, as a backstop, the folder after `Users` or `home` (after a
  drive or a slash) becomes `<user>`: a short name the host did not
  give, `/home` reached through Bazzite's `/var/home`, another user's
  home;
- the user name (`os/user`, without a Windows domain, and the home's
  last element), the full name and the computer's name (`os.Hostname`
  up to the first dot) become `<user>` and `<computer>` where they stand
  as a word (letters and digits around them end the word), when three
  characters or longer: a shorter name would eat ordinary words. On a
  Steam Deck the stock `deck` and `steamdeck` are kept: every Deck has
  them, and "Steam Deck" would read "Steam <user>";
- e-mail addresses become `<email>`;
- a run of 32 or more hex digits, bounded by any non-hex character
  (`build_<digest>` included), becomes `<hash>`: the CLI's public pins
  are short (7 or 12), the dump's own digests are long. UUIDs with
  dashes (volume or machine ids) stay: no run is 32 long.

The privacy line asks the player to read the report before posting:
it is a check, not a guarantee.

The game's files never enter the report: it holds the CLI's and the
compiler's lines, never a file the wizard reads from the dump.

### D4. The link

Only a repo of the form `https://github.com/<owner>/<name>` (a `.git`
or trailing slash dropped) gets a card: GitHub is the host whose
`issues/new` takes `title` and `body`. The game's card is
`release.repo` ("The game misbehaves"); the CLI's is `cli.url` ("The
build or this wizard", suggested, as the board marks it). A private
game has no game card; a config with neither has no section 2.

GitHub refuses or cuts URLs past about 8 KB. Windows' shell, which
opens the browser through `url.dll`, has INTERNET_MAX_URL_LENGTH (2083)
in places. The limit is 8000 bytes, 2000 on Windows. Past it, the link
carries the title and a one-line body ("The report is on the
clipboard: paste it here."), the tap copies the report first, and the
page says so under the cards before any tap. The decision is made once
for the page: when any card's link would not hold the report, every
card takes the short body and copies, and the note under the cards
says to paste instead of "filled in". The wizard opens the URL
with the browser (`openLink`) and sends nothing itself.

### D5. Colours and the Failed card

Copy report is the primary (#296ff6): the board fills it in the deeper
blue, but the user keeps that for Next and Start. The step numbers are
grey badges. The suggested card takes the primary ring, two wide, as a
chosen card does.

The Failed page's help card becomes the board's: the help glyph,
"Stuck? Send a help report", its sub-line and a neutral "Make a help
report". The exit status, the logs' folder and its button move into
the report (the report's text and Open the log folder, which opens the
failed part's log folder, or the wizard's log's).

### D6. The error box

The error box keeps its sentence, the log path and its buttons, and
gets Get help, which opens the report with the box's error in it. The
report closes any report already open first, so a report opened from an
error box over a report replaces it.

## Risks

- A user, full or computer name that is also an ordinary word
  (`Build`, `test`) is replaced where it stands as a word; the report
  then reads `<user>` in a place it did not need to. Accepted: the
  other way leaks a name.
- The free memory is the check's, not the moment's: doctor measured it
  when getting ready ran.
- Save as a file… runs the system's dialog on its own goroutine and
  hands the path back through `fyne.Do`, so the window keeps drawing a
  running build behind it. The wizard's other pickers still block the
  loop; they are never open during a build.
