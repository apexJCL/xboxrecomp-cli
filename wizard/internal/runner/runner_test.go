package runner

import (
	"bufio"
	"context"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"testing"
	"testing/iotest"
	"time"
)

func TestCommandDeveloperMode(t *testing.T) {
	game := t.TempDir()
	os.WriteFile(filepath.Join(game, "game.toml"), []byte("schema = 1\n\n[game]\nname = \"X\"\nslug = \"xgame\"\n\n[cli]\nslug = \"not-this\"\n"), 0o644)
	slug, err := SlugOf(game)
	if err != nil || slug != "xgame" {
		t.Fatalf("%q %v", slug, err)
	}
	r := Runner{UV: "/t/uv", Game: game, Slug: slug}
	got := r.Command("wizard", "config", "--json", "--dev")
	want := []string{"/t/uv", "run", "--no-project", "--quiet", "--python", "3.12", "python",
		filepath.Join(game, "xgame.py"), "wizard", "config", "--json", "--dev"}
	if !slices.Equal(got, want) {
		t.Fatalf("%q", got)
	}
	if d := Display("xgame", []string{"package", "macos", "--dump", "/a b/c.iso"}); d != `./xgame package macos --dump "/a b/c.iso"` {
		t.Fatal(d)
	}
}

func TestAppendPath(t *testing.T) {
	sep := string(os.PathListSeparator)
	brew := "/opt/homebrew/bin"
	// launchd's PATH, as a Finder launch has it: brew's bin goes last.
	got := AppendPath([]string{"HOME=/h", "PATH=/usr/bin" + sep + "/bin"}, brew)
	if !slices.Equal(got, []string{"HOME=/h", "PATH=/usr/bin" + sep + "/bin" + sep + brew}) {
		t.Fatal(got)
	}
	// A shell's PATH that has it already keeps its order.
	in := []string{"PATH=" + brew + sep + "/usr/bin"}
	if got := AppendPath(in, brew); !slices.Equal(got, in) {
		t.Fatal(got)
	}
	if got := AppendPath([]string{"HOME=/h"}, brew); !slices.Equal(got, []string{"HOME=/h", "PATH=" + brew}) {
		t.Fatal(got)
	}
	if got := AppendPath([]string{"PATH="}, brew); !slices.Equal(got, []string{"PATH=" + brew}) {
		t.Fatal(got)
	}
}

func TestEnviron(t *testing.T) {
	tools := filepath.Join("r", "tools")
	env := Environ([]string{"PATH=/usr/bin", "VIRTUAL_ENV=/v", "HOME=/h", "UV_CACHE_DIR=/elsewhere", "PYTHONUTF8=0"}, tools, "/r/tools/uv", "/r/tools/git/cmd")
	sep := string(os.PathListSeparator)
	if !slices.Contains(env, "PATH=/r/tools/uv"+sep+"/r/tools/git/cmd"+sep+"/usr/bin") {
		t.Fatal(env)
	}
	if slices.Contains(env, "VIRTUAL_ENV=/v") || !slices.Contains(env, "HOME=/h") || !slices.Contains(env, "PYTHONUNBUFFERED=1") {
		t.Fatal(env)
	}
	// uv's cache and Pythons live under the install folder, so removing
	// that folder removes everything the wizard put on the machine.
	for _, kv := range []string{"UV_CACHE_DIR=" + filepath.Join(tools, "uv-cache"),
		"UV_PYTHON_INSTALL_DIR=" + filepath.Join(tools, "python"), "UV_PYTHON_INSTALL_BIN=0", "UV_NO_MODIFY_PATH=1"} {
		if !slices.Contains(env, kv) {
			t.Fatalf("no %s in %q", kv, env)
		}
	}
	if slices.Contains(env, "UV_CACHE_DIR=/elsewhere") {
		t.Fatal(env)
	}
	// UTF-8 mode, whatever the player's shell says: Windows text files
	// are cp1252 otherwise.
	if !slices.Contains(env, "PYTHONUTF8=1") || slices.Contains(env, "PYTHONUTF8=0") {
		t.Fatal(env)
	}
	if long := slices.Contains(env, "GIT_CONFIG_KEY_0=core.longpaths"); long != (runtime.GOOS == "windows") {
		t.Fatalf("core.longpaths %v on %s", long, runtime.GOOS)
	}
	if env := Environ([]string{"PATH=/usr/bin"}, ""); slices.ContainsFunc(env, func(kv string) bool { return strings.HasPrefix(kv, "UV_CACHE_DIR=") }) {
		t.Fatal(env)
	}
}

