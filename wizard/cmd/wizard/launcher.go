package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
	"unicode/utf16"

	"wizard/internal/fetch"
	"wizard/internal/gamecfg"
	"wizard/internal/hostinfo"
	"wizard/internal/model"
	"wizard/internal/runner"
	"wizard/internal/screens"
)

// The RecompLauncher steps (launcher-manifests D4). The manifest `xbr
// wizard build` puts beside the wizard runs
//
//	prepare: --prepare --game={input:game} --data {data}, done when {data}/build.json is there
//	start:   --play --data {data} --no-update-check
//
// so {data} holds everything: cache/work/ (the build folder: tools,
// clone, build; under cache/, which RecompLauncher's backups and cloud
// saves leave out), game/ (what the build made, unpacked), saves/ (the
// game's data folder) and build.json, written last.

const (
	stampFile = "build.json"
	stampV    = 1
)

// launcherFlags checks --prepare, --play and --data. Under --prepare,
// --game is the player's disc (the manifest's contract), not a developer's
// checkout, so it moves to disc before loadConfig reads f.game.
func launcherFlags(f *flags) error {
	if !f.prepare && !f.play {
		if f.data != "" {
			return errors.New("--data goes with --prepare or --play")
		}
		return nil
	}
	switch {
	case f.prepare && f.play:
		return errors.New("--prepare and --play: pick one")
	case f.headless || f.dry:
		return errors.New("--prepare and --play go without --headless and --dry")
	case f.source != "" || f.patchFrom != "":
		return errors.New("--prepare and --play build the release: no --source or --patch-from")
	case f.data == "":
		return errors.New("--prepare and --play need --data, the launcher's folder")
	}
	if f.play {
		if f.game != "" {
			return errors.New("--play takes no --game")
		}
		return nil
	}
	if f.game == "" {
		return errors.New("--prepare needs --game, the disc image or its folder")
	}
	f.disc, f.game = f.game, ""
	return nil
}

// underLauncher: RecompLauncher started this wizard. It keeps the wizard
// up to date itself, so the wizard's own update check stays off.
func underLauncher() bool { return os.Getenv("RECOMPLAUNCHER") == "1" }

// launcherTarget is the target --prepare builds and --play starts: the
// host's own, where it is a program the wizard can start with the data
// variable set. Linux's native target is steamos (a Proton build), which
// phase 2 leaves out (D4).
func launcherTarget() (string, error) {
	t := hostinfo.NativeTarget()
	if t != "windows" && t != "macos" {
		return "", fmt.Errorf("--prepare and --play run on Windows and macOS; this host builds %s", t)
	}
	return t, nil
}

// hostTarget is launcherTarget; the tests swap it to build either
// target's stage.
var hostTarget = launcherTarget

// prepareEnv is screens.Prepare for the release clone; the tests swap in
// a stand-in CLI.
var prepareEnv = func(ctx context.Context, cfg *gamecfg.Config, pins *fetch.Pins, root string,
	log func(string), step func(done, total int)) (*screens.Env, error) {
	return screens.Prepare(ctx, cfg, pins, root, "", nil, log, step)
}

// workDir is the build folder under {data}: RecompLauncher keeps caches
// in {data}/cache, which its backups and cloud saves leave out.
func workDir(data string) string { return filepath.Join(data, "cache", "work") }

// Windows' tools open paths of at most winMaxPath characters (MAX_PATH
// less its NUL) unless long paths are on, which a player's Windows
// rarely has. buildDepth is how far the build goes below the clone: the
// toolkit's clone and its CMake trees, and the llvm-mingw headers, reach
// about 155 characters past the clone's own path.
const (
	winMaxPath = 259
	buildDepth = 160
)

// winPathProblem is the reason the clone at src leaves the Windows build
// too little room, or nil. Windows counts UTF-16 units.
func winPathProblem(src string) error {
	n := len(utf16.Encode([]rune(src)))
	if n+buildDepth <= winMaxPath {
		return nil
	}
	return fmt.Errorf("the build folder %s is %d characters long, and the build needs up to %d more "+
		"under Windows' %d-character limit: move the game's folder to a shorter path (such as C:\\Games) and try again",
		src, n, buildDepth, winMaxPath+1)
}

// buildFraction maps step i of n, f of the way through, to the progress
// line: the build steps take 0.13 to 0.95, after the tools and the checks.
func buildFraction(i, n int, f float64) float64 {
	return 0.13 + 0.82*(float64(i)+f)/float64(max(n, 1))
}

