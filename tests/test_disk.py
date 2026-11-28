"""The free-space floor (disk.py): the workspace's [disk] table, which
commands are heavy or light, the refusal's top consumers and benchdb plan
line, and --low-disk-ok. The free space is always faked: no test fills a
disk."""

import os

import pytest
from test_second_game import game2_tree

from xboxrecomp_cli import bench, build, disk, host, main
from xboxrecomp_cli.benchdb import config as bconfig

GB = disk.GB


def ws(d, table="[disk]\nmin_free_gb = 80\n"):
    """A workspace config in d (where find() walks up to it)."""
    p = os.path.join(d, "benchdb.toml")
    with open(p, "w", encoding="utf-8") as f:
        f.write(table)
    return p


@pytest.fixture
def free(monkeypatch):
    """Set the free bytes every check sees: free.n = ..."""

    class F:
        n = 500 * GB

    monkeypatch.setattr(disk, "free_bytes", lambda path: F.n)
    return F


@pytest.fixture
def top(monkeypatch):
    """The consumers a refusal lists, without sizing anything."""
    rows = [(120 * GB, os.path.join("wt", "big")), (40 * GB, os.path.join("runs", "ab"))]
    monkeypatch.setattr(disk, "consumers", lambda root, n=disk.TOP: rows)
    return rows


# ── the flag and the tiers ───────────────────────────────────────────────


def test_take_flag():
    assert disk.take_flag(["golden", "run", "--low-disk-ok", "a"]) == (["golden", "run", "a"], True)
    assert disk.take_flag(["golden", "run"]) == (["golden", "run"], False)
    # After --, it belongs to the tool the arguments go to.
    assert disk.take_flag(["build", "--", "--low-disk-ok"]) == (
        ["build", "--", "--low-disk-ok"],
        False,
    )


@pytest.mark.parametrize(
    "argv, want",
    [
        (["build", "macos"], disk.HEAVY),
        (["all"], disk.HEAVY),
        (["package", "windows"], disk.HEAVY),
        (["package", "windows", "--plan", "--json"], None),
        (["extract"], disk.HEAVY),
        (["extract", "--list"], None),
        (["extract", "delta-check", "edits/M21.toml"], None),
        (["golden", "run", "SCEN"], disk.HEAVY),
        (["golden", "play", "SCEN"], disk.HEAVY),
        (["golden", "check"], None),
        (["golden", "plan"], None),
        (["frames", "compact", "d"], disk.LIGHT),
        (["build", "--help"], None),
        (["doctor"], None),
        (["clean", "--yes"], None),
        ([], None),
    ],
)
def test_tier(argv, want):
    assert disk.tier(argv) == want


@pytest.mark.parametrize(
    "cmd, local, build_host, want",
    [
        ("build", True, "", disk.HEAVY),
        ("all", True, "", disk.HEAVY),
        ("integrate", True, "", disk.HEAVY),
        # The PC compiles: this machine pulls an exe.
        ("build", True, "pc", disk.LIGHT),
        ("integrate", True, "pc", disk.LIGHT),
        # The bench host compiles a synced tree.
        ("build", False, "", disk.LIGHT),
        ("buildhost", True, "pc", disk.LIGHT),
        ("golden", True, "", disk.LIGHT),
        ("run", True, "", disk.LIGHT),
        ("logs", True, "", disk.LIGHT),
        ("doctor", True, "", None),
        ("shell", True, "", None),
        ("gc", True, "", None),
    ],
)
def test_bench_tier(cmd, local, build_host, want):
    assert disk.bench_tier(cmd, local, build_host) == want


# ── the config ───────────────────────────────────────────────────────────


