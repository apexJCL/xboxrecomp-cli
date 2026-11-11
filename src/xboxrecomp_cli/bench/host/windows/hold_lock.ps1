# bench/host/windows/hold_lock.ps1: the bench lock held for a controller's
# steps that are not one script (bench golden's seed shipping: a check, an
# scp and a swap per seed, run_game.ps1's lock taken around all of them).
# Takes the lock as run_game.ps1 does (the same text, takeover and exits),
# prints `@xbr-status locked`, then holds it while the controller's lease
# lasts (below): an 'x' on stdin or its end releases it, and so does
# lease_s without a byte or max_s in all. A holder killed outright leaves
# its text behind, which the next taker sees as stale (pid and start time).
# Params (JSON): lock, owner (the lock's text), max_s (the longest hold,
# 1800 by default), lease_s (60 by default).
# Exits 0 once released ('x' or stdin's end), 78 when the lease or max_s
# ran out (the controller's block went on unlocked: held_lock raises), 79
# when stdin is not a pipe it can poll (before any lock), 75 when the lock
# stayed held for an hour, 77 when it cannot be created at all (access
# denied).
param([Parameter(Mandatory)][string]$Params)
$ErrorActionPreference = 'Stop'
$p = Get-Content -Raw -Encoding UTF8 -LiteralPath $Params | ConvertFrom-Json
Remove-Item -LiteralPath $Params

# The lease's reads (below), set up before the lock is taken.
$maxS = if ($p.max_s) { [int]$p.max_s } else { 1800 }
$leaseS = if ($p.lease_s) { [int]$p.lease_s } else { 60 }
Add-Type -Namespace XbrHold -Name Pipe -MemberDefinition @'
[DllImport("kernel32.dll", SetLastError = true)]
public static extern IntPtr GetStdHandle(int n);
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool PeekNamedPipe(IntPtr h, IntPtr buf, uint size, IntPtr read, out uint avail, IntPtr left);
'@
$stdinH = [XbrHold.Pipe]::GetStdHandle(-10)
$stdin = [Console]::OpenStandardInput()
# The bytes waiting on stdin, or -1 with the Win32 error in $peekErr (109,
# ERROR_BROKEN_PIPE, is stdin's end: the controller or its session gone).
$peekErr = 0
function Get-StdinAvail {
    $avail = [uint32]0
    if ([XbrHold.Pipe]::PeekNamedPipe($stdinH, [IntPtr]::Zero, 0, [IntPtr]::Zero, [ref]$avail, [IntPtr]::Zero)) { return [int]$avail }
    $script:peekErr = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
    return -1
}
# Not a pipe (a console under ssh -t, a file): every later peek would fail
# and the lock go the moment it was taken, so refuse before taking it.
if ((Get-StdinAvail) -lt 0 -and $peekErr -ne 109) {
    Write-Host "bench: FAIL hold_lock.ps1's stdin is not a pipe it can poll (Win32 error $peekErr)"
    exit 79
}

