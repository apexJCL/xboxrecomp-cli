"""BENCH_HOST_OS=windows (bench/hosts.py): a native Windows host driven over
OpenSSH with PowerShell scripts, scp and sftp. The bench runs in-process
against test_bench_ship's tree, with fake ssh, scp and sftp first on PATH,
so each case sees what went to the host: the params each script got, the
files sent, the pulls asked for. The scripts themselves run only on the PC.

  uv run pytest tests/test_bench_windows.py
"""

import json
import os
import pathlib

import pytest
from test_bench_ship import run, tree  # noqa: F401 (the fixture)

from xboxrecomp_cli import bench as bench_pkg
from xboxrecomp_cli.bench.config import Config, ConfigError
from xboxrecomp_cli.bench.hosts import REFUSED, game_env, script_digest, seed_files, sftp_batch

BENCH_PKG = pathlib.Path(bench_pkg.__file__).parent

# ssh: the script check answers FAKE_SCRIPTS_RC (3: not there yet), ship.ps1
# lists FAKE_NEED, Get-FileHash answers FAKE_EXE_SHA, run_game.ps1 exits
# FAKE_RUN_RC, a seed's placing step (Move-Item) exits FAKE_SEED_PLACE_RC;
# hold_lock.ps1 exits FAKE_HOLD_RC, or says it holds the lock and keeps it
# (FAKE_REC/held) until its stdin ends (kept as FAKE_REC/hold-stdin), with
# FAKE_HOLD_STUCK past that, or exits FAKE_HOLD_LAPSE mid-hold.
FAKE_SSH = r"""#!/bin/bash
n=$(cat "$FAKE_REC/n" 2>/dev/null || echo 0); echo $((n + 1)) > "$FAKE_REC/n"
printf '%s\0' "$@" > "$FAKE_REC/$(printf %04d "$n")-ssh.argv"
case "$*" in
    *hold_lock.ps1*)
        [ -n "${FAKE_HOLD_RC:-}" ] && { echo "bench: FAIL held"; exit "$FAKE_HOLD_RC"; }
        echo "bench: waiting"; echo "@xbr-status locked"; : > "$FAKE_REC/held"
        [ -n "${FAKE_HOLD_LAPSE:-}" ] && { sleep 0.1; echo "bench: lapsed"; exit "$FAKE_HOLD_LAPSE"; }
        cat > "$FAKE_REC/hold-stdin"
        [ -n "${FAKE_HOLD_STUCK:-}" ] && { echo "bench: stuck"; exec sleep 60; }
        rm "$FAKE_REC/held"; echo "bench: released"; exit 0 ;;
    *Move-Item*) exit "${FAKE_SEED_PLACE_RC:-0}" ;;
    *Test-Path*) exit "${FAKE_SCRIPTS_RC:-3}" ;;
    *ship.ps1*) printf '%b' "${FAKE_NEED:-}" ;;
    *Get-FileHash*) echo "${FAKE_EXE_SHA:-none}" ;;
    *run_game.ps1*) exit "${FAKE_RUN_RC:-0}" ;;
esac
exit 0
"""
# scp: a params file is kept beside its argv; exits FAKE_SCP_RC.
FAKE_SCP = r"""#!/bin/bash
n=$(cat "$FAKE_REC/n" 2>/dev/null || echo 0); echo $((n + 1)) > "$FAKE_REC/n"
f="$FAKE_REC/$(printf %04d "$n")-scp"
printf '%s\0' "$@" > "$f.argv"
for a in "$@"; do case "$a" in *.json) cp "$a" "$f.json";; esac; done
exit "${FAKE_SCP_RC:-0}"
"""
# sftp: the batch is kept; each get of a name writes the file, unless the
# name matches FAKE_SFTP_MISS; a get of a log dir (*) writes a clean exit.
FAKE_SFTP = r"""#!/bin/bash
n=$(cat "$FAKE_REC/n" 2>/dev/null || echo 0); echo $((n + 1)) > "$FAKE_REC/n"
f="$FAKE_REC/$(printf %04d "$n")-sftp"
printf '%s\0' "$@" > "$f.argv"
while [ $# -gt 1 ]; do [ "$1" = -b ] && cp "$2" "$f.batch"; shift; done
while read -r get r l; do
    r=${r//\"/}; l=${l//\"/}
    case "$r" in *\**) printf 0 > "${l}exit-code"; : > "${l}game-stdio.log"; continue;; esac
    name=${r##*/}
    if [ -n "${FAKE_SFTP_MISS:-}" ] && [[ "$name" =~ $FAKE_SFTP_MISS ]]; then continue; fi
    echo x > "$l$name"
done < "$f.batch"
exit 0
"""

WIN = {"BENCH_HOST_OS": "windows", "BENCH_DIR": "D:/bench/bench", "BENCH_GAME_FILES": "D:/bench/gf"}
# scripts/bench.env is applied over the environment, so the host paths go
# there; the rest of WIN goes in the environment.
FILE_KEYS = ("BENCH_DIR", "BENCH_GAME_FILES")


def bench_env(t, **kv):
    """The scratch's bench.env with KV's host paths (single-quoted, as a
    Windows path needs) after its own lines."""
    with open(t["bench_env"], "w", encoding="utf-8") as f:
        f.write(t["bench_env_text"])
        for k in FILE_KEYS:
            if k in kv:
                f.write("%s='%s'\n" % (k, kv[k]) if kv[k] else "%s=\n" % k)


