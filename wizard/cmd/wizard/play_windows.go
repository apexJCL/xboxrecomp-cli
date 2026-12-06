//go:build windows

package main

import (
	"fmt"
	"io"
	"syscall"
	"unsafe"
)

// startGame runs exe and waits, with the wizard in a job that kills every
// process in it when its last handle closes: the game (and what the
// game's launcher starts) ends with the wizard, however RecompLauncher
// stops it.
func startGame(stderr io.Writer, exe string, env []string) int {
	if err := killWithWizard(); err != nil {
		fmt.Fprintln(stderr, "wizard: warning: the game may outlive the wizard:", err)
	}
	return runGame(stderr, exe, env)
}

var (
	kernel32               = syscall.NewLazyDLL("kernel32.dll")
	procCreateJobObject    = kernel32.NewProc("CreateJobObjectW")
	procSetInformationJob  = kernel32.NewProc("SetInformationJobObject")
	procAssignProcessToJob = kernel32.NewProc("AssignProcessToJobObject")
	jobExtendedLimitInfo   = uintptr(9)     // JobObjectExtendedLimitInformation
	jobLimitKillOnJobClose = uint32(0x2000) // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
)

// JOBOBJECT_EXTENDED_LIMIT_INFORMATION, laid out as winnt.h has it.
type jobBasicLimit struct {
	PerProcessUserTimeLimit int64
	PerJobUserTimeLimit     int64
	LimitFlags              uint32
	MinimumWorkingSetSize   uintptr
	MaximumWorkingSetSize   uintptr
	ActiveProcessLimit      uint32
	Affinity                uintptr
	PriorityClass           uint32
	SchedulingClass         uint32
}

type jobIOCounters struct {
	ReadOperationCount, WriteOperationCount, OtherOperationCount uint64
	ReadTransferCount, WriteTransferCount, OtherTransferCount    uint64
}

type jobExtendedLimit struct {
	Basic                 jobBasicLimit
	IO                    jobIOCounters
	ProcessMemoryLimit    uintptr
	JobMemoryLimit        uintptr
	PeakProcessMemoryUsed uintptr
	PeakJobMemoryUsed     uintptr
}

// killWithWizard puts the wizard in a new kill-on-close job before the
// game starts, so the game is in it from its first instruction (a child
// inherits its parent's job) and a launcher it starts is too. The job's
// handle stays open: Windows closes it when the wizard exits.
func killWithWizard() error {
	h, _, err := procCreateJobObject.Call(0, 0)
	if h == 0 {
		return fmt.Errorf("CreateJobObject: %w", err)
	}
	var info jobExtendedLimit
	info.Basic.LimitFlags = jobLimitKillOnJobClose
	if r, _, err := procSetInformationJob.Call(h, jobExtendedLimitInfo,
		uintptr(unsafe.Pointer(&info)), unsafe.Sizeof(info)); r == 0 {
		syscall.CloseHandle(syscall.Handle(h))
		return fmt.Errorf("SetInformationJobObject: %w", err)
	}
	self, err := syscall.GetCurrentProcess()
	if err != nil {
		syscall.CloseHandle(syscall.Handle(h))
		return err
	}
	if r, _, err := procAssignProcessToJob.Call(h, uintptr(self)); r == 0 {
		syscall.CloseHandle(syscall.Handle(h))
		return fmt.Errorf("AssignProcessToJobObject: %w", err)
	}
	return nil
}
