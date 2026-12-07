package repo

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func gitOrSkip(t *testing.T) string {
	t.Helper()
	p, err := exec.LookPath("git")
	if err != nil {
		t.Skip("no git")
	}
	return p
}

func sh(t *testing.T, dir string, args ...string) string {
	t.Helper()
	cmd := exec.Command("git", args...)
	cmd.Dir = dir
	cmd.Env = append(os.Environ(), "GIT_AUTHOR_NAME=t", "GIT_AUTHOR_EMAIL=t@e", "GIT_COMMITTER_NAME=t", "GIT_COMMITTER_EMAIL=t@e")
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("git %v: %v\n%s", args, err, out)
	}
	return strings.TrimSpace(string(out))
}

func TestCloneArgs(t *testing.T) {
	got := strings.Join(CloneArgs("https://e/g.git", "v1", "/r/g"), " ")
	if got != "clone --branch v1 --depth 1 -- https://e/g.git /r/g" {
		t.Fatal(got)
	}
}

// upstream is a game repo with tags v1 and v2, served by file:// as a
// release repo would be over https.
type upstream struct {
	dir, url string
	c1, c2   string
}

func newUpstream(t *testing.T) upstream {
	t.Helper()
	src := t.TempDir()
	sh(t, src, "init", "-q", "-b", "main")
	commit := func(msg string) string {
		os.WriteFile(filepath.Join(src, "game.toml"), []byte(msg), 0o644)
		sh(t, src, "add", ".")
		sh(t, src, "commit", "-qm", msg)
		sh(t, src, "tag", "-a", msg, "-m", msg)
		return sh(t, src, "rev-parse", "HEAD")
	}
	u := upstream{dir: src, url: "file://" + filepath.ToSlash(src)}
	u.c1 = commit("v1")
	u.c2 = commit("v2")
	return u
}

func (u upstream) src(tag string) Source {
	c := map[string]string{"v1": u.c1, "v2": u.c2}[tag]
	return Source{Repo: u.url, Tag: tag, Commit: c}
}

func newGit(t *testing.T) (Git, context.Context) {
	return Git{Path: gitOrSkip(t), Env: os.Environ()}, context.Background()
}

func TestEnsureFreshAndReuse(t *testing.T) {
	g, ctx := newGit(t)
	u := newUpstream(t)
	dest := filepath.Join(t.TempDir(), "src")
	r, err := g.Ensure(ctx, u.src("v1"), dest)
	if err != nil || r.Commit != u.c1 || r.Before != "" {
		t.Fatalf("fresh: %+v %v", r, err)
	}
	m := g.ReadMark(ctx, dest)
	if m == nil || *m != (Mark{Origin: "repo", Ref: "v1", Commit: u.c1}) {
		t.Fatalf("mark: %+v", m)
	}
	// The mark lives in the git dir: the tree stays clean.
	if st := sh(t, dest, "status", "--porcelain"); st != "" {
		t.Fatalf("dirty after clone: %q", st)
	}
	os.WriteFile(filepath.Join(dest, "build.log"), []byte("x"), 0o644) // untracked: allowed
	r, err = g.Ensure(ctx, u.src("v1"), dest)
	if err != nil || r.Commit != u.c1 || r.Before != u.c1 {
		t.Fatalf("reuse: %+v %v", r, err)
	}
	if _, err := os.Stat(filepath.Join(dest, "build.log")); err != nil {
		t.Fatal("reuse lost an untracked file")
	}
}

func TestEnsureTagBumpAndDowngrade(t *testing.T) {
	g, ctx := newGit(t)
	u := newUpstream(t)
	dest := filepath.Join(t.TempDir(), "src")
	if _, err := g.Ensure(ctx, u.src("v1"), dest); err != nil {
		t.Fatal(err)
	}
	keep := filepath.Join(dest, "build", "obj.o")
	os.MkdirAll(filepath.Dir(keep), 0o755)
	os.WriteFile(keep, []byte("x"), 0o644)
	r, err := g.Ensure(ctx, u.src("v2"), dest)
	if err != nil || r.Commit != u.c2 || r.Before != u.c1 {
		t.Fatalf("bump: %+v %v", r, err)
	}
	if got := sh(t, dest, "rev-parse", "HEAD"); got != u.c2 {
		t.Fatal("HEAD", got)
	}
	if _, err := os.Stat(keep); err != nil {
		t.Fatal("the bump lost the build folder")
	}
	r, err = g.Ensure(ctx, u.src("v1"), dest)
	if err != nil || r.Commit != u.c1 {
		t.Fatalf("downgrade: %+v %v", r, err)
	}
	if m := g.ReadMark(ctx, dest); m == nil || m.Ref != "v1" || m.Commit != u.c1 {
		t.Fatalf("mark after downgrade: %+v", m)
	}
}

