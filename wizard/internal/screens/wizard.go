// Package screens is the wizard's window: one page at a time with Back
// and Next, each page reading and writing the model. The work behind the
// pages is the CLI's (work.go runs it); nothing here builds anything.
package screens

import (
	"context"
	"errors"
	"fmt"
	"image/color"
	"io"
	"math"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/canvas"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/dialog"
	"fyne.io/fyne/v2/driver/desktop"
	"fyne.io/fyne/v2/layout"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"
	"github.com/ncruces/zenity"

	"wizard/internal/fetch"
	"wizard/internal/gamecfg"
	"wizard/internal/hostinfo"
	"wizard/internal/model"
	"wizard/internal/repo"
	"wizard/internal/runner"
	"wizard/internal/termlaunch"
	"wizard/internal/update"
)

// Options are main's flags and what it loaded.
type Options struct {
	Cfg           *gamecfg.Config
	Pins          *fetch.Pins
	Version       string
	Root          string // --root; "" for the saved or the default
	DevGame       string // --game DIR: build in DIR as it is, no clone
	NoDialog      bool
	NoUpdateCheck bool
	// Source is --source (D14); nil for a release build.
	Source *Source
	// Update is the release the newer-wizard check compares, when it is
	// not Cfg's: in local mode, the one this binary was built for.
	Update *gamecfg.Release
	// PatchFrom is the hidden --patch-from, passed to package.
	PatchFrom string
}

// Source is a developer's local source and what the banner says of it.
type Source struct {
	Local  *repo.Local
	Commit string
	Dirty  bool
}

// SourceBanner is the line every screen shows in local mode, so a
// screenshot cannot pass for a release.
func SourceBanner(commit string, dirty bool, path string) string {
	b := fmt.Sprintf(localBanner, short7(commit))
	if dirty {
		b += "; " + fmt.Sprintf(localBannerDirty, path)
	}
	return b
}

func short7(c string) string {
	if len(c) > 7 {
		return c[:7]
	}
	return c
}

// updateRelease is the release the newer-wizard check compares.
func (w *Wizard) updateRelease() gamecfg.Release {
	if w.opt.Update != nil {
		return *w.opt.Update
	}
	if w.opt.Source != nil {
		// A local source with no embedded release: nothing to compare.
		return gamecfg.Release{Dev: true}
	}
	return w.opt.Cfg.Release
}

type page struct {
	title string
	obj   fyne.CanvasObject
	enter func()
	// leave runs when another page shows: what the page started stops.
	leave func()
	ready func() bool
	next  string
}

// Wizard is the window and its state.
type Wizard struct {
	opt Options
	app fyne.App
	win fyne.Window
	// stopD and creditsD are the stop and credits dialogs while they
	// show: they follow the window's size.
	stopD    dialog.Dialog
	creditsD dialog.Dialog
	// helpOpen is the help report's page showing over the page in
	// w.cur, with the error box's error it was for, its content, its
	// text and status line as now (Save writes and speaks to those) and
	// what its Back runs after, in order (each error box that opened it,
	// a second one raised from inside the report on top). helpView holds
	// it in the body's place and helpNav its Back in the foot's; navRow
	// is the foot it covers. pickSave is its Save dialog and scrub what
	// takes the player out of it (the tests replace both).
	helpOpen  bool
	helpErr   error
	helpBody  fyne.CanvasObject
	helpText  string
	helpSay   func(string)
	helpBacks []func()
	helpView  *fyne.Container
	helpNav   fyne.CanvasObject
	navRow    fyne.CanvasObject
	pickSave  func(title, name string, set func(string))
	scrub     *scrubber
	st        *model.State
	setDir    string
	settings  hostinfo.Settings
	firstRun  bool
	root      string
	// out is the output folder; outDefault that it is DefaultOut's, so a
	// new build folder or a moved wizard moves it too.
	out        string
	outDefault bool
	// free and sameVolume are hostinfo's; the tests replace them.
	free       func(string) (uint64, error)
	sameVolume func(a, b string) bool

	pages   []*page
	cur     int
	title   *widget.Label
	step    *quietText
	stepBar *thinBar
	// the frame (frame.go): the header's sub-line, getting-ready chip and
	// Get help; the stepper and its row, hidden off the steps.
	headSub *quietText
	chip    *chip
	help    *widget.Button
	steps   *stepper
	stepRow *fyne.Container
	// nextObj is Next as laid out: the button in the moving-on colours.
	nextObj fyne.CanvasObject
	credits *widget.Button // the footer's credits button, on every page
	tips    *tipLayer      // the Welcome statements' tips, over the page
	footer  *quietText
	body    *fyne.Container
	back    *widget.Button
	next    *widget.Button

	logMu sync.Mutex

	// the newer-wizard check: latest is the request (the tests replace it),
	// updateAsked that this run has sent it.
	latest      func() (*update.Release, string)
	updateAsked bool

	// welcome
	rootLabel *widget.Label
	outLabel  *widget.Label
	// outNote says why the output folder cannot be used (outClash).
	outNote *widget.Label
	// folders is Welcome's disclosure: the two folders, a found build
	// folder, the newer-wizard check and the unsigned note.
	folders *widget.Accordion
	// foundLabel names the clone the build folder already holds (D13).
	foundLabel *widget.Label

	// checks
	env        *Env
	doctor     *runner.Doctor
	checksLog  *logPane
	checksRows *fyne.Container
	checksView *container.Scroll
	checksBar  *thinBar
	retry      *widget.Button
	activities []*widget.Activity
	rowParts   map[string]rowParts // by row name: the rows with a detail
	checking   bool
	// brewing is a brew install under way. brewButtons are the install
	// buttons on show, by where they sit (the checks rows, a page's
	// notice), each list replaced when its place is drawn again; they are
	// off while an install or the checks run: one install at a time.
	brewing     bool
	brewButtons map[string][]*widget.Button
	// brewRun runs brew with args, output to out (the tests replace it).
	brewRun func(brew string, args []string, out io.Writer) error
	// checksRun counts getting-ready runs: a run whose number is no
	// longer current (the build folder changed under it) is dropped, its
	// lines and its result both. Atomic, since the run's goroutine reads
	// it for each line.
	checksRun atomic.Int64
	// checksErr is getting ready's error, nil while it runs or once it
	// passed; readyWhat what it is doing, in the player's words.
	checksErr error
	readyWhat string
	checksObj fyne.CanvasObject

	// dump
	dumpEntry *pathEntry
	dumpNote  *widget.Label
	// Your game checks itself (yourgame.go): dumpPath is the path last
	// checked, dumpErr its refusal; dumpPlan the CLI's verdict once
	// dumpAsked, dumpRun counting checks so a late verdict is dropped;
	// xbeAsked the path whose warning the player already answered.
	dumpZone  *dropZone
	dumpCard  *fyne.Container
	dumpBar   *thinBar
	dumpPath  string
	dumpErr   error
	dumpPlan  *runner.Plan
	dumpAsked bool
	dumpRun   int
	xbeAsked  string

	// target, options, summary
	targetBox    *fyne.Container
	targetChecks map[string]*choiceCard // Fresh: any of them
	optionsNote  *quietText
	optionsSync  []func()
	// the font check: fonts are the options' font lines, fontRun counts
	// checks so a late answer from an older one is dropped, fontCheck
	// asks the CLI (the tests replace it).
	fonts     []*fontLines
	fontRun   int
	fontCheck func(runner.Runner) (*runner.Font, error)
	// the texture choice (textures.go): tex its lines, texRun counts
	// estimate asks, texReplaced the notes under the pack options a preset
	// takes the place of; preview is the running texture page, which
	// previewStart starts and previewQuit stops, previewGrace the wait
	// before each harder stop and previewPoll the saved file's check (the
	// tests replace them); closing is set while a close waits for the page.
	tex          *texLines
	texRun       int
	texReplaced  map[string]*quietText
	preview      *preview
	previewStart func(runner.Runner, func(string)) (previewProc, error)
	previewQuit  func(string) error
	previewGrace time.Duration
	previewPoll  time.Duration
	closing      bool
	// openLink opens a hint link; async runs the font check off the UI
	// thread. The tests replace both.
	openLink func(string)
	async    func(func())
	// androidCLI runs one CLI command for Done's Android card under ctx, its lines
	// to line (android-build-anywhere D8); the tests replace it.
	androidCLI func(ctx context.Context, args []string, line func(string)) error
	// androidRan: this session ran an android command, so the close runs
	// stop-server (which stops only a server the CLI recorded as its own);
	// adbCleared: the once-a-session stop-server after getting ready ran.
	androidRan atomic.Bool
	adbCleared atomic.Bool
	// The card's commands run under androidCtx, which a close cancels;
	// androidJobs counts the card's running Look or Install, which a close
	// waits for before it stops the server (a stop mid-push would leave
	// the push's next adb call starting a server nobody stops).
	// androidProc is the running command, for the kill when a cancel is
	// ignored; procMu guards it.
	androidCtx   context.Context
	androidStop  context.CancelFunc
	androidJobs  sync.WaitGroup
	androidBusy  atomic.Int32
	androidProc  *runner.Proc
	androidGrace time.Duration
	summaryBox   *fyne.Container
	summaryTech  *widget.Label
	summaryAcc   *widget.Accordion
	// summaryPlan holds the lines from the plan: what the build makes,
	// and for an update what it keeps and changes.
	summaryPlan *fyne.Container
	// the Summary's plan: plan is the CLI's last answer, planRun counts
	// asks so a late one is dropped, planAsk asks (the tests replace it);
	// techBase is the technical details before the plan.
	plan     *runner.Plan
	plans    []*runner.Plan // one per platform built, plan the first
	planRun  int
	planAsk  func(runner.Runner, []string) (*runner.Plan, error)
	techBase string
	// getReady is getting ready's work in a folder, Prepare then doctor
	// (the tests replace it).
	getReady func(root string, log func(string), step func(done, total int)) (*Env, *runner.Doctor, error)
	// readyGo starts that work off the UI. The test driver runs fyne.Do
	// on the caller's goroutine, so the tests run it on theirs instead.
	readyGo func(func())

	// the paths (paths.go): pathTiles are Welcome's Fresh and Update and
	// pathHelp the chosen one's sentence; the Base page's plan, its ask
	// counter and rows, the file picked; the Changes page's plan and ask
	// counter.
	pathTiles    map[string]*choiceCard
	pathHelp     *quietText
	baseBox      *fyne.Container
	basePlan     *runner.Plan
	baseAsked    bool
	baseRun      int
	baseCards    []*choiceCard // in the rows' order, the file's last
	baseBar      *thinBar      // getting ready's progress, as dumpBar
	platformSeg  *segmented
	baseFile     string
	baseTarget   string
	changesBox   *fyne.Container
	changesPlan  *runner.Plan
	changesAsked bool
	changesRun   int

	// build and done
	buildLog *logPane
	bar      *thinBar
	overall  *quietText
	// buildTex names the texture preset and config the build makes the
	// pack with; hidden without a preset.
	buildTex *quietText
	// buildStart and buildEnd are the build's clock, on the UI thread.
	buildStart, buildEnd time.Time
	// parts is the build's checklist, fed from the build's goroutine
	// under partsMu; partsArmed is one refresh pending, partsAfter
	// schedules it (the tests replace it, as the log pane's after).
	partsMu    sync.Mutex
	parts      *runner.Checklist
	partsArmed bool
	partsAfter func(time.Duration, func())
	buildParts *partsView
	doneParts  *partsView
	// clockRun counts builds, on the main thread: a tick queued before
	// its build ended sees a newer count, or building false, and leaves
	// the final clocks alone.
	clockRun  int
	cancelBtn *widget.Button
	procMu    sync.Mutex
	proc      *runner.Proc
	canceled  bool
	building  bool
	prog      *runner.Progress
	buildErr  error
	// results are the run's platforms, in order: made, failed or not
	// built (the build stopped first).
	results []targetResult
	// cleaned is set once the CLI ran this session's --clean; procMu
	// guards it, and ticking "Rebuild everything" again clears it.
	cleaned bool
	doneBox *fyne.Container
	// the disk line: diskRun counts measurements; treeSize and cleanRun
	// are hostinfo's and the CLI's (the tests replace them).
	diskLabel *widget.Label
	freeBtn   *widget.Button
	diskRun   int
	treeSize  func(string) uint64
	cleanRun  func(runner.Runner) (int64, error)
}

