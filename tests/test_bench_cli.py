#!/usr/bin/env python3
"""Parity of `<game> bench` with what BLiNX 2's scripts/bench.sh did: the
CLI's bench runs against a scratch project (testdata/game's game.toml) and toolkit with a fake ssh and rsync first
on PATH, which record every call (argv, and the script on ssh's stdin) in
order. Each case is compared with bench.sh's record of the same case in
testdata/bench_parity.json: per call the argv, the host script shipped (by
its file under benchlib/host/), and its variable prologue once bash has
parsed it to values (printf %q and shell_quote may spell a value
differently); then stdout and the exit code. Paths under the scratch
directory, the host name, stamps, dates and commit shas are normalised;
so are a Python traceback's frames (the pacing case's report fails on the
fake host's missing log; the record names the game's old
scripts/pacing_stats.py lines) and the `cli:` provenance line's state.
Plain asserts; runs alone or under pytest. Needs bash and git; skipped on
Windows.

  uv run pytest tests/test_bench_cli.py

The record was made in BLiNX 2 (blinx2-recomp) from bench.sh's last full
version (git show 61ea933:scripts/bench.sh there), when the game held this
code; the move here added only the `cli:` provenance line to the cases
that print it. To record again from such a copy (in a game tree whose
scripts/ has golden.py, pacing_stats.py and package_lib.py, as bench.sh
called them), which also checks the CLI's bench against it case by case:

  BENCH_PARITY_REF=/path/to/old/bench.sh uv run python tests/test_bench_cli.py

bench.sh is gone, so a deliberate change to what the bench sends (a new
prologue value, a host script's new input) is recorded from the CLI itself,
and the record's diff is then reviewed line by line before it is committed:

  BENCH_PARITY_UPDATE=1 uv run pytest tests/test_bench_cli.py
  git diff tests/testdata/bench_parity.json
"""

import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile

from xboxrecomp_cli.bench import remote
from xboxrecomp_cli.bench.remote import fill, host_text
from xboxrecomp_cli.cli_dir import cli_dir
from xboxrecomp_cli.package import lib as package_lib

HERE = os.path.dirname(os.path.abspath(__file__))
GAME = os.path.join(HERE, "testdata", "game")
GAME2 = os.path.join(HERE, "testdata", "game2")
HOST = os.path.join(os.path.dirname(os.path.abspath(remote.__file__)), "host")
FIXTURE = os.path.join(HERE, "testdata", "bench_parity.json")
# Recording: the bench.sh to record (a full one, not the shim).
REF = os.environ.get("BENCH_PARITY_REF")
# Re-recording from the CLI: its own run becomes the record (review the diff).
UPDATE = os.environ.get("BENCH_PARITY_UPDATE") == "1"

SKIP = None
if sys.platform == "win32":
    SKIP = "bash-based parity: not on Windows"
elif not shutil.which("bash") or not shutil.which("git"):
    SKIP = "needs bash and git"

# The fake reads its stdin to EOF before it exits, as a remote bash -s does:
# a controller that left ssh's stdin open would hang a case into its timeout.
FAKE_SSH = r"""#!/bin/bash
n=$(cat "$FAKE_REC/n" 2>/dev/null || echo 0); echo $((n + 1)) > "$FAKE_REC/n"
f="$FAKE_REC/$(printf %04d "$n")-ssh"
printf '%s\0' "$@" > "$f.argv"
cat > "$f.stdin"
if grep -q 'sha256sum -- \*' "$f.stdin"; then echo "$FAKE_GEN_DIGEST"; fi
# tests_key.sh: the host's parts of the tests key, when a case sets them.
if grep -q '^# tests_key:' "$f.stdin"; then printf '%b' "${FAKE_TESTS_KEY:-}"; fi
# A call whose argv or script matches FAKE_EXIT_RE exits FAKE_EXIT_RC: the
# host failing, or its lock timing out (75), at that step.
if [ -n "${FAKE_EXIT_RE:-}" ] && { tr '\0' ' ' < "$f.argv"; cat "$f.stdin"; } | grep -qE -- "$FAKE_EXIT_RE"; then
    exit "$FAKE_EXIT_RC"
fi
exit 0
"""
FAKE_RSYNC = r"""#!/bin/bash
n=$(cat "$FAKE_REC/n" 2>/dev/null || echo 0); echo $((n + 1)) > "$FAKE_REC/n"
printf '%s\0' "$@" > "$FAKE_REC/$(printf %04d "$n")-rsync.argv"
exit 0
"""


def sh(*args, cwd=None):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


def git(d, *args):
    sh(
        "git",
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "-c",
        "init.defaultBranch=main",
        *args,
        cwd=d,
    )