func TestEnsureLegacyClone(t *testing.T) {
	g, ctx := newGit(t)
	u := newUpstream(t)
	dest := filepath.Join(t.TempDir(), "src")
	sh(t, filepath.Dir(dest), CloneArgs(u.url, "v1", dest)...) // what the old Clone made
	r, err := g.Ensure(ctx, u.src("v2"), dest)
	if err != nil || r.Commit != u.c2 || r.Before != u.c1 {
		t.Fatalf("legacy: %+v %v", r, err)
	}
	if m := g.ReadMark(ctx, dest); m == nil || m.Origin != "repo" || m.Ref != "v2" {
		t.Fatalf("mark: %+v", m)
	}
}

func TestEnsureRefuses(t *testing.T) {
	g, ctx := newGit(t)
	u := newUpstream(t)
	base := t.TempDir()

	dirty := filepath.Join(base, "dirty")
	if _, err := g.Ensure(ctx, u.src("v1"), dirty); err != nil {
		t.Fatal(err)
	}
	os.WriteFile(filepath.Join(dirty, "game.toml"), []byte("edited"), 0o644)
	if _, err := g.Ensure(ctx, u.src("v2"), dirty); err == nil || !strings.Contains(err.Error(), "local changes") {
		t.Fatalf("dirty: %v", err)
	}
	if b, _ := os.ReadFile(filepath.Join(dirty, "game.toml")); string(b) != "edited" {
		t.Fatal("the edit was lost")
	}

	// A full clone of another origin, unmarked: a developer's own tree.
	foreign := filepath.Join(base, "foreign")
	sh(t, base, "clone", "-q", u.dir, foreign)
	if _, err := g.Ensure(ctx, u.src("v2"), foreign); err == nil || !strings.Contains(err.Error(), "did not make") {
		t.Fatalf("foreign: %v", err)
	}

	full := filepath.Join(base, "full")
	os.MkdirAll(full, 0o755)
	os.WriteFile(filepath.Join(full, "x"), []byte("x"), 0o644)
	if _, err := g.Ensure(ctx, u.src("v1"), full); err == nil || !strings.Contains(err.Error(), "not a clone") {
		t.Fatalf("non-empty folder: %v", err)
	}
}

// A Windows clone (core.autocrlf=true) holds a tracked file with CRLF; a
// build that rewrote it with the same content in LF left git calling it
// modified, and the Retry refused the clone. Ensure restores such
// files; a real edit is still refused.
func TestEnsureRestoresLineEndings(t *testing.T) {
	g, ctx := newGit(t)
	u := newUpstream(t)
	json := filepath.Join(u.dir, "config", "hook_functions.json")
	os.MkdirAll(filepath.Dir(json), 0o755)
	os.WriteFile(json, []byte("{\n \"version\": 1\n}\n"), 0o644)
	sh(t, u.dir, "add", ".")
	sh(t, u.dir, "commit", "-qm", "v3")
	sh(t, u.dir, "tag", "-a", "v3", "-m", "v3")
	src := Source{Repo: u.url, Tag: "v3", Commit: sh(t, u.dir, "rev-parse", "HEAD")}
	dest := filepath.Join(t.TempDir(), "src")
	if _, err := g.Ensure(ctx, src, dest); err != nil {
		t.Fatal(err)
	}
	f := filepath.Join(dest, "config", "hook_functions.json")
	sh(t, dest, "config", "core.autocrlf", "true")
	os.Remove(f)
	sh(t, dest, "checkout", "--", "config")
	if b, _ := os.ReadFile(f); !strings.Contains(string(b), "\r\n") {
		t.Fatalf("no CRLF checkout: %q", b)
	}
	os.WriteFile(f, []byte("{\n \"version\": 1\n}\n"), 0o644) // the build's LF rewrite
	if st := sh(t, dest, "status", "--porcelain"); st == "" {
		t.Skip("this git does not call an LF rewrite of a CRLF checkout modified")
	}
	if _, err := g.Ensure(ctx, src, dest); err != nil {
		t.Fatalf("retry: %v", err)
	}
	if st := sh(t, dest, "status", "--porcelain"); st != "" {
		t.Fatalf("still dirty: %q", st)
	}
	os.WriteFile(f, []byte("{\n \"version\": 2\n}\n"), 0o644)
	if _, err := g.Ensure(ctx, src, dest); err == nil || !strings.Contains(err.Error(), "local changes") {
		t.Fatalf("edit: %v", err)
	}
	if b, _ := os.ReadFile(f); !strings.Contains(string(b), "2") {
		t.Fatal("the edit was lost")
	}
}