// progressLine is RecompLauncher's progress line: a fraction from 0 to 1
// (at most three decimals, no trailing zeros) and the stage on one line.
func progressLine(frac float64, stage string) string {
	if math.IsNaN(frac) {
		frac = 0
	}
	frac = math.Round(min(max(frac, 0), 1)*1000) / 1000
	return "progress " + strconv.FormatFloat(frac, 'f', -1, 64) + " " + oneLine(stage, "Working")
}

// wrongInputLine tells RecompLauncher the file given for the input id is
// the wrong one; the reason is what the player reads.
func wrongInputLine(id, reason string) string {
	return "wrong-input " + id + " " + oneLine(reason, "this is not the game's disc")
}

func oneLine(s, empty string) string {
	s = strings.Join(strings.Fields(s), " ")
	if s == "" {
		return empty
	}
	return s
}

// reporter writes the step's stdout: the progress lines, the CLI's own
// lines between them (RecompLauncher shows the last ten when the step
// fails), and the last progress line again when a minute passed with
// none, so a long silent stage is never taken for a stuck one.
type reporter struct {
	mu    sync.Mutex
	w     io.Writer
	last  string
	at    time.Time
	every time.Duration
}

func (r *reporter) progress(frac float64, stage string) {
	l := progressLine(frac, stage)
	r.mu.Lock()
	defer r.mu.Unlock()
	if l == r.last && time.Since(r.at) < r.every {
		return
	}
	fmt.Fprintln(r.w, l)
	r.last, r.at = l, time.Now()
}

// line is a log line. One that would read as a launcher line is indented.
func (r *reporter) line(s string) {
	if strings.HasPrefix(s, "progress ") || strings.HasPrefix(s, "wrong-input ") {
		s = "  " + s
	}
	r.raw(s)
}

func (r *reporter) raw(s string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	fmt.Fprintln(r.w, s)
}

// beat repeats the last progress line when none was printed for every;
// it returns when stop closes.
func (r *reporter) beat(stop <-chan struct{}) {
	t := time.NewTicker(r.every / 6)
	defer t.Stop()
	for {
		select {
		case <-stop:
			return
		case <-t.C:
			r.mu.Lock()
			if r.last != "" && time.Since(r.at) >= r.every {
				fmt.Fprintln(r.w, r.last)
				r.at = time.Now()
			}
			r.mu.Unlock()
		}
	}
}

// stamp is build.json: what --prepare built, from what. A rerun whose key
// matches has nothing to do.
type stamp struct {
	Key     stampKey `json:"key"`
	Wizard  string   `json:"wizard"`
	Program string   `json:"program"` // under game/, '/'-separated
	DataEnv string   `json:"data_env"`
	Built   string   `json:"built"`
}

type stampKey struct {
	Schema  int         `json:"schema"`
	Game    string      `json:"game"`
	Release string      `json:"release"`
	Commit  string      `json:"commit"`
	CLI     gamecfg.Pin `json:"cli"`
	Toolkit gamecfg.Pin `json:"toolkit"`
	Target  string      `json:"target"`
	Disc    string      `json:"disc_sha256"`
	Flags   []string    `json:"flags"`
	Seed    string      `json:"seed"`
}

func readStamp(data string) (*stamp, error) {
	b, err := os.ReadFile(filepath.Join(data, stampFile))
	if err != nil {
		return nil, err
	}
	var s stamp
	if err := json.Unmarshal(b, &s); err != nil {
		return nil, fmt.Errorf("%s: %w", stampFile, err)
	}
	if s.Key.Schema != stampV || s.Program == "" || !filepath.IsLocal(filepath.FromSlash(s.Program)) {
		return nil, fmt.Errorf("%s: not a build record this wizard reads", stampFile)
	}
	return &s, nil
}

// writeStamp writes build.json through a temporary file, so the launcher
// never sees half of it: RecompLauncher's done marker is written last.
func writeStamp(data string, s *stamp) error {
	b, err := json.MarshalIndent(s, "", "  ")
	if err != nil {
		return err
	}
	tmp := filepath.Join(data, stampFile+".partial")
	if err := os.WriteFile(tmp, append(b, '\n'), 0o644); err != nil {
		return err
	}
	return os.Rename(tmp, filepath.Join(data, stampFile))
}

