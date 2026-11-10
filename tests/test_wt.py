"""xbr wt: worktree sets on temp git repos (a workspace with a game repo, a
toolkit-like repo and a nested one)."""

import os
import subprocess

import pytest

from xboxrecomp_cli import disk, main, wt
from xboxrecomp_cli.benchdb import config as bconfig
from xboxrecomp_cli.package import lib as plib_mod

GAME_TOML = """\
[pipeline]
gen = "src/gen"
out = "analysis"
"""


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", cwd] + list(args), check=True, capture_output=True, text=True
    ).stdout.strip()


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def repo(path, branch, tracked, untracked=()):
    os.makedirs(path)
    git(path, "init", "-q", "-b", branch)
    for rel, text in tracked.items():
        write(os.path.join(path, rel), text)
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "init")
    for rel in untracked:
        write(os.path.join(path, rel), "u:" + rel)


@pytest.fixture
def ws(tmp_path, monkeypatch):
    for k in ("NAME", "EMAIL"):
        monkeypatch.setenv("GIT_AUTHOR_" + k, "t" if k == "NAME" else "t@example.com")
        monkeypatch.setenv("GIT_COMMITTER_" + k, "t" if k == "NAME" else "t@example.com")
    monkeypatch.delenv("BENCHDB_CONFIG", raising=False)
    root = os.path.realpath(str(tmp_path / "ws"))
    os.makedirs(os.path.join(root, "bench-logs"))
    write(
        os.path.join(root, "benchdb.toml"),
        '[roots.wt]\npath = "wt"\nkind = "worktrees"\npattern = ["[a-z]+"]\n\n'
        '[clean.integration]\ntk = "port"\n\n'
        '[wt.repos.tk]\nlink = ["third_party/llvm"]\n',
    )
    game = os.path.join(root, "game")
    repo(
        game,
        "main",
        {
            "game.toml": GAME_TOML,
            ".gitignore": "/game_files\nanalysis/disasm/\nanalysis/golden/frames/\nsrc/gen/\n"
            "/.venv*\nbench-logs\n/third_party\nbuild/\n",
            "analysis/golden/golden.json": "{}",
            "src/main.c": "int main;",
        },
        [
            "game_files/default.xbe",
            "analysis/disasm/a.txt",
            "analysis/golden/frames/f.png",
            "src/gen/x.c",
            ".venv/bin/python",
            "third_party/tool",
            "build/CMakeCache.txt",
        ],
    )
    os.symlink("../bench-logs", os.path.join(game, "bench-logs"))
    tk = os.path.join(root, "tk")
    repo(
        tk,
        "main",
        {
            "third_party/fonts/a.ttf": "f",
            "src/k.c": "k",
            ".gitignore": "/third_party/llvm\n/.venv\n",
        },
        ["third_party/llvm/bin", ".venv/x"],
    )
    git(tk, "checkout", "-q", "-b", "port")
    repo(os.path.join(root, "grp", "sub"), "main", {"a": "a"})
    return root


def run(*args, cwd=None):
    if cwd:
        old = os.getcwd()
        os.chdir(cwd)
    try:
        return main.main(["wt"] + list(args))
    finally:
        if cwd:
            os.chdir(old)


def head(path):
    return git(path, "rev-parse", "--abbrev-ref", "HEAD")


