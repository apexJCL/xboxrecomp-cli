"""The launcher listings game.toml makes: RecompLauncher's
recomplauncher.json ([wizard.launcher], in the wizard archives) and
DecompBuddy's .decompbuddy.json ([public.decompbuddy], in the public tree).

  uv run pytest tests/test_launcher.py
"""

import argparse
import json
import os
import re
import zipfile

import pytest
from test_public import git, pub, read, tree_files, xbr  # noqa: F401 (pub)
from test_scaffold import game, tk  # noqa: F401 (fixtures)
from test_wizard import WIZARD, base_text, wgame, write  # noqa: F401 (wgame)

from xboxrecomp_cli import launcher, layout, manifest, wizard, wizard_build

PUBLIC = (
    '\n[public]\nurl = "git@github.com:Some-One/blinx2-recomp.git"\n'
    'author = "A <a@users.noreply.github.com>"\n'
)
DUMP = '[[wizard.launcher.dumps]]\nname = "BLiNX 2 (USA)"\nsize = 123\ncrc32 = "0a1B2c3D"\n'


def parse(extra=""):
    return manifest.parse_text(base_text() + WIZARD + extra)


# ── recomplauncher.json ──────────────────────────────────────────────────


def test_owner_repo():
    assert launcher.owner_repo("https://github.com/Some-One/x-recomp.git") == "Some-One/x-recomp"
    assert launcher.owner_repo("git@github.com:Some-One/x.git") == "Some-One/x"
    assert launcher.owner_repo("ssh://git@host:22/a/b/") == "a/b"
    assert launcher.owner_repo("https://github.com/") == ""


def test_the_document_defaults():
    m = parse()
    doc = launcher.rl_document(m)
    assert launcher.rl_validate(doc) == []
    assert doc["format"] == 1 and doc["name"] == "BLiNX 2"
    assert doc["repo"] == "someone/blinx2-recomp"
    (disc,) = doc["inputs"]
    assert disc["id"] == "game" and "disc image" in disc["label"] and "dumps" not in disc
    assert disc["check"] == {"xdvdfs": "default.xbe", "file": "default.xbe"}
    assert [f["type"] for f in disc["formats"]] == ["file", "folder"]
    progs = [
        "blinx2-wizard.exe",
        "blinx2-wizard.app",
        "blinx2-wizard.app/Contents/MacOS/blinx2-wizard",
        "blinx2-wizard",
    ]
    assert doc["prepare"]["program"] == progs and doc["start"]["program"] == progs
    assert "--game={input:game}" in doc["prepare"]["args"]
    assert doc["prepare"]["done"] == [launcher.DONE] and doc["saves"] == [launcher.SAVES]
    # No artifact named builder or compiler: the one program is the wizard.
    assert not any(w in json.dumps(doc) for w in ("builder", "compiler"))
    assert launcher.rl_text(m).endswith("}\n")


def test_the_table_adds_label_help_and_dumps():
    m = parse('\n[wizard.launcher]\nlabel = "Your disc"\nhelp = "From your copy."\n' + DUMP)
    (disc,) = launcher.rl_document(m)["inputs"]
    assert disc["label"] == "Your disc" and disc["help"] == "From your copy."
    assert disc["dumps"] == [{"name": "BLiNX 2 (USA)", "size": 123, "crc32": "0a1B2c3D"}]


@pytest.mark.parametrize(
    "dump, why",
    [
        ('name = "X"\ncrc32 = "1234567"\n', r"crc32: required, 8 hex"),
        ('name = "X"\ncrc32 = "1234567g"\n', r"crc32: required, 8 hex"),
        ('name = ""\ncrc32 = "12345678"\n', r"name: required"),
        ('name = "X"\nsize = -1\ncrc32 = "12345678"\n', r"size: a whole number"),
    ],
)
def test_a_bad_dump_does_not_load(dump, why):
    with pytest.raises(manifest.ManifestError, match=why):
        parse("\n[[wizard.launcher.dumps]]\n" + dump)


