package screens

import (
	"errors"
	"fmt"
	"net/url"
	"os"
	"os/exec"
	"os/user"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"time"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/dialog"
	"fyne.io/fyne/v2/driver/desktop"
	"fyne.io/fyne/v2/layout"
	"fyne.io/fyne/v2/storage"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"
	"github.com/ncruces/zenity"

	"wizard/internal/hostinfo"
)

// The issue link's most bytes (the p3 D4): GitHub refuses or cuts a
// longer one at about 8 KB, and Windows' shell, which hands the link to
// the browser, stops at INTERNET_MAX_URL_LENGTH (2083) in places.
const (
	issueMax        = 8000
	issueMaxWindows = 2000
	issueTitleMax   = 120
	// reportHeight is the report's text as the board draws it: a few
	// lines in view, the rest a scroll away.
	reportHeight = 168
)

func maxIssueURL(goos string) int {
	if goos == "windows" {
		return issueMaxWindows
	}
	return issueMax
}

// scrubber takes the player out of the report (the p3 D3): the home
// folder in each spelling becomes ~, the names become placeholders, and
// e-mail addresses and digests go.
type scrubber struct {
	homes []*regexp.Regexp
	names []namedRE
}

type namedRE struct {
	name string
	re   *regexp.Regexp
	with string
}

var (
	emailRE = regexp.MustCompile(`[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}`)
	// The CLI's public pins are 7 or 12 digits; a digest of the dump or
	// of a build is 32 and up. Bounded by any non-hex character, not \b:
	// `_` is a word character, and build_<digest> is common.
	hashRE = regexp.MustCompile(`(^|[^0-9A-Fa-f])[0-9A-Fa-f]{32,}([^0-9A-Fa-f]|$)`)
	drive  = regexp.MustCompile(`^([A-Za-z]):[\\/](.*)$`)
	// usersDir is the backstop after the home rules: the folder after
	// Users or home names a user, whatever its spelling (an 8.3 short
	// name, /var/home behind /home, another user's home).
	usersDir = regexp.MustCompile(`(?i)([A-Za-z]:[\\/]+|/)(Users|home)([\\/]+)[^\\/\s"'<>]+`)
)

var placeholders = []string{"user", "computer", "email", "hash"}

// minName is a name's shortest length to be replaced: a shorter one
// would take ordinary words with it.
const minName = 3

