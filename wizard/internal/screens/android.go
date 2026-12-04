package screens

import (
	"context"
	"fmt"
	"slices"
	"strings"
	"time"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/layout"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"

	"wizard/internal/model"
	"wizard/internal/runner"
)

// Done's Android card (android-build-anywhere D7, D8): the phone's own
// steps, then "Look for my phone" (android devices --json) and, once one
// is ready, "Install and copy the game" (android install, then android
// push-files). Every line goes to the build's log pane; the card says the
// outcome in plain words. Nothing here uninstalls: an update keeps the
// phone's game files and saves.

// androidCard is the card for the APK at apk.
func (w *Wizard) androidCard(apk string) fyne.CanvasObject {
	steps := []fyne.CanvasObject{heading(androidInstallHead, sizeCardTitle)}
	for i, s := range androidSteps {
		text := widget.NewRichTextFromMarkdown(s)
		text.Wrapping = fyne.TextWrapWord
		steps = append(steps, container.NewBorder(nil, nil,
			container.NewVBox(layout.NewSpacer(), badge(pillNeutral, fmt.Sprint(i+1)), layout.NewSpacer()), nil, text))
	}
	status := para("")
	var install *widget.Button
	serial := ""
	look := widget.NewButtonWithIcon(androidLook, theme.SearchIcon(), nil)
	install = highButton(androidInstall, theme.DownloadIcon(), nil)
	install.Disable()
	busy := func(on bool) {
		if on {
			look.Disable()
			install.Disable()
			return
		}
		look.Enable()
		if serial != "" {
			install.Enable()
		}
	}
	look.OnTapped = func() {
		busy(true)
		status.SetText(androidLooking)
		w.androidJob(func() {
			d, err := w.androidDevices()
			fyne.Do(func() {
				text, ready := androidVerdict(d, err)
				serial = ready
				status.SetText(text)
				busy(false)
			})
		})
	}
	install.OnTapped = func() {
		if serial == "" {
			return
		}
		busy(true)
		status.SetText(androidInstalling)
		s := serial
		w.androidJob(func() {
			err := w.androidInstall(s, apk)
			fyne.Do(func() {
				if err != nil {
					status.SetText(fmt.Sprintf(androidFailed, err))
				} else {
					status.SetText(fmt.Sprintf(androidInstalled, s, w.opt.Cfg.Game.Name))
				}
				busy(false)
			})
		})
	}
	steps = append(steps, container.NewHBox(look, install), status, hintText(androidKeep))
	return card(steps...)
}

// androidVerdict is what the card says about the devices adb sees, and
// the serial to install on ("" when none is ready).
func androidVerdict(d *runner.Devices, err error) (string, string) {
	if err != nil {
		return fmt.Sprintf(androidFailed, err), ""
	}
	if r := d.Ready(); r != nil {
		return fmt.Sprintf(androidReady, deviceName(*r)), r.Serial
	}
	if len(d.Devices) == 0 {
		return androidNone, ""
	}
	x := d.Devices[0]
	switch x.State {
	case "unauthorized":
		return fmt.Sprintf(androidUnauth, deviceName(x)), ""
	case "offline":
		return fmt.Sprintf(androidOffline, deviceName(x)), ""
	case "no permissions":
		return fmt.Sprintf(androidNoPerm, deviceName(x)), ""
	}
	return fmt.Sprintf(androidOther, deviceName(x), x.State), ""
}

func deviceName(d runner.Device) string {
	if d.Model != "" {
		return d.Model + " (" + d.Serial + ")"
	}
	return d.Serial
}

