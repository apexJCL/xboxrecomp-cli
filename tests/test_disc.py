"""disc: the disc image from a backup folder into a temp dir, checked, handed
to the consumer and removed. The source is a temp folder of images and 7z
archives the tests make: no share, no PC, no real disc."""

import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import time

import pytest
import test_dump
from test_cli import raises
from test_dump import TITLE_ID, TREE, build_image
from test_xbe import header

from xboxrecomp_cli import disc, main, resources
from xboxrecomp_cli.benchdb import config as db_config

SEVEN = next((shutil.which(n) for n in disc.SEVEN_ZIPS if shutil.which(n)), None)
needs_7z = pytest.mark.skipif(not SEVEN, reason="no 7-Zip on PATH")


# test_dump's game fixture, under this module's name for pytest.
game = test_dump.game


@pytest.fixture(autouse=True)
def no_source_env(monkeypatch):
    monkeypatch.delenv(disc.ENV_SOURCE, raising=False)


def workspace(d, text):
    """benchdb.toml in d, above the test game's d/game."""
    p = os.path.join(d, "benchdb.toml")
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


@pytest.fixture
def src(d):
    """The fake backup folder, with this game's image and another game's."""
    s = os.path.join(d, "backups")
    os.makedirs(s)
    build_image(os.path.join(s, "Blinx 2 - Masters of Time (USA).iso"), TREE)
    build_image(os.path.join(s, "Other Game.iso"), [("default.xbe", header("Other", 0x4B4C0001))])
    return s


@pytest.fixture
def scratch(tmp_path_factory):
    """The scratch parent: outside d, which holds the workspace config (a
    scratch folder inside the workspace refuses)."""
    return os.path.realpath(str(tmp_path_factory.mktemp("scratch")))


def set_disc_env(game, names):
    """[data] disc_env in the test game's game.toml (main reloads it)."""
    p = os.path.join(game.root, "game.toml")
    with open(p, encoding="utf-8") as f:
        text = f.read()
    with open(p, "w", encoding="utf-8") as f:
        f.write(text.replace("[data]\n", "[data]\ndisc_env = %s\n" % json.dumps(names), 1))


@pytest.fixture
def xemu_env(game):
    """The game names XEMU_ISO in [data] disc_env, as an xemu script's game
    would."""
    set_disc_env(game, ["XEMU_ISO"])


def config_text(src, scratch, extra=""):
    return '[disc]\nsource = "%s"\non = "local"\ndir = "%s"\nmin_free_gb = 0\n%s' % (
        src,
        scratch,
        extra,
    )


def xbr(game, *args):
    return main.main(["--game", game.root, "disc"] + list(args))


RECORD = (
    "import json, os, sys; json.dump({'argv': sys.argv[1:], 'env': os.environ.get('XBR_DISC'), "
    "'xemu': os.environ.get('XEMU_ISO'), 'exists': os.path.isfile(sys.argv[1])}, "
    "open(%r, 'w')); sys.exit(%d)"
)


def record_cmd(out, rc=0):
    return [sys.executable, "-c", RECORD % (out, rc), "{disc}", "x{disc}y"]


# ── the run ──────────────────────────────────────────────────────────────


def test_run_hands_the_path_over_and_removes_it(game, d, src, scratch, xemu_env):
    workspace(d, config_text(src, scratch))
    out = os.path.join(d, "rec.json")
    assert xbr(game, "run", "--", *record_cmd(out)) == 0
    r = json.load(open(out, encoding="utf-8"))
    path = r["argv"][0]
    assert r["exists"] and r["env"] == path == r["xemu"]
    assert path.startswith(os.path.join(scratch, disc.PREFIX + "blinx2-"))
    assert r["argv"][1] == "x%sy" % path
    assert os.path.basename(path) == "Blinx 2 - Masters of Time (USA).iso"
    assert os.listdir(scratch) == []