const (
	pWelcome = iota
	pChecks
	pDump
	pTarget
	pOptions
	pSummary
	pBuild
	pDone
	// Update's pages, after the others so the indices above stay.
	pBase
	pChanges
)

// New builds the window and every page; Show starts it.
func New(a fyne.App, opt Options) *Wizard {
	w := &Wizard{opt: opt, app: a}
	a.Settings().SetTheme(Theme(theme.DefaultTheme()))
	w.setDir = hostinfo.SettingsDir(opt.Cfg.Game.Slug)
	_, err := os.Stat(filepath.Join(w.setDir, "settings.json"))
	w.firstRun = err != nil
	w.settings = hostinfo.LoadSettings(w.setDir)
	switch {
	case opt.Root != "":
		w.root = opt.Root
	case w.settings.Root != "":
		w.root = w.settings.Root
	default:
		w.root = hostinfo.DefaultRoot(opt.Cfg.Game.Slug)
	}
	w.free, w.sameVolume = hostinfo.Free, hostinfo.SameVolume
	w.openLink = w.openURL
	w.pickSave = w.pickFile
	w.scrub = hostScrubber()
	w.async = func(f func()) { go f() }
	w.androidCLI = w.runCLI
	w.androidCtx, w.androidStop = context.WithCancel(context.Background())
	w.androidGrace = 10 * time.Second
	w.fontCheck = w.askFont
	w.previewStart, w.previewQuit = startPreview, quitPreview
	w.previewGrace, w.previewPoll = 3*time.Second, time.Second
	w.planAsk = w.planOf
	w.getReady = w.prepareAndDoctor
	w.readyGo = func(f func()) { go f() }
	w.brewRun = runBrewCmd
	w.treeSize = hostinfo.TreeSize
	w.cleanRun = w.clean
	w.partsAfter = uiAfter
	var why string
	w.out, why = hostinfo.ResolveOut(w.settings.Out, w.root)
	w.outDefault = w.settings.Out == "" || why != ""
	if why != "" {
		w.Logf("output folder: %s; using %s", why, w.out)
	}
	w.st = model.New(opt.Cfg, hostinfo.NativeTarget())
	w.st.PatchFrom = opt.PatchFrom
	switch {
	case opt.PatchFrom != "":
		w.st.Path = model.PathUpdate
	case w.settings.Path == model.PathFresh || w.settings.Path == model.PathUpdate:
		w.st.Path = w.settings.Path
	}
	w.st.Jobs = max(0, w.settings.Jobs)
	if len(w.settings.Targets) > 0 {
		w.st.SetTargets(w.settings.Targets)
	}
	w.latest = func() (*update.Release, string) {
		if opt.Cfg.Private {
			return nil, "none (a private game has no public releases)"
		}
		// The game's repo, which a local source does not replace: only
		// the clone URL is (D14).
		return update.Latest(context.Background(), &http.Client{}, opt.Cfg.Release.Repo, w.updateRelease().Tag)
	}
	w.win = a.NewWindow(opt.Cfg.Game.Name + " build wizard")
	w.body = container.NewStack()
	w.helpView = container.NewStack()
	w.helpView.Hide()
	w.back = widget.NewButton(backText, w.onBack)
	w.next, w.nextObj = primaryButton(nextText, nil, w.onNext)
	w.tips = newTipLayer()
	w.pages = []*page{
		w.welcomePage(), w.checksPage(), w.dumpPage(), w.targetPage(),
		w.optionsPage(), w.summaryPage(), w.buildPage(), w.donePage(),
		w.basePage(), w.changesPage(),
	}
	// The column never narrower than the boards' minimum: a smaller window
	// clips its edge rather than squeezing the cards (D4).
	body := container.New(&minWidth{frameMinWidth}, container.New(layout.NewCustomPaddedLayout(14, 10, 22, 22),
		container.NewStack(w.body, w.helpView)))
	page := container.NewBorder(w.header(), w.bottom(), nil, nil, body)
	// A tip sits where its item was: a resize moves the item, so it goes.
	resized := func(s fyne.Size) { w.tips.hide(nil); w.fitDialogs(s) }
	w.win.SetContent(container.NewStack(newSizeWatch(resized), page, w.tips.layer))
	w.win.Resize(fyne.NewSize(frameWidth, frameHeight))
	// Fyne drops on the window, not on a widget: Your game takes them.
	w.win.SetOnDropped(func(_ fyne.Position, items []fyne.URI) {
		if w.cur == pDump && !w.helpOpen {
			w.dumpZone.dropped(items)
		}
	})
	w.win.SetCloseIntercept(w.onClose)
	w.render(pWelcome)
	return w
}

// pinsText names the exact sources of this wizard, for a bug report.
func (w *Wizard) pinsText() string {
	c := w.opt.Cfg
	rel, commit := c.Release.Tag, c.Release.Commit
	if c.Release.Dev {
		rel = devRelease
	}
	if s := w.opt.Source; s != nil {
		rel, commit = "local source "+s.Local.Via(), s.Commit
	}
	return fmt.Sprintf(techPins, w.opt.Version, rel, short(commit), c.CLI.Tag, c.Toolkit.Tag)
}

func (w *Wizard) local() *repo.Local {
	if w.opt.Source == nil {
		return nil
	}
	return w.opt.Source.Local
}

// Show runs the window. The release check waits for leaveWelcome.
func (w *Wizard) Show() { w.win.ShowAndRun() }

// leaveWelcome sends the newer-wizard check, once per run, when the player
// leaves the Welcome page with its box ticked: nothing goes out before the
// player has seen the box (the user's 2026-10-15 decision).
func (w *Wizard) leaveWelcome() {
	if w.updateAsked || w.opt.NoUpdateCheck || w.settings.NoUpdateCheck || w.updateRelease().Dev {
		return
	}
	w.updateAsked = true
	go w.checkUpdate()
}

// Logf appends a line to the wizard's own log file (the settings folder).
func (w *Wizard) Logf(format string, a ...any) {
	w.logMu.Lock()
	defer w.logMu.Unlock()
	if os.MkdirAll(w.setDir, 0o755) != nil {
		return
	}
	f, err := os.OpenFile(w.logFile(), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return
	}
	defer f.Close()
	fmt.Fprintf(f, "%s %s\n", time.Now().Format("2006-01-02 15:04:05"), fmt.Sprintf(format, a...))
}

func (w *Wizard) checkUpdate() {
	rel, why := w.latest()
	w.Logf("release check: %s", why)
	if rel == nil {
		return
	}
	fyne.Do(func() {
		notes := widget.NewLabel(rel.Body)
		notes.Wrapping = fyne.TextWrapWord
		scroll := container.NewVScroll(notes)
		scroll.SetMinSize(fyne.NewSize(480, 120))
		body := container.NewBorder(para(newerKeepsText),
			container.NewHBox(widget.NewButton(openReleaseText, func() { w.openURL(rel.URL) })), nil, nil, scroll)
		dialog.ShowCustom(newerTitle(rel.Tag), closeText, body, w.win)
	})
}

func (w *Wizard) openURL(u string) {
	if err := OpenURL(u); err != nil {
		w.errorBox(err)
	}
}

func (w *Wizard) openPath(p string) {
	if err := OpenPath(p); err != nil {
		w.errorBox(err)
	}
}

// errorBox is a failure outside the pages (a folder that would not
// open, a setting that would not save), over the log's path and buttons.
// A playerError's own sentence is shown as it is; any other error's
// words are for a developer, so the player reads a plain sentence and
// the words go to the log (the user's 2026-10-19 decision).
func (w *Wizard) errorBox(err error) {
	w.Logf("error: %v", err)
	d, _ := w.errorDialog(err)
	d.Show()
}

// errorDialog is errorBox's box, not yet shown, and its content.
func (w *Wizard) errorDialog(err error) (_ dialog.Dialog, body fyne.CanvasObject) {
	var d dialog.Dialog
	body = w.errorBody(err, func() {
		// The report is a page: the box steps aside for it and comes
		// back with its Back.
		d.Hide()
		w.showHelpFor(err, d.Show)
	})
	d = dialog.NewCustom(errorTitle, closeText, body, w.win)
	return d, body
}

// errorBody is the box's sentence over the log's path and buttons, and
// Get help, whose report holds the box's error (the p3 D6); help opens it.
func (w *Wizard) errorBody(err error, help func()) fyne.CanvasObject {
	text := errorText
	var pe playerError
	if errors.As(err, &pe) {
		text = string(pe)
	}
	return container.NewVBox(para(text), w.errorHelp(err, w.logFile()),
		container.NewHBox(widget.NewButtonWithIcon(helpButton, theme.HelpIcon(), help)))
}

// logFile is the wizard's own log, where Logf writes.
func (w *Wizard) logFile() string { return filepath.Join(w.setDir, "wizard.log") }

// errorHelp says where the log is, its path selectable, over logButtons.
func (w *Wizard) errorHelp(err error, logPath string) fyne.CanvasObject {
	return container.NewVBox(para(errorSeeLog), mono(logPath), container.NewHBox(w.logButtons(err, logPath)...))
}

// logButtons copy the error and the log's path to the clipboard and open
// the log's folder; with no error, only the last two.
func (w *Wizard) logButtons(err error, logPath string) []fyne.CanvasObject {
	copyBtn := func(label, text string) fyne.CanvasObject {
		return widget.NewButtonWithIcon(label, theme.ContentCopyIcon(), func() {
			fyne.CurrentApp().Clipboard().SetContent(text)
		})
	}
	var row []fyne.CanvasObject
	if err != nil {
		row = append(row, copyBtn(copyErrorText, err.Error()))
	}
	return append(row, copyBtn(copyLogPathText, logPath),
		widget.NewButtonWithIcon(openLogFolder, theme.FolderOpenIcon(), func() { w.openFolder(logPath) }))
}

// openFolder opens the folder p is in, or p when it is a folder. A
// folder that will not open is logged, not boxed: the box would offer
// the same folder again.
func (w *Wizard) openFolder(p string) {
	if fi, err := os.Stat(p); err != nil || !fi.IsDir() {
		p = filepath.Dir(p)
	}
	if err := OpenPath(p); err != nil {
		w.Logf("open %s: %v", p, err)
	}
}

// render shows page i without running its enter step (the tests use it).
func (w *Wizard) render(i int) {
	w.cur = i
	p := w.pages[i]
	w.title.SetText(p.title)
	// Welcome's heading is the larger one of the boards.
	w.title.SizeName = sizeHeading
	if i == pWelcome {
		w.title.SizeName = sizeHeadingBig
	}
	w.title.Refresh()
	// The steps are the chosen path's, whose length differs (D4).
	w.showSteps(i)
	w.showHeadSub()
	w.showChip()
	// A tip belongs to the page it was opened on.
	w.tips.hide(nil)
	w.body.Objects = []fyne.CanvasObject{p.obj}
	w.body.Refresh()
	w.refreshNav()
	// The report stays over a page that changes under it (the build
	// ending shows Done).
	if w.helpOpen {
		w.helpChrome()
	}
}

func (w *Wizard) show(i int) {
	if i < 0 || i >= len(w.pages) {
		return
	}
	if p := w.pages[w.cur]; w.cur != i && p.leave != nil {
		p.leave()
	}
	w.render(i)
	if p := w.pages[i]; p.enter != nil {
		p.enter()
	}
	w.refreshNav()
}

func (w *Wizard) refreshNav() {
	p := w.pages[w.cur]
	text := p.next
	switch {
	case text != "":
	case w.cur == pWelcome:
		text = startText
	default:
		text = nextText
	}
	w.next.SetText(text)
	if p.ready == nil || p.ready() {
		w.next.Enable()
	} else {
		w.next.Disable()
	}
	// While the build runs Cancel takes Next's place (D9).
	if w.building {
		w.nextObj.Hide()
		w.cancelBtn.Show()
	} else {
		w.cancelBtn.Hide()
		w.nextObj.Show()
	}
	// Done's Back is Start over: Welcome again, every answer at its
	// default (the feedback's D4).
	back := backText
	if w.cur == pDone {
		back = startOverText
	}
	w.back.SetText(back)
	if w.cur == pWelcome || w.building {
		w.back.Disable()
	} else {
		w.back.Enable()
	}
	if w.retry != nil {
		if w.checking {
			w.retry.Disable()
		} else {
			w.retry.Enable()
		}
	}
}

