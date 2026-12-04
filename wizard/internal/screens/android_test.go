package screens

import (
	"context"
	"errors"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"fyne.io/fyne/v2/test"

	"wizard/internal/model"
	"wizard/internal/runner"
)

func TestAndroidVerdict(t *testing.T) {
	devs := func(rows ...runner.Device) *runner.Devices { return &runner.Devices{ADB: "adb", Devices: rows} }
	cases := []struct {
		d      *runner.Devices
		want   string
		serial string
	}{
		{devs(), "No phone found", ""},
		{devs(runner.Device{Serial: "A", State: "unauthorized"}), "tick \"Always allow from this computer\"", ""},
		{devs(runner.Device{Serial: "A", State: "offline"}), "plug it in again", ""},
		{devs(runner.Device{Serial: "A", State: "no permissions"}), "udev", ""},
		{devs(runner.Device{Serial: "A", State: "unauthorized"}, runner.Device{Serial: "B", State: "device", Model: "Sample Phone"}),
			"Found Sample Phone (B), ready", "B"},
	}
	for _, c := range cases {
		text, serial := androidVerdict(c.d, nil)
		if !strings.Contains(text, c.want) || serial != c.serial {
			t.Errorf("%+v: %q %q", c.d, text, serial)
		}
	}
	if text, _ := androidVerdict(nil, errors.New("no adb")); !strings.Contains(text, "no adb") {
		t.Errorf("error: %q", text)
	}
}

func TestAndroidCardLooksThenInstalls(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	opt := sampleOptions(t)
	opt.Cfg.Targets = append(opt.Cfg.Targets, model.Android)
	w := New(a, opt)
	inline(w)
	w.buildLog = newLogPane(nil)
	// No flush timer: one would fire during a later test (a race), and
	// this test never reads the pane.
	w.buildLog.after = func(time.Duration, func()) {}
	var ran [][]string
	w.androidCLI = func(_ context.Context, args []string, line func(string)) error {
		ran = append(ran, args)
		if slices.Contains(args, "devices") {
			line("uv noise")
			line(`{"adb": "adb", "devices": [{"serial": "Z", "state": "device", "model": "Sample Phone"}]}`)
		}
		return nil
	}
	c := w.androidCard("/o/B-v-android.apk")
	look, install := buttonOf(t, c, androidLook), buttonOf(t, c, androidInstall)
	if !install.Disabled() {
		t.Fatal("Install waits for a phone")
	}
	test.Tap(look)
	if install.Disabled() {
		t.Fatal("a ready phone enables Install")
	}
	test.Tap(install)
	// The server stays up between the look and the install (a phone
	// allowed once keeps its Allow), and is stopped once as the wizard
	// closes, since this session started it.
	w.stopADB()
	w.stopADB()
	want := [][]string{
		{"android", "--keep-server", "devices", "--json"},
		{"android", "--keep-server", "--serial", "Z", "install", "--apk", "/o/B-v-android.apk"},
		{"android", "--keep-server", "--serial", "Z", "push-files"},
		{"android", "stop-server"},
	}
	if !slices.EqualFunc(ran, want, slices.Equal) {
		t.Fatalf("ran %q", ran)
	}
}

// Ownership is the CLI's marker, not the wizard's guess: a close runs
// stop-server whenever the session ran an android command, and not
// otherwise. Getting ready runs it once a session, to clear a crashed
// session's server, and only for a game with an android target.
func TestAndroidStopServerOnCloseAndAtStart(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	opt := sampleOptions(t)
	w := New(a, opt)
	inline(w)
	w.buildLog = newLogPane(nil)
	w.buildLog.after = func(time.Duration, func()) {}
	var ran [][]string
	w.androidCLI = func(_ context.Context, args []string, line func(string)) error {
		ran = append(ran, args)
		line(`{"adb": "adb", "devices": []}`)
		return nil
	}
	w.clearADB()
	w.stopADB()
	if len(ran) != 0 {
		t.Fatalf("no android target, no android command: ran %q", ran)
	}
	w.opt.Cfg.Targets = append(w.opt.Cfg.Targets, model.Android)
	w.clearADB()
	w.clearADB()
	if _, err := w.androidDevices(); err != nil {
		t.Fatal(err)
	}
	w.stopADB()
	w.stopADB()
	want := [][]string{
		{"android", "stop-server"},
		{"android", "--keep-server", "devices", "--json"},
		{"android", "stop-server"},
	}
	if !slices.EqualFunc(ran, want, slices.Equal) {
		t.Fatalf("ran %q", ran)
	}
}