def scratch(d, game=GAME, name="cat"):
    """d/cat (a clean main with gen/ and the golden references), d/tk (a
    clean toolkit on posix-host/portability), d/bin (the fakes). The
    project is named cat, as the record's paths are. game2 (GAME2): d/b3,
    with its own gen dir and no golden."""
    cat, tk, bindir = (os.path.join(d, n) for n in (name, "tk", "bin"))
    rels = (
        (".gitignore", "game.toml", "analysis/golden/golden.json")
        if game == GAME
        else ("game.toml",)
    )
    for rel in rels:
        os.makedirs(os.path.dirname(os.path.join(cat, rel)), exist_ok=True)
        shutil.copy(os.path.join(game, rel), os.path.join(cat, rel))
    # No dump in the scratch: the known-dump check is off (an empty list),
    # as bench.sh had none; test_golden_refuses_unknown_dump covers it.
    if game != GAME:
        with open(os.path.join(cat, ".gitignore"), "w", encoding="utf-8") as f:
            f.write(
                "/scripts/bench.env\n/src/game/recomp/gen/\n/src/game/recomp/gen.key.json\n"
                "/bench-logs/\n"
            )
    toml = os.path.join(cat, "game.toml")
    with open(toml, encoding="utf-8") as f:
        text = re.sub(r"(?ms)^sha256 = \[.*?\]", "sha256 = []", f.read(), count=1)
    with open(toml, "w", encoding="utf-8") as f:
        f.write(text)
    git(cat, "init", "-q")
    git(cat, "add", "-A")
    git(cat, "commit", "-qm", "scratch")
    HEADS.append(head(cat))
    # Ignored, as in a real checkout.
    os.makedirs(os.path.join(cat, "scripts"))
    with open(os.path.join(cat, "scripts", "bench.env"), "w", encoding="utf-8") as f:
        f.write(
            "# scratch\nBENCH_HOST=fakehost\nBENCH_DIR=~/bench test\n".replace(
                "~/bench test", "'~/bench-test'"
            )
        )
    gen = os.path.join(
        cat, *(("src", "recomp", "gen") if game == GAME else ("src", "game", "recomp", "gen"))
    )
    os.makedirs(gen)
    for n in ("recomp_0001.c", "recomp_funcs.h"):
        with open(os.path.join(gen, n), "w", encoding="utf-8") as f:
            f.write("/* %s */\n" % n)
    if game != GAME:
        return scratch_rest(d, cat, tk, bindir, gen)
    g = json.load(open(os.path.join(cat, "analysis", "golden", "golden.json"), encoding="utf-8"))
    frames = os.path.join(cat, "analysis", "golden", "frames")
    os.makedirs(frames)
    for sc in g["scenarios"].values():
        for fr in sc["frames"]:
            names = (
                ["%s.%s.png" % (fr["name"], r["label"]) for r in fr["references"]]
                if "references" in fr
                else [fr["name"] + ".png"]
            )
            for n in names:
                open(os.path.join(frames, n), "wb").close()
    return scratch_rest(d, cat, tk, bindir, gen)


def scratch_rest(d, cat, tk, bindir, gen):
    os.makedirs(tk)
    with open(os.path.join(tk, "README"), "w", encoding="utf-8") as f:
        f.write("toolkit\n")
    git(tk, "init", "-q", "-b", "posix-host/portability")
    git(tk, "add", "-A")
    git(tk, "commit", "-qm", "tk")
    HEADS.append(head(tk))
    write_fresh_gen_key(cat, tk)
    os.makedirs(bindir)
    for name, body in (("ssh", FAKE_SSH), ("rsync", FAKE_RSYNC)):
        p = os.path.join(bindir, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(p, 0o755)
    return cat, tk, bindir, package_lib.gen_digest(gen)[0]


def write_fresh_gen_key(cat, tk):
    """A gen key for the scratch gen/, so integrate finds it fresh (as
    bench.sh never checked one)."""
    from xboxrecomp_cli import manifest, pipeline

    saved, saved_tk = manifest.current(), os.environ.get("XBOXRECOMP_DIR")
    os.environ["XBOXRECOMP_DIR"] = tk
    manifest.use(manifest.load(cat))
    try:
        pipeline.write_gen_key()
    finally:
        manifest.use(saved)
        if saved_tk is None:
            os.environ.pop("XBOXRECOMP_DIR", None)
        else:
            os.environ["XBOXRECOMP_DIR"] = saved_tk


def run_side(d, side, argv, extra_env=None):
    cat, tk, bindir, digest = d["tree"]
    rec = os.path.join(d["tmp"], "rec-%s-%d" % (side, d["n"]))
    os.makedirs(rec)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("BENCH_", "XBOXRECOMP", "LLVM_MINGW", "PROTONPATH"))
    }
    env.update(
        PATH=bindir + os.pathsep + env["PATH"],
        BENCH_GAME_DIR=cat,
        XBOXRECOMP_DIR=tk,
        FAKE_REC=rec,
        FAKE_GEN_DIGEST=digest,
        LC_ALL="C",
        # The record is bench.sh's, which compiled on the host: the CLI's
        # BENCH_BUILD=host path. Local builds have tests of their own
        # (test_bench_ship.py).
        BENCH_BUILD="host",
    )
    env.update(extra_env or {})
    cmd = (
        ["bash", REF]
        if side == "sh"
        else [
            sys.executable,
            "-m",
            "xboxrecomp_cli.main",
            "--game",
            cat,
            "--prog",
            d.get("prog", "blinx2"),
            "bench",
        ]
    ) + argv
    p = subprocess.run(
        cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300
    )
    calls = []
    for n in sorted(x for x in os.listdir(rec) if x.endswith(".argv")):
        kind = n.split("-")[1].split(".")[0]
        argv_ = open(os.path.join(rec, n), "rb").read().decode().split("\0")[:-1]
        stdin = None
        if kind == "ssh":
            stdin = open(os.path.join(rec, n[: -len(".argv")] + ".stdin"), "rb").read().decode()
        calls.append((kind, argv_, stdin))
    return p.returncode, p.stdout, p.stderr, calls


STAMP = re.compile(r"\d{8}-\d{6}")
DATE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(Z|[+-]\d\d:\d\d)")
# Commit shas, full or short (the scratch trees are committed afresh each
# run); a word of digits only is a count, not a sha.
SHA = re.compile(r"\b(?=[0-9]*[a-f])[0-9a-f]{7,40}\b")
# The scratch trees' commits, which may abbreviate to digits only.
HEADS = []
HEX = re.compile(r"\b[0-9a-f]{7,40}\b")


def head(d):
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=d, capture_output=True, text=True, check=True
    ).stdout.strip()


_CLI_HEAD = []


def cli_head():
    """The CLI checkout's own commit, which the provenance names and which
    may abbreviate to digits only too (2182758); [] outside a git checkout."""
    if not _CLI_HEAD:
        try:
            _CLI_HEAD.append(head(cli_dir()))
        except (OSError, subprocess.CalledProcessError):
            _CLI_HEAD.append("")
    return [h for h in _CLI_HEAD if h]


TRACEBACK = re.compile(r"^Traceback \(most recent call last\):\n(?:[ \t].*\n)+", re.M)
CLI_LINE = re.compile(r"^cli: .*$", re.M)


def norm_stdout(s, tmp):
    """stdout as norm() has it, with a traceback's frames (which file and
    line raised; the exception line stays) and the CLI checkout's state on
    its provenance line folded."""
    s = TRACEBACK.sub("Traceback (most recent call last):\n  ...\n", norm(s, tmp))
    return CLI_LINE.sub("cli: TREE", s)


