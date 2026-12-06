package main

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"testing"

	"wizard/internal/fetch"
	"wizard/internal/gamecfg"
	"wizard/internal/runner"
	"wizard/internal/screens"
)

// standInCLI is a fake uv for --prepare's build: the runner's command
// line ends with the bootstrap and the CLI's arguments. It logs each
// command (and whether build.json is there during package) to args.log,
// refuses the disc when a "refuse" file is beside it, fails the package
// step when a "fail" file is, and otherwise leaves the target's kept
// stage under --out.
const standInCLI = `#!/bin/sh
dir=$(dirname "$0")
shift 7
echo "$*" >> "$dir/args.log"
case $1 in
doctor) cat "$DOCTOR_JSON";;
import)
  [ "$3" = --check ] || exit 0
  if [ -f "$dir/refuse" ]; then
    echo "blinx2: $2: this is \"Halo\" (0x4D530004), not BLiNX 2 (0x54510016)" >&2
  else
    echo "blinx2: no game_files/ to check against" >&2
  fi
  exit 1;;
package)
  [ -e "$STAMP" ] && echo "stamp during the build" >> "$dir/args.log"
  tgt=$2; prev=
  for a; do [ "$prev" = --out ] && out=$a; prev=$a; done
  echo "plan: setup (toolkit), build (build), package ($tgt)"
  echo "== [1/3] setup =="
  echo "== [2/3] build =="
  echo "  compile: 50% (5/10)"
  [ -f "$dir/fail" ] && { echo "error: the link failed" >&2; exit 1; }
  echo "== [3/3] package =="
  if [ "$tgt" = macos ]; then
    p="$out/.stage-macos/dmg/BLiNX2.app/Contents/MacOS/BLiNX2"
  else
    p="$out/.stage-windows/payload/BLiNX2.exe"
  fi
  mkdir -p "$(dirname "$p")" && echo game > "$p"
  mkdir -p "$out/.stage-$tgt/other" && echo installer > "$out/BLiNX2-setup.bin";;
esac
`

type standIn struct {
	dir, data, disc string
}

// newStandIn swaps the host target and the tools step for the stand-in
// CLI; data and the disc have spaces in their paths.
func newStandIn(t *testing.T, target string) *standIn {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("the stand-in CLI is a shell script")
	}
	t.Setenv("HOME", t.TempDir())
	s := &standIn{dir: t.TempDir()}
	// The Windows path check measures data: the test's own temporary
	// folder is too deep on macOS, so data goes under a short one.
	short, err := os.MkdirTemp("/tmp", "wz")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.RemoveAll(short) })
	s.data = filepath.Join(short, "Recomp Launcher", "BLiNX 2")
	s.disc = filepath.Join(t.TempDir(), "my discs", "BLiNX 2.iso")
	os.MkdirAll(filepath.Dir(s.disc), 0o755)
	os.WriteFile(s.disc, []byte("a disc"), 0o644)
	uv := filepath.Join(s.dir, "uv")
	var doctor string
	if err := os.WriteFile(uv, []byte(standInCLI), 0o755); err != nil {
		t.Fatal(err)
	}
	doctor, err = filepath.Abs("../../internal/runner/testdata/doctor.json")
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("DOCTOR_JSON", doctor)
	t.Setenv("STAMP", filepath.Join(s.data, stampFile))
	oldT, oldE := hostTarget, prepareEnv
	t.Cleanup(func() { hostTarget, prepareEnv = oldT, oldE })
	hostTarget = func() (string, error) { return target, nil }
	prepareEnv = func(_ context.Context, cfg *gamecfg.Config, _ *fetch.Pins, root string,
		_ func(string), step func(done, total int)) (*screens.Env, error) {
		if root != workDir(s.data) {
			t.Errorf("work folder %s", root)
		}
		game := filepath.Join(root, "src")
		if err := os.MkdirAll(game, 0o755); err != nil {
			return nil, err
		}
		step(1, 2)
		step(2, 2)
		return &screens.Env{Root: root, Game: game,
			Runner: runner.Runner{UV: uv, Game: game, Slug: cfg.Game.Slug, Env: os.Environ()}}, nil
	}
	return s
}

func (s *standIn) prepare() (int, []string) {
	var out, errb bytes.Buffer
	rc := run([]string{"--prepare", "--config", sampleCfg, "--game=" + s.disc, "--data", s.data}, &out, &errb)
	return rc, strings.Split(strings.TrimSpace(out.String()), "\n")
}

func (s *standIn) log() string {
	b, _ := os.ReadFile(filepath.Join(s.dir, "args.log"))
	return string(b)
}

// progressOf is the fractions of the progress lines, in order.
func progressOf(t *testing.T, lines []string) []float64 {
	var fs []float64
	for _, l := range lines {
		if !strings.HasPrefix(l, "progress ") {
			continue
		}
		f, err := strconv.ParseFloat(strings.Fields(l)[1], 64)
		if err != nil {
			t.Fatalf("%q: %v", l, err)
		}
		fs = append(fs, f)
	}
	return fs
}