def test_new_makes_the_set_from_inside_a_main_checkout(ws, capsys):
    # The cwd is the game's main checkout: the case a relative worktree add
    # got wrong.
    assert run("new", "a", "game", "tk", cwd=os.path.join(ws, "game", "src")) == 0
    g, t = os.path.join(ws, "wt", "a", "game"), os.path.join(ws, "wt", "a", "tk")
    assert not os.path.exists(os.path.join(ws, "game", "wt"))
    assert not os.path.exists(os.path.join(ws, "game", "src", "wt"))
    assert head(g) == "a" and head(t) == "a"
    assert git(t, "rev-parse", "HEAD") == git(os.path.join(ws, "tk"), "rev-parse", "port")
    # Links: absolute real paths, the relative bench-logs link included.
    for rel in ("game_files", ".venv", "third_party"):
        p = os.path.join(g, rel)
        assert os.path.islink(p) and os.readlink(p) == os.path.join(ws, "game", rel)
    assert os.readlink(os.path.join(g, "bench-logs")) == os.path.join(ws, "bench-logs")
    # Clones: real files; the tracked golden.json stays the branch's.
    for rel in ("analysis/disasm/a.txt", "analysis/golden/frames/f.png", "src/gen/x.c"):
        p = os.path.join(g, rel)
        assert os.path.isfile(p) and not os.path.islink(p)
        assert not os.path.islink(os.path.dirname(p))
    assert not os.path.islink(os.path.join(g, "analysis"))
    assert git(g, "status", "--porcelain") == ""
    assert not os.path.exists(os.path.join(g, "build"))
    # The toolkit: the config's link inside a partly tracked folder, no venv.
    assert os.path.islink(os.path.join(t, "third_party", "llvm"))
    assert not os.path.islink(os.path.join(t, "third_party"))
    assert os.path.isfile(os.path.join(t, "third_party", "fonts", "a.ttf"))
    assert not os.path.lexists(os.path.join(t, ".venv"))
    out = capsys.readouterr().out
    assert "worktree remove --force %s" % g in out
    assert "WARNING" not in out


def test_unignored_link_warns(ws, capsys):
    game = os.path.join(ws, "game")
    with open(os.path.join(game, ".gitignore"), encoding="utf-8") as f:
        text = f.read()
    write(os.path.join(game, ".gitignore"), text.replace("/game_files\n", "game_files/\n"))
    git(game, "commit", "-q", "-am", "slash")
    assert run("new", "a", "game", "--workspace", ws) == 0
    out = capsys.readouterr().out
    assert "git does not ignore the link game_files" in out
    assert "link .venv" not in out


def test_dry_run_writes_nothing(ws, capsys):
    before = git(os.path.join(ws, "game"), "branch", "--list")
    assert run("new", "a", "game", "tk", "--dry-run", "--workspace", ws) == 0
    assert not os.path.exists(os.path.join(ws, "wt"))
    assert git(os.path.join(ws, "game"), "branch", "--list") == before
    out = capsys.readouterr().out
    assert (
        "git -C %s worktree add -b a %s main"
        % (
            os.path.join(ws, "game"),
            os.path.join(ws, "wt", "a", "game"),
        )
        in out
    )
    assert "port ([clean.integration] tk" in out
    assert (
        "link  %s -> %s"
        % (
            os.path.join(ws, "wt", "a", "game", "game_files"),
            os.path.join(ws, "game", "game_files"),
        )
        in out
    )
    assert "clone %s <- " % os.path.join(ws, "wt", "a", "game", "analysis", "disasm") in out


def test_existing_dir_refuses_unless_add(ws, capsys):
    os.makedirs(os.path.join(ws, "wt", "a"))
    assert run("new", "a", "game", "--workspace", ws) == 1
    err = capsys.readouterr().err
    assert "refused: wt-exists" in err and "nothing was written" in err
    assert run("new", "a", "game", "--add", "--workspace", ws) == 0
    # The repo's own dir always refuses, even with --add.
    assert run("new", "a", "game", "--add", "--branch", "other", "--workspace", ws) == 1
    assert "refused: wt-exists" in capsys.readouterr().err


def test_branch_in_use_refuses(ws, capsys):
    game = os.path.join(ws, "game")
    git(game, "worktree", "add", "-q", "-b", "b", os.path.join(ws, "elsewhere"))
    assert run("new", "x", "game", "--branch", "b", "--workspace", ws) == 1
    err = capsys.readouterr().err
    assert "refused: branch-in-use" in err and os.path.join(ws, "elsewhere") in err
    # The main checkout's own branch too.
    assert run("new", "x", "game", "--branch", "main", "--workspace", ws) == 1
    assert "refused: branch-in-use" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(ws, "wt"))