// doctor --json exits non-zero on CLIs older than the fix while still
// printing the whole report; the wizard reads the report either way.
func TestDoctorExitOneWithReport(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("the fake uv is a shell script")
	}
	dir := t.TempDir()
	sample, err := filepath.Abs("testdata/doctor.json")
	if err != nil {
		t.Fatal(err)
	}
	uv := filepath.Join(dir, "uv")
	script := "#!/bin/sh\ncat '" + sample + "'\necho 'blinx2: not set up' >&2\nexit 1\n"
	if err := os.WriteFile(uv, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	r := Runner{UV: uv, Game: dir, Slug: "xgame", Env: Environ(os.Environ(), "")}
	d, err := r.Doctor(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	if d.Host.OS != "macos" || len(d.Lines) == 0 {
		t.Fatalf("%+v", d)
	}
	// Exit 1 with no report is still an error.
	os.WriteFile(uv, []byte("#!/bin/sh\necho boom >&2\nexit 1\n"), 0o755)
	if _, err := r.Doctor(context.Background(), nil); err == nil || !strings.Contains(err.Error(), "boom") {
		t.Fatalf("got %v", err)
	}
}

func TestFirstJSONValue(t *testing.T) {
	b, err := os.ReadFile("testdata/doctor.json")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := ParseDoctor(append(b, []byte("\n{\"trailing\": 1}\n")...)); err != nil {
		t.Fatalf("a second value after the report broke the decode: %v", err)
	}
}

func TestDoctorSample(t *testing.T) {
	b, err := os.ReadFile("testdata/doctor.json")
	if err != nil {
		t.Fatal(err)
	}
	d, err := ParseDoctor(append([]byte("blinx2: a note on stdout\n"), b...))
	if err != nil {
		t.Fatal(err)
	}
	if d.Host.OS != "macos" || len(d.Lines) == 0 || d.Next == "" {
		t.Fatalf("%+v", d)
	}
	if ok, why := d.Target("macos"); !ok || len(why) != 0 {
		t.Fatalf("macos: %v %v", ok, why)
	}
	if ok, _ := d.Target("ps2"); ok {
		t.Fatal("unknown target")
	}
	if _, err := ParseDoctor([]byte(`{"lines": []}`)); err == nil {
		t.Fatal("a doctor without blockers is an older CLI")
	}
}

func TestActions(t *testing.T) {
	got := Actions([]string{
		"Command Line Tools: xcode-select --install",
		"Homebrew: brew install sdl3 openssl libepoxy",
		"makensis: brew install makensis",
		"makensis: sudo apt install nsis",
		"makensis: sudo pacman -S nsis   (or the AUR package)",
		"makensis: in a toolbox or distrobox: distrobox create -n x",
		"Homebrew: brew install sdl3 openssl libepoxy",
	})
	want := []Action{
		{"clt", "xcode-select --install"},
		{"brew", "brew install sdl3 openssl libepoxy"},
		{"brew", "brew install makensis"},
		{"sudo", "sudo apt install nsis"},
		{"sudo", "sudo pacman -S nsis"},
	}
	if !slices.Equal(got, want) {
		t.Fatalf("%q", got)
	}
}

func feedFile(t *testing.T, name string) (*Progress, []float64) {
	t.Helper()
	f, err := os.Open(filepath.Join("testdata", name))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	var p Progress
	var bars []float64
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		if p.Feed(sc.Text()) {
			bars = append(bars, p.Fraction())
		}
	}
	return &p, bars
}

func TestProgressSuccess(t *testing.T) {
	p, bars := feedFile(t, "package-plain.txt")
	if strings.Join(p.Steps, ",") != "import,setup,generate,build,package" || p.Total != 5 {
		t.Fatalf("steps %q", p.Steps)
	}
	if !strings.HasSuffix(p.Bundle, ".dmg") || p.Failed != "" {
		t.Fatalf("%+v", p)
	}
	for i := 1; i < len(bars); i++ {
		if bars[i] < bars[i-1] {
			t.Fatalf("the bar went back at %d: %v", i, bars)
		}
	}
	if bars[len(bars)-1] != 1 {
		t.Fatalf("the bar ends at %v", bars[len(bars)-1])
	}
}