def norm(s, tmp):
    """The parts of a run that change from run to run or machine to machine."""
    if s is None:
        return s
    for t in (os.path.realpath(tmp), tmp):
        s = s.replace(t, "TMP")
    # The CLI checkout the bench syncs from (wherever this test runs).
    for t in (os.path.realpath(cli_dir()), cli_dir()):
        s = s.replace(t, "CLI")
    host = socket.gethostname()
    for h in (host, host.split(".")[0]):
        if h:
            s = s.replace(h, "HOSTNAME")
    s = DATE.sub("DATE", STAMP.sub("STAMP", s))
    s = HEX.sub(
        lambda m: "SHA" if any(h.startswith(m.group()) for h in HEADS + cli_head()) else m.group(),
        s,
    )
    return SHA.sub("SHA", s)


# setup_box.sh.in as the scratch config fills it (BENCH_IMAGE's default).
BODY_NAMES = {host_text(n): n for n in os.listdir(HOST) if n.endswith(".sh")}
BODY_NAMES[fill("setup_box.sh.in", BENCH_IMAGE="fedora:42")] = "setup_box.sh.in"
BODIES = sorted(BODY_NAMES, key=len, reverse=True)
# What a prologue may hold. The prefix runs in a local bash below, so any
# other line (a host script that drifted out of BODIES) must stop the test
# before it runs mkdir or distrobox here.
PROLOGUE_LINE = re.compile(r"^(set -euo pipefail|#|[A-Za-z_][A-Za-z0-9_]*=)")


def split_script(text):
    """(prologue and assignments, the host script body) of a shipped script."""
    for body in BODIES:
        i = text.rfind(body)
        if i >= 0 and i + len(body) == len(text):
            return text[:i], body
    return text, ""


def values(prefix):
    """bash's view of a prologue: every variable it sets, declare -p'd."""
    bad = [x for x in prefix.splitlines() if x and not PROLOGUE_LINE.match(x)]
    assert not bad, ("not a prologue line; not run", bad)
    names = sorted(set(re.findall(r"^([A-Za-z_][A-Za-z0-9_]*)=", prefix, re.M)))
    if not names:
        return prefix
    script = prefix + "\ndeclare -p %s\n" % " ".join(names)
    script = script.replace("set -euo pipefail\n", "", 1)
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout


def compact(res, tmp):
    """A run as the record keeps it: exit code, stdout, and per call its argv
    and, for ssh, the host script's name and the prologue before it."""
    rc, out, _err, calls = res
    cs = []
    for kind, argv, stdin in calls:
        c = {"kind": kind, "argv": [norm(x, tmp) for x in argv]}
        if kind == "ssh":
            prefix, body = split_script(stdin)
            if body:
                c["body"] = BODY_NAMES[body]
                c["prologue"] = norm(prefix, tmp)
            else:
                c["script"] = CLI_LINE.sub("cli: TREE", norm(stdin, tmp))
        cs.append(c)
    return {"rc": rc, "stdout": norm_stdout(out, tmp), "calls": cs}


def compare(what, want, got):
    assert got["rc"] == want["rc"], (what, "exit", want["rc"], got["rc"])
    kw, kg = [c["kind"] for c in want["calls"]], [c["kind"] for c in got["calls"]]
    assert kw == kg, (what, kw, kg)
    for i, (x, y) in enumerate(zip(want["calls"], got["calls"])):
        assert x["argv"] == y["argv"], (what, i, x["argv"], y["argv"])
        if x["kind"] != "ssh":
            continue
        assert x.get("body") == y.get("body"), (what, i, x.get("body"), y.get("body"))
        assert x.get("script") == y.get("script"), (what, i, "script")
        if x.get("prologue") != y.get("prologue"):
            assert values(x["prologue"]) == values(y["prologue"]), (what, i, x, y)
    assert got["stdout"] == want["stdout"], (
        what,
        "stdout",
        want["stdout"][-1500:],
        got["stdout"][-1500:],
    )


_record = None


def record():
    global _record
    if _record is None:
        _record = {}
        if os.path.isfile(FIXTURE):
            with open(FIXTURE, encoding="utf-8") as f:
                _record = json.load(f)
    return _record