// androidDevices runs `android devices --json` and reads its one JSON line.
func (w *Wizard) androidDevices() (*runner.Devices, error) {
	args := runner.AndroidDevicesArgs
	w.androidRan.Store(true)
	w.buildLog.Append("$ " + runner.Display(w.opt.Cfg.Game.Slug, args))
	var doc string
	err := w.androidCLI(w.androidCtx, args, func(line string) {
		if strings.HasPrefix(strings.TrimSpace(line), "{") {
			doc = line
			return
		}
		w.buildLog.Append(line)
	})
	if err != nil {
		return nil, err
	}
	return runner.ParseDevices([]byte(doc))
}

// stopADB runs the CLI's stop-server when this session ran any android
// command: it stops the server only when the CLI recorded it as one it
// started (--keep-server), never Studio's. It runs as the window closes
// (endAndroid, off the UI thread), so the build folder's adb.exe is free.
func (w *Wizard) stopADB() {
	if !w.androidRan.Swap(false) {
		return
	}
	w.stopServer()
}

// clearADB runs stop-server once a session, when getting ready finishes
// (the CLI is there from then on): a server a crashed session kept is
// stopped.
func (w *Wizard) clearADB() {
	if !slices.Contains(w.opt.Cfg.Targets, model.Android) || w.adbCleared.Swap(true) {
		return
	}
	// Waited for by a close, but not busy: an early close asks nothing
	// about an install that is not running.
	w.androidJobs.Add(1)
	w.async(func() {
		defer w.androidJobs.Done()
		w.stopServer()
	})
}

func (w *Wizard) stopServer() {
	// Not under androidCtx: the close has cancelled it by now.
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	_ = w.androidCLI(ctx, runner.AndroidStopServer, func(string) {})
}

// androidInstall runs the install steps in turn, stopping at the first
// failure.
func (w *Wizard) androidInstall(serial, apk string) error {
	w.androidRan.Store(true)
	for _, args := range runner.AndroidInstallSteps(serial, apk) {
		w.buildLog.Append("$ " + runner.Display(w.opt.Cfg.Game.Slug, args))
		if err := w.androidCLI(w.androidCtx, args, w.buildLog.Append); err != nil {
			return fmt.Errorf("%s: %w", strings.Join(args[:min(len(args), 4)], " "), err)
		}
	}
	return nil
}

// androidJob runs one of the card's jobs off the UI thread, counted so a
// close waits for it.
func (w *Wizard) androidJob(f func()) {
	w.androidJobs.Add(1)
	w.androidBusy.Add(1)
	w.async(func() {
		defer w.androidJobs.Done()
		defer w.androidBusy.Add(-1)
		f()
	})
}

// endAndroid cancels the card's running command, waits for it (killing
// one that ignores the cancel past androidGrace), then stops the server
// the session started. It blocks: never on the UI thread.
func (w *Wizard) endAndroid() {
	w.androidStop()
	done := make(chan struct{})
	go func() {
		w.androidJobs.Wait()
		close(done)
	}()
	select {
	case <-done:
	case <-time.After(w.androidGrace):
		w.procMu.Lock()
		p := w.androidProc
		w.procMu.Unlock()
		if p != nil {
			p.Kill()
		}
		<-done
	}
	w.stopADB()
}

// closeAfterAndroid ends the card's work off the UI thread, then closes
// the window, as a stopped build does.
func (w *Wizard) closeAfterAndroid() {
	w.closing = true
	go func() {
		w.endAndroid()
		fyne.Do(w.win.Close)
	}()
}

// runCLI is androidCLI's real runner: the game's CLI in the clone, under
// ctx, with the wizard holding its stdin so a crash ends it too.
func (w *Wizard) runCLI(ctx context.Context, args []string, line func(string)) error {
	if w.env == nil {
		return fmt.Errorf("getting ready has not finished")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	p, err := w.env.Runner.StartHeld(ctx, []string{"CI=1"}, line, args...)
	if err != nil {
		return err
	}
	w.procMu.Lock()
	w.androidProc = p
	w.procMu.Unlock()
	err = p.Wait()
	w.procMu.Lock()
	w.androidProc = nil
	w.procMu.Unlock()
	return err
}
