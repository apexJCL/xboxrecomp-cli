package screens

import (
	"context"
	"fmt"
	"math"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync"
	"time"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"

	"wizard/internal/gamecfg"
	"wizard/internal/model"
	"wizard/internal/runner"
)

// The texture choice on the Options page (D11): the estimate under it,
// from `package --plan --json`'s textures figures, and Configure…, which
// hands the owner to the CLI's texture page (`enhance preview`) in the
// browser. The wizard runs no upscaler and reads no texture itself: the
// page writes config/enhance-textures.toml in the clone, and package reads
// it when it makes the pack.

// texFlag is the package flag of the texture choice.
const texFlag = "--texture-preset"

// texConfig is the texture page's config file, in the clone.
const texConfig = "config/enhance-textures.toml"

// previewURL is the line `enhance preview` prints once it listens: the
// address with the session's token, which only goes to the browser.
var previewURL = regexp.MustCompile(`^preview: (http://127\.0\.0\.1:\d+/\?t=\S+)$`)

// texLines are the controls under the texture choice.
type texLines struct {
	opt    gamecfg.Option
	est    *quietText // the estimate
	need   *quietText // what Configure waits for
	btn    *widget.Button
	status *quietText // the page starting, open or failed
	saved  *quietText
	box    fyne.CanvasObject
}

// previewProc is the texture page's process: a runner.Proc, or the
// tests' stand-in.
type previewProc interface {
	Wait() error
	Cancel() error
	Kill() error
}

// preview is one run of the texture page. url is set on the UI thread
// once the page prints it; stop is closed when the run ends or is
// stopped, which ends its watchers.
type preview struct {
	proc previewProc
	url  string
	conf string
	stop chan struct{}
	once sync.Once
}

func (p *preview) end() { p.once.Do(func() { close(p.stop) }) }

// texControls builds the lines under the texture choice o.
func (w *Wizard) texControls(o gamecfg.Option) *texLines {
	t := &texLines{opt: o}
	t.est = hintText("")
	t.need = hintText("")
	t.status = hintText("")
	t.saved = hintText("")
	t.saved.SetColor(theme.ColorNameSuccess)
	t.saved.Hide()
	t.btn = widget.NewButton(texConfigure, w.configureTextures)
	t.box = container.NewVBox(t.est, container.NewHBox(t.btn), t.need, t.status, t.saved, hintText(texNote))
	return t
}

// fillTextures sets the texture lines on entering the page: what
// Configure needs, the saved file, and a new estimate.
func (w *Wizard) fillTextures() {
	t := w.tex
	if t == nil {
		return
	}
	switch {
	case w.env == nil:
		t.btn.Disable()
		t.need.SetText(texNeedChecks)
		t.need.Show()
	case w.st.Dump == "":
		t.btn.Disable()
		t.need.SetText(texNeedDump)
		t.need.Show()
	default:
		t.btn.Enable()
		t.need.Hide()
	}
	if c := w.texConfigPath(); c != "" {
		if _, err := os.Stat(c); err == nil {
			t.saved.SetText(fmt.Sprintf(texSaved, texConfig))
			t.saved.Show()
		}
	}
	w.askTextures()
}

// texConfigPath is the texture config in the clone, "" before the checks.
func (w *Wizard) texConfigPath() string {
	if w.env == nil || w.env.Runner.Game == "" {
		return ""
	}
	return filepath.Join(w.env.Runner.Game, filepath.FromSlash(texConfig))
}

// askTextures asks the CLI for the presets' figures, off the UI thread; an
// answer a newer ask overtook is dropped.
func (w *Wizard) askTextures() {
	w.texRun++
	run := w.texRun
	if w.env == nil {
		w.tex.est.SetText(texNoEstimate)
		return
	}
	w.tex.est.SetText(texAsking)
	r := w.env.Runner
	args := w.st.PlanArgs("", w.out)
	w.async(func() {
		p, err := w.planAsk(r, args)
		fyne.Do(func() {
			if run != w.texRun {
				return
			}
			var t *runner.PlanTextures
			if err != nil {
				w.Logf("texture estimate: %v", err)
			} else if p != nil {
				t = p.Textures
			}
			w.tex.est.SetText(texEstimate(w.tex.opt, t))
		})
	})
}

