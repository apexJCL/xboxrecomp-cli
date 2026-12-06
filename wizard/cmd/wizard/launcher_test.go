package main

import (
	"bytes"
	"errors"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"

	"wizard/internal/gamecfg"
)

func TestLauncherFlags(t *testing.T) {
	var b strings.Builder
	f, err := parse([]string{"--prepare", "--game=/discs/BLiNX 2.iso", "--data", "/d"}, &b)
	if err != nil || !f.prepare || f.disc != "/discs/BLiNX 2.iso" || f.game != "" || f.data != "/d" {
		t.Fatalf("%+v %v", f, err)
	}
	f, err = parse([]string{"--play", "--data", "/d", "--no-update-check"}, &b)
	if err != nil || !f.play || !f.noUpdate || f.data != "/d" {
		t.Fatalf("%+v %v", f, err)
	}
	for _, bad := range [][]string{
		{"--prepare", "--data", "/d"},
		{"--prepare", "--game", "/x"},
		{"--play"},
		{"--play", "--data", "/d", "--game", "/x"},
		{"--prepare", "--play", "--game", "/x", "--data", "/d"},
		{"--prepare", "--game", "/x", "--data", "/d", "--headless"},
		{"--prepare", "--game", "/x", "--data", "/d", "--source", "/s"},
		{"--data", "/d"},
	} {
		if _, err := parse(bad, &b); err == nil {
			t.Errorf("%q parsed", bad)
		}
	}
	// The launcher's flags stay out of the player's usage text.
	var out, errb bytes.Buffer
	run([]string{"--help"}, &out, &errb)
	if strings.Contains(errb.String(), "prepare") || strings.Contains(errb.String(), "-data") {
		t.Fatal(errb.String())
	}
}

func TestProgressLine(t *testing.T) {
	for _, c := range []struct {
		f     float64
		stage string
		want  string
	}{
		{0, "Checking the disc", "progress 0 Checking the disc"},
		{1, "Already built", "progress 1 Already built"},
		{0.125, "Building: build", "progress 0.125 Building: build"},
		{1.0 / 3, "x", "progress 0.333 x"},
		{0.5, "", "progress 0.5 Working"},
		{-0.2, "a\nb\r\n  c", "progress 0 a b c"},
		{1.7, "y", "progress 1 y"},
	} {
		if got := progressLine(c.f, c.stage); got != c.want {
			t.Errorf("%v %q: %q, want %q", c.f, c.stage, got, c.want)
		}
	}
	if got := wrongInputLine("game", "this is \"X\"\n(0x1), not BLiNX 2"); got != `wrong-input game this is "X" (0x1), not BLiNX 2` {
		t.Fatal(got)
	}
}

// syncBuf is a bytes.Buffer the reporter's heartbeat and the test share.
type syncBuf struct {
	mu sync.Mutex
	b  bytes.Buffer
}

func (s *syncBuf) Write(p []byte) (int, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.b.Write(p)
}

func (s *syncBuf) String() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.b.String()
}

func TestReporter(t *testing.T) {
	var buf syncBuf
	r := &reporter{w: &buf, every: 60 * time.Millisecond}
	r.progress(0.1, "Building")
	r.progress(0.1, "Building") // the same line again at once: dropped
	r.line("progress 2 from the CLI")
	r.line("plain")
	if got := buf.String(); got != "progress 0.1 Building\n  progress 2 from the CLI\nplain\n" {
		t.Fatalf("%q", got)
	}
	stop := make(chan struct{})
	done := make(chan struct{})
	go func() { r.beat(stop); close(done) }()
	deadline := time.Now().Add(5 * time.Second)
	for strings.Count(buf.String(), "progress 0.1 Building\n") < 2 && time.Now().Before(deadline) {
		time.Sleep(10 * time.Millisecond)
	}
	close(stop)
	<-done
	if strings.Count(buf.String(), "progress 0.1 Building\n") < 2 {
		t.Fatalf("no heartbeat: %q", buf.String())
	}
}

func TestCliRefusal(t *testing.T) {
	e := func(s string) error { return errors.New("blinx2 import /d --check: exit status 1: " + s) }
	for _, c := range []struct {
		out  string
		err  error
		want string
	}{
		{"", nil, ""},
		{"", e(`blinx2: /d: this is "Halo" (0x4D530004), not BLiNX 2 (0x54510016)`), `/d: this is "Halo" (0x4D530004), not BLiNX 2 (0x54510016)`},
		{"", e("blinx2: /d is not an Xbox disc image"), "/d is not an Xbox disc image"},
		{"", e("blinx2: no game_files/ to check against"), ""},
		{"check: 3 differences\n", e(""), ""},
	} {
		if got := cliRefusal("blinx2", []byte(c.out), c.err); got != c.want {
			t.Errorf("%v: %q, want %q", c.err, got, c.want)
		}
	}
}