def test_floors(d):
    assert disk.floors(None) is None
    assert disk.floors(ws(d, "")) == {
        disk.HEAVY: disk.DEFAULT_MIN_FREE_GB * GB,
        disk.LIGHT: disk.DEFAULT_LIGHT_MIN_FREE_GB * GB,
    }
    assert disk.floors(ws(d, "[disk]\nmin_free_gb = 80\nlight_min_free_gb = 0.5\n")) == {
        disk.HEAVY: 80 * GB,
        disk.LIGHT: GB // 2,
    }
    for bad, why in (
        ("[disk]\nmin_free = 80\n", "disk.min_free: unknown key"),
        ("[disk]\nmin_free_gb = -1\n", "want a number"),
        ('[disk]\nmin_free_gb = "80"\n', "want a number"),
        ("[disk]\nmin_free_gb = true\n", "want a number"),
        ("disk = 3\n", "not a table"),
    ):
        with pytest.raises(host.CliError, match=why):
            disk.floors(ws(d, bad))


def test_benchdb_reads_a_config_with_disk(d):
    """benchdb's own reader takes the table it does not use."""
    with pytest.raises(bconfig.ConfigError, match="bogus"):
        bconfig.load(ws(d, "[bogus]\n"))
    bconfig.load(ws(d, 'db = "bench.db"\n[disk]\nmin_free_gb = 80\n'))


def test_find_config_walks_up_and_takes_the_env(d, monkeypatch):
    p = ws(d)
    sub = os.path.join(d, "a", "b")
    os.makedirs(sub)
    assert disk.find_config(sub) == p
    other = os.path.join(d, "a", "benchdb.toml")
    with open(other, "w", encoding="utf-8") as f:
        f.write("")
    monkeypatch.setenv("BENCHDB_CONFIG", p)
    assert disk.find_config(sub) == p
    # A $BENCHDB_CONFIG that names nothing is no floor, not an error here.
    monkeypatch.setenv("BENCHDB_CONFIG", os.path.join(d, "gone.toml"))
    assert disk.find_config(sub) is None


# ── the check ────────────────────────────────────────────────────────────


def test_check_refuses_under_the_floor(d, free, top, capsys):
    cfg = ws(d)
    free.n = 50 * GB
    with pytest.raises(host.Refusal) as e:
        disk.check(disk.HEAVY, d)
    assert e.value.code == "low-disk"
    text = str(e.value)
    assert "50.0 GB free" in text and "floor of 80.0 GB" in text and cfg in text
    assert "min_free_gb" in text
    # The top consumers, largest first, and the plan line naming them.
    assert text.index("120.0 GB") < text.index("40.0 GB")
    plan = [line for line in text.splitlines() if "benchdb plan" in line][0]
    assert "BENCHDB_CONFIG=%s benchdb plan ./wt/big ./runs/ab" % cfg in plan
    assert plan.split(": ", 1)[1].startswith("cd %s && " % d)
    assert "--low-disk-ok" in text
    # The light floor (2 GB by default) lets the same disk through.
    disk.check(disk.LIGHT, d)
    # --low-disk-ok: a warning, once.
    disk.check(disk.HEAVY, d, low_ok=True)
    assert "WARNING: disk: 50.0 GB free, under the floor of 80.0 GB" in capsys.readouterr().out


def test_check_passes(d, free, top):
    disk.check(disk.HEAVY, d)  # no config: a player's machine
    ws(d)
    free.n = 80 * GB
    disk.check(disk.HEAVY, d)
    disk.check(None, d)
    free.n = None  # the free figure is unknown
    disk.check(disk.HEAVY, d)
    ws(d, "[disk]\nmin_free_gb = 0\nlight_min_free_gb = 0\n")
    free.n = 0
    disk.check(disk.HEAVY, d)
    disk.check(disk.LIGHT, d)


def test_refusal_when_sizing_times_out(d, free, monkeypatch):
    ws(d)
    free.n = GB
    monkeypatch.setattr(disk, "consumers", lambda root, n=disk.TOP: None)
    with pytest.raises(host.Refusal) as e:
        disk.check(disk.HEAVY, d)
    assert "took too long" in str(e.value)
    assert str(e.value).count("benchdb plan") == 1


# ── the consumers ────────────────────────────────────────────────────────


def tree(d, files):
    for rel, n in files.items():
        p = os.path.join(d, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"x" * n)


