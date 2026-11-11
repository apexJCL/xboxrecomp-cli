"""The ssh transport. Every host action is a shell script on the standard
input of `ssh -o BatchMode=yes HOST bash -s` (or inside the host's distrobox,
or inside the host's run lock), so quoting stays local, exactly as
scripts/bench.sh sent them. The scripts are files under host/; this module
only adds the prologue and the assignments each one expects.

The controller never takes, waits on or opens the run lock: the host
scripts do (lock_box.sh.in, run_game.sh, hold_lock.sh).
"""

import os
import re
import shlex
import shutil
import subprocess
import sys

HOST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "host")

# umu-run is a user install (~/.local/bin on the Steam Deck). Non-interactive
# ssh got that PATH only from ~/.ssh/environment, which needs sshd's
# PermitUserEnvironment, and SteamOS updates reset /etc/ssh; ~/.bashrc sets
# PATH only after its interactive guard. Every script that runs umu-run on the
# host starts with it (the prologue, bench-matrix's DECK_RUN). Appended, so the
# host's ~/.local/bin never shadows a distrobox's own tools.
HOST_PATH = (
    "# The host's ~/.local/bin (umu-run): ssh no longer reads ~/.ssh/environment\n"
    "# once a SteamOS update resets /etc/ssh, and ~/.bashrc stops non-interactive.\n"
    'PATH="$PATH:$HOME/.local/bin"'
)

SSH_HINT = {
    "darwin": "it ships with macOS; check PATH",
    "win32": "Settings > Apps > Optional features > OpenSSH Client",
}


class BenchError(Exception):
    """bench.sh's die: printed as `bench: MSG` and exit 1."""


def ssh_bin():
    s = shutil.which("ssh")
    if not s:
        raise BenchError(
            "no ssh on PATH; install the OpenSSH client (%s)"
            % SSH_HINT.get(sys.platform, "your distribution's openssh-client package")
        )
    return s


def host_text(name):
    """A host script or template, without its header: the #@ lines it
    starts with. A #@ line further down is part of the script."""
    with open(os.path.join(HOST_DIR, name), encoding="utf-8", newline="") as f:
        lines = f.read().splitlines(True)
    i = 0
    while i < len(lines) and lines[i].startswith("#@"):
        i += 1
    return "".join(lines[i:])


def fill(name, **values):
    text = host_text(name)
    for k, v in values.items():
        text = text.replace("@%s@" % k, v)
    left = re.findall(r"@[A-Z_]+@", text)
    assert not left, (name, left)
    return text


# bash's printf %q (sh_backslash_quote): the same bytes for printable text,
# so a script reads the same as bench.sh's. Text with control characters is
# single-quoted instead (bash would use $'...'; the value is the same).
_BACKSLASHED = set(" \t'\"\\|&;()<>!{}*[]?^$`,")


def shell_quote(s):
    if s == "":
        return "''"
    if any(ord(c) < 32 or ord(c) == 127 for c in s):
        return "'" + s.replace("'", "'\\''") + "'"
    out = []
    for i, c in enumerate(s):
        if c in _BACKSLASHED:
            out.append("\\" + c)
        elif c == "~" and (i == 0 or s[i - 1] in "=:"):
            out.append("\\~")
        elif c == "#" and i == 0:
            out.append("\\#")
        else:
            out.append(c)
    return "".join(out)


def host_path(p):
    """A host path for a command line the host's shell reads: quoted, except
    a leading ~ or ~/ (printf %q would escape it, and the host must expand
    it). rsync targets are not built with this: rsync 3.2.4+ escapes its
    remote arguments itself, leading ~ excepted (bench doctor checks the
    version when a game files folder has a space)."""
    if p == "~":
        return p
    if p.startswith("~/"):
        return "~/" + shell_quote(p[2:]) if p[2:] else p
    return shell_quote(p)


def quote_words(words):
    """`printf '%q ' WORDS`: each word quoted and followed by a space; no
    words give nothing (bash's printf gave "'' ", so a run without game
    arguments passed the game one empty argument)."""
    return "".join(shell_quote(w) + " " for w in words)


