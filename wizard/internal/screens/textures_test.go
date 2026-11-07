package screens

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"fyne.io/fyne/v2/test"

	"wizard/internal/gamecfg"
	"wizard/internal/model"
	"wizard/internal/runner"
)

const texURL = "http://127.0.0.1:1234/?t=secret-token"

// texOptions is the sample config with a texture choice, as a game with
// presets declares it.
func texOptions(t *testing.T) Options {
	t.Helper()
	opt := sampleOptions(t)
	opt.Cfg.Options = append(opt.Cfg.Options, gamecfg.Option{Key: "texture_pack", Label: "Textures", Kind: "choice",
		Values: []string{"off", "ui", "all"}, Default: "off", Flag: texFlag})
	if err := opt.Cfg.Validate(); err != nil {
		t.Fatal(err)
	}
	return opt
}

func secs(s float64) *float64 { return &s }

// fakePreview stands in for `enhance preview`: it prints its address at
// once, then runs until the stop named by endsOn: "quit", "cancel" (it
// ignores /quit) or "kill" (it ignores the interrupt too).
type fakePreview struct {
	mu       sync.Mutex
	done     chan struct{}
	once     sync.Once
	endsOn   string
	quits    []string
	quitted  chan struct{}
	canceled chan struct{}
	killed   chan struct{}
	hold     chan struct{} // when set, /quit answers once it is closed
}

func newFakePreview(endsOn string) *fakePreview {
	return &fakePreview{done: make(chan struct{}), endsOn: endsOn,
		quitted: make(chan struct{}, 1), canceled: make(chan struct{}, 1), killed: make(chan struct{}, 1)}
}

func (f *fakePreview) Wait() error { <-f.done; return nil }

func (f *fakePreview) stop(on string, c chan struct{}) {
	if f.endsOn == on {
		f.once.Do(func() { close(f.done) })
	}
	c <- struct{}{}
}

func (f *fakePreview) Cancel() error { f.stop("cancel", f.canceled); return nil }
func (f *fakePreview) Kill() error   { f.stop("kill", f.killed); return nil }

func (f *fakePreview) quit(u string) error {
	f.mu.Lock()
	f.quits = append(f.quits, u)
	f.mu.Unlock()
	if f.hold != nil {
		<-f.hold
	}
	f.stop("quit", f.quitted)
	return nil
}

// texWizard is a wizard past its checks with the game files chosen, on
// the Options page, whose texture page is f. opened gets the links the
// wizard opens.
func texWizard(t *testing.T, f *fakePreview) (w *Wizard, opened *[]string) {
	t.Helper()
	isolate(t)
	a := test.NewApp()
	t.Cleanup(a.Quit)
	w = New(a, texOptions(t))
	inline(w)
	game := t.TempDir()
	w.env = &Env{Root: game, Game: game, Runner: runner.Runner{Game: game}}
	w.st.Dump = filepath.Join(t.TempDir(), "game.iso")
	opened = &[]string{}
	w.openLink = func(u string) { *opened = append(*opened, u) }
	w.previewStart = func(_ runner.Runner, lines func(string)) (previewProc, error) {
		lines("preview: starting")
		lines("preview: " + texURL)
		return f, nil
	}
	w.previewQuit = f.quit
	w.previewGrace = 50 * time.Millisecond
	w.previewPoll = time.Hour
	w.show(pOptions)
	return w, opened
}

func within(t *testing.T, c <-chan struct{}, what string) {
	t.Helper()
	select {
	case <-c:
	case <-time.After(5 * time.Second):
		t.Fatalf("no %s within 5s", what)
	}
}

// The estimate names minutes and MB per value from the plan, says what
// it rests on, and says "not measured yet" before the first inventory.
func TestTextureEstimate(t *testing.T) {
	o := texOptions(t).Cfg.Options[3]
	if got := texEstimate(o, nil); got != texNotMeasured {
		t.Errorf("no plan: %q", got)
	}
	if got := texEstimate(o, &runner.PlanTextures{Basis: "none"}); got != texNotMeasured {
		t.Errorf("basis none: %q", got)
	}
	tx := &runner.PlanTextures{Basis: "archives", Presets: map[string]runner.PlanPreset{
		"ui":  {EstimateS: secs(20), MB: 12},
		"all": {EstimateS: secs(600), MB: 340, Unmeasured: []string{"realesrgan"}},
	}}
	got := texEstimate(o, tx)
	for _, s := range []string{
		fmt.Sprintf(texValue, "ui", texUnderMinute, sizeText(12_000_000)),
		fmt.Sprintf(texValue, "all", fmt.Sprintf(texMinutes, 10), sizeText(340_000_000)),
		texArchives, fmt.Sprintf(texUnmeasured, "realesrgan"),
	} {
		if !strings.Contains(got, s) {
			t.Errorf("no %q in\n%s", s, got)
		}
	}
	tx.Basis = "dump"
	tx.Presets["all"] = runner.PlanPreset{MB: 340}
	got = texEstimate(o, tx)
	if strings.Contains(got, texArchives) || !strings.Contains(got, fmt.Sprintf(texValueNoTime, "all", sizeText(340_000_000))) {
		t.Errorf("from a dump, no timing:\n%s", got)
	}
}