// texEstimate is the estimate under the choice: minutes and MB for each
// value the plan has figures for, and what they rest on.
func texEstimate(o gamecfg.Option, t *runner.PlanTextures) string {
	if t == nil || t.Basis == "none" {
		return texNotMeasured
	}
	var lines, unmeasured []string
	for _, v := range o.Values {
		f, ok := t.Presets[v]
		if v == model.Off || !ok {
			continue
		}
		name := optionText(o, v)
		size := sizeText(int64(math.Round(f.MB * 1e6)))
		if f.EstimateS == nil {
			lines = append(lines, fmt.Sprintf(texValueNoTime, name, size))
		} else {
			lines = append(lines, fmt.Sprintf(texValue, name, minutesText(*f.EstimateS), size))
		}
		for _, u := range f.Unmeasured {
			if !slices.Contains(unmeasured, u) {
				unmeasured = append(unmeasured, u)
			}
		}
	}
	if len(lines) == 0 {
		return texNotMeasured
	}
	if t.Basis == "archives" {
		lines = append(lines, texArchives)
	}
	if len(unmeasured) > 0 {
		lines = append(lines, fmt.Sprintf(texUnmeasured, strings.Join(unmeasured, ", ")))
	}
	return strings.Join(lines, "\n")
}

func minutesText(s float64) string {
	if s < 60 {
		return texUnderMinute
	}
	return fmt.Sprintf(texMinutes, int(math.Round(s/60)))
}

// texSummaryText names the chosen preset and the config the pack is made
// with, for the Summary and Build pages; "" when no preset is chosen.
func (w *Wizard) texSummaryText(p *runner.Plan) string {
	if w.tex == nil || w.st.Making() != texFlag {
		return ""
	}
	o := w.tex.opt
	v := optionText(o, w.st.Value(o.Key))
	if p != nil && p.Textures != nil && p.Textures.Config != nil {
		c := p.Textures.Config
		return fmt.Sprintf(texSummary, v, c.Path, c.Sha256)
	}
	return fmt.Sprintf(texSummaryStd, v)
}

// texStageNote is the textures stage's estimate in the build's checklist,
// from the Summary's plan; "" when the plan has none.
func texStageNote(p *runner.Plan) string {
	if p == nil {
		return ""
	}
	for _, s := range p.Stages {
		if s.Stage == "textures" && s.EstimateS != nil && *s.EstimateS > 0 {
			return "~" + minutesText(*s.EstimateS)
		}
	}
	return ""
}

// showReplaced shows the note under a pack option that a texture preset
// takes the place of: a bundle carries one pack.
func (w *Wizard) showReplaced() {
	for key, h := range w.texReplaced {
		if w.st.Replaced(key) {
			h.Show()
		} else {
			h.Hide()
		}
	}
}

// --- Configure…

// configureTextures starts the texture page, or opens it again when it
// runs already.
func (w *Wizard) configureTextures() {
	if p := w.preview; p != nil {
		if p.url != "" {
			w.openLink(p.url)
		}
		return
	}
	if w.env == nil {
		return
	}
	r := w.env.Runner
	p := &preview{conf: w.texConfigPath(), stop: make(chan struct{})}
	w.preview = p
	w.tex.status.SetText(texStarting)
	proc, err := w.previewStart(r, func(line string) {
		m := previewURL.FindStringSubmatch(line)
		if m == nil {
			w.Logf("texture page: %s", line)
			return
		}
		// The token stays out of the log: the address goes to the browser.
		w.Logf("texture page: listening")
		fyne.Do(func() {
			if w.preview == p && p.url == "" {
				p.url = m[1]
				w.tex.status.SetText(texOpened)
				w.openLink(p.url)
			}
		})
	})
	if err != nil {
		w.Logf("texture page: %v", err)
		w.preview = nil
		w.tex.status.SetText(texFailed)
		return
	}
	p.proc = proc
	go func() {
		err := proc.Wait()
		p.end()
		fyne.Do(func() {
			if w.preview != p {
				return // stopped by the wizard
			}
			w.preview = nil
			w.Logf("texture page: ended (%v)", err)
			if p.url == "" {
				w.tex.status.SetText(texFailed)
			} else {
				w.tex.status.SetText("")
			}
		})
	}()
	// The baseline is taken before the watcher starts: taken inside it, a
	// save that lands first would become the baseline and go unseen.
	var last time.Time
	if fi, err := os.Stat(p.conf); err == nil {
		last = fi.ModTime()
	}
	go w.watchSaved(p, last)
}