def test_the_consumers_exit_code_and_cleanup_on_failure(game, d, src, scratch):
    workspace(d, config_text(src, scratch))
    out = os.path.join(d, "rec.json")
    assert xbr(game, "run", "--", *record_cmd(out, 3)) == 3
    assert os.listdir(scratch) == []


def test_no_command_only_checks(game, d, src, scratch, capsys):
    workspace(d, config_text(src, scratch))
    assert xbr(game, "run") == 0
    out = capsys.readouterr().out
    assert "title 0x%08X" % TITLE_ID in out and "the backup is sound" in out
    assert os.listdir(scratch) == []


def test_import_check_and_replace(game, d, src, scratch):
    workspace(d, config_text(src, scratch))
    # No game_files yet: check finds every file missing.
    assert xbr(game, "run", "--import", "check") == 1
    assert xbr(game, "run", "--import", "replace") == 0
    assert os.path.isfile(os.path.join(game.root, "game_files", "default.xbe"))
    assert xbr(game, "run", "--import", "check") == 0
    assert os.listdir(scratch) == []


def test_a_wrong_title_refuses_and_cleans_up(game, d, src, scratch, capsys):
    workspace(d, config_text(src, scratch))
    assert xbr(game, "run", "--archive", "Other Game.iso") == 1
    assert "not BLiNX 2" in capsys.readouterr().err
    assert os.listdir(scratch) == []


def test_import_and_a_command_are_one_or_the_other(game, d, src, scratch, capsys):
    workspace(d, config_text(src, scratch))
    assert xbr(game, "run", "--import", "check", "--", "true") == 1
    assert "not both" in capsys.readouterr().err


def test_leftovers_are_named_not_removed(game, d, src, scratch, capsys):
    workspace(d, config_text(src, scratch))
    old = os.path.join(scratch, disc.PREFIX + "blinx2-dead")
    os.makedirs(old)
    assert xbr(game, "run") == 0
    out = capsys.readouterr().out
    assert "left from an earlier run" in out and "`benchdb plan %s`" % old in out
    assert "rm -rf" not in out
    assert os.listdir(scratch) == [os.path.basename(old)]


def leftover(parent, pid, start, host=None):
    """A temp dir as an earlier run leaves it, with its owner file."""
    p = os.path.join(parent, disc.PREFIX + "blinx2-left%d" % len(os.listdir(parent)))
    os.makedirs(p)
    with open(os.path.join(p, disc.OWNER), "w", encoding="utf-8") as f:
        json.dump({"pid": pid, "start": start, "host": host or disc.socket.gethostname()}, f)
    return p


def test_owner_state(scratch):
    me = disc.proc_start(os.getpid())
    assert me
    assert disc.owner_state(leftover(scratch, os.getpid(), me)) == "alive"
    # The same pid, another start: the pid was reused, its run is gone.
    assert disc.owner_state(leftover(scratch, os.getpid(), me + "x")) == "dead"
    assert disc.owner_state(leftover(scratch, os.getpid(), me, "elsewhere")) == "unknown"
    assert disc.owner_state(leftover(scratch, os.getpid(), None)) == "unknown"
    bare = os.path.join(scratch, disc.PREFIX + "blinx2-bare")
    os.makedirs(bare)
    assert disc.owner_state(bare) == "unknown"


def test_a_live_runs_dir_is_left_alone(game, d, src, scratch, capsys):
    workspace(d, config_text(src, scratch))
    live = leftover(scratch, os.getpid(), disc.proc_start(os.getpid()))
    assert xbr(game, "run") == 0
    assert xbr(game, "list") == 0
    assert "left from an earlier run" not in capsys.readouterr().out
    assert os.listdir(scratch) == [os.path.basename(live)]