func TestDisc(t *testing.T) {
	d := t.TempDir()
	if why := discProblem(filepath.Join(d, "nope.iso")); !strings.Contains(why, "nothing is at") {
		t.Fatal(why)
	}
	arc := filepath.Join(d, "game.7z")
	os.WriteFile(arc, []byte("x"), 0o644)
	if why := discProblem(arc); !strings.Contains(why, "compressed archive") {
		t.Fatal(why)
	}
	folder := filepath.Join(d, "copy")
	os.MkdirAll(filepath.Join(folder, "media"), 0o755)
	if why := discProblem(folder); !strings.Contains(why, "no default.xbe") {
		t.Fatal(why)
	}
	os.WriteFile(filepath.Join(folder, "default.xbe"), []byte("XBEH"), 0o644)
	os.WriteFile(filepath.Join(folder, "media", "a.bin"), []byte("aa"), 0o644)
	if why := discProblem(folder); why != "" {
		t.Fatal(why)
	}
	h1, err := discHash(folder)
	if err != nil || len(h1) != 64 {
		t.Fatal(h1, err)
	}
	// Another disc's default.xbe, same names and sizes: another hash.
	os.WriteFile(filepath.Join(folder, "default.xbe"), []byte("XBEh"), 0o644)
	if h2, _ := discHash(folder); h2 == h1 {
		t.Fatal("default.xbe's bytes are not in the hash")
	}
	if h, _ := discHash(arc); h != "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881" {
		t.Fatal(h)
	}
}

// A rerun whose stamp matches prints "progress 1 Already built" and
// touches nothing; a wrong disc prints wrong-input with exit 1.
func TestPrepareStamp(t *testing.T) {
	target, err := launcherTarget()
	if err != nil {
		t.Skip(err)
	}
	t.Setenv("HOME", t.TempDir())
	b, err := os.ReadFile(sampleCfg)
	if err != nil {
		t.Fatal(err)
	}
	cfg, err := gamecfg.Parse(b)
	if err != nil {
		t.Fatal(err)
	}
	disc := filepath.Join(t.TempDir(), "BLiNX 2.iso")
	os.WriteFile(disc, []byte("not really a disc"), 0o644)
	data := t.TempDir()
	_, key, err := launchBuild(cfg, target, disc)
	if err != nil {
		t.Fatal(err)
	}
	prog := program(cfg, target)
	exe := filepath.Join(data, "game", filepath.FromSlash(prog))
	os.MkdirAll(filepath.Dir(exe), 0o755)
	os.WriteFile(exe, nil, 0o755)
	if err := writeStamp(data, &stamp{Key: key, Program: prog, DataEnv: "BLINX2_DATA_DIR"}); err != nil {
		t.Fatal(err)
	}
	var out, errb bytes.Buffer
	rc := run([]string{"--prepare", "--config", sampleCfg, "--game=" + disc, "--data", data}, &out, &errb)
	if rc != 0 || out.String() != "progress 0 Checking the disc\nprogress 1 Already built\n" {
		t.Fatalf("rc %d: %q %q", rc, out.String(), errb.String())
	}

	out.Reset()
	rc = run([]string{"--prepare", "--config", sampleCfg, "--game", disc + ".zip", "--data", data}, &out, &errb)
	lines := strings.Split(strings.TrimSpace(out.String()), "\n")
	if rc != 1 || !strings.HasPrefix(lines[len(lines)-1], "wrong-input game nothing is at ") {
		t.Fatalf("rc %d: %q", rc, out.String())
	}
	if _, err := os.Stat(filepath.Join(data, stampFile)); err != nil {
		t.Fatal("a refused disc removed the last build's stamp")
	}
}

// --play starts the program with the data variable at {data}/saves and
// returns its exit code. The test waits for it (runGame); TestPlayExec
// covers the exec.
func TestPlay(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("the stand-in program is a shell script")
	}
	defer func(l func(io.Writer, string, []string) int) { launch = l }(launch)
	launch = runGame
	data := filepath.Join(t.TempDir(), "Recomp Launcher", "BLiNX 2")
	var out, errb bytes.Buffer
	if rc := run([]string{"--play", "--config", sampleCfg, "--data", data}, &out, &errb); rc != 1 ||
		!strings.Contains(errb.String(), "run --prepare first") {
		t.Fatalf("rc %d: %s", rc, errb.String())
	}
	seen := standInGame(t, data, "exit 3")
	if rc := run([]string{"--play", "--config", sampleCfg, "--data", data, "--no-update-check"}, &out, &errb); rc != 3 {
		t.Fatalf("rc %d: %s", rc, errb.String())
	}
	b, _ := os.ReadFile(seen)
	if string(b) != filepath.Join(data, "saves") {
		t.Fatalf("%q", b)
	}
}

