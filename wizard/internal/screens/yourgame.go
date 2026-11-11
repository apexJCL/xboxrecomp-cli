package screens

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/dialog"
	"fyne.io/fyne/v2/layout"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"
	"github.com/ncruces/zenity"

	"wizard/internal/hostinfo"
	"wizard/internal/runner"
)

// Your game checks itself (D6): a path picked, dropped or typed (Enter)
// is checked at once by the wizard's own checks, then by the CLI's
// verdict on its code once the tools are ready. Until they are, the card
// under the path shows their download. Next waits for the verdict; a
// refused path keeps it off.

// archiveExts are the archives a player may pick instead of what is in
// them: the CLI reads a disc image or a folder only.
var archiveExts = []string{".7z", ".zip", ".rar", ".tar", ".gz"}

func (w *Wizard) dumpPage() *page {
	w.dumpEntry = newPathEntry(w.blurDump)
	w.dumpEntry.SetPlaceHolder(dumpPlaceholder)
	w.dumpEntry.OnChanged = func(string) { w.resetDump() }
	w.dumpEntry.OnSubmitted = func(string) { w.checkDumpNow() }
	w.dumpNote = para("")
	w.dumpNote.Hide()
	var buttons []fyne.CanvasObject
	if !w.opt.NoDialog {
		buttons = []fyne.CanvasObject{
			widget.NewButtonWithIcon(chooseImage, theme.FileIcon(), func() { w.pickDump(false) }),
			widget.NewButtonWithIcon(chooseFolder, theme.FolderOpenIcon(), func() { w.pickDump(true) })}
	}
	w.dumpZone = newDropZone(dropTitle, dropSub, buttons, w.setDumpPath)
	w.dumpBar = newThinBar(0)
	w.dumpCard = container.NewVBox()
	// One line, not wrapped: a wrapped label beside the entry would lay out
	// at no width.
	typedLabel := newQuiet(sizeSmall, fyne.TextAlignLeading, fyne.TextStyle{})
	typedLabel.SetText(dumpTyped)
	typed := container.NewBorder(nil, nil, container.NewCenter(typedLabel), nil, w.dumpEntry)
	obj := container.NewVBox(para(dumpIntro(w.opt.Cfg.Game.Name)), w.dumpZone, typed, w.dumpCard)
	w.fillDumpCard()
	return &page{title: titleDump, obj: container.NewVScroll(obj), enter: w.fillDumpCard,
		ready: w.dumpReady}
}

// xbeAnswered says the player already answered the dump's warning for
// this path. Both sides are the cleaned path (st.Dump): the typed one
// can differ by a trailing slash, a relative part or a drop's slashes.
func (w *Wizard) xbeAnswered() bool { return w.xbeAsked != "" && w.xbeAsked == w.st.Dump }

// pathEntry is the typed path's entry: it also says when it loses the
// focus, since a player who types a path and moves on without Enter
// expects it checked too (D6).
type pathEntry struct {
	widget.Entry
	onBlur func()
}

func newPathEntry(onBlur func()) *pathEntry {
	e := &pathEntry{onBlur: onBlur}
	e.ExtendBaseWidget(e)
	return e
}

func (e *pathEntry) FocusLost() {
	e.Entry.FocusLost()
	if e.onBlur != nil {
		e.onBlur()
	}
}

// blurDump checks a typed path when the entry loses the focus: only a
// path not checked yet, so leaving an unchanged or empty entry does
// nothing.
func (w *Wizard) blurDump() {
	if p := strings.TrimSpace(w.dumpEntry.Text); p != "" && p != w.dumpPath {
		w.checkDumpNow()
	}
}

// dumpReady is Next's state on Your game: a path, not refused, and the
// verdict in, or none to wait for (getting ready stopped, or the path
// typed and not checked yet: Next checks it).
func (w *Wizard) dumpReady() bool {
	p := strings.TrimSpace(w.dumpEntry.Text)
	switch {
	case p == "", w.dumpErr != nil:
		return false
	case w.dumpPath != p:
		return true
	case w.checksErr != nil:
		return true
	}
	return w.dumpAsked
}

// setDumpPath is a picked or dropped path: shown, then checked.
func (w *Wizard) setDumpPath(p string) {
	w.dumpEntry.SetText(p)
	w.checkDumpNow()
}

// resetDump forgets the last path's checks: the entry changed.
func (w *Wizard) resetDump() {
	if strings.TrimSpace(w.dumpEntry.Text) == w.dumpPath && w.dumpPath != "" {
		return
	}
	w.dumpRun++
	w.dumpPath, w.dumpErr, w.dumpPlan, w.dumpAsked = "", nil, nil, false
	w.dumpNote.SetText("")
	w.dumpNote.Hide()
	w.fillDumpCard()
	w.refreshNav()
}