func TestReviewWaitsForTheAndroidLicence(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	opt := sampleOptions(t)
	opt.Cfg.Targets = append(opt.Cfg.Targets, model.Android)
	w := New(a, opt)
	inline(w)
	w.st.Path = model.PathFresh
	w.st.Dump = "/d/x.iso"
	w.st.SetTargets([]string{model.Android})
	w.fillSummary()
	ready := w.pages[pSummary].ready
	if ready() {
		t.Fatal("Review is ready before the licence is ticked")
	}
	w.st.AndroidLicense = true
	if !ready() {
		t.Fatal("Review waits after the tick")
	}
	steps := w.st.Steps("", "/o")
	if !slices.Contains(steps[len(steps)-1], model.AndroidLicenseFlag) {
		t.Fatalf("no licence flag: %q", steps)
	}
	if got := updateTargets([]string{"windows", model.Android, "macos"}); !slices.Equal(got, []string{"windows", "macos"}) {
		t.Fatalf("update targets %q", got)
	}
}

// Closing while Install copies the game: a confirm first (like a build),
// then the copy is cancelled and waited for, and only then is the server
// stopped, off the UI thread, before the window closes.
func TestAndroidCloseWaitsForTheInstall(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	opt := sampleOptions(t)
	opt.Cfg.Targets = append(opt.Cfg.Targets, model.Android)
	w := New(a, opt)
	w.buildLog = newLogPane(nil)
	w.buildLog.after = func(time.Duration, func()) {}
	w.async = func(f func()) { go f() }
	var mu sync.Mutex
	var ran []string
	pushing := make(chan struct{})
	w.androidCLI = func(ctx context.Context, args []string, line func(string)) error {
		mu.Lock()
		ran = append(ran, args[len(args)-1])
		mu.Unlock()
		switch args[len(args)-1] {
		case "--json":
			line(`{"adb": "adb", "devices": []}`)
		case "push-files":
			close(pushing)
			<-ctx.Done()
			mu.Lock()
			ran = append(ran, "push cancelled")
			mu.Unlock()
			return ctx.Err()
		}
		return nil
	}
	if _, err := w.androidDevices(); err != nil {
		t.Fatal(err)
	}
	w.androidJob(func() { _ = w.androidInstall("Z", "/o/x.apk") })
	within(t, pushing, "push started")
	w.onClose()
	if w.win.Canvas().Overlays().Top() == nil {
		t.Fatal("closing during the install asks first")
	}
	closed := make(chan struct{})
	w.win.SetOnClosed(func() { close(closed) })
	w.closeAfterAndroid()
	within(t, closed, "window closed")
	mu.Lock()
	defer mu.Unlock()
	want := []string{"--json", "/o/x.apk", "push-files", "push cancelled", "stop-server"}
	if !slices.Equal(ran, want) {
		t.Fatalf("ran %q", ran)
	}
}

// The startup stop-server is waited for by a close but is no install: a
// close while it runs asks nothing.
func TestAndroidStartupClearIsNotBusy(t *testing.T) {
	isolate(t)
	a := test.NewApp()
	defer a.Quit()
	opt := sampleOptions(t)
	opt.Cfg.Targets = append(opt.Cfg.Targets, model.Android)
	w := New(a, opt)
	var pending func()
	w.async = func(f func()) { pending = f }
	var ran [][]string
	w.androidCLI = func(_ context.Context, args []string, line func(string)) error {
		ran = append(ran, args)
		return nil
	}
	w.clearADB()
	if w.androidBusy.Load() != 0 {
		t.Fatal("the startup clear counts as busy")
	}
	closed := make(chan struct{})
	w.win.SetOnClosed(func() { close(closed) })
	w.onClose()
	if w.win.Canvas().Overlays().Top() != nil {
		t.Fatal("an early close asks about an install")
	}
	select {
	case <-closed:
		t.Fatal("the window closed before the startup stop-server ended")
	case <-time.After(100 * time.Millisecond):
	}
	pending()
	within(t, closed, "window closed")
	if len(ran) != 1 || !slices.Equal(ran[0], []string{"android", "stop-server"}) {
		t.Fatalf("ran %q", ran)
	}
}
