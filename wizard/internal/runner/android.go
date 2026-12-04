package runner

import (
	"context"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"strings"
)

// AndroidEnv is env with the Android tools put in the build folder's tools
// (android-build-anywhere D8), so deleting the build folder removes them:
// the SDK (ANDROID_SDK_ROOT, which also holds the JDK setup --android
// fetches) unless the player's environment names one, and rustup's
// homes unless the player has rustup already. The debug keystore stays in
// ~/.android: one key per user keeps `adb install -r` an in-place update
// whatever folder built the app.
func AndroidEnv(env []string, tools, home string) []string {
	has := map[string]bool{}
	for _, kv := range env {
		k, v, _ := strings.Cut(kv, "=")
		if v != "" {
			has[strings.ToUpper(k)] = true
		}
	}
	out := append([]string{}, env...)
	if !has["ANDROID_SDK_ROOT"] && !has["ANDROID_HOME"] {
		out = append(out, "ANDROID_SDK_ROOT="+filepath.Join(tools, "android-sdk"))
	}
	if !has["CARGO_HOME"] && !has["RUSTUP_HOME"] && !haveRustup(home, env) {
		out = append(out, "CARGO_HOME="+filepath.Join(tools, "cargo"),
			"RUSTUP_HOME="+filepath.Join(tools, "rustup"))
	}
	return out
}

// haveRustup: rustup in ~/.cargo/bin or on env's PATH.
func haveRustup(home string, env []string) bool {
	name := "rustup"
	if runtime.GOOS == "windows" {
		name += ".exe"
	}
	dirs := []string{}
	if home != "" {
		dirs = append(dirs, filepath.Join(home, ".cargo", "bin"))
	}
	for _, kv := range env {
		if k, v, _ := strings.Cut(kv, "="); strings.EqualFold(k, "PATH") {
			dirs = append(dirs, filepath.SplitList(v)...)
		}
	}
	for _, d := range dirs {
		if st, err := os.Stat(filepath.Join(d, name)); err == nil && !st.IsDir() {
			return true
		}
	}
	return false
}

// Device is one row of `<game> android devices --json`.
type Device struct {
	Serial string `json:"serial"`
	State  string `json:"state"`
	Model  string `json:"model"`
}

// Devices is `<game> android devices --json`: the adb used and every
// attached device, whatever its state.
type Devices struct {
	ADB     string   `json:"adb"`
	Devices []Device `json:"devices"`
}

// Ready is the first device adb can install on, or nil.
func (d *Devices) Ready() *Device {
	for i := range d.Devices {
		if d.Devices[i].State == "device" {
			return &d.Devices[i]
		}
	}
	return nil
}

func ParseDevices(b []byte) (*Devices, error) {
	var d Devices
	if err := json.Unmarshal(jsonPart(b), &d); err != nil {
		return nil, err
	}
	return &d, nil
}

// AndroidDevices asks the CLI which devices adb sees.
func (r Runner) AndroidDevices(ctx context.Context, log io.Writer) (*Devices, error) {
	b, err := r.Output(ctx, log, AndroidDevicesArgs...)
	if err != nil {
		return nil, err
	}
	return ParseDevices(b)
}

// The wizard keeps the adb server for its whole session (--keep-server):
// a server stopped between "Look for my phone" and Install would forget a
// phone allowed once (without "Always allow"), which would then ask again.
// A kept server the CLI started is recorded in the build folder, and
// AndroidStopServer stops only that one: the wizard runs it as it closes
// after any android command, and once when getting ready finishes, for a
// crashed session's leftover. A server that was already running (Android
// Studio's) is never recorded, so never stopped.
var (
	AndroidDevicesArgs = []string{"android", "--keep-server", "devices", "--json"}
	AndroidStopServer  = []string{"android", "stop-server"}
)

// AndroidInstallSteps are the CLI commands that put the app and the game
// files on the device: install -r (the app's files stay) and push-files
// (skipped when every file already matches).
func AndroidInstallSteps(serial, apk string) [][]string {
	pre := []string{"--keep-server"}
	if serial != "" {
		pre = append(pre, "--serial", serial)
	}
	install := append(append([]string{"android"}, pre...), "install", "--apk", apk)
	push := append(append([]string{"android"}, pre...), "push-files")
	return [][]string{install, push}
}