func TestProgressFailure(t *testing.T) {
	p, _ := feedFile(t, "package-failed.txt")
	if p.Failed != "build steamos (build-pkg-steamos)" || !strings.HasSuffix(p.Log, ".log") || p.Bundle != "" {
		t.Fatalf("%+v", p)
	}
}

// The heartbeat (package/progress.py's plain mode) names the step's time
// and the tool's line; it never moves the bar.
func TestProgressHeartbeat(t *testing.T) {
	b, err := os.ReadFile(filepath.Join("testdata", "package-heartbeat.txt"))
	if err != nil {
		t.Fatal(err)
	}
	var p Progress
	bar := 0.0
	for _, line := range strings.Split(strings.TrimRight(string(b), "\n"), "\n") {
		pct, before := p.Pct, p.Fraction()
		p.Feed(line)
		if p.Fraction() < bar {
			t.Fatalf("the bar went back at %q", line)
		}
		bar = p.Fraction()
		if heartRE.MatchString(line) {
			if p.Pct != pct || p.Fraction() != before {
				t.Fatalf("a heartbeat moved the bar: %q", line)
			}
		}
		if strings.HasPrefix(line, "  recomp: 21%") && p.Pct != 21 {
			t.Fatalf("pct %d after %q", p.Pct, line)
		}
	}
	if p.Pct != 21 || p.StepElapsed != "1:40" || p.Tool != "[5500/26190] Translating a | b..." {
		t.Fatalf("%+v", p)
	}

	// A heartbeat with no tool line yet, and one that comes before any
	// begin line: the label is taken from it.
	var q Progress
	if !q.Feed("  recomp ... 1:02:03") || q.Label != "recomp" || q.StepElapsed != "1:02:03" || q.Tool != "" {
		t.Fatalf("%+v", q)
	}
	q.Feed("  recomp ... 1:02:23, under a minute left")
	if q.Tool != "" || q.StepElapsed != "1:02:23" {
		t.Fatalf("%+v", q)
	}
	// A begin line is not a heartbeat, and a new step forgets the old tool line.
	q.Feed("  recomp ... 1:02:43 | x")
	q.Feed("  build ...")
	if q.Label != "build" || q.Tool != "" || q.StepElapsed != "" {
		t.Fatalf("%+v", q)
	}
}

func TestStartStreamsAndCancels(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("a POSIX shell stands in for the bootstrap")
	}
	dir := t.TempDir()
	// A fake uv: the runner's line ends with the bootstrap path and the args.
	uv := filepath.Join(dir, "uv")
	os.WriteFile(uv, []byte("#!/bin/sh\nfor a; do last=$a; done\necho one\necho two >&2\nprintf 'three\\rfour\\n'\nprintf 'five\\r\\nsix\\r\\n'\n[ \"$last\" = wait ] && sleep 30\nexit 0\n"), 0o755)
	r := Runner{UV: uv, Game: dir, Slug: "g", Env: os.Environ()}
	var lines []string
	p, err := r.Start(context.Background(), nil, func(s string) { lines = append(lines, s) }, "x")
	if err != nil {
		t.Fatal(err)
	}
	if err := p.Wait(); err != nil {
		t.Fatal(err)
	}
	if strings.Join(lines, "|") != "one|two|three|four|five|six" {
		t.Fatalf("%q", lines)
	}
	p, err = r.Start(context.Background(), nil, func(string) {}, "wait")
	if err != nil {
		t.Fatal(err)
	}
	time.Sleep(200 * time.Millisecond)
	start := time.Now()
	p.Cancel()
	if err := p.Wait(); err == nil || time.Since(start) > 10*time.Second {
		t.Fatalf("cancel: %v after %v", err, time.Since(start))
	}
}