def test_dirty_main_checkout_does_not_matter(ws):
    game = os.path.join(ws, "game")
    write(os.path.join(game, "src", "main.c"), "dirty")
    assert run("new", "a", "game", "--workspace", ws) == 0
    with open(os.path.join(ws, "wt", "a", "game", "src", "main.c"), encoding="utf-8") as f:
        assert f.read() == "int main;"


def test_existing_branch_is_reused(ws, capsys):
    game = os.path.join(ws, "game")
    git(game, "branch", "c")
    write(os.path.join(game, "n"), "n")
    git(game, "add", "n")
    git(game, "commit", "-q", "-m", "n")
    assert run("new", "c", "game", "--workspace", ws) == 0
    assert "existing branch c" in capsys.readouterr().out
    dst = os.path.join(ws, "wt", "c", "game")
    assert head(dst) == "c" and not os.path.exists(os.path.join(dst, "n"))


def test_per_repo_branch_and_base(ws):
    assert (
        run(
            "new",
            "a",
            "game",
            "tk",
            "--branch",
            "game=feat/x",
            "--base",
            "tk=main",
            "--workspace",
            ws,
        )
        == 0
    )
    assert head(os.path.join(ws, "wt", "a", "game")) == "feat/x"
    t = os.path.join(ws, "wt", "a", "tk")
    assert head(t) == "a"
    assert git(t, "rev-parse", "HEAD") == git(os.path.join(ws, "tk"), "rev-parse", "main")


@pytest.mark.parametrize(
    "args,code",
    [
        (["new", "a", "nope"], "unknown-repo"),
        (["new", "a", "game", "--base", "nope=main"], "unknown-repo"),
        (["new", "../a", "game"], "bad-name"),
        (["new", "..", "game"], "bad-name"),
        (["new", "a", "game", "--base", "no-such-branch"], "no-base"),
    ],
)
def test_refusals(ws, capsys, args, code):
    assert run(*(args + ["--workspace", ws])) == 1
    assert "refused: %s" % code in capsys.readouterr().err
    assert not os.path.exists(os.path.join(ws, "wt"))


def test_detached_main_needs_a_base(ws, capsys):
    sub = os.path.join(ws, "grp", "sub")
    git(sub, "checkout", "-q", "--detach")
    assert run("new", "a", "grp/sub", "--workspace", ws) == 1
    assert "refused: no-base" in capsys.readouterr().err
    assert run("new", "a", "grp/sub", "--base", "main", "--workspace", ws) == 0
    assert head(os.path.join(ws, "wt", "a", "grp", "sub")) == "a"


def test_disk_floor(ws, capsys):
    with open(os.path.join(ws, "benchdb.toml"), "a", encoding="utf-8") as f:
        f.write("\n[disk]\nmin_free_gb = 1000000000\n")
    assert run("new", "a", "game", "--workspace", ws) == 1
    assert "refused: low-disk" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(ws, "wt"))
    assert run("new", "a", "game", "--workspace", ws, disk.FLAG) == 0


def test_copy_fallback(ws, monkeypatch, capsys):
    monkeypatch.setattr(plib_mod, "_clonefile", lambda: None)
    assert run("new", "a", "game", "--dry-run", "--workspace", ws) == 0
    assert "(copy, " in capsys.readouterr().out
    assert run("new", "a", "game", "--workspace", ws) == 0
    p = os.path.join(ws, "wt", "a", "game", "analysis", "disasm", "a.txt")
    with open(p, encoding="utf-8") as f:
        assert f.read() == "u:analysis/disasm/a.txt"
    # The copies count against the floor when they cannot be clones.
    with open(os.path.join(ws, "benchdb.toml"), "a", encoding="utf-8") as f:
        f.write("\n[disk]\nmin_free_gb = 1\n")
    monkeypatch.setattr(disk, "free_bytes", lambda path: disk.GB + 10)
    assert run("new", "b", "game", "--branch", "b", "--workspace", ws) == 1
    err = capsys.readouterr().err
    assert "plain copies" in err and "refused: low-disk" in err