def env_split(text):
    """The words of a raw GAME_ENV text (BENCH_ENV and what callers add):
    shell words, so a quoted value keeps its spaces, but nothing else of a
    shell (no ; $ ` or globbing). Every host gets these words: the POSIX one
    each quoted into run_game.sh's GAME_ENV, the Windows one as JSON. An
    unquoted backslash goes, as in a shell: quote a Windows path. An
    unbalanced quote is refused: the text holds the callers' quoted words
    too, and a blank split would cut those apart without a word."""
    try:
        return shlex.split(text)
    except ValueError:
        raise BenchError("BENCH_ENV: unbalanced quote in %r" % text) from None


KEEPALIVE = ["-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=4"]


class Remote:
    def __init__(self, cfg):
        self.cfg = cfg

    def prologue(self):
        c = self.cfg
        g = c.game
        m = g.m
        b = m["build"]
        exe = b["exe"] + ".exe"
        tf = b["toolchain_file"]
        return fill(
            "prologue.sh.in",
            BENCH_DIR=c["BENCH_DIR"],
            REMOTE_GAME=c.remote_game,
            LLVM_MINGW_ROOT=c["LLVM_MINGW_ROOT"],
            BENCH_PREFIX=c["BENCH_PREFIX"],
            BENCH_BOX=c["BENCH_BOX"],
            SLUG=shell_quote(g.slug),
            EXE=shell_quote(exe),
            EXE_REL=shell_quote("/".join(x for x in (b["windows_dir"], b["exe_dir"], exe) if x)),
            GEN_DIR=shell_quote(m["pipeline"]["gen"]),
            GAME_FILES=shell_quote(m["data"]["game_files"]),
            XBE=shell_quote(m["xbe"]["path"]),
            # The game's own toolchain file, else the CLI's (synced to CLI_DIR).
            TOOLCHAIN=(
                '"$REMOTE_GAME"/' + shell_quote(tf)
                if tf
                else '"$CLI_DIR"/src/xboxrecomp_cli/cmake/llvm-mingw-x86_64.cmake'
            ),
            CRASH_TAG=shell_quote(m["bench"]["crash_tag"]),
            HOST_PATH=HOST_PATH,
        )

    def ship(self, name, assignments="", prologue=True):
        """prologue + assignments + host/NAME, the script bench.sh piped."""
        return (self.prologue() if prologue else "") + assignments + host_text(name)

    def argv(self, *cmd, batch=True):
        # Keepalives: a connection whose packets stop arriving (seen on the
        # LAN: the host retransmitting into silence for minutes after the
        # remote script had exited) fails in about two minutes, exit 255,
        # instead of holding the bench and the host's sshd forever.
        return (
            [ssh_bin()]
            + (["-o", "BatchMode=yes"] if batch else [])
            + KEEPALIVE
            + [self.cfg.host]
            + list(cmd)
        )

    def _run(self, argv, script, capture):
        sys.stdout.flush()
        sys.stderr.flush()
        data = script.encode() if script is not None else None
        if capture:
            r = subprocess.run(argv, input=data, stdout=subprocess.PIPE)
            return r.returncode, r.stdout.decode(errors="replace")
        if data is None:
            return subprocess.run(argv).returncode, ""
        return subprocess.run(argv, input=data).returncode, ""

    def remote(self, script, capture=False):
        """ssh HOST bash -s"""
        return self._run(self.argv("bash", "-s"), script, capture)

    def in_box_locked(self, script, exclusive=False, what=None):
        """ssh HOST distrobox enter BOX -- bash -s, inside the host's run
        lock, taken by the host: shared for builds and setup, exclusive (-x)
        for tests. Exit 75: waited an hour."""
        return self._run(self.argv(self.in_box_lock_cmd(exclusive, what)), script, False)

    def in_box_lock_cmd(self, exclusive=False, what=None):
        """in_box_locked's ssh command. The exclusive holder first restarts
        a box whose resolv.conf went stale (box_check.sh.in)."""
        what = what or ("tests" if exclusive else "build")
        box = self.cfg["BENCH_BOX"]
        return fill(
            "lock_box.sh.in",
            FL="-x" if exclusive else "-s",
            WHAT=what,
            BENCH_BOX=box,
            BOX_CHECK=fill("box_check.sh.in", WHAT=what, BENCH_BOX=box) if exclusive else "",
        )

    def command(self, cmd, stdin=None, capture=False, batch=True, tty=False):
        """ssh [-t] HOST CMD, CMD one string for the host's shell."""
        argv = self.argv(cmd, batch=batch)
        if tty:
            argv.insert(1, "-t")
        return self._run(argv, stdin, capture)
