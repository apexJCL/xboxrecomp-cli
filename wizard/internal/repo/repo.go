// Package repo keeps the game's clone in the build folder at the commit
// this run builds (ensure.go): the release tag's, checked against the
// commit the wizard was built for, or a developer's local source.
package repo

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
)

// Git runs git with env (the tools folders first on PATH).
type Git struct {
	Path string
	Env  []string
	Out  io.Writer // progress and errors, for the log pane
}

func (g Git) run(ctx context.Context, dir string, args ...string) (string, error) {
	cmd := exec.CommandContext(ctx, g.Path, args...)
	cmd.Dir = dir
	cmd.Env = g.Env
	var out bytes.Buffer
	cmd.Stdout = &out
	if g.Out != nil {
		cmd.Stderr = g.Out
	}
	hideWindow(cmd)
	err := cmd.Run()
	if err != nil {
		return "", fmt.Errorf("git %s: %w", strings.Join(args, " "), err)
	}
	return strings.TrimSpace(out.String()), nil
}

// TrustBuildFolder is env with git's safe.directory set for the clones
// the wizard and the CLI make under root. A drive that records no owner
// (FAT32 or exFAT on Windows) makes git refuse every repo on it as
// "dubious ownership" after the clone itself worked. The setting goes in
// through GIT_CONFIG_* after any already there, so only the wizard's
// children see it: root/* for git 2.46 and later, and the game's clone
// (and its .partial) by name for an older git on PATH. root is made
// absolute: git ignores a relative safe.directory.
func TrustBuildFolder(env []string, root string) []string {
	if abs, err := filepath.Abs(root); err == nil {
		root = abs
	}
	// A drive root (E:\) keeps its slash through Clean: E://* never matches.
	r := strings.TrimSuffix(filepath.ToSlash(filepath.Clean(root)), "/")
	return trust(env, r+"/*", r+"/src", r+"/src.partial")
}

// TrustResolved adds <parent of toplevel>/* to env, toplevel being git's
// own resolved path of the game's clone (rev-parse --show-toplevel). On
// Windows git matches root/* only after a plain realpath (the * stops it
// resolving a mapped or subst drive to its share) and case-sensitively,
// so the entry from the build folder as typed can miss the CLI's toolkit
// clones under src/external while the exact src entry still matched.
func TrustResolved(env []string, toplevel string) []string {
	// Not path.Dir: it would clean a share's //nas to /nas.
	top := strings.TrimSuffix(filepath.ToSlash(toplevel), "/")
	if i := strings.LastIndex(top, "/"); i >= 0 {
		top = top[:i]
	}
	return trust(env, top+"/*")
}

// trust appends a safe.directory entry per dir not already set, after
// any GIT_CONFIG_* entries in env.
func trust(env []string, dirs ...string) []string {
	n := 0
	have := map[string]bool{}
	out := make([]string, 0, len(env)+2*len(dirs)+1)
	for _, kv := range env {
		k, v, _ := strings.Cut(kv, "=")
		// Windows environment names ignore case; elsewhere
		// git_config_count is another variable git never reads.
		if k == "GIT_CONFIG_COUNT" || runtime.GOOS == "windows" && strings.EqualFold(k, "GIT_CONFIG_COUNT") {
			n, _ = strconv.Atoi(v)
			n = max(n, 0)
			continue
		}
		if strings.HasPrefix(strings.ToUpper(k), "GIT_CONFIG_VALUE_") {
			have[v] = true
		}
		out = append(out, kv)
	}
	for _, dir := range dirs {
		if have[dir] {
			continue
		}
		have[dir] = true
		out = append(out, fmt.Sprintf("GIT_CONFIG_KEY_%d=safe.directory", n), fmt.Sprintf("GIT_CONFIG_VALUE_%d=%s", n, dir))
		n++
	}
	return append(out, "GIT_CONFIG_COUNT="+strconv.Itoa(n))
}

// Toplevel is git's resolved path of the clone at dir.
func (g Git) Toplevel(ctx context.Context, dir string) (string, error) {
	return g.run(ctx, dir, "rev-parse", "--show-toplevel")
}

// CloneArgs is the clone command: the release tag only, shallow.
func CloneArgs(url, tag, dest string) []string {
	return []string{"clone", "--branch", tag, "--depth", "1", "--", url, dest}
}

func short(c string) string {
	if len(c) > 12 {
		return c[:12]
	}
	if c == "" {
		return "no commit"
	}
	return c
}

// CLT is where the Command Line Tools install (the CLI's host.CLT).
const CLT = "/Library/Developer/CommandLineTools"

// HaveDeveloperTools reports a Mac whose git works: the Command Line
// Tools or Xcode selected.
func HaveDeveloperTools() bool {
	return exec.Command("xcode-select", "-p").Run() == nil
}

// InstallDeveloperTools opens Apple's own installer dialog; the caller
// polls HaveDeveloperTools.
func InstallDeveloperTools() error {
	return exec.Command("xcode-select", "--install").Run()
}