// dataEnv is the variable that moves the game's data folder: the config's,
// else the CLI's default for [data] dir_env (APP upper-cased, _DATA_DIR).
func dataEnv(cfg *gamecfg.Config) string {
	if cfg.DataEnv != "" {
		return cfg.DataEnv
	}
	return regexp.MustCompile(`[^A-Z0-9_]`).ReplaceAllString(strings.ToUpper(cfg.Game.App), "_") + "_DATA_DIR"
}

// program is the file --play starts, under game/: the Windows launcher
// (it sets the game's environment from the data variable) or the macOS
// app's launcher script.
func program(cfg *gamecfg.Config, target string) string {
	if target == "macos" {
		a := cfg.Game.App
		return a + ".app/Contents/MacOS/" + a
	}
	return cfg.Game.App + ".exe"
}

// built is what the package step's kept stage holds that --play starts:
// the Windows payload (the installer's own files) or the macOS app.
func built(cfg *gamecfg.Config, out, target string) string {
	stage := filepath.Join(out, ".stage-"+target)
	if target == "macos" {
		return filepath.Join(stage, "dmg", cfg.Game.App+".app")
	}
	return filepath.Join(stage, "payload")
}

// archiveExts are the archives a player may give instead of what is in
// them: the CLI reads a disc image or a folder only.
var archiveExts = []string{".7z", ".zip", ".rar", ".tar", ".gz"}

// discProblem is the check before the CLI's own: the reason the player
// reads, or "" when the path may be a disc.
func discProblem(p string) string {
	st, err := os.Stat(p)
	if err != nil {
		return "nothing is at " + p
	}
	if st.IsDir() {
		if _, err := os.Stat(filepath.Join(p, "default.xbe")); err != nil {
			return filepath.Base(p) + " holds no default.xbe: choose the disc image or the folder the disc was copied to"
		}
		return ""
	}
	low := strings.ToLower(p)
	for _, e := range archiveExts {
		if strings.HasSuffix(low, e) {
			return filepath.Base(p) + " is a compressed archive: unpack it, then choose the disc image or the folder inside"
		}
	}
	return ""
}

// discHash identifies the disc for the stamp: an image's sha256, or for a
// folder the sha256 of its sorted file list (path and size) with
// default.xbe's own sha256, which a copy of another disc cannot share.
func discHash(p string) (string, error) {
	st, err := os.Stat(p)
	if err != nil {
		return "", err
	}
	h := sha256.New()
	if !st.IsDir() {
		f, err := os.Open(p)
		if err != nil {
			return "", err
		}
		defer f.Close()
		if _, err := io.Copy(h, f); err != nil {
			return "", err
		}
		return hex.EncodeToString(h.Sum(nil)), nil
	}
	var lines []string
	err = filepath.WalkDir(p, func(q string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		i, err := d.Info()
		if err != nil {
			return err
		}
		rel, _ := filepath.Rel(p, q)
		lines = append(lines, fmt.Sprintf("%s\x00%d", filepath.ToSlash(rel), i.Size()))
		return nil
	})
	if err != nil {
		return "", err
	}
	slices.Sort(lines)
	for _, l := range lines {
		fmt.Fprintln(h, l)
	}
	x, err := os.ReadFile(filepath.Join(p, "default.xbe"))
	if err != nil {
		return "", err
	}
	xs := sha256.Sum256(x)
	h.Write(xs[:])
	return hex.EncodeToString(h.Sum(nil)), nil
}

// cliRefusal reads `import DISC --check`'s failure: the CLI's last
// "<slug>: message" line, or "" when the failure is not about the disc (no
// game files imported yet to compare with, or files that differ, which
// the build's own import replaces).
func cliRefusal(slug string, out []byte, err error) string {
	if err == nil || bytes.Contains(out, []byte("differences")) {
		return ""
	}
	msg := err.Error()
	if i := strings.LastIndex(msg, slug+": "); i >= 0 {
		msg = msg[i+len(slug)+2:]
	}
	msg = strings.TrimSpace(msg)
	if strings.Contains(msg, "to check against") || strings.HasPrefix(msg, "refused:") {
		return ""
	}
	return msg
}

