package screens

import "syscall"

// shortPath is p's 8.3 form, which %TEMP% and the tools that print it
// often use for a long or spaced profile name (C:\Users\JOHNSM~1); ""
// when there is none.
func shortPath(p string) string {
	long, err := syscall.UTF16PtrFromString(p)
	if err != nil {
		return ""
	}
	buf := make([]uint16, 260)
	for {
		n, err := syscall.GetShortPathName(long, &buf[0], uint32(len(buf)))
		if err != nil || n == 0 {
			return ""
		}
		if int(n) < len(buf) {
			if s := syscall.UTF16ToString(buf[:n]); s != p {
				return s
			}
			return ""
		}
		buf = make([]uint16, n)
	}
}