def assert_parity(d, argv, extra_env=None):
    """blinx2 bench against bench.sh's record of this case (or, with
    BENCH_PARITY_REF, against that bench.sh, recording it). Returns the
    blinx2 run (exit code, stdout, stderr, calls), twice."""
    d["n"] += 1
    key = "%s#%d %s" % (d["test"], d["n"], " ".join(argv))
    b = run_side(d, "py", argv, extra_env)
    got = compact(b, d["tmp"])
    rec = record()
    if REF or UPDATE:
        rec[key] = compact(run_side(d, "sh", argv, extra_env), d["tmp"]) if REF else got
        os.makedirs(os.path.dirname(FIXTURE), exist_ok=True)
        with open(FIXTURE, "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=1, sort_keys=True)
            f.write("\n")
    assert key in rec, "no record of %r in %s (record it: see the docstring)" % (key, FIXTURE)
    want = dict(rec[key], stdout=norm_stdout(rec[key]["stdout"], d["tmp"]))
    compare(key, want, got)
    return b, b


def with_tree(fn, game=GAME):
    def run():
        if SKIP:
            print("skip %s: %s" % (fn.__name__, SKIP))
            return
        with tempfile.TemporaryDirectory() as tmp:
            if game == GAME:
                d = {"tmp": tmp, "n": 0, "tree": scratch(tmp), "test": fn.__name__}
            else:
                tree = scratch(tmp, game, "b3")
                d = {"tmp": tmp, "n": 0, "tree": tree, "test": fn.__name__, "prog": "game2"}
            fn(d)

    run.__name__ = fn.__name__
    return run


def with_game2_tree(fn):
    return with_tree(fn, GAME2)


@with_tree
def test_parity_sync_build_tests(d):
    assert_parity(d, ["sync"])
    assert_parity(d, ["sync", "--game-files"])
    assert_parity(d, ["build"])
    assert_parity(d, ["build", "-DX=1", "-DY=a b"])
    assert_parity(d, ["tests"])
    assert_parity(d, ["setup"])


@with_tree
def test_parity_run_logs_symbolize(d):
    assert_parity(d, ["run", "--arg", "two words"])
    assert_parity(
        d, ["run"], {"BENCH_ENV": "RECOMP_TRACE=flip WINEDEBUG=+seh", "BENCH_TIMEOUT": "30"}
    )
    assert_parity(d, ["run", "--kill-game"])
    assert_parity(d, ["symbolize"])
    assert_parity(d, ["symbolize", "20260101-000000"])
    assert_parity(d, ["logs"])


@with_tree
def test_proton_log_modes(d):
    """Proton's log is capped by default, pulled only up to that cap, and
    kept whole with --proton-log (or BENCH_PROTON_LOG=full)."""
    from xboxrecomp_cli.bench import PROTON_LOG_CAP

    def run(argv, env=None):
        a, _ = assert_parity(d, argv, env)
        prologue = [c[2] for c in a[3] if c[0] == "ssh" and c[2] and "PROTON_LOG_MODE=" in c[2]]
        pulls = [c[1] for c in a[3] if c[0] == "rsync"]
        return a, prologue, pulls

    a, pro, pulls = run(["run"])
    assert "PROTON_LOG_MODE=cap\nPROTON_LOG_CAP=%d\n" % PROTON_LOG_CAP in pro[0], pro
    assert len(pulls) == 2, pulls
    assert "/*/steam-*.log" in pulls[0] and not any(x.startswith("--max-size") for x in pulls[0])
    assert "--max-size=%d" % (2 * PROTON_LOG_CAP + (1 << 20)) in pulls[1], pulls[1]
    assert pulls[1][-4:-2] == ["--exclude", "*"], pulls[1]
    a, pro, pulls = run(["run", "--proton-log"])
    assert "PROTON_LOG_MODE=full\n" in pro[0], pro
    assert len(pulls) == 1 and "/*/steam-*.log" not in pulls[0], pulls
    a, pro, pulls = run(["run"], {"BENCH_PROTON_LOG": "off"})
    assert "PROTON_LOG_MODE=off\n" in pro[0], pro
    assert "PROTON_SEH=0\n" in pro[0], pro
    assert "BENCH_PROTON_SEH" not in a[2], a[2]
    a, pro, pulls = run(["run"], {"BENCH_PROTON_SEH": "1"})
    assert "PROTON_LOG_MODE=cap\n" in pro[0] and "PROTON_SEH=1\n" in pro[0], pro
    assert "BENCH_PROTON_SEH" not in a[2], a[2]
    # With Proton's log off, SEH has nothing to trace: one warning, the run goes on.
    a, pro, pulls = run(["run"], {"BENCH_PROTON_SEH": "1", "BENCH_PROTON_LOG": "off"})
    assert "PROTON_LOG_MODE=off\n" in pro[0] and "PROTON_SEH=1\n" in pro[0], pro
    assert "warning: BENCH_PROTON_SEH=1 does nothing with BENCH_PROTON_LOG=off" in a[2], a[2]
    a, pro, pulls = run(["run"], {"BENCH_PROTON_SEH": "yes"})
    assert a[0] == 1 and "BENCH_PROTON_SEH=yes: use 0 or 1" in a[2], a[2]
    assert not pro and not pulls, (pro, pulls)
    a, pro, pulls = run(["run"], {"BENCH_PROTON_LOG": "all"})
    assert a[0] == 1 and "BENCH_PROTON_LOG=all: use one of cap, full, off" in a[2], a[2]
    assert not pro and not pulls, (pro, pulls)


def proton_env_block():
    """run_game.sh from PROTON_LOG's switch to the WINEDEBUG it sets: the
    game's env is applied in between, so a WINEDEBUG there must win."""
    with open(os.path.join(HOST, "run_game.sh"), encoding="utf-8") as f:
        text = f.read()
    m = re.search(
        r'^if \[ "\$PROTON_LOG_MODE" = off \]; then\n.*?^    export WINEDEBUG=.*?\n^fi\n',
        text,
        re.M | re.S,
    )
    assert m, "no PROTON_LOG/WINEDEBUG block in run_game.sh"
    return m.group(0)


def test_host_scripts_parse():
    """Every host script parses in bash (an apostrophe in a ${VAR-word}
    inside double quotes once broke run_game.sh on the host)."""
    for name in sorted(os.listdir(HOST)):
        if name.endswith(".sh"):
            r = subprocess.run(
                ["bash", "-n", os.path.join(HOST, name)], capture_output=True, text=True
            )
            assert r.returncode == 0, (name, r.stderr)


def test_run_game_winedebug():
    """With Proton's log on, the bench's WINEDEBUG (no +seh, no +unwind:
    logging-switch D7) unless the run's env sets one or BENCH_PROTON_SEH=1
    asks for Proton's own; with the log off, none. The loader trace stays,
    as symbolize's fallback for the exe's load address needs it."""
    if SKIP:
        print("skip: %s" % SKIP)
        return
    block = proton_env_block()
    ours = "+timestamp,+pid,+tid,+threadname,+loaddll,+mscoree"
    assert "+loaddll" in ours.split(",")

    def run(mode, game_env="", seh=0):
        script = (
            "set -euo pipefail\nunset WINEDEBUG PROTON_LOG\nLOG=log\nPROTON_LOG_MODE=%s\n"
            'PROTON_SEH=%d\nGAME_ENV=(%s)\n%secho "${PROTON_LOG-unset} ${WINEDEBUG-unset}"\n'
        ) % (mode, seh, game_env, block)
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
        return out.stdout.rstrip("\n")

    for mode in ("cap", "full"):
        assert run(mode) == "1 " + ours, mode
        assert run(mode, "WINEDEBUG=+seh,+relay RECOMP_TRACE=flip") == "1 +seh,+relay", mode
        assert run(mode, "WINEDEBUG=") == "1 ", mode
        assert run(mode, seh=1) == "1 unset", mode
        assert run(mode, "WINEDEBUG=-all", seh=1) == "1 -all", mode
    assert run("off") == "unset unset"


def cap_log_fn():
    """run_game.sh's cap_log, to run on its own."""
    with open(os.path.join(HOST, "run_game.sh"), encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"^cap_log\(\) \{\n.*?^\}\n", text, re.M | re.S)
    assert m, "no cap_log in run_game.sh"
    return m.group(0)


def test_run_game_cap_log():
    if SKIP:
        print("skip: %s" % SKIP)
        return
    fn = cap_log_fn()
    with tempfile.TemporaryDirectory() as d:
        big, small = os.path.join(d, "steam-default.log"), os.path.join(d, "small.log")
        data = b"".join(b"line %06d\n" % i for i in range(1000))  # 12000 bytes
        for p, body in ((big, data), (small, data[:200])):
            with open(p, "wb") as f:
                f.write(body)
        script = "set -euo pipefail\n%scap_log %s 1000\ncap_log %s 1000\n" % (
            fn,
            shlex.quote(big),
            shlex.quote(small),
        )
        subprocess.run(["bash", "-c", script], check=True)
        with open(big, "rb") as f:
            got = f.read()
        cut = b"\n[bench: 10000 bytes cut here; BENCH_PROTON_LOG=full keeps them]\n"
        assert got == data[:1000] + cut + data[-1000:], got[:200]
        with open(small, "rb") as f:
            assert f.read() == data[:200]
        assert sorted(os.listdir(d)) == ["small.log", "steam-default.log"]


@with_tree
def test_parity_integrate_golden(d):
    a, _ = assert_parity(d, ["integrate", "--golden"])
    assert "gen: 2 files" in a[1], a[1]
    assert_parity(d, ["golden"])


@with_tree
def test_parity_pacing(d):
    assert_parity(d, ["pacing", "--runs", "1", "A=1", "B=2"])


@with_tree
def test_parity_host_failures(d):
    # The build's and the tests' lock commands are told apart by flock's
    # mode; the pacing hold by its unit name.
    for rc in ("75", "2"):
        a, _ = assert_parity(d, ["build"], {"FAKE_EXIT_RE": "flock -s", "FAKE_EXIT_RC": rc})
        assert a[0] != 0, (rc, a[0])
    for rc in ("75", "1"):
        a, _ = assert_parity(d, ["tests"], {"FAKE_EXIT_RE": "flock -x", "FAKE_EXIT_RC": rc})
        assert a[0] != 0, (rc, a[0])
    a, _ = assert_parity(
        d,
        ["pacing", "--runs", "1", "A=1", "B=2"],
        {"FAKE_EXIT_RE": "unit=recomp-pacing-hold", "FAKE_EXIT_RC": "75"},
    )
    assert a[0] != 0, a[0]


@with_tree
def test_parity_golden_record(d):
    # The fake host writes no logs, so every run "ends early": record
    # refuses without --force and records with a warning with it.
    a, _ = assert_parity(d, ["golden", "--record"])
    assert a[0] == 1 and "not recording" in a[1], a[1][-500:]
    a, _ = assert_parity(d, ["golden", "--record", "--force"])
    assert "recorded with --force" in a[1], a[1][-500:]


HOST_KEY = (
    "toolkit: aa\\ntoolchain: bb\\ncmake: cc\\ngame_src: ee\\n"
    "proton: 1789520217 GE-Proton11-7\\nprefix: none\\n"
)


def side(d, argv, env=None):
    """The CLI's bench alone (no record), as a case's next call."""
    d["n"] += 1
    return run_side(d, "py", argv, env)


def golden_steps(out):
    """The scenarios a golden ran, in order."""
    return re.findall(r"^== golden: (\w+) \(", out, re.M)


@with_tree
def test_golden_skips_unchanged_tests(d):
    env = {"FAKE_TESTS_KEY": HOST_KEY}
    rc, out, err, _ = side(d, ["golden"], env)
    assert "tests: pass" in out and "tests: skipped" not in out, out
    rc, out, err, calls = side(d, ["golden"], env)
    assert "tests: skipped: toolkit, CLI and Proton unchanged since the pass at" in out, out
    assert not any(c[2] and "ctest" in c[2] for c in calls)
    # --tests runs them; integrate passes it on.
    rc, out, err, _ = side(d, ["golden", "--tests"], env)
    assert "tests: pass" in out and "tests: skipped" not in out, out
    rc, out, err, _ = side(d, ["integrate", "--golden", "--tests"], env)
    assert "tests: pass" in out, out
    # A game source the tests compile against changed (its env header):
    # the tests run again.
    env4 = {"FAKE_TESTS_KEY": HOST_KEY.replace("game_src: ee", "game_src: ef")}
    rc, out, err, _ = side(d, ["golden"], env4)
    assert "tests: pass" in out and "tests: skipped" not in out, out
    # A part changed: the tests run again.
    env2 = {"FAKE_TESTS_KEY": HOST_KEY.replace("GE-Proton11-7", "GE-Proton11-8")}
    rc, out, err, _ = side(d, ["golden"], env2)
    assert "tests: pass" in out and "tests: skipped" not in out, out
    # No Proton version (unknown): never skipped.
    env3 = {"FAKE_TESTS_KEY": HOST_KEY.replace("1789520217 GE-Proton11-7", "unknown")}
    for _ in range(2):
        rc, out, err, _ = side(d, ["golden"], env3)
        assert "tests: pass" in out and "tests: skipped" not in out, out


@with_tree
def test_golden_skips_tests_without_a_build_tree(d):
    """A host tree synced for goldens only (no configured build-win/) has
    nothing for the ctests to build in: golden skips them with a line, and
    its exit is the scenarios' alone. --tests and bench tests still run."""
    env = {"FAKE_TESTS_KEY": HOST_KEY + "build_win: none\\n"}
    rc, out, err, calls = side(d, ["golden", "--only", "attract"], env)
    assert "tests: skipped: ~/bench-test/cat has no configured build-win/" in out, out
    assert "toolkit test failed" not in out, out
    assert not any(c[2] and "ctest --test-dir" in c[2] for c in calls)
    tsv = os.path.join(d["tree"][0], "bench-logs", "golden-sessions.tsv")
    with open(tsv, encoding="utf-8") as f:
        assert f.read().splitlines()[-1].split("\t")[2] == "tests=nobuild"
    for argv in (["golden", "--only", "attract", "--tests"], ["tests"]):
        rc, out, err, calls = side(d, argv, env)
        assert any(c[2] and "ctest --test-dir" in c[2] for c in calls), argv
    # A configured tree is judged by its key, as before (the passes above
    # recorded this one).
    env = {"FAKE_TESTS_KEY": HOST_KEY + "build_win: configured\\n"}
    rc, out, err, calls = side(d, ["golden", "--only", "attract"], env)
    assert "tests: skipped: toolkit, CLI and Proton unchanged" in out, out


@with_tree
def test_tests_ship_the_configured_proton(d):
    """bench tests sends the configured PROTONPATH, exported for
    proton_run.sh (unset, it took the newest GE-Proton), and the tests key
    hashes the script as shipped: a pin change is a new key and a new run."""
    import hashlib

    from xboxrecomp_cli.bench import tests_skip

    cat = d["tree"][0]

    def tests_call(pin):
        rc, out, err, calls = side(d, ["tests"], {"FAKE_TESTS_KEY": HOST_KEY, "PROTONPATH": pin})
        assert rc == 0 and "tests: pass" in out, (out, err)
        (stdin,) = [c[2] for c in calls if c[2] and "ctest --test-dir" in c[2]]
        prefix, body = split_script(stdin)
        assert body == host_text("tests.sh"), "tests.sh not shipped whole"
        assert "\nexport PROTONPATH\n" in body
        assert 'declare -- PROTONPATH="%s"' % pin in values(prefix), prefix
        rec = tests_skip.record_path(cat, "fakehost", "~/bench-test/cat")
        with open(rec, encoding="utf-8") as f:
            parts = dict(line.rstrip("\n").split(": ", 1) for line in f)
        assert parts["script"] == hashlib.sha256(stdin.encode()).hexdigest()
        return parts["key"]

    assert tests_call("GE-Proton11-7") != tests_call("GE-Proton11-9")


@with_tree
def test_golden_only_and_kept_verdicts(d):
    cat = d["tree"][0]
    rc, out, err, _ = side(d, ["golden", "--only", "story"])
    assert golden_steps(out) == ["story"], out
    rc, out, err, _ = side(d, ["golden", "--only=stage1,attract"])
    assert golden_steps(out) == ["attract", "stage1"], out
    assert "golden: verdicts: attract FAIL-RUN, stage1 FAIL-RUN (--only: not a full pass)" in out
    # Each run dir keeps its checks and verdict; the session file a line a pass.
    logs = os.path.join(cat, "bench-logs")
    texts = [
        open(os.path.join(logs, n, "golden.txt"), encoding="utf-8").read()
        for n in sorted(os.listdir(logs))
        if os.path.isfile(os.path.join(logs, n, "golden.txt"))
    ]
    # (The fake host's runs share a second, so their stamps, and dirs, may.)
    assert texts, logs
    assert texts[-1].startswith("end: FAIL") and texts[-1].endswith("verdict: stage1 FAIL-RUN\n")
    assert "INCOMPLETE stage1/stage1-stick" in texts[-1], texts[-1]
    sessions = open(os.path.join(logs, "golden-sessions.tsv"), encoding="utf-8").read().splitlines()
    assert len(sessions) == 2, sessions
    f = sessions[1].split("\t")
    assert f[1:4] == ["golden", "tests=pass", "only=stage1,attract"] and f[-2:] == [
        "rc=1",
        "host=posix",
    ], f
    assert re.match(r"attract=\d{8}-\d{6}:FAIL-RUN$", f[4]) and f[5].startswith("stage1="), f
    assert sessions[0].split("\t")[3] == "only=story", sessions[0]
    # A name not in golden.json stops before anything runs; integrate checks
    # it before the sync.
    rc, out, err, calls = side(d, ["golden", "--only", "stroy"])
    assert rc == 1 and "--only: no scenario stroy" in err and not golden_steps(out), err
    rc, out, err, calls = side(d, ["integrate", "--golden", "--only", "stroy"])
    assert rc == 1 and "--only: no scenario stroy" in err and not calls, (err, calls)
    rc, out, err, calls = side(d, ["integrate", "--only", "story"])
    assert rc == 1 and "needs --golden" in err and not calls, err
    rc, out, err, calls = side(d, ["golden", "--only"])
    assert rc == 1 and "--only takes" in err, err


@with_tree
def test_parity_refusals(d):
    cat = d["tree"][0]
    # Not on main; then dirty; each refuses before anything is sent.
    git(cat, "checkout", "-qb", "side")
    a, _ = assert_parity(d, ["integrate"])
    assert a[0] == 1 and not a[3], a
    git(cat, "checkout", "-q", "main")
    with open(os.path.join(cat, "untracked.txt"), "w", encoding="utf-8") as f:
        f.write("x\n")
    a, _ = assert_parity(d, ["integrate"])
    assert a[0] == 1 and "is dirty" in a[2] and not a[3], a
    os.remove(os.path.join(cat, "untracked.txt"))
    marker = os.path.join(cat, "src", "recomp", ".gen-regenerating")
    open(marker, "w", encoding="utf-8").close()
    a, _ = assert_parity(d, ["sync"])
    assert a[0] == 1 and "mid-regeneration" in a[2], a
    os.remove(marker)
    a, _ = assert_parity(d, ["pacing", "--runs", "x"])
    assert a[0] == 1, a
    a, _ = assert_parity(d, ["golden", "--bogus"])
    assert a[0] == 1, a
    a, _ = assert_parity(d, ["build"], {"BENCH_HOST": ""})


@with_tree
def test_integrate_refuses_stale_gen(d):
    """A gen/ stale against its key stops integrate before any host call
    (the 2026-10-07 integrate shipped an old gen/ and failed at link);
    --stale-gen-ok goes on as before."""
    cat = d["tree"][0]
    key = os.path.join(cat, "src", "recomp", "gen.key.json")
    with open(key, encoding="utf-8") as f:
        rec = json.load(f)
    rec["toolkit"] = "older"
    with open(key, "w", encoding="utf-8") as f:
        json.dump(rec, f)
    d["n"] += 1
    rc, out, err, calls = run_side(d, "py", ["integrate"])
    assert rc == 1 and not calls, (rc, calls)
    assert "src/recomp/gen/ is stale: toolkit changed" in err, err
    assert "blinx2 analyze && blinx2 recomp" in err and "--stale-gen-ok" in err, err
    d["n"] += 1
    rc, out, err, calls = run_side(d, "py", ["integrate", "--stale-gen-ok"])
    assert rc == 0 and calls, (rc, err)


@with_game2_tree
def test_parity_second_game(d):
    """A Burnout 3-shaped game (testdata/game2): the exe, gen dir, game
    files folder (with a space) and crash tag reach the host from its
    manifest, and every host path keeps the space inside one word."""
    a, _ = assert_parity(d, ["sync", "--game-files"])
    ship = [c for c in a[3] if c[0] == "ssh" and c[2] and "dst=" in c[2]]
    assert ship and "dst=~/bench-test/b3/Second\\ Game\\ Files\n" in ship[0][2], ship
    assert "src=~/xbox-recomp/b3/Second\\ Game\\ Files\n" in ship[0][2], ship
    assert_parity(d, ["build"])
    a, _ = assert_parity(d, ["run"], {"BENCH_TIMEOUT": "30"})
    pro = [c[2] for c in a[3] if c[0] == "ssh" and c[2] and "run_game" not in c[2]]
    sent = "".join(c[2] or "" for c in a[3] if c[0] == "ssh")
    for line in (
        "EXE=game2.exe\n",
        "EXE_REL=build-win/game2.exe\n",
        "GEN_DIR=src/game/recomp/gen\n",
        "GAME_FILES=Second\\ Game\\ Files\n",
        "XBE=Second\\ Game\\ Files/default.xbe\n",
        "CRASH_TAG=\\[FAULT\\]\n",
        'TOOLCHAIN="$CLI_DIR"/src/xboxrecomp_cli/cmake/llvm-mingw-x86_64.cmake\n',
    ):
        assert line in sent, (line, pro[:1])
    assert_parity(d, ["symbolize"])
    a, _ = assert_parity(d, ["integrate"])
    assert "gen: 2 files" in a[1], (a[1], a[2])


def test_golden_refuses_unknown_dump(capsys):
    import hashlib

    from xboxrecomp_cli import manifest
    from xboxrecomp_cli.bench import BenchError
    from xboxrecomp_cli.bench.golden import check_dump

    with tempfile.TemporaryDirectory() as d:
        shutil.copy(os.path.join(GAME, "game.toml"), d)
        game = manifest.load(d)
        # No dump here: a warning, not a refusal (the host has its own).
        for xbe, ok in ((None, True), (b"other dump", False), (b"known", True)):
            if xbe is not None:
                os.makedirs(os.path.join(d, "game_files"), exist_ok=True)
                with open(game.xbe, "wb") as f:
                    f.write(xbe)
            game.m["xbe"]["sha256"].append(hashlib.sha256(b"known").hexdigest())
            try:
                check_dump(game)
                assert ok, xbe
            except BenchError as e:
                assert not ok, (xbe, e)
        assert "no game_files/default.xbe here, so the host's dump" in capsys.readouterr().err
        # Another pressing of the same code: the CLI calls it header only
        # and builds, but no golden was recorded on it.
        from test_xbe import image

        from xboxrecomp_cli import fingerprint

        secs = [(".text", 5, b"\x90" * 32), (".rdata", 0, b"r" * 16)]
        listed = image(secs)
        game.m["xbe"]["sha256"][:] = [hashlib.sha256(listed).hexdigest()]
        game.m["xbe"]["sections"] = {s.name: h for s, h in fingerprint.section_hashes(listed)}
        with open(game.xbe, "wb") as f:
            f.write(image(secs, title="Other Disc"))
        assert fingerprint.classify(open(game.xbe, "rb").read(), game.m).verdict == "header"
        try:
            check_dump(game)
            raise AssertionError("bench golden took a header-only dump")
        except BenchError as e:
            assert hashlib.sha256(listed).hexdigest()[:12] in str(e), e
        game.m["xbe"]["sha256"][:] = []
        with open(game.xbe, "wb") as f:
            f.write(b"other dump")
        check_dump(game)  # an empty list: no check


def test_golden_presets_checked():
    from xboxrecomp_cli import manifest
    from xboxrecomp_cli.bench import BenchError
    from xboxrecomp_cli.bench.golden import check_presets

    game = manifest.load(GAME)
    check_presets(game)
    game.m["input"]["presets"] = ["@attract"]
    try:
        check_presets(game)
        raise AssertionError("accepted @stage1")
    except BenchError as e:
        assert "stage1 (@stage1)" in str(e), e
    game.m["input"]["presets"] = []
    check_presets(game)


def test_verb_help_starts_nothing():
    """`bench <verb> --help` prints the usage and exits 0 before any config,
    ssh, rsync or game launch: run once passed --help on to the game, which
    the host then ran with no BENCH_TIMEOUT for 12 minutes."""
    import contextlib
    import io
    from unittest import mock

    from xboxrecomp_cli import bench, manifest

    game = manifest.load(GAME)
    usage = bench.render_help(game)

    def boom(*a, **k):
        raise AssertionError("started something: %r %r" % (a, k))

    verbs = ["setup", "build", "run", "logs", "symbolize", "shell", "integrate", "tests"]
    verbs += ["doctor", "sync", "golden", "pacing", "all"]
    with contextlib.ExitStack() as st:
        for target in ("Config", "Bench", "dispatch"):
            st.enter_context(mock.patch.object(bench, target, boom))
        st.enter_context(mock.patch.object(subprocess, "run", boom))
        st.enter_context(mock.patch.object(subprocess, "Popen", boom))
        for verb in verbs:
            for argv in ([verb, "--help"], [verb, "-h"], [verb, "--kill-game", "SCEN", "--help"]):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = bench.main(argv, game)
                assert rc == 0, (argv, rc)
                assert out.getvalue() == usage, argv
        # gc keeps its argparse usage.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = bench.main(["gc", "--help"], game)
        assert rc == 0, rc
        assert out.getvalue().startswith("usage: %s bench gc" % game.slug), out.getvalue()


def test_bench_env_file():
    from xboxrecomp_cli.bench.config import ConfigError, read_env_file

    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "bench.env")
        with open(p, "w", encoding="utf-8") as f:
            f.write("# c\n\nBENCH_HOST=me@box\nBENCH_DIR=~/x\nA='~/y z'\nB=\"p q\"\nC=a:~/b\n")
        got = read_env_file(p, home="/h")
        assert got == {
            "BENCH_HOST": "me@box",
            "BENCH_DIR": "/h/x",
            "A": "~/y z",
            "B": "p q",
            "C": "a:/h/b",
        }, got
        for bad in ("export X=1\n", "X=$HOME\n", "X=a b\n", 'X="$Y"\n', "just words\n"):
            with open(p, "w", encoding="utf-8") as f:
                f.write("# ok\n" + bad)
            try:
                read_env_file(p, home="/h")
            except ConfigError as e:
                assert "bench.env:2:" in str(e), e
            else:
                raise AssertionError("accepted %r" % bad)