def test_a_dead_runs_dir_is_named_never_removed(game, d, src, scratch, capsys):
    """Even in a *-bench folder: derived data goes only through benchdb."""
    me = disc.proc_start(os.getpid())
    bench = os.path.join(scratch, "disc-bench")
    os.makedirs(bench)
    for parent in (scratch, bench):
        workspace(d, config_text(src, parent))
        dead = leftover(parent, os.getpid(), me + "x")
        bare = os.path.join(parent, disc.PREFIX + "blinx2-bare")
        os.makedirs(bare)
        assert xbr(game, "run") == 0
        out = capsys.readouterr().out
        assert "that run is gone" in out and "`benchdb plan %s`" % dead in out
        assert "no owner this run can check" in out and "`benchdb plan %s`" % bare in out
        assert os.path.isdir(dead) and os.path.isdir(bare)


def test_one_folder_is_scanned_once(game, d, src, scratch, monkeypatch, capsys):
    """$TMPDIR and its resolved path are one folder (the Mac's /var is
    /private/var): named once."""
    link = os.path.join(d, "tmp-link")
    os.symlink(scratch, link)
    monkeypatch.setattr(disc.tempfile, "gettempdir", lambda: link)
    workspace(d, config_text(src, scratch))
    old = os.path.join(scratch, disc.PREFIX + "blinx2-dead")
    os.makedirs(old)
    assert xbr(game, "list") == 0
    assert capsys.readouterr().out.count("is left from an earlier run") == 1


@pytest.mark.skipif(sys.platform.startswith("linux") or os.name == "nt", reason="the ps path")
def test_a_ps_that_cannot_look_is_not_dead(monkeypatch):
    def ps(stderr):
        return lambda *a, **k: subprocess.CompletedProcess(a[0], 1, "", stderr)

    monkeypatch.setattr(disc.subprocess, "run", ps(""))
    assert disc.proc_start(12345) is None
    monkeypatch.setattr(disc.subprocess, "run", ps("ps: Operation not permitted"))
    with pytest.raises(OSError):
        disc.proc_start(12345)


def test_a_signal_before_the_owner_file_still_cleans_up(game, d, src, scratch, monkeypatch):
    workspace(d, config_text(src, scratch))

    def interrupted(tmp):
        raise KeyboardInterrupt

    monkeypatch.setattr(disc, "write_owner", interrupted)
    # main turns the Ctrl-C into its exit code.
    assert xbr(game, "run") != 0
    assert os.listdir(scratch) == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_a_signal_during_cleanup_waits_for_it():
    with pytest.raises(KeyboardInterrupt):
        with disc.Unwinding() as u:
            u.hold()
            os.kill(os.getpid(), signal.SIGINT)
            # Delivered now, but held: the cleanup goes on.
            time.sleep(0.05)
            done = True
    assert done
    with pytest.raises(SystemExit) as e:
        with disc.Unwinding() as u:
            u.hold()
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(0.05)
    assert e.value.code == 128 + signal.SIGTERM
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_a_relative_disc_dir_refuses(game, d, src, capsys):
    workspace(d, config_text(src, "scratch"))
    assert xbr(game, "list") == 0
    out = capsys.readouterr().out
    assert "scratch: " in out and "is relative; give an absolute folder" in out
    assert xbr(game, "run") == 1
    assert "is relative" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(d, "scratch"))


def test_list_checks_the_configured_dir(game, d, src, scratch, capsys):
    workspace(d, config_text(src, scratch))
    old = os.path.join(scratch, disc.PREFIX + "blinx2-dead")
    os.makedirs(old)
    assert xbr(game, "list") == 0
    assert "%s is left from an earlier run" % old in capsys.readouterr().out


def test_the_disk_floor(game, d, src, scratch, monkeypatch, capsys):
    workspace(d, config_text(src, scratch).replace("min_free_gb = 0", "min_free_gb = 80"))
    measured = []

    def free(p):
        measured.append(p)
        return 80 * 1000**3 + 10

    monkeypatch.setattr(resources, "disk_free", free)
    assert xbr(game, "run") == 1
    err = capsys.readouterr().err
    assert "under the floor" in err and "refused: low-disk" in err
    # The scratch parent's disk, not the game's or the source's.
    assert measured == [scratch]
    assert os.listdir(scratch) == []


