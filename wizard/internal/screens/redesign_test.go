package screens

import (
	"errors"
	"fmt"
	"image/color"
	"math"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/test"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"

	"wizard/internal/gamecfg"
	"wizard/internal/hostinfo"
	"wizard/internal/model"
	"wizard/internal/runner"
)

// luminance is WCAG's relative luminance.
func luminance(c color.Color) float64 {
	r, g, b, _ := c.RGBA()
	lin := func(v uint32) float64 {
		s := float64(v) / 0xffff
		if s <= 0.03928 {
			return s / 12.92
		}
		return math.Pow((s+0.055)/1.055, 2.4)
	}
	return 0.2126*lin(r) + 0.7152*lin(g) + 0.0722*lin(b)
}

func contrast(a, b color.Color) float64 {
	la, lb := luminance(a), luminance(b)
	if la < lb {
		la, lb = lb, la
	}
	return (la + 0.05) / (lb + 0.05)
}

// The pills' inks read on their fills, and text on a card, in both
// themes (D1: WCAG AA, 4.5:1).
func TestPaletteContrast(t *testing.T) {
	pairs := [][2]fyne.ThemeColorName{
		{colorOKInk, colorOKFill}, {colorWarnInk, colorWarnFill}, {colorBadInk, colorBadFill},
		{theme.ColorNameForeground, colorCard}, {theme.ColorNameForeground, theme.ColorNameBackground},
	}
	//lint:ignore SA1019 the fixed variants are the two grounds tested
	for _, base := range []fyne.Theme{theme.LightTheme(), theme.DarkTheme()} {
		p := Theme(base)
		for _, v := range []fyne.ThemeVariant{theme.VariantLight, theme.VariantDark} {
			for _, pr := range pairs {
				if c := contrast(p.Color(pr[0], v), p.Color(pr[1], v)); c < 4.5 {
					t.Errorf("%s on %s (variant %d): %.2f:1", pr[0], pr[1], v, c)
				}
			}
		}
	}
}

// The two blues (the user's 2026-11-10 choice): every control keeps the
// primary; the moving-on button answers it with the darker one.
func TestPaletteBlues(t *testing.T) {
	a := test.NewApp()
	defer a.Quit()
	//lint:ignore SA1019 a fixed variant keeps the test off the system's
	light := theme.LightTheme()
	a.Settings().SetTheme(Theme(light))
	if c := Theme(light).Color(theme.ColorNamePrimary, theme.VariantLight); c != rgb(0x296ff6) {
		t.Errorf("primary %v", c)
	}
	if c := (moveOnTheme{}).Color(theme.ColorNamePrimary, theme.VariantLight); c != rgb(0x1c5cab) {
		t.Errorf("moving-on %v", c)
	}
	if c := Theme(light).Color(theme.ColorNameHyperlink, theme.VariantLight); c != rgb(0x296ff6) {
		t.Errorf("light link %v", c)
	}
	// The darker blue is Next's alone (D6): Start and Build are its
	// labels, and no other button takes primaryButton.
	files, _ := filepath.Glob("*.go")
	var uses []string
	for _, f := range files {
		if strings.HasSuffix(f, "_test.go") {
			continue
		}
		b, err := os.ReadFile(f)
		if err != nil {
			t.Fatal(err)
		}
		for _, l := range strings.Split(string(b), "\n") {
			if strings.Contains(l, "primaryButton(") && !strings.HasPrefix(l, "func ") && !strings.HasPrefix(strings.TrimSpace(l), "//") {
				uses = append(uses, f+": "+strings.TrimSpace(l))
			}
		}
	}
	if len(uses) != 1 || !strings.Contains(uses[0], "w.next, w.nextObj = primaryButton(nextText") {
		t.Errorf("primaryButton beyond Next: %q", uses)
	}
}

// An archive is refused in plain words, before the CLI sees it.
func TestDumpArchiveRefused(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := New(a, sampleOptions(t))
	p := filepath.Join(t.TempDir(), "Game.7z")
	if err := os.WriteFile(p, []byte("7z"), 0o644); err != nil {
		t.Fatal(err)
	}
	w.dumpEntry.SetText(p)
	err := w.checkDump()
	if err == nil || err.Error() != fmt.Sprintf(dumpArchive, "Game.7z") {
		t.Errorf("got %v", err)
	}
	w.dumpEntry.SetText(filepath.Join(t.TempDir(), "missing.iso"))
	if err := w.checkDump(); err == nil {
		t.Error("a missing path passed")
	}
}