func (w *Wizard) onBack() {
	if w.cur != pDone {
		w.move(-1)
		return
	}
	w.startOver()
}

// startOver is Done's Start over (the feedback's D4, which replaces the
// p1 D10's kept answers): Welcome again with every answer at its
// default, as a first run would have them, the saved ones forgotten so
// the next run does not bring them back. What is not an answer stays:
// the folders, the update check's choice and getting ready's tools.
func (w *Wizard) startOver() {
	*w.st = *model.New(w.opt.Cfg, hostinfo.NativeTarget())
	if w.opt.PatchFrom != "" {
		// The update the wizard was opened for is the run's, not an answer.
		w.st.PatchFrom, w.st.Path = w.opt.PatchFrom, model.PathUpdate
	}
	w.settings.Path, w.settings.Targets, w.settings.Jobs = "", nil, 0
	w.saveSettings()
	// What each page found for the old answers: the run counters drop
	// any answer still on its way.
	w.dumpEntry.SetText("")
	w.dumpRun++
	w.dumpPath, w.dumpErr, w.dumpPlan, w.dumpAsked, w.xbeAsked = "", nil, nil, false, ""
	w.dumpNote.SetText("")
	w.dumpNote.Hide()
	w.baseRun++
	w.basePlan, w.baseAsked, w.baseFile, w.baseTarget = nil, false, "", ""
	w.changesRun++
	w.changesPlan, w.changesAsked = nil, false
	w.planRun++
	w.plan, w.plans = nil, nil
	w.texRun++
	w.buildErr, w.results, w.prog = nil, nil, nil
	w.buildStart, w.buildEnd = time.Time{}, time.Time{}
	w.syncPath()
	w.show(pWelcome)
}

func (w *Wizard) onNext() {
	switch w.cur {
	case pWelcome:
		w.leaveWelcome()
		// Getting ready starts with Start and runs behind the next pages
		// (D5): the player picks the game while the tools come down.
		if w.doctor == nil && !w.checking {
			w.runChecks()
		}
	case pDump:
		if !w.dumpNext() {
			return
		}
	case pSummary:
		// Your game asked already about this path's verdict (D6).
		if w.plan.XbeRisk() != runner.XbeFine && !w.xbeAnswered() {
			d, _ := w.modCodeDialog()
			d.Show()
			return
		}
	case pDone:
		w.app.Quit()
		return
	}
	w.move(1)
}

// modCodeDialog asks once before building modded code, unknown game
// files or another release, as stopDialog does: the way back first, and
// no default, so Enter never starts it.
func (w *Wizard) modCodeDialog() (_ dialog.Dialog, body fyne.CanvasObject) {
	return w.xbeDialog(w.plan, func() { w.move(1) })
}

// xbeDialog is modCodeDialog for plan p, onward the way on.
func (w *Wizard) xbeDialog(p *runner.Plan, onward func()) (_ dialog.Dialog, body fyne.CanvasObject) {
	var d *dialog.CustomDialog
	back := widget.NewButtonWithIcon(modCodeBack, theme.NavigateBackIcon(), func() { d.Hide() })
	build := widget.NewButtonWithIcon(modCodeConfirm, theme.WarningIcon(), func() {
		d.Hide()
		onward()
	})
	build.Importance = widget.DangerImportance
	title, text := xbeQuestion(p)
	body = container.NewVBox(para(text), container.NewHBox(layout.NewSpacer(), back, build))
	d = dialog.NewCustomWithoutButtons(title, body, w.win)
	d.Resize(fyne.NewSize(stopWidth(w.win.Canvas().Size().Width), 0))
	return d, body
}

// xbeQuestion is the build-anyway dialog's title and text for the plan's
// XbeRisk.
func xbeQuestion(p *runner.Plan) (title, text string) {
	x := p.Xbe
	switch p.XbeRisk() {
	case runner.XbeRelease:
		return releaseTitle, fmt.Sprintf(releaseText, x.Release, x.ReferenceRelease)
	case runner.XbeUnknown:
		if x.Why == "truncated" {
			return unknownTitle, truncatedText
		}
		return unknownTitle, unknownText
	}
	return modCodeTitle, fmt.Sprintf(modCodeText, strings.Join(x.Sections, ", "))
}

func (w *Wizard) onClose() {
	// The texture page goes with the wizard. Its stdin closing would stop it
	// too, but /quit lets it close its files first. A second close while it
	// stops waits for the first, which closes the window once it is gone.
	if gone := w.stopPreview(); gone != nil {
		w.closing = true
		go func() {
			<-gone
			fyne.Do(func() {
				w.closing = false
				w.onClose()
			})
		}()
		return
	}
	if w.closing {
		return
	}
	if !w.building {
		if w.androidBusy.Load() > 0 {
			dialog.ShowConfirm(androidQuitTitle, androidQuitText, func(ok bool) {
				if ok {
					w.closeAfterAndroid()
				}
			}, w.win)
			return
		}
		// After any android command, or the startup stop-server: wait
		// for it, then stop-server, off the UI thread.
		if w.androidRan.Load() || w.adbCleared.Load() {
			w.closeAfterAndroid()
			return
		}
		w.win.Close()
		return
	}
	dialog.ShowConfirm(quitTitle, quitText,
		func(ok bool) {
			if ok {
				w.cancelBuild()
				go func() {
					w.procMu.Lock()
					p := w.proc
					w.procMu.Unlock()
					if p != nil {
						p.Wait()
					}
					w.endAndroid()
					fyne.Do(w.win.Close)
				}()
			}
		}, w.win)
}

func para(text string) *widget.Label {
	l := widget.NewLabel(text)
	l.Wrapping = fyne.TextWrapWord
	return l
}

// blockedLine is a warning in the Checks page's palette: the warning icon
// and the text in the warning colour.
func blockedLine(text string) fyne.CanvasObject {
	t := widget.NewRichText(&widget.TextSegment{Text: text, Style: widget.RichTextStyle{ColorName: theme.ColorNameWarning}})
	t.Wrapping = fyne.TextWrapWord
	return container.NewBorder(nil, nil, widget.NewIcon(theme.NewWarningThemedResource(theme.WarningIcon())), nil, t)
}

func bold(text string) *widget.Label {
	return widget.NewLabelWithStyle(text, fyne.TextAlignLeading, fyne.TextStyle{Bold: true})
}

// mono is read-only text the player can select and copy: a disabled
// Entry cannot be selected, a Label with Selectable can.
func mono(text string) *widget.Label {
	l := widget.NewLabel(text)
	l.TextStyle = fyne.TextStyle{Monospace: true}
	l.Selectable = true
	// Word wrap keeps tags and flags whole; a path longer than the line
	// still breaks.
	l.Wrapping = fyne.TextWrapWord
	return l
}

func short(c string) string {
	if len(c) > 12 {
		return c[:12]
	}
	return c
}

// --- welcome

// statements are Welcome's three promises in one row: each its own icon
// and its lead, with the sentence behind it as a tip, so the page reads
// at a glance (the user's 2026-10-19 request).
func (w *Wizard) statements() *fyne.Container {
	game := w.opt.Cfg.Game.Name
	return container.NewGridWithColumns(3,
		newTipItem(w.tips, theme.StorageIcon(), noGameLead, noGameText(game)),
		newTipItem(w.tips, theme.DownloadIcon(), downloadsLead, downloadsText),
		newTipItem(w.tips, theme.VisibilityOffIcon(), sendsLead, sendsText))
}

func (w *Wizard) welcomePage() *page {
	c := w.opt.Cfg
	heading := bold(welcomeHeading(c.Game.Name))
	heading.SizeName = theme.SizeNameSubHeadingText
	w.rootLabel = widget.NewLabel(w.root)
	w.rootLabel.Wrapping = fyne.TextWrapBreak
	change := widget.NewButton(changeText, w.pickRoot)
	folderIs := newQuiet("", fyne.TextAlignLeading, fyne.TextStyle{})
	folderIs.Wrapping = fyne.TextWrapWord
	folderIs.SetText(fmt.Sprintf(buildFolderIs, hostinfo.NeedBytes>>30))
	w.outLabel = widget.NewLabel(w.out)
	w.outLabel.Wrapping = fyne.TextWrapBreak
	w.outNote = para("")
	w.outNote.Importance = widget.DangerImportance
	w.outNote.Hide()
	w.foundLabel = para("")
	w.foundLabel.Hide()
	changeOut := widget.NewButton(changeText, w.pickOut)
	outIs := newQuiet("", fyne.TextAlignLeading, fyne.TextStyle{})
	outIs.Wrapping = fyne.TextWrapWord
	outIs.SetText(fmt.Sprintf(outputFolderIs, 4))
	upd := widget.NewCheck(updateCheckText, func(on bool) {
		w.settings.NoUpdateCheck = !on
		w.saveSettings()
	})
	upd.SetChecked(!w.settings.NoUpdateCheck)
	inside := []fyne.CanvasObject{
		container.NewBorder(nil, nil, bold(buildFolder), nil, folderIs),
		container.NewBorder(nil, nil, nil, change, w.rootLabel),
		w.foundLabel,
		container.NewBorder(nil, nil, bold(outputFolder), nil, outIs),
		container.NewBorder(nil, nil, nil, changeOut, w.outLabel),
		w.outNote,
		upd,
	}
	if w.firstRun {
		inside = append(inside, para(unsignedText))
	}
	// Most players keep the folders: they wait behind a disclosure, which
	// opens itself when one of them is in the way.
	w.folders = widget.NewAccordion(widget.NewAccordionItem(foldersTitle, container.NewVBox(inside...)))
	items := []fyne.CanvasObject{
		heading,
		para(welcomeIntro(c.Game.Name, c.Targets)),
		w.statements(),
		w.pathChoice(),
		w.folders,
	}
	w.showOutClash()
	w.showFolderFound()
	scroll := container.NewVScroll(container.NewVBox(items...))
	// The bubble does not scroll with its item: close it instead.
	scroll.OnScrolled = func(fyne.Position) { w.tips.hide(nil) }
	return &page{title: titleWelcome, obj: scroll, enter: w.showOutClash,
		ready: func() bool { return w.st.Path != "" && w.root != "" && w.out != "" && w.outClash() == "" }}
}

// outClash is the folder the output folder overlaps, or "": the game's
// data folder, the build folder's src or the dump folder (hostinfo.OutClash).
func (w *Wizard) outClash() string {
	data := hostinfo.ExpandData(w.opt.Cfg.Data[hostinfo.NativeTarget()])
	return hostinfo.OutClash(w.out, w.root, data, w.st.Dump)
}

// showOutClash puts the reason under the output folder's row.
func (w *Wizard) showOutClash() {
	if w.outNote == nil {
		return
	}
	if msg := outClashText[w.outClash()]; msg != "" {
		w.outNote.SetText(msg)
		w.outNote.Show()
		if w.folders != nil {
			w.folders.Open(0)
		}
	} else {
		w.outNote.SetText("")
		w.outNote.Hide()
	}
}

func (w *Wizard) saveSettings() {
	if err := hostinfo.SaveSettings(w.setDir, w.settings); err != nil {
		w.Logf("settings: %v", err)
	}
}

func (w *Wizard) pickRoot() {
	w.pickDir(pickFolderTitle, w.root, w.setRoot)
}

func (w *Wizard) setRoot(p string) {
	if p == "" {
		return
	}
	w.root = p
	w.settings.Root = p
	w.saveSettings()
	w.rootLabel.SetText(p)
	if w.outDefault {
		var why string
		w.out, why = hostinfo.DefaultOut(p)
		if why != "" {
			w.Logf("output folder: %s; using %s", why, w.out)
		}
		w.outLabel.SetText(w.out)
	}
	w.showOutClash()
	w.showFolderFound()
	w.env, w.doctor = nil, nil
	// A run under way is the old folder's: dropped, so Start runs the
	// checks again in this one rather than keep that folder's tools.
	if w.checking {
		w.checksRun.Add(1)
		w.checking = false
		w.checksErr = nil
		w.syncBrewButtons()
		w.showChip()
	}
	w.refreshNav()
}

func (w *Wizard) pickOut() {
	w.pickDir(pickOutTitle, w.out, w.setOut)
}

