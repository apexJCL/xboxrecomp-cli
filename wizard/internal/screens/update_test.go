package screens

import (
	"fmt"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/test"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"

	"wizard/internal/hostinfo"
	"wizard/internal/model"
	"wizard/internal/runner"
)

// The segmented control: one segment chosen, filled in the primary; a tap on another chooses it and says so, the chosen one again
// and a disabled one do nothing.
func TestSegmented(t *testing.T) {
	a := test.NewApp()
	defer a.Quit()
	a.Settings().SetTheme(Theme(theme.DefaultTheme()))
	var picked []string
	s := newSegmented([]string{"a", "b", "c"}, []string{"A", "B", "C"},
		[]fyne.Resource{theme.ComputerIcon(), theme.ComputerIcon(), theme.ComputerIcon()},
		func(k string) { picked = append(picked, k) })
	s.setSelected("a")
	s.setDisabled("c", true)
	test.Tap(s.buttons["b"])
	test.Tap(s.buttons["b"])
	test.Tap(s.buttons["c"])
	if s.selected != "b" || !slices.Equal(picked, []string{"b"}) {
		t.Fatalf("selected %q, picked %q", s.selected, picked)
	}
	if s.buttons["b"].Importance != widget.HighImportance || s.buttons["a"].Importance != widget.LowImportance {
		t.Error("the chosen segment is not the filled one")
	}
	// A switch is a control, not a moving-on button: no segment takes
	// the moving-on blue.
	for _, o := range s.row.Objects {
		if _, ok := o.(*container.ThemeOverride); ok {
			t.Error("a segment in the moving-on theme")
		}
	}
	s.setDisabled("c", false)
	test.Tap(s.buttons["c"])
	if s.selected != "c" {
		t.Error("an enabled segment took no tap")
	}
}

// Device waits for getting ready: its download in sight with the bar,
// no builds asked and Next off. Its end asks them on a platform this
// computer can build, the others disabled on the switch (the p2 D3).
func TestDeviceWaitsForReady(t *testing.T) {
	w, runs := readyWizard(t)
	w.getReady = func(root string, _ func(string), _ func(int, int)) (*Env, *runner.Doctor, error) {
		runs.roots = append(runs.roots, root)
		return &Env{Root: root, Game: root}, loadDoctor(t, "doctor-blocked.json"), nil
	}
	var asks [][]string
	w.planAsk = func(_ runner.Runner, args []string) (*runner.Plan, error) {
		asks = append(asks, args)
		return basesPlan(), nil
	}
	w.st.Target = "windows"
	w.setPath(model.PathUpdate)
	w.show(pWelcome)
	w.onNext()
	if w.cur != pBase || !w.checking {
		t.Fatalf("page %d, checking %v", w.cur, w.checking)
	}
	txt := shown(w.pages[pBase].obj)
	if !strings.Contains(txt, fmt.Sprintf(hasWaiting, readyTools)) || len(asks) != 0 {
		t.Fatalf("asks %d:\n%s", len(asks), txt)
	}
	found := false
	walkTree(w.pages[pBase].obj, func(o fyne.CanvasObject) { found = found || o == w.baseBar })
	if !found {
		t.Error("no download bar on Device")
	}
	w.showReadyWhat("the game's source")
	if !strings.Contains(shown(w.pages[pBase].obj), fmt.Sprintf(hasWaiting, "the game's source")) {
		t.Error("the wait does not follow what getting ready is on")
	}
	// A developer's --patch-from waits too: the builds are not checked.
	w.st.PatchFrom = "/m.json"
	w.refreshNav()
	if !w.next.Disabled() {
		t.Error("Next is on while getting ready runs")
	}
	w.st.PatchFrom = ""
	runs.finish(t)
	if w.st.Target != "steamos" || len(asks) != 1 || !slices.Contains(asks[0], "steamos") {
		t.Fatalf("target %q, asks %q", w.st.Target, asks)
	}
	if !w.platformSeg.off["windows"] || w.platformSeg.off["steamos"] || w.platformSeg.selected != "steamos" {
		t.Errorf("switch off %v, selected %q", w.platformSeg.off, w.platformSeg.selected)
	}
	if !strings.Contains(shown(w.pages[pBase].obj), "20261016.1200, made 2026-10-16") {
		t.Errorf("no builds after getting ready:\n%s", shown(w.pages[pBase].obj))
	}
	test.Tap(cardOf(t, w.pages[pBase].obj, "20261016.1200, made 2026-10-16"))
	if w.next.Disabled() {
		t.Error("Next is off with a build chosen")
	}
}