// A held command reads EOF once the wizard is gone, even when the wizard
// dies without stopping it: a helper process stands in for the wizard,
// starts the command and exits at once.
func TestStartHeldEndsWithTheWizard(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("a POSIX shell stands in for the bootstrap")
	}
	dir := t.TempDir()
	mark := filepath.Join(dir, "eof")
	uv := filepath.Join(dir, "uv")
	os.WriteFile(uv, []byte("#!/bin/sh\necho ready\ncat >/dev/null\necho eof > \"$HELD_MARK\"\n"), 0o755)
	cmd := exec.Command(os.Args[0], "-test.run=^TestHeldHelper$")
	cmd.Env = append(os.Environ(), "HELD_HELPER="+dir, "HELD_MARK="+mark)
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("helper: %v\n%s", err, out)
	}
	for end := time.Now().Add(10 * time.Second); time.Now().Before(end); time.Sleep(20 * time.Millisecond) {
		if _, err := os.Stat(mark); err == nil {
			return
		}
	}
	t.Fatal("the held command outlived the wizard")
}

// TestHeldHelper is the wizard of TestStartHeldEndsWithTheWizard: it
// starts the held command, sees it running, and exits without a stop.
func TestHeldHelper(t *testing.T) {
	dir := os.Getenv("HELD_HELPER")
	if dir == "" {
		t.Skip("run by TestStartHeldEndsWithTheWizard")
	}
	r := Runner{UV: filepath.Join(dir, "uv"), Game: dir, Slug: "g", Env: os.Environ()}
	ready := make(chan struct{}, 1)
	if _, err := r.StartHeld(context.Background(), nil, func(s string) {
		if s == "ready" {
			ready <- struct{}{}
		}
	}, "x"); err != nil {
		t.Fatal(err)
	}
	select {
	case <-ready:
	case <-time.After(10 * time.Second):
		t.Fatal("the held command did not start")
	}
	if _, err := os.Stat(os.Getenv("HELD_MARK")); err == nil {
		t.Fatal("the held command read EOF while the wizard runs")
	}
	os.Exit(0)
}

// Kill ends a command that ignores Cancel's SIGINT.
func TestKillAfterIgnoredCancel(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("Cancel is a kill on Windows")
	}
	dir := t.TempDir()
	uv := filepath.Join(dir, "uv")
	os.WriteFile(uv, []byte("#!/bin/sh\ntrap '' INT\necho ready\nsleep 30\n"), 0o755)
	r := Runner{UV: uv, Game: dir, Slug: "g", Env: os.Environ()}
	ready := make(chan struct{}, 1)
	p, err := r.Start(context.Background(), nil, func(s string) {
		if s == "ready" {
			ready <- struct{}{}
		}
	}, "x")
	if err != nil {
		t.Fatal(err)
	}
	<-ready
	p.Cancel()
	ended := make(chan struct{})
	go func() { p.Wait(); close(ended) }()
	select {
	case <-ended:
		t.Fatal("the command did not ignore SIGINT")
	case <-time.After(300 * time.Millisecond):
	}
	p.Kill()
	select {
	case <-ended:
	case <-time.After(10 * time.Second):
		t.Fatal("Kill did not end the command")
	}
}

// TestScanLines: "\r\n" is one end even when a read splits it, a lone "\r"
// still ends a progress line, and the last line needs no end.
func TestScanLines(t *testing.T) {
	text := "Traceback (most recent call last):\r\n  File \"x.py\"\r\n10%\r20%\nPermissionError: no\r\n\r\nlast"
	want := []string{"Traceback (most recent call last):", `  File "x.py"`, "10%", "20%", "PermissionError: no", "", "last"}
	for name, r := range map[string]io.Reader{
		"whole":       strings.NewReader(text),
		"byte a read": iotest.OneByteReader(strings.NewReader(text)),
	} {
		sc := bufio.NewScanner(r)
		sc.Split(ScanLines)
		var got []string
		for sc.Scan() {
			got = append(got, sc.Text())
		}
		if !slices.Equal(got, want) {
			t.Errorf("%s: %q", name, got)
		}
	}
	// A "\r" at the very end is a line end, not a wait.
	if n, tok, _ := ScanLines([]byte("a\r"), true); n != 2 || string(tok) != "a" {
		t.Errorf("\\r at EOF: %d %q", n, tok)
	}
	if n, tok, _ := ScanLines([]byte("a\r"), false); n != 0 || tok != nil {
		t.Errorf("\\r before more data: %d %q", n, tok)
	}
}