def test_repos_lists_main_checkouts_only(ws, capsys):
    assert run("new", "a", "game", "--workspace", ws) == 0
    capsys.readouterr()
    assert run("repos", "--workspace", ws) == 0
    out = capsys.readouterr().out
    names = [
        line.split()[0] for line in out.splitlines() if not line.startswith((" ", "workspace"))
    ]
    assert names == ["game", "grp/sub", "tk"]
    assert "port ([clean.integration] tk)" in out


def test_no_workspace(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("BENCHDB_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main.main(["wt", "repos"]) == 1
    assert "refused: no-workspace" in capsys.readouterr().err


def test_config_errors(ws, capsys):
    with open(os.path.join(ws, "benchdb.toml"), "a", encoding="utf-8") as f:
        f.write('\n[wt.repos.game]\nlnk = ["x"]\n')
    assert run("repos", "--workspace", ws) == 1
    assert "wt.repos.game.lnk: unknown key" in capsys.readouterr().err


def test_benchdb_accepts_the_wt_table(ws):
    cfg = bconfig.load(os.path.join(ws, "benchdb.toml"))
    assert cfg.path == os.path.join(ws, "benchdb.toml")


def test_entries_recurse_only_into_tracked_dirs(tmp_path):
    main_dir = str(tmp_path)
    write(os.path.join(main_dir, "a", "t.txt"), "t")
    write(os.path.join(main_dir, "a", "u", "x"), "x")
    out = []
    wt.entries(main_dir, "a", "clone", {"a/t.txt"}, {"a"}, out)
    assert [x.dst for x in out] == ["a/u"]


@pytest.mark.parametrize(
    "args",
    [
        ["new", "a..b", "game"],
        ["new", "x.lock", "game"],
        ["new", "q.", "game"],
        ["new", "a", "game", "--branch", "bad..x"],
        ["new", "a", "game", "tk", "--branch", "tk=-x"],
        ["new", "a", "game", "tk", "--branch", "tk=x.lock"],
    ],
)
def test_bad_branch_names_refuse_before_any_write(ws, capsys, args):
    assert run(*(args + ["--workspace", ws])) == 1
    assert "refused: bad-name" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(ws, "wt"))
    assert git(os.path.join(ws, "game"), "branch", "--list", "a") == ""


def test_bare_base_never_overrides_a_configured_base(ws, capsys):
    # tk's base comes from [clean.integration]; a bare --base meant for the
    # game must not move it.
    assert run("new", "a", "game", "tk", "--base", "main", "--dry-run", "--workspace", ws) == 1
    err = capsys.readouterr().err
    assert "refused: base-conflict" in err and "--base tk=main" in err
    # The bare base still serves a repo with no configured base.
    assert run("new", "a", "game", "--base", "main", "--workspace", ws) == 0
    assert "off main (--base main," in capsys.readouterr().out
    # REPO=BASE is the override, and the plan line says so.
    assert run("new", "b", "tk", "--base", "tk=main", "--dry-run", "--workspace", ws) == 0
    out = capsys.readouterr().out
    assert "off main (--base tk=main, overriding [clean.integration] tk port" in out
    # A bare base equal to the configured one is no conflict.
    assert run("new", "c", "tk", "--base", "port", "--dry-run", "--workspace", ws) == 0


def test_base_for_an_existing_branch_refuses(ws, capsys):
    git(os.path.join(ws, "game"), "branch", "c")
    assert run("new", "c", "game", "--base", "main", "--workspace", ws) == 1
    assert "refused: base-unused" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(ws, "wt"))
    assert run("new", "c", "game", "--workspace", ws) == 0


def fail_add_for(monkeypatch, path):
    real = wt.subprocess.run

    def fake(cmd, *a, **k):
        if "worktree" in cmd and "add" in cmd and path in cmd:
            return subprocess.CompletedProcess(cmd, 1, stdout="boom", stderr="")
        return real(cmd, *a, **k)

    monkeypatch.setattr(wt.subprocess, "run", fake)


