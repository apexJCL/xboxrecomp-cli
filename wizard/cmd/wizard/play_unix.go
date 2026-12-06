//go:build !windows

package main

import (
	"fmt"
	"io"
	"os"
	"path/filepath"
	"syscall"
)

// startGame execs exe in its folder: the game takes the wizard's process,
// so the launcher's signals reach it and its exit code is the step's.
func startGame(stderr io.Writer, exe string, env []string) int {
	if err := os.Chdir(filepath.Dir(exe)); err != nil {
		fmt.Fprintln(stderr, "wizard:", err)
		return 1
	}
	err := syscall.Exec(exe, []string{exe}, env)
	fmt.Fprintf(stderr, "wizard: cannot start %s: %v\n", exe, err)
	return 1
}