func TestEnsureMovedTagAndFailedFetch(t *testing.T) {
	g, ctx := newGit(t)
	u := newUpstream(t)
	base := t.TempDir()
	other := filepath.Join(base, "h")
	bad := u.src("v1")
	bad.Commit = strings.Repeat("0", 40)
	if _, err := g.Ensure(ctx, bad, other); err == nil || !strings.Contains(err.Error(), "tag moved") {
		t.Fatalf("moved tag: %v", err)
	}
	if _, err := os.Stat(other + ".partial"); err == nil {
		t.Fatal("left the partial clone")
	}

	dest := filepath.Join(base, "src")
	if _, err := g.Ensure(ctx, u.src("v1"), dest); err != nil {
		t.Fatal(err)
	}
	bad = u.src("v2")
	bad.Commit = strings.Repeat("0", 40)
	if _, err := g.Ensure(ctx, bad, dest); err == nil || !strings.Contains(err.Error(), "tag moved") {
		t.Fatalf("moved tag on update: %v", err)
	}
	gone := Source{Repo: u.url, Tag: "v9", Commit: u.c2}
	if _, err := g.Ensure(ctx, gone, dest); err == nil || !strings.Contains(err.Error(), "unchanged") {
		t.Fatalf("failed fetch: %v", err)
	}
	if got := sh(t, dest, "rev-parse", "HEAD"); got != u.c1 {
		t.Fatal("a failed update moved HEAD to", got)
	}
}

func TestEnsureLocalThenPlayer(t *testing.T) {
	g, ctx := newGit(t)
	u := newUpstream(t)
	// The developer's checkout: one commit past v2 on a branch.
	dev := t.TempDir()
	sh(t, dev, "clone", "-q", u.dir, ".")
	os.WriteFile(filepath.Join(dev, "game.toml"), []byte("wip"), 0o644)
	sh(t, dev, "commit", "-qam", "wip")
	wip := sh(t, dev, "rev-parse", "HEAD")

	dest := filepath.Join(t.TempDir(), "src")
	l, err := ParseSource(dev)
	if err != nil || l.Bundle {
		t.Fatalf("parse: %+v %v", l, err)
	}
	if g.Dirty(ctx, l) {
		t.Fatal("clean checkout reported dirty")
	}
	r, err := g.Ensure(ctx, Source{Repo: u.url, Local: l}, dest)
	if err != nil || r.Commit != wip {
		t.Fatalf("local: %+v %v", r, err)
	}
	if m := g.ReadMark(ctx, dest); m == nil || *m != (Mark{Origin: "local", Ref: "HEAD", Commit: wip, Via: "checkout"}) {
		t.Fatalf("mark: %+v", m)
	}
	// A named ref.
	l2, _ := ParseSource(dev + "#v1")
	if r, err := g.Ensure(ctx, Source{Repo: u.url, Local: l2}, dest); err != nil || r.Commit != u.c1 {
		t.Fatalf("local #v1: %+v %v", r, err)
	}
	l3, _ := ParseSource(dev + "#nope")
	if _, err := g.Ensure(ctx, Source{Repo: u.url, Local: l3}, dest); err == nil || !strings.Contains(err.Error(), "no nope") {
		t.Fatalf("bad ref: %v", err)
	}
	// Back to the release: origin is the repo again.
	r, err = g.Ensure(ctx, u.src("v2"), dest)
	if err != nil || r.Commit != u.c2 {
		t.Fatalf("player: %+v %v", r, err)
	}
	if o := sh(t, dest, "config", "--get", "remote.origin.url"); o != u.url {
		t.Fatal("origin", o)
	}
	if m := g.ReadMark(ctx, dest); m == nil || m.Origin != "repo" {
		t.Fatalf("mark: %+v", m)
	}

	os.WriteFile(filepath.Join(dev, "game.toml"), []byte("uncommitted"), 0o644)
	if !g.Dirty(ctx, l) {
		t.Fatal("dirty checkout not reported")
	}
}