// standInGame is a built game in data whose program writes the data
// variable to the returned file, then runs tail.
func standInGame(t *testing.T, data, tail string) string {
	t.Helper()
	prog := "BLiNX2.app/Contents/MacOS/BLiNX2"
	exe := filepath.Join(data, "game", filepath.FromSlash(prog))
	os.MkdirAll(filepath.Dir(exe), 0o755)
	seen := filepath.Join(data, "seen")
	os.WriteFile(exe, []byte("#!/bin/sh\nprintf %s \"$BLINX2_DATA_DIR\" > '"+seen+"'\n"+tail+"\n"), 0o755)
	if err := writeStamp(data, &stamp{Key: stampKey{Schema: stampV}, Program: prog, DataEnv: "BLINX2_DATA_DIR"}); err != nil {
		t.Fatal(err)
	}
	return seen
}

// A game killed by a signal ends the step with 128 plus the signal, as a
// shell reports it, not Go's -1 (255).
func TestGameCodeSignal(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("no signals on Windows")
	}
	data := filepath.Join(t.TempDir(), "d")
	standInGame(t, data, "kill -TERM $$")
	var errb bytes.Buffer
	exe := filepath.Join(data, "game", "BLiNX2.app", "Contents", "MacOS", "BLiNX2")
	if rc := runGame(&errb, exe, os.Environ()); rc != 128+15 {
		t.Fatalf("rc %d: %s", rc, errb.String())
	}
}

// --play on Unix execs the game: the wizard's process becomes the game,
// so its exit code is the game's. A copy of the test binary stands in
// for the wizard.
func TestPlayExec(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("Windows waits for the game in a job instead")
	}
	if data := os.Getenv("WIZARD_TEST_PLAY_DATA"); data != "" {
		var out bytes.Buffer
		os.Exit(100 + run([]string{"--play", "--config", sampleCfg, "--data", data}, &out, os.Stderr))
	}
	data := filepath.Join(t.TempDir(), "with spaces")
	seen := standInGame(t, data, "[ \"$(pwd -P)\" = \"$(cd \"$(dirname \"$0\")\" && pwd -P)\" ] || exit 9\nexit 7")
	cmd := exec.Command(os.Args[0], "-test.run=^TestPlayExec$")
	cmd.Env = append(os.Environ(), "WIZARD_TEST_PLAY_DATA="+data)
	b, err := cmd.CombinedOutput()
	var ee *exec.ExitError
	if !errors.As(err, &ee) || ee.ExitCode() != 7 {
		t.Fatalf("%v: %s", err, b)
	}
	if got, _ := os.ReadFile(seen); string(got) != filepath.Join(data, "saves") {
		t.Fatalf("%q", got)
	}
}

func TestWinPathProblem(t *testing.T) {
	short := `D:\Games\RecompLauncher\games\blinx2\cache\work\src`
	if err := winPathProblem(short); err != nil {
		t.Fatal(err)
	}
	at := strings.Repeat("x", winMaxPath-buildDepth)
	if err := winPathProblem(at); err != nil {
		t.Fatal(err)
	}
	err := winPathProblem(at + "x")
	if err == nil || !strings.Contains(err.Error(), "move the game's folder to a shorter path") {
		t.Fatal(err)
	}
	// Windows counts UTF-16 units: a character outside the BMP is two.
	if winPathProblem(strings.Repeat("x", winMaxPath-buildDepth-1)+"\U0001F3AE") == nil {
		t.Fatal("an emoji counted as one unit")
	}
}

func TestBuildFraction(t *testing.T) {
	for _, c := range []struct {
		i, n int
		f    float64
		want string
	}{
		{0, 1, 0, "progress 0.13 x"},
		{0, 1, 1, "progress 0.95 x"},
		{0, 2, 0.5, "progress 0.335 x"},
		{1, 2, 0, "progress 0.54 x"},
		{0, 0, 0, "progress 0.13 x"},
	} {
		if got := progressLine(buildFraction(c.i, c.n, c.f), "x"); got != c.want {
			t.Errorf("%+v: %q", c, got)
		}
	}
}

func TestDataEnv(t *testing.T) {
	if got := dataEnv(&gamecfg.Config{DataEnv: "X_DIR"}); got != "X_DIR" {
		t.Fatal(got)
	}
	if got := dataEnv(&gamecfg.Config{Game: gamecfg.Game{App: "Blinx-2"}}); got != "BLINX_2_DATA_DIR" {
		t.Fatal(got)
	}
}