def test_host_path_warning():
    from xboxrecomp_cli.bench.config import Config

    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "scripts"))
        shutil.copy(os.path.join(GAME, "game.toml"), d)
        os.makedirs(os.path.join(d, "tk"))
        home = os.path.expanduser("~")
        with open(os.path.join(d, "scripts", "bench.env"), "w", encoding="utf-8") as f:
            f.write("BENCH_HOST=h\nBENCH_DIR=~/b\nLLVM_MINGW_ROOT='~/m'\n")
        env = {"XBOXRECOMP_DIR": os.path.join(d, "tk"), "HOME": home}
        w = Config(d, env).warnings()
        # BENCH_DIR, and BENCH_PREFIX and (local mode) BENCH_GAME_FILES which
        # default under it; not the quoted one.
        assert sorted(x.split("=")[0] for x in w) == [
            "BENCH_DIR",
            "BENCH_GAME_FILES",
            "BENCH_PREFIX",
        ], w
        assert w[0].startswith("BENCH_DIR=%s/b is a path on this machine" % home), w


def test_sync_excludes_follow_gitignore():
    """Every directory .gitignore names is kept out of the project sync, or
    is synced on purpose: an untracked dist/ once sent a 5 GB bundle (with
    the game in it) to the host."""
    from xboxrecomp_cli import manifest
    from xboxrecomp_cli.bench.sync import game_excludes, synced_ignored

    game = manifest.load(GAME)
    GAME_EXCLUDES, SYNCED_IGNORED = game_excludes(game), synced_ignored(game)
    dirs = []
    with open(os.path.join(GAME, ".gitignore"), encoding="utf-8") as f:
        for line in f:
            e = line.strip()
            if not e or e[0] in "#!" or "*" in e:
                continue
            base = e.rstrip("/").rsplit("/", 1)[-1].lstrip(".")
            if e.endswith("/") or "." not in base:
                dirs.append(e.strip("/"))
    assert "dist" in dirs and "game_files" in dirs, dirs
    ex = [x.strip("/") for x in GAME_EXCLUDES]
    anchored = [x.strip("/") for x in GAME_EXCLUDES if x.startswith("/")]

    def covered(e):
        if any(e == x or e.startswith(x + "/") for x in ex if x):
            return True
        # An unanchored, slash-free exclude matches that name at any depth.
        b = e.rsplit("/", 1)[-1]
        return any(x == b and x not in anchored and "/" not in x for x in ex)

    missing = [e for e in dirs if not covered(e) and e not in SYNCED_IGNORED]
    assert not missing, "gitignored but synced to the host: %s" % missing
    for pat in ("*.7z", "*.iso", "*.xiso", "*.zip", "/wt/"):
        assert pat in GAME_EXCLUDES, pat


