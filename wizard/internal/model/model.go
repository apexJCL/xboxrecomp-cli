// Package model is the wizard's state and its two outputs: the CLI
// commands the build runs (the package line with its flags) and the
// config.toml seed. No I/O: the screens read and write a State.
package model

import (
	"fmt"
	"slices"
	"strings"

	"wizard/internal/gamecfg"
)

// TargetLabels name the CLI's targets for a player.
var TargetLabels = map[string]string{
	"windows": "Windows (a setup program)",
	"macos":   "macOS (an app in a .dmg)",
	"steamos": "Steam Deck or Linux PC (a .tar with install.sh)",
	"android": "Android phone or tablet (an app installed over USB)",
}

// Android is the phone target: its own package line (no packs, no seed,
// the SDK licence) and no Update path (android-build-anywhere D6, D8).
const Android = "android"

// AndroidLicenseFlag is package android's acceptance of Google's Android
// SDK licence, passed only when the player ticked it on Review.
const AndroidLicenseFlag = "--accept-android-sdk-license"

// Prerequisites are the CLI commands a package flag needs run first, in
// order. --hud-pack packs what `enhance hud` made from the imported dump.
// DUMP stands for the chosen dump. The table is the CLI's own command
// set, so it holds for every game.
var Prerequisites = map[string][][]string{
	"--hud-pack": {{"import", "DUMP"}, {"enhance", "hud"}},
}

// The two paths (D1): a Fresh build is the full installer; an Update
// build is a patch for a device that has a build made with this wizard.
const (
	PathFresh  = "fresh"
	PathUpdate = "update"
)

// Tweak is a package flag whose result an update takes from its base
// when the player leaves it alone (D3): Plan names it in the plan's
// tweaks, Keep and Clear are the CLI's flags that keep or remove the
// base's. The table is the CLI's own flag set, so it holds for every
// game.
type Tweak struct {
	Plan, Keep, Clear string
}

var Tweaks = map[string]Tweak{
	"--hud-pack":       {Plan: "hud_pack", Keep: "--keep-hud-pack", Clear: "--clear-hud-pack"},
	"--texture-preset": {Plan: "texture_pack", Keep: "--keep-texture-pack", Clear: "--clear-texture-pack"},
}

// Off is the value of a flag choice that passes no flag.
const Off = "off"

type State struct {
	Cfg *gamecfg.Config
	// Target is the platform the commands below are for; Targets are the
	// ones a Fresh build makes, in the config's order, each in turn
	// (Target is the first). An Update makes Target alone: its base is
	// one platform's build.
	Target  string
	Targets []string
	Dump    string
	// Path is PathFresh or PathUpdate, "" before the player chose; an
	// unchosen path builds as Fresh.
	Path string
	// The update's choices (D2, D3, D6): PatchFrom names the base (a
	// path, or a bundle record's sha256 prefix from the plan's bases);
	// BaseHas the tweaks it carries, by their plan key; Clear removes
	// them all; NeedDisc is the plan's import.needed, which brings the
	// disc page, --dump and the import step back.
	PatchFrom string
	BaseHas   map[string]bool
	Clear     bool
	NeedDisc  bool
	// Clean rebuilds everything (package --clean, never --clean=all).
	Clean bool
	// Jobs is --jobs N for package and its enhance hud step; 0 leaves
	// the count to the CLI, which sizes it to the free memory.
	Jobs int
	// AndroidLicense: the player accepted the Android SDK licence on
	// Review for this build (never saved).
	AndroidLicense bool
	values         map[string]string
}

// BuildsAndroid says this run makes the Android app.
func (s *State) BuildsAndroid() bool { return slices.Contains(s.Builds(), Android) }

// Update says the chosen path is Update.
func (s *State) Update() bool { return s.Path == PathUpdate }

// usesDisc says the build passes --dump: always on Fresh, on Update only
// when the plan asked for the game files again.
func (s *State) usesDisc() bool { return !s.Update() || s.NeedDisc }

// New is the state with every option at its default and the target the
// host's own when the config offers it.
func New(cfg *gamecfg.Config, native string) *State {
	s := &State{Cfg: cfg, values: map[string]string{}}
	for _, o := range cfg.Options {
		s.values[o.Key] = o.DefaultValue()
	}
	if slices.Contains(cfg.Targets, native) {
		s.Target = native
	} else if len(cfg.Targets) > 0 {
		s.Target = cfg.Targets[0]
	}
	if s.Target != "" {
		s.Targets = []string{s.Target}
	}
	return s
}

// SetTargets chooses the platforms: those the config has, in its order,
// once each; Target becomes the first. None the config has changes
// nothing.
func (s *State) SetTargets(ts []string) {
	var out []string
	for _, t := range s.Cfg.Targets {
		if slices.Contains(ts, t) {
			out = append(out, t)
		}
	}
	if len(out) == 0 {
		return
	}
	s.Targets, s.Target = out, out[0]
}