// setOut keeps the player's output folder until it is changed again.
func (w *Wizard) setOut(p string) {
	if p == "" {
		return
	}
	w.out, w.outDefault = p, false
	w.settings.Out = p
	w.saveSettings()
	w.outLabel.SetText(p)
	w.showOutClash()
	// Review's Change picks it too: its row, the plan and the steps name
	// the folder, so the page is drawn again.
	if w.cur == pSummary {
		w.fillSummary()
	}
	w.refreshNav()
}

// pickDir is the system's folder dialog, Fyne's when there is none; set
// gets "" on a cancel.
func (w *Wizard) pickDir(title, start string, set func(string)) {
	if !w.opt.NoDialog {
		p, err := zenity.SelectFile(zenity.Directory(), zenity.Title(title), zenity.Filename(start))
		if err == nil || errors.Is(err, zenity.ErrCanceled) {
			set(p)
			return
		}
		w.Logf("folder dialog: %v; using Fyne's", err)
	}
	dialog.ShowFolderOpen(func(u fyne.ListableURI, err error) {
		if u != nil {
			set(u.Path())
		}
	}, w.win)
}

// --- checks

func (w *Wizard) checksPage() *page {
	w.checksLog = newLogPane(func(s string) { w.Logf("checks: %s", s) })
	w.checksRows = container.NewVBox()
	w.checksBar = newThinBar(0)
	w.retry = widget.NewButtonWithIcon(retryText, theme.ViewRefreshIcon(), w.runChecks)
	// The bar, Retry and the log stay in view while the table scrolls.
	bottom := container.NewVBox(container.NewBorder(nil, nil, nil, w.retry, w.checksBar), w.checksLog.obj)
	w.checksView = container.NewVScroll(w.checksRows)
	// No sentence above the table: the rows' icons, colours and statuses
	// and the log's last line say how the checks went (the user's
	// 2026-10-15 decision).
	obj := container.NewBorder(nil, bottom, nil, nil, w.checksView)
	w.checksLog.relayout = obj.Refresh
	w.setRows(checkRows(w.opt.Cfg, nil, nil, nil, false))
	// No step of its own since getting ready runs behind the pages (D5):
	// Platforms' "What was checked" shows this page's parts.
	w.checksObj = obj
	return &page{title: titleChecks, obj: obj, enter: func() {
		if w.doctor == nil && !w.checking {
			w.runChecks()
		}
	}, ready: func() bool { return w.doctor != nil && len(w.okTargets()) > 0 && !w.checking }}
}

func (w *Wizard) okTargets() []string {
	var out []string
	if w.doctor == nil {
		return nil
	}
	for _, t := range w.opt.Cfg.Targets {
		if ok, _ := w.doctor.Target(t); ok {
			out = append(out, t)
		}
	}
	return out
}

func (w *Wizard) runChecks() {
	// One run at a time: Check again and the install pollers can ask
	// while one runs, and two runs would fetch into one folder at once.
	if w.checking {
		return
	}
	run := w.checksRun.Add(1)
	stale := func() bool { return w.checksRun.Load() != run }
	// The folder as it is now: the player may change it while this runs.
	root := w.root
	w.checking = true
	w.syncBrewButtons()
	w.doctor, w.checksErr, w.readyWhat = nil, nil, ""
	w.checksLog.Clear()
	w.checksBar.SetValue(0)
	w.dumpBar.SetValue(0)
	w.baseBar.SetValue(0)
	w.setRows(checkRows(w.opt.Cfg, nil, nil, nil, false))
	w.showChip()
	w.fillDumpCard()
	// Platforms' and Device's notice (Check again) goes while the run is
	// under way.
	switch w.cur {
	case pTarget:
		w.fillTargets()
	case pBase:
		w.fillBase()
	}
	w.refreshNav()
	w.readyGo(func() {
		// Each line also tells Your game's card what getting ready is on.
		log := func(s string) {
			if stale() {
				return
			}
			w.checksLog.Append(s)
			if what := readyWhat(s); what != "" {
				fyne.Do(func() { w.showReadyWhat(what) })
			}
		}
		// doctor is one more step after Prepare's: the bar is full only
		// when its report has parsed. Your game's card shows the same bar.
		step := func(done, total int) {
			fyne.Do(func() {
				if stale() {
					return
				}
				v := float64(done) / float64(total+1)
				w.checksBar.SetValue(v)
				w.dumpBar.SetValue(v)
				w.baseBar.SetValue(v)
			})
		}
		env, d, err := w.getReady(root, log, step)
		// The pane's one visible line ends on the outcome in plain words.
		if err != nil {
			// The error's own words stay in the pane's full log; its last
			// line is the plain one.
			log("  " + err.Error())
			if !stale() {
				w.checksLog.Fail(fmt.Sprintf(checksStopped, lowerFirst(plainPrepare(err))))
			}
		} else {
			log(checksDone)
		}
		fyne.Do(func() {
			if stale() {
				w.Logf("checks: a run for an earlier build folder ended; dropped")
				return
			}
			w.checking = false
			w.syncBrewButtons()
			w.env, w.doctor, w.checksErr = env, d, err
			if err != nil {
				w.Logf("checks failed: %v", err)
			}
			w.showChecks(err)
			w.showChip()
			w.dumpToolsReady()
			if err == nil {
				w.clearADB()
			}
			switch w.cur {
			case pTarget:
				w.fillTargets()
			case pBase:
				// The builds come from the CLI just fetched (the p2 D3).
				w.enterBase()
			}
			w.refreshNav()
		})
	})
}

// prepareAndDoctor is getting ready in root: the tools and the game's
// source, then the CLI's report on this computer.
func (w *Wizard) prepareAndDoctor(root string, log func(string), step func(done, total int)) (*Env, *runner.Doctor, error) {
	env, err := Prepare(context.Background(), w.opt.Cfg, w.opt.Pins, root, w.opt.DevGame, w.local(), log, step)
	if err != nil {
		return env, nil, err
	}
	log("doctor: " + runner.Display(w.opt.Cfg.Game.Slug, []string{"doctor", "--json"}))
	d, err := env.Runner.Doctor(context.Background(), LogWriter(func(s string) { log("  " + s) }))
	return env, d, err
}

// showChecks fills the table from the report (or the failure).
func (w *Wizard) showChecks(err error) {
	if err != nil {
		w.checksBar.SetValue(0)
	} else {
		w.checksBar.SetValue(1)
	}
	w.setRows(checkRows(w.opt.Cfg, w.env, w.doctor, err, BrewPath() != ""))
}

// setRows draws the table: per row an icon for what it is about, the
// name, the state's icon and the status in plain words and, when there is more to say, a toggle that opens the detail
// and the fix under the row. The icon and the status take the state's
// colour, but the icon and the words carry the state alone too (D6).
func (w *Wizard) setRows(rows []checkRow) {
	for _, a := range w.activities {
		a.Stop()
	}
	w.activities = nil
	w.rowParts = map[string]rowParts{}
	delete(w.brewButtons, brewAtRows)
	// The names in one column, so the statuses line up as in a table.
	var nameW float32
	for _, r := range rows {
		nameW = max(nameW, widget.NewLabel(r.Name).MinSize().Width)
	}
	var objs []fyne.CanvasObject
	for _, r := range rows {
		objs = append(objs, w.rowView(r, nameW))
	}
	w.checksRows.Objects = objs
	w.checksRows.Refresh()
}

type rowParts struct {
	line   *tapRow
	toggle *widget.Button
	detail *fyne.Container
}

// tapRow makes a row's icon, name and status one tap target for its
// detail; the Details button beside it is the keyboard's way in.
type tapRow struct {
	widget.BaseWidget
	content fyne.CanvasObject
	onTap   func()
}

func newTapRow(content fyne.CanvasObject, onTap func()) *tapRow {
	r := &tapRow{content: content, onTap: onTap}
	r.ExtendBaseWidget(r)
	return r
}

func (r *tapRow) CreateRenderer() fyne.WidgetRenderer { return widget.NewSimpleRenderer(r.content) }
func (r *tapRow) Tapped(*fyne.PointEvent)             { r.onTap() }
func (r *tapRow) Cursor() desktop.Cursor              { return desktop.PointerCursor }

func (w *Wizard) rowView(r checkRow, nameW float32) fyne.CanvasObject {
	var icon fyne.CanvasObject
	switch r.State {
	case stateBusy:
		a := widget.NewActivity()
		a.Start()
		w.activities = append(w.activities, a)
		icon = container.NewGridWrap(fyne.NewSquareSize(theme.IconInlineSize()), a)
	default:
		icon = widget.NewIcon(stateIcon(r.State))
	}
	name := widget.NewLabel(r.Name)
	status := newQuiet("", fyne.TextAlignLeading, fyne.TextStyle{})
	status.Truncation = fyne.TextTruncateEllipsis
	status.SetText(r.Status)
	status.SetColor(stateColor(r.State))
	// What the row is about (a platform's glyph) leads the name; the
	// state's icon and colour sit with the status.
	lead := container.NewHBox(widget.NewIcon(rowIcon(r)), container.NewGridWrap(fyne.NewSize(nameW, name.MinSize().Height), name))
	line := container.NewBorder(nil, nil, lead, nil, container.NewBorder(nil, nil, icon, nil, status))
	if !r.hasDetail() {
		return container.NewVBox(line, widget.NewSeparator())
	}

	var inner []fyne.CanvasObject
	if r.Detail != "" {
		inner = append(inner, para(r.Detail))
	}
	for _, a := range r.Actions {
		inner = append(inner, container.NewHBox(w.actionButton(a, brewAtRows)))
	}
	if len(r.Raw) > 0 {
		inner = append(inner, mono(strings.Join(r.Raw, "\n")))
	}
	if r.Err != nil {
		inner = append(inner, w.errorHelp(r.Err, w.logFile()))
	}
	indent := theme.IconInlineSize() + 2*theme.Padding()
	detail := container.New(layout.NewCustomPaddedLayout(0, theme.Padding(), indent, 0), container.NewVBox(inner...))
	toggle := widget.NewButtonWithIcon(detailsText, theme.MenuDropDownIcon(), nil)
	toggle.Importance = widget.LowImportance
	toggle.IconPlacement = widget.ButtonIconTrailingText
	tap := newTapRow(line, nil)
	box := container.NewVBox(container.NewBorder(nil, nil, nil, toggle, tap), detail, widget.NewSeparator())
	set := func(open bool) {
		if open {
			detail.Show()
			toggle.SetText(hideDetailsText)
			toggle.SetIcon(theme.MenuDropUpIcon())
		} else {
			detail.Hide()
			toggle.SetText(detailsText)
			toggle.SetIcon(theme.MenuDropDownIcon())
		}
		box.Refresh()
		w.checksRows.Refresh()
		if open {
			w.reveal(box)
		}
	}
	toggle.OnTapped = func() { set(!detail.Visible()) }
	tap.onTap = toggle.OnTapped
	set(r.Open)
	w.rowParts[r.Name] = rowParts{line: tap, toggle: toggle, detail: detail}
	return box
}

// reveal scrolls the checks table so an opened row and its detail are in
// view: the last rows open below the fold.
func (w *Wizard) reveal(row fyne.CanvasObject) {
	view := w.checksView.Size().Height
	top, bottom := row.Position().Y, row.Position().Y+row.Size().Height
	off := w.checksView.Offset.Y
	switch {
	case view <= 0:
		return
	case bottom-off > view:
		off = min(top, bottom-view)
	case top < off:
		off = top
	}
	w.checksView.ScrollToOffset(fyne.NewPos(0, off))
}

// actionButton is the fix for a blocker, run where the OS asks for any
// password itself (D11): never by the wizard.
// where names the place the button sits, for brewButtons.
func (w *Wizard) actionButton(a runner.Action, where string) fyne.CanvasObject {
	switch a.Kind {
	case "clt":
		return widget.NewButton(installCLT, func() {
			if err := repo.InstallDeveloperTools(); err != nil {
				w.Logf("xcode-select --install: %v", err)
			}
			w.checksLog.Append(cltOpened)
			go func() {
				for i := 0; i < 720 && !repo.HaveDeveloperTools(); i++ {
					time.Sleep(5 * time.Second)
				}
				fyne.Do(w.runChecks)
			}()
		})
	case "brew":
		if BrewPath() == "" {
			return widget.NewButton(installHomebrew, w.installHomebrew)
		}
		b := widget.NewButton(fmt.Sprintf(installBrew, strings.TrimPrefix(a.Command, "brew install ")),
			func() { w.runBrew(a.Command) })
		if w.brewBusy() {
			b.Disable()
		}
		if w.brewButtons == nil {
			w.brewButtons = map[string][]*widget.Button{}
		}
		w.brewButtons[where] = append(w.brewButtons[where], b)
		return b
	case "sudo":
		return widget.NewButton(fmt.Sprintf(runInTerminal, a.Command), func() {
			if err := termlaunch.Open(a.Command); err != nil {
				w.errorBox(err)
			}
		})
	}
	return widget.NewLabel(a.Command)
}

