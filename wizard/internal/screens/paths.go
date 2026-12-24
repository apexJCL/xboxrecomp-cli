package screens

import (
	"errors"
	"fmt"
	"regexp"
	"slices"
	"strings"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/dialog"
	"fyne.io/fyne/v2/layout"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"
	"github.com/ncruces/zenity"

	"wizard/internal/hostinfo"
	"wizard/internal/model"
	"wizard/internal/runner"
)

// The two paths (the wizard-paths design): Fresh makes the full
// installer, Update a patch for a build the player picks. The pages
// after Welcome depend on the path (D1); getting ready runs behind them
// and has no page of its own (the redesign's D5); the Base page lists what the
// device can have from the CLI's plan (D2); the Changes page sets the
// tweaks (D3, D9); a build that cannot be updated offers Fresh (D7).

// order is the chosen path's pages. An unchosen path shows Fresh's, as
// it builds. Update has no Platforms page: an update is for one device,
// which the Device page picks with its platform switch (the p2 design's
// D1).
func (w *Wizard) order() []int {
	if !w.st.Update() {
		return []int{pWelcome, pDump, pTarget, pOptions, pSummary, pBuild, pDone}
	}
	o := []int{pWelcome, pBase, pChanges}
	if w.st.NeedDisc {
		o = append(o, pDump)
	}
	return append(o, pSummary, pBuild, pDone)
}

// move goes d pages along the path's order.
func (w *Wizard) move(d int) {
	o := w.order()
	if k := slices.Index(o, w.cur) + d; k >= 0 && k < len(o) {
		w.show(o[k])
	}
}

// --- the choice on Welcome

// pathChoice is Fresh and Update as two choice cards in a row, each
// with its glyph, its name and what it makes, and under both the chosen
// one's sentence. They act as radios: one is chosen at a time, and none
// until the player picks or the saved settings say.
func (w *Wizard) pathChoice() fyne.CanvasObject {
	w.pathTiles = map[string]*choiceCard{}
	row := container.NewGridWithColumns(2)
	for _, c := range []struct {
		path, label, sub string
		icon             fyne.Resource
	}{
		{model.PathFresh, pathFresh, pathFreshSub, theme.FileApplicationIcon()},
		{model.PathUpdate, pathUpdate, pathUpdateSub, theme.ViewRefreshIcon()},
	} {
		t := newChoiceCard(theme.NewPrimaryThemedResource(c.icon), c.label, c.sub, false, func() { w.setPath(c.path) })
		w.pathTiles[c.path] = t
		row.Add(t)
	}
	w.pathHelp = hintText("")
	w.syncPath()
	return container.NewVBox(heading(pathHeading, sizeCardTitle), row, w.pathHelp)
}

// pathHints are the sentences under the tiles, by path.
var pathHints = map[string]string{model.PathFresh: pathFreshHint, model.PathUpdate: pathUpdateHint}

// syncPath shows the state's path on the tiles and its sentence under
// them.
func (w *Wizard) syncPath() {
	for p, t := range w.pathTiles {
		t.setOn(p == w.st.Path)
	}
	if w.pathHelp != nil {
		help, ok := pathHints[w.st.Path]
		if !ok {
			help = pathPickHint
		}
		w.pathHelp.SetText(help)
	}
}

// setPath chooses a path and saves it, so the wizard opens on it next
// time (D1). The target and the folders stay.
func (w *Wizard) setPath(p string) {
	if w.st.Path != p {
		w.st.Path = p
		w.settings.Path = p
		w.saveSettings()
	}
	w.syncPath()
	if w.pages != nil {
		w.refreshNav()
	}
}

// toFresh is "Make a Fresh build instead": the target, the folders and
// the disc stay, and the next page is the first Fresh needs that the
// player has not seen.
func (w *Wizard) toFresh() {
	w.setPath(model.PathFresh)
	if w.st.Dump == "" {
		w.show(pDump)
		return
	}
	w.show(pOptions)
}