// checkDumpNow runs the wizard's checks on the path, then asks the CLI
// once the tools are ready.
func (w *Wizard) checkDumpNow() {
	p := strings.TrimSpace(w.dumpEntry.Text)
	w.dumpRun++
	w.dumpPath, w.dumpPlan, w.dumpAsked = p, nil, false
	w.dumpErr = nil
	if p != "" {
		w.dumpErr = w.checkDump()
	}
	if w.dumpErr != nil {
		w.dumpNote.SetText(w.dumpErr.Error())
	} else {
		w.dumpNote.SetText("")
	}
	if w.dumpErr == nil && p != "" {
		w.askDumpPlan()
	}
	w.fillDumpCard()
	w.refreshNav()
}

// askDumpPlan is the CLI's verdict on the path (`package --plan`), for
// the first platform built: the verdict is the game's, whatever the
// platform. Before the tools are ready it waits; dumpToolsReady asks.
func (w *Wizard) askDumpPlan() {
	if w.env == nil || w.checking {
		return
	}
	run := w.dumpRun
	r := w.env.Runner
	seed, body := w.seedArg(), w.st.Seed()
	args := w.st.For(w.st.Builds()[0]).PlanArgs(seed, w.out)
	w.async(func() {
		var p *runner.Plan
		var err error
		if seed != "" {
			err = os.WriteFile(seed, []byte(body), 0o644)
		}
		if err == nil {
			p, err = w.planAsk(r, args)
		}
		fyne.Do(func() {
			if run != w.dumpRun {
				return
			}
			if err != nil {
				w.Logf("your game: %v", err)
				p = nil
			}
			w.dumpPlan, w.dumpAsked = p, true
			w.fillDumpCard()
			w.refreshNav()
		})
	})
}

// dumpToolsReady is getting ready's end: a path waiting for its verdict
// asks for it now.
func (w *Wizard) dumpToolsReady() {
	if w.dumpPath != "" && w.dumpErr == nil && !w.dumpAsked {
		w.askDumpPlan()
	}
	w.fillDumpCard()
}

// showReadyWhat is what getting ready is doing, in the player's words,
// on Your game's card.
func (w *Wizard) showReadyWhat(what string) {
	if what != "" && what != w.readyWhat {
		w.readyWhat = what
		switch w.cur {
		case pDump:
			w.fillDumpCard()
		case pBase:
			w.fillBase()
		}
	}
}

// readyWhat is a getting-ready log line's subject in the player's words;
// "" for a line that does not move on to another one.
func readyWhat(line string) string {
	key, _, ok := strings.Cut(line, ":")
	if !ok || strings.HasPrefix(line, " ") {
		return ""
	}
	switch key {
	case "uv", "git", "fetch":
		return readyTools
	case "game":
		return readySource
	case "doctor":
		return readyComputer
	}
	return ""
}

// fillDumpCard draws the checked card for where the path's checks are.
func (w *Wizard) fillDumpCard() {
	if w.dumpCard == nil {
		return
	}
	var lines []fyne.CanvasObject
	ok := func(text string) fyne.CanvasObject { return stateLine(stateOK, text) }
	switch {
	case w.dumpPath == "":
		w.dumpCard.Objects = nil
		w.dumpCard.Refresh()
		return
	case w.dumpErr != nil:
		lines = append(lines, stateLine(stateFail, w.dumpErr.Error()))
	default:
		lines = append(lines, ok(w.dumpKind()), ok(dumpSpaceOK))
		switch {
		case w.dumpAsked:
			lines = append(lines, w.verdictLines()...)
		case w.checksErr != nil:
			lines = append(lines, stateLine(stateLater, dumpNoTools))
		case w.env == nil || w.checking:
			what := w.readyWhat
			if what == "" {
				what = readyTools
			}
			lines = append(lines, container.NewVBox(stateLine(stateLater, fmt.Sprintf(dumpWaiting, what)), w.dumpBar))
		default:
			a := widget.NewActivity()
			a.Start()
			lines = append(lines, container.NewBorder(nil, nil,
				container.NewGridWrap(fyne.NewSquareSize(theme.IconInlineSize()), a), nil, para(dumpAsking)))
		}
	}
	head := heading(titleChecked, sizeCardTitle)
	w.dumpCard.Objects = []fyne.CanvasObject{card(append([]fyne.CanvasObject{head}, lines...)...)}
	w.dumpCard.Refresh()
}

// dumpKind is what the path is: an image, or a folder.
func (w *Wizard) dumpKind() string {
	if st, err := os.Stat(w.dumpPath); err == nil && st.IsDir() {
		return dumpKindFolder
	}
	return dumpKindImage
}