// The Options page asks the plan for the estimate and shows it; Configure
// waits for the checks and the game files, and says so.
func TestTextureOptionsPage(t *testing.T) {
	f := newFakePreview("quit")
	w, _ := texWizard(t, f)
	if w.tex == nil || w.tex.btn.Disabled() || w.tex.need.Visible() {
		t.Fatal("Configure is not offered past the checks with the game files chosen")
	}
	if w.tex.est.Text() != texNotMeasured {
		t.Errorf("estimate without a plan: %q", w.tex.est.Text())
	}
	var asked []string
	w.planAsk = func(_ runner.Runner, args []string) (*runner.Plan, error) {
		asked = args
		return &runner.Plan{Textures: &runner.PlanTextures{Basis: "dump",
			Presets: map[string]runner.PlanPreset{"ui": {EstimateS: secs(120), MB: 5}}}}, nil
	}
	w.show(pOptions)
	if !strings.Contains(strings.Join(asked, " "), "--plan --json") {
		t.Errorf("ask %q", asked)
	}
	if want := fmt.Sprintf(texValue, "ui", fmt.Sprintf(texMinutes, 2), sizeText(5_000_000)); w.tex.est.Text() != want {
		t.Errorf("estimate %q, want %q", w.tex.est.Text(), want)
	}
	if !strings.Contains(shown(w.pages[pOptions].obj), texNote) {
		t.Error("no note on the CNN upscalers")
	}
	w.st.Dump = ""
	w.show(pOptions)
	if !w.tex.btn.Disabled() || w.tex.need.Text() != texNeedDump {
		t.Errorf("without the game files: %q", w.tex.need.Text())
	}
	w.env = nil
	w.show(pOptions)
	if !w.tex.btn.Disabled() || w.tex.need.Text() != texNeedChecks || w.tex.est.Text() != texNoEstimate {
		t.Errorf("before the checks: %q %q", w.tex.need.Text(), w.tex.est.Text())
	}
}

// Configure opens the page's address, keeps its token out of the log,
// and stops the page on leaving Options: /quit first, then an interrupt
// when it is still there after the grace, then a kill.
func TestTexturePreviewStopsOnLeave(t *testing.T) {
	f := newFakePreview("kill")
	w, opened := texWizard(t, f)
	test.Tap(w.tex.btn)
	if len(*opened) != 1 || (*opened)[0] != texURL || w.tex.status.Text() != texOpened {
		t.Fatalf("opened %q, status %q", *opened, w.tex.status.Text())
	}
	test.Tap(w.tex.btn)
	if len(*opened) != 2 || w.preview == nil {
		t.Fatal("a second Configure does not open the running page again")
	}
	if b, _ := os.ReadFile(w.logFile()); strings.Contains(string(b), "secret-token") {
		t.Error("the session's token is in the log")
	}
	w.show(pSummary)
	within(t, f.quitted, "/quit")
	within(t, f.canceled, "interrupt after /quit")
	within(t, f.killed, "kill after the interrupt")
	f.mu.Lock()
	defer f.mu.Unlock()
	if len(f.quits) != 1 || f.quits[0] != texURL {
		t.Errorf("quits %q", f.quits)
	}
}

// Closing the wizard stops the page too, then closes the window; a page
// that ends on /quit is not killed.
func TestTexturePreviewStopsOnExit(t *testing.T) {
	f := newFakePreview("quit")
	w, _ := texWizard(t, f)
	test.Tap(w.tex.btn)
	closed := make(chan struct{})
	w.win.SetOnClosed(func() { close(closed) })
	w.onClose()
	within(t, f.quitted, "/quit")
	within(t, closed, "window closed")
	select {
	case <-f.canceled:
		t.Error("a page that ended on /quit was killed")
	default:
	}
}