// A switch to another platform drops the choice and asks again; the
// earlier platform's answer, when it comes after, is dropped.
func TestDeviceSwitchStale(t *testing.T) {
	w, asks := pathWizard(t, func([]string) *runner.Plan { return basesPlan() })
	var pending []func()
	w.async = func(f func()) { pending = append(pending, f) }
	w.show(pBase)
	if len(pending) != 1 || !strings.Contains(shown(w.pages[pBase].obj), hasAsking) {
		t.Fatalf("%d asks pending", len(pending))
	}
	first := pending[0]
	other := hostinfo.NativeTarget()
	if other == w.st.Target || !slices.Contains(w.opt.Cfg.Targets, other) {
		other = "windows"
	}
	test.Tap(w.platformSeg.buttons[other])
	if w.st.Target != other || len(pending) != 2 {
		t.Fatalf("target %q, %d pending", w.st.Target, len(pending))
	}
	// The second answer: an empty list for the new platform.
	w.planAsk = func(_ runner.Runner, args []string) (*runner.Plan, error) {
		*asks = append(*asks, args)
		p := basesPlan()
		p.Bases = nil
		return p, nil
	}
	pending[1]()
	if !strings.Contains(shown(w.pages[pBase].obj), fmt.Sprintf(hasNone, targetDevice[other])) {
		t.Fatalf("new platform's answer:\n%s", shown(w.pages[pBase].obj))
	}
	// The old platform's answer comes last and is dropped.
	w.planAsk = func(runner.Runner, []string) (*runner.Plan, error) { return basesPlan(), nil }
	first()
	if txt := shown(w.pages[pBase].obj); strings.Contains(txt, "20261016.1200") || !strings.Contains(txt, freshInstead) {
		t.Fatalf("a stale list shown:\n%s", txt)
	}
	if w.st.PatchFrom != "" || w.pages[pBase].ready() {
		t.Error("a build chosen from the stale list")
	}
}

// The file card: its sub says where the device keeps the file; a file
// picked turns it on with its path, and a build card turns it off.
func TestDeviceFileCard(t *testing.T) {
	w, _ := pathWizard(t, func([]string) *runner.Plan { return basesPlan() })
	w.show(pBase)
	fc := cardOf(t, w.pages[pBase].obj, hasFile)
	if fc.on || !strings.Contains(fc.sub, "manifest.json") || strings.Contains(strings.ToLower(fc.sub), "we ") {
		t.Fatalf("file card %q on %v", fc.sub, fc.on)
	}
	w.chooseFile("/x/manifest.json")
	w.fillBase()
	fc = cardOf(t, w.pages[pBase].obj, fmt.Sprintf(hasFileChosen, "/x/manifest.json"))
	if !fc.on || !w.pages[pBase].ready() {
		t.Fatal("the file picked is not on")
	}
	test.Tap(cardOf(t, w.pages[pBase].obj, "20261016.1200, made 2026-10-16"))
	if fc.on || w.st.PatchFrom != strings.Repeat("a", 12) {
		t.Errorf("file still on %v, base %q", fc.on, w.st.PatchFrom)
	}
	// Getting ready stopped: the notice is on the page and Next is off.
	w.checksErr = fmt.Errorf("network down")
	w.fillBase()
	if !strings.Contains(shown(w.pages[pBase].obj), chipStopped) || w.pages[pBase].ready() {
		t.Error("no stopped notice, or Next on, after getting ready stopped")
	}
}

// Changes: the device's build as pills; Clear toggles with its words and
// asks again; an answer an ask overtook is dropped.
func TestChangesClearToggle(t *testing.T) {
	need := false
	w, asks := pathWizard(t, func(args []string) *runner.Plan {
		p := basesPlan()
		if slices.Contains(args, "--patch-from") {
			b := p.Bases[0]
			p.Output = &runner.PlanOutput{Kind: "patch", Base: &b, PatchSize: 190_000_000}
			p.Import.Needed = need
		}
		return p
	})
	w.show(pBase)
	w.chooseBase(w.baseRows()[0])
	w.show(pChanges)
	txt := shown(w.pages[pChanges].obj)
	for _, s := range []string{changesNow, "20261016.1200", "Sharper HUD 4×", changesShipped, changesNoDisc} {
		if !strings.Contains(txt, s) {
			t.Errorf("no %q in\n%s", s, txt)
		}
	}
	n := len(*asks)
	test.Tap(buttonOf(t, w.pages[pChanges].obj, changesClear))
	if !w.st.Clear || len(*asks) != n+1 {
		t.Fatalf("clear %v, asks %d", w.st.Clear, len(*asks)-n)
	}
	txt = shown(w.pages[pChanges].obj)
	if !strings.Contains(txt, tweakTexts["hud_pack"].clear) || !strings.Contains(txt, changesUnclear) {
		t.Errorf("clear on:\n%s", txt)
	}
	test.Tap(buttonOf(t, w.pages[pChanges].obj, changesUnclear))
	if w.st.Clear || !slices.Contains(w.st.Flags(), "--keep-hud-pack") {
		t.Errorf("clear off: %v %q", w.st.Clear, w.st.Flags())
	}

	// Two asks in flight: the older answer comes last and is dropped.
	var pending []func()
	w.async = func(f func()) { pending = append(pending, f) }
	need = true
	w.askChanges()
	need = false
	w.askChanges()
	pending[1]()
	pending[0]()
	if w.st.NeedDisc || !strings.Contains(shown(w.pages[pChanges].obj), changesNoDisc) {
		t.Error("a stale answer asked for the game")
	}
}