// verdictLines are the CLI's verdict in the player's words: the game's
// own code, or what is not (another release, unknown or truncated files,
// modded data or code).
func (w *Wizard) verdictLines() []fyne.CanvasObject {
	p := w.dumpPlan
	// An older CLI's plan carries no verdict: nothing to claim.
	if p == nil || p.Xbe == nil {
		return []fyne.CanvasObject{stateLine(stateLater, dumpNoVerdict)}
	}
	switch p.XbeRisk() {
	case runner.XbeFine:
		name := w.opt.Cfg.Game.Name
		if p.Xbe.Release != "" {
			name = fmt.Sprintf(dumpRelease, name, p.Xbe.Release)
		}
		lines := []fyne.CanvasObject{stateLine(stateOK, fmt.Sprintf(dumpFine, name))}
		if s := xbeSummary(p); s != "" {
			// Modded data: a note, not a question.
			return append(lines, stateLine(stateLater, s))
		}
		return append(lines, stateLine(stateOK, dumpOwnCode))
	}
	title, text := xbeQuestion(p)
	return []fyne.CanvasObject{stateLine(stateWarn, title), para(text)}
}

// stateLine is one line of a card: the state's icon and its words.
func stateLine(s rowState, text string) fyne.CanvasObject {
	l := para(text)
	return container.NewBorder(nil, nil, container.NewVBox(layout.NewSpacer(), widget.NewIcon(stateIcon(s)), layout.NewSpacer()), nil, l)
}

// dumpNext is Next on Your game: a path typed and not checked is checked
// first; a verdict that warns asks once for that path (D6), and Review
// does not ask again.
func (w *Wizard) dumpNext() bool {
	if p := strings.TrimSpace(w.dumpEntry.Text); p != w.dumpPath || w.dumpPath == "" {
		w.checkDumpNow()
		if w.dumpErr != nil || !w.dumpReady() {
			return false
		}
	}
	if w.dumpErr != nil {
		return false
	}
	if p := w.dumpPlan; p != nil && p.XbeRisk() != runner.XbeFine && !w.xbeAnswered() {
		d, _ := w.xbeDialog(p, func() {
			w.xbeAsked = w.st.Dump
			w.move(1)
		})
		d.Show()
		return false
	}
	return true
}

func (w *Wizard) pickDump(folder bool) {
	opts := []zenity.Option{zenity.Title(dumpDialogTitle(w.opt.Cfg.Game.Name))}
	if folder {
		opts = append(opts, zenity.Directory())
	} else {
		opts = append(opts, zenity.FileFilters{{Name: disksTitle, Patterns: []string{"*.iso", "*.xiso"}, CaseFold: true}})
	}
	p, err := zenity.SelectFile(opts...)
	if err == nil {
		w.setDumpPath(p)
		return
	}
	if errors.Is(err, zenity.ErrCanceled) {
		return
	}
	w.Logf("file dialog: %v; using Fyne's", err)
	if folder {
		dialog.ShowFolderOpen(func(u fyne.ListableURI, err error) {
			if u != nil {
				w.setDumpPath(u.Path())
			}
		}, w.win)
		return
	}
	dialog.ShowFileOpen(func(r fyne.URIReadCloser, err error) {
		if r != nil {
			w.setDumpPath(r.URI().Path())
			r.Close()
		}
	}, w.win)
}

// playerError is an error whose text is a sentence for the player, shown
// as it is under the path; Go's error-string style does not apply to it.
type playerError string

func (e playerError) Error() string { return string(e) }

// checkDump is the path check before the CLI's own (the title, the
// files), in D6's order.
func (w *Wizard) checkDump() error {
	p := strings.TrimSpace(w.dumpEntry.Text)
	st, err := os.Stat(p)
	if err != nil {
		return playerError(fmt.Sprintf(dumpNothing, p))
	}
	if !st.IsDir() {
		low := strings.ToLower(p)
		for _, e := range archiveExts {
			if strings.HasSuffix(low, e) {
				return playerError(fmt.Sprintf(dumpArchive, filepath.Base(p)))
			}
		}
	}
	need := w.needBytes()
	var dumpBytes uint64
	if st.IsDir() {
		if _, err := os.Stat(filepath.Join(p, "default.xbe")); err != nil {
			return playerError(fmt.Sprintf(dumpNoXBE, p))
		}
		dumpBytes = hostinfo.TreeSize(p)
	} else {
		dumpBytes = uint64(st.Size())
		need += dumpBytes
	}
	// The bundle carries the game files again, in the output folder: on
	// the build folder's disk the two needs draw on one free figure.
	bundle := hostinfo.BundleNeed(dumpBytes)
	if w.sameVolume(w.root, w.out) {
		need += bundle
	} else if free, err := w.free(w.out); err == nil && free < bundle {
		return playerError(fmt.Sprintf(dumpNoSpaceOut, float64(free)/1e9, float64(bundle)/1e9))
	}
	if free, err := w.free(w.root); err == nil && free < need {
		return playerError(plainPrepare(&SpaceError{Free: free, Need: need}))
	}
	abs, err := filepath.Abs(p)
	if err == nil {
		p = abs
	}
	if st.IsDir() && hostinfo.Overlaps(w.out, p) {
		return playerError(outClashText[hostinfo.ClashDump])
	}
	w.st.Dump = p
	return nil
}
