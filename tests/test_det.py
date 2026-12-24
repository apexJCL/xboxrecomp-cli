"""det (det.py): the replay's arguments and environment, a fake game's run
end to end, and compare handed to the toolkit's tools/det/compare.py.

  uv run pytest tests/test_det.py
"""

import contextlib
import os
import stat
import sys
import textwrap

import pytest

from xboxrecomp_cli import det as D

FAKE_GAME = textwrap.dedent(
    """\
    #!%s
    import os
    dbg = os.environ["RECOMP_DEBUG"].split(",")
    log = [x.split("=", 1)[1] for x in dbg if x.startswith("state_hash=")][0]
    with open(log, "w") as f:
        f.write("# poll vblank vtime_100ns hash pages_changed\\n")
        for p in range(5):
            f.write("%%d %%d 0 %%016x 1\\n" %% (p, 80 + p, p * 3))
    print(os.environ["RECOMP_DEBUG"])
    """
)


class Game:
    def __init__(self, root, exe):
        self.root = str(root)
        self._exe = str(exe)

    def build_dir(self, target):
        return self.root

    def exe(self, bdir, target):
        return self._exe


def fake(tmp_path):
    exe = tmp_path / "game"
    exe.write_text(FAKE_GAME % sys.executable)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    rec = tmp_path / "route.pad"
    rec.write_text("g2:a:4\ng10:@end\n")
    return Game(tmp_path, exe), str(rec)


def test_parse_replay():
    o = D.parse_replay(["r.pad", "--backend", "d3d11", "--secs", "60", "occ_bool=0"])
    assert o["record"].endswith("r.pad") and o["backend"] == "d3d11" and o["secs"] == 60
    assert o["extra"] == [("occ_bool", "0")]
    with pytest.raises(D.DetError):
        D.parse_replay([])
    with pytest.raises(D.DetError):
        D.parse_replay(["r.pad", "--backend", "vulkan"])
    with pytest.raises(D.DetError):
        D.parse_replay(["r.pad", "other.pad"])


def test_replay_env_order_and_strip():
    base = {"RECOMP_DEBUG": "fb_dump=/x", "RECOMP_SCALE": "2", "PATH": "/bin"}
    env = D.replay_env(
        base,
        "/run",
        "/r/route.pad",
        "metal",
        [("RECOMP_DEBUG", "det_profile=/p"), ("occ_bool", "0"), ("RECOMP_TRACE", "input")],
    )
    assert "RECOMP_SCALE" not in env and env["PATH"] == "/bin"
    assert env["RECOMP_PB_BACKEND"] == "metal" and env["RECOMP_HDD_DIR"] == "/run/hdd"
    dbg = env["RECOMP_DEBUG"].split(",")
    assert dbg[:2] == ["deterministic", "state_hash=/run/state.log"]
    assert "det_profile=/p" in dbg and "occ_bool=0" in dbg and "fb_dump=/x" not in dbg
    # pad_script takes every fragment after it, so it is last.
    assert dbg[-2:] == ["pad_quit", "pad_script=@/r/route.pad"]
    assert env["RECOMP_TRACE"] == "input"


def test_default_backend():
    assert D.default_backend("macos") == "metal"
    assert D.default_backend("windows") == "d3d11" and D.default_backend("linux") == "d3d11"


def test_replay_runs_the_game(tmp_path, capsys):
    game, rec = fake(tmp_path)
    out = tmp_path / "out"
    rc = D.cmd_replay([rec, "--out", str(out)], game=game, lock=contextlib.nullcontext())
    assert rc == 0
    (d,) = os.listdir(out)
    run = out / d
    assert d.endswith("-det-route")
    assert D.polls(str(run / "state.log")) == 5
    assert (run / "exit-code").read_text().strip() == "0"
    info = (run / "run-info.txt").read_text()
    assert "polls 5" in info and "env RECOMP_DEBUG=deterministic," in info
    assert "pad_script=@" + rec in (run / "game-stdio.log").read_text()


def test_replay_compares_with_ref(tmp_path, monkeypatch):
    game, rec = fake(tmp_path)
    ref = tmp_path / "ref.log"
    ref.write_text("0 80 0 0 1\n")
    seen = []
    monkeypatch.setattr(D, "run_compare", lambda args, env=None: seen.append(args) or 1)
    rc = D.cmd_replay(
        [rec, "--out", str(tmp_path / "o"), "--ref", str(ref), "--min-polls", "3"],
        game=game,
        lock=contextlib.nullcontext(),
    )
    assert rc == 1
    (args,) = seen
    assert args[0] == str(ref) and args[1].endswith("state.log")
    assert args[2:] == ["--pages", "--min-polls", "3"]


def test_replay_missing_inputs(tmp_path):
    game, rec = fake(tmp_path)
    assert D.cmd_replay([str(tmp_path / "none.pad")], game=game) == 1
    assert D.cmd_replay([rec, "--exe", str(tmp_path / "nope")], game=game) == 1
    assert D.cmd_replay([rec, "--ref", str(tmp_path / "nope.log")], game=game) == 1


def test_run_compare_uses_the_toolkit(tmp_path, monkeypatch):
    tk = tmp_path / "tk"
    (tk / "tools" / "det").mkdir(parents=True)
    (tk / "tools" / "__init__.py").write_text("")
    (tk / "tools" / "det" / "__init__.py").write_text("")
    (tk / "tools" / "det" / "compare.py").write_text(
        "import sys\nprint(sys.argv[1:])\nsys.exit(3 if sys.argv[1] != sys.argv[2] else 0)\n"
    )
    env = {"XBOXRECOMP_DIR": str(tk), "XBOXRECOMP_PYTHON": sys.executable}
    from xboxrecomp_cli import toolkit

    monkeypatch.setattr(toolkit, "toolkit_dir", lambda e=None: str(tk))
    monkeypatch.setattr(toolkit, "tool_python", lambda e=None: sys.executable)
    assert D.run_compare(["a.log", "a.log"], env) == 0
    assert D.run_compare(["a.log", "b.log", "--pages"], env) == 3
    (tk / "tools" / "det" / "compare.py").unlink()
    assert D.run_compare(["a.log", "b.log"], env) == 2


def test_main_usage(capsys):
    assert D.main([]) == 2
    assert D.main(["--help"]) == 0
    assert D.main(["bogus"]) == 2
    assert D.main(["compare", "a.log"]) == 2


def test_replay_timeout_fails_even_on_a_match(tmp_path, monkeypatch):
    game, rec = fake(tmp_path)
    ref = tmp_path / "ref.log"
    ref.write_text("0 80 0 0 1\n")
    monkeypatch.setattr(D, "run_compare", lambda args, env=None: 0)
    monkeypatch.setattr(D, "run_game", lambda *a, **k: (None, 5.0))
    rc = D.cmd_replay(
        [rec, "--out", str(tmp_path / "o"), "--ref", str(ref)],
        game=game,
        lock=contextlib.nullcontext(),
    )
    assert rc == 1