func TestEnsureBundle(t *testing.T) {
	g, ctx := newGit(t)
	u := newUpstream(t)
	b := filepath.Join(t.TempDir(), "g.bundle")
	sh(t, u.dir, "bundle", "create", b, "main")
	l, err := ParseSource(b)
	if err != nil || !l.Bundle || l.URL() != b {
		t.Fatalf("parse: %+v %v", l, err)
	}
	dest := filepath.Join(t.TempDir(), "src")
	r, err := g.Ensure(ctx, Source{Local: l}, dest)
	if err != nil || r.Commit != u.c2 {
		t.Fatalf("bundle: %+v %v", r, err)
	}
	if m := g.ReadMark(ctx, dest); m == nil || m.Via != "bundle" || m.Ref != "refs/heads/main" {
		t.Fatalf("mark: %+v", m)
	}
	two := filepath.Join(t.TempDir(), "two.bundle")
	sh(t, u.dir, "branch", "other", "v1")
	sh(t, u.dir, "bundle", "create", two, "main", "other")
	l2, _ := ParseSource(two)
	if _, err := g.Ensure(ctx, Source{Local: l2}, filepath.Join(t.TempDir(), "x")); err == nil || !strings.Contains(err.Error(), "2 heads") {
		t.Fatalf("two heads: %v", err)
	}
	l2, _ = ParseSource(two + "#other")
	if r, err := g.Ensure(ctx, Source{Local: l2}, filepath.Join(t.TempDir(), "y")); err != nil || r.Commit != u.c1 {
		t.Fatalf("two heads #other: %+v %v", r, err)
	}
}

func TestParseSource(t *testing.T) {
	if _, err := ParseSource(filepath.Join(t.TempDir(), "missing")); err == nil {
		t.Fatal("missing path")
	}
	if _, err := ParseSource(t.TempDir()); err == nil || !strings.Contains(err.Error(), "not a git checkout") {
		t.Fatalf("plain folder: %v", err)
	}
	if _, err := ParseSource(t.TempDir() + "#"); err == nil {
		t.Fatal("empty ref")
	}
}

// A drive that records no owner (exFAT on Windows): git clones onto it,
// then refuses the clone as "dubious ownership". GIT_TEST_ASSUME_DIFFERENT_OWNER
// is git's own switch for that refusal.
func TestEnsureDubiousOwnership(t *testing.T) {
	g, ctx := newGit(t)
	u := newUpstream(t)
	root := t.TempDir()
	dest := filepath.Join(root, "src")
	base := append(os.Environ(), "GIT_TEST_ASSUME_DIFFERENT_OWNER=1")
	g.Env = base
	_, err := g.Ensure(ctx, u.src("v1"), dest)
	if err == nil {
		t.Skip("this git does not check ownership")
	}
	if !strings.Contains(err.Error(), "cannot read the new clone") {
		t.Fatalf("an unreadable clone is not named as such: %v", err)
	}
	if _, err := os.Stat(dest + ".partial"); err == nil {
		t.Fatal("left the partial clone")
	}
	g.Env = TrustBuildFolder(base, root)
	if r, err := g.Ensure(ctx, u.src("v1"), dest); err != nil || r.Commit != u.c1 {
		t.Fatalf("trusted fresh: %+v %v", r, err)
	}
	if r, err := g.Ensure(ctx, u.src("v2"), dest); err != nil || r.Commit != u.c2 || r.Before != u.c1 {
		t.Fatalf("trusted update: %+v %v", r, err)
	}
	// The CLI's toolkit clones sit deeper in the build folder.
	kit := filepath.Join(dest, "external", "kit")
	sh(t, root, "clone", "-q", u.dir, kit)
	if _, err := g.run(ctx, kit, "rev-parse", "HEAD"); err != nil {
		t.Fatalf("toolkit clone: %v", err)
	}
	// The reuse path names git's refusal, not a broken clone.
	g.Env = base
	if _, err := g.Ensure(ctx, u.src("v2"), dest); err == nil ||
		!strings.Contains(err.Error(), "cannot read the clone in") || strings.Contains(err.Error(), "broken clone") {
		t.Fatalf("untrusted reuse: %v", err)
	}
	// Only the clone by name (root/* missing, as when it does not match
	// on Windows): git's resolved toplevel covers the toolkit clones.
	g.Env = trust(base, filepath.ToSlash(dest))
	if _, err := g.run(ctx, kit, "rev-parse", "HEAD"); err == nil {
		t.Fatal("toolkit clone read without root/*")
	}
	top, err := g.Toplevel(ctx, dest)
	if err != nil {
		t.Fatal(err)
	}
	g.Env = TrustResolved(g.Env, top)
	if _, err := g.run(ctx, kit, "rev-parse", "HEAD"); err != nil {
		t.Fatalf("toolkit clone after TrustResolved: %v", err)
	}
}

