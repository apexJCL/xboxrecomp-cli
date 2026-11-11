//go:build !windows

package screens

// shortPath is Windows' 8.3 form of p; other systems have none.
func shortPath(string) string { return "" }
