package screens

import (
	"errors"
	"fmt"
	"net/url"
	"os"
	"os/user"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"
	"unicode/utf8"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/test"
	"fyne.io/fyne/v2/widget"

	"wizard/internal/hostinfo"
	"wizard/internal/model"
	"wizard/internal/runner"
)

// The home folder in every spelling a log prints it, the names as words,
// e-mail and digests go; the public pins and ordinary words stay.
func TestScrub(t *testing.T) {
	mac := newScrubber("/Users/alice", []string{"alice", "Alice Smith", "al"}, "alice-mbp", true)
	for in, want := range map[string]string{
		"/Users/alice/blinx/src":                       "~/blinx/src",
		"in /users/ALICE.":                             "in ~.",
		"/Users/alice":                                 "~",
		"/Users/alicex/keep":                           "/Users/<user>/keep",
		"built by alice on alice-mbp":                  "built by <user> on <computer>",
		"Alice Smith's build":                          "<user>'s build",
		"also al":                                      "also al",
		"mail alice@example.org now":                   "mail <email> now",
		"sha 0123456789abcdef0123456789abcdef01234567": "sha <hash>",
		"pin 1a2b3c4d5e6f stays":                       "pin 1a2b3c4d5e6f stays",
		"palace":                                       "palace",
		"alice_alice":                                  "<user>_<user>",
		"build_0123456789abcdef0123456789abcdef01234567":                    "build_<hash>",
		"0123456789abcdef0123456789abcdef:0123456789abcdef0123456789abcdef": "<hash>:<hash>",
		"/System/Volumes/Data/Users/bob/x":                                  "/System/Volumes/Data/Users/<user>/x",
	} {
		if got := mac.scrub(in); got != want {
			t.Errorf("scrub(%q) = %q, want %q", in, got, want)
		}
	}
	win := newScrubber(`C:\Users\Bob`, []string{"Bob"}, "DESKTOP-1", true)
	for in, want := range map[string]string{
		`C:\Users\Bob\AppData\x`: `~\AppData\x`,
		`c:\users\bob\x`:         `~\x`,
		`C:/Users/Bob/x`:         `~/x`,
		`'C:\\Users\\Bob\\x'`:    `'~\\x'`,
		`/c/Users/Bob/x`:         `~/x`,
		`on DESKTOP-1`:           `on <computer>`,
	} {
		if got := win.scrub(in); got != want {
			t.Errorf("scrub(%q) = %q, want %q", in, got, want)
		}
	}
	// Windows' 8.3 form of a long profile name: as a home spelling when
	// the host gives it, and the folder after Users when it does not.
	long := `C:\Users\johnsmith`
	short := newScrubber(long, []string{"johnsmith", "John Smith"}, "", true, `C:\Users\JOHNSM~1`)
	if got := short.scrub(`C:\Users\JOHNSM~1\AppData\Local\Temp\x`); got != `~\AppData\Local\Temp\x` {
		t.Errorf("short home: %q", got)
	}
	if got := newScrubber(long, []string{"johnsmith"}, "", true).scrub(`C:\Users\JOHNSM~1\Temp\x`); got != `C:\Users\<user>\Temp\x` {
		t.Errorf("short backstop: %q", got)
	}
	// Bazzite's /home is /var/home behind a link, and a name under
	// minName is not replaced as a word: the folder rule still takes it.
	bz := newScrubber("/var/home/al", []string{"al"}, "", false)
	if got := bz.scrub("/home/al/x /var/home/al/x"); got != "/home/<user>/x ~/x" {
		t.Errorf("var/home: %q", got)
	}
	// Linux keeps case: another case is another folder, but a name is the
	// same name.
	lin := newScrubber("/home/carol", []string{"carol"}, "", false)
	if got := lin.scrub("/HOME/carol/x /home/carol/x"); got != "/HOME/<user>/x ~/x" {
		t.Errorf("linux: %q", got)
	}
	// The Deck's stock names name nobody: "Steam Deck" stays.
	users, host := hostNames([]string{"deck", "Deck"}, "steamdeck", true)
	if got := newScrubber("/home/deck", users, host, false).scrub("Steam Deck on steamdeck, /home/deck/x"); got != "Steam Deck on steamdeck, ~/x" {
		t.Errorf("deck: %q", got)
	}
	if users, host := hostNames([]string{"deck"}, "steamdeck", false); len(users) != 1 || host != "steamdeck" {
		t.Errorf("not a deck: %v %q", users, host)
	}
	// A user called "user" would be replaced inside its own placeholder.
	if got := newScrubber("", []string{"user"}, "", true).scrub("user"); got != "user" {
		t.Errorf("placeholder name: %q", got)
	}
	// One rule per spelling: a Windows home as is (its backslash form is
	// the same), with slashes, doubled, and as MSYS spells it.
	if n := len(newScrubber(`C:\Users\Bob`, nil, "", true).homes); n != 4 {
		t.Errorf("%d home rules", n)
	}
}