def test_unknown_free_space_fails_closed(game, d, src, scratch, monkeypatch, capsys):
    workspace(d, config_text(src, scratch))
    monkeypatch.setattr(resources, "disk_free", lambda p: None)
    assert xbr(game, "run") == 1
    err = capsys.readouterr().err
    assert "cannot read the free space" in err and "refused: low-disk" in err
    assert os.listdir(scratch) == []


def test_replace_counts_its_copy_on_the_same_disk(game, d, src, scratch, monkeypatch, capsys):
    workspace(d, config_text(src, scratch))
    size = os.path.getsize(os.path.join(src, "Blinx 2 - Masters of Time (USA).iso"))
    monkeypatch.setattr(resources, "disk_free", lambda p: size * 3 // 2)
    # game_files/ and the scratch folder share the test machine's disk.
    assert resources.volume(game.game_files) == resources.volume(scratch)
    assert xbr(game, "run", "--import", "check") == 1  # nothing imported yet, but it ran
    assert "under the floor" not in capsys.readouterr().err
    assert xbr(game, "run", "--import", "replace") == 1
    err = capsys.readouterr().err
    assert "the image and the import's copy of it" in err and "refused: low-disk" in err
    assert not os.path.exists(os.path.join(game.game_files, "default.xbe"))
    monkeypatch.setattr(resources, "volume", lambda p: p)
    assert xbr(game, "run", "--import", "replace") == 0


def test_the_scratch_folder_stays_out_of_trees(game, d, src, scratch, monkeypatch, capsys):
    workspace(d, config_text(src, scratch))
    for inner, what in (
        (os.path.join(game.root, "tmp"), "inside the game"),
        (os.path.join(game.game_files, "tmp"), "inside its game_files"),
        (os.path.join(d, "elsewhere"), "inside the workspace"),
    ):
        assert xbr(game, "run", "--dir", inner) == 1
        assert what in capsys.readouterr().err
        assert not os.path.exists(inner)
    # A relative --dir is resolved first.
    monkeypatch.chdir(game.root)
    assert xbr(game, "run", "--dir", "scratch") == 1
    assert "inside the game" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(game.root, "scratch"))
    if shutil.which("git"):
        repo = os.path.join(scratch, "repo")
        subprocess.run(["git", "init", "-q", repo], check=True)
        assert xbr(game, "run", "--dir", os.path.join(repo, "sub")) == 1
        assert "inside the git work tree" in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_sigterm_stops_the_consumer_and_removes_the_dir(game, d, src, scratch):
    """A kill or a closed terminal unwinds as Ctrl-C does; a second run
    meanwhile leaves the live run's dir alone."""
    workspace(d, config_text(src, scratch))
    pidfile = os.path.join(d, "consumer.pid")
    sleeper = (
        "import os, sys, time; open(%r, 'w').write(str(os.getpid())); time.sleep(120)" % pidfile
    )
    run = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from xboxrecomp_cli import main; sys.exit(main.main(sys.argv[1:]))",
            "--game",
            game.root,
            "disc",
            "run",
            "--",
            sys.executable,
            "-c",
            sleeper,
            "{disc}",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 60
        while not os.path.isfile(pidfile) or not open(pidfile, encoding="utf-8").read():
            assert run.poll() is None and time.monotonic() < deadline, "the consumer never started"
            time.sleep(0.1)
        consumer = int(open(pidfile, encoding="utf-8").read())
        [tmp] = os.listdir(scratch)
        # A second run while the first is live: neither named nor removed.
        out = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; from xboxrecomp_cli import main; sys.exit(main.main(sys.argv[1:]))",
                "--game",
                game.root,
                "disc",
                "list",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        ).stdout
        assert "left from an earlier run" not in out
        assert os.listdir(scratch) == [tmp]
        run.send_signal(signal.SIGTERM)
        assert run.wait(60) == 128 + signal.SIGTERM
    finally:
        if run.poll() is None:
            run.kill()
            run.wait(30)
    log = run.stdout.read().decode()
    assert "removed %s" % os.path.join(scratch, tmp) in log, log
    assert os.listdir(scratch) == []
    assert disc.proc_start(consumer) is None