// prepare is --prepare: the window's fresh build with every option at its
// default, for the host's own target, then the result unpacked into
// {data}/game and build.json written. Exit 0 when the game is ready (or
// was already), 1 with a wrong-input line when the disc is not the game,
// 1 with the error last otherwise.
func prepare(w io.Writer, cfg *gamecfg.Config, pins *fetch.Pins, f flags) int {
	rep := &reporter{w: w, every: time.Minute}
	stop := make(chan struct{})
	defer close(stop)
	go rep.beat(stop)
	fail := func(err error) int {
		msg := oneLine(err.Error(), "the build stopped")
		// The window offers the fix as a button; here it is part of the line
		// (on macOS with no Command Line Tools, xcode-select --install).
		var need *screens.NeedError
		if errors.As(err, &need) && need.Action.Command != "" {
			msg += " Run: " + need.Action.Command
		}
		rep.line("error: " + msg)
		return 1
	}
	wrong := func(reason string) int {
		rep.raw(wrongInputLine("game", reason))
		return 1
	}
	target, err := hostTarget()
	if err != nil {
		return fail(err)
	}
	data, err := filepath.Abs(f.data)
	if err != nil {
		return fail(err)
	}
	disc, err := filepath.Abs(strings.TrimSpace(f.disc))
	if err != nil {
		return fail(err)
	}
	rep.progress(0, "Checking the disc")
	if why := discProblem(disc); why != "" {
		return wrong(why)
	}
	if err := os.MkdirAll(data, 0o755); err != nil {
		return fail(err)
	}
	st, key, err := launchBuild(cfg, target, disc)
	if err != nil {
		return fail(err)
	}
	prog := program(cfg, target)
	game := filepath.Join(data, "game")
	if old, err := readStamp(data); err == nil && equalKey(old.Key, key) && old.Program == prog {
		if _, err := os.Stat(filepath.Join(game, filepath.FromSlash(prog))); err == nil {
			rep.progress(1, "Already built")
			return 0
		}
	}
	root := workDir(data)
	out := filepath.Join(root, "out")
	if target == "windows" {
		// screens.Prepare clones into root/src.
		if err := winPathProblem(filepath.Join(root, "src")); err != nil {
			return fail(err)
		}
	}
	ctx := context.Background()
	rep.progress(0.02, "Getting the build tools")
	env, err := prepareEnv(ctx, cfg, pins, root, rep.line, func(done, total int) {
		rep.progress(0.02+0.08*float64(done)/float64(max(total, 1)), "Getting the build tools")
	})
	if err != nil {
		return fail(err)
	}
	rep.progress(0.1, "Checking the build tools")
	doc, err := env.Runner.Doctor(ctx, screens.LogWriter(rep.line))
	if err != nil {
		return fail(err)
	}
	if ok, why := doc.Target(target); !ok {
		return fail(fmt.Errorf("%s cannot be built here: %s", target, strings.Join(why, "; ")))
	}
	rep.progress(0.12, "Checking the disc")
	b, err := env.Runner.Output(ctx, screens.LogWriter(rep.line), "import", disc, "--check")
	if why := cliRefusal(cfg.Game.Slug, b, err); why != "" {
		return wrong(why)
	}
	// The marker goes before the build: from here until the end, the
	// launcher reads the game as not built. A disc refused above leaves
	// the last build as it was.
	if err := os.Remove(filepath.Join(data, stampFile)); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return fail(err)
	}
	seed := ""
	if st.Seed() != "" {
		seed = screens.SeedPath(root)
		if err := os.WriteFile(seed, []byte(st.Seed()), 0o644); err != nil {
			return fail(err)
		}
	}
	steps := st.Steps(seed, out)
	for i, s := range steps {
		if len(s) > 0 && s[0] == "package" {
			// The stage holds the files the bundle wraps: kept, it is
			// unpacked into game/ below, with no installer run.
			s = append(slices.Clone(s), "--keep-stage")
		}
		var p runner.Progress
		err := runStep(ctx, env.Runner, s, rep.line, &p, func() {
			stage := "Building"
			if p.Stage != "" {
				stage += ": " + p.Stage
			}
			rep.progress(buildFraction(i, len(steps), p.Fraction()), stage)
		})
		if err != nil {
			return fail(err)
		}
	}
	rep.progress(0.96, "Unpacking the game")
	if err := unpack(cfg, out, target, game, prog); err != nil {
		return fail(err)
	}
	// The bundle (an installer or a disk image) and the rest of the stage
	// are not used: game/ is the game.
	if err := os.RemoveAll(out); err != nil {
		rep.line("warning: could not remove " + out + ": " + err.Error())
	}
	if err := os.MkdirAll(filepath.Join(data, "saves"), 0o755); err != nil {
		return fail(err)
	}
	s := &stamp{Key: key, Wizard: version, Program: prog, DataEnv: dataEnv(cfg),
		Built: time.Now().UTC().Format(time.RFC3339)}
	if err := writeStamp(data, s); err != nil {
		return fail(err)
	}
	rep.progress(1, "Ready")
	return 0
}