def test_partial_failure_keeps_made_worktrees_and_no_empty_dirs(ws, monkeypatch, capsys):
    fail_add_for(monkeypatch, os.path.join(ws, "grp", "sub"))
    assert run("new", "a", "game", "grp/sub", "--base", "grp/sub=main", "--workspace", ws) == 1
    err = capsys.readouterr().err
    g = os.path.join(ws, "wt", "a", "game")
    assert head(g) == "a"
    assert "worktree remove --force %s" % g in err and "boom" in err
    assert not os.path.exists(os.path.join(ws, "wt", "a", "grp"))


def test_failure_on_the_first_repo_leaves_no_wt_dir(ws, monkeypatch, capsys):
    fail_add_for(monkeypatch, os.path.join(ws, "game"))
    assert run("new", "a", "game", "--workspace", ws) == 1
    assert "boom" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(ws, "wt"))


def test_add_a_repo_to_a_populated_set(ws):
    assert run("new", "a", "game", "--workspace", ws) == 0
    g = os.path.join(ws, "wt", "a", "game")
    write(os.path.join(g, "work.txt"), "w")
    assert run("new", "a", "tk", "--add", "--workspace", ws) == 0
    assert head(os.path.join(ws, "wt", "a", "tk")) == "a"
    assert os.path.isfile(os.path.join(g, "work.txt")) and head(g) == "a"


def test_symlinks_in_a_clone_keep_working(ws):
    game = os.path.join(ws, "game")
    # Inside a cloned folder: kept as a link, relative, resolving in the copy.
    os.symlink("a.txt", os.path.join(game, "analysis", "disasm", "l.txt"))
    # A cloned entry that is itself a relative link: points at the real path.
    os.symlink("disasm", os.path.join(game, "analysis", "shots"))
    assert run("new", "a", "game", "--workspace", ws) == 0
    g = os.path.join(ws, "wt", "a", "game", "analysis")
    inner = os.path.join(g, "disasm", "l.txt")
    assert os.path.islink(inner) and os.readlink(inner) == "a.txt"
    with open(inner, encoding="utf-8") as f:
        assert f.read() == "u:analysis/disasm/a.txt"
    top = os.path.join(g, "shots")
    assert os.readlink(top) == os.path.join(game, "analysis", "disasm")


def test_venv_glob_links_every_match(ws):
    write(os.path.join(ws, "game", ".venv-ghidra", "x"), "x")
    assert run("new", "a", "game", "--workspace", ws) == 0
    g = os.path.join(ws, "wt", "a", "game")
    for rel in (".venv", ".venv-ghidra"):
        assert os.readlink(os.path.join(g, rel)) == os.path.join(ws, "game", rel)


def test_nested_rule_is_skipped_not_written_through_the_link(ws, capsys):
    with open(os.path.join(ws, "benchdb.toml"), "a", encoding="utf-8") as f:
        f.write('\n[wt.repos.game]\nclone = ["third_party/tool"]\n')
    assert run("new", "a", "game", "--workspace", ws) == 0
    assert "skip clone third_party/tool: inside the link of third_party" in capsys.readouterr().out
    assert sorted(os.listdir(os.path.join(ws, "game", "third_party"))) == ["tool"]


def test_set_inside_a_main_checkout_refuses(ws, capsys):
    with open(os.path.join(ws, "benchdb.toml"), "a", encoding="utf-8") as f:
        f.write('\n[wt]\ndir = "game/wt"\n')
    assert run("new", "a", "tk", "--workspace", ws) == 1
    assert "refused: wt-in-repo" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(ws, "game", "wt"))


def test_symlinked_set_into_a_repo_refuses_with_add(ws, capsys):
    os.makedirs(os.path.join(ws, "wt"))
    os.symlink(os.path.join(ws, "tk"), os.path.join(ws, "wt", "a"))
    assert run("new", "a", "game", "--add", "--workspace", ws) == 1
    assert "refused: wt-in-repo" in capsys.readouterr().err