// under is a choice's sentence lined up with the choice's own words,
// which start after its box (as optionHint's).
func under(o fyne.CanvasObject) fyne.CanvasObject {
	indent := theme.Size(theme.SizeNameInlineIcon) + 2*theme.Size(theme.SizeNameInputBorder)
	return container.New(layout.NewCustomPaddedLayout(0, 0, indent, 0), o)
}

// freshButton moves the player on to Fresh: the page's call to act (D6).
func freshButton(w *Wizard) fyne.CanvasObject {
	return highButton(freshInstead, nil, w.toFresh)
}

// --- what the device has now (D2)

// baseRow is one build the update can be for.
type baseRow struct {
	label  string
	detail string
	arg    string // what --patch-from takes for it
	usable bool
	base   *runner.PlanBase
}

func (w *Wizard) basePage() *page {
	w.baseBox = container.NewVBox()
	w.baseBar = newThinBar(0)
	return &page{title: titleHas, obj: container.NewVScroll(w.baseBox), enter: w.enterBase,
		ready: func() bool { return w.st.PatchFrom != "" && w.baseBuildable() }}
}

// baseBuildable says getting ready let this platform through: it has
// ended without an error, and its report (when there is one) can build
// the platform. The builds come from the CLI it fetches (D3).
func (w *Wizard) baseBuildable() bool {
	if w.checking || w.checksErr != nil {
		return false
	}
	return w.doctor == nil || slices.Contains(w.okTargets(), w.st.Target)
}

// enterBase is the Device page: while getting ready runs it waits with
// its progress; once it has ended the platform is one this computer can
// build and the builds are asked (D3).
func (w *Wizard) enterBase() {
	if w.checking {
		w.fillBase()
		return
	}
	if w.doctor != nil {
		w.keepTargets(w.okTargets())
	}
	w.askBases()
}

// askBases asks the CLI for the builds made here and this computer's
// install, off the UI thread; an answer a newer ask overtook is dropped.
func (w *Wizard) askBases() {
	w.dropBases()
	run := w.baseRun
	w.fillBase()
	if w.env == nil {
		w.baseAsked = true
		w.fillBase()
		return
	}
	r := w.env.Runner
	args := w.st.BasesArgs()
	w.async(func() {
		p, err := w.planAsk(r, args)
		fyne.Do(func() {
			if run != w.baseRun {
				return
			}
			if err != nil {
				w.Logf("builds: %v", err)
				p = nil
			}
			w.basePlan, w.baseAsked = p, true
			w.fillBase()
		})
	})
}

// baseRows are the plan's candidates: this computer's install on its own
// platform, then the builds made here, newest first.
func (w *Wizard) baseRows() []baseRow {
	p := w.basePlan
	if p == nil {
		return nil
	}
	var rows []baseRow
	if o := p.Output; o != nil && o.Installed != nil && w.native() {
		b := o.Installed
		r := rowOf(fmt.Sprintf(hasInstalled, verText(b.Version)), b, b.Path)
		if b.Path == "" {
			r.usable, r.detail = false, fmt.Sprintf(hasCannot, b.Origin)
		}
		rows = append(rows, r)
	}
	for i := range p.Bases {
		b := &p.Bases[i]
		made := b.Made
		if len(made) > 10 {
			made = made[:10]
		}
		rows = append(rows, rowOf(fmt.Sprintf(hasBuild, verText(b.Version), made), b, short(b.Sha256)))
	}
	return rows
}

func rowOf(label string, b *runner.PlanBase, arg string) baseRow {
	r := baseRow{label: label, arg: arg, usable: b.Usable && arg != "", base: b}
	switch {
	case b.ID == "":
		r.detail = hasUnreadable
	case onlySame(b.WhyCodes) && arg != "":
		// The Base page's plan has no tweaks yet: a tweak picked on the
		// Changes page makes a new version of the same code, and the
		// Summary's plan says when nothing changed after all.
		r.usable = true
		r.detail = fmt.Sprintf(hasDetail, b.ID, tweaksText(b.Tweaks)) + " · " + hasSameCode
	case !b.Usable:
		r.detail = cannotText(b.WhyCodes, b.Why)
	default:
		r.detail = fmt.Sprintf(hasDetail, b.ID, tweaksText(b.Tweaks)) + sizedAbout(b.PatchSize)
	}
	return r
}