// Builds are the platforms this run makes, in order: the chosen ones on
// Fresh, Target alone on Update.
func (s *State) Builds() []string {
	// A Target set on its own, not through SetTargets, is a single choice.
	if s.Update() || len(s.Targets) == 0 || s.Targets[0] != s.Target {
		return []string{s.Target}
	}
	return s.Targets
}

// For is the state with Target set to t, for that platform's commands.
func (s *State) For(t string) *State {
	c := *s
	c.Target = t
	return &c
}

func (s *State) option(key string) (gamecfg.Option, bool) {
	for _, o := range s.Cfg.Options {
		if o.Key == key {
			return o, true
		}
	}
	return gamecfg.Option{}, false
}

// Value is an option's current value ("true"/"false" for a bool).
func (s *State) Value(key string) string { return s.values[key] }

// Set changes an option; the value must be one it takes.
func (s *State) Set(key, v string) error {
	o, ok := s.option(key)
	if !ok {
		return fmt.Errorf("no option %q", key)
	}
	if !slices.Contains(o.Choices(), v) {
		return fmt.Errorf("option %s takes %s, not %q", key, strings.Join(o.Choices(), ", "), v)
	}
	s.values[key] = v
	return nil
}

// Flags are the flag options' arguments, in the config's order: a ticked
// box's switch, a choice's flag and value (Off passes nothing). On Update
// a tweak is one of three (D3): Clear removes it, a ticked box or a chosen
// value makes it again, and a base that carries it keeps it; a base
// without it and an unticked box pass nothing. A bundle carries one pack,
// and package refuses two pack flags, so one made pack passes (Making)
// and the base's other kind is neither kept nor cleared: the new pack
// takes its place.
func (s *State) Flags() []string {
	var out []string
	making := s.Making()
	cleared := false
	for _, o := range s.Cfg.Options {
		if o.Flag == "" {
			continue
		}
		t, tweak := Tweaks[o.Flag]
		switch {
		case s.Update() && tweak && s.Clear:
			if !cleared && s.clears(o.Flag) {
				out = append(out, t.Clear)
				cleared = true
			}
		case s.on(o) && (!tweak || o.Flag == making):
			out = append(out, o.Flag)
			if o.Kind == "choice" {
				out = append(out, s.values[o.Key])
			}
		case s.Update() && tweak && making == "" && s.BaseHas[t.Plan]:
			out = append(out, t.Keep)
		}
	}
	return out
}

// on says a flag option passes its flag: a ticked box, a choice not Off.
func (s *State) on(o gamecfg.Option) bool {
	v := s.values[o.Key]
	if o.Kind == "choice" {
		return v != Off
	}
	return v == "true"
}

// Making is the pack flag the build passes ("" for none): the texture
// preset when one is chosen, which covers the HUD's textures too, else
// the first other pack option that is on.
func (s *State) Making() string {
	first := ""
	for _, o := range s.Cfg.Options {
		if _, tweak := Tweaks[o.Flag]; !tweak || !s.on(o) {
			continue
		}
		if o.Flag == "--texture-preset" {
			return o.Flag
		}
		if first == "" {
			first = o.Flag
		}
	}
	return first
}

// Replaced says the option is a pack the build does not make although
// it is on: another pack option takes its place (Making).
func (s *State) Replaced(key string) bool {
	o, ok := s.option(key)
	if !ok {
		return false
	}
	_, tweak := Tweaks[o.Flag]
	return tweak && s.on(o) && s.Making() != o.Flag
}

// clears says the Clear goes to this pack flag's kind: the base's pack,
// or the first pack option when the base carries none it knows.
func (s *State) clears(flag string) bool {
	known := false
	for _, o := range s.Cfg.Options {
		if t, tweak := Tweaks[o.Flag]; tweak && s.BaseHas[t.Plan] {
			if o.Flag == flag {
				return true
			}
			known = true
		}
	}
	return !known
}

// Seed is the config.toml the installers copy in on a first install: the
// config keys whose value differs from the declared default, grouped by
// table in the options' order. "" when every key is at its default.
func (s *State) Seed() string {
	type kv struct{ key, lit string }
	var tables []string
	byTable := map[string][]kv{}
	for _, o := range s.Cfg.Options {
		if o.Config == "" || s.values[o.Key] == o.DefaultValue() {
			continue
		}
		i := strings.LastIndex(o.Config, ".")
		table, key := "", o.Config
		if i >= 0 {
			table, key = o.Config[:i], o.Config[i+1:]
		}
		if _, ok := byTable[table]; !ok {
			tables = append(tables, table)
		}
		byTable[table] = append(byTable[table], kv{key, o.TOML[s.values[o.Key]]})
	}
	if len(tables) == 0 {
		return ""
	}
	var b strings.Builder
	fmt.Fprintf(&b, "# Written by the %s build wizard: the options chosen there that differ\n", s.Cfg.Game.Name)
	b.WriteString("# from the defaults. config.default.toml beside the game lists every key.\n")
	for _, t := range tables {
		b.WriteString("\n")
		if t != "" {
			fmt.Fprintf(&b, "[%s]\n", t)
		}
		for _, e := range byTable[t] {
			fmt.Fprintf(&b, "%s = %s\n", e.key, e.lit)
		}
	}
	return b.String()
}