// newScrubber scrubs home, its other forms (more: Windows' short
// name) and the names; fold ignores case, as the host's file names do on
// Windows and macOS.
func newScrubber(home string, users []string, host string, fold bool, more ...string) *scrubber {
	s := &scrubber{}
	flags := ""
	if fold {
		flags = "(?i)"
	}
	var spell []string
	for _, h := range append([]string{home}, more...) {
		h = strings.TrimRight(h, `/\`)
		if len(h) < minName {
			continue
		}
		// As it is, with the other slash, with the backslashes doubled as
		// Python's repr prints them, and as MSYS spells a drive.
		back := strings.ReplaceAll(h, "/", `\`)
		spell = append(spell, h, strings.ReplaceAll(h, `\`, "/"), back, strings.ReplaceAll(back, `\`, `\\`))
		if m := drive.FindStringSubmatch(h); m != nil {
			spell = append(spell, "/"+strings.ToLower(m[1])+"/"+strings.ReplaceAll(m[2], `\`, "/"))
		}
	}
	slices.Sort(spell)
	spell = slices.Compact(spell)
	// The longest first: the doubled spelling holds the plain one.
	slices.SortStableFunc(spell, func(a, b string) int { return len(b) - len(a) })
	for _, h := range spell {
		// The home ends where a name could not go on: /Users/al is not
		// /Users/alice's home.
		s.homes = append(s.homes, regexp.MustCompile(flags+`(`+regexp.QuoteMeta(h)+`)([^A-Za-z0-9_-]|$)`))
	}
	add := func(name, with string) {
		name = strings.TrimSpace(name)
		// A placeholder's own word would be replaced inside the
		// placeholder.
		if len([]rune(name)) < minName || slices.Contains(placeholders, strings.ToLower(name)) || slices.ContainsFunc(s.names, func(n namedRE) bool { return strings.EqualFold(n.name, name) }) {
			return
		}
		// A name is replaced where it stands as a word: letters and digits
		// around it would make it part of another word. Always case-blind:
		// a name typed in another case is the same name.
		s.names = append(s.names, namedRE{name, regexp.MustCompile(`(?i)(^|[^A-Za-z0-9])` + regexp.QuoteMeta(name) + `([^A-Za-z0-9]|$)`), with})
	}
	for _, u := range users {
		add(u, "<user>")
		// A full name's words are names too.
		if f := strings.Fields(u); len(f) > 1 {
			for _, p := range f {
				add(p, "<user>")
			}
		}
	}
	add(host, "<computer>")
	// The longest first: a computer named after its user goes whole.
	slices.SortStableFunc(s.names, func(a, b namedRE) int { return len(b.name) - len(a.name) })
	return s
}

// hostScrubber is the scrubber for this computer and its user.
func hostScrubber() *scrubber {
	home, _ := os.UserHomeDir()
	var users []string
	if u, err := user.Current(); err == nil {
		// Windows names the user DOMAIN\name.
		users = append(users, u.Username[strings.LastIndex(u.Username, `\`)+1:], u.Name)
	}
	if home != "" {
		users = append(users, filepath.Base(home))
	}
	host, _ := os.Hostname()
	host, _, _ = strings.Cut(host, ".")
	users, host = hostNames(users, host, hostinfo.IsDeck())
	var more []string
	if home != "" {
		more = append(more, shortPath(home))
	}
	return newScrubber(home, users, host, runtime.GOOS == "windows" || runtime.GOOS == "darwin", more...)
}

// hostNames drops the Steam Deck's stock names, deck and steamdeck:
// every Deck has them, so they name nobody, and "Steam Deck" in a line
// would read "Steam <user>".
func hostNames(users []string, host string, deck bool) ([]string, string) {
	if !deck {
		return users, host
	}
	users = slices.DeleteFunc(slices.Clone(users), func(u string) bool { return strings.EqualFold(u, "deck") })
	if strings.EqualFold(host, "steamdeck") {
		host = ""
	}
	return users, host
}

func (s *scrubber) scrub(text string) string {
	for _, re := range s.homes {
		text = re.ReplaceAllString(text, "~${2}")
	}
	text = usersDir.ReplaceAllString(text, "${1}${2}${3}<user>")
	text = emailRE.ReplaceAllString(text, "<email>")
	for _, n := range s.names {
		// Twice: two names one character apart share the character
		// between them, which the first pass has taken.
		for range 2 {
			text = n.re.ReplaceAllString(text, "${1}"+n.with+"${2}")
		}
	}
	// Twice: the character between two digests ends the first and
	// starts the second.
	for range 2 {
		text = hashRE.ReplaceAllString(text, "${1}<hash>${2}")
	}
	return text
}

// issuesBase is the repo's page on GitHub, and its name, when repo is a
// GitHub repo: https://github.com/<owner>/<name>, a .git or a trailing
// slash dropped. Any other host takes no prefilled issue.
func issuesBase(repo string) (base, name string, ok bool) {
	u, err := url.Parse(strings.TrimSpace(repo))
	if err != nil || u.Scheme != "https" || !strings.EqualFold(u.Host, "github.com") ||
		u.User != nil || u.RawQuery != "" || u.Fragment != "" {
		return "", "", false
	}
	parts := strings.Split(strings.TrimSuffix(strings.Trim(u.Path, "/"), ".git"), "/")
	// A part starting with a dot (., ..) would walk to another page.
	if len(parts) != 2 || !repoPart.MatchString(parts[0]) || !repoPart.MatchString(parts[1]) ||
		strings.HasPrefix(parts[0], ".") || strings.HasPrefix(parts[1], ".") {
		return "", "", false
	}
	return "https://github.com/" + parts[0] + "/" + parts[1], parts[1], true
}

var repoPart = regexp.MustCompile(`^[A-Za-z0-9._-]+$`)

// issueURL is the new-issue link with the title and body filled in;
// past limit bytes the body is the line that says to paste the report,
// and full is false.
func issueURL(base, title, body string, limit int) (u string, full bool) {
	link := func(b string) string {
		return base + "/issues/new?" + url.Values{"title": {title}, "body": {b}}.Encode()
	}
	if u = link(body); len(u) <= limit {
		return u, true
	}
	return link(issuePaste), false
}

// helpReport is the report and the issue's title (the p3 D2), from the
// state the wizard holds and scrubbed. err is an error box's error, nil
// from Get help. While a build runs it reads the clock and the log
// pane, never the build's progress, which the build's goroutine feeds.
func (w *Wizard) helpReport(err error) (title, body string) {
	c := w.opt.Cfg
	game := c.Game.Name
	lines := []string{fmt.Sprintf(techReportHead, game), w.pinsText(),
		fmt.Sprintf(techComputer, strings.Join(w.computerFacts(), " · ")), w.pathLine()}
	if w.env != nil && w.env.Checked > 0 {
		lines = append(lines, fmt.Sprintf(techDownloads, w.env.Checked))
	}
	var tail []string
	title = fmt.Sprintf(techTitleHelp, game)
	switch f := w.lastFailure(); {
	case err != nil:
		title = fmt.Sprintf(techTitleError, game)
		lines = append(lines, fmt.Sprintf(techError, err), fmt.Sprintf(techPage, w.pages[w.cur].title))
	case w.building:
		lines = append(lines, fmt.Sprintf(techBuilding, fmtClock(time.Since(w.buildStart))))
		tail = w.buildLog.Tail(tailLines)
	case errors.Is(w.buildErr, errCanceled):
		lines = append(lines, techCanceled)
	case f != nil:
		title = fmt.Sprintf(techTitleBuild, game, f.Step)
		where := []string{f.Step}
		if t := w.failedTarget(f); t != "" {
			where = append(where, t)
		}
		var ee *exec.ExitError
		if errors.As(f.Err, &ee) {
			where = append(where, fmt.Sprintf(techExit, ee.ExitCode()))
		} else if f.Err != nil {
			where = append(where, f.Err.Error())
		}
		if !w.buildStart.IsZero() && !w.buildEnd.IsZero() {
			where = append(where, fmt.Sprintf(techAfter, fmtClock(w.buildEnd.Sub(w.buildStart))))
		}
		lines = append(lines, fmt.Sprintf(techStopped, strings.Join(where, " · ")))
		if f.Cmd != "" {
			lines = append(lines, fmt.Sprintf(techCommand, f.Cmd))
		}
		if l := w.failedLog(f); l != "" {
			lines = append(lines, fmt.Sprintf(techLog, l))
		}
		tail = f.Tail
	case w.checksErr != nil:
		title = fmt.Sprintf(techTitleReady, game)
		lines = append(lines, fmt.Sprintf(techReady, w.checksErr))
		tail = w.checksLog.Tail(tailLines)
	default:
		lines = append(lines, fmt.Sprintf(techPage, w.pages[w.cur].title))
	}
	if ex := failureExcerpt(tail); len(ex) > 0 {
		lines = append(lines, techLast, "```text")
		lines = append(lines, ex...)
		lines = append(lines, "```")
	}
	return cut(w.scrub.scrub(title), issueTitleMax), w.scrub.scrub(strings.Join(lines, "\n"))
}

// lastFailure is the build's failure once it stopped on its own: the
// first failed platform's, or one made from the bare error with the
// log's last lines. nil while it runs, after it made everything, or when
// the player stopped it.
func (w *Wizard) lastFailure() *buildFailure {
	if w.building || w.buildErr == nil || errors.Is(w.buildErr, errCanceled) {
		return nil
	}
	var f *buildFailure
	if !errors.As(w.buildErr, &f) {
		f = &buildFailure{Step: buildPrepare, Err: w.buildErr, Tail: w.buildLog.Tail(tailLines)}
		if w.prog != nil {
			f.Step = failedStep(w.prog)
		}
	}
	return f
}

// failedTarget is the platform f stopped, when the run built several.
func (w *Wizard) failedTarget(f *buildFailure) string {
	if len(w.results) < 2 {
		return ""
	}
	for _, r := range w.results {
		if r.Err == error(f) {
			return r.Target
		}
	}
	return ""
}

// failedLog is the failed platform's log, not the last platform's: ""
// when the build stopped before it had one. Only once the build ended,
// as it reads the progress.
func (w *Wizard) failedLog(f *buildFailure) string {
	switch {
	case f != nil && f.Log != "":
		return f.Log
	case w.prog != nil:
		return w.prog.Log
	}
	return ""
}

// failedLogDir is the folder of failedLog, else the game's build logs:
// "" before getting ready made the game's folder.
func (w *Wizard) failedLogDir(f *buildFailure) string {
	switch {
	case w.failedLog(f) != "":
		return filepath.Dir(w.failedLog(f))
	case w.env != nil:
		return filepath.Join(w.env.Game, "build-logs")
	}
	return ""
}

// computerFacts are the Computer line's parts: the OS and its arch,
// memory and cores, doctor's when getting ready ran.
func (w *Wizard) computerFacts() []string {
	osName, arch := hostinfo.OS(), runtime.GOARCH
	if d := w.doctor; d != nil && d.Host.OS != "" {
		osName, arch = d.Host.OS, d.Host.Arch
	}
	if hostinfo.IsDeck() {
		osName = "steamos"
	}
	facts := []string{strings.TrimSpace(osName + " " + arch)}
	cores := runtime.NumCPU()
	if d := w.doctor; d != nil && d.Resources != nil {
		r := d.Resources
		switch {
		case r.MemTotal != nil && r.MemAvailable != nil:
			facts = append(facts, fmt.Sprintf(techMemory, sizeText(*r.MemTotal), sizeText(*r.MemAvailable)))
		case r.MemTotal != nil:
			facts = append(facts, fmt.Sprintf(techMemoryTotal, sizeText(*r.MemTotal)))
		}
		if r.Cores != nil {
			cores = *r.Cores
		}
	}
	return append(facts, fmt.Sprintf(techCores, cores))
}

// pathLine is the Path line: the path, the platforms and the options
// that differ from their defaults (a bool on as its key).
func (w *Wizard) pathLine() string {
	path := techNoPath
	switch {
	case w.st.Update():
		path = techUpdate
	case w.st.Path != "":
		path = techFresh
	}
	targets := strings.Join(w.st.Builds(), ", ")
	if targets == "" {
		targets = techNone
	}
	var opts []string
	for _, o := range w.opt.Cfg.Options {
		v := w.st.Value(o.Key)
		if v == "" || v == o.DefaultValue() {
			continue
		}
		if o.Kind == "bool" && v == "true" {
			opts = append(opts, o.Key)
		} else {
			opts = append(opts, o.Key+"="+v)
		}
	}
	if w.st.Clean {
		opts = append(opts, techClean)
	}
	if w.st.Jobs > 0 {
		opts = append(opts, fmt.Sprintf(techJobs, w.st.Jobs))
	}
	list := strings.Join(opts, ", ")
	if list == "" {
		list = techDefaults
	}
	return fmt.Sprintf(techPath, path, targets, list)
}

// helpSize is the report's size in a window this big: the page's, less
// a margin.
func helpSize(win fyne.Size) fyne.Size {
	return fyne.NewSize(max(min(680, win.Width-48), 0), max(min(600, win.Height-48), 0))
}

// showHelp is Get help: the report of where the wizard is.
func (w *Wizard) showHelp() { w.showHelpFor(nil) }

// refreshHelp reopens an open report on the state as it is now: a build
// that ended under it would leave its copy, save and links on the
// building report, without the failure they are for.
func (w *Wizard) refreshHelp() {
	if w.helpD != nil {
		w.showHelpFor(w.helpErr)
	}
}

// showHelpFor opens the report over the page (the p3 D1), err an error
// box's error; a report already open closes first, so the newest one
// shows.
func (w *Wizard) showHelpFor(err error) {
	d, _ := w.helpDialog(err)
	d.Show()
}

// helpLink is one place to post: the card's words and its issue page.
type helpLink struct {
	title, sub, base string
	suggested        bool
}

// helpLinks are the config's GitHub repos (the p3 D4): the game's
// unless it is private, the CLI's, which the board suggests; the one
// card when there is one.
func (w *Wizard) helpLinks() []helpLink {
	c := w.opt.Cfg
	var links []helpLink
	if base, name, ok := issuesBase(c.Release.Repo); ok && !c.Private {
		links = append(links, helpLink{title: helpGameCard, sub: fmt.Sprintf(helpOnGitHub, name), base: base})
	}
	if base, name, ok := issuesBase(c.CLI.URL); ok && !slices.ContainsFunc(links, func(l helpLink) bool { return l.base == base }) {
		links = append(links, helpLink{title: helpBuildCard, sub: fmt.Sprintf(helpOnGitHub, name), base: base})
	}
	if len(links) > 0 {
		links[len(links)-1].suggested = true
		links[len(links)-1].sub += helpSuggested
	}
	return links
}

// helpDialog is the report (the board's HelpReport): 1 Copy the report,
// its text, the privacy line and its buttons; 2 Post it where it helps,
// a card per repo. body is the dialog's content, for the tests.
func (w *Wizard) helpDialog(err error) (_ dialog.Dialog, body fyne.CanvasObject) {
	if w.helpD != nil {
		w.helpD.Hide()
	}
	title, report := w.helpReport(err)
	logDir := w.logFile()
	if f := w.lastFailure(); f != nil {
		if d := w.failedLogDir(f); d != "" {
			logDir = d
		}
	}
	// What a button did, under the buttons: hidden until there is
	// something to say.
	status := smallText("", "")
	status.Hide()
	say := func(text string) { status.SetText(text); status.Show() }
	copyBtn := widget.NewButtonWithIcon(copyReportText, theme.ContentCopyIcon(), func() {
		fyne.CurrentApp().Clipboard().SetContent(report)
		say(helpCopied)
	})
	// The control blue, not Next's: the user keeps the deeper one for
	// moving on.
	copyBtn.Importance = widget.HighImportance
	save := widget.NewButtonWithIcon(saveReportText, theme.DocumentSaveIcon(), func() { w.saveReport(report, say) })
	logs := widget.NewButtonWithIcon(openLogFolder, theme.FolderOpenIcon(), func() { w.openFolder(logDir) })
	logs.Importance = widget.LowImportance
	text := mono(report)
	scroll := container.NewVScroll(text)
	scroll.SetMinSize(fyne.NewSize(0, reportHeight))
	shield := widget.NewIcon(theme.NewSuccessThemedResource(theme.ConfirmIcon()))
	items := []fyne.CanvasObject{para(helpIntro), helpStep(1, helpCopyStep), card(scroll),
		container.NewBorder(nil, nil, container.NewVBox(layout.NewSpacer(), shield, layout.NewSpacer()), nil,
			smallText(helpPrivacy, "")),
		container.NewHBox(copyBtn, save, logs), status, helpStep(2, helpPostStep)}
	links := w.helpLinks()
	if len(links) == 0 {
		items = append(items, para(helpNowhere))
	} else {
		// One decision for every card, as the page states it once: when
		// any link cannot hold the report, every card carries the short
		// body and copies the report.
		limit := maxIssueURL(hostinfo.OS())
		full := true
		for _, l := range links {
			_, fits := issueURL(l.base, title, report, limit)
			full = full && fits
		}
		var cards []fyne.CanvasObject
		for _, l := range links {
			u, _ := issueURL(l.base, title, report, limit)
			if !full {
				u, _ = issueURL(l.base, title, issuePaste, limit)
			}
			cards = append(cards, newLinkCard(l.title, l.sub, l.suggested, func() {
				if !full {
					// The link does not hold it: the clipboard does, before
					// the page opens.
					fyne.CurrentApp().Clipboard().SetContent(report)
					say(helpPasteNow)
				}
				w.openLink(u)
			}))
		}
		note := helpPostNote
		if !full {
			items = append(items, blockedLine(helpTooLong))
			note = helpPostNoteCopy
		}
		items = append(items, container.NewGridWithColumns(len(cards), cards...), hintText(note))
	}
	body = container.NewVScroll(container.NewVBox(items...))
	d := dialog.NewCustom(helpTitle, closeText, body, w.win)
	d.SetOnClosed(func() {
		if w.helpD == d {
			w.helpD, w.helpBody = nil, nil
		}
	})
	w.helpD, w.helpErr, w.helpBody = d, err, body
	w.fitDialogs(w.win.Canvas().Size())
	return d, body
}

// helpCard is the Failed page's card (the board's): the help glyph,
// what the report is, and Make a help report, which opens it.
func (w *Wizard) helpCard() fyne.CanvasObject {
	icon := widget.NewIcon(theme.NewPrimaryThemedResource(theme.HelpIcon()))
	makeBtn := widget.NewButton(helpCardButton, w.showHelp)
	words := container.New(layout.NewCustomPaddedVBoxLayout(0), heading(helpCardTitle, sizeCardTitle), smallText(helpCardSub, ""))
	return card(container.NewBorder(nil, nil,
		container.NewCenter(container.NewGridWrap(fyne.NewSquareSize(28), icon)),
		container.NewCenter(makeBtn), words))
}

// helpStep is a step of the report: its number in a grey badge, then
// its words.
func helpStep(n int, text string) fyne.CanvasObject {
	return container.NewBorder(nil, nil,
		container.NewVBox(layout.NewSpacer(), badge(pillNeutral, fmt.Sprint(n)), layout.NewSpacer()), nil,
		heading(text, sizeCardTitle))
}

// saveReport is Save as a file…: the system's save dialog, then the
// report written where the player chose.
func (w *Wizard) saveReport(report string, say func(string)) {
	w.pickSave(saveReportTitle, w.opt.Cfg.Game.Slug+"-help-report.txt", func(p string) {
		if p == "" {
			return
		}
		if err := os.WriteFile(p, []byte(report), 0o644); err != nil {
			w.Logf("save the help report: %v", err)
			say(helpNotSaved)
			return
		}
		say(fmt.Sprintf(helpSaved, p))
	})
}

// pickFile is the system's save dialog, Fyne's when there is none; set
// gets "" on a cancel.
func (w *Wizard) pickFile(title, name string, set func(string)) {
	if !w.opt.NoDialog {
		// Off the UI goroutine: the report can be open over a running
		// build, whose clock and checklist must go on drawing while the
		// system's dialog waits.
		go func() {
			p, err := zenity.SelectFileSave(zenity.Title(title), zenity.Filename(name), zenity.ConfirmOverwrite())
			fyne.Do(func() {
				if err == nil || errors.Is(err, zenity.ErrCanceled) {
					set(p)
					return
				}
				w.Logf("save dialog: %v; using Fyne's", err)
				w.fyneSave(name, set)
			})
		}()
		return
	}
	w.fyneSave(name, set)
}

// fyneSave is Fyne's save dialog, in the home folder.
func (w *Wizard) fyneSave(name string, set func(string)) {
	d := dialog.NewFileSave(func(wc fyne.URIWriteCloser, err error) {
		if wc == nil || err != nil {
			set("")
			return
		}
		// The file is written by path, as the system dialog's is.
		p := wc.URI().Path()
		_ = wc.Close()
		set(p)
	}, w.win)
	d.SetFileName(name)
	if home, err := os.UserHomeDir(); err == nil {
		if l, err := storage.ListerForURI(storage.NewFileURI(home)); err == nil {
			d.SetLocation(l)
		}
	}
	d.Show()
}

// externalIcon is the board's open-in-new glyph (Material's, as Fyne's
// own icons are): the card leaves the wizard for the browser.
var externalIcon = theme.NewThemedResource(fyne.NewStaticResource("open-in-new.svg", []byte(
	`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="#000" d="M19 19H5V5h7V3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7h-2v7zM14 3v2h3.59l-9.83 9.83 1.41 1.41L19 6.41V10h2V3h-7z"/></svg>`)))

// linkCard is a place to post the report: its title, the repo's line
// and the open-in-new glyph; the suggested one takes the primary ring,
// as a chosen card does.
type linkCard struct {
	widget.BaseWidget
	title, sub string
	suggested  bool
	tapped     func()
	hovered    bool
	focused    bool
}

func newLinkCard(title, sub string, suggested bool, tapped func()) *linkCard {
	c := &linkCard{title: title, sub: sub, suggested: suggested, tapped: tapped}
	c.ExtendBaseWidget(c)
	return c
}

func (c *linkCard) CreateRenderer() fyne.WidgetRenderer {
	// Rich text, as choiceCard's: a Label would take the card's taps.
	title := widget.NewRichText(&widget.TextSegment{Text: c.title, Style: widget.RichTextStyle{
		SizeName: sizeCardTitle, TextStyle: fyne.TextStyle{Bold: true}, ColorName: theme.ColorNameForeground}})
	title.Wrapping = fyne.TextWrapWord
	words := container.New(layout.NewCustomPaddedVBoxLayout(0), title, smallText(c.sub, ""))
	icon := widget.NewIcon(externalIcon)
	bg := newPanel(container.NewBorder(nil, nil, nil, container.NewVBox(icon), words), colorChoice, colorRing)
	r := &linkRenderer{c: c, bg: bg}
	r.Refresh()
	return r
}

func (c *linkCard) Tapped(*fyne.PointEvent) {
	if c.tapped != nil {
		c.tapped()
	}
}

func (c *linkCard) MouseIn(*desktop.MouseEvent)    { c.hovered = true; c.Refresh() }
func (c *linkCard) MouseMoved(*desktop.MouseEvent) {}
func (c *linkCard) MouseOut()                      { c.hovered = false; c.Refresh() }
func (c *linkCard) Cursor() desktop.Cursor         { return desktop.PointerCursor }
func (c *linkCard) FocusGained()                   { c.focused = true; c.Refresh() }
func (c *linkCard) FocusLost()                     { c.focused = false; c.Refresh() }
func (c *linkCard) TypedRune(rune)                 {}
func (c *linkCard) TypedKey(e *fyne.KeyEvent) {
	switch e.Name {
	case fyne.KeySpace, fyne.KeyReturn, fyne.KeyEnter:
		c.Tapped(nil)
	}
}

type linkRenderer struct {
	c  *linkCard
	bg *panel
}

func (r *linkRenderer) Layout(s fyne.Size)           { r.bg.Resize(s) }
func (r *linkRenderer) MinSize() fyne.Size           { return r.bg.MinSize() }
func (r *linkRenderer) Objects() []fyne.CanvasObject { return []fyne.CanvasObject{r.bg} }
func (r *linkRenderer) Destroy()                     {}

func (r *linkRenderer) Refresh() {
	r.bg.ring, r.bg.ringWidth = colorRing, 1
	if r.c.suggested {
		r.bg.ring, r.bg.ringWidth = theme.ColorNamePrimary, 2
	}
	r.bg.tint = ""
	switch {
	case r.c.focused:
		r.bg.tint = theme.ColorNameFocus
	case r.c.hovered:
		r.bg.tint = theme.ColorNameHover
	}
	r.bg.Refresh()
}