@pytest.mark.parametrize(
    "change, why",
    [
        (lambda d: d.update(format=2), "format: required, 1"),
        (lambda d: d.update(colour=1), "colour: unknown key"),
        (lambda d: d.update(repo="a/b/c"), "repo: owner/name"),
        (lambda d: d["inputs"][0].update(id="a b"), r"inputs\[0\].id"),
        (lambda d: d["inputs"][0].update(label=""), r"inputs\[0\].label"),
        (lambda d: d["inputs"][0]["check"].update(ids=["x"]), "check.ids"),
        (lambda d: d["inputs"][0]["check"].update(sha1="x"), "check.sha1: unknown key"),
        (lambda d: d["inputs"][0]["formats"].append({"type": "disc"}), "file or folder"),
        (lambda d: d["inputs"][0]["formats"][0].update(extensions=[".iso"]), "without the dot"),
        (lambda d: d["inputs"].append(dict(d["inputs"][0])), "ids repeat"),
        (lambda d: d["prepare"].update(program=[]), "prepare.program"),
        (lambda d: d["prepare"].update(args=["{input:disc}"]), r"\{input:disc\} names no input"),
        (lambda d: d["prepare"].update(keeps_copy=True, args=["{input:game}"]), "one argument"),
        (lambda d: d["start"].update(done=[]), "start.done: unknown key"),
        (lambda d: d.update(saves="x"), "saves: a list"),
    ],
)
def test_the_schema_rules(change, why):
    doc = launcher.rl_document(parse())
    change(doc)
    errors = launcher.rl_validate(doc)
    assert any(re.search(why, e) for e in errors), errors


def test_check_text():
    assert launcher.rl_check_text("{")[0].startswith("not JSON")
    assert launcher.rl_check_text("[]") == ["not a JSON object"]
    assert launcher.rl_check_text(launcher.rl_text(parse())) == []


@pytest.mark.parametrize("headless", [False, True])
def test_wizard_launcher_prints_and_checks(wgame, capsys, d, monkeypatch, headless):  # noqa: F811
    monkeypatch.setattr(launcher, "WIZARD_HEADLESS", headless)
    a = argparse.Namespace(action="launcher", tag="", dev=False, check="")
    assert wizard.run(a) == 0
    out = capsys.readouterr()
    assert launcher.rl_check_text(out.out) == []
    # stdout stays JSON; the note goes to stderr.
    want = "the macos and windows archives" if headless else "no archive until"
    assert want in out.err
    bad = os.path.join(d, "bad.json")
    write(bad, '{"format": 2}\n')
    assert wizard.run(argparse.Namespace(action="launcher", tag="", dev=False, check=bad)) == 1
    assert "format: required, 1" in capsys.readouterr().out


# ── the archives ─────────────────────────────────────────────────────────


def test_the_flip_waits_for_the_launcher_run():
    # Off until the disc check and a release-candidate run under
    # RecompLauncher's developer tools (launcher-manifests D4).
    assert launcher.WIZARD_HEADLESS is False


def test_no_manifest_without_the_headless_wizard(wgame, d, monkeypatch):  # noqa: F811
    assert wizard_build.launcher_manifest(wgame, "", False, d) == []
    monkeypatch.setattr(launcher, "WIZARD_HEADLESS", True)
    ((name, path),) = wizard_build.launcher_manifest(wgame, "", False, d)
    assert name == launcher.RL_FILE and launcher.rl_check_text(read(path)) == []
    # Linux's wizard builds steamos, which --play cannot start yet (D4).
    assert launcher.RL_ASSETS == ("macos", "windows")
    assert wizard_build.manifest_for([(name, path)], "linux") == ()


@pytest.mark.parametrize("headless", [False, True])
def test_archives_carry_the_manifest_at_the_top(wgame, d, monkeypatch, headless):  # noqa: F811
    def fake_run(cmd, env=None, cwd=None, quiet=False):
        if "-o" in cmd:
            write(cmd[cmd.index("-o") + 1], b"bin")
        elif cmd[0] == "lipo":
            write(cmd[cmd.index("-output") + 1], b"bin")
        elif "package" in cmd:
            name = cmd[cmd.index("-name") + 1]
            write(os.path.join(cwd, name + ".app", "Contents", "MacOS", name), b"bin")

    monkeypatch.setattr(wizard_build, "_run", fake_run)
    monkeypatch.setattr(launcher, "WIZARD_HEADLESS", headless)
    src, work = os.path.join(d, "src"), os.path.join(d, "work")
    os.makedirs(os.path.join(src, "cmd", "wizard"))
    os.makedirs(work)
    notices = os.path.join(d, "NOTICES.txt")
    write(notices, "n\n")
    # What build() hands each archive.
    extra = wizard_build.launcher_manifest(wgame, "", False, work)
    assert bool(extra) == headless
    assert wizard_build.manifest_for(extra, "linux") == ()
    win, mac = os.path.join(d, "w.zip"), os.path.join(d, "m.zip")
    wizard_build.build_windows("go", {}, src, work, "g-wizard", "v1", "/mingw", 1700000000,
                               win, work, notices, wizard_build.manifest_for(extra, "windows"))  # fmt: skip
    wizard_build.build_macos("go", {}, src, work, "g-wizard", "v1", "i.png", "id", "fyne",
                             1700000000, mac, notices, wizard_build.manifest_for(extra, "macos"))  # fmt: skip
    for path in (win, mac):
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            assert (launcher.RL_FILE in names) == headless
            if headless:
                assert launcher.rl_check_text(z.read(launcher.RL_FILE).decode()) == []
    with zipfile.ZipFile(mac) as z:
        assert any(n.startswith("g-wizard.app/") for n in z.namelist())