// PackageArgs is the package command (after `xbr`): the target, the dump
// when the build reads it, the flags, the seed file when there is one
// (Fresh only, D5), the output folder when one is set, the path's output
// flags, and --plain for the log pane.
func (s *State) PackageArgs(seedPath, out string) []string {
	args := s.common(seedPath)
	if out != "" {
		args = append(args, "--out", out)
	}
	args = append(args, s.choiceArgs()...)
	args = append(args, s.jobsArgs()...)
	return append(args, "--plain")
}

func (s *State) jobsArgs() []string {
	if s.Jobs > 0 {
		return []string{"--jobs", fmt.Sprint(s.Jobs)}
	}
	return nil
}

// PlanArgs is `package --plan --json` for the same build: what the
// Changes and Summary pages show before anything runs. The output folder
// is the run's, so the disk check (D9) judges the volume the bundle goes to.
func (s *State) PlanArgs(seedPath, out string) []string {
	args := s.common(seedPath)
	if out != "" {
		args = append(args, "--out", out)
	}
	args = append(args, s.choiceArgs()...)
	return append(args, "--plan", "--json")
}

// BasesArgs is the plan the Base page lists from: the folder's records
// and this computer's install, which a plan of a full build reports too,
// without a disc or a base chosen.
func (s *State) BasesArgs() []string {
	return []string{"package", s.Target, "--full", "--plan", "--json"}
}

func (s *State) common(seedPath string) []string {
	args := []string{"package", s.Target}
	if s.usesDisc() {
		args = append(args, "--dump", s.Dump)
	}
	if s.Target == Android {
		// The APK carries no pack and no seed yet; the CLI refuses them.
		if s.AndroidLicense {
			args = append(args, AndroidLicenseFlag)
		}
		return args
	}
	args = append(args, s.Flags()...)
	if seedPath != "" && !s.Update() {
		args = append(args, "--seed-config", seedPath)
	}
	return args
}

// choiceArgs: Fresh is always the full installer (D1); Update names its
// base, so package never picks one the player did not see (D2).
func (s *State) choiceArgs() []string {
	var args []string
	if s.Clean {
		args = append(args, "--clean")
	}
	switch {
	case !s.Update():
		args = append(args, "--full")
	case s.PatchFrom != "":
		args = append(args, "--patch-from", s.PatchFrom)
	}
	return args
}

// Steps are the CLI commands of the build in order: each passed flag's
// prerequisites (once each), then the package line of each platform the
// run builds (Builds). On Update the import runs only when the plan asked
// for the disc (D6); a kept or cleared tweak has none. seedPath is where
// the caller writes Seed(), or "" when the seed is empty; out is the
// output folder.
func (s *State) Steps(seedPath, out string) [][]string {
	steps, _ := s.StepTargets(seedPath, out)
	return steps
}

// StepTargets is Steps with the platform of each step: "" for a
// prerequisite, which every platform shares. The later platforms reuse
// what the first made (the import, the generated code, a Windows build
// tree the Steam Deck's shares), so only the first package line cleans.
func (s *State) StepTargets(seedPath, out string) ([][]string, []string) {
	var steps [][]string
	seen := map[string]bool{}
	flags := s.Flags()
	if !slices.ContainsFunc(s.Builds(), func(t string) bool { return t != Android }) {
		// Android alone: no package line takes a flag's prerequisite.
		flags = nil
	}
	for _, f := range flags {
		for _, p := range Prerequisites[f] {
			k := strings.Join(p, " ")
			if seen[k] || slices.Contains(p, "DUMP") && !s.usesDisc() {
				continue
			}
			seen[k] = true
			step := slices.Clone(p)
			for i, a := range step {
				if a == "DUMP" {
					step[i] = s.Dump
				}
			}
			if slices.Equal(p, []string{"enhance", "hud"}) {
				step = append(step, s.jobsArgs()...)
			}
			steps = append(steps, step)
		}
	}
	targets := make([]string, len(steps))
	for i, t := range s.Builds() {
		c := s.For(t)
		c.Clean = s.Clean && i == 0
		steps = append(steps, c.PackageArgs(seedPath, out))
		targets = append(targets, t)
	}
	return steps, targets
}