func (w *Wizard) installHomebrew() {
	go func() {
		script, err := HomebrewScript(context.Background(), w.opt.Pins, w.root)
		if err == nil {
			err = exec.Command("open", "-a", "Terminal", script).Run()
		}
		if err != nil {
			fyne.Do(func() { w.errorBox(err) })
			return
		}
		w.checksLog.Append(homebrewOpened)
		for i := 0; i < 720 && BrewPath() == ""; i++ {
			time.Sleep(5 * time.Second)
		}
		fyne.Do(w.runChecks)
	}()
}

// runBrew runs one brew install, then the checks again. One at a time:
// the button is on each blocked row and on the Platforms notice, and
// taps while one ran started parallel installs that fought over brew's
// lock. Not while the checks run either: their report would be stale.
func (w *Wizard) runBrew(command string) {
	if w.brewing || w.checking {
		return
	}
	brew := BrewPath()
	args := strings.Fields(command)[1:]
	w.brewing, w.checking = true, true
	w.syncBrewButtons()
	w.refreshNav()
	w.readyGo(func() {
		w.checksLog.Append("$ " + command)
		if err := w.brewRun(brew, args, LogWriter(w.checksLog.Append)); err != nil {
			w.checksLog.Append(fmt.Sprintf("brew: %v", err))
		}
		fyne.Do(func() {
			w.brewing, w.checking = false, false
			w.syncBrewButtons()
			w.runChecks()
		})
	})
}

// Where install buttons sit, the keys of brewButtons.
const (
	brewAtRows    = "rows"
	brewAtTargets = "targets"
	brewAtBase    = "base"
)

// brewBusy is whether an install button would be ignored: an install
// or the checks under way.
func (w *Wizard) brewBusy() bool { return w.brewing || w.checking }

// syncBrewButtons turns the install buttons on show off while brewBusy,
// on otherwise, so a tap is never taken and then dropped.
func (w *Wizard) syncBrewButtons() {
	for _, bs := range w.brewButtons {
		for _, b := range bs {
			if w.brewBusy() {
				b.Disable()
			} else {
				b.Enable()
			}
		}
	}
}

func runBrewCmd(brew string, args []string, out io.Writer) error {
	cmd := exec.Command(brew, args...)
	cmd.Env = brewEnv()
	cmd.Stdout, cmd.Stderr = out, out
	return cmd.Run()
}

// --- options

func (w *Wizard) optionsPage() *page {
	// One card (D8), an option to a row, split by rules.
	var rows []fyne.CanvasObject
	w.texReplaced = map[string]*quietText{}
	tex := slices.ContainsFunc(w.opt.Cfg.Options, func(o gamecfg.Option) bool { return o.Flag == texFlag })
	for _, o := range w.opt.Cfg.Options {
		objs, sync := w.optionControl(o)
		row := slices.Clone(objs)
		w.optionsSync = append(w.optionsSync, sync)
		h, font := w.optionHint(o)
		if h != nil {
			row = append(row, h)
		}
		if font != nil {
			w.fonts = append(w.fonts, font)
		}
		_, pack := model.Tweaks[o.Flag]
		switch {
		case o.Flag == texFlag && w.tex == nil:
			w.tex = w.texControls(o)
			row = append(row, w.tex.box)
		case pack && tex && o.Flag != texFlag:
			r := hintText(texReplaced)
			r.Hide()
			w.texReplaced[o.Key] = r
			row = append(row, r)
		}
		if len(rows) > 0 {
			rows = append(rows, widget.NewSeparator())
		}
		rows = append(rows, container.NewVBox(row...))
	}
	var items []fyne.CanvasObject
	if len(rows) == 0 {
		items = append(items, para(optionsNone))
	} else {
		reset := widget.NewButtonWithIcon(optionsReset, theme.HistoryIcon(), w.resetOptions)
		intro := container.NewBorder(nil, nil, nil, container.NewVBox(reset), para(optionsIntro))
		items = append(items, intro, card(rows...))
	}
	w.optionsNote = newQuiet("", fyne.TextAlignLeading, fyne.TextStyle{})
	w.optionsNote.Wrapping = fyne.TextWrapBreak
	return &page{title: titleOptions, obj: container.NewBorder(nil, w.optionsNote, nil, nil,
		container.NewVScroll(container.NewVBox(items...))), enter: w.fillOptions,
		leave: func() { w.stopPreview() }}
}

// resetOptions is Reset to recommended: every option back to the game's
// default, the controls following.
func (w *Wizard) resetOptions() {
	for _, o := range w.opt.Cfg.Options {
		if err := w.st.Set(o.Key, o.DefaultValue()); err != nil {
			w.errorBox(fmt.Errorf("option %s: %w", o.Key, err))
			return
		}
	}
	w.fillOptions()
}

// optionControl is one option's control: a checkbox for a bool, radio
// buttons for a short choice and a drop-down for a longer one, a slider
// with its value beside it for a range. sync sets the control from the
// state, which a saved seed or the tests may have changed since.
func (w *Wizard) optionControl(o gamecfg.Option) (objs []fyne.CanvasObject, sync func()) {
	// A value the state refuses is a config the loader should not have
	// let through: say so rather than show one value and build another.
	set := func(v string) {
		if v == "" {
			return
		}
		if err := w.st.Set(o.Key, v); err != nil {
			w.errorBox(fmt.Errorf("option %s: %w", o.Key, err)) // errorBox logs it
		}
		w.showReplaced()
	}
	switch o.Kind {
	case "bool":
		c := widget.NewCheck(o.Label, func(on bool) { set(fmt.Sprint(on)) })
		sync = func() { c.SetChecked(w.st.Value(o.Key) == "true") }
		sync()
		return []fyne.CanvasObject{c}, sync
	case "range":
		// The slider runs over the values' indexes, 0 to n-1 by 1: Fyne
		// snaps to multiples of Step counted from 0, not from Min, so a
		// range from 1 by 2 driven directly would land on 2 and 4.
		vals := o.Choices()
		s := widget.NewSlider(0, float64(max(len(vals)-1, 1)))
		s.Step = 1
		readout := widget.NewLabel("")
		show := func() { readout.SetText(optionText(o, w.st.Value(o.Key))) }
		s.OnChanged = func(f float64) {
			if i := int(math.Round(f)); i >= 0 && i < len(vals) {
				set(vals[i])
			}
			show()
		}
		sync = func() {
			if i := slices.Index(vals, w.st.Value(o.Key)); i >= 0 {
				s.SetValue(float64(i))
			}
			show()
		}
		sync()
		objs = []fyne.CanvasObject{widget.NewLabel(o.Label), container.NewBorder(nil, nil, nil, readout, s)}
		// The ends' words under the slider, where the game names them.
		lo, hi := o.Labels[vals[0]], o.Labels[vals[len(vals)-1]]
		if lo != "" || hi != "" {
			right := newQuiet(theme.SizeNameCaptionText, fyne.TextAlignTrailing, fyne.TextStyle{})
			right.SetText(hi)
			objs = append(objs, container.NewGridWithColumns(2, hintText(lo), right))
		}
		return objs, sync
	}
	if len(o.Values) > 3 {
		sel := widget.NewSelect(o.Values, set)
		sync = func() { sel.SetSelected(w.st.Value(o.Key)) }
		sync()
		return []fyne.CanvasObject{widget.NewLabel(o.Label), sel}, sync
	}
	r := widget.NewRadioGroup(o.Values, set)
	r.Horizontal = true
	r.Required = true
	sync = func() { r.SetSelected(w.st.Value(o.Key)) }
	sync()
	return []fyne.CanvasObject{widget.NewLabel(o.Label), r}, sync
}

// fontLines are an option's font sentence and link, shown while the
// game's font is missing or the wizard cannot tell, and the line that
// says it is installed.
type fontLines struct {
	need  *fyne.Container
	found *quietText
}

// set shows the lines for the CLI's answer; nil is "cannot tell".
func (l *fontLines) set(f *runner.Font) {
	if f != nil && f.Found {
		l.found.SetText(fmt.Sprintf(optionFontFound, f.Font))
		l.found.Show()
		l.need.Hide()
		return
	}
	l.found.Hide()
	l.need.Show()
}

func hintText(text string) *quietText {
	h := newQuiet(theme.SizeNameCaptionText, fyne.TextAlignLeading, fyne.TextStyle{})
	h.Wrapping = fyne.TextWrapWord
	h.SetText(text)
	return h
}

// optionHint is an option's hint in quiet text and its link after it,
// lined up with the control's own text: a checkbox's words start after
// its box. With a font_hint, the font sentence and the link go in font,
// which the font check shows or hides. nil when the option has neither.
func (w *Wizard) optionHint(o gamecfg.Option) (obj fyne.CanvasObject, font *fontLines) {
	var parts []fyne.CanvasObject
	if o.Hint != "" {
		parts = append(parts, hintText(o.Hint))
	}
	link := w.hintLink(o.HintLink)
	if o.FontHint != "" {
		need := container.NewVBox(hintText(o.FontHint))
		if link != nil {
			need.Add(link)
		}
		found := hintText("")
		found.SetColor(theme.ColorNameSuccess)
		found.Hide()
		font = &fontLines{need: need, found: found}
		parts = append(parts, need, found)
	} else if link != nil {
		parts = append(parts, link)
	}
	if len(parts) == 0 {
		return nil, nil
	}
	box := container.NewVBox(parts...)
	if o.Kind != "bool" {
		return box, font
	}
	// The check's label starts after the focus square (icon plus inner
	// padding) and two borders; the hint's own inner padding is the rest.
	indent := theme.Size(theme.SizeNameInlineIcon) + 2*theme.Size(theme.SizeNameInputBorder)
	return container.New(layout.NewCustomPaddedLayout(0, 0, indent, 0), box), font
}

// hintLink is a hint's link and the external-link glyph after it, which
// says the browser opens. The glyph is a second tap target for the same
// address but takes no focus: the link is the one control, and its
// words are what a screen reader reads.
func (w *Wizard) hintLink(l *gamecfg.Link) fyne.CanvasObject {
	if l == nil {
		return nil
	}
	// The address comes from the embedded config, the game's own at the
	// release tag; the config loader took only https.
	u, err := url.Parse(l.URL)
	if err != nil {
		return nil
	}
	open := func() { w.openLink(l.URL) }
	link := widget.NewHyperlink(l.Text, u)
	link.OnTapped = open
	img := canvas.NewImageFromResource(externalLinkIcon())
	img.FillMode = canvas.ImageFillContain
	img.SetMinSize(fyne.NewSquareSize(theme.TextSize()))
	// The link's own inner padding already leaves a gap after its words.
	return container.New(layout.NewCustomPaddedHBoxLayout(-theme.InnerPadding()/2), link, newTapRow(img, open))
}

// fillOptions sets the controls from the state and says where the chosen
// platform keeps config.toml, for the settings this page leaves out; the
// platform can change between visits, and the font may have been
// installed since.
func (w *Wizard) fillOptions() {
	for _, sync := range w.optionsSync {
		sync()
	}
	w.checkFont()
	w.showReplaced()
	w.fillTextures()
	if !w.opt.Cfg.ReadsConfig() {
		// Pointing at config.toml would send the player to a file this
		// build never reads.
		w.optionsNote.SetText(optionsNoConfig)
		return
	}
	if p := ConfigPath(w.opt.Cfg, w.hereTarget()); p != "" {
		w.optionsNote.SetText(fmt.Sprintf(optionsLater, p))
		return
	}
	w.optionsNote.SetText("")
}

// checkFont asks the CLI whether the game's font is installed, off the UI
// thread. The lines keep what they show until the answer; a check that a
// newer one overtook is dropped.
func (w *Wizard) checkFont() {
	if len(w.fonts) == 0 {
		return
	}
	w.fontRun++
	run := w.fontRun
	if w.env == nil {
		w.Logf("font check: no checks yet")
		w.showFont(nil)
		return
	}
	r := w.env.Runner
	w.async(func() {
		f, err := w.fontCheck(r)
		fyne.Do(func() {
			if run != w.fontRun {
				return
			}
			if err != nil {
				w.Logf("font check: %v", err)
				f = nil
			} else {
				w.Logf("font check: %s found=%v %s", f.Font, f.Found, f.Path)
			}
			w.showFont(f)
		})
	})
}