# ── .decompbuddy.json ────────────────────────────────────────────────────


def test_db_defaults():
    m = parse(PUBLIC)
    doc = launcher.db_document(m)
    assert list(doc) == ["title", "description", "install_notes"]
    assert doc["title"] == "BLiNX 2"
    assert doc["description"] == (
        "A native port of BLiNX 2 (original Xbox) for Windows, the Steam Deck and macOS,"
        " made by static recompilation."
    )
    assert "build wizard" in doc["install_notes"] and "your own" in doc["install_notes"]
    assert launcher.db_validate(doc) == []
    # Without a public wizard the notes point at the README.
    m = manifest.parse_text(base_text() + PUBLIC)
    assert "README" in launcher.db_document(m)["install_notes"]


def test_db_table_overrides():
    m = parse(
        PUBLIC + '\n[public.decompbuddy]\ntitle = "B2"\nart = "docs/images/cover.png"\n'
        'discord = "https://discord.gg/abc"\nvideo = "https://youtu.be/xyz"\n'
    )
    doc = launcher.db_document(m)
    assert doc["title"] == "B2" and doc["art"] == "docs/images/cover.png"
    assert doc["discord"] == "https://discord.gg/abc" and doc["video"] == "https://youtu.be/xyz"


@pytest.mark.parametrize(
    "key, value, why",
    [
        ("title", "x" * 81, "81 characters, 80 at most"),
        ("title", "a\nb", "one line"),
        ("description", "x" * 601, "600 at most"),
        ("install_notes", "x" * 1501, "1500 at most"),
        ("description", "a <b> c", "no < or >"),
        ("description", "see [here](https://x.org)", "no markdown links"),
        ("install_notes", "## Steps\nrun it", "no markdown headings"),
        ("title", "\U0001f600" * 41, "82 characters, 80 at most"),
        ("description", "  ", "empty"),
        ("art", "https://x.org/a.png", "an image's path"),
        ("art", "../a.png", "an image's path"),
        ("art", "docs/a.bmp", "an image's path"),
        ("discord", "https://discord.com/abc", "discord"),
        ("discord", "http://discord.gg/abc", "discord"),
        ("video", "https://vimeo.com/1", "a YouTube link"),
        ("colour", "red", "unknown key"),
        ("title", 1, "a string"),
    ],
)
def test_db_rules(key, value, why):
    doc = launcher.db_document(parse(PUBLIC))
    doc[key] = value
    assert any(why in e for e in launcher.db_validate(doc)), launcher.db_validate(doc)


def test_db_check_text():
    assert launcher.db_check_text("[]") == ["not a JSON object"]
    assert launcher.db_check_text("{") and launcher.db_check_text("{}") == []


@pytest.mark.parametrize(
    "body, why",
    [
        ('discord = "https://example.com/x"\n', "public.decompbuddy: discord"),
        ('description = "<b>bold</b>"\n', "public.decompbuddy: description"),
        ('colour = "red"\n', "public.decompbuddy.colour: unknown key"),
    ],
)
def test_a_bad_db_table_does_not_load(body, why):
    with pytest.raises(manifest.ManifestError, match=why):
        parse(PUBLIC + "\n[public.decompbuddy]\n" + body)


def test_export_writes_the_listing(pub, capsys):  # noqa: F811
    root = pub["root"]
    assert xbr(root, "public", "init", capsys=capsys)[0] == 0
    rc, out = xbr(root, "public", "export", capsys=capsys)
    assert rc == 0, out.out + out.err
    assert launcher.DB_FILE in tree_files(root, "refs/public/main")
    doc = json.loads(git(root, "show", "refs/public/main:" + launcher.DB_FILE).stdout)
    assert launcher.db_validate(doc) == [] and doc["title"]
    rc, out = xbr(root, "public", "decompbuddy", capsys=capsys)
    assert rc == 0 and json.loads(out.out) == doc
    rc, out = xbr(root, "public", "decompbuddy", "--write", capsys=capsys)
    assert rc != 0 and "export mode" in out.out + out.err