@pytest.fixture
def win(tree, monkeypatch):  # noqa: F811
    bindir = [
        p for p in os.environ["PATH"].split(os.pathsep) if os.path.isfile(os.path.join(p, "rsync"))
    ][0]
    for name, body in (("ssh", FAKE_SSH), ("scp", FAKE_SCP), ("sftp", FAKE_SFTP)):
        p = os.path.join(bindir, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(p, 0o755)
    tree["bench_env"] = os.path.join(tree["cat"], "scripts", "bench.env")
    tree["bench_env_text"] = open(tree["bench_env"], encoding="utf-8").read()
    bench_env(tree, **WIN)
    monkeypatch.setenv("BENCH_HOST_OS", "windows")
    return tree


def calls(t):
    """[(kind, argv, extra)] since the last call, and forget them; extra is
    a params file's JSON (scp) or an sftp batch."""
    rec = t["rec"]
    out = []
    for n in sorted(x for x in os.listdir(rec) if x.endswith(".argv")):
        base = n[: -len(".argv")]
        kind = base.split("-")[1]
        argv = open(os.path.join(rec, n), "rb").read().decode().split("\0")[:-1]
        extra = None
        if os.path.exists(os.path.join(rec, base + ".json")):
            extra = json.load(open(os.path.join(rec, base + ".json"), encoding="utf-8"))
        if os.path.exists(os.path.join(rec, base + ".batch")):
            extra = open(os.path.join(rec, base + ".batch"), encoding="utf-8").read()
        out.append((kind, argv, extra))
        for x in os.listdir(rec):
            if x.startswith(base):
                os.remove(os.path.join(rec, x))
    if os.path.exists(os.path.join(rec, "n")):
        os.remove(os.path.join(rec, "n"))
    return out


def params(cs, script):
    """The params JSON sent just before the ssh that ran SCRIPT."""
    for i, (kind, argv, _) in enumerate(cs):
        if kind == "ssh" and any(script in a for a in argv):
            return cs[i - 1][2]
    raise AssertionError("%s did not run: %s" % (script, cs))


def config(t, **env):
    """A Config from ENV alone, its host paths written to bench.env."""
    bench_env(t, **{k: env.pop(k) for k in FILE_KEYS if k in env})
    e = {"BENCH_GAME_DIR": t["cat"], "XBOXRECOMP_DIR": t["tk"], "HOME": "/h"}
    e.update(env)
    return Config(t["game"], e)


@pytest.mark.parametrize(
    "env,msg",
    [
        ({"BENCH_HOST_OS": "macos"}, "BENCH_HOST_OS=macos: use one of posix, windows"),
        ({"BENCH_HOST_OS": "windows"}, "is not set: a Windows host"),
        (dict(WIN, BENCH_GAME_FILES=""), "BENCH_GAME_FILES is not set"),
        (dict(WIN, BENCH_DIR="~/xbr"), "BENCH_DIR=~/xbr: a Windows host takes a drive path"),
        (dict(WIN, BENCH_DIR="/srv/x"), "BENCH_DIR=/srv/x: a Windows host takes a drive path"),
        (dict(WIN, BENCH_LOCK='D:/a"b'), 'BENCH_LOCK=D:/a"b: a Windows host'),
        (dict(WIN, BENCH_BUILD="host"), "BENCH_BUILD=host: a Windows host only runs"),
    ],
)
def test_config_refusals(win, env, msg):
    with pytest.raises(ConfigError, match=msg.replace("(", r"\(")):
        config(win, **dict(env))


def test_config_windows_paths(win):
    c = config(win, **dict(WIN, BENCH_DIR="D:\\bench\\bench\\", BENCH_LOCK="E:\\locks\\pc"))
    assert c.windows and c["BENCH_DIR"] == "D:/bench/bench" and c.base == "D:/bench/bench/blinx2"
    assert c["BENCH_LOCK"] == "E:/locks/pc"
    assert config(win, **WIN)["BENCH_LOCK"] == "D:/xbr/.bench-lock"
    # The POSIX host is the default and unchanged.
    bench_env(win)
    p = config(win)
    assert not p.windows and p["BENCH_HOST_OS"] == "posix" and p["BENCH_DIR"] == "~/bench-test"


@pytest.mark.parametrize(
    "bench_dir,lock",
    [
        ("D:/xbr/bench", "D:/xbr/.bench-lock"),
        # A scratch bench directory once put the lock beside itself.
        ("D:/xbr/scratch/kuf-mac-offset-bench", "D:/xbr/.bench-lock"),
        ("D:\\xbr\\scratch\\a\\b\\", "D:/xbr/.bench-lock"),
        # Another drive: still the PC's one lock, not E:'s.
        ("E:/elsewhere", "D:/xbr/.bench-lock"),
    ],
)
def test_config_lock_is_the_shared_one_whatever_bench_dir(win, bench_dir, lock):
    assert config(win, **dict(WIN, BENCH_DIR=bench_dir))["BENCH_LOCK"] == lock


@pytest.mark.parametrize("root", ["D:/", "D:\\", "E:"])
def test_config_refuses_a_drive_root(win, root):
    with pytest.raises(ConfigError, match="not its root"):
        config(win, **dict(WIN, BENCH_DIR=root))


def test_benchdb_names_the_same_lock():
    from xboxrecomp_cli.benchdb.clean import lock_path

    assert lock_path(None, []) == "D:\\xbr\\.bench-lock"


def test_config_explicit_lock_wins(win):
    c = config(win, **dict(WIN, BENCH_DIR="D:/xbr/scratch/x", BENCH_LOCK="D:/xbr/scratch/.l"))
    assert c["BENCH_LOCK"] == "D:/xbr/scratch/.l"


def test_run_game_cleanup_spares_live_runs_tasks():
    """The leftover-task sweep removes only a task whose run is gone: each
    task carries its run's lock text, checked like a stale lock."""
    ps = (BENCH_PKG / "host" / "windows" / "run_game.ps1").read_text()
    assert "-Description $mine" in ps
    sweep = ps.split("Get-ScheduledTask -TaskName 'xbr-bench-*'")[1].split("\ntry {")[0]
    assert "Test-StaleLock $d" in sweep and "-match" not in sweep
    assert sweep.index("if (-not $gone)") < sweep.index("Unregister-ScheduledTask")
    # An older CLI's task (no description) goes only once it has stopped.
    assert "$_.State)\" -ne 'Running'" in sweep


def test_game_env_joins_lists_and_resolves_run():
    env = dict(
        game_env(
            "RECOMP_TRACE=flip RECOMP_DEBUG=a RECOMP_SAVE_DIR=@run 'X=a b' RECOMP_DEBUG=b "
            "RECOMP_FB_DUMP=@run RECOMP_TRACE=pb",
            "D:/bench/bench/g/runs/r/bench-logs/s",
            "D:/bench/gf",
            "1",
            "95",
        )
    )
    log = "D:\\bench\\bench\\g\\runs\\r\\bench-logs\\s"
    assert env["RECOMP_TRACE"] == "flip,pb"
    assert env["RECOMP_DEBUG"] == "a,b,fb_dump=%s\\frames\\f,d3d11_dump=%s\\frames\\" % (log, log)
    assert env["RECOMP_SAVE_DIR"] == log + "\\save" and "RECOMP_FB_DUMP" not in env
    assert env["X"] == "a b"
    assert env["RECOMP_STDIO_LOG"] == log + "\\game-stdio.log"
    assert env["RECOMP_GAME_FILES"] == "D:\\bench\\gf"
    assert env["RECOMP_HDD_DIR"] == log + "\\hdd"
    assert env["RECOMP_WINDOW_QUIT_AFTER"] == "95"
    # No limit, no frames: neither key; a caller's game files win.
    env = dict(game_env("RECOMP_GAME_FILES=E:/g", "D:/l", "D:/gf", "0", ""))
    assert "RECOMP_WINDOW_QUIT_AFTER" not in env and "RECOMP_DEBUG" not in env
    assert env["RECOMP_GAME_FILES"] == "E:/g"


def test_sftp_batch_names_drive_paths():
    assert sftp_batch([("D:/a/frame_1.bmp", "/l/f")]) == '-get "/D:/a/frame_1.bmp" "/l/f/"\n'


def test_sftp_batch_keeps_a_glob_unquoted():
    assert sftp_batch([("D:/a b/logs/*", "/l/s")]) == '-get "/D:/a b/logs/"* "/l/s/"\n'


@pytest.mark.parametrize("cmd", sorted(REFUSED))
def test_verbs_refused(win, capsys, cmd):
    assert run(win, cmd) == 1
    err = capsys.readouterr().err
    assert "%s: not on a Windows host (BENCH_HOST_OS=windows)" % cmd in err, err
    assert calls(win) == []


def test_sync_game_files_refused(win, capsys):
    assert run(win, "sync", "--game-files") == 1
    assert (
        "copy the game files to BENCH_GAME_FILES (D:/bench/gf) by hand" in capsys.readouterr().err
    )


def test_logs_needs_a_stamp(win, capsys):
    assert run(win, "logs") == 1
    assert "name the run's stamp on a Windows host" in capsys.readouterr().err


def test_build_ships_by_scp(win, monkeypatch, capsys):
    t = win
    monkeypatch.setenv(
        "FAKE_NEED", "need build-win/cat_recomp.exe\nneed build-win/provenance.txt\n"
    )
    assert run(t, "build") == 0
    cs = calls(t)
    d = "D:/bench/bench/.xbr/host/%s" % script_digest()
    # The scripts go once per digest, digest.txt last; then ship.ps1's
    # params, ship.ps1, and only the files it named.
    assert [c[0] for c in cs] == ["ssh", "scp", "scp", "scp", "ssh", "scp"], cs
    assert cs[1][1][-1] == "fakehost:%s/" % d and cs[2][1][-2].endswith("digest.txt")
    assert sorted(os.path.basename(a) for a in cs[1][1] if a.endswith(".ps1")) == [
        "build.ps1",
        "hold_lock.ps1",
        "launch.ps1",
        "prune_frames.ps1",
        "run_game.ps1",
        "ship.ps1",
    ]
    p = cs[3][2]
    assert p["run_dir"] == "D:/bench/bench/blinx2/runs/" + p["files"][0][2][:12]
    assert p["exact"] == "build-win"
    assert [f[1] for f in p["files"]] == [
        "cat_recomp.exe",
        "cat_recomp.pdb",
        "config.default.toml",
        "provenance.txt",
    ]
    assert cs[3][1][-1] == "fakehost:D:/bench/bench/.xbr/params/"
    assert 'ship.ps1" -Params "D:/bench/bench/.xbr/params/ship-' in cs[4][1][-1]
    sent = cs[5][1]
    assert [os.path.basename(a) for a in sent[-3:-1]] == ["cat_recomp.exe", "provenance.txt"]
    assert sent[-1] == "fakehost:%s/build-win/" % p["run_dir"]


def test_run_sends_env_and_pulls_logs(win, monkeypatch, capsys):
    t = win
    monkeypatch.setenv("BENCH_ENV", "RECOMP_TRACE=flip RECOMP_SAVE_DIR=@run")
    monkeypatch.setenv("BENCH_TIMEOUT", "30")
    assert run(t, "build") == 0
    calls(t)
    monkeypatch.setenv("FAKE_SCRIPTS_RC", "0")
    assert run(t, "run") == 0
    cs = calls(t)
    # The scripts are there and ship.ps1 needs nothing: only params go.
    assert [c for c in cs if c[0] == "scp" and c[2] is None] == []
    p = params(cs, "run_game.ps1")
    env = dict(p["env"])
    assert env["RECOMP_SAVE_DIR"].endswith("\\bench-logs\\%s\\save" % p["stamp"])
    assert env["RECOMP_TRACE"] == "flip" and env["RECOMP_WINDOW_QUIT_AFTER"] == "30"
    assert p["timeout"] == 30 and p["lock"] == "D:/xbr/.bench-lock" and not p["lock_held"]
    assert p["expect_sha"] == params(cs, "ship.ps1")["files"][0][2]
    assert p["exe_rel"] == "build-win/cat_recomp.exe" and p["game_files"] == "D:/bench/gf"
    assert p["owner"].startswith("bench blinx2 %s " % p["stamp"])
    assert p["launch"].endswith("/launch.ps1")
    batch = cs[-1][2]
    assert batch == '-get "/%s/"* "%s/"\n' % (
        p["log"],
        os.path.join(t["cat"], "bench-logs", p["stamp"]),
    )


@pytest.mark.parametrize(
    "rc,msg",
    [
        (75, "D:/xbr/.bench-lock was held for an hour; nothing ran"),
        (76, "is no longer the one this command shipped"),
        (77, "D:/xbr/.bench-lock cannot be created on the host (access denied)"),
        (2, "the host did not start the game (exit 2"),
    ],
)
def test_run_failures_name_the_cause(win, monkeypatch, capsys, rc, msg):
    assert run(win, "build") == 0
    monkeypatch.setenv("FAKE_RUN_RC", str(rc))
    assert run(win, "run") == 1
    assert msg in capsys.readouterr().err


def test_integrate_checks_the_host_sha(win, monkeypatch, capsys):
    from xboxrecomp_cli.bench import Bench
    from xboxrecomp_cli.bench import ship as ship_mod

    t = win
    assert run(t, "build") == 0
    b = Bench(config(t, **WIN))
    ship_mod.resolve(b.cfg)
    monkeypatch.setenv("FAKE_SCRIPTS_RC", "0")
    monkeypatch.setenv("FAKE_EXE_SHA", "abc")
    rc, out = b.host.exe_sha()
    assert rc == 0 and out == "abc  %s/build-win/cat_recomp.exe\n" % b.cfg.remote_game


def test_pull_frames_names_the_missing(win, monkeypatch, tmp_path):
    from xboxrecomp_cli.bench import Bench

    monkeypatch.setenv("FAKE_SFTP_MISS", "^frame_2")
    b = Bench(config(win, **WIN))
    missing = b.host.pull_frames("20261024-120000", ["frame_1.bmp", "frame_2.bmp"], str(tmp_path))
    assert missing == ["frame_2.bmp"] and (tmp_path / "frame_1.bmp").exists()
    assert b.host.pull_frames("s", [], str(tmp_path)) == []


def fake_golden_py(monkeypatch, out, seen):
    """bench.golden's golden_py, answering every call with (0, OUT) and
    recording its arguments in SEEN; a pulls call (stdout=f) writes OUT."""
    from xboxrecomp_cli.bench import golden as bg

    def golden_py(b, *args, stdout=None, capture=False):
        seen.append(args)
        if stdout is not None:
            stdout.write(out)
        return 0, out

    monkeypatch.setattr(bg, "golden_py", golden_py)


def test_check_each_marks_only_windows_and_keeps_known(win, monkeypatch, tmp_path):
    from xboxrecomp_cli.bench import Bench
    from xboxrecomp_cli.bench import golden as bg

    text = "KNOWN    s/f\ngolden: KNOWN s/f: TRACK-42\ngolden: PASS-with-known (1 KNOWN)\n"
    for cfg, host_os in ((config(win, **WIN), ["--host-os", "windows"]), (config(win), [])):
        seen = []
        fake_golden_py(monkeypatch, text, seen)
        log = tmp_path / ("w" if host_os else "p")
        log.mkdir()
        notes = {"s": (str(log), ["end: ok"], 0, 0)}
        assert bg.check_each(Bench(cfg), {"s": ("st", str(log), True)}, notes, False) == 0
        # The Deck's argv is today's: no --host-os, so it ignores the marking.
        assert seen[0][1 : 1 + len(host_os)] == tuple(host_os) and seen[0][0] == "check"
        assert ("--host-os" in seen[0]) == bool(host_os)
        assert notes["s"][4] == "pass-with-known"
        assert (log / "golden.txt").read_text().endswith("verdict: s pass-with-known\n")


def test_known_scenario_is_not_pruned(win, tmp_path):
    from xboxrecomp_cli.bench import Bench
    from xboxrecomp_cli.bench import golden as bg

    frames = tmp_path / "frames"
    frames.mkdir()
    (frames / "flip_00080.bmp").write_bytes(b"x")
    b = Bench(config(win, **WIN))
    bg.prune(b, {"s": ("20261024-120000", str(frames), True)}, {"s": (3, [])})
    assert (frames / "flip_00080.bmp").exists()


def test_pull_windows_gets_frames_and_pulls(win, monkeypatch, capsys, tmp_path):
    from xboxrecomp_cli.bench import Bench
    from xboxrecomp_cli.bench import golden as bg

    seen = []
    fake_golden_py(monkeypatch, "flip_00080.bmp\nflip_00081.bmp\n", seen)
    monkeypatch.setenv("FAKE_SFTP_MISS", "^(frame_2|flip_00081)")
    b = Bench(config(win, **WIN))
    log = tmp_path / "log"
    (log / "frames").mkdir(parents=True)
    calls(win)
    bg.pull_windows(b, "s", "20261024-120000", str(log), ["1", "2"])
    out = capsys.readouterr().out
    assert "golden: s frame_2 was not dumped" in out
    assert "golden: s: some flip dumps were not pulled" in out
    assert (log / "frames" / "frame_1.bmp").exists() and (
        log / "frames" / "flip_00080.bmp"
    ).exists()
    assert seen == [("pulls", "s", str(log / "game-stdio.log"))]
    batches = [e for k, _, e in calls(win) if k == "sftp"]
    remote = "/D:/bench/bench/blinx2/bench-logs/20261024-120000/frames"
    # Both spellings asked for, PNG first: the run's toolkit picks one.
    assert '-get "%s/frame_1.png"' % remote in batches[0]
    assert '-get "%s/frame_1.bmp"' % remote in batches[0]
    assert '-get "%s/flip_00081.png"' % remote in batches[1]
    assert '-get "%s/flip_00081.bmp"' % remote in batches[1]


def test_game_env_keeps_the_shader_cache_in_the_base():
    env = dict(game_env("", "D:/b/g/runs/r/bench-logs/s", "D:/gf", "0", "", "D:/b/g/shader-cache"))
    assert env["RECOMP_DXBC_CACHE"] == "D:\\b\\g\\shader-cache"
    assert env["RECOMP_HDD_DIR"] == "D:\\b\\g\\runs\\r\\bench-logs\\s\\hdd"
    # A scenario's own setting wins.
    env = dict(game_env("RECOMP_DXBC_CACHE=0", "D:/l", "D:/gf", "0", "", "D:/c"))
    assert env["RECOMP_DXBC_CACHE"] == "0"


def test_ship_sends_shaders_to_their_own_directories(win, monkeypatch):
    # The presets are the ship's only subdirectory: a bench run with
    # present.shader finds them beside the exe, as a package does.
    t = win
    d = os.path.join(t["cat"], "build-win", "shaders", "crt")
    os.makedirs(d)
    for p in (os.path.join(d, "a.slang"), os.path.join(d, "..", "crt.slangp")):
        with open(p, "w", encoding="utf-8") as f:
            f.write("x\n")
    monkeypatch.setenv(
        "FAKE_NEED", "need build-win/shaders/crt.slangp\nneed build-win/shaders/crt/a.slang\n"
    )
    assert run(t, "build") == 0
    cs = calls(t)
    p = [e for k, _, e in cs if k == "scp" and e][-1]
    names = [f[1] for f in p["files"]]
    assert "shaders/crt.slangp" in names and "shaders/crt/a.slang" in names
    sends = [argv for k, argv, e in cs if k == "scp" and not e and "slang" in " ".join(argv)]
    assert sorted(a[-1].rsplit("/build-win/", 1)[1] for a in sends) == ["shaders/", "shaders/crt/"]


def test_ship_scripts_handle_shaders():
    ps = (BENCH_PKG / "host" / "windows" / "ship.ps1").read_text(encoding="utf-8")
    assert "-Recurse -LiteralPath (Join-Path $exact 'shaders')" in ps
    # The seed copies the flat files and shaders/ only: the pruning keeps
    # just those exact, so another directory would linger unlisted.
    assert "Get-ChildItem -File -LiteralPath $seed | Copy-Item -Destination $exact" in ps
    assert "Copy-Item -Recurse -LiteralPath $s -Destination $exact" in ps
    assert "Get-ChildItem -LiteralPath $seed |" not in ps
    build = (BENCH_PKG / "host" / "windows" / "build.ps1").read_text(encoding="utf-8")
    assert "$rel.Replace('\\', '/')" in build


@pytest.mark.parametrize(
    "script",
    [
        "bench/host/windows/build.ps1",
        "bench/host/windows/run_game.ps1",
        "benchdb/host/clean_apply.ps1",
    ],
)
def test_lock_wait_treats_a_lock_being_deleted_as_held(script):
    """While its holder deletes the lock (delete pending), CreateNew throws
    UnauthorizedAccess, not IOException: each wait loop retries on both,
    and an empty read of the lock never tries the stale takeover."""
    ps = (BENCH_PKG.parent / script).read_text(encoding="utf-8")
    assert ps.count("[IO.FileMode]::CreateNew") == 1
    wait = ps.split("[IO.FileMode]::CreateNew")[1]
    catch = wait[wait.index("} catch [") :].split("{", 1)[0]
    assert "[System.IO.IOException]" in catch
    assert "[System.UnauthorizedAccessException]" in catch
    body = wait.split(catch, 1)[1]
    read = body[: body.index("Test-StaleLock")]
    assert "Get-Content -Raw" in read and read.rstrip().endswith("-and (")
    assert "Start-Sleep -Seconds 5" in body
    # The wider catch keeps its bounds: an hour for a held lock, and about a
    # minute (12 tries 5 s apart) of access denied with no lock text to read,
    # which is no write access rather than a delete pending.
    loop = body[: body.index("Start-Sleep -Seconds 5")]
    assert "TotalSeconds -ge 3600" in loop and "exit 75" in loop
    assert "[System.UnauthorizedAccessException] -and -not $" in loop
    assert "$denied -ge 12" in loop and "access denied" in loop and "exit 77" in loop
    # An empty read (the lock being released) never prints an empty holder.
    assert "'(being released)'" in loop and "held by: $who" in loop
    # Only access denied is a delete pending; any other empty read is not.
    assert "elseif ($e -is [System.UnauthorizedAccessException]) { '(being released)' }" in loop
    assert "'(an empty or unreadable lock file)'" in loop
    assert "held by: $held" not in loop and "held by: $text" not in loop


def test_game_env_resolves_seeds():
    # bench golden's @seed: paths: the hdd seed becomes the run's hdd\ copy
    # (disk and save dir, over @run), a pad script the @file the game opens.
    log = "D:/b/g/bench-logs/s"
    text = (
        "RECOMP_SAVE_DIR=@run RECOMP_HDD_DIR=@seed:D:/b/g/golden-seeds/fx/hdd "
        "RECOMP_PAD_SCRIPT=@seed:D:/b/g/golden-seeds/fx/a.pad "
        "RECOMP_DEBUG=fb_dump_at=60,pad_script=@seed:D:/b/g/golden-seeds/fx/b.pad,pad_record=r.pad"
    )
    env = dict(game_env(text, log, "D:/gf", "0", ""))
    w = "D:\\b\\g\\bench-logs\\s"
    assert env["RECOMP_HDD_DIR"] == env["RECOMP_SAVE_DIR"] == w + "\\hdd"
    assert env["RECOMP_PAD_SCRIPT"] == "@D:\\b\\g\\golden-seeds\\fx\\a.pad"
    assert env["RECOMP_DEBUG"] == (
        "fb_dump_at=60,pad_script=@D:\\b\\g\\golden-seeds\\fx\\b.pad,pad_record=r.pad"
    )
    assert seed_files(text) == (
        "D:/b/g/golden-seeds/fx/hdd",
        ["D:/b/g/golden-seeds/fx/a.pad", "D:/b/g/golden-seeds/fx/b.pad"],
    )
    # No seed: the run's own fresh hdd, nothing to copy.
    assert seed_files("RECOMP_HDD_DIR=D:/x RECOMP_PAD_SCRIPT=@D:/p") == ("", [])
    assert dict(game_env("", log, "D:/gf", "0", ""))["RECOMP_HDD_DIR"] == w + "\\hdd"


def test_run_sends_the_seeds_to_run_game(win, monkeypatch):
    t = win
    monkeypatch.setenv(
        "BENCH_ENV",
        "RECOMP_HDD_DIR=@seed:D:/bench/bench/blinx2/golden-seeds/fx/hdd "
        "RECOMP_PAD_SCRIPT=@seed:D:/bench/bench/blinx2/golden-seeds/fx/a.pad",
    )
    assert run(t, "build") == 0
    calls(t)
    monkeypatch.setenv("FAKE_SCRIPTS_RC", "0")
    assert run(t, "run") == 0
    p = params(calls(t), "run_game.ps1")
    assert p["hdd_seed"] == "D:/bench/bench/blinx2/golden-seeds/fx/hdd"
    assert p["pad_files"] == ["D:/bench/bench/blinx2/golden-seeds/fx/a.pad"]
    env = dict(p["env"])
    assert env["RECOMP_HDD_DIR"].endswith("\\bench-logs\\%s\\hdd" % p["stamp"])
    assert env["RECOMP_SAVE_DIR"] == env["RECOMP_HDD_DIR"]


def test_send_seed_by_scp(win, tmp_path, monkeypatch):
    # A seed tree goes by scp -r, entry by entry, into dst.part, which
    # replaces dst once whole; its sha256 is written beside it last. A
    # current one is not sent again; a pad file goes to dst.part too.
    from types import SimpleNamespace

    from xboxrecomp_cli.bench.hosts import WindowsHost, tree_digest

    seed = tmp_path / "hdd"
    (seed / "UDATA" / "5345000a").mkdir(parents=True)
    (seed / "UDATA" / "5345000a" / "save").write_bytes(b"s")
    (seed / "SOURCE.txt").write_text("x")
    pad = tmp_path / "a.pad"
    pad.write_text("f10:a\n")
    said = []
    b = SimpleNamespace(cfg=SimpleNamespace(), say=said.append)
    h = WindowsHost(b, target="pc", base="D:/b")
    dst = "D:/b/g/golden-seeds/fx/hdd"
    assert h.send_seed(str(seed), dst) == 0
    cs = calls(win)
    assert [c[0] for c in cs] == ["ssh", "scp", "ssh"]
    check, scp, mark = (c[1] for c in cs)
    assert check[-1].startswith(
        "powershell -NoProfile -NonInteractive -Command \"$ErrorActionPreference = 'Stop'; "
    )
    assert "Test-Path -LiteralPath $m" in check[-1] and "'%s.sha256'" % dst in check[-1]
    # A stale part is cleared, and one that will not go stops the send.
    assert "$t = '%s.part'" % dst in check[-1]
    assert "Remove-Item -Recurse -Force -LiteralPath $t }; " in check[-1]
    # Exit 4 says why on the host's stdout, which the controller shows.
    assert "{ Write-Host ('golden: cannot remove ' + $t); exit 4 }" in check[-1]
    assert "New-Item -ItemType Directory -Force -Path '%s.part'" % dst in check[-1]
    assert "-r" in scp and scp[-1] == "pc:%s.part/" % dst
    assert scp[-3:-1] == [str(seed / "SOURCE.txt"), str(seed / "UDATA")]
    assert mark[-1].startswith(
        "powershell -NoProfile -NonInteractive -Command \"$ErrorActionPreference = 'Stop'; "
    )
    assert "IsReadOnly = $false" in mark[-1]
    # The old copy goes first and must be gone; the part takes its place;
    # the marker comes last.
    place = mark[-1]
    assert (
        place.index("Remove-Item -Recurse -Force -LiteralPath $d")
        < place.index("{ Write-Host ('golden: cannot remove ' + $d); exit 4 }")
        < place.index("Move-Item -LiteralPath $t -Destination $d")
        < place.index("Set-Content")
    )
    assert place.endswith("-LiteralPath $m '%s'\"" % tree_digest(str(seed)))
    # The host answers 0: its copy is current, nothing goes.
    monkeypatch.setenv("FAKE_SCRIPTS_RC", "0")
    assert h.send_seed(str(seed), dst) == 0
    assert [c[0] for c in calls(win)] == ["ssh"] and "is current" in said[-1]
    monkeypatch.setenv("FAKE_SCRIPTS_RC", "3")
    assert h.send_seed(str(pad), "D:/b/g/golden-seeds/fx/a.pad") == 0
    check, scp, _ = (c[1] for c in calls(win))
    assert "New-Item -ItemType Directory -Force -Path 'D:/b/g/golden-seeds/fx'" in check[-1]
    assert "-r" not in scp and scp[-2:] == [str(pad), "pc:D:/b/g/golden-seeds/fx/a.pad.part"]
    # A changed seed has another digest.
    (seed / "SOURCE.txt").write_text("y")
    assert tree_digest(str(seed)) != mark[-1].rsplit("'", 2)[1] != ""


def test_send_seed_failures(win, tmp_path, monkeypatch):
    # Each failing step fails the send with its code, and no later step
    # runs: the marker is written only once the new copy is in place.
    from types import SimpleNamespace

    from xboxrecomp_cli.bench.hosts import WindowsHost

    seed = tmp_path / "hdd"
    (seed / "UDATA").mkdir(parents=True)
    (seed / "UDATA" / "save").write_bytes(b"s")
    h = WindowsHost(
        SimpleNamespace(cfg=SimpleNamespace(), say=lambda m: None), target="pc", base="D:/b"
    )
    dst = "D:/b/g/golden-seeds/fx/hdd"

    def steps():
        return [c[0] for c in calls(win)]

    # The check: a stale dst.part that will not go (4), or a delete that
    # throws under Stop (1).
    for rc in (4, 1):
        monkeypatch.setenv("FAKE_SCRIPTS_RC", str(rc))
        assert h.send_seed(str(seed), dst) == rc
        assert steps() == ["ssh"]
    monkeypatch.setenv("FAKE_SCRIPTS_RC", "3")
    # scp: what arrived of the part is removed at once (the seed lock is
    # held, so no other send owns it).
    monkeypatch.setenv("FAKE_SCP_RC", "1")
    assert h.send_seed(str(seed), dst) == 1
    cs = calls(win)
    assert [c[0] for c in cs] == ["ssh", "scp", "ssh"]
    assert "$t = '%s.part'; if (Test-Path -LiteralPath $t) { Remove-Item" % dst in cs[2][1][-1]
    pad = tmp_path / "a.pad"
    pad.write_text("f10:a\n")
    assert h.send_seed(str(pad), dst + ".pad") == 1
    cs = calls(win)
    assert [c[0] for c in cs] == ["ssh", "scp", "ssh"]
    assert "$t = '%s.pad.part'" % dst in cs[2][1][-1]
    monkeypatch.delenv("FAKE_SCP_RC")
    # Placing: the old dst will not go (4), or the move or the marker
    # write throws (1).
    for rc in (4, 1):
        monkeypatch.setenv("FAKE_SEED_PLACE_RC", str(rc))
        assert h.send_seed(str(seed), dst) == rc
        assert steps() == ["ssh", "scp", "ssh"]


def lock_host(win):
    from types import SimpleNamespace

    from xboxrecomp_cli.bench.hosts import WindowsHost

    class Cfg(dict):
        pass

    cfg = Cfg(BENCH_LOCK="D:/xbr/.bench-lock")
    cfg.game = SimpleNamespace(slug="blinx2")
    return WindowsHost(SimpleNamespace(cfg=cfg, say=lambda m: None), target="pc", base="D:/b")


def test_held_lock_holds_until_the_block_ends(win, capsys):
    # hold_lock.ps1 over one ssh session: the block runs once it says it
    # has the lock, and the lock goes when its stdin closes after it.
    h = lock_host(win)
    held = os.path.join(win["rec"], "held")
    with h.held_lock("golden-seeds"):
        assert os.path.exists(held)
    assert not os.path.exists(held)
    cs = calls(win)
    params = [c[2] for c in cs if c[0] == "scp" and c[2]]
    assert params[-1]["lock"] == "D:/xbr/.bench-lock"
    assert params[-1]["owner"].startswith("bench blinx2 golden-seeds ")
    assert params[-1]["max_s"] == 1800 and params[-1]["lease_s"] == 60
    # A block shorter than a beat sends only the release.
    with open(os.path.join(win["rec"], "hold-stdin"), "rb") as f:
        assert f.read() == b"x"
    assert "hold_lock.ps1" in cs[-1][1][-1]
    # Its other lines are shown; the status line is not.
    out = capsys.readouterr().out
    assert "bench: waiting" in out and "bench: released" in out and "@xbr-status" not in out
    # A failing block still lets the lock go.
    with pytest.raises(RuntimeError):
        with h.held_lock("golden-seeds"):
            raise RuntimeError("x")
    assert not os.path.exists(held)


def test_held_lock_renews_its_lease(win, monkeypatch):
    # The hold is renewed with a '.' each beat and released with an 'x'
    # (a half-open session never shows hold_lock.ps1 its stdin's end).
    import time

    from xboxrecomp_cli.bench import hosts

    monkeypatch.setattr(hosts, "HOLD_BEAT_S", 0.05)
    with lock_host(win).held_lock("golden-seeds"):
        time.sleep(0.4)
    with open(os.path.join(win["rec"], "hold-stdin"), "rb") as f:
        sent = f.read()
    assert sent.endswith(b"x") and set(sent[:-1]) == {ord(".")} and len(sent) >= 3


@pytest.mark.parametrize("rc", [78, 0])
def test_held_lock_reports_a_lock_let_go_mid_block(win, monkeypatch, capsys, rc):
    # The holder gone before the 'x' (78: its lease or max_s ran out; 0:
    # its stdin ended, the session dropped): the block ran partly
    # unlocked, so the hold fails once the block is done, and the lapse
    # is shown as it happens. The beats stop on the dead session quietly.
    import time

    from xboxrecomp_cli.bench import hosts
    from xboxrecomp_cli.bench.remote import BenchError

    monkeypatch.setenv("FAKE_HOLD_LAPSE", str(rc))
    monkeypatch.setattr(hosts, "HOLD_BEAT_S", 0.05)
    ran = []
    with pytest.raises(
        BenchError, match="let D:/xbr/.bench-lock go during the block \\(exit %d" % rc
    ):
        with lock_host(win).held_lock("golden-seeds"):
            time.sleep(0.5)
            ran.append(capsys.readouterr().out)
    assert len(ran) == 1 and "bench: lapsed" in ran[0]


def test_held_lock_lets_go_when_the_block_fails(win, monkeypatch):
    # An error in the block stops the beats, still sends the 'x', and is
    # the error raised.
    import time

    from xboxrecomp_cli.bench import hosts

    monkeypatch.setattr(hosts, "HOLD_BEAT_S", 0.05)
    with pytest.raises(RuntimeError, match="boom"):
        with lock_host(win).held_lock("golden-seeds"):
            time.sleep(0.3)
            raise RuntimeError("boom")
    assert not os.path.exists(os.path.join(win["rec"], "held"))
    with open(os.path.join(win["rec"], "hold-stdin"), "rb") as f:
        sent = f.read()
    assert sent.endswith(b"x") and set(sent[:-1]) == {ord(".")} and len(sent) >= 3


def test_held_lock_drops_a_holder_that_stays(win, monkeypatch, capsys):
    # A holder that never sees its stdin end (a half-open session) does
    # not hang the controller: the session goes HOLD_RELEASE_S after.
    import time

    from xboxrecomp_cli.bench import hosts

    monkeypatch.setenv("FAKE_HOLD_STUCK", "1")
    monkeypatch.setattr(hosts, "HOLD_RELEASE_S", 1)
    h = lock_host(win)
    t0 = time.monotonic()
    with h.held_lock("golden-seeds", max_s=90):
        pass
    assert time.monotonic() - t0 < 30
    params = [c[2] for c in calls(win) if c[0] == "scp" and c[2]]
    assert params[-1]["max_s"] == 90
    out = capsys.readouterr().out
    assert "did not give D:/xbr/.bench-lock up 1s after the end" in out
    assert "bench: stuck" in out


@pytest.mark.parametrize(
    "rc,says",
    [(75, "was held for an hour"), (77, "access denied"), (79, "not a pipe"), (1, "exit 1")],
)
def test_held_lock_fails_without_the_lock(win, monkeypatch, capsys, rc, says):
    from xboxrecomp_cli.bench.remote import BenchError

    monkeypatch.setenv("FAKE_HOLD_RC", str(rc))
    ran = []
    with pytest.raises(BenchError, match=says):
        with lock_host(win).held_lock("golden-seeds"):
            ran.append(1)
    assert ran == [] and "bench: FAIL held" in capsys.readouterr().out


def test_hold_lock_ps1_takes_the_lock_as_run_game():
    # Same lock text, takeover and exits as run_game.ps1: a holder of
    # either kind is seen, waited for and taken over by the other.
    hold = (BENCH_PKG / "host" / "windows" / "hold_lock.ps1").read_text(encoding="utf-8")
    run = (BENCH_PKG / "host" / "windows" / "run_game.ps1").read_text(encoding="utf-8")
    for line in (
        "function Test-StaleLock([string]$text) {",
        "    if ($text -notmatch '^bench .* pid=(\\d+) start=(\\d+)\\s*$') { return $false }",
        "[IO.FileMode]::CreateNew",
        "exit 75",
        "exit 77",
    ):
        assert line in hold and line in run, line
    assert '$mine = "$($p.owner) pid=$PID start=' in hold
    rest = hold[hold.index("Write-Output '@xbr-status locked'") :]
    # A lease: an 'x' or stdin's end releases it, and so do lease_s with
    # no byte and max_s in all. Polled with PeekNamedPipe, never a
    # blocking read: under Windows OpenSSH one misses what comes after it.
    assert "$maxS = if ($p.max_s) { [int]$p.max_s } else { 1800 }" in hold
    assert "$leaseS = if ($p.lease_s) { [int]$p.lease_s } else { 60 }" in hold
    take = hold.index("[IO.FileMode]::CreateNew")
    assert hold.index("Add-Type -Namespace XbrHold") < take
    # A stdin it cannot poll fails before the lock (79); a controller gone
    # ends the wait for it.
    assert hold.index("exit 79") < take
    wait = hold[take : hold.index("Write-Output '@xbr-status locked'")]
    assert "if ((Get-StdinAvail) -lt 0) {" in wait
    assert "$avail = Get-StdinAvail" in rest
    assert "$stdin.Read($buf, 0, [Math]::Min($buf.Length, $avail))" in rest
    # A Stopwatch times the lease (local time jumps at DST), and a lapse
    # exits 78 after the finally, which removes only this holder's text.
    assert "[Diagnostics.Stopwatch]::StartNew()" in rest and "(Get-Date)" not in rest
    assert rest.count("$lapsed = $true") == 3 and "if ($peekErr -ne 109) {" in rest
    assert rest.index("} finally {") < rest.index("if ($lapsed) { exit 78 }")
    assert "$n -eq 0 -or [Text.Encoding]::ASCII.GetString($buf, 0, $n).Contains('x')" in rest
    assert "if ($now - $leaseLast -ge $leaseS) {" in rest
    assert "if ($now -ge $maxS) {" in rest
    assert "[Console]::In." not in hold and ".ReadAsync(" not in hold
    assert "-eq $mine) {\n        Remove-Item -LiteralPath $p.lock" in rest


def test_run_game_ps1_copies_the_hdd_seed():
    ps = (BENCH_PKG / "host" / "windows" / "run_game.ps1").read_text(encoding="utf-8")
    block = ps[ps.index("if ($p.hdd_seed) {") :]
    block = block[: block.index("$envLine =")]
    # Checked like run_game.sh's: a directory with a UDATA\.
    assert "-PathType Container" in block and "'UDATA'" in block
    assert "Copy-Item -Recurse -Force -Destination $seeded" in block
    assert "$_.IsReadOnly = $false" in block
    assert "foreach ($f in @($p.pad_files" in block and "-PathType Leaf" in block
    # Under the lock, after the run's log dir exists; gone however it ends.
    assert ps.index('"$log\\frames"') < ps.index("if ($p.hdd_seed) {")
    fin = ps[ps.rindex("} finally {") :]
    assert "Remove-Item -Recurse -Force -LiteralPath $seeded" in fin
    # A copy the cleanup could not remove is reported, not dropped.
    left = fin[fin.index("Remove-Item -Recurse -Force -LiteralPath $seeded") :]
    assert left.index("if (Test-Path -LiteralPath $seeded) {") < left.index('"$log\\warnings.txt"')
    assert ps.index("$seeded = $null") < ps.index("try {\n    # The exe this command shipped")


def test_run_sends_odd_values_unchanged(win, monkeypatch):
    """The Windows host gets the same words as the POSIX one (the
    params JSON, no shell): ; $ ` and quotes reach the game as written."""
    from test_bench_launch_env import ODD_ENV, ODD_WORDS

    t = win
    monkeypatch.setenv("BENCH_ENV", ODD_ENV)
    assert run(t, "build") == 0
    calls(t)
    monkeypatch.setenv("FAKE_SCRIPTS_RC", "0")
    assert run(t, "run") == 0
    env = dict(params(calls(t), "run_game.ps1")["env"])
    for w in ODD_WORDS:
        k, v = w.split("=", 1)
        assert env[k] == v, (k, env.get(k))