// changeButtons are Review's Change links, in the rows' order.
func changeButtons(o fyne.CanvasObject) []*widget.Button {
	var r []*widget.Button
	walkTree(o, func(c fyne.CanvasObject) {
		if b, ok := c.(*widget.Button); ok && b.Text == reviewChange {
			r = append(r, b)
		}
	})
	return r
}

// Review on Update: Device, Changes, Your game only when needed, and
// Finished update, each Change back to its page; Finished update's picks
// the folder and Review names the new one.
func TestReviewUpdateRows(t *testing.T) {
	need := false
	w, _ := pathWizard(t, func(args []string) *runner.Plan {
		p := basesPlan()
		if slices.Contains(args, "--patch-from") {
			b := p.Bases[0]
			p.Output = &runner.PlanOutput{Kind: "patch", Base: &b, PatchSize: 190_000_000}
			p.Import.Needed = need
		}
		return p
	})
	w.show(pBase)
	w.chooseBase(w.baseRows()[0])
	w.show(pChanges)
	w.show(pSummary)
	txt := shown(w.pages[pSummary].obj)
	for _, s := range []string{reviewDevice, reviewChanges, reviewUpdate, "Keeps: Sharper HUD", "Update size: about 190 MB",
		fmt.Sprintf(summaryUpdates, platformName[w.st.Target], "20261016.1200", "1a2b3c4d")} {
		if !strings.Contains(txt, s) {
			t.Errorf("no %q in\n%s", s, txt)
		}
	}
	// Three rows: no Your game, no Settings.
	if n := len(changeButtons(w.pages[pSummary].obj)); n != 3 {
		t.Fatalf("%d rows with Change, want 3:\n%s", n, txt)
	}
	need = true
	w.show(pChanges)
	w.show(pSummary)
	if n := len(changeButtons(w.pages[pSummary].obj)); n != 4 || !strings.Contains(shown(w.pages[pSummary].obj), reviewYourGame) {
		t.Fatalf("%d rows with Change when the update needs the game, want 4", n)
	}
	for i, want := range []int{pBase, pChanges, pDump} {
		w.show(pSummary)
		test.Tap(changeButtons(w.pages[pSummary].obj)[i])
		if w.cur != want {
			t.Errorf("row %d's Change went to %d, want %d", i, w.cur, want)
		}
	}
	if w.changeTo(pTarget) != nil {
		t.Error("Update has a Platforms page to go back to")
	}
	// Finished update's Change opens the folder picker and stays on
	// Review, which names the folder picked.
	w.show(pSummary)
	test.Tap(changeButtons(w.pages[pSummary].obj)[3])
	if w.cur != pSummary || w.win.Canvas().Overlays().Top() == nil {
		t.Fatalf("Finished update's Change: page %d, no picker", w.cur)
	}
	w.win.Canvas().Overlays().Top().Hide()
	out := filepath.Join(t.TempDir(), "updates")
	w.setOut(out)
	if !strings.Contains(shown(w.pages[pSummary].obj), out) {
		t.Errorf("Review does not name the folder picked:\n%s", shown(w.pages[pSummary].obj))
	}
}