// wizard font --json: the report, a stray line before it, and the
// failures the Options page reads as "cannot tell".
func TestFont(t *testing.T) {
	f, err := ParseFont([]byte("uv: resolved\n{\"font\": \"PT Sans Narrow Bold\", \"found\": true, \"path\": \"/f.ttc\"}\n"))
	if err != nil || !f.Found || f.Font != "PT Sans Narrow Bold" || f.Path != "/f.ttc" {
		t.Fatalf("%+v %v", f, err)
	}
	if f, err := ParseFont([]byte(`{"font": "X", "found": false, "path": null}`)); err != nil || f.Found || f.Path != "" {
		t.Fatalf("missing: %+v %v", f, err)
	}
	for _, bad := range []string{"", "usage: blinx2 wizard {config,build,check}", `{"font": "", "found": false, "path": null}`} {
		if _, err := ParseFont([]byte(bad)); err == nil {
			t.Errorf("%q parsed", bad)
		}
	}
	if runtime.GOOS == "windows" {
		return // the fake uv is a shell script
	}
	dir := t.TempDir()
	uv := filepath.Join(dir, "uv")
	// A CLI pinned before the command: argparse refuses it with exit 2.
	os.WriteFile(uv, []byte("#!/bin/sh\necho \"invalid choice: 'font'\" >&2\nexit 2\n"), 0o755)
	r := Runner{UV: uv, Game: dir, Slug: "xgame", Env: Environ(os.Environ(), "")}
	if _, err := r.Font(context.Background(), nil); err == nil || !strings.Contains(err.Error(), "invalid choice") {
		t.Fatalf("an old CLI: %v", err)
	}
	os.WriteFile(uv, []byte("#!/bin/sh\necho '{\"font\": \"F\", \"found\": true, \"path\": \"/x\"}'\n"), 0o755)
	if f, err := r.Font(context.Background(), nil); err != nil || !f.Found {
		t.Fatalf("%+v %v", f, err)
	}
}

// TestParsePlanFixture reads a plan the CLI wrote (testdata/README): the
// contract test on the CLI side keeps its shape the CLI's.
func TestParsePlanFixture(t *testing.T) {
	b, err := os.ReadFile(filepath.Join("testdata", "plan-update.json"))
	if err != nil {
		t.Fatal(err)
	}
	p, err := ParsePlan(b)
	if err != nil {
		t.Fatal(err)
	}
	if len(p.Stages) == 0 || len(p.Bases) == 0 || p.Output == nil || p.Output.Kind != "patch" ||
		p.Output.Installed == nil || p.Output.Installed.Path == "" || p.Bases[0].GameFiles == nil ||
		p.Xbe == nil || p.Xbe.Verdict != "known" {
		t.Fatalf("%+v", p)
	}
	ran := false
	for _, s := range p.Stages {
		if s.Action == "run" && len(s.Why) > 0 {
			ran = true
		}
	}
	if !ran {
		t.Errorf("no stage runs with a reason: %+v", p.Stages)
	}
}

// The plan's xbe block: absent from an older CLI, parsed when there.
func TestPlanXbe(t *testing.T) {
	p, err := ParsePlan([]byte(`{"schema": 1, "stages": []}`))
	if err != nil || p.Xbe != nil || p.XbeRisk() != XbeFine {
		t.Fatalf("%+v %v", p, err)
	}
	p, err = ParsePlan([]byte(`{"schema": 1, "stages": [], "xbe": {"sha256": "ab", "verdict": "code",
		"sections": [".text", "D3D"], "note": "modded code"}}`))
	if err != nil || p.XbeRisk() != XbeCode || len(p.Xbe.Sections) != 2 {
		t.Fatalf("%+v %v", p, err)
	}
}