def test_the_floor_falls_back_to_disk_then_80():
    assert disc.Config({"disk": {"min_free_gb": 30}}).min_free_gb == 30
    assert disc.Config({}).min_free_gb == 80
    assert disc.Config({"disc": {"min_free_gb": 5}, "disk": {"min_free_gb": 30}}).min_free_gb == 5


# ── choosing the backup ──────────────────────────────────────────────────


def test_choose(game, d):
    cfg = disc.Config({})
    names = ["BLiNX 2 (USA).7z", "Burnout 3.7z", "notes.txt"]
    assert disc.choose(names, cfg) == "BLiNX 2 (USA).7z"
    raises(disc.choose, ["Burnout 3.7z"], cfg, match="no backup in the source names BLiNX 2")
    msg = raises(disc.choose, ["blinx2.7z", "BLiNX-2 PAL.7z"], cfg, match="several backups")
    assert "[disc.archives] blinx2" in msg
    cfg = disc.Config({"disc": {"archives": {"blinx2": "b2.7z"}}})
    assert disc.choose(["b2.7z", "blinx2.7z"], cfg) == "b2.7z"
    raises(disc.choose, ["blinx2.7z"], cfg, match="no b2.7z in the source")
    assert disc.choose(["x.7z", "blinx2.7z"], cfg, "x.7z") == "x.7z"


def test_backups_lists_archives_and_images_only(d):
    for n in ("a.7z", "b.ISO", "c.xiso", "d.zip", "e.txt"):
        open(os.path.join(d, n), "wb").close()
    os.makedirs(os.path.join(d, "f.7z"))
    assert disc.backups(d) == ["a.7z", "b.ISO", "c.xiso"]
    raises(disc.backups, os.path.join(d, "nope"), match="disc source")


def test_list(game, d, src, scratch, capsys):
    workspace(d, config_text(src, scratch))
    assert xbr(game, "list") == 0
    out = capsys.readouterr().out
    assert "blinx2 takes: Blinx 2 - Masters of Time (USA).iso" in out
    assert "Other Game.iso" in out
    assert os.listdir(scratch) == []


# ── config ───────────────────────────────────────────────────────────────


def test_config_refusals(game, d, src, scratch, capsys, monkeypatch):
    raises(disc.Config, {"disc": {"sorce": "x"}}, match="disc.sorce: unknown key")
    raises(disc.Config, {"disc": {"on": "mac"}}, match="disc.on")
    raises(disc.Config, {"disc": {"pc": {"host": "x"}}}, match="disc.pc.host: unknown key")
    raises(disc.Config, {"disc": {"source": 3}}, match="want a string")
    # No source anywhere: the key to set, never a guess. min_free_gb = 0 as
    # in config_text: the default floor would check this Mac's real disk.
    workspace(d, '[disc]\non = "local"\nmin_free_gb = 0\n')
    assert xbr(game, "run") == 1
    err = capsys.readouterr().err
    assert "[disc] source" in err and disc.ENV_SOURCE in err and "refused: no-disc-source" in err
    # The env names the source too.
    monkeypatch.setenv(disc.ENV_SOURCE, src)
    assert xbr(game, "run", "--dir", scratch) == 0
    # The default is the PC, which needs its own keys.
    workspace(d, '[disc]\nsource = "%s"\n' % src)
    assert xbr(game, "run") == 1
    assert "[disc.pc] ssh" in capsys.readouterr().err


def test_benchdb_takes_the_disc_table(d):
    p = workspace(d, 'db = "x.db"\n[disc]\nsource = "/x"\n[disc.pc]\nssh = "h"\n')
    assert db_config.load(p).db.endswith("x.db")


# ── 7-Zip ────────────────────────────────────────────────────────────────