// unpack moves the package step's kept stage into game: the Windows
// payload becomes game/ itself, the macOS app goes inside it.
func unpack(cfg *gamecfg.Config, out, target, game, prog string) error {
	if err := os.RemoveAll(game); err != nil {
		return err
	}
	src := built(cfg, out, target)
	dst := game
	if target == "macos" {
		if err := os.MkdirAll(game, 0o755); err != nil {
			return err
		}
		dst = filepath.Join(game, filepath.Base(src))
	}
	if err := os.Rename(src, dst); err != nil {
		return fmt.Errorf("cannot move the build into %s: %w", game, err)
	}
	if _, err := os.Stat(filepath.Join(game, filepath.FromSlash(prog))); err != nil {
		return fmt.Errorf("the build holds no %s", prog)
	}
	return nil
}

// launchBuild is the build --prepare runs (the window's fresh build, every
// option at its default, the one target) and its stamp key.
func launchBuild(cfg *gamecfg.Config, target, disc string) (*model.State, stampKey, error) {
	sum, err := discHash(disc)
	if err != nil {
		return nil, stampKey{}, fmt.Errorf("cannot read %s: %w", disc, err)
	}
	st := model.New(cfg, target)
	st.Path = model.PathFresh
	st.Dump = disc
	st.SetTargets([]string{target})
	key := stampKey{
		Schema: stampV, Game: cfg.Game.Slug, Release: cfg.Release.Tag, Commit: cfg.Release.Commit,
		CLI: cfg.CLI, Toolkit: cfg.Toolkit, Target: target, Disc: sum, Flags: st.Flags(), Seed: st.Seed(),
	}
	if key.Flags == nil {
		key.Flags = []string{}
	}
	return st, key, nil
}

func equalKey(a, b stampKey) bool {
	x, _ := json.Marshal(a)
	y, _ := json.Marshal(b)
	return bytes.Equal(x, y)
}

// play is --play: the program --prepare built, with the game's data
// folder at {data}/saves. The game takes the wizard's place (launch), so
// the launcher sees the game end with its own code.
func play(stderr io.Writer, cfg *gamecfg.Config, f flags) int {
	data, err := filepath.Abs(f.data)
	if err != nil {
		fmt.Fprintln(stderr, "wizard:", err)
		return 1
	}
	s, err := readStamp(data)
	if err != nil {
		fmt.Fprintf(stderr, "wizard: nothing built in %s (run --prepare first): %v\n", data, err)
		return 1
	}
	exe := filepath.Join(data, "game", filepath.FromSlash(s.Program))
	saves := filepath.Join(data, "saves")
	if err := os.MkdirAll(saves, 0o755); err != nil {
		fmt.Fprintln(stderr, "wizard:", err)
		return 1
	}
	envName := s.DataEnv
	if envName == "" {
		envName = dataEnv(cfg)
	}
	return launch(stderr, exe, append(os.Environ(), envName+"="+saves))
}

// launch starts the game for --play and returns the wizard's exit code:
// on Unix the game replaces the wizard (exec), so its code and the
// signals sent to it are the launcher's own; on Windows the wizard waits
// in a job that kills the game with it. The tests use runGame.
var launch = startGame

// runGame runs exe in its folder with env and waits for it.
func runGame(stderr io.Writer, exe string, env []string) int {
	cmd := exec.Command(exe)
	cmd.Dir = filepath.Dir(exe)
	cmd.Env = env
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	if err := cmd.Run(); err != nil {
		var ee *exec.ExitError
		if errors.As(err, &ee) {
			return gameCode(ee.ProcessState)
		}
		fmt.Fprintln(stderr, "wizard:", err)
		return 1
	}
	return 0
}

// gameCode is the wizard's exit code for the game's end: the game's own,
// or 128 plus the signal that killed it, as a shell reports it (Go's
// ExitCode says -1, which a launcher would read as 255).
func gameCode(ps *os.ProcessState) int {
	if ws, ok := ps.Sys().(syscall.WaitStatus); ok && ws.Signaled() {
		return 128 + int(ws.Signal())
	}
	return ps.ExitCode()
}