// A clone git opens but finds no commit in is a broken clone.
func TestEnsureNoHead(t *testing.T) {
	g, ctx := newGit(t)
	u := newUpstream(t)
	dest := filepath.Join(t.TempDir(), "src")
	sh(t, filepath.Dir(dest), "init", "-q", dest)
	if _, err := g.Ensure(ctx, u.src("v1"), dest); err == nil || !strings.Contains(err.Error(), "broken clone (no HEAD)") {
		t.Fatalf("no HEAD: %v", err)
	}
}

func TestTrustBuildFolder(t *testing.T) {
	root := filepath.Join(t.TempDir(), "b")
	r := filepath.ToSlash(root)
	safe := func(n int, dirs ...string) []string {
		var out []string
		for _, d := range dirs {
			out = append(out, fmt.Sprintf("GIT_CONFIG_KEY_%d=safe.directory", n), fmt.Sprintf("GIT_CONFIG_VALUE_%d=%s", n, d))
			n++
		}
		return append(out, fmt.Sprintf("GIT_CONFIG_COUNT=%d", n))
	}
	check := func(name string, got, want []string) {
		t.Helper()
		if strings.Join(got, "\n") != strings.Join(want, "\n") {
			t.Fatalf("%s: got\n%s\nwant\n%s", name, strings.Join(got, "\n"), strings.Join(want, "\n"))
		}
	}
	ours := []string{r + "/*", r + "/src", r + "/src.partial"}
	kept := []string{"PATH=/usr/bin", "GIT_CONFIG_KEY_0=core.longpaths", "GIT_CONFIG_VALUE_0=true"}
	check("after an entry", TrustBuildFolder(append([]string{"PATH=/usr/bin", "GIT_CONFIG_COUNT=1"}, kept[1:]...), root),
		append(kept, safe(1, ours...)...))
	check("no count", TrustBuildFolder([]string{"PATH=/usr/bin"}, root), append([]string{"PATH=/usr/bin"}, safe(0, ours...)...))
	for _, bad := range []string{"x", "-3"} {
		check("count "+bad, TrustBuildFolder([]string{"GIT_CONFIG_COUNT=" + bad}, root), safe(0, ours...))
	}
	// Windows environment names ignore case; elsewhere the lower-case
	// name is another variable, kept as it is.
	mixed := TrustBuildFolder([]string{"Git_Config_Count=2"}, root)
	if runtime.GOOS == "windows" {
		check("mixed case", mixed, safe(2, ours...))
	} else {
		check("mixed case", mixed, append([]string{"Git_Config_Count=2"}, safe(0, ours...)...))
	}
	check("trailing slash", TrustBuildFolder(nil, root+string(filepath.Separator)), safe(0, ours...))
	// A relative root is made absolute: git ignores a relative entry.
	t.Chdir(filepath.Dir(root))
	check("relative", TrustBuildFolder(nil, "b"), safe(0, ours...))
	if runtime.GOOS == "windows" {
		check("drive root", TrustBuildFolder(nil, `E:\`), safe(0, "E:/*", "E:/src", "E:/src.partial"))
	} else {
		check("fs root", TrustBuildFolder(nil, "/"), safe(0, "/*", "/src", "/src.partial"))
	}
	// git's resolved toplevel: its parent's /*, unless already there.
	env := TrustBuildFolder(nil, root)
	check("resolved same", TrustResolved(env, r+"/src"), env)
	check("resolved other", TrustResolved(env, "//nas/share/b/src"), safe(0, append(ours, "//nas/share/b/*")...))
}