def seven(archive, *files):
    subprocess.run([SEVEN, "a", "-bd", "-bso0", archive] + list(files), check=True)


def test_parse_listing():
    text = (
        "Path = dir\nFolder = +\nSize = 0\n\n"
        "Path = dir/BLiNX 2.iso\nSize = 123\nAttributes = A -rw-r--r--\n\n"
        "Path = readme.txt\r\nSize = 5\r\n"
    )
    assert disc.parse_listing(text) == [("dir/BLiNX 2.iso", 123), ("readme.txt", 5)]


def test_member():
    big = disc.MIN_IMAGE
    assert disc.member([("a.iso", big), ("r.txt", 2)], "x.7z") == ("a.iso", big)
    assert disc.member([("d/e/a.XISO", big)], "x.7z") == ("d/e/a.XISO", big)
    raises(disc.member, [("a.iso", big), ("b.iso", big)], "x.7z", match="not one disc image")
    raises(disc.member, [], "x.7z", match="holds nothing")
    raises(disc.member, [("../a.iso", big)], "x.7z", match="leaves the folder")
    for entries, match in (
        ([("dump.bin", big)], "no .iso or .xiso file"),
        ([("inner.7z", big), ("r.txt", 2)], "an archive inside the backup"),
        ([("a.iso", 100)], "too small"),
    ):
        e = raises(disc.member, entries, "x.7z", match=match)
        assert e  # the message
    with pytest.raises(disc.Refusal) as e:
        disc.member([("inner.7z", big)], "x.7z")
    assert e.value.code == "disc-not-image"


@needs_7z
def test_a_7z_backup(game, d, scratch):
    s = os.path.join(d, "backups")
    os.makedirs(s)
    work = os.path.join(d, "work")
    os.makedirs(work)
    build_image(os.path.join(work, "BLiNX 2 [USA].iso"), TREE)
    with open(os.path.join(work, "readme.txt"), "w", encoding="utf-8") as f:
        f.write("not the disc")
    seven(
        os.path.join(s, "BLiNX 2.7z"),
        os.path.join(work, "BLiNX 2 [USA].iso"),
        os.path.join(work, "readme.txt"),
    )
    workspace(d, config_text(s, scratch))
    out = os.path.join(d, "rec.json")
    assert xbr(game, "run", "--", *record_cmd(out)) == 0
    r = json.load(open(out, encoding="utf-8"))
    assert r["exists"] and os.path.basename(r["argv"][0]) == "BLiNX 2 [USA].iso"
    assert os.listdir(scratch) == []