@pytest.mark.parametrize(
    "table",
    [
        '[wt.repos."../x"]\nbase = "main"\n',
        '[wt.repos.x]\npath = "/abs/x"\n',
        '[wt.repos.x]\npath = "a/../../x"\n',
        '[wt.repos.game]\nlink = ["../outside"]\n',
    ],
)
def test_repo_keys_stay_inside_the_workspace(ws, capsys, table):
    with open(os.path.join(ws, "benchdb.toml"), "a", encoding="utf-8") as f:
        f.write("\n" + table)
    assert run("repos", "--workspace", ws) == 1
    assert "absolute or has .." in capsys.readouterr().err


@pytest.mark.parametrize("outer_first", [True, False])
def test_nest_finds_the_outer_entry_in_either_order(outer_first):
    outer = wt.Action("clone", "/m/analysis", "analysis")
    inner = wt.Action("link", "/m/analysis/disasm", "analysis/disasm")
    other = wt.Action("link", "/m/analysis-x", "analysis-x")
    acts = [outer, other, inner] if outer_first else [inner, other, outer]
    kept, skipped = wt.nest(acts)
    assert kept == [a for a in acts if a is not inner]
    assert skipped == [(inner, outer)]


@pytest.mark.parametrize(
    "table,warning",
    [
        # Links come before clones: the inner rule is planned first.
        ('link = ["data/sub"]\nclone = ["data"]\n', "skip link data/sub: inside the clone of data"),
        ('link = ["data"]\nclone = ["data/sub"]\n', "skip clone data/sub: inside the link of data"),
    ],
)
def test_nested_rules_in_either_order(ws, capsys, table, warning):
    game = os.path.join(ws, "game")
    write(os.path.join(game, "data", "sub", "x"), "x")
    write(os.path.join(game, "data", "y"), "y")
    with open(os.path.join(game, ".gitignore"), "a", encoding="utf-8") as f:
        f.write("/data\n")
    git(game, "commit", "-q", "-am", "ignore data")
    with open(os.path.join(ws, "benchdb.toml"), "a", encoding="utf-8") as f:
        f.write("\n[wt.repos.game]\n" + table)
    assert run("new", "a", "game", "--workspace", ws) == 0
    assert warning in capsys.readouterr().out
    d = os.path.join(ws, "wt", "a", "game", "data")
    with open(os.path.join(d, "sub", "x"), encoding="utf-8") as f:
        assert f.read() == "x"
    assert sorted(os.listdir(os.path.join(game, "data"))) == ["sub", "y"]
    assert sorted(os.listdir(os.path.join(game, "data", "sub"))) == ["x"]


def test_gen_key_comes_with_gen(ws):
    game = os.path.join(ws, "game")
    write(os.path.join(game, "src", "gen.key.json"), '{"k": 1}')
    with open(os.path.join(game, ".gitignore"), "a", encoding="utf-8") as f:
        f.write("/src/gen.key.json\n")
    git(game, "commit", "-q", "-am", "ignore the key")
    assert run("new", "a", "game", "--workspace", ws) == 0
    p = os.path.join(ws, "wt", "a", "game", "src", "gen.key.json")
    assert os.path.isfile(p) and not os.path.islink(p)
    with open(p, encoding="utf-8") as f:
        assert f.read() == '{"k": 1}'
    assert git(os.path.join(ws, "wt", "a", "game"), "status", "--porcelain") == ""


def test_gen_key_at_the_repo_root(ws):
    game = os.path.join(ws, "game")
    write(os.path.join(game, "game.toml"), '[pipeline]\ngen = "gen"\n')
    write(os.path.join(game, "gen", "x.c"), "x")
    write(os.path.join(game, "gen.key.json"), "{}")
    with open(os.path.join(game, ".gitignore"), "a", encoding="utf-8") as f:
        f.write("/gen/\n/gen.key.json\n")
    git(game, "commit", "-q", "-am", "gen at the root")
    _links, clones = wt.Workspace(ws, None, {}).repos["game"].rules()
    assert clones == ["analysis", "gen", "gen.key.json"]
    assert run("new", "a", "game", "--workspace", ws) == 0
    p = os.path.join(ws, "wt", "a", "game", "gen.key.json")
    assert os.path.isfile(p) and not os.path.islink(p)


