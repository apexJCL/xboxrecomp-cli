package screens

import (
	"errors"
	"fmt"
	"slices"
	"strings"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"

	"wizard/internal/hostinfo"
	"wizard/internal/model"
	"wizard/internal/runner"
)

// Platforms (D7) is a card per platform of the game: the ones this
// computer can build to tick, the others quiet with why. Getting ready's
// outcome is here too, since it has no page of its own (D5): the one
// thing the player must do first, or why it stopped, over the cards, and
// what was checked under them.

// fixStep is the one thing the player must do before a build: the words
// and the button that does it.
type fixStep struct {
	text   string
	action runner.Action
}

// fixFirst is the first fix getting ready asks for: its own stop on a
// missing tool, else this computer's platform's, else any platform's.
// nil when there is none with a button.
func (w *Wizard) fixFirst() *fixStep {
	var need *NeedError
	if errors.As(w.checksErr, &need) && need.Action.Kind != "" {
		return &fixStep{need.Msg, need.Action}
	}
	if w.doctor == nil {
		return nil
	}
	ts := slices.Clone(w.opt.Cfg.Targets)
	native := hostinfo.NativeTarget()
	slices.SortStableFunc(ts, func(a, b string) int {
		switch {
		case a == native && b != native:
			return -1
		case b == native && a != native:
			return 1
		}
		return 0
	})
	brew := BrewPath() != ""
	for _, t := range ts {
		ok, why := w.doctor.Target(t)
		if ok {
			continue
		}
		if a := runner.Actions(why); len(a) > 0 {
			return &fixStep{plainBlocker(why[0], brew), a[0]}
		}
	}
	return nil
}

func (w *Wizard) targetPage() *page {
	w.targetBox = container.NewVBox()
	return &page{title: titleTarget, obj: container.NewVScroll(w.targetBox), enter: w.fillTargets,
		ready: func() bool {
			if w.doctor == nil || w.checking {
				return false
			}
			ok := w.okTargets()
			builds := w.st.Builds()
			for _, t := range builds {
				if !slices.Contains(ok, t) {
					return false
				}
			}
			return len(builds) > 0
		}}
}

// targetSub is a platform card's sub-line: where its build goes.
func targetSub(t string) string {
	switch {
	case t == hostinfo.NativeTarget():
		return targetHere
	case t == "macos":
		return targetMacOnly
	}
	return targetCopy
}

// fillTargets offers the game's platforms: a check card each on Fresh,
// so one run makes several installers, and radio cards on Update, whose
// base is one platform's build. A choice this computer cannot build is
// dropped.
func (w *Wizard) fillTargets() {
	ok := w.okTargets()
	if w.doctor != nil {
		w.keepTargets(ok)
	}
	w.targetRadios = map[string]*choiceCard{}
	w.targetChecks = map[string]*choiceCard{}
	intro := targetIntro
	if w.st.Update() {
		intro = targetIntroUpdate
	}
	items := []fyne.CanvasObject{para(intro)}
	if n := w.readyNotice(); n != nil {
		items = append(items, n)
	}
	cols := min(max(len(w.opt.Cfg.Targets), 1), 3)
	grid := container.NewGridWithColumns(cols)
	fix := w.fixFirst()
	brew := BrewPath() != ""
	for _, t := range w.opt.Cfg.Targets {
		c := w.targetCard(t)
		switch {
		case w.doctor == nil && w.checksErr == nil:
			c.Disable()
			busy := newChip()
			busy.set(pillBusy, statusChecking)
			c.setStatus(busy)
		case w.doctor == nil:
			c.Disable()
		case slices.Contains(ok, t):
			c.setStatus(badge(pillOK, targetReady))
		default:
			c.Disable()
			_, why := w.doctor.Target(t)
			if fix != nil && len(runner.Actions(why)) > 0 {
				c.setStatus(badge(pillWarn, targetNeedsStep))
			} else {
				var words []string
				for _, r := range why {
					words = append(words, plainBlocker(r, brew))
				}
				c.setStatus(container.NewVBox(badge(pillQuiet, targetNotHere), smallText(strings.Join(words, " "), "")))
			}
		}
		grid.Add(c)
	}
	items = append(items, grid)
	if hostinfo.IsDeck() {
		items = append(items, para(targetDeck))
	}
	items = append(items, w.checkedAccordion())
	w.targetBox.Objects = items
	w.targetBox.Refresh()
	w.refreshNav()
}

