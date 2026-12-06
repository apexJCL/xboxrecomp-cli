package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"

	"slices"
	"strings"
	"time"

	"wizard/internal/fetch"
	"wizard/internal/gamecfg"
	"wizard/internal/hostinfo"
	"wizard/internal/model"
	"wizard/internal/repo"
	"wizard/internal/runner"
	"wizard/internal/screens"
)

// headless is the window's build with no window (android-build-anywhere
// D10): getting ready (screens.Prepare: uv, git, the clone), doctor, the
// one platform's steps (model.Steps, as Build runs them) and, for
// android with --install, the Done card's install steps. Every line goes
// to w with the elapsed time; the first failure ends it with exit 1.
func headless(w io.Writer, cfg *gamecfg.Config, pins *fetch.Pins, f flags, l *local) int {
	t0 := time.Now()
	say := func(s string) { fmt.Fprintf(w, "[%6.1fs] %s\n", time.Since(t0).Seconds(), s) }
	fail := func(err error) int {
		say("FAILED: " + err.Error())
		return 1
	}
	if !slices.Contains(cfg.Targets, f.target) {
		return fail(fmt.Errorf("the config's targets are %s, not %s", strings.Join(cfg.Targets, ", "), f.target))
	}
	set := hostinfo.LoadSettings(hostinfo.SettingsDir(cfg.Game.Slug))
	root := f.root
	if root == "" {
		root = set.Root
	}
	if root == "" {
		root = hostinfo.DefaultRoot(cfg.Game.Slug)
	}
	out := f.out
	if out == "" {
		out, _ = hostinfo.ResolveOut(set.Out, root)
	}
	var src *repo.Local
	if l != nil {
		src = l.src
	}
	ctx := context.Background()
	say(fmt.Sprintf("build folder %s, output folder %s, target %s", root, out, f.target))
	env, err := screens.Prepare(ctx, cfg, pins, root, f.game, src, say, nil)
	if err != nil {
		return fail(err)
	}
	say("getting ready: done")
	doc, err := env.Runner.Doctor(ctx, screens.LogWriter(say))
	if err != nil {
		return fail(err)
	}
	if ok, why := doc.Target(f.target); !ok {
		return fail(fmt.Errorf("%s cannot be built here: %s", f.target, strings.Join(why, "; ")))
	}
	st := model.New(cfg, hostinfo.NativeTarget())
	st.Path = model.PathFresh
	st.Dump = f.dump
	st.SetTargets([]string{f.target})
	st.AndroidLicense = f.accept
	if f.target == model.Android && !f.accept {
		return fail(errors.New("an android build needs --accept-android-sdk-license (" +
			"Google's Android SDK License Agreement, https://developer.android.com/studio/terms)"))
	}
	seed := ""
	if st.Seed() != "" {
		seed = screens.SeedPath(root)
		if err := os.WriteFile(seed, []byte(st.Seed()), 0o644); err != nil {
			return fail(err)
		}
	}
	var prog runner.Progress
	for _, s := range st.Steps(seed, out) {
		if err := runStep(ctx, env.Runner, s, say, &prog, nil); err != nil {
			return fail(err)
		}
	}
	if prog.Bundle == "" {
		return fail(errors.New("the build printed no bundle line"))
	}
	say("bundle: " + prog.Bundle)
	if !f.install {
		return 0
	}
	// The server is kept for the install steps (--keep-server); stop-server
	// at the end stops it only if the CLI recorded it as its own.
	defer func() {
		_, _ = env.Runner.Output(ctx, screens.LogWriter(say), runner.AndroidStopServer...)
	}()
	b, err := env.Runner.Output(ctx, screens.LogWriter(say), runner.AndroidDevicesArgs...)
	if err != nil {
		return fail(err)
	}
	devs, err := runner.ParseDevices(b)
	if err != nil {
		return fail(err)
	}
	dev := devs.Ready()
	if dev == nil {
		for _, d := range devs.Devices {
			say(fmt.Sprintf("device %s: %s", d.Serial, d.State))
		}
		return fail(errors.New("no phone ready for adb (USB debugging on, the cable in, Allow tapped with Always allow from this computer ticked)"))
	}
	for _, s := range runner.AndroidInstallSteps(dev.Serial, prog.Bundle) {
		if err := runStep(ctx, env.Runner, s, say, &prog, nil); err != nil {
			return fail(err)
		}
	}
	say(fmt.Sprintf("installed on %s; done in %s", dev.Serial, time.Since(t0).Round(time.Second)))
	return 0
}

// runStep runs one CLI step, its lines to say and to the progress;
// changed, when not nil, runs after a line that moved the progress.
func runStep(ctx context.Context, r runner.Runner, s []string, say func(string), prog *runner.Progress, changed func()) error {
	say("$ " + runner.Display(r.Slug, s))
	p, err := r.Start(ctx, []string{"CI=1"}, func(line string) {
		say(line)
		if prog.Feed(line) && changed != nil {
			changed()
		}
	}, s...)
	if err != nil {
		return err
	}
	if err := p.Wait(); err != nil {
		return fmt.Errorf("%s: %w", runner.Display(r.Slug, s), err)
	}
	return nil
}