def test_gen_rel_is_normalised(ws):
    game = os.path.join(ws, "game")
    write(os.path.join(game, "game.toml"), '[pipeline]\ngen = "./src/gen/"\n')
    git(game, "commit", "-q", "-am", "dot gen")
    _links, clones = wt.Workspace(ws, None, {}).repos["game"].rules()
    assert clones == ["analysis", "src/gen", "src/gen.key.json"]


def test_no_gen_key_in_main_clones_nothing(ws):
    assert run("new", "a", "game", "--workspace", ws) == 0
    assert not os.path.lexists(os.path.join(ws, "wt", "a", "game", "src", "gen.key.json"))


def test_bench_logs_folder_is_linked_like_a_link(ws, capsys):
    # A game whose main checkout keeps its runs in a real bench-logs/
    # folder (no link to a shared store) gets a link to that folder.
    game = os.path.join(ws, "game")
    os.remove(os.path.join(game, "bench-logs"))
    write(os.path.join(game, "bench-logs", "run", "r.txt"), "r")
    assert run("new", "a", "game", "--workspace", ws) == 0
    p = os.path.join(ws, "wt", "a", "game", "bench-logs")
    assert os.path.islink(p) and os.readlink(p) == os.path.join(game, "bench-logs")
    assert "WARNING" not in capsys.readouterr().out


def test_bench_game_without_bench_logs_warns(ws, capsys):
    game = os.path.join(ws, "game")
    os.remove(os.path.join(game, "bench-logs"))
    with open(os.path.join(game, "game.toml"), "a", encoding="utf-8") as f:
        f.write('\n[bench]\nmain_branch = "main"\n')
    git(game, "commit", "-q", "-am", "bench")
    assert run("new", "a", "game", "--dry-run", "--workspace", ws) == 0
    assert "game: no bench-logs in the main checkout" in capsys.readouterr().out


def test_detach_makes_no_branch(ws, capsys):
    game, tk = os.path.join(ws, "game"), os.path.join(ws, "tk")
    before = {r: git(r, "branch", "--list") for r in (game, tk)}
    assert run("new", "a", "game", "tk", "--detach", "--workspace", ws) == 0
    out = capsys.readouterr().out
    g, t = os.path.join(ws, "wt", "a", "game"), os.path.join(ws, "wt", "a", "tk")
    assert head(g) == "HEAD" and head(t) == "HEAD"
    assert git(g, "rev-parse", "HEAD") == git(game, "rev-parse", "main")
    assert git(t, "rev-parse", "HEAD") == git(tk, "rev-parse", "port")
    assert {r: git(r, "branch", "--list") for r in (game, tk)} == before
    assert "game: detached at main (the main checkout's branch, " in out
    assert "worktree add --detach %s " % g in out
    assert os.readlink(os.path.join(g, "bench-logs")) == os.path.join(ws, "bench-logs")
    # The remove lines still name each worktree, and they work.
    for d in (g, t):
        assert "worktree remove --force %s" % d in out
    git(game, "worktree", "remove", "--force", g)
    assert not os.path.exists(g)


def test_detach_ignores_existing_branch_named_like_the_set(ws):
    game = os.path.join(ws, "game")
    git(game, "branch", "a")
    write(os.path.join(game, "n"), "n")
    git(game, "add", "n")
    git(game, "commit", "-q", "-m", "n")
    # Neither base-unused nor the branch's commit: the base's.
    assert run("new", "a", "game", "--detach", "--base", "main", "--workspace", ws) == 0
    g = os.path.join(ws, "wt", "a", "game")
    assert git(g, "rev-parse", "HEAD") == git(game, "rev-parse", "main")