def test_entries(d):
    tree(d, {"wt/a/x.bin": 1, "wt/b": 1, "disc.iso": 1})
    os.makedirs(os.path.join(d, "empty"))
    os.symlink(os.path.join(d, "wt"), os.path.join(d, "link"))
    assert disk.entries(d) == [
        "disc.iso",
        "empty",
        "link",
        os.path.join("wt", "a"),
        os.path.join("wt", "b"),
    ]


def test_consumers_du_and_walk(d, monkeypatch):
    tree(
        d,
        {
            "wt/big/a/b.bin": 400_000,
            "wt/small/c.bin": 10_000,
            "runs/x/frames/1.bmp": 200_000,
            "runs/y.log": 50_000,
            "disc.iso": 300_000,
        },
    )
    want = [
        os.path.join("wt", "big"),
        "disc.iso",
        os.path.join("runs", "x"),
        os.path.join("runs", "y.log"),
        os.path.join("wt", "small"),
    ]
    for walker in ("du", "walk"):
        if walker == "walk":
            # A host without du (Windows) walks instead.
            monkeypatch.setattr(disk.shutil, "which", lambda name: None)
        elif not disk.shutil.which("du"):
            continue
        got = disk.consumers(d)
        assert [r for _n, r in got] == want, walker
        assert got[0][0] >= 400_000
    assert len(disk.consumers(d, n=2)) == 2


def test_walk_deadline(d):
    tree(d, {"a/b/c.bin": 10})
    assert disk._walk(d, disk.entries(d), 0) is None


def test_du_timeout_does_not_fall_back_to_a_walk(d, monkeypatch):
    """du and the walk share one deadline: a du that timed out is not
    followed by a fresh walk, so a refusal never waits twice the cap."""
    tree(d, {"a/b/c.bin": 10})
    monkeypatch.setattr(disk.shutil, "which", lambda name: "/usr/bin/du")
    seen = []

    def du(du, root, paths, deadline, run=None):
        seen.append(deadline)
        return None

    def walk(root, paths, deadline):
        raise AssertionError("walked after du timed out")

    monkeypatch.setattr(disk, "_du", du)
    monkeypatch.setattr(disk, "_walk", walk)
    assert disk.consumers(d) is None
    assert len(seen) == 1


def test_du_passes_the_deadline_left(d):
    """Each du chunk gets only what is left of the one deadline."""
    tree(d, {"a/b/c.bin": 10})
    got = []

    def run(cmd, timeout, **kw):
        got.append(timeout)
        raise disk.subprocess.TimeoutExpired(cmd, timeout)

    assert disk._du("du", d, disk.entries(d), disk.time.monotonic() + 5, run=run) is None
    assert 0 < got[0] <= 5
    assert disk._du("du", d, disk.entries(d), 0, run=run) is None
    assert len(got) == 1


# ── the commands ─────────────────────────────────────────────────────────


def test_build_refused_and_low_disk_ok(d, free, top, monkeypatch, capsys):
    with game2_tree(d) as (G, _):
        ws(G.root)
        free.n = 10 * GB
        called = []
        monkeypatch.setattr(build, "build", lambda *a, **k: called.append(k) or G.xbe)
        assert main.main(["--game", G.root, "build", "macos"]) == 1
        err = capsys.readouterr().err
        assert "under the floor of 80.0 GB" in err
        assert err.rstrip().endswith("refused: low-disk")
        assert not called
        assert main.main(["--game", G.root, "build", "macos", "--low-disk-ok"]) == 0
        assert called
        assert "WARNING: disk:" in capsys.readouterr().out
        # The flag is for this run only: the next one refuses again.
        assert main.main(["--game", G.root, "build", "macos"]) == 1


def test_package_plan_is_not_checked(d, free, top, monkeypatch):
    with game2_tree(d) as (G, _):
        ws(G.root)
        free.n = GB
        seen = []
        # register() reads the name when main runs, so the patch is what runs.
        monkeypatch.setattr(main, "cmd_package", lambda a: seen.append(a.plan) or 0)
        assert main.main(["--game", G.root, "package", "windows", "--plan"]) == 0
        assert main.main(["--game", G.root, "package", "windows"]) == 1
        assert seen == [True]