// Done on Update: the update board for the platform, its numbered steps,
// Apply on this computer only for this computer's own install.
func TestDoneUpdateBoard(t *testing.T) {
	native := hostinfo.NativeTarget()
	for _, c := range []struct {
		target, from string
		apply        bool
	}{
		{"windows", "", false}, {"macos", "", false}, {"steamos", "", false},
		// This computer's platform: only its own install applies here.
		{native, "/installed", true}, {native, strings.Repeat("a", 12), false},
	} {
		w, _ := pathWizard(t, func([]string) *runner.Plan { return nil })
		w.st.Target = c.target
		b := basesPlan().Bases[0]
		w.basePlan = &runner.Plan{Output: &runner.PlanOutput{Installed: &runner.PlanBase{Version: b.Version, Path: "/installed"}}}
		w.st.PatchFrom = c.from
		w.plan = &runner.Plan{Output: &runner.PlanOutput{Kind: "patch", Base: &b, PatchSize: 180_000_000}}
		bundle := "/out/G-1-" + c.target + "-patch-from-20261016"
		w.prog = &runner.Progress{Bundle: bundle}
		w.results = []targetResult{{Target: c.target, Bundle: bundle}}
		w.fillDone()
		txt := shown(w.doneBox)
		if w.pages[pDone].title != doneUpdateTitle {
			t.Errorf("%s: title %q", c.target, w.pages[pDone].title)
		}
		want := []string{fmt.Sprintf(doneUpdateFor, targetDevice[c.target], "1a2b3c4d") + fmt.Sprintf(doneUpdateSize, "180 MB"),
			doneUpdatePut, doneWrongBuild, openBundleFolder}
		for _, s := range updateSteps[c.target] {
			want = append(want, strings.ReplaceAll(s, "**", ""))
		}
		for _, s := range want {
			if !strings.Contains(txt, s) {
				t.Errorf("%s: no %q in\n%s", c.target, s, txt)
			}
		}
		if strings.Contains(txt, doneApplyHere) != c.apply {
			t.Errorf("%s from %q: Apply on this computer shown %v", c.target, c.from, !c.apply)
		}
		if strings.Contains(txt, doneReady) {
			t.Errorf("%s: the Fresh card on an update", c.target)
		}
	}
	if !strings.Contains(updateSteps["macos"][0], ".dmg") {
		t.Error("the Mac's update is not the .dmg")
	}
}

// A full installer made on the Update path (the plan chose full) keeps
// the Fresh card, not the update board (D7).
func TestDoneUpdateFull(t *testing.T) {
	w, _ := pathWizard(t, func([]string) *runner.Plan { return nil })
	w.plan = &runner.Plan{Output: &runner.PlanOutput{Kind: "full", Why: "--full"}}
	bundle := "/out/G-1-" + w.st.Target
	w.prog = &runner.Progress{Bundle: bundle}
	w.results = []targetResult{{Target: w.st.Target, Bundle: bundle}}
	w.fillDone()
	txt := shown(w.doneBox)
	if w.pages[pDone].title == doneUpdateTitle || !strings.Contains(txt, doneReady) || strings.Contains(txt, doneUpdatePut) {
		t.Errorf("title %q:\n%s", w.pages[pDone].title, txt)
	}
}

// A Changes answer for the build picked before lands after Back and a new
// pick: it must not set the new pick's tweaks (the file's are read from
// its own plan).
func TestChangesStaleAfterRepick(t *testing.T) {
	w, _ := pathWizard(t, func(args []string) *runner.Plan {
		p := basesPlan()
		if slices.Contains(args, "--patch-from") {
			b := p.Bases[0]
			p.Output = &runner.PlanOutput{Kind: "patch", Base: &b, PatchSize: 1}
		}
		return p
	})
	w.show(pBase)
	w.chooseBase(w.baseRows()[0])
	var pending []func()
	w.async = func(f func()) { pending = append(pending, f) }
	w.show(pChanges)
	changes := pending[0]
	w.show(pBase)
	w.chooseFile("/x/manifest.json")
	changes() // the old build's answer, late
	if w.st.BaseHas != nil || w.changesPlan != nil {
		t.Errorf("stale: BaseHas %v, plan kept %v", w.st.BaseHas, w.changesPlan != nil)
	}
}

// A platform switch while getting ready runs asks nothing: the CLI is
// being fetched in the build folder. The choice goes, and the moving-on
// Fresh is not offered while the page waits.
func TestDeviceSwitchWhileChecking(t *testing.T) {
	w, asks := pathWizard(t, func([]string) *runner.Plan { return basesPlan() })
	w.show(pBase)
	w.chooseBase(w.baseRows()[0])
	w.checking = true
	w.fillBase()
	n := len(*asks)
	other := ""
	for _, k := range w.opt.Cfg.Targets {
		if k != w.st.Target {
			other = k
			break
		}
	}
	test.Tap(w.platformSeg.buttons[other])
	if len(*asks) != n {
		t.Errorf("the switch asked the CLI %d times while getting ready runs", len(*asks)-n)
	}
	if w.st.Target != other || w.st.PatchFrom != "" || w.pages[pBase].ready() {
		t.Errorf("target %q, choice %q", w.st.Target, w.st.PatchFrom)
	}
	if b := buttonOf(t, w.pages[pBase].obj, freshInstead); b.Importance != widget.LowImportance {
		t.Error("the moving-on Fresh while getting ready runs")
	}
	// Getting ready's end asks the builds for the platform switched to.
	w.checking = false
	w.enterBase()
	if len(*asks) != n+1 || !slices.Contains((*asks)[n], other) {
		t.Errorf("asks after getting ready: %q", (*asks)[n:])
	}
}