// The plan's textures block and a stage's estimate (D11): absent from an
// older CLI, parsed when there.
func TestPlanTextures(t *testing.T) {
	p, err := ParsePlan([]byte(`{"schema": 1, "stages": [{"stage": "build", "action": "run", "why": []}]}`))
	if err != nil || p.Textures != nil || p.Stages[0].EstimateS != nil {
		t.Fatalf("%+v %v", p, err)
	}
	p, err = ParsePlan([]byte(`{"schema": 1,
		"stages": [{"stage": "textures", "action": "run", "why": ["preset all, about 80 MB"], "estimate_s": 240.5}],
		"bases": [{"tweaks": {"hud_pack": null, "texture_pack": {"sha256": "ab", "scale": 2, "entries": 9}}}],
		"textures": {"basis": "archives", "config": {"path": "config/enhance-textures.toml", "sha256": "cd"},
			"presets": {"all": {"estimate_s": 240.5, "mb": 80, "unmeasured": []},
				"world": {"estimate_s": null, "mb": 60, "unmeasured": ["esrgan"]}}}}`))
	if err != nil {
		t.Fatal(err)
	}
	x := p.Textures
	if x == nil || x.Basis != "archives" || x.Config.Sha256 != "cd" || *x.Presets["all"].EstimateS != 240.5 ||
		x.Presets["world"].EstimateS != nil || x.Presets["world"].Unmeasured[0] != "esrgan" {
		t.Fatalf("%+v", x)
	}
	if *p.Stages[0].EstimateS != 240.5 || p.Bases[0].Tweaks.TexturePack.Entries != 9 {
		t.Fatalf("%+v", p)
	}
}

// XbeRisk: what the Summary asks about, from each verdict and the
// release fields; an older CLI's plan (no release fields) keeps asking
// only about modded code and unknown files.
func TestPlanXbeRisk(t *testing.T) {
	p, err := ParsePlan([]byte(`{"schema": 1, "stages": [], "xbe": {"sha256": "ab", "verdict": "code",
		"sections": [".text"], "note": "another release", "why": "", "release": "PAL, version 2",
		"region": 4, "version": 2, "reference_release": "NTSC-U, version 6", "other_release": true}}`))
	if err != nil || p.Xbe.Release != "PAL, version 2" || p.Xbe.ReferenceRelease != "NTSC-U, version 6" {
		t.Fatalf("%+v %v", p.Xbe, err)
	}
	for _, c := range []struct {
		verdict, why string
		other        bool
		want         string
	}{
		{"code", "", true, XbeRelease},
		{"data", "", true, XbeRelease},
		{"unknown", "", true, XbeRelease},
		{"unknown", "truncated", true, XbeUnknown},
		{"header", "", true, XbeFine},
		{"known", "", false, XbeFine},
		{"header", "", false, XbeFine},
		{"data", "", false, XbeFine},
		{"code", "", false, XbeCode},
		{"unknown", "", false, XbeUnknown},
		{"unknown", "truncated", false, XbeUnknown},
	} {
		p.Xbe.Verdict, p.Xbe.Why, p.Xbe.OtherRelease = c.verdict, c.why, c.other
		if got := p.XbeRisk(); got != c.want {
			t.Errorf("%s/%s other=%v: %q, want %q", c.verdict, c.why, c.other, got, c.want)
		}
	}
	if (*Plan)(nil).XbeRisk() != XbeFine || (&Plan{}).XbeRisk() != XbeFine {
		t.Error("no plan or no xbe asks")
	}
}

// resources: absent from an older CLI (nil), null values stay unknown.
func TestDoctorResources(t *testing.T) {
	b, err := os.ReadFile("testdata/doctor.json")
	if err != nil {
		t.Fatal(err)
	}
	d, err := ParseDoctor(b)
	if err != nil || d.Resources != nil {
		t.Fatalf("no resources: %+v %v", d.Resources, err)
	}
	b, err = os.ReadFile("testdata/doctor-lowmem.json")
	if err != nil {
		t.Fatal(err)
	}
	d, err = ParseDoctor(b)
	if err != nil {
		t.Fatal(err)
	}
	r := d.Resources
	if r == nil || r.Cores == nil || *r.Cores != 8 || r.MemAvailable == nil || *r.MemAvailable != 2<<30 ||
		r.Jobs != 1 || r.DiskNeed == nil || len(r.Warnings) != 2 || *r.GenJobSource != "game" {
		t.Fatalf("%+v", r)
	}
	d, err = ParseDoctor([]byte(`{"blockers": {}, "resources": {"cores": null, "mem_total": null,
		"mem_available": null, "disk_free": null, "disk_need": null, "jobs": 4, "gen_jobs": 4,
		"gen_job_bytes": 536870912, "gen_job_source": "estimate", "warnings": []}}`))
	if err != nil || d.Resources.Cores != nil || d.Resources.MemAvailable != nil || d.Resources.Jobs != 4 {
		t.Fatalf("nulls: %+v %v", d.Resources, err)
	}
}