@needs_7z
def test_a_corrupt_7z_refuses_and_cleans_up(game, d, scratch, capsys):
    s = os.path.join(d, "backups")
    os.makedirs(s)
    work = os.path.join(d, "work")
    os.makedirs(work)
    iso = build_image(os.path.join(work, "blinx2.iso"), TREE)
    # Random-looking bytes, so the archive is not one long run 7-Zip shrinks
    # to nothing, and a flipped byte lands in the data.
    with open(iso, "r+b") as f:
        f.seek(0, 2)
        f.write(os.urandom(64 << 10))
    arc = os.path.join(s, "blinx2.7z")
    seven(arc, iso)
    data = bytearray(open(arc, "rb").read())
    data[len(data) // 2] ^= 0xFF
    open(arc, "wb").write(bytes(data))
    workspace(d, config_text(s, scratch))
    assert xbr(game, "run") == 1
    assert "7-Zip failed" in capsys.readouterr().err
    assert os.listdir(scratch) == []


@needs_7z
def test_two_images_in_one_archive(game, d, scratch, capsys):
    s = os.path.join(d, "backups")
    os.makedirs(s)
    a = build_image(os.path.join(d, "a.iso"), TREE)
    b = build_image(os.path.join(d, "b.iso"), TREE)
    seven(os.path.join(s, "blinx2.7z"), a, b)
    workspace(d, config_text(s, scratch))
    assert xbr(game, "run") == 1
    assert "not one disc image" in capsys.readouterr().err
    assert os.listdir(scratch) == []


def seven_in(work, archive, *rel):
    """archive of the paths rel, stored with their folders (7-Zip run in
    work)."""
    subprocess.run([SEVEN, "a", "-bd", "-bso0", archive] + list(rel), check=True, cwd=work)


@needs_7z
def test_an_image_in_nested_folders(game, d, scratch):
    s = os.path.join(d, "backups")
    work = os.path.join(d, "work")
    os.makedirs(s)
    os.makedirs(os.path.join(work, "BLiNX 2", "disc 1"))
    build_image(os.path.join(work, "BLiNX 2", "disc 1", "game.iso"), TREE)
    seven_in(work, os.path.join(s, "blinx2.7z"), "BLiNX 2")
    workspace(d, config_text(s, scratch))
    out = os.path.join(d, "rec.json")
    assert xbr(game, "run", "--", *record_cmd(out)) == 0
    r = json.load(open(out, encoding="utf-8"))
    assert r["exists"] and r["argv"][0].endswith(os.path.join("BLiNX 2", "disc 1", "game.iso"))
    assert os.listdir(scratch) == []


@needs_7z
@pytest.mark.parametrize("kind", ["not-an-image", "nested-7z"])
def test_a_backup_that_holds_no_image(game, d, scratch, capsys, kind):
    s = os.path.join(d, "backups")
    work = os.path.join(d, "work")
    os.makedirs(s)
    os.makedirs(work)
    if kind == "nested-7z":
        build_image(os.path.join(work, "blinx2.iso"), TREE)
        seven_in(work, os.path.join(work, "inner.7z"), "blinx2.iso")
        name, why = "inner.7z", "an archive inside the backup"
    else:
        with open(os.path.join(work, "blinx2.bin"), "wb") as f:
            f.write(b"\0" * disc.MIN_IMAGE)
        name, why = "blinx2.bin", "no .iso or .xiso file"
    seven_in(work, os.path.join(s, "blinx2.7z"), name)
    workspace(d, config_text(s, scratch))
    assert xbr(game, "run") == 1
    err = capsys.readouterr().err
    assert why in err and "refused: disc-not-image" in err
    # Judged by the listing: nothing was unpacked.
    assert os.listdir(scratch) == []


def test_an_iso_that_is_no_image_refuses(game, d, scratch, capsys):
    s = os.path.join(d, "backups")
    os.makedirs(s)
    with open(os.path.join(s, "blinx2.iso"), "wb") as f:
        f.write(b"\0" * disc.MIN_IMAGE)
    workspace(d, config_text(s, scratch))
    assert xbr(game, "run") == 1
    assert "refused: disc-not-image" in capsys.readouterr().err
    assert os.listdir(scratch) == []


@pytest.mark.parametrize(
    "name, why",
    [
        ("NOT A NAME", "not an environment variable name"),
        ("PATH", "the system's or the CLI's own"),
        ("home", "the system's or the CLI's own"),
        ("XBR_DISC", "the system's or the CLI's own"),
        ("XBOXRECOMP_DIR", "the system's or the CLI's own"),
    ],
)
def test_disc_env_names_are_checked_at_load(game, d, src, scratch, capsys, name, why):
    workspace(d, config_text(src, scratch))
    set_disc_env(game, [name])
    assert xbr(game, "run", "--", "true") == 1
    err = capsys.readouterr().err
    assert "data.disc_env" in err and why in err
    assert os.listdir(scratch) == []


def test_no_7zip(game, d, scratch, monkeypatch, capsys):
    s = os.path.join(d, "backups")
    os.makedirs(s)
    open(os.path.join(s, "blinx2.7z"), "wb").close()
    workspace(d, config_text(s, scratch))
    monkeypatch.setattr(disc.shutil, "which", lambda n: None)
    assert xbr(game, "run") == 1
    assert "refused: no-7zip" in capsys.readouterr().err


# ── the PC ───────────────────────────────────────────────────────────────


PC = """
[disc.pc]
ssh = "pc-alias"
root = "D:/trees/{slug}"
source = '\\\\nas-name\\share\\games\\xbox'
dir = "D:/scratch/disc-bench"
"""


def test_the_pc_leg_runs_the_local_leg_there(game, d, monkeypatch):
    workspace(d, '[disc]\n[disc.archives]\nblinx2 = "b2.7z"\n' + PC)
    seen = {}

    def fake_run(argv, stdin=None):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 7)

    monkeypatch.setattr(disc.subprocess, "run", fake_run)
    monkeypatch.setattr("xboxrecomp_cli.bench.remote.ssh_bin", lambda: "ssh")
    assert xbr(game, "run", "--import", "check") == 7
    argv = seen["argv"]
    assert argv[0] == "ssh" and "pc-alias" in argv and "BatchMode=yes" in argv
    enc = argv[-1].split("-EncodedCommand ")[1]
    script = base64.b64decode(enc).decode("utf-16-le")
    assert "$root = 'D:/trees/blinx2'" in script
    assert (
        "$a = @('disc', 'run', '--on', 'local', '--source', '\\\\nas-name\\share\\games\\xbox', "
        "'--dir', 'D:/scratch/disc-bench', '--min-free-gb', '80', '--archive', 'b2.7z', "
        "'--import', 'check')"
    ) in script
    assert "'--prog', 'blinx2'" in script and "exit $LASTEXITCODE" in script