func sizedAbout(n int64) string {
	if n <= 0 {
		return ""
	}
	return fmt.Sprintf(hasSize, sizeText(n))
}

// tweaksText is a build's tweaks as the player reads them.
func tweaksText(t runner.PlanTweaks) string {
	key, pack := basePack(t)
	if pack == nil {
		return hasNoTweaks
	}
	s := tweakTexts[key].name
	if pack.Scale > 0 {
		s += fmt.Sprintf(", %dx", pack.Scale)
	}
	return s
}

// basePack is the build's pack and its plan key; a bundle carries one.
func basePack(t runner.PlanTweaks) (string, *runner.PlanPack) {
	switch {
	case t.TexturePack != nil:
		return "texture_pack", t.TexturePack
	case t.HudPack != nil:
		return "hud_pack", t.HudPack
	}
	return "", nil
}

func baseHas(t runner.PlanTweaks) map[string]bool {
	return map[string]bool{"hud_pack": t.HudPack != nil, "texture_pack": t.TexturePack != nil}
}

// hasPack says the base carries a pack of either kind.
func (w *Wizard) hasPack() bool {
	for _, on := range w.st.BaseHas {
		if on {
			return true
		}
	}
	return false
}

var sharePct = regexp.MustCompile(`would be (\d+%)`)

// cannotText says in the player's words why a build cannot take this
// update (D7): the plan's reason codes pick the text; the CLI's reasons
// are shown as they are only for a code the wizard does not know.
func cannotText(codes, why []string) string {
	j := strings.Join(why, "; ")
	for _, c := range codes {
		switch c {
		case runner.WhyLayout:
			return cannotLayout
		case runner.WhySame:
			return cannotSame
		case runner.WhyShare:
			if m := sharePct.FindStringSubmatch(j); m != nil {
				return fmt.Sprintf(cannotShare, m[1])
			}
			return cannotShareAny
		case runner.WhyHudKeep:
			return cannotKeep
		case runner.WhyHudGuard:
			return cannotGuard
		case runner.WhyGameFiles:
			return cannotGameFiles
		case runner.WhyGameDeletes:
			return cannotDeletes
		}
	}
	if j != "" {
		return fmt.Sprintf(hasCannot, j)
	}
	return cannotOther
}

// onlySame says the one reason a build cannot take the update is that
// it is this version already.
func onlySame(codes []string) bool {
	return len(codes) > 0 && !slices.ContainsFunc(codes, func(c string) bool { return c != runner.WhySame })
}

// preselect is the row D2 chooses for the player: this computer's
// install on its own platform, else the one build made here; a choice
// already made (Back, or the developers' --patch-from) stays.
func (w *Wizard) preselect(rows []baseRow) {
	if w.st.PatchFrom != "" {
		return
	}
	switch {
	case len(rows) > 0 && w.native() && rows[0].base == w.installed() && rows[0].usable:
		w.chooseBase(rows[0])
	case !w.native() && len(rows) == 1 && rows[0].usable:
		w.chooseBase(rows[0])
	}
}

func (w *Wizard) installed() *runner.PlanBase {
	if w.basePlan == nil || w.basePlan.Output == nil {
		return nil
	}
	return w.basePlan.Output.Installed
}

// baseIsInstall is whether the update is for this computer's own
// install: only then can it be applied here.
func (w *Wizard) baseIsInstall() bool {
	b := w.installed()
	return b != nil && b.Path != "" && w.st.PatchFrom == b.Path && w.native()
}

