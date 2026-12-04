package runner

import (
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"testing"
)

func envValue(env []string, k string) string {
	for _, kv := range env {
		if a, b, ok := strings.Cut(kv, "="); ok && a == k {
			return b
		}
	}
	return ""
}

func TestAndroidEnv(t *testing.T) {
	tools := filepath.Join("R", "tools")
	home := t.TempDir()
	got := AndroidEnv([]string{"PATH=" + t.TempDir()}, tools, home)
	if v := envValue(got, "ANDROID_SDK_ROOT"); v != filepath.Join(tools, "android-sdk") {
		t.Fatalf("ANDROID_SDK_ROOT %q", v)
	}
	if envValue(got, "CARGO_HOME") != filepath.Join(tools, "cargo") || envValue(got, "RUSTUP_HOME") != filepath.Join(tools, "rustup") {
		t.Fatalf("rustup homes: %q", got)
	}
	// The player's own SDK and rustup win.
	got = AndroidEnv([]string{"ANDROID_HOME=/sdk", "CARGO_HOME=/c"}, tools, home)
	if envValue(got, "ANDROID_SDK_ROOT") != "" || envValue(got, "RUSTUP_HOME") != "" {
		t.Fatalf("overrode the player's: %q", got)
	}
	name := "rustup"
	if runtime.GOOS == "windows" {
		name += ".exe"
	}
	bin := filepath.Join(home, ".cargo", "bin")
	if err := os.MkdirAll(bin, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(bin, name), nil, 0o755); err != nil {
		t.Fatal(err)
	}
	got = AndroidEnv(nil, tools, home)
	if envValue(got, "CARGO_HOME") != "" {
		t.Fatalf("a rustup in ~/.cargo is the player's: %q", got)
	}
}

func TestParseDevices(t *testing.T) {
	d, err := ParseDevices([]byte("uv: noise\n" + `{"adb": "/sdk/adb", "devices": [` +
		`{"serial": "A", "state": "unauthorized", "model": ""},` +
		`{"serial": "B", "state": "device", "model": "Sample Phone 5"}]}`))
	if err != nil {
		t.Fatal(err)
	}
	if r := d.Ready(); r == nil || r.Serial != "B" {
		t.Fatalf("ready %+v", r)
	}
	none, _ := ParseDevices([]byte(`{"adb": "adb", "devices": []}`))
	if none.Ready() != nil {
		t.Fatal("no device is ready")
	}
}

func TestAndroidInstallSteps(t *testing.T) {
	s := AndroidInstallSteps("B", "/o/x.apk")
	if !slices.Equal(s[0], []string{"android", "--keep-server", "--serial", "B", "install", "--apk", "/o/x.apk"}) ||
		!slices.Equal(s[1], []string{"android", "--keep-server", "--serial", "B", "push-files"}) {
		t.Fatalf("%q", s)
	}
	if !slices.Equal(AndroidInstallSteps("", "a")[1], []string{"android", "--keep-server", "push-files"}) {
		t.Fatal("no serial")
	}
}