def test_export_refuses_a_tracked_copy_and_missing_art(pub, capsys):  # noqa: F811
    root = pub["root"]
    write(os.path.join(root, launcher.DB_FILE), "{}\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "a second source")
    assert xbr(root, "public", "init", capsys=capsys)[0] == 0
    rc, out = xbr(root, "public", "export", capsys=capsys)
    assert rc == 1 and "refused .decompbuddy.json: tracked" in out.out
    G = manifest.use(manifest.load(root))
    assert any("remove the file" in p for p in layout.decompbuddy_problems(G))
    git(root, "rm", "-q", launcher.DB_FILE)
    path = os.path.join(root, "game.toml")
    write(path, read(path) + '\n[public.decompbuddy]\nart = "docs/images/none.png"\n')
    git(root, "commit", "-qam", "art")
    rc, out = xbr(root, "public", "export", capsys=capsys)
    assert rc == 1 and "art docs/images/none.png is not in the exported tree" in out.out


def test_doctor_notes_missing_tables(pub):  # noqa: F811
    G = manifest.use(manifest.load(pub["root"]))
    notes = layout.report(G)["notes"]
    assert any("no [public.decompbuddy]" in n for n in notes)
    m = parse(PUBLIC)
    assert any("no [[wizard.launcher.dumps]]" in n for n in layout.launcher_notes(m))
    m = parse(PUBLIC + "\n[public.decompbuddy]\n" + "\n[wizard.launcher]\n" + DUMP)
    assert layout.launcher_notes(m) == []


def test_the_template_examples_load():
    """`new`'s commented examples, uncommented, load and make valid files."""
    from xboxrecomp_cli import scaffold

    text = scaffold.GAME_TOML
    assert "[[wizard.launcher.dumps]]" in text
    extra = ""
    for head, end in (("# [public.decompbuddy]\n", "\n\n"), ("# [wizard]\n", '"""')):
        block = text[text.index(head) :].split(end)[0]
        lines = [ln[2:] for ln in block.splitlines() if ln.startswith("# ")]
        extra += "\n" + "\n".join(lines).replace("@SLUG@", "blinx2").replace("@NAME@", "BLiNX 2")
    m = manifest.parse_text(base_text() + PUBLIC + extra + "\n")
    assert launcher.db_document(m)["art"] == "docs/images/cover.png"
    assert m["wizard"]["launcher"]["help"] and launcher.rl_validate(launcher.rl_document(m)) == []


def test_history_mode_wants_the_file_once_the_table_exists(pub, capsys):  # noqa: F811
    root = pub["root"]
    path = os.path.join(root, "game.toml")
    write(path, read(path).replace("\n[public]\n", '\n[public]\nmode = "history"\n', 1))
    G = manifest.use(manifest.load(root))
    assert layout.decompbuddy_problems(G) == []  # no table, no file: as before
    write(path, read(path) + '\n[public.decompbuddy]\ntitle = "G"\n')
    G = manifest.use(manifest.load(root))
    assert any("missing, wanted by" in p for p in layout.decompbuddy_problems(G))
    rc, out = xbr(root, "public", "decompbuddy", "--write", capsys=capsys)
    assert rc == 0, out.out + out.err
    assert layout.decompbuddy_problems(G) == []
    rc, out = xbr(root, "public", "decompbuddy", "--check", capsys=capsys)
    assert rc == 0 and "valid" in out.out


def test_history_mode_checks_the_art(pub):  # noqa: F811
    root = pub["root"]
    path = os.path.join(root, "game.toml")
    toml = read(path).replace("\n[public]\n", '\n[public]\nmode = "history"\n', 1)
    write(path, toml + '\n[public.decompbuddy]\nart = "docs/images/cover.png"\n')
    G = manifest.use(manifest.load(root))
    assert any("art docs/images/cover.png is not in the tree" in p
               for p in layout.decompbuddy_problems(G))  # fmt: skip
    write(os.path.join(root, "docs", "images", "cover.png"), b"\x89PNG")
    assert not any("art" in p for p in layout.decompbuddy_problems(G))