// A second close while the page stops does not close the window before
// the page is gone: the first close does, once.
func TestTexturePreviewDoubleClose(t *testing.T) {
	f := newFakePreview("cancel")
	f.hold = make(chan struct{})
	w, _ := texWizard(t, f)
	test.Tap(w.tex.btn)
	var mu sync.Mutex
	closes := 0
	closed := make(chan struct{}, 2)
	w.win.SetOnClosed(func() {
		mu.Lock()
		closes++
		mu.Unlock()
		closed <- struct{}{}
	})
	w.onClose()
	w.onClose()
	select {
	case <-closed:
		t.Fatal("the window closed while the page still ran")
	default:
	}
	close(f.hold)
	within(t, f.canceled, "interrupt")
	within(t, closed, "window closed")
	time.Sleep(100 * time.Millisecond)
	mu.Lock()
	defer mu.Unlock()
	f.mu.Lock()
	defer f.mu.Unlock()
	if closes != 1 || len(f.quits) != 1 {
		t.Errorf("%d closes, %d quits", closes, len(f.quits))
	}
}

// The page writing its config shows "Saved" and asks the estimate again,
// since the config changes the custom figures.
func TestTextureSaved(t *testing.T) {
	f := newFakePreview("quit")
	w, _ := texWizard(t, f)
	if w.tex.saved.Visible() {
		t.Fatal("saved before the page wrote anything")
	}
	w.previewPoll = 10 * time.Millisecond
	asked, release := make(chan struct{}, 1), make(chan struct{})
	w.planAsk = func(runner.Runner, []string) (*runner.Plan, error) {
		asked <- struct{}{}
		<-release
		return nil, errors.New("no plan in tests")
	}
	test.Tap(w.tex.btn)
	conf := w.texConfigPath()
	if err := os.MkdirAll(filepath.Dir(conf), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(conf, []byte("[textures]\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	within(t, asked, "estimate asked again")
	if !w.tex.saved.Visible() || w.tex.saved.Text() != fmt.Sprintf(texSaved, texConfig) {
		t.Errorf("saved %v %q", w.tex.saved.Visible(), w.tex.saved.Text())
	}
	if gone := w.stopPreview(); gone != nil {
		within(t, gone, "stop")
	}
	close(release)
}

// Summary and Build name the preset and the config's sha256; the build's
// checklist carries the textures stage's estimate; a HUD pack the preset
// takes the place of says so.
func TestTextureSummary(t *testing.T) {
	f := newFakePreview("quit")
	w, _ := texWizard(t, f)
	if w.texSummaryText(nil) != "" {
		t.Error("a summary line with no preset chosen")
	}
	if err := w.st.Set("texture_pack", "ui"); err != nil {
		t.Fatal(err)
	}
	sha := strings.Repeat("e", 64)
	p := &runner.Plan{Textures: &runner.PlanTextures{Config: &runner.PlanTexConfig{Path: texConfig, Sha256: sha}},
		Stages: []runner.PlanStage{{Stage: "textures", Action: "run", EstimateS: secs(300)}}}
	if got, want := w.texSummaryText(p), fmt.Sprintf(texSummary, "ui", texConfig, sha); got != want {
		t.Errorf("summary %q, want %q", got, want)
	}
	if got, want := w.texSummaryText(&runner.Plan{}), fmt.Sprintf(texSummaryStd, "ui"); got != want {
		t.Errorf("summary %q, want %q", got, want)
	}
	if got := texStageNote(p); got != "~"+fmt.Sprintf(texMinutes, 5) {
		t.Errorf("stage note %q", got)
	}
	if texStageNote(&runner.Plan{}) != "" {
		t.Error("a stage note without the stage")
	}
	h := w.texReplaced["hud_pack"]
	if h == nil || h.Visible() {
		t.Fatal("no hidden note under the HUD pack")
	}
	checkOf(t, w.pages[pOptions].obj, w.opt.Cfg.Options[2].Label).SetChecked(true)
	if !h.Visible() || w.st.Making() != texFlag {
		t.Error("the HUD pack does not say the preset takes its place")
	}
	if err := w.st.Set("texture_pack", model.Off); err != nil {
		t.Fatal(err)
	}
	w.showReplaced()
	if h.Visible() {
		t.Error("the note stays with the preset off")
	}
}