// Getting ready's log lines name what the chip's card is on.
func TestReadyWhat(t *testing.T) {
	for line, want := range map[string]string{
		"uv: fetching":       readyTools,
		"git: found":         readyTools,
		"fetch: tools 3/9":   readyTools,
		"game: sources":      readySource,
		"doctor: windows ok": readyComputer,
		"  uv: indented":     "",
		"other: line":        "",
		"no colon":           "",
	} {
		if got := readyWhat(line); got != want {
			t.Errorf("%q: %q, want %q", line, got, want)
		}
	}
}

// A missing tool with a fix is the one thing first, with its button.
func TestFixFirstNeed(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := New(a, sampleOptions(t))
	w.checksErr = &NeedError{Msg: "Homebrew is needed", Action: runner.Action{Kind: "brew", Command: "brew install x"}}
	f := w.fixFirst()
	if f == nil || f.text != "Homebrew is needed" {
		t.Fatalf("fix %+v", f)
	}
	if w.readyNotice(brewAtTargets) == nil {
		t.Error("no notice for the fix")
	}
	w.checksErr = errors.New("stopped")
	if w.fixFirst() != nil || w.readyNotice(brewAtTargets) == nil {
		t.Error("a stop without a fix")
	}
	w.checksErr = nil
	if w.readyNotice(brewAtTargets) != nil {
		t.Error("a notice with nothing in the way")
	}
}

// Review's Change goes to the step; Start over on Done goes back to
// Welcome with every answer at its default, the saved ones forgotten.
func TestChangeAndStartOver(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := New(a, sampleOptions(t))
	inline(w)
	w.setPath(model.PathFresh)
	if w.changeTo(pBase) != nil {
		t.Error("Change to a page off the path")
	}
	w.show(pSummary)
	w.changeTo(pTarget)()
	if w.cur != pTarget {
		t.Errorf("Change went to %d", w.cur)
	}
	w.show(pDone)
	if w.back.Text != startOverText {
		t.Errorf("back reads %q", w.back.Text)
	}
	// Answers on every step: the path, the game files, the platforms,
	// an option and the jobs.
	w.dumpEntry.SetText("/games/blinx2")
	w.dumpPath, w.xbeAsked = "/games/blinx2", "/games/blinx2"
	w.st.Dump = "/games/blinx2"
	w.st.SetTargets(w.opt.Cfg.Targets)
	w.settings.Targets = w.opt.Cfg.Targets
	o := w.opt.Cfg.Options[0]
	if err := w.st.Set(o.Key, otherValue(t, o)); err != nil {
		t.Fatal(err)
	}
	w.st.Jobs, w.settings.Jobs = 4, 4
	w.st.Clean = true
	w.saveSettings()
	w.onBack()
	if w.cur != pWelcome {
		t.Errorf("Start over went to %d", w.cur)
	}
	if fresh := model.New(w.opt.Cfg, hostinfo.NativeTarget()); !reflect.DeepEqual(*w.st, *fresh) {
		t.Errorf("answers kept:\n%+v\nwant\n%+v", *w.st, *fresh)
	}
	if w.dumpEntry.Text != "" || w.dumpPath != "" || w.xbeAsked != "" {
		t.Errorf("the game files kept: %q %q %q", w.dumpEntry.Text, w.dumpPath, w.xbeAsked)
	}
	if s := hostinfo.LoadSettings(w.setDir); s.Path != "" || len(s.Targets) != 0 || s.Jobs != 0 {
		t.Errorf("saved answers kept: %+v", s)
	}
	for p, tile := range w.pathTiles {
		if tile.on {
			t.Errorf("path %s still chosen", p)
		}
	}
	// The next run opens on the defaults too.
	if w2 := New(a, sampleOptions(t)); w2.st.Path != "" || w2.st.Jobs != 0 {
		t.Errorf("the next run kept path %q, jobs %d", w2.st.Path, w2.st.Jobs)
	}
}

// otherValue is a value of o that is not its default.
func otherValue(t *testing.T, o gamecfg.Option) string {
	t.Helper()
	for _, v := range o.Choices() {
		if v != o.DefaultValue() {
			return v
		}
	}
	t.Fatalf("option %s has one value", o.Key)
	return ""
}