// watchSaved says "Saved" when the page writes the config after last, or
// writes it again, until the run ends; a save also asks for the estimate
// again, since the config changes the custom figures.
func (w *Wizard) watchSaved(p *preview, last time.Time) {
	t := time.NewTicker(w.previewPoll)
	defer t.Stop()
	for {
		select {
		case <-p.stop:
			return
		case <-t.C:
		}
		fi, err := os.Stat(p.conf)
		if err != nil || !fi.ModTime().After(last) {
			continue
		}
		last = fi.ModTime()
		fyne.Do(func() {
			if w.tex == nil {
				return
			}
			w.tex.saved.SetText(fmt.Sprintf(texSaved, texConfig))
			w.tex.saved.Show()
			if w.cur == pOptions {
				w.askTextures()
			}
		})
	}
}

// stopPreview stops the texture page: /quit first, which lets it close
// its files, then an interrupt if it is still there after the grace, and
// a kill after another (an upscaler deep in a C call can sit on SIGINT).
// The returned channel is closed once it is gone (nil when none ran).
func (w *Wizard) stopPreview() <-chan struct{} {
	p := w.preview
	if p == nil {
		return nil
	}
	w.preview = nil
	p.end()
	if w.tex != nil {
		w.tex.status.SetText("")
	}
	u, quit, grace := p.url, w.previewQuit, w.previewGrace
	gone := make(chan struct{})
	go func() {
		defer close(gone)
		if u != "" {
			if err := quit(u); err != nil {
				w.Logf("texture page: quit: %v", err)
			}
		}
		ended := make(chan struct{})
		go func() { p.proc.Wait(); close(ended) }()
		for _, stop := range []func() error{p.proc.Cancel, p.proc.Kill} {
			select {
			case <-ended:
				return
			case <-time.After(grace):
			}
			if err := stop(); err != nil {
				w.Logf("texture page: stop: %v", err)
			}
		}
		select {
		case <-ended:
		case <-time.After(grace):
			w.Logf("texture page: still running after the kill")
		}
	}()
	return gone
}

// startPreview is `enhance preview --no-browser` through the bootstrap,
// in the clone; it runs until stopPreview, or until the wizard ends in any
// way, through the stdin the wizard holds.
func startPreview(r runner.Runner, lines func(string)) (previewProc, error) {
	return r.StartHeld(context.Background(), nil, lines, "enhance", "preview", "--no-browser", "--exit-on-stdin-eof")
}

// quitPreview asks the page to stop, as its own Quit button does: a JSON
// POST to /quit with the session's token.
func quitPreview(u string) error {
	pu, err := url.Parse(u)
	if err != nil {
		return err
	}
	tok := pu.Query().Get("t")
	q := url.URL{Scheme: pu.Scheme, Host: pu.Host, Path: "/quit"}
	req, err := http.NewRequest(http.MethodPost, q.String(), strings.NewReader("{}"))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Xbr-Token", tok)
	resp, err := (&http.Client{Timeout: 2 * time.Second}).Do(req)
	if err != nil {
		return err
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("quit: %s", resp.Status)
	}
	return nil
}