// This computer's own home and user name are gone from the report.
func TestHostScrubber(t *testing.T) {
	home, err := os.UserHomeDir()
	if err != nil {
		t.Skip(err)
	}
	u, err := user.Current()
	if err != nil {
		t.Skip(err)
	}
	name := u.Username[strings.LastIndex(u.Username, `\`)+1:]
	got := hostScrubber().scrub(filepath.Join(home, "x") + " by " + name)
	if len(home) >= minName && strings.Contains(got, home) {
		t.Errorf("home in %q", got)
	}
	if len(name) >= minName && !slices.Contains(placeholders, strings.ToLower(name)) && strings.Contains(got, name) {
		t.Errorf("user in %q", got)
	}
}

func TestIssuesBase(t *testing.T) {
	for in, want := range map[string]string{
		"https://github.com/owner/game-recomp.git": "https://github.com/owner/game-recomp",
		"https://github.com/owner/game/":           "https://github.com/owner/game",
		"https://GitHub.com/owner/game":            "https://github.com/owner/game",
		"http://github.com/owner/game":             "",
		"https://gitlab.com/owner/game":            "",
		"https://github.com/owner":                 "",
		"https://github.com/owner/game/tree/main":  "",
		"https://x@github.com/owner/game":          "",
		"https://github.com/owner/game?x=1":        "",
		"https://github.com/../x":                  "",
		"https://github.com/owner/..":              "",
		"https://github.com/owner/.hidden":         "",
		"https://github.com:443/owner/game":        "",
		"https://www.github.com/owner/game":        "",
		"":                                         "",
	} {
		if got, _, _ := issuesBase(in); got != want {
			t.Errorf("issuesBase(%q) = %q, want %q", in, got, want)
		}
	}
	if _, name, _ := issuesBase("https://github.com/o/n.git"); name != "n" {
		t.Errorf("name %q", name)
	}
}

// The body goes whole when the link holds it; past the limit the link
// says to paste, and still fits.
func TestIssueURL(t *testing.T) {
	base := "https://github.com/o/n"
	body := "### r\nline & more + ünïcode\n```text\nx\n```"
	u, full := issueURL(base, "t: x", body, 8000)
	if !full || !strings.HasPrefix(u, base+"/issues/new?") {
		t.Fatalf("%q %v", u, full)
	}
	p, err := url.Parse(u)
	if err != nil {
		t.Fatal(err)
	}
	if q := p.Query(); q.Get("body") != body || q.Get("title") != "t: x" {
		t.Errorf("round trip: %q", q)
	}
	long := strings.Repeat("a line of the log\n", 200)
	u, full = issueURL(base, "t", long, maxIssueURL("windows"))
	p, _ = url.Parse(u)
	if full || len(u) > issueMaxWindows || p.Query().Get("body") != issuePaste {
		t.Errorf("fallback: %v %d %q", full, len(u), u)
	}
	// A long title in another script, cut as the report cuts it, still
	// leaves the fallback inside Windows' limit.
	title := cut(strings.Repeat("ビルドが止まった ", 40), issueTitleMax)
	if u, full = issueURL(base, title, long, issueMaxWindows); full || len(u) > issueMaxWindows {
		t.Errorf("multibyte fallback: %v %d", full, len(u))
	}
	if maxIssueURL("windows") != issueMaxWindows || maxIssueURL("macos") != issueMax || maxIssueURL("linux") != issueMax {
		t.Error("limits")
	}
}

// helpWizard is a wizard whose scrubber knows a made-up home.
func helpWizard(t *testing.T, a fyne.App) *Wizard {
	t.Helper()
	w := New(a, sampleOptions(t))
	inline(w)
	// The report reads the logs' lines, not their panes: a pending pane
	// flush would run on a timer goroutine and race the test.
	w.buildLog.after = func(time.Duration, func()) {}
	w.checksLog.after = func(time.Duration, func()) {}
	w.scrub = newScrubber("/home/tester", []string{"tester"}, "rig", false)
	var opened []string
	w.openLink = func(u string) { opened = append(opened, u) }
	t.Cleanup(func() {
		for _, u := range opened {
			if !strings.HasPrefix(u, "https://github.com/") {
				t.Errorf("opened %q", u)
			}
		}
	})
	return w
}

func TestHelpReport(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := helpWizard(t, a)
	w.doctor = loadDoctor(t, "doctor.json")
	w.setPath(model.PathFresh)
	if err := w.st.Set("hud_pack", "true"); err != nil {
		t.Fatal(err)
	}
	if err := w.st.Set("scale", "2"); err != nil {
		t.Fatal(err)
	}
	w.env = &Env{Root: "/home/tester/r", Game: "/home/tester/r/src", Checked: 4}
	w.checksErr = errors.New("clone into /home/tester/r/src failed on rig")
	w.checksLog.Append("fatal: /home/tester/r/src exists")
	title, body := w.helpReport(nil)
	game := w.opt.Cfg.Game.Name
	for _, want := range []string{fmt.Sprintf(techReportHead, game), w.pinsText(), "Computer: macos aarch64",
		"Path: Fresh build · platforms: " + strings.Join(w.st.Builds(), ", ") + " · options: scale=2, hud_pack",
		fmt.Sprintf(techDownloads, 4), "Stopped at: getting ready · clone into ~/r/src failed on <computer>",
		techLast, "fatal: ~/r/src exists"} {
		if !strings.Contains(body, want) {
			t.Errorf("no %q in:\n%s", want, body)
		}
	}
	if strings.Contains(body, "tester") || strings.Contains(title, "tester") {
		t.Errorf("the report names the player:\n%s", body)
	}
	if title != fmt.Sprintf(techTitleReady, game) {
		t.Errorf("title %q", title)
	}

	// A plain page: where the player is, and the defaults said as such.
	w.checksErr = nil
	w.st.Set("hud_pack", "false")
	w.st.Set("scale", "1")
	_, body = w.helpReport(nil)
	if !strings.Contains(body, "options: defaults") || !strings.Contains(body, fmt.Sprintf(techPage, w.pages[w.cur].title)) ||
		strings.Contains(body, techLast) {
		t.Errorf("plain page:\n%s", body)
	}

	// An error box's error, with the page it showed over.
	title, body = w.helpReport(errors.New("open /home/tester/x: denied"))
	if !strings.Contains(body, "Error: open ~/x: denied") || title != fmt.Sprintf(techTitleError, game) {
		t.Errorf("error box: %q\n%s", title, body)
	}

	// A failed build: its title, and with several platforms the one that
	// stopped and the time it ran.
	f := &buildFailure{Step: "package", Cmd: "./x package windows", Err: errors.New("bundle incomplete")}
	w.results = []targetResult{{Target: "steamos"}, {Target: "windows", Err: f}}
	w.buildErr = f
	w.buildStart = time.Now().Add(-412 * time.Second)
	w.buildEnd = w.buildStart.Add(412 * time.Second)
	title, body = w.helpReport(nil)
	if want := fmt.Sprintf(techStopped, "package · windows · bundle incomplete · 6:52 in"); !strings.Contains(body, want) {
		t.Errorf("no %q in:\n%s", want, body)
	}
	if title != fmt.Sprintf(techTitleBuild, game, "package") {
		t.Errorf("title %q", title)
	}
	f.Step = strings.Repeat("a long step name ", 20)
	if title, _ = w.helpReport(nil); utf8.RuneCountInString(title) != issueTitleMax || !strings.HasSuffix(title, "…") {
		t.Errorf("title not cut: %q", title)
	}
	w.results = nil

	// The player stopped the build.
	w.buildErr = errCanceled
	if _, body = w.helpReport(nil); !strings.Contains(body, techCanceled) {
		t.Errorf("canceled:\n%s", body)
	}
}

// While the build runs the report reads the clock and the log pane,
// never the progress the build's goroutine writes (-race checks).
func TestHelpWhileBuilding(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := helpWizard(t, a)
	w.prog = &runner.Progress{}
	w.building, w.buildStart = true, time.Now().Add(-90*time.Second)
	w.buildLog.Append("  recomp ... 1:30")
	done := make(chan struct{})
	go func() {
		defer close(done)
		for i := range 200 {
			w.prog.Label, w.prog.Log = fmt.Sprint(i), fmt.Sprint(i)
		}
	}()
	_, body := w.helpReport(nil)
	w.helpPage(nil)
	<-done
	if !strings.Contains(body, "Building: 1:3") || !strings.Contains(body, "recomp ... 1:30") {
		t.Errorf("building:\n%s", body)
	}
}

func TestHelpPage(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := helpWizard(t, a)
	var opened []string
	w.openLink = func(u string) { opened = append(opened, u) }
	body := w.helpPage(nil)
	_, report := w.helpReport(nil)
	got := shown(body)
	for _, want := range []string{helpIntro, helpCopyStep, report, helpPrivacy, copyReportText, saveReportText,
		openLogFolder, helpPostStep, helpGameCard, "blinx2-recomp, on GitHub", helpBuildCard,
		"xboxrecomp-cli, on GitHub" + helpSuggested, helpPostNote} {
		if !strings.Contains(got, want) {
			t.Errorf("no %q in:\n%s", want, got)
		}
	}
	if strings.Contains(got, helpTooLong) {
		t.Errorf("a short report says it is too long")
	}
	if b := buttonOf(t, body, copyReportText); b.Importance != widget.HighImportance {
		t.Errorf("Copy report is not the control blue")
	}
	test.Tap(buttonOf(t, body, copyReportText))
	if a.Clipboard().Content() != report || !strings.Contains(shown(body), helpCopied) {
		t.Errorf("Copy report copied %q", a.Clipboard().Content())
	}
	// Save writes the report where the player chose.
	p := filepath.Join(t.TempDir(), "r.txt")
	w.pickSave = func(_, name string, set func(string)) {
		if name != w.opt.Cfg.Game.Slug+"-help-report.txt" {
			t.Errorf("name %q", name)
		}
		set(p)
	}
	test.Tap(buttonOf(t, body, saveReportText))
	if b, err := os.ReadFile(p); err != nil || string(b) != report {
		t.Errorf("saved %q, %v", b, err)
	}
	// The cards open the repos' new issue, filled in.
	cards := linkCards(body)
	if len(cards) != 2 || cards[0].suggested || !cards[1].suggested {
		t.Fatalf("cards %+v", cards)
	}
	a.Clipboard().SetContent("")
	test.Tap(cards[1])
	if len(opened) != 1 || !strings.HasPrefix(opened[0], "https://github.com/apexJCL/xboxrecomp-cli/issues/new?") {
		t.Fatalf("opened %q", opened)
	}
	if u, _ := url.Parse(opened[0]); u.Query().Get("body") != report {
		t.Errorf("the link's body is not the report")
	}
	if a.Clipboard().Content() != "" {
		t.Errorf("a full link copied too")
	}
	// A second report replaces the first on the page.
	w.showHelpFor(nil, nil)
	first := w.helpBody
	w.showHelpFor(nil, nil)
	if w.helpBody == first || len(w.helpView.Objects) != 1 || w.helpView.Objects[0] != w.helpBody {
		t.Error("the newest report is not the one shown")
	}
	w.closeHelp()

	// A private game has no game card; with no GitHub repo at all, the
	// page says to send the report.
	w.opt.Cfg.Private = true
	body = w.helpPage(nil)
	if cards := linkCards(body); len(cards) != 1 || cards[0].title != helpBuildCard || !cards[0].suggested {
		t.Errorf("private: %+v", cards)
	}
	w.opt.Cfg.CLI.URL = "https://example.org/cli"
	body = w.helpPage(nil)
	if len(linkCards(body)) != 0 || !strings.Contains(shown(body), helpNowhere) {
		t.Errorf("no repo:\n%s", shown(body))
	}
}

// Past the link's limit the page says so first, and the card copies the
// report before the browser opens.
func TestHelpTooLong(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := helpWizard(t, a)
	var opened []string
	w.openLink = func(u string) { opened = append(opened, u) }
	// An error longer than any link holds, on every host.
	w.checksErr = errors.New(strings.Repeat("stopped ", 1200))
	for i := range 60 {
		w.checksLog.Append(fmt.Sprintf("error: line %d %s", i, strings.Repeat("x", 250)))
	}
	body := w.helpPage(nil)
	_, report := w.helpReport(nil)
	if got := shown(body); !strings.Contains(got, helpTooLong) || !strings.Contains(got, helpPostNoteCopy) || strings.Contains(got, helpPostNote) {
		t.Fatalf("warning and note:\n%s", got)
	}
	test.Tap(linkCards(body)[0])
	if a.Clipboard().Content() != report || !strings.Contains(shown(body), helpPasteNow) {
		t.Errorf("the report was not copied")
	}
	u, _ := url.Parse(opened[0])
	if u.Query().Get("body") != issuePaste || len(opened[0]) > issueMax {
		t.Errorf("fallback link %q", opened[0])
	}
}

// When one link holds the report and the other does not, the page says
// it once and every card does as it says: the short body, the report
// copied.
func TestHelpTooLongOneCard(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := helpWizard(t, a)
	var opened []string
	w.openLink = func(u string) { opened = append(opened, u) }
	w.opt.Cfg.CLI.URL = "https://github.com/apexJCL/xboxrecomp-cli-with-a-much-longer-name-than-the-game"
	game, _, _ := issuesBase(w.opt.Cfg.Release.Repo)
	cli, _, _ := issuesBase(w.opt.Cfg.CLI.URL)
	limit := maxIssueURL(hostinfo.OS())
	found := false
	for n := limit; n > 0 && !found; n-- {
		w.checksErr = errors.New(strings.Repeat("s", n))
		title, report := w.helpReport(nil)
		_, g := issueURL(game, title, report, limit)
		_, c := issueURL(cli, title, report, limit)
		found = g && !c
	}
	if !found {
		t.Fatal("no report fits one link only")
	}
	_, report := w.helpReport(nil)
	body := w.helpPage(nil)
	if !strings.Contains(shown(body), helpTooLong) {
		t.Fatalf("no warning")
	}
	for _, c := range linkCards(body) {
		a.Clipboard().SetContent("")
		test.Tap(c)
		u, _ := url.Parse(opened[len(opened)-1])
		if a.Clipboard().Content() != report || u.Query().Get("body") != issuePaste {
			t.Errorf("%s: copied %v, body %q", c.title, a.Clipboard().Content() == report, u.Query().Get("body"))
		}
	}
}

// A report opened during the build is remade when the build ends: its
// text, copy and links carry the failure.
func TestHelpRefreshAtBuildEnd(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := helpWizard(t, a)
	w.building, w.buildStart = true, time.Now().Add(-190*time.Second)
	w.buildLog.Append("  recomp ... 3:10")
	w.render(pBuild)
	w.showHelpFor(nil, nil)
	if !strings.Contains(shown(w.helpBody), "Building: 3:1") {
		t.Fatalf("not building:\n%s", shown(w.helpBody))
	}
	// Save tapped now, its dialog answered after the build ended, writes
	// the remade report.
	var answer func(string)
	w.pickSave = func(_, _ string, set func(string)) { answer = set }
	test.Tap(buttonOf(t, w.helpBody, saveReportText))
	old := w.helpBody
	w.buildEnded(nil, &buildFailure{Step: "package", Cmd: "./x package", Err: errors.New("bundle incomplete")})
	if !w.helpOpen || w.helpBody == old {
		t.Fatal("the report was not remade")
	}
	saved := filepath.Join(t.TempDir(), "report.txt")
	answer(saved)
	if b, err := os.ReadFile(saved); err != nil || !strings.Contains(string(b), "Stopped at: package") {
		t.Errorf("saved the old report: %v\n%s", err, b)
	}
	if !strings.Contains(shown(w.helpBody), saved) {
		t.Error("the remade report does not say it saved")
	}
	// Done showed under the report, which stays over it.
	if w.cur != pDone || w.title.Text != helpTitle || w.body.Visible() || !w.helpView.Visible() {
		t.Errorf("the page under the report showed through: page %d, title %q", w.cur, w.title.Text)
	}
	got := shown(w.helpBody)
	if !strings.Contains(got, "Stopped at: package") || strings.Contains(got, "Building:") {
		t.Errorf("stale report:\n%s", got)
	}
	test.Tap(buttonOf(t, w.helpBody, copyReportText))
	if !strings.Contains(a.Clipboard().Content(), "Command: ./x package") {
		t.Errorf("copied %q", a.Clipboard().Content())
	}
	// Back lands on Done, the page the build ended on.
	test.Tap(buttonOf(t, w.helpNav, backText))
	if w.helpOpen || w.cur != pDone || w.title.Text == helpTitle || !w.body.Visible() {
		t.Errorf("Back went to page %d, %q", w.cur, w.title.Text)
	}
	// No report open, none opened.
	w.building = true
	w.buildEnded(nil, errCanceled)
	if w.helpOpen {
		t.Error("a report opened by itself")
	}
}

// Get help is on the error box and on Platforms' stopped card.
func TestHelpEntries(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := helpWizard(t, a)
	w.win.Resize(fyne.NewSize(frameWidth, frameHeight))
	// The error box steps aside for the report and comes back with its
	// Back.
	d, box := w.errorDialog(errors.New("boom"))
	d.Show()
	test.Tap(buttonOf(t, box, helpButton))
	if !w.helpOpen || w.helpErr == nil || w.win.Canvas().Overlays().Top() != nil {
		t.Fatal("the error box's Get help opened no page")
	}
	if w.title.Text != helpTitlePlain {
		t.Errorf("an error box's report is headed %q", w.title.Text)
	}
	if got := shown(w.helpBody); !strings.Contains(got, "boom") {
		t.Errorf("the report has not the box's error:\n%s", got)
	}
	// A second box raised from inside the report: its Get help remakes
	// the report for it, and Back shows both, the second on top.
	d2, box2 := w.errorDialog(errors.New("second"))
	d2.Show()
	test.Tap(buttonOf(t, box2, helpButton))
	if !w.helpOpen || !strings.Contains(shown(w.helpBody), "second") || w.win.Canvas().Overlays().Top() != nil {
		t.Fatal("the second box's Get help did not remake the report")
	}
	w.closeHelp()
	if w.helpOpen || len(w.win.Canvas().Overlays().List()) != 2 {
		t.Fatalf("Back brought %d boxes back", len(w.win.Canvas().Overlays().List()))
	}
	d2.Hide()
	d.Hide()
	w.checksErr = errors.New("stopped")
	n := w.readyNotice(brewAtTargets)
	if n == nil {
		t.Fatal("no stopped card")
	}
	test.Tap(buttonOf(t, n, helpButton))
	if !w.helpOpen {
		t.Fatal("the stopped card's Get help opened nothing")
	}
	w.closeHelp()
	test.Tap(w.help)
	if !w.helpOpen {
		t.Fatal("the header's Get help opened nothing")
	}
}

// The report is a page over the page it was opened on: the frame's
// heading, stepper and foot are its own, and Back gives the page back as
// it was, Get help disabled meanwhile.
func TestHelpPageBack(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := helpWizard(t, a)
	w.setPath(model.PathFresh)
	// A focused entry stops taking keys under the report.
	w.render(pDump)
	w.win.Canvas().Focus(w.dumpEntry)
	if w.win.Canvas().Focused() == nil {
		t.Fatal("no focus to lose")
	}
	test.Tap(w.help)
	if f := w.win.Canvas().Focused(); f != nil {
		t.Errorf("%T keeps the focus under the report", f)
	}
	w.closeHelp()
	w.render(pTarget)
	test.Tap(w.help)
	// No build yet: the plain heading.
	if !w.helpOpen || w.title.Text != helpTitlePlain || w.stepRow.Visible() || w.body.Visible() ||
		!w.helpView.Visible() || w.navRow.Visible() || !w.helpNav.Visible() || !w.help.Disabled() {
		t.Fatalf("the report is not a page: title %q", w.title.Text)
	}
	test.Tap(buttonOf(t, w.helpNav, backText))
	if w.helpOpen || w.cur != pTarget || w.title.Text != titleTarget || !w.stepRow.Visible() ||
		!w.body.Visible() || w.helpView.Visible() || !w.navRow.Visible() || w.helpNav.Visible() || w.help.Disabled() {
		t.Errorf("Back gave page %d, %q", w.cur, w.title.Text)
	}
	// While the build runs, the report covers its page and Back returns
	// to it, the build going on.
	w.prog = &runner.Progress{}
	w.building, w.buildStart = true, time.Now()
	w.render(pBuild)
	test.Tap(w.help)
	if w.cur != pBuild || !w.helpOpen || w.title.Text != helpTitle {
		t.Fatalf("no report over the build: %q", w.title.Text)
	}
	w.closeHelp()
	if w.cur != pBuild || !w.building || !w.cancelBtn.Visible() {
		t.Errorf("Back left the build: page %d", w.cur)
	}
}

func linkCards(o fyne.CanvasObject) []*linkCard {
	var cards []*linkCard
	walkTree(o, func(c fyne.CanvasObject) {
		if l, ok := c.(*linkCard); ok {
			cards = append(cards, l)
		}
	})
	return cards
}

// The suggested repo follows what went wrong: the game's for a build
// that stopped compiling or linking, or one that was made; the CLI's for
// everything before; with one repo, that one.
func TestHelpSuggested(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := helpWizard(t, a)
	suggested := func() (game bool, n int) {
		t.Helper()
		for _, l := range w.helpLinks(nil) {
			if l.suggested {
				game, n = l.game, n+1
				if !strings.HasSuffix(l.sub, helpSuggested) {
					t.Errorf("%s: no %q", l.title, helpSuggested)
				}
			}
		}
		return game, n
	}
	// stopped is a failure in the CLI's stage and step, as progress prints them.
	stopped := func(stage, label string) error {
		return &buildFailure{Stage: stage, Label: label, Step: stage + ": " + label, Cmd: "./x package", Err: errors.New("exit status 1")}
	}
	for _, c := range []struct {
		name     string
		building bool
		err      error
		welcome  bool // the report opened on Welcome, not Done
		results  []targetResult
		game     bool
	}{
		{name: "no build"},
		{name: "building", building: true},
		{name: "a bare error", err: errors.New("no python")},
		{name: "import", err: stopped("import", "check the game files")},
		{name: "setup", err: stopped("setup", "setup: toolkit")},
		{name: "analyze", err: stopped("generate", "disasm")},
		{name: "recomp", err: stopped("generate", "recomp")},
		// The build stage before its compile step: the icon, the title
		// check, the host refusals.
		{name: "icon", err: stopped("build", "")},
		{name: "package", err: stopped("package", "stage the files")},
		{name: "compile", err: stopped("build", "build windows (build-win)"), game: true},
		{name: "a build step outside the build stage", err: stopped("", "build windows (build-win)")},
		{name: "canceled", err: errCanceled},
		{name: "made", results: []targetResult{{Target: "macos", Bundle: "/out/x.app"}}, game: true},
		{name: "made, back on Welcome", welcome: true, results: []targetResult{{Target: "macos", Bundle: "/out/x.app"}}},
		{name: "one of two made", err: stopped("generate", "recomp"),
			results: []targetResult{{Target: "macos", Bundle: "/out/x.app"}, {Target: "windows", Err: stopped("generate", "recomp")}}},
	} {
		w.building, w.buildErr, w.results, w.cur = c.building, c.err, c.results, pDone
		if c.welcome {
			w.cur = pWelcome
		}
		if game, n := suggested(); n != 1 || game != c.game {
			t.Errorf("%s: %d suggested, the game's %v", c.name, n, game)
		}
	}
	// An error box's report is the CLI's, whatever the build did.
	w.cur, w.buildErr, w.results = pDone, nil, []targetResult{{Target: "macos", Bundle: "/out/x.app"}}
	if links := w.helpLinks(errors.New("boom")); links[0].suggested || !links[1].suggested {
		t.Error("an error box's report suggests the game")
	}
	// A failure made from a bare error takes the stage the progress was in.
	w.results, w.prog = nil, &runner.Progress{Stage: "build", Label: "build macos (build-mac)"}
	w.buildErr = errors.New("exit status 2")
	if game, _ := suggested(); !game {
		t.Error("a bare error in the compile is not the game's")
	}
	w.prog = &runner.Progress{Stage: "build"}
	if game, _ := suggested(); game {
		t.Error("a bare error before the compile step is the game's")
	}
	// Getting ready stopping is the CLI's.
	w.buildErr, w.checksErr = nil, errors.New("clone failed")
	w.cur = pTarget
	if game, n := suggested(); n != 1 || game {
		t.Error("getting ready: the CLI's is not suggested")
	}
	w.checksErr = nil
	// A private game's only card is the CLI's, suggested even for the
	// compile; with only the game's repo on GitHub, the game's is.
	w.buildErr = stopped("build", "build windows (build-win)")
	w.opt.Cfg.Private = true
	if game, n := suggested(); n != 1 || game {
		t.Error("private: the CLI's is not suggested")
	}
	w.opt.Cfg.Private = false
	w.opt.Cfg.CLI.URL = "https://example.org/cli"
	w.buildErr = nil
	if links := w.helpLinks(nil); len(links) != 1 || !links[0].game || !links[0].suggested {
		t.Errorf("game only: %+v", links)
	}
}