func (w *Wizard) showFont(f *runner.Font) {
	for _, l := range w.fonts {
		l.set(f)
	}
}

// askFont is `wizard font --json` through the game's bootstrap.
func (w *Wizard) askFont(r runner.Runner) (*runner.Font, error) {
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	return r.Font(ctx, LogWriter(func(s string) { w.Logf("font check: %s", s) }))
}

// ConfigPath is the player's config.toml on a target, as that target
// writes it: the game's data folder and config/config.toml, in the
// target's own separator. "" when the game names no data folder there.
func ConfigPath(cfg *gamecfg.Config, target string) string {
	d := cfg.Data[target]
	if d == "" {
		return ""
	}
	sep := "/"
	if target == "windows" {
		sep = `\`
	}
	return strings.TrimRight(d, `/\`) + sep + "config" + sep + "config.toml"
}

// --- summary

func (w *Wizard) summaryPage() *page {
	w.summaryBox = container.NewVBox()
	w.summaryTech = mono("")
	w.summaryAcc = widget.NewAccordion(widget.NewAccordionItem(technicalDetails, w.summaryTech))
	w.summaryPlan = container.NewVBox()
	return &page{title: titleSummary, obj: container.NewVScroll(container.NewVBox(w.summaryBox, w.summaryAcc)),
		next: summaryNext, enter: w.fillSummary,
		// The output folder is checked here too: Review's Change picks it,
		// and the game's folder it must stay out of is chosen after Welcome.
		ready: func() bool {
			return !w.cannotUpdate() && w.outClash() == "" && (w.st.Update() || !w.st.BuildsAndroid() || w.st.AndroidLicense)
		}}
}

func (w *Wizard) seedArg() string {
	if w.st.Seed() == "" {
		return ""
	}
	return SeedPath(w.root)
}

// optionText is an option's value as the summary shows it.
func optionText(o gamecfg.Option, v string) string {
	if l := o.Labels[v]; l != "" {
		return fmt.Sprintf(optionLabelled, v, l)
	}
	if o.Kind == "bool" {
		if v == "true" {
			return "on"
		}
		return "off"
	}
	return v
}

func (w *Wizard) fillSummary() {
	c := w.opt.Cfg
	// The definition list (D8): each answer with a Change link to where
	// it was given.
	var changed []string
	for _, o := range c.Options {
		if v := w.st.Value(o.Key); v != o.DefaultValue() {
			changed = append(changed, fmt.Sprintf(summarySetting, o.Label, optionText(o, v)))
		}
	}
	settings := reviewShipped
	if len(changed) > 0 {
		settings = strings.Join(changed, "\n")
	}
	game := fmt.Sprintf(reviewGameText, c.Game.Name, c.Release.Tag)
	if w.st.Dump != "" {
		game += "\n" + w.st.Dump
	}
	rows := []defRow{
		{reviewGame, game, w.changeTo(pDump)},
		{reviewFor, targetNames(w.st.Builds()), w.changeTo(pTarget)},
		{reviewSettings, settings, w.changeTo(pOptions)},
		{reviewFinished, w.out, w.pickOut},
	}
	if w.st.Update() {
		// The update's own rows (the p2 D6): the game only when the build
		// folder lacks its files, as the path passes it then.
		rows = []defRow{
			{reviewDevice, w.updateDevice(), w.changeTo(pBase)},
			{reviewChanges, w.updateChanges(), w.changeTo(pChanges)},
		}
		if w.st.NeedDisc {
			rows = append(rows, defRow{reviewYourGame, game, w.changeTo(pDump)})
		}
		rows = append(rows, defRow{reviewUpdate, w.out, w.pickOut})
	}
	var data []fyne.CanvasObject
	if ts := w.st.Builds(); len(ts) > 1 {
		for _, t := range ts {
			data = append(data, hintText(fmt.Sprintf(summaryDataFor, platformName[t], c.Data[t])))
		}
	} else {
		data = append(data, hintText(fmt.Sprintf(summaryData, c.Data[w.st.Target])))
	}
	items := []fyne.CanvasObject{defList(rows)}
	if msg := outClashText[w.outClash()]; msg != "" {
		note := para(msg)
		note.Importance = widget.DangerImportance
		items = append(items, note)
	}
	items = append(items, container.NewVBox(data...), w.summaryPlan)
	if !w.st.Update() && w.st.BuildsAndroid() {
		items = append(items, w.androidLicense())
	}
	rebuild := widget.NewCheck(summaryRebuild, nil)
	rebuild.SetChecked(w.st.Clean)
	rebuild.OnChanged = func(on bool) {
		w.st.Clean = on
		if on {
			w.procMu.Lock()
			w.cleaned = false
			w.procMu.Unlock()
		}
		w.fillSummary()
	}
	adv := widget.NewAccordion(widget.NewAccordionItem(reviewAdvanced, container.NewVBox(
		w.jobsSelect(), under(hintText(jobsHint)), rebuild, under(hintText(rebuildHint)))))
	if w.st.Clean {
		// A rebuild the player asked for stays in sight.
		adv.Open(0)
	}
	items = append(items, adv)
	w.summaryBox.Objects = items
	w.summaryBox.Refresh()

	// The technical details: what someone helping the player asks for.
	var b strings.Builder
	b.WriteString(w.pinsText() + "\n\n")
	b.WriteString(techSteps + "\n")
	for _, s := range w.st.Steps(w.seedArg(), w.out) {
		b.WriteString("  " + runner.Display(c.Game.Slug, s) + "\n")
	}
	if seed := w.st.Seed(); seed != "" {
		b.WriteString("\n" + techSeed + "\n" + seed)
	} else {
		b.WriteString("\n" + techNoSeed + "\n")
	}
	w.techBase = strings.TrimRight(b.String(), "\n")
	w.summaryTech.SetText(w.techBase)
	w.askPlan()
}

// changeTo is a Review row's Change: back to page p, where that answer
// was given. nil when the path does not pass p.
func (w *Wizard) changeTo(p int) func() {
	if !slices.Contains(w.order(), p) {
		return nil
	}
	return func() { w.show(p) }
}

// defRow is one row of Review's list: the term, the answer, and what
// Change does (nil for no link).
type defRow struct {
	term, value string
	change      func()
}

// defList is Review's definition list in a card: the terms in a quiet
// column, the answers wrapping beside them, a Change link at the right.
func defList(rows []defRow) fyne.CanvasObject {
	var objs []fyne.CanvasObject
	for i, r := range rows {
		if i > 0 {
			objs = append(objs, widget.NewSeparator())
		}
		term := newQuiet(sizeSmall, fyne.TextAlignLeading, fyne.TextStyle{})
		term.SetText(r.term)
		val := widget.NewLabel(r.value)
		val.Wrapping = fyne.TextWrapBreak
		var link fyne.CanvasObject
		if r.change != nil {
			b := widget.NewButton(reviewChange, r.change)
			b.Importance = widget.LowImportance
			link = b
		}
		objs = append(objs, container.NewBorder(nil, nil,
			container.New(&fixedWidth{w: 120}, term), link, val))
	}
	return card(objs...)
}

// targetNames are the platforms' names for a sentence.
func targetNames(ts []string) string {
	names := make([]string, len(ts))
	for i, t := range ts {
		names[i] = model.TargetLabels[t]
	}
	return strings.Join(names, ", ")
}

// --- build

func (w *Wizard) buildPage() *page {
	w.buildLog = newLogPane(nil)
	w.bar = newThinBar(0)
	w.bar.Height = 8
	w.overall = newQuiet("", fyne.TextAlignLeading, fyne.TextStyle{})
	w.overall.Truncation = fyne.TextTruncateEllipsis
	w.buildParts = newPartsView(w.partLines)
	w.buildTex = newQuiet("", fyne.TextAlignLeading, fyne.TextStyle{})
	w.buildTex.Wrapping = fyne.TextWrapWord
	w.buildTex.Hide()
	top := container.NewVBox(para(buildIntro), w.buildTex, w.overall, w.bar)
	// The parts scroll between the bar and the Details pane, which holds
	// every line of the build together.
	obj := container.NewBorder(top, w.buildLog.obj, nil, nil, container.NewVScroll(card(w.buildParts.box)))
	w.buildLog.relayout = obj.Refresh
	return &page{title: titleBuild, obj: obj, enter: w.startBuild, ready: func() bool { return !w.building }, next: nextText}
}

// stopDialog asks before stopping the build: the buttons at the right,
// the way back first, and no default, so Enter never stops a build. body
// is the dialog's content, for the tests.
func (w *Wizard) stopDialog() (_ dialog.Dialog, body fyne.CanvasObject) {
	var d *dialog.CustomDialog
	back := widget.NewButtonWithIcon(stopBack, theme.NavigateBackIcon(), func() { d.Hide() })
	stop := widget.NewButtonWithIcon(stopConfirm, theme.MediaStopIcon(), func() {
		d.Hide()
		w.cancelBuild()
	})
	stop.Importance = widget.DangerImportance
	body = container.NewVBox(para(stopText), container.NewHBox(layout.NewSpacer(), back, stop))
	d = dialog.NewCustomWithoutButtons(stopTitle, body, w.win)
	d.SetOnClosed(func() {
		if w.stopD == d {
			w.stopD = nil
		}
	})
	w.stopD = d
	w.fitDialogs(w.win.Canvas().Size())
	return d, body
}

// stopWidth is the stop dialog's width in a window this wide.
func stopWidth(win float32) float32 { return max(min(420, win-48), 0) }

// fitDialogs sizes the open dialogs to a window this big, again whenever
// the window is resized: wrapped text asks for little width, so each gets
// its own, never more than the window has.
func (w *Wizard) fitDialogs(win fyne.Size) {
	if w.stopD != nil {
		w.stopD.Resize(fyne.NewSize(stopWidth(win.Width), 0))
	}
	if w.creditsD != nil {
		w.creditsD.Resize(creditsSize(win))
	}
}

// sizeWatch fills the window under its content and reports each new
// size: Fyne tells a window's content, not the app, about a resize.
type sizeWatch struct {
	widget.BaseWidget
	resized func(fyne.Size)
}

func newSizeWatch(resized func(fyne.Size)) *sizeWatch {
	s := &sizeWatch{resized: resized}
	s.ExtendBaseWidget(s)
	return s
}

func (s *sizeWatch) Resize(size fyne.Size) {
	if size != s.Size() {
		s.BaseWidget.Resize(size)
		s.resized(size)
	}
}

func (s *sizeWatch) CreateRenderer() fyne.WidgetRenderer {
	// Transparent, not nil: the software painter (the screenshots) cannot
	// fill a rectangle with no colour.
	return widget.NewSimpleRenderer(canvas.NewRectangle(color.Transparent))
}

// partLines is every line part i kept, for its Copy button.
func (w *Wizard) partLines(i int) string {
	w.partsMu.Lock()
	defer w.partsMu.Unlock()
	if w.parts == nil || i >= len(w.parts.Parts) {
		return ""
	}
	return strings.Join(w.parts.Parts[i].Lines, "\n")
}

// armParts schedules one refresh of the parts; any goroutine.
func (w *Wizard) armParts() {
	w.partsMu.Lock()
	defer w.partsMu.Unlock()
	if !w.partsArmed {
		w.partsArmed = true
		w.partsAfter(paneDelay, w.flushParts)
	}
}

// snapParts is a copy of the parts and the share done, under the lock.
func (w *Wizard) snapParts() ([]runner.Part, float64) {
	w.partsMu.Lock()
	defer w.partsMu.Unlock()
	w.partsArmed = false
	if w.parts == nil {
		return nil, 0
	}
	return w.parts.Snapshot(partShown), w.parts.Fraction()
}

// flushParts shows the parts, the overall line and the bar, on the UI
// goroutine.
func (w *Wizard) flushParts() {
	snap, frac := w.snapParts()
	now := time.Now()
	if !w.building && !w.buildEnd.IsZero() {
		now = w.buildEnd
	}
	w.buildParts.show(snap, !w.building, now)
	w.overall.SetText(overallText(snap, frac, now.Sub(w.buildStart)))
	if frac > 0 && w.building {
		w.bar.SetValue(frac)
	}
}

func (w *Wizard) cancelBuild() {
	w.procMu.Lock()
	defer w.procMu.Unlock()
	w.canceled = true
	if w.proc != nil {
		if err := w.proc.Cancel(); err != nil {
			w.Logf("cancel: %v", err)
		}
	}
}

func (w *Wizard) startBuild() {
	if w.building {
		return
	}
	w.building, w.canceled, w.buildErr = true, false, nil
	w.prog = &runner.Progress{}
	w.buildLog.Clear()
	w.bar.SetValue(0)
	w.bar.StartPulse()
	w.cancelBtn.Enable()
	w.refreshNav()
	seed := w.seedArg()
	steps, targets := w.st.StepTargets(seed, w.out)
	groups := targets
	if len(w.st.Builds()) < 2 {
		groups = nil // one platform needs no headings
	}
	w.results = nil
	w.partsMu.Lock()
	w.parts = runner.NewGroupedChecklist(steps, groups)
	w.partsMu.Unlock()
	w.buildParts.reset()
	w.doneParts.reset()
	// The Summary's plan is this build's: the preset, its config and the
	// stage's estimate as the player read them there.
	if t := w.texSummaryText(w.plan); t != "" {
		w.buildTex.SetText(t)
		w.buildTex.Show()
	} else {
		w.buildTex.Hide()
	}
	w.buildParts.notes = map[string]string{"textures": texStageNote(w.plan)}
	w.buildStart, w.buildEnd = time.Now(), time.Time{}
	w.flushParts()
	done := make(chan struct{})
	w.clockRun++
	go w.tickClock(done, w.clockRun)
	go func() {
		results, err := w.runSteps(seed, steps, targets)
		close(done)
		w.logBuildEnd(results, err)
		fyne.Do(func() { w.buildEnded(results, err) })
	}()
}

// buildEnded is the build's end on the UI goroutine: Done, and an open
// help report remade with how it ended.
func (w *Wizard) buildEnded(results []targetResult, err error) {
	w.building = false
	w.buildErr, w.results = err, results
	w.buildEnd = time.Now()
	w.bar.StopPulse()
	w.flushParts()
	w.cancelBtn.Disable()
	w.fillDone()
	w.show(pDone)
	w.refreshHelp()
}

// tickClock moves the clocks every second until done is closed: the CLI's
// lines come in bursts, minutes apart in a long step.
func (w *Wizard) tickClock(done <-chan struct{}, run int) {
	t := time.NewTicker(time.Second)
	defer t.Stop()
	for {
		select {
		case <-done:
			return
		case <-t.C:
			fyne.Do(func() { w.showTick(run) })
		}
	}
}

// showTick moves the clocks, unless the tick's build has ended since: the
// end set the final ones.
func (w *Wizard) showTick(run int) {
	if w.building && run == w.clockRun {
		w.flushParts()
	}
}

// partsDo changes the checklist under its lock and schedules a refresh.
func (w *Wizard) partsDo(f func(c *runner.Checklist)) {
	w.partsMu.Lock()
	if w.parts != nil {
		f(w.parts)
	}
	w.partsMu.Unlock()
	w.armParts()
}

// targetResult is one platform's end: its bundle, or why it has none.
type targetResult struct {
	Target, Bundle string
	Err            error // a *buildFailure, errCanceled or errNotBuilt
}

// errNotBuilt is a platform the run never reached: an earlier one stopped
// it in work they share.
var errNotBuilt = errors.New("not built")

// sharedStages are package's stages whose work every platform shares:
// one that fails there would fail the same way for the next. A failure
// before any stage (the bootstrap, the config, seed or content checks,
// the disk check) is shared too.
var sharedStages = []string{"", "import", "setup", "generate"}

// buildTree is the build tree a target compiles in, as the CLI's
// build_target names it: macOS has its own, every other target shares
// the Windows one (a Steam Deck bundle wraps the Windows build).
func buildTree(t string) string {
	if t == "macos" {
		return "macos"
	}
	return "windows"
}

// runSteps runs the steps (targets names each one's platform, "" for a
// shared prerequisite) and returns each platform's result and the run's
// error: the first failure, errCanceled, or nil when every platform made
// its bundle. A platform that fails in its own packaging, or in a build
// tree no later platform uses, lets the next one run (the user's
// 2026-10-19 request: one failure costs one installer, not all). A
// failure in shared work, or the disk check, stops the rest, which would
// only fail again; a failed build skips the platforms in the same tree.
func (w *Wizard) runSteps(seed string, steps [][]string, targets []string) ([]targetResult, error) {
	var results []targetResult
	var first error
	// rest marks the platforms not reached yet with err.
	rest := func(from int, err error) {
		for j := from; j < len(targets); j++ {
			if targets[j] != "" && !slices.ContainsFunc(results, func(r targetResult) bool { return r.Target == targets[j] }) {
				results = append(results, targetResult{Target: targets[j], Err: err})
			}
		}
	}
	broken := map[string]bool{} // build trees a platform failed to compile
	log := w.buildLog.Append
	if seed != "" {
		if err := os.WriteFile(seed, []byte(w.st.Seed()), 0o644); err != nil {
			f := &buildFailure{Step: buildPrepare, Cmd: seed, Err: err}
			rest(0, errNotBuilt)
			return results, f
		}
	}
	slug := w.opt.Cfg.Game.Slug
	for i, s := range steps {
		w.procMu.Lock()
		if w.canceled {
			w.procMu.Unlock()
			w.partsDo(func(c *runner.Checklist) { c.Stop(true, time.Now()) })
			rest(i, errCanceled)
			return results, errCanceled
		}
		// The player's "Rebuild everything" is one clean per session: a
		// Retry after it, or a platform after the one that cleaned, does
		// not clean again; one that stopped before the CLI cleaned leaves
		// it to the next.
		owe := w.st.Clean && !w.cleaned
		w.procMu.Unlock()
		tg := targets[i]
		if tg != "" && broken[buildTree(tg)] {
			results = append(results, targetResult{Target: tg, Err: errNotBuilt})
			continue
		}
		if tg != "" {
			s = withClean(s, owe)
			if i > 0 {
				// Each platform's own progress: its stage, its bundle.
				w.prog = &runner.Progress{}
			}
		}
		cmd := runner.Display(slug, s)
		log("$ " + cmd)
		w.partsDo(func(c *runner.Checklist) { c.StartCommand(i, time.Now()); c.Feed("$ "+cmd, time.Now()) })
		prog := w.prog
		p, err := w.env.Runner.Start(context.Background(), []string{"CI=1"}, func(line string) {
			log(line)
			prog.Feed(line)
			w.partsDo(func(c *runner.Checklist) { c.Feed(line, time.Now()) })
		}, s...)
		canceled := false
		if err != nil {
			w.partsDo(func(c *runner.Checklist) { c.EndCommand(err, false, time.Now()) })
		} else {
			w.procMu.Lock()
			w.proc = p
			w.procMu.Unlock()
			err = p.Wait()
			w.procMu.Lock()
			w.proc = nil
			canceled = w.canceled
			w.procMu.Unlock()
			w.partsDo(func(c *runner.Checklist) { c.EndCommand(err, canceled, time.Now()) })
		}
		if tg != "" && owe && len(prog.Steps) > 0 {
			// package prints its plan line after the clean.
			w.procMu.Lock()
			w.cleaned = true
			w.procMu.Unlock()
		}
		if canceled {
			rest(i, errCanceled)
			return results, errCanceled
		}
		if err == nil && tg != "" && prog.Bundle == "" {
			err = errNoBundle
		}
		if err != nil {
			f := w.failure(cmd, err)
			if first == nil {
				first = f
			}
			if tg == "" {
				rest(i+1, errNotBuilt)
				return results, first
			}
			results = append(results, targetResult{Target: tg, Err: f})
			if slices.Contains(sharedStages, prog.Stage) || refusedCode(f.Tail) == runner.WhyDisk {
				rest(i+1, errNotBuilt)
				return results, first
			}
			if prog.Stage == "build" {
				broken[buildTree(tg)] = true
			}
			continue
		}
		if tg != "" {
			results = append(results, targetResult{Target: tg, Bundle: prog.Bundle})
		}
	}
	return results, first
}

// withClean is a package step with --clean when on, without it otherwise.
func withClean(s []string, on bool) []string {
	out := slices.DeleteFunc(slices.Clone(s), func(a string) bool { return a == "--clean" })
	if on {
		out = append(out, "--clean")
	}
	return out
}

// failure is the build stopping in cmd: where, in the player's words, and
// the log's last lines.
func (w *Wizard) failure(cmd string, err error) *buildFailure {
	return &buildFailure{Step: failedStep(w.prog), Stage: w.prog.Stage, Label: failedLabel(w.prog), Cmd: cmd, Err: err, Tail: w.buildLog.Tail(tailLines), Log: w.prog.Log}
}

// failedStep is where the build stopped: the CLI's FAILED line, else the
// running step inside its stage, else the stage, else before the plan.
func failedStep(p *runner.Progress) string {
	switch {
	case p.Failed != "":
		return p.Failed
	case p.Stage != "" && p.Label != "" && !strings.HasPrefix(p.Label, p.Stage+":"):
		return p.Stage + ": " + p.Label
	case p.Label != "":
		return p.Label
	case p.Stage != "":
		return p.Stage
	}
	return buildPrepare
}

// failedLabel is the CLI's step the build stopped in: its FAILED line,
// else the running step, "" between steps.
func failedLabel(p *runner.Progress) string {
	if p.Failed != "" {
		return p.Failed
	}
	return p.Label
}

// logBuildEnd is the build's entry in wizard.log: each platform's
// bundle or failure with what the build said, or the cancel.
func (w *Wizard) logBuildEnd(results []targetResult, err error) {
	if errors.Is(err, errCanceled) {
		w.Logf("build canceled by the player")
	}
	logged := false
	for _, r := range results {
		var f *buildFailure
		switch {
		case r.Err == nil:
			w.Logf("build done (%s): %s", r.Target, r.Bundle)
		case errors.As(r.Err, &f):
			msg := fmt.Sprintf("build stopped (%s) at %s: %s: %v", r.Target, f.Step, f.Cmd, f.Err)
			if ex := failureExcerpt(f.Tail); len(ex) > 0 {
				msg += "\n  " + strings.Join(ex, "\n  ")
			}
			w.Logf("%s", msg)
			logged = logged || f == err
		case errors.Is(r.Err, errNotBuilt):
			w.Logf("build: %s not built", r.Target)
		}
	}
	var f *buildFailure
	if err != nil && !errors.Is(err, errCanceled) && !logged {
		if errors.As(err, &f) {
			msg := fmt.Sprintf("build stopped at %s: %s: %v", f.Step, f.Cmd, f.Err)
			if ex := failureExcerpt(f.Tail); len(ex) > 0 {
				msg += "\n  " + strings.Join(ex, "\n  ")
			}
			w.Logf("%s", msg)
		} else {
			w.Logf("build: %v", err)
		}
	}
}

// --- done

func (w *Wizard) donePage() *page {
	w.doneBox = container.NewVBox()
	w.doneParts = newPartsView(w.partLines)
	w.diskLabel = para("")
	w.freeBtn = widget.NewButton(freeSpaceText, w.freeSpace)
	return &page{title: titleDone, obj: container.NewVScroll(w.doneBox), next: doneNext}
}

// doneResults are the run's platforms as they ended; a run without
// results (one set by hand in tests, or before this was kept) is its one
// platform's progress.
func (w *Wizard) doneResults() []targetResult {
	if len(w.results) > 0 {
		return w.results
	}
	if w.buildErr == nil && w.prog != nil && w.prog.Bundle != "" {
		return []targetResult{{Target: w.st.Target, Bundle: w.prog.Bundle}}
	}
	return nil
}

func (w *Wizard) fillDone() {
	c := w.opt.Cfg
	var items []fyne.CanvasObject
	var f *buildFailure
	// Back to review and Try again (D10): the answers kept, or the same
	// build again.
	review := widget.NewButtonWithIcon(backToReview, theme.NavigateBackIcon(), func() { w.show(pSummary) })
	again := highButton(tryAgainText, theme.ViewRefreshIcon(), func() { w.show(pBuild) })
	retry := []fyne.CanvasObject{review, again}
	results := w.doneResults()
	var made []targetResult
	for _, r := range results {
		if r.Err == nil {
			made = append(made, r)
		}
	}
	w.pages[pDone].title = titleStopped
	if w.buildErr == nil && len(made) > 0 {
		w.pages[pDone].title = titleDone
	}
	if len(made) > 0 && w.buildErr != nil {
		// Some made, some not: what each computer got, then what stopped.
		items = append(items, bold(doneSome))
		for _, r := range results {
			items = append(items, para(platformEnd(r)))
		}
	}
	for _, r := range made {
		if w.st.Update() && isPatch(r.Bundle) && len(results) == 1 {
			// The update board (the p2 D7): one device, one update.
			w.pages[pDone].title = doneUpdateTitle
			items = append(items, w.updateDone(r.Target, r.Bundle)...)
			continue
		}
		head := doneReady
		if len(results) > 1 {
			head = fmt.Sprintf(doneReadyFor, platformName[r.Target])
		}
		bundle, target := r.Bundle, r.Target
		// A card per platform made (D10), its glyph by its heading.
		icon := widget.NewIcon(theme.NewPrimaryThemedResource(platformIcon(target)))
		top := container.NewBorder(nil, nil, container.NewCenter(container.NewGridWrap(fyne.NewSquareSize(28), icon)), nil,
			heading(head, sizeCardTitle))
		rows := []fyne.CanvasObject{top, mono(bundle), para(applyText(target, bundle))}
		row := []fyne.CanvasObject{widget.NewButtonWithIcon(openBundleFolder, theme.FolderOpenIcon(),
			func() { w.openPath(filepath.Dir(bundle)) })}
		if target == model.Android {
			rows = append(rows, container.NewHBox(row...))
			items = append(items, card(rows...), w.androidCard(bundle))
			continue
		}
		if target == hostinfo.NativeTarget() {
			install := highButton(installNowText, theme.DownloadIcon(), func() { w.installNow(target, bundle) })
			row = append(row, install)
		}
		rows = append(rows, container.NewHBox(row...))
		if w.st.Update() && isPatch(bundle) {
			// The applier refuses another build; the override note is D8's.
			rows = append(rows, para(doneWrongBuild))
			if note := w.overrideNote(w.plan); note != "" {
				rows = append(rows, para(note))
			}
		}
		rows = append(rows, hintText(fmt.Sprintf(doneData, c.Data[target])))
		items = append(items, card(rows...))
	}
	if len(made) > 0 {
		items = append(items, container.NewBorder(nil, nil, nil, w.freeBtn, w.diskLabel))
		w.showDisk()
	}
	switch {
	case w.buildErr == nil && len(made) > 0:
	case errors.Is(w.buildErr, errCanceled):
		items = append(items, bold(doneCanceled))
		items, _ = w.doneChecklist(items)
		items = append(items, container.NewHBox(retry...), para(doneRetry))
	default:
		if f = w.lastFailure(); f == nil {
			// No error and nothing made: the bare fact, as the build left it.
			f = &buildFailure{Step: buildPrepare, Tail: w.buildLog.Tail(tailLines)}
		}
		stopped := heading(fmt.Sprintf(failedHeading, f.Step), sizeCardTitle)
		stopped.Segments[0].(*widget.TextSegment).Style.ColorName = theme.ColorNameError
		items = append(items, stopped)
		var said bool
		items, said = w.doneChecklist(items)
		// Without a failed part (the build stopped before its first
		// command), what the build said stands on its own.
		if ex := failureExcerpt(f.Tail); len(ex) > 0 && !said {
			items = append(items, bold(doneSaid), mono(strings.Join(ex, "\n")))
		}
		// The board's help card: the report holds the exit status, the
		// command, the logs' folder and the lines to send.
		items = append(items, w.helpCard(), container.NewHBox(retry...), para(doneRetry))
		if refusedCode(f.Tail) == runner.WhyDisk {
			// Not a verdict on the build: Retry once space is free.
			items = append(items, para(doneDisk))
		} else if w.st.Update() && refusedUpdate(f.Tail) {
			// package refused the update the plan expected (D7).
			items = append(items, para(failedFresh), container.NewHBox(freshButton(w)))
		}
	}
	items = append(items, spaced(noticeBox(noticeLead, fmt.Sprintf(noticeBody, c.Game.Name), noticeTail)))
	w.doneBox.Objects = items
	w.doneBox.Refresh()
	if w.cur == pDone {
		w.title.SetText(w.pages[pDone].title)
	}
}

// updateDone is the Done page of an update made: the device and the
// update ID, the steps that put it on the device, Apply on this computer
// for this computer's own platform, and the line that another version
// refuses it.
func (w *Wizard) updateDone(target, bundle string) []fyne.CanvasObject {
	id := ""
	if b := w.changesBase(); b != nil {
		id = b.ID
	}
	var size int64
	if p := w.plan; p != nil && p.Output != nil {
		if p.Output.Base != nil && p.Output.Base.ID != "" {
			id = p.Output.Base.ID
		}
		size = p.Output.PatchSize
	}
	sub := fmt.Sprintf(doneUpdateFor, targetDevice[target], id)
	if size > 0 {
		sub += fmt.Sprintf(doneUpdateSize, sizeText(size))
	}
	ok := widget.NewIcon(theme.NewSuccessThemedResource(theme.ConfirmIcon()))
	top := container.NewBorder(nil, nil, container.NewGridWrap(fyne.NewSquareSize(44), ok), nil,
		container.NewVBox(layout.NewSpacer(), para(sub), layout.NewSpacer()))
	steps := []fyne.CanvasObject{heading(doneUpdatePut, sizeCardTitle)}
	for i, s := range updateSteps[target] {
		text := widget.NewRichTextFromMarkdown(s)
		text.Wrapping = fyne.TextWrapWord
		steps = append(steps, container.NewBorder(nil, nil,
			container.NewVBox(layout.NewSpacer(), badge(pillNeutral, fmt.Sprint(i+1)), layout.NewSpacer()), nil, text))
	}
	steps = append(steps, mono(bundle))
	var row []fyne.CanvasObject
	// Another computer's build, even of this platform, refuses it.
	if target == hostinfo.NativeTarget() && w.baseIsInstall() {
		apply := highButton(doneApplyHere, theme.DownloadIcon(), func() { w.installNow(target, bundle) })
		row = append(row, apply)
	}
	row = append(row, widget.NewButtonWithIcon(openBundleFolder, theme.FolderOpenIcon(),
		func() { w.openPath(filepath.Dir(bundle)) }))
	steps = append(steps, container.NewHBox(row...))
	items := []fyne.CanvasObject{top, card(steps...), stateLine(stateLater, doneWrongBuild)}
	if note := w.overrideNote(w.plan); note != "" {
		items = append(items, stateLine(stateWarn, note))
	}
	return append(items, hintText(fmt.Sprintf(doneData, w.opt.Cfg.Data[target])))
}

// platformEnd is one platform's line on the Done page.
func platformEnd(r targetResult) string {
	name := platformName[r.Target]
	var f *buildFailure
	switch {
	case r.Err == nil:
		return fmt.Sprintf(donePlatformMade, name)
	case errors.As(r.Err, &f):
		return fmt.Sprintf(donePlatformStop, name, f.Step)
	case errors.Is(r.Err, errCanceled):
		return fmt.Sprintf(donePlatformAbort, name)
	}
	return fmt.Sprintf(donePlatformNot, name)
}

// doneChecklist adds the build's parts as they ended, the failed one open
// with what it said; said is whether a failed part has lines to show.
func (w *Wizard) doneChecklist(items []fyne.CanvasObject) (_ []fyne.CanvasObject, said bool) {
	snap, _ := w.snapParts()
	if len(snap) == 0 {
		return items, false
	}
	end := w.buildEnd
	if end.IsZero() {
		end = time.Now()
	}
	w.doneParts.show(snap, true, end)
	for _, p := range snap {
		said = said || p.State == runner.PartFailed && len(p.Lines) > 0
	}
	return append(items, w.doneParts.box), said
}

// setupIn is the Windows bundle's setup program: the one *-setup.exe in
// the bundle folder. A listing, not a glob: the player's folder name may
// hold glob characters ("D:\Games [2026]").
func setupIn(bundle string) (string, error) {
	ents, err := os.ReadDir(bundle)
	if err != nil {
		return "", err
	}
	var m []string
	for _, e := range ents {
		if e.Type().IsRegular() && strings.HasSuffix(strings.ToLower(e.Name()), "-setup.exe") {
			m = append(m, filepath.Join(bundle, e.Name()))
		}
	}
	if len(m) != 1 {
		return "", fmt.Errorf("the bundle %s has %d setup programs, not one", bundle, len(m))
	}
	return m[0], nil
}

// installNow installs on this computer by the target's own route: the
// setup program, the .dmg, or install.sh in a terminal (it may ask about
// umu there).
func (w *Wizard) installNow(target, bundle string) {
	var err error
	switch target {
	case "windows":
		// A patch folder's applier, else the full bundle's setup program.
		prog := filepath.Join(bundle, "apply.exe")
		if !isPatch(bundle) {
			prog, err = setupIn(bundle)
		}
		if err == nil {
			err = exec.Command(prog).Start()
		}
	case "macos":
		err = OpenPath(bundle)
	case "steamos":
		dir := strings.TrimSuffix(bundle, ".tar")
		err = fetch.Unpack(bundle, dir)
		if err == nil {
			script := fetch.Find(dir, "install.sh")
			// install.sh on a patch folder runs patch; the Steam
			// shortcut is the full install's, already made.
			line := `cd "$1" && ./install.sh --steam`
			if isPatch(bundle) {
				line = `cd "$1" && ./install.sh`
			}
			if script == "" {
				err = playerError(installNoScript)
			} else {
				err = termlaunch.Open(line, filepath.Dir(script))
			}
		}
	}
	if err != nil {
		w.errorBox(err)
	}
}

// needBytes is the free space the build folder needs: the Welcome page's
// figure, or the CLI's own estimate once doctor has run and it is larger.
func (w *Wizard) needBytes() uint64 {
	need := uint64(hostinfo.NeedBytes)
	if w.doctor != nil && w.doctor.Resources != nil && w.doctor.Resources.DiskNeed != nil {
		need = max(need, uint64(max(0, *w.doctor.Resources.DiskNeed)))
	}
	return need
}

// jobsChoices are the Summary's build jobs: Automatic (with the count
// doctor sized, when known), then 1 to the core count.
func jobsChoices(auto, cores int) []string {
	first := jobsAuto
	if auto > 0 {
		first = fmt.Sprintf(jobsAutoN, auto)
	}
	out := []string{first}
	for n := 1; n <= max(cores, 1); n++ {
		out = append(out, fmt.Sprint(n))
	}
	return out
}

// jobsSelect sets --jobs for package; the choice is kept in the settings.
func (w *Wizard) jobsSelect() fyne.CanvasObject {
	auto, cores := 0, runtime.NumCPU()
	if w.doctor != nil && w.doctor.Resources != nil {
		auto = w.doctor.Resources.Jobs
		if c := w.doctor.Resources.Cores; c != nil && *c > 0 {
			cores = *c
		}
	}
	vals := jobsChoices(auto, cores)
	sel := widget.NewSelect(vals, nil)
	if w.st.Jobs >= len(vals) {
		// Saved on a computer with more cores: back to Automatic, so the
		// select shows what package gets.
		w.st.Jobs = 0
	}
	sel.SetSelected(vals[max(0, w.st.Jobs)])
	sel.OnChanged = func(v string) {
		w.st.Jobs = max(0, slices.Index(vals, v))
		w.settings.Jobs = w.st.Jobs
		w.saveSettings()
	}
	return container.NewVBox(widget.NewLabel(summaryJobs), sel)
}

// androidLicense is Review's tick for Google's Android SDK licence
// (android-build-anywhere D8): Build waits for it when the run makes the
// Android app, and only then does package android get the flag. The tick
// is never saved: each new build asks.
func (w *Wizard) androidLicense() fyne.CanvasObject {
	check := widget.NewCheck(androidLicenseText, func(on bool) {
		w.st.AndroidLicense = on
		w.refreshNav()
	})
	check.SetChecked(w.st.AndroidLicense)
	link := w.hintLink(&gamecfg.Link{Text: androidLicenseLink, URL: androidLicenseURL})
	return card(hintText(androidLicenseHint), link, check)
}