def test_the_pc_leg_quotes_and_refuses(game, d, capsys):
    workspace(d, "[disc]\nmin_free_gb = 120\n" + PC)
    cfg = disc.load_config()
    s = disc.pc_script(cfg, None, None, ["tool", "it's {disc}", "a\u2019b"])
    assert "'--', 'tool', 'it''s {disc}', 'a\u2019\u2019b')" in s
    # The controller's floor goes to the PC's run.
    assert "'--min-free-gb', '120'" in s
    raises(disc.pc_script, cfg, None, None, ['say "hi"'], match="double quote")
    raises(disc.pc_script, cfg, None, None, [""], match="empty argument")
    raises(disc.pc_script, cfg, None, None, ["C:\\dir\\"], match="trailing backslash")
    assert xbr(game, "run", "--on", "pc", "--min-free-gb", "5", "--import", "replace") == 1
    err = capsys.readouterr().err
    assert "bench lock" in err and "refused: disc-pc-replace" in err
    assert xbr(game, "run", "--on", "pc", "--source", "/x") == 1
    assert "--on local's" in capsys.readouterr().err
    workspace(d, '[disc]\n[disc.pc]\nssh = "pc-alias"\n')
    raises(disc.pc_script, disc.load_config(), None, None, [], match="[disc.pc] root")


def test_the_pc_dir_is_a_bench_folder(game, d, capsys):
    workspace(d, "[disc]\n" + PC.replace('dir = "D:/scratch/disc-bench"\n', ""))
    assert xbr(game, "run", "--on", "pc") == 1
    err = capsys.readouterr().err
    assert "[disc.pc] dir" in err and "refused: no-disc-pc" in err
    workspace(d, "[disc]\n" + PC.replace("disc-bench", "Temp"))
    raises(disc.pc_script, disc.load_config(), None, None, [], match="<name>-bench")
    # A trailing separator is dropped, not sent (it would escape a quote).
    workspace(d, "[disc]\n" + PC.replace("D:/scratch/disc-bench", "D:\\\\x\\\\disc-bench\\\\"))
    assert "'--dir', 'D:\\x\\disc-bench'," in disc.pc_script(disc.load_config(), None, None, [])


def test_no_host_or_share_default():
    """The CLI is public: a default naming a host, share or user path
    would leak one."""
    cfg = disc.Config({})
    assert cfg.source == "" and all(v == "" for v in cfg.pc.values()) and cfg.on == "pc"