// readyWizard is a wizard whose getting ready waits for the test: each
// run sends its folder on started and returns what release sends it.
// readyRuns holds getting ready's runs, started but not yet run: a
// test runs each on its own goroutine, when it wants it to end.
type readyRuns struct {
	queue []func()
	roots []string
}

func readyWizard(t *testing.T) (*Wizard, *readyRuns) {
	t.Helper()
	isolate(t)
	a := test.NewApp()
	t.Cleanup(a.Quit)
	w := New(a, sampleOptions(t))
	inline(w)
	r := &readyRuns{}
	// The pane's timer would flush on its own goroutine, racing the test.
	w.checksLog.after = func(time.Duration, func()) {}
	w.readyGo = func(f func()) { r.queue = append(r.queue, f) }
	w.getReady = func(root string, _ func(string), _ func(int, int)) (*Env, *runner.Doctor, error) {
		r.roots = append(r.roots, root)
		return &Env{Root: root, Game: root}, loadDoctor(t, "doctor.json"), nil
	}
	return w, r
}

// finish runs the oldest started run to its end and gives its folder.
func (r *readyRuns) finish(t *testing.T) string {
	t.Helper()
	if len(r.queue) == 0 {
		t.Fatal("getting ready did not start")
	}
	f := r.queue[0]
	r.queue = r.queue[1:]
	f()
	return r.roots[len(r.roots)-1]
}

// Getting ready starts on Start (D5), once, in the build folder.
func TestChecksStartOnStart(t *testing.T) {
	w, runs := readyWizard(t)
	w.setPath(model.PathFresh)
	w.show(pWelcome)
	w.onNext()
	if len(runs.queue) != 1 || w.cur != pDump || !w.checking {
		t.Fatalf("runs %d, page %d, checking %v", len(runs.queue), w.cur, w.checking)
	}
	if root := runs.finish(t); root != w.root {
		t.Errorf("ran in %q, want %q", root, w.root)
	}
	if w.checking || w.doctor == nil || w.env == nil || w.env.Root != w.root {
		t.Errorf("after the run: checking %v doctor %v env %+v", w.checking, w.doctor, w.env)
	}
}

// A second ask while a run is under way starts nothing: two runs would
// fetch into one folder at once. Platforms' Check again goes away.
func TestChecksOneRun(t *testing.T) {
	w, runs := readyWizard(t)
	w.setPath(model.PathFresh)
	w.checksErr = errors.New("stopped")
	w.show(pTarget)
	if !strings.Contains(shown(w.pages[pTarget].obj), chipStopped) {
		t.Fatal("no stopped notice before the run")
	}
	w.runChecks()
	if strings.Contains(shown(w.pages[pTarget].obj), chipStopped) {
		t.Error("the stopped notice stays while the run is under way")
	}
	w.runChecks()
	if len(runs.queue) != 1 {
		t.Errorf("%d runs started", len(runs.queue))
	}
	runs.finish(t)
	if w.checking || w.doctor == nil {
		t.Errorf("after the run: checking %v doctor %v", w.checking, w.doctor)
	}
}

// A build folder changed while getting ready runs drops that run's
// result; Start runs it again in the new folder.
func TestChecksNewRoot(t *testing.T) {
	w, runs := readyWizard(t)
	w.setPath(model.PathFresh)
	w.show(pWelcome)
	w.onNext()
	w.show(pWelcome)
	root := t.TempDir()
	w.setRoot(root)
	if w.checking {
		t.Error("still checking the old folder")
	}
	runs.finish(t)
	if w.env != nil || w.doctor != nil {
		t.Fatalf("the old folder's result was kept: env %+v", w.env)
	}
	w.onNext()
	if got := runs.finish(t); got != root {
		t.Errorf("rerun in %q, want %q", got, root)
	}
	if w.env == nil || w.env.Root != root {
		t.Errorf("env %+v", w.env)
	}
}