def test_detach_refuses_branch(ws, capsys):
    assert run("new", "a", "game", "--detach", "--branch", "x", "--workspace", ws) == 1
    assert "refused: detach-branch" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(ws, "wt"))


def test_bench_logs_folder_survives_worktree_removal(ws):
    game = os.path.join(ws, "game")
    os.remove(os.path.join(game, "bench-logs"))
    write(os.path.join(game, "bench-logs", "run", "r.txt"), "r")
    assert run("new", "a", "game", "--workspace", ws) == 0
    g = os.path.join(ws, "wt", "a", "game")
    write(os.path.join(g, "bench-logs", "new", "n.txt"), "n")
    assert os.path.isfile(os.path.join(game, "bench-logs", "new", "n.txt"))
    git(game, "worktree", "remove", "--force", g)
    for rel in ("run/r.txt", "new/n.txt"):
        assert os.path.isfile(os.path.join(game, "bench-logs", rel))


def test_shared_bench_logs_survives_worktree_removal(ws):
    assert run("new", "a", "game", "--workspace", ws) == 0
    g = os.path.join(ws, "wt", "a", "game")
    # One link straight to the store, not a chain through the main checkout.
    assert os.readlink(os.path.join(g, "bench-logs")) == os.path.join(ws, "bench-logs")
    write(os.path.join(g, "bench-logs", "s.txt"), "s")
    git(os.path.join(ws, "game"), "worktree", "remove", "--force", g)
    assert os.path.isfile(os.path.join(ws, "bench-logs", "s.txt"))


def test_bench_game_with_bench_logs_is_quiet(ws, capsys):
    game = os.path.join(ws, "game")
    with open(os.path.join(game, "game.toml"), "a", encoding="utf-8") as f:
        f.write('\n[bench]\nmain_branch = "main"\n')
    git(game, "commit", "-q", "-am", "bench")
    assert run("new", "a", "game", "--dry-run", "--workspace", ws) == 0
    assert "WARNING" not in capsys.readouterr().out


def test_tracked_bench_logs_warns(ws, capsys):
    game = os.path.join(ws, "game")
    os.remove(os.path.join(game, "bench-logs"))
    write(os.path.join(game, ".gitignore"), "/game_files\n")
    write(os.path.join(game, "bench-logs", "keep.txt"), "k")
    git(game, "add", "-A")
    git(game, "commit", "-q", "-m", "track bench-logs")
    assert run("new", "a", "game", "--dry-run", "--workspace", ws) == 0
    assert "game: the base tracks bench-logs" in capsys.readouterr().out


def test_detach_bare_base_conflict(ws, capsys):
    assert run("new", "a", "tk", "--detach", "--base", "main", "--workspace", ws) == 1
    assert "refused: base-conflict" in capsys.readouterr().err
    assert run("new", "a", "tk", "--detach", "--base", "tk=main", "--workspace", ws) == 0
    t = os.path.join(ws, "wt", "a", "tk")
    assert git(t, "rev-parse", "HEAD") == git(os.path.join(ws, "tk"), "rev-parse", "main")


def test_detach_detached_main_needs_a_base(ws, capsys):
    git(os.path.join(ws, "game"), "checkout", "-q", "--detach")
    assert run("new", "a", "game", "--detach", "--workspace", ws) == 1
    assert "refused: no-base" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(ws, "wt"))


def test_detach_add(ws):
    assert run("new", "a", "game", "--detach", "--workspace", ws) == 0
    assert run("new", "a", "tk", "--detach", "--add", "--workspace", ws) == 0
    assert head(os.path.join(ws, "wt", "a", "tk")) == "HEAD"


def test_detach_dry_run_writes_nothing(ws, capsys):
    assert run("new", "a", "game", "--detach", "--dry-run", "--workspace", ws) == 0
    assert "worktree add --detach " in capsys.readouterr().out
    assert not os.path.exists(os.path.join(ws, "wt"))