def test_golden_run_refused_tool_not_started(d, free, top, monkeypatch, capsys):
    with game2_tree(d) as (G, _):
        ws(G.root)
        free.n = GB
        started = []
        monkeypatch.setattr(main, "tool_argv", lambda name, argv: started.append(argv) or 0)
        assert main.main(["--game", G.root, "golden", "run", "SCEN"]) == 1
        assert "refused: low-disk" in capsys.readouterr().err
        assert main.main(["--game", G.root, "golden", "check"]) == 0
        assert main.main(["--game", G.root, "golden", "run", "--low-disk-ok", "SCEN"]) == 0
        # The tool never sees the flag.
        assert started == [["check"], ["run", "SCEN"]]


def test_frames_compact_light_floor(d, free, top, monkeypatch, capsys):
    from xboxrecomp_cli import frames

    ws(d)
    ran = []
    monkeypatch.setattr(frames, "main", lambda argv, root, prog: ran.append(argv) or 0)
    free.n = 5 * GB  # under 80, over the light 2
    assert main.main(["--game", d, "frames", "compact", "x"]) == 0
    free.n = GB
    assert main.main(["--game", d, "frames", "compact", "x"]) == 1
    assert "light_min_free_gb" in capsys.readouterr().err
    assert main.main(["--game", d, "frames", "compact", "--low-disk-ok", "x"]) == 0
    assert ran == [["compact", "x"], ["compact", "x"]]


def test_bench_checks_where_it_builds(d, free, top, monkeypatch, capsys):
    """A local bench build is heavy; with BENCH_BUILD_HOST the PC compiles
    and this machine only pulls the exe, so a Mac under its floor still
    starts it."""
    with game2_tree(d) as (G, _):
        ws(G.root)
        free.n = 10 * GB
        ran = []
        monkeypatch.setattr(bench, "dispatch", lambda b, cmd, argv: ran.append(cmd) or 0)
        for k in ("BENCH_BUILD_HOST", "BENCH_BUILD_DIR", "BENCH_BUILD"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("BENCH_HOST", "user@bench")
        assert main.main(["--game", G.root, "bench", "build"]) == 1
        assert "bench: refused: low-disk" in capsys.readouterr().err
        assert main.main(["--game", G.root, "bench", "build", "--low-disk-ok"]) == 0
        assert main.main(["--game", G.root, "bench", "golden"]) == 0
        monkeypatch.setenv("BENCH_BUILD_HOST", "pc")
        monkeypatch.setenv("BENCH_BUILD_DIR", "D:/xbr/build-bench")
        assert main.main(["--game", G.root, "bench", "integrate", "--golden"]) == 0
        assert ran == ["build", "golden", "integrate"]
        # Under the light floor too: even a pull refuses.
        free.n = GB
        assert main.main(["--game", G.root, "bench", "integrate"]) == 1


@pytest.mark.parametrize(
    "body, why",
    [
        ('[disk]\nmin_free_gb = "80"\n', "disk.min_free_gb: want a number"),
        ("[disk]\nmin_free_gib = 80\n", "disk.min_free_gib: unknown key"),
    ],
)
def test_bench_reports_a_bad_disk_table(d, free, top, monkeypatch, capsys, body, why):
    """A malformed [disk] is one bench: line and exit 1, not a traceback."""
    with game2_tree(d) as (G, _):
        ws(G.root, body)
        free.n = 500 * GB
        monkeypatch.setattr(bench, "dispatch", lambda b, cmd, argv: 0)
        for k in ("BENCH_BUILD_HOST", "BENCH_BUILD_DIR", "BENCH_BUILD"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("BENCH_HOST", "user@bench")
        assert main.main(["--game", G.root, "bench", "golden"]) == 1
        err = capsys.readouterr().err
        assert err.startswith("bench: ") and why in err
        assert "Traceback" not in err