// keepTargets drops the choices this computer cannot build and keeps one.
func (w *Wizard) keepTargets(ok []string) {
	if w.st.Update() {
		if !slices.Contains(ok, w.st.Target) && len(ok) > 0 {
			w.st.Target = ok[0]
		}
		return
	}
	// The fresh ticks, kept through a visit to Update's one choice.
	chosen := w.st.Targets
	if len(chosen) == 0 {
		chosen = []string{w.st.Target}
	}
	var keep []string
	for _, t := range chosen {
		if slices.Contains(ok, t) {
			keep = append(keep, t)
		}
	}
	if len(keep) == 0 && len(ok) > 0 {
		keep = ok[:1]
	}
	w.st.SetTargets(keep)
}

// targetCard is a platform's card: a check on Fresh, where the last
// ticked one stays (a build makes at least one platform), and a radio on
// Update.
func (w *Wizard) targetCard(t string) *choiceCard {
	var c *choiceCard
	icon := theme.NewPrimaryThemedResource(platformIcon(t))
	if w.st.Update() {
		c = newChoiceCard(icon, model.TargetLabels[t], targetSub(t), false, func() {
			w.st.Target = t
			for other, r := range w.targetRadios {
				r.setOn(other == t)
			}
			w.refreshNav()
		})
		c.setOn(t == w.st.Target)
		w.targetRadios[t] = c
		return c
	}
	c = newChoiceCard(icon, model.TargetLabels[t], targetSub(t), true, func() {
		on := !c.on
		ts := slices.DeleteFunc(slices.Clone(w.st.Targets), func(x string) bool { return x == t })
		if on {
			ts = append(ts, t)
		}
		if len(ts) == 0 {
			return
		}
		c.setOn(on)
		w.st.SetTargets(ts)
		w.settings.Targets = hostinfo.Targets(w.st.Targets)
		w.saveSettings()
		w.refreshNav()
	})
	c.setOn(slices.Contains(w.st.Targets, t))
	w.targetChecks[t] = c
	return c
}

// readyNotice is getting ready's outcome when the player has to act: the
// one thing first with its button, or why it stopped with Check again
// and Get help. nil while it runs or once nothing is in the way.
func (w *Wizard) readyNotice() fyne.CanvasObject {
	if w.checking {
		return nil
	}
	if f := w.fixFirst(); f != nil {
		return card(heading(fmt.Sprintf(oneThingFirst, lowerFirst(f.text)), sizeCardTitle),
			container.NewHBox(w.actionButton(f.action)))
	}
	if w.checksErr == nil {
		return nil
	}
	// Its own Check again: the checks table's sits in What was checked.
	again := widget.NewButtonWithIcon(retryText, theme.ViewRefreshIcon(), w.runChecks)
	help := widget.NewButtonWithIcon(helpButton, theme.HelpIcon(), w.showHelp)
	return card(heading(chipStopped, sizeCardTitle), para(plainPrepare(w.checksErr)),
		container.NewHBox(again, help))
}

// checkedAccordion is "What was checked": the verified downloads line
// (the CLI's and the wizard's checksums, seen), the checks table and the
// log, closed until the player opens it.
func (w *Wizard) checkedAccordion() fyne.CanvasObject {
	var items []fyne.CanvasObject
	if w.env != nil && w.env.Checked > 0 {
		items = append(items, stateLine(stateOK, fmt.Sprintf(verifiedText, w.env.Checked)))
	}
	// The checks page is never shown on the way (it has no step): its
	// table and log are shown here.
	items = append(items, container.New(&fixedHeight{h: 260}, w.checksObj))
	acc := widget.NewAccordion(widget.NewAccordionItem(whatChecked, container.NewVBox(items...)))
	return acc
}