// Review's Change for the output folder: the row follows, and a folder
// inside the game's own is refused there, with the reason.
func TestReviewOutFolder(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := New(a, sampleOptions(t))
	inline(w)
	w.setPath(model.PathFresh)
	w.env = &Env{}
	dump := t.TempDir()
	w.st.Dump = dump
	w.show(pSummary)
	ready := w.pages[pSummary].ready
	if !ready() {
		t.Fatal("Review not ready with the default output folder")
	}
	in := filepath.Join(dump, "out")
	w.setOut(in)
	got := shown(w.summaryBox)
	if !strings.Contains(got, in) || !strings.Contains(got, outClashText[hostinfo.ClashDump]) {
		t.Errorf("Review after Change: %q", got)
	}
	if ready() || !w.next.Disabled() {
		t.Error("Build allowed into the game's folder")
	}
	w.setOut(t.TempDir())
	if !ready() {
		t.Error("Review not ready again")
	}
}

// Next on Your game (D6): off while there is nothing to go on, on once
// the verdict is in or getting ready stopped, off for a refused path.
func TestDumpReady(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := New(a, sampleOptions(t))
	inline(w)
	w.setPath(model.PathFresh)
	var pending func()
	w.async = func(f func()) { pending = f }
	iso := filepath.Join(t.TempDir(), "game.iso")
	if err := os.WriteFile(iso, []byte("iso"), 0o644); err != nil {
		t.Fatal(err)
	}
	w.show(pDump)

	w.checking = true // the tools still come down
	w.setDumpPath(iso)
	if w.dumpErr != nil || w.dumpReady() {
		t.Fatalf("while getting ready runs: err %v, ready %v", w.dumpErr, w.dumpReady())
	}
	w.checking = false
	w.env = &Env{}
	w.dumpToolsReady() // the verdict is asked, not in yet
	if pending == nil || w.dumpReady() {
		t.Fatal("ready before the verdict")
	}
	pending()
	if !w.dumpReady() {
		t.Error("not ready once checked")
	}

	w.env, pending = nil, nil
	w.checksErr = errors.New("stopped")
	w.setDumpPath(iso)
	if !w.dumpReady() {
		t.Error("not ready when getting ready stopped")
	}

	arc := filepath.Join(t.TempDir(), "game.7z")
	if err := os.WriteFile(arc, []byte("7z"), 0o644); err != nil {
		t.Fatal(err)
	}
	w.setDumpPath(arc)
	if w.dumpReady() {
		t.Error("ready for a refused path")
	}
}

// Leaving the typed path checks it, as Enter does (D6).
func TestDumpCheckedOnBlur(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := New(a, sampleOptions(t))
	inline(w)
	w.setPath(model.PathFresh)
	w.show(pDump)
	p := filepath.Join(t.TempDir(), "missing.iso")
	w.dumpEntry.SetText(p)
	w.dumpEntry.FocusLost()
	if w.dumpPath != p || w.dumpErr == nil {
		t.Errorf("after leaving: path %q, err %v", w.dumpPath, w.dumpErr)
	}
}

// The dump's warning answered on Your game is not asked again on
// Review, even when the typed path is not the cleaned one.
func TestXbeAskedOnce(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	w := New(a, sampleOptions(t))
	inline(w)
	w.setPath(model.PathFresh)
	w.env = &Env{}
	risky := &runner.Plan{Xbe: &runner.PlanXbe{Verdict: "code"}}
	w.planAsk = func(runner.Runner, []string) (*runner.Plan, error) { return risky, nil }
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "default.xbe"), []byte("xbe"), 0o644); err != nil {
		t.Fatal(err)
	}
	w.show(pDump)
	w.dumpEntry.SetText(dir + string(filepath.Separator))
	w.checkDumpNow()
	if w.dumpNext() {
		t.Fatal("no question for modded code")
	}
	// The dialog sits in a popup: walk the widgets' renderers too.
	var confirm *widget.Button
	var find func(fyne.CanvasObject)
	find = func(o fyne.CanvasObject) {
		switch v := o.(type) {
		case *widget.Button:
			if v.Text == modCodeConfirm {
				confirm = v
			}
		case *fyne.Container:
			for _, c := range v.Objects {
				find(c)
			}
		case fyne.Widget:
			for _, c := range test.WidgetRenderer(v).Objects() {
				find(c)
			}
		}
	}
	for _, o := range w.win.Canvas().Overlays().List() {
		find(o)
	}
	if confirm == nil {
		t.Fatal("no confirm button")
	}
	test.Tap(confirm)
	if w.cur != pTarget || !w.xbeAnswered() {
		t.Errorf("page %d, asked %q, dump %q", w.cur, w.xbeAsked, w.st.Dump)
	}
}