def test_cli_sync_excludes_follow_gitignore():
    """Every directory the CLI's .gitignore names stays out of the CLI
    sync: wizard/.tools (a read-only Go module cache) once broke it."""
    from xboxrecomp_cli.bench.sync import CLI_EXCLUDES

    root = os.path.join(HERE, "..")
    ex = [x.strip("/") for x in CLI_EXCLUDES]
    missing = []
    with open(os.path.join(root, ".gitignore"), encoding="utf-8") as f:
        for line in f:
            e = line.strip()
            if not e or e[0] in "#!" or not e.endswith("/"):
                continue
            e = e.strip("/")
            # build*/ is covered by build/ and build-*/ (the only build trees).
            if e == "build*":
                assert "build" in ex and "build-*" in ex
                continue
            if e not in ex:
                missing.append(e)
    assert not missing, "gitignored but synced to the host: %s" % missing


def test_shell_quote_matches_printf_q():
    if SKIP and "bash" in SKIP:
        print("skip: no bash")
        return
    from xboxrecomp_cli.bench.remote import quote_words, shell_quote

    words = [
        "plain",
        "",
        "two words",
        "x=1",
        "~home",
        "a=~b",
        "a,b",
        "#c",
        "d#e",
        "$HOME",
        "it's",
        'say "hi"',
        "back\\slash",
        "semi;colon",
        "é",
        "*?[]",
        "a\tb",
    ]
    got = subprocess.run(
        ["bash", "-c", 'printf "%q\\n" "$@"', "_"] + words, capture_output=True, text=True
    ).stdout.splitlines()
    for w, want in zip(words, got):
        if "\t" in w:
            continue  # bash writes $'a\tb'; ours single-quotes it: same value
        assert shell_quote(w) == want, (w, shell_quote(w), want)
    assert quote_words([]) == ""
    assert quote_words(["a", "b c"]) == "a b\\ c "


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok   %s" % name)