# As run_game.ps1 (kept in step with it and build.ps1).
$lockStream = $null
$tookOver = $null
$me = Get-Process -Id $PID
$mine = "$($p.owner) pid=$PID start=$($me.StartTime.ToUniversalTime().Ticks)"
function Test-StaleLock([string]$text) {
    if ($text -notmatch '^bench .* pid=(\d+) start=(\d+)\s*$') { return $false }
    $h = Get-Process -Id ([int]$Matches[1]) -ErrorAction SilentlyContinue
    return -not $h -or "$($h.StartTime.ToUniversalTime().Ticks)" -ne $Matches[2]
}
New-Item -ItemType Directory -Force -Path (Split-Path $p.lock) | Out-Null
$t0 = Get-Date
$said = ''
$denied = 0
while ($true) {
    try {
        $lockStream = [IO.File]::Open($p.lock, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::Read)
        $bytes = [Text.Encoding]::UTF8.GetBytes("$mine`n")
        $lockStream.Write($bytes, 0, $bytes.Length)
        $lockStream.Close()
        break
    } catch [System.IO.IOException], [System.UnauthorizedAccessException] {
        # A lock being deleted (delete pending) refuses CreateNew with
        # UnauthorizedAccess, not IOException: wait as for a live holder.
        # The read below may then be empty, which skips the takeover.
        $e = $_.Exception
        if ($e.InnerException) { $e = $e.InnerException }
        $held = "$(Get-Content -Raw -LiteralPath $p.lock -ErrorAction SilentlyContinue)".Trim()
        # A delete pending lasts only while its last handle is open; a
        # minute of UnauthorizedAccess with no lock text to read is no
        # access to D:\xbr (an ACL, another user), not a holder.
        if ($e -is [System.UnauthorizedAccessException] -and -not $held) { $denied++ } else { $denied = 0 }
        if ($denied -ge 12) {
            Write-Host "bench: FAIL cannot create $($p.lock): access denied ($($e.Message))"
            Write-Host "bench: check that this ssh user can write to $(Split-Path $p.lock) (its ACL)"
            exit 77
        }
        if ($held -and (Test-StaleLock $held)) {
            try {
                $s = [IO.File]::Open($p.lock, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
                try {
                    # Re-read under the handle: another taker may have
                    # written its own text since the read above.
                    $buf = New-Object byte[] $s.Length
                    $n = $s.Read($buf, 0, $buf.Length)
                    if ([Text.Encoding]::UTF8.GetString($buf, 0, $n).Trim() -eq $held) {
                        $bytes = [Text.Encoding]::UTF8.GetBytes("$mine`n")
                        $s.SetLength(0)
                        $s.Write($bytes, 0, $bytes.Length)
                        $tookOver = $held
                        $lockStream = $s
                    }
                } finally { $s.Close() }
            } catch {
                # A sharing violation (another taker) or no write access:
                # wait as for a live holder, within the same hour.
            }
            if ($tookOver) {
                Write-Host "bench: took over $($p.lock): its holder is gone ($held)"
                break
            }
        }
        # Said once, and once more when a lock seen being released (or
        # empty) turns out to have a next holder. Only access denied is a
        # delete pending; an empty read otherwise is a lock made empty by
        # hand, a holder that died before writing, or one this cannot read.
        $who = if ($held) { $held } elseif ($e -is [System.UnauthorizedAccessException]) { '(being released)' } else { '(an empty or unreadable lock file)' }
        if (-not $said -or ($held -and $said -like '(*)')) {
            Write-Host "bench: waiting for $($p.lock), held by: $who"
            $said = $who
        }
        if (((Get-Date) - $t0).TotalSeconds -ge 3600) {
            Write-Host "bench: FAIL $($p.lock) was held for an hour by: $who"
            Write-Host "bench: if no run is going on, remove $($p.lock) on the host"
            exit 75
        }
        # A controller gone while this waits wants the lock no more.
        if ((Get-StdinAvail) -lt 0) {
            Write-Host "bench: stopped waiting for $($p.lock): the controller is gone (Win32 error $peekErr)"
            exit 0
        }
        Start-Sleep -Seconds 5
    }
}
if ($said) { Write-Host "bench: got $($p.lock) after $([int]((Get-Date) - $t0).TotalSeconds)s" }

try {
    Write-Output '@xbr-status locked'
    [Console]::Out.Flush()
    # A lease: the controller sends '.' every few seconds and 'x' when
    # done; stdin's end (the session gone), lease_s with no byte (a dead
    # or sleeping Mac, a half-open session) or max_s in all also ends it.
    # Polled with PeekNamedPipe: under Windows OpenSSH a blocking read of
    # this stdin (Console.In's ReadToEnd, the stream's Read or ReadAsync)
    # never sees the bytes or the end that arrive after it started (seen
    # on the PC, 2026-11-10), so the old ReadToEnd held the lock forever.
    # A Stopwatch, not Get-Date: local time jumps an hour at DST.
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $leaseLast = 0
    $lapsed = $false
    $buf = New-Object byte[] 64
    while ($true) {
        $avail = Get-StdinAvail
        if ($avail -lt 0) {
            if ($peekErr -ne 109) {
                Write-Host "bench: released $($p.lock): its stdin cannot be polled (Win32 error $peekErr)"
                $lapsed = $true
            }
            break
        }
        if ($avail -gt 0) {
            $n = $stdin.Read($buf, 0, [Math]::Min($buf.Length, $avail))
            if ($n -eq 0 -or [Text.Encoding]::ASCII.GetString($buf, 0, $n).Contains('x')) { break }
            $leaseLast = $clock.Elapsed.TotalSeconds
        }
        $now = $clock.Elapsed.TotalSeconds
        if ($now -ge $maxS) {
            Write-Host "bench: released $($p.lock) after ${maxS}s, the longest hold"
            $lapsed = $true
            break
        }
        if ($now - $leaseLast -ge $leaseS) {
            Write-Host "bench: released $($p.lock): no word from the controller for ${leaseS}s"
            $lapsed = $true
            break
        }
        Start-Sleep -Milliseconds 500
    }
} finally {
    if ("$(Get-Content -Raw -LiteralPath $p.lock -ErrorAction SilentlyContinue)".Trim() -eq $mine) {
        Remove-Item -LiteralPath $p.lock
    }
}
if ($lapsed) { exit 78 }
exit 0