// A build for each target: the old stamp goes before the build, the
// package step keeps its stage, the stage becomes game/, build.json is
// written last, and the progress only moves forward.
func TestPrepareBuild(t *testing.T) {
	for _, c := range []struct{ target, prog string }{
		{"windows", "BLiNX2.exe"},
		{"macos", "BLiNX2.app/Contents/MacOS/BLiNX2"},
	} {
		t.Run(c.target, func(t *testing.T) {
			s := newStandIn(t, c.target)
			// A stamp from another disc: its key differs, so it is removed
			// before the build starts.
			os.MkdirAll(s.data, 0o755)
			writeStamp(s.data, &stamp{Key: stampKey{Schema: stampV, Disc: "another"}, Program: c.prog})
			rc, lines := s.prepare()
			if rc != 0 || lines[len(lines)-1] != "progress 1 Ready" {
				t.Fatalf("rc %d: %q", rc, lines)
			}
			log := s.log()
			if strings.Contains(log, "stamp during the build") {
				t.Fatal("build.json was there while the build ran")
			}
			var pkg string
			for _, l := range strings.Split(log, "\n") {
				if strings.HasPrefix(l, "package ") {
					pkg = l
				}
			}
			if !strings.HasPrefix(pkg, "package "+c.target+" ") || !strings.HasSuffix(pkg, " --keep-stage") {
				t.Fatalf("package line %q", pkg)
			}
			if b, err := os.ReadFile(filepath.Join(s.data, "game", filepath.FromSlash(c.prog))); err != nil || string(b) != "game\n" {
				t.Fatalf("%q %v", b, err)
			}
			if _, err := os.Stat(filepath.Join(workDir(s.data), "out")); err == nil {
				t.Fatal("the package output was kept")
			}
			if _, err := os.Stat(filepath.Join(s.data, "saves")); err != nil {
				t.Fatal(err)
			}
			st, err := readStamp(s.data)
			if err != nil || st.Program != c.prog || st.Key.Target != c.target || st.DataEnv != "BLINX2_DATA_DIR" {
				t.Fatalf("%+v %v", st, err)
			}
			fs := progressOf(t, lines)
			for i := 1; i < len(fs); i++ {
				if fs[i] < fs[i-1] {
					t.Fatalf("progress went back: %q", lines)
				}
			}
			// The package step's stage lines map into the build's span.
			steps := strings.Count(log, "\n") - 2 // less doctor and import --check
			want := progressLine(buildFraction(steps-1, steps, 1.0/3), "Building: build")
			if !strings.Contains(strings.Join(lines, "\n"), want) {
				t.Fatalf("no %q in %q", want, lines)
			}

			// A rerun with the same key has nothing to do.
			rc, lines = s.prepare()
			if rc != 0 || lines[len(lines)-1] != "progress 1 Already built" {
				t.Fatalf("rc %d: %q", rc, lines)
			}
		})
	}
}

// A failed build leaves no build.json: the launcher reads the game as
// not built.
func TestPrepareBuildFails(t *testing.T) {
	s := newStandIn(t, "macos")
	os.WriteFile(filepath.Join(s.dir, "fail"), nil, 0o644)
	os.MkdirAll(s.data, 0o755)
	writeStamp(s.data, &stamp{Key: stampKey{Schema: stampV, Disc: "another"}, Program: "x"})
	rc, lines := s.prepare()
	if rc != 1 || !strings.HasPrefix(lines[len(lines)-1], "error: ") {
		t.Fatalf("rc %d: %q", rc, lines)
	}
	if _, err := os.Stat(filepath.Join(s.data, stampFile)); err == nil {
		t.Fatal("build.json after a failed build")
	}
}

// The CLI's refusal of the disc ends the step with a wrong-input line and
// exit 1, and the last build stays as it was.
func TestPrepareCLIRefusal(t *testing.T) {
	s := newStandIn(t, "macos")
	os.WriteFile(filepath.Join(s.dir, "refuse"), nil, 0o644)
	os.MkdirAll(s.data, 0o755)
	writeStamp(s.data, &stamp{Key: stampKey{Schema: stampV, Disc: "another"}, Program: "x"})
	rc, lines := s.prepare()
	want := "wrong-input game " + s.disc + `: this is "Halo" (0x4D530004), not BLiNX 2 (0x54510016)`
	if rc != 1 || lines[len(lines)-1] != want {
		t.Fatalf("rc %d: %q", rc, lines)
	}
	if strings.Contains(s.log(), "package ") {
		t.Fatal("a refused disc was built")
	}
	if _, err := os.Stat(filepath.Join(s.data, stampFile)); err != nil {
		t.Fatal("a refused disc removed the last build's stamp")
	}
}

// On Windows a data folder too deep for the build stops before anything
// is fetched, with the fix in the error line.
func TestPrepareWindowsPathTooLong(t *testing.T) {
	s := newStandIn(t, "windows")
	s.data = filepath.Join(s.data, strings.Repeat("d", winMaxPath-buildDepth))
	t.Setenv("STAMP", filepath.Join(s.data, stampFile))
	rc, lines := s.prepare()
	last := lines[len(lines)-1]
	if rc != 1 || !strings.HasPrefix(last, "error: the build folder ") || !strings.HasSuffix(last, "move the game's folder to a shorter path (such as C:\\Games) and try again") {
		t.Fatalf("rc %d: %q", rc, lines)
	}
	if s.log() != "" {
		t.Fatalf("the CLI ran: %q", s.log())
	}
}

// A need the window offers a fix for (the Command Line Tools on macOS)
// ends the step with that fix in the error line.
func TestPrepareNeedError(t *testing.T) {
	s := newStandIn(t, "macos")
	prepareEnv = func(context.Context, *gamecfg.Config, *fetch.Pins, string, func(string), func(int, int)) (*screens.Env, error) {
		return nil, &screens.NeedError{Msg: "git comes with Apple's Command Line Tools, which this Mac does not have yet.",
			Action: runner.Action{Kind: "clt", Command: "xcode-select --install"}}
	}
	rc, lines := s.prepare()
	want := "error: git comes with Apple's Command Line Tools, which this Mac does not have yet. Run: xcode-select --install"
	if rc != 1 || lines[len(lines)-1] != want {
		t.Fatalf("rc %d: %q", rc, lines)
	}
}
