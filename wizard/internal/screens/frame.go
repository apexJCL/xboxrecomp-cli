package screens

import (
	"fmt"
	"slices"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/layout"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"
)

// The window's size (D4): the boards' 780 by 640. The page column never
// lays out narrower than frameMinWidth, so a smaller window scrolls its
// edge rather than squeezing the cards.
const (
	frameWidth    = 780
	frameHeight   = 640
	frameMinWidth = 720
)

// header is the frame's top (D4): the game's icon on its tile, the game's
// name over the sub-line, the getting-ready chip and Get help; then the
// local source's banner, the rule, the stepper and the page's heading.
func (w *Wizard) header() fyne.CanvasObject {
	icon := fyne.CurrentApp().Icon()
	if icon == nil {
		icon = theme.ComputerIcon()
	}
	name := heading(w.opt.Cfg.Game.Name, theme.SizeNameText)
	w.headSub = smallText("", "")
	w.chip = newChip()
	w.help = widget.NewButtonWithIcon(helpButton, theme.HelpIcon(), w.showHelp)
	w.help.Importance = widget.LowImportance
	words := container.New(layout.NewCustomPaddedVBoxLayout(-6), name, w.headSub)
	right := container.NewHBox(container.NewCenter(w.chip), w.help)
	// The words centred in the row's height but at its left: a Center in
	// a Border's middle would put them in the middle of the row.
	top := container.NewBorder(nil, nil,
		container.NewHBox(container.NewCenter(iconTile(icon, 32)), container.NewCenter(words)), right)
	rows := []fyne.CanvasObject{container.New(layout.NewCustomPaddedLayout(10, 10, 16, 16), top)}
	if s := w.opt.Source; s != nil {
		rows = append(rows, container.New(layout.NewCustomPaddedLayout(0, 6, 16, 16),
			blockedLine(SourceBanner(s.Commit, s.Dirty, s.Local.Path))))
	}
	w.title = widget.NewLabelWithStyle("", fyne.TextAlignLeading, fyne.TextStyle{Bold: true})
	w.title.SizeName = sizeHeading
	w.title.Wrapping = fyne.TextWrapWord
	w.steps = newStepper()
	w.step = newQuiet(sizeSmall, fyne.TextAlignTrailing, fyne.TextStyle{})
	w.stepBar = w.steps.bar
	w.stepRow = container.NewBorder(nil, nil, nil, container.NewVBox(layout.NewSpacer(), w.step), w.steps.obj)
	rows = append(rows, rule(), container.New(layout.NewCustomPaddedLayout(12, 0, 22, 22),
		container.NewVBox(w.stepRow, w.title)))
	return container.NewVBox(rows...)
}

// bottom is the frame's foot (D4): Back, the credits button centred (the
// user's 2026-10-19 request: one tap away on every page) and the
// moving-on button, which Cancel replaces while the build runs; then the
// version, small and low, at the bottom right (the user's 2026-10-15
// request). The pins a bug report wants are in Review's technical
// details.
func (w *Wizard) bottom() fyne.CanvasObject {
	w.credits = widget.NewButton(creditsButton, func() { d, _ := w.creditsDialog(); d.Show() })
	w.cancelBtn = widget.NewButton(cancelText, func() {
		d, _ := w.stopDialog()
		d.Show()
	})
	w.cancelBtn.Hide()
	right := container.NewStack(w.nextObj, w.cancelBtn)
	nav := container.NewBorder(nil, nil, w.back, right, container.NewCenter(newOutlineButton(w.credits)))
	// The help report's foot is its Back alone, to the page it covers
	// (the feedback's D1): a build under it keeps its Cancel there.
	helpBack := widget.NewButtonWithIcon(backText, theme.NavigateBackIcon(), w.closeHelp)
	w.navRow, w.helpNav = nav, container.NewBorder(nil, nil, helpBack, nil)
	w.helpNav.Hide()
	f := footerText
	if w.opt.Cfg.Release.Dev {
		f = footerDev
	}
	w.footer = newQuiet(theme.SizeNameCaptionText, fyne.TextAlignTrailing, fyne.TextStyle{})
	w.footer.Truncation = fyne.TextTruncateEllipsis
	w.footer.SetText(fmt.Sprintf(f, w.opt.Version))
	pad := theme.Padding()
	return container.NewVBox(rule(), container.New(layout.NewCustomPaddedLayout(8, 0, 16, 16), container.NewStack(nav, w.helpNav)),
		container.New(layout.NewCustomPaddedLayout(-2*pad, 0, 0, 16), w.footer))
}

// stepNames are the stepper's steps for the chosen path: the pages of
// order() that are a step, by name. Welcome, Building and Done are not.
var stepNames = map[int]string{pDump: stepYourGame, pTarget: stepPlatforms, pOptions: stepOptions,
	pSummary: stepReview, pBase: stepDevice, pChanges: stepChanges}

// stepsOf is the path's steps, pages and names in order.
func (w *Wizard) stepsOf() (pages []int, names []string) {
	for _, p := range w.order() {
		if n, ok := stepNames[p]; ok {
			pages, names = append(pages, p), append(names, n)
		}
	}
	return pages, names
}

// showSteps sets the stepper for page i; a page that is not a step hides
// it.
func (w *Wizard) showSteps(i int) {
	pages, names := w.stepsOf()
	k := slices.Index(pages, i)
	if k < 0 {
		w.stepRow.Hide()
		w.step.SetText("")
		return
	}
	w.steps.set(names, k)
	// The text carries the step for a reader who cannot see the fills.
	w.step.SetText(fmt.Sprintf(stepText, k+1, len(pages)))
	w.stepRow.Show()
}

// showHeadSub is the header's sub-line: the wizard's version on Welcome,
// the path after it.
func (w *Wizard) showHeadSub() {
	switch {
	case w.cur == pWelcome || w.st.Path == "":
		// The version is in the footer already.
		w.headSub.SetText(headWelcome)
	case w.st.Update():
		w.headSub.SetText(headUpdate)
	default:
		w.headSub.SetText(headFresh)
	}
}

// showChip is the chip for where getting ready is (D5): nothing before
// it starts, a spinner while it runs, then ready, one thing needing the
// player, or stopped.
func (w *Wizard) showChip() {
	switch {
	case w.checking:
		w.chip.set(pillBusy, chipBusy)
	case w.checksErr != nil && w.fixFirst() == nil:
		w.chip.set(pillBad, chipStopped)
	case w.checksErr != nil || w.doctor != nil && len(w.okTargets()) < len(w.wantedTargets()):
		w.chip.set(pillWarn, chipNeeds)
	case w.doctor != nil:
		w.chip.set(pillOK, chipReady)
	default:
		w.chip.set(pillQuiet, "")
	}
}

// wantedTargets are the platforms the player ticked, or the one chosen.
func (w *Wizard) wantedTargets() []string { return w.st.Builds() }