func (w *Wizard) chooseBase(r baseRow) {
	w.st.PatchFrom, w.baseFile = r.arg, ""
	w.st.BaseHas = baseHas(r.base.Tweaks)
	w.resetChanges()
}

// dropBases forgets the build list, and the choice when the platform
// changed: another platform's build cannot take this one's update. The
// run counter drops a list still on its way.
func (w *Wizard) dropBases() {
	if w.baseTarget != w.st.Target {
		if w.baseTarget != "" {
			w.st.PatchFrom, w.baseFile, w.st.BaseHas = "", "", nil
			w.resetChanges()
		}
		w.baseTarget = w.st.Target
	}
	w.baseRun++
	w.basePlan, w.baseAsked = nil, false
}

// resetChanges drops what the Changes page knew of the last build picked.
// An answer still on its way is for that build: the run counter drops it,
// or it would set the old build's tweaks as the new one's.
func (w *Wizard) resetChanges() {
	w.changesRun++
	w.st.NeedDisc, w.changesPlan = false, nil
	if !w.hasPack() {
		w.st.Clear = false
	}
}

func (w *Wizard) fillBase() {
	dev := targetDevice[w.st.Target]
	items := []fyne.CanvasObject{para(hasIntro)}
	if len(updateTargets(w.opt.Cfg.Targets)) > 1 {
		items = append(items, container.NewHBox(w.platformSwitch()))
	}
	if n := w.readyNotice(brewAtBase); n != nil {
		items = append(items, n)
	}
	rows := w.baseRows()
	switch {
	case w.checking:
		// The builds come from the CLI getting ready fetches: its
		// download in sight, as on Your game's card.
		what := w.readyWhat
		if what == "" {
			what = readyTools
		}
		items = append(items, container.NewVBox(stateLine(stateLater, fmt.Sprintf(hasWaiting, what)), w.baseBar))
	case w.checksErr != nil:
		// The notice above says why and offers Check again.
	case !w.baseAsked:
		items = append(items, stateLine(stateLater, hasAsking))
	case w.basePlan == nil:
		items = append(items, para(hasNoPlan))
	case len(rows) == 0:
		items = append(items, para(fmt.Sprintf(hasNone, dev)))
	}
	if w.baseAsked {
		w.preselect(rows)
	}
	w.baseCards = nil
	for _, r := range rows {
		icon := theme.FileApplicationIcon()
		if r.base == w.installed() {
			icon = theme.ComputerIcon()
		}
		items = append(items, w.baseCard(icon, r.label, r.detail, r.arg, r.usable, func() { w.chooseBase(r) }))
	}
	where := fmt.Sprintf(manifestWhere[w.st.Target], strings.TrimRight(w.opt.Cfg.Data[w.st.Target], `/\`), w.opt.Cfg.Game.App)
	file := hasFile
	if w.baseFile != "" {
		file = fmt.Sprintf(hasFileChosen, w.baseFile)
	}
	// The file card always opens the dialog: a file picked is turned on,
	// and picked again to change it.
	fc := w.baseCard(theme.FolderOpenIcon(), file, fmt.Sprintf(hasFileWhere, where, dev), w.baseFile, true, nil)
	fc.tapped = w.pickManifest
	items = append(items, fc)
	if w.st.Target == "steamos" && !w.native() {
		items = append(items, hintText(hasStatus))
	}
	if w.baseAsked && len(rows) == 0 && !w.checking {
		// Fresh is the way on: the page's call to act.
		items = append(items, container.NewHBox(freshButton(w)))
	} else {
		fresh := widget.NewButton(freshInstead, w.toFresh)
		fresh.Importance = widget.LowImportance
		items = append(items, container.NewHBox(fresh))
	}
	if w.checksErr != nil || w.doctor != nil && w.fixFirst() != nil {
		items = append(items, w.checkedAccordion())
	}
	w.baseBox.Objects = items
	w.baseBox.Refresh()
	w.refreshNav()
}

// platformSwitch is the Device page's platform: one segment per platform
// the game has, the ones getting ready says this computer cannot build
// disabled. A switch asks the builds again; the choice made on another
// platform goes with the old list.
func (w *Wizard) platformSwitch() fyne.CanvasObject {
	ts := updateTargets(w.opt.Cfg.Targets)
	labels := make([]string, len(ts))
	icons := make([]fyne.Resource, len(ts))
	for i, t := range ts {
		labels[i], icons[i] = platformName[t], platformIcon(t)
	}
	w.platformSeg = newSegmented(ts, labels, icons, func(t string) {
		w.st.Target = t
		if w.checking {
			// The CLI is being fetched in the build folder: getting
			// ready's end asks the builds.
			w.dropBases()
			w.fillBase()
			return
		}
		w.askBases()
	})
	w.platformSeg.setSelected(w.st.Target)
	if w.doctor != nil {
		ok := w.okTargets()
		for _, t := range ts {
			w.platformSeg.setDisabled(t, !slices.Contains(ok, t))
		}
	}
	return w.platformSeg.obj
}

// baseCard is one candidate as a radio card, its update ID, tweaks and
// size (or why it cannot take the update) on the sub-line; choosing one
// turns the others off. An unusable one is disabled.
func (w *Wizard) baseCard(icon fyne.Resource, label, detail, arg string, usable bool, choose func()) *choiceCard {
	var c *choiceCard
	c = newChoiceCard(theme.NewPrimaryThemedResource(icon), label, detail, false, func() {
		choose()
		for _, o := range w.baseCards {
			o.setOn(o == c)
		}
		w.refreshNav()
	})
	c.setOn(arg != "" && arg == w.st.PatchFrom)
	if !usable {
		c.Disable()
	}
	w.baseCards = append(w.baseCards, c)
	return c
}

func (w *Wizard) chooseFile(p string) {
	w.st.PatchFrom, w.baseFile = p, p
	// The file's tweaks come with the Changes page's plan.
	w.st.BaseHas = nil
	w.resetChanges()
}

// pickManifest is the system's file dialog for the device's
// manifest.json, Fyne's when there is none.
func (w *Wizard) pickManifest() {
	set := func(p string) {
		if p != "" {
			w.chooseFile(p)
			w.fillBase()
		}
	}
	if !w.opt.NoDialog {
		p, err := zenity.SelectFile(zenity.Title(pickManifest),
			zenity.FileFilters{{Name: pickManifest, Patterns: []string{"*.json"}, CaseFold: true}})
		if err == nil || errors.Is(err, zenity.ErrCanceled) {
			set(p)
			return
		}
		w.Logf("file dialog: %v; using Fyne's", err)
	}
	dialog.ShowFileOpen(func(r fyne.URIReadCloser, err error) {
		if r != nil {
			set(r.URI().Path())
			r.Close()
		}
	}, w.win)
}

// --- the changes (D9)

func (w *Wizard) changesPage() *page {
	w.changesBox = container.NewVBox()
	return &page{title: titleChanges, obj: container.NewVScroll(w.changesBox), enter: w.askChanges,
		ready: func() bool { return w.changesAsked }}
}

// askChanges asks the plan of this update without the disc: whether it
// needs the game files again (D6), the build's tweaks when it is a
// file, and this computer's config.toml lines (D8). A failed ask asks
// for the disc, which is never wrong.
func (w *Wizard) askChanges() {
	w.changesRun++
	run := w.changesRun
	w.changesAsked = false
	w.st.NeedDisc = false
	w.fillChanges()
	if w.env == nil {
		w.changesAsked, w.st.NeedDisc = true, true
		w.fillChanges()
		return
	}
	r := w.env.Runner
	args := w.st.PlanArgs("", w.out)
	w.async(func() {
		p, err := w.planAsk(r, args)
		fyne.Do(func() {
			if run != w.changesRun {
				return
			}
			if err != nil {
				w.Logf("changes: %v", err)
				p = nil
			}
			w.changesPlan, w.changesAsked = p, true
			w.st.NeedDisc = p == nil || p.Import.Needed
			if b := w.planBase(p); b != nil && w.st.BaseHas == nil {
				// A file's tweaks: known now; the flags follow them.
				w.st.BaseHas = baseHas(b.Tweaks)
				w.askChanges()
				return
			}
			w.fillChanges()
		})
	})
}

// planBase is the build the update is for, as a plan read it.
func (w *Wizard) planBase(p *runner.Plan) *runner.PlanBase {
	if p == nil || p.Output == nil {
		return nil
	}
	return p.Output.Base
}

// changesBase is the build the update is for: the Changes plan's, else
// the Base page's row.
func (w *Wizard) changesBase() *runner.PlanBase {
	if b := w.planBase(w.changesPlan); b != nil {
		return b
	}
	for _, r := range w.baseRows() {
		if r.arg == w.st.PatchFrom {
			return r.base
		}
	}
	return nil
}

func (w *Wizard) fillChanges() {
	b := w.changesBase()
	items := []fyne.CanvasObject{para(changesIntro)}
	if b != nil {
		// The device's build as the board's pills: its version, its tweak.
		now, kind := hasNoTweaks, pillQuiet
		if key, h := basePack(b.Tweaks); h != nil {
			now, kind = fmt.Sprintf("%s %d×", tweakTexts[key].name, h.Scale), pillNeutral
		}
		// A wrapping label in a row has no width of its own: this one
		// keeps its line.
		lead := smallText(changesNow, "")
		lead.Wrapping = fyne.TextWrapOff
		pills := container.NewHBox(container.NewCenter(lead),
			container.NewCenter(badge(pillQuiet, verText(b.Version))), container.NewCenter(badge(kind, now)))
		items = append(items, pills)
	}
	var tweaks []fyne.CanvasObject
	for _, o := range w.opt.Cfg.Options {
		t, ok := model.Tweaks[o.Flag]
		tt, words := tweakTexts[t.Plan]
		if !ok || !words {
			continue
		}
		hint := hintText("")
		show := func() {
			switch {
			case w.st.Replaced(o.Key):
				hint.SetText(texReplaced)
			case w.st.Value(o.Key) != model.Off && w.st.Value(o.Key) != "false" && !w.st.Clear:
				hint.SetText(tt.made)
			case w.st.BaseHas[t.Plan]:
				hint.SetText(tt.keeps)
			default:
				hint.SetText(tt.none)
			}
		}
		set := func(v string) {
			if err := w.st.Set(o.Key, v); err != nil {
				w.Logf("option %s: %v", o.Key, err)
			}
			w.fillChanges() // another pack's line may change with it
			w.askChanges()
		}
		var ctl fyne.Disableable
		if o.Kind == "choice" {
			// A preset is a value of its own: Off, or one of the game's.
			// The list shows the values as the Options page words them.
			shown := make([]string, len(o.Values))
			for i, v := range o.Values {
				shown[i] = optionText(o, v)
			}
			sel := widget.NewSelect(shown, nil)
			v := w.st.Value(o.Key)
			if w.st.Clear {
				v = model.Off
			}
			sel.SetSelected(optionText(o, v))
			sel.OnChanged = func(s string) {
				if i := slices.Index(shown, s); i >= 0 && o.Values[i] != w.st.Value(o.Key) {
					set(o.Values[i])
				}
			}
			ctl = sel
			tweaks = append(tweaks, widget.NewLabel(o.Label), sel)
		} else {
			c := widget.NewCheck(o.Label, nil)
			c.SetChecked(w.st.Value(o.Key) == "true" && !w.st.Clear)
			c.OnChanged = func(on bool) { set(fmt.Sprint(on)) }
			ctl = c
			tweaks = append(tweaks, c)
		}
		if w.st.Clear {
			ctl.Disable()
		}
		show()
		tweaks = append(tweaks, under(hint))
	}
	if key, _ := w.baseKind(); key != "" {
		// Clear as the board's quiet button: a toggle, its words saying
		// what the next tap does.
		label := changesClear
		if w.st.Clear {
			label = changesUnclear
		}
		clear := widget.NewButton(label, func() { w.setClear(!w.st.Clear) })
		clear.Importance = widget.LowImportance
		row := container.NewBorder(nil, nil, nil, clear, container.NewVBox(layout.NewSpacer(), para(changesShipped), layout.NewSpacer()))
		if len(tweaks) > 0 {
			tweaks = append(tweaks, widget.NewSeparator())
		}
		tweaks = append(tweaks, row)
		if w.st.Clear {
			tweaks = append(tweaks, hintText(tweakTexts[key].clear))
		}
	}
	if len(tweaks) > 0 {
		items = append(items, card(tweaks...))
	}
	switch {
	case !w.changesAsked:
		items = append(items, stateLine(stateLater, changesAsking))
	case w.st.NeedDisc:
		items = append(items, stateLine(stateWarn, changesDisc))
	default:
		items = append(items, stateLine(stateOK, changesNoDisc))
	}
	if p := ConfigPath(w.opt.Cfg, w.hereTarget()); p != "" && w.opt.Cfg.ReadsConfig() {
		items = append(items, stateLine(stateLater, fmt.Sprintf(changesConfig, p)))
		if note := w.overrideNote(w.changesPlan); note != "" {
			items = append(items, stateLine(stateWarn, note))
		}
	}
	w.changesBox.Objects = items
	w.changesBox.Refresh()
	w.refreshNav()
}

// setClear is Clear previous tweaks on or off. On, it stands alone: a new
// tweak would replace the old one anyway, so the tweaks go off with it.
func (w *Wizard) setClear(on bool) {
	w.st.Clear = on
	for _, o := range w.opt.Cfg.Options {
		if _, ok := model.Tweaks[o.Flag]; ok && on {
			off := "false"
			if o.Kind == "choice" {
				off = model.Off
			}
			w.st.Set(o.Key, off)
		}
	}
	w.fillChanges()
	w.askChanges()
}

// overrideNote is D8's line: on this computer, the config.toml line the
// plan found; for another device, the static note when the build ships a
// pack; "" otherwise.
func (w *Wizard) overrideNote(p *runner.Plan) string {
	if w.native() {
		if p == nil {
			return ""
		}
		for _, o := range p.ConfigOverrides {
			return fmt.Sprintf(changesOverride, ConfigPath(w.opt.Cfg, w.hereTarget()), o.Key, o.Value)
		}
		return ""
	}
	for _, f := range w.st.Flags() {
		switch f {
		case "--hud-pack", "--keep-hud-pack", texFlag, "--keep-texture-pack":
			return changesStatic
		}
	}
	return ""
}

// baseKind is the plan key of the pack the base carries, "" for none.
func (w *Wizard) baseKind() (string, bool) {
	for _, k := range []string{"texture_pack", "hud_pack"} {
		if w.st.BaseHas[k] {
			return k, true
		}
	}
	return "", false
}

// --- the Summary's update lines

// updateDevice is Review's Device row on Update: the platform and the
// build the update is for, or the file picked from the device.
func (w *Wizard) updateDevice() string {
	name := platformName[w.st.Target]
	if b := w.changesBase(); b != nil {
		return fmt.Sprintf(summaryUpdates, name, verText(b.Version), b.ID)
	}
	if w.baseFile != "" {
		return fmt.Sprintf(summaryUpdFile, name, w.baseFile)
	}
	return name
}

// updateChanges is Review's Changes row: what the update keeps and
// changes of the device's tweaks.
func (w *Wizard) updateChanges() string {
	keeps, changes := w.tweakChanges()
	var lines []string
	if keeps != "" {
		lines = append(lines, fmt.Sprintf(summaryKeeps, keeps))
	}
	if changes != "" {
		lines = append(lines, fmt.Sprintf(summaryChanges, changes))
	}
	if len(lines) == 0 {
		return summaryNothing
	}
	return strings.Join(lines, "\n")
}

// updateLines are the plan's lines under Review's rows on Update: its
// size, the game files it removes, and when the plan says no update can
// be made, the reason and the way to Fresh (D7).
func (w *Wizard) updateLines(p *runner.Plan) []fyne.CanvasObject {
	var items []fyne.CanvasObject
	if p != nil && p.Output != nil {
		o := p.Output
		switch o.Kind {
		case "patch":
			// Only a patch removes anything: a full installer replaces the
			// build, and "none" makes nothing.
			if n := removedGameFiles(o.Base, w.changesBase()); n > 0 {
				items = append(items, para(removesText(n)))
			}
			if o.PatchSize > 0 {
				items = append(items, para(fmt.Sprintf(summaryUpdSize, sizeText(o.PatchSize))))
			}
		case "none":
			items = append(items, blockedLine(cannotText(o.WhyCodes, []string{o.Why})), container.NewHBox(freshButton(w)))
		}
	}
	return items
}

func removesText(n int) string {
	if n == 1 {
		return summaryRemove1
	}
	return fmt.Sprintf(summaryRemoves, n)
}

// removedGameFiles is how many game files the update removes from the
// build it is for: the Summary plan's base, else the one picked.
func removedGameFiles(bases ...*runner.PlanBase) int {
	for _, b := range bases {
		if b != nil && b.GameFiles != nil {
			return b.GameFiles.Deleted
		}
	}
	return 0
}

// tweakChanges are what the update keeps and changes of the device's
// tweaks, in the player's words.
func (w *Wizard) tweakChanges() (keeps, changes string) {
	for _, f := range w.st.Flags() {
		for flag, t := range model.Tweaks {
			tt := tweakTexts[t.Plan]
			switch f {
			case t.Keep:
				keeps = tt.name
			case flag:
				changes = tt.renew
			case t.Clear:
				changes = tt.removes
			}
		}
	}
	return keeps, changes
}

// cannotUpdate says the last Summary plan refused this update. Short
// disk space is not a refusal of the update: the page says so, and the
// build's own refusal offers Retry once space is free.
func (w *Wizard) cannotUpdate() bool {
	return w.st.Update() && w.plan != nil && w.plan.Output != nil && w.plan.Output.Kind == "none" &&
		!diskShort(w.plan)
}

// diskShort says the plan found too little free space (D9).
func diskShort(p *runner.Plan) bool {
	return p != nil && p.Output != nil && slices.Contains(p.Output.WhyCodes, runner.WhyDisk)
}

var refusedLine = regexp.MustCompile(`: refused: ([a-z_]+)$`)

// refusedUpdate says a failed run's lines are package's refusal of the
// update (D7): its "refused: CODE" line, whatever the message says. The
// plan's estimate was wrong, and Fresh is the way on.
func refusedUpdate(tail []string) bool {
	c := refusedCode(tail)
	return c != "" && c != runner.WhyDisk
}

// refusedCode is the code of a failed run's "refused: CODE" line, or "".
func refusedCode(tail []string) string {
	for _, l := range tail {
		if m := refusedLine.FindStringSubmatch(strings.TrimRight(l, "\r")); m != nil {
			return m[1]
		}
	}
	return ""
}

// native says this computer's own platform is among those built.
func (w *Wizard) native() bool { return slices.Contains(w.st.Builds(), hostinfo.NativeTarget()) }

// hereTarget is the platform the "this computer" notes are about: this
// computer's own when it is built, else the first one built.
func (w *Wizard) hereTarget() string {
	if w.native() {
		return hostinfo.NativeTarget()
	}
	return w.st.Target
}

// updateTargets are the platforms an Update can be for: Android is always
// the whole app (adb install -r keeps the phone's files), so it has none.
func updateTargets(ts []string) []string {
	return slices.DeleteFunc(slices.Clone(ts), func(t string) bool { return t == model.Android })
}
