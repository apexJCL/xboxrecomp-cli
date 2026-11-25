""".recomp.json (recomp.fyi): the v1 checks, the document [public.recomp]
makes, and the file in the export, the layout block and `public recomp`.

  uv run pytest tests/test_recomp_json.py
"""

import json
import os

import pytest
from test_public import AUTHOR, HOSTNAME, git, pub, read, tree_files, write, xbr  # noqa: F401 (pub)
from test_scaffold import game, tk  # noqa: F401 (fixtures)

from xboxrecomp_cli import layout, manifest, recomp_json

FULL = {
    "$schema": recomp_json.SCHEMA_URL,
    "game": "Some Game",
    "wikidata": "Q3142278",
    "system": "Xbox",
    "type": ["recomp", "port"],
    "original": [{"region": "USA", "serial": "AB-123", "sha1": "a" * 40}],
    "project": "some-game-recomp",
    "status": "in-progress",
    "targets": ["Windows", "Steam Deck"],
    "toolchain": ["xboxrecomp", "RT64"],
    "approach": "Static recompilation of the XBE.",
    "started": "2026-02-28",
    "maintainers": [{"name": "Someone", "link": "https://example.invalid/someone"}],
    "links": [{"label": "Devlog", "url": "https://example.invalid/log"}],
    "mirrors": ["https://codeberg.example/x/y"],
    "launchers": [{"path": "./launch/game.json", "in": "release", "format": "x"}],
    "moved": "https://example.invalid/new",
    "previously": "https://example.invalid/old",
    "help": ["audio"],
    "tags": ["racing"],
    "notes": "Boots.",
    "x-reader": {"anything": 1},
}


def test_a_full_document_passes():
    assert recomp_json.validate(FULL) == []
    assert recomp_json.validate({}) == []


@pytest.mark.parametrize(
    "key,value,why",
    [
        ("extra", 1, "unknown field"),
        ("game", "", "non-empty"),
        ("wikidata", "Q0", "Q and digits"),
        ("wikidata", "3142278", "Q and digits"),
        ("system", [], "non-empty"),
        ("type", "emulator", "one of"),
        ("type", ["recomp", "recomp"], "distinct"),
        ("original", {}, "at least one"),
        ("original", {"sha1": "xyz"}, "40 hex"),
        ("original", {"disc": "1"}, "unknown field"),
        ("status", "done", "one of"),
        ("targets", ["Windows", ""], "non-empty"),
        ("started", "2026-02-30", "YYYY-MM-DD"),
        ("started", "26-02-01", "YYYY-MM-DD"),
        ("maintainers", [{"link": "https://x.invalid"}], "name: required"),
        ("maintainers", [{"name": "a", "link": "http://x.invalid"}], "https"),
        ("links", [{"label": "a"}], "url: required"),
        ("mirrors", ["https://a"] * 5, "at most 4"),
        ("launchers", [{"path": "/abs/game.json"}], "relative path"),
        ("launchers", [{"path": "a", "in": "disc"}], "repo or release"),
        ("moved", "git@host:o/r.git", "https"),
        ("help", "audio", "list"),
    ],
)
def test_the_schema_rules(key, value, why):
    errors = recomp_json.validate(dict(FULL, **{key: value}))
    assert errors and why in errors[0], errors


@pytest.mark.parametrize(
    "key,value,why",
    [
        ("wikidata", "Q1\n", "Q and digits"),
        ("original", {"sha1": "a" * 40 + "\n"}, "40 hex"),
        ("started", "2026-02-28\n", "YYYY-MM-DD"),
        ("launchers", [{"path": "a\n"}], "relative path"),
    ],
)
def test_a_trailing_newline_fails(key, value, why):
    errors = recomp_json.validate(dict(FULL, **{key: value}))
    assert errors and why in errors[0], errors


def test_check_text():
    assert recomp_json.check_text("{") and "not JSON" in recomp_json.check_text("{")[0]
    assert recomp_json.check_text("[]") == ["the file is not a JSON object"]
    assert recomp_json.check_text(json.dumps(FULL)) == []


def with_recomp(root, body):
    """Keys added to [public.recomp], the table made on first use."""
    path = os.path.join(root, "game.toml")
    toml = read(path)
    # At a line's start: the template carries a commented `# [public.recomp]`.
    head = "\n[public.recomp]\n"
    if head in toml:
        toml = toml.replace(head, head + body, 1)
    else:
        toml += head + body
    write(path, toml)


def test_the_document_from_the_manifest(pub):  # noqa: F811
    root = pub["root"]
    with_recomp(root, 'status = "in-progress"\n')
    m = manifest.load(root).m
    doc = recomp_json.document(m)
    # The defaults: [game] name, Xbox, recomp, the repo's name, xboxrecomp;
    # no package, so no targets; empty keys left out.
    assert doc == {
        "$schema": recomp_json.SCHEMA_URL,
        "game": m["game"]["name"],
        "system": "Xbox",
        "type": "recomp",
        "project": "my-game",
        "status": "in-progress",
        "toolchain": "xboxrecomp",
    }
    assert list(doc) == [k for k in recomp_json.ORDER if k in doc]
    m["package"] = {"targets": ["windows", "steamos", "macos"]}
    assert recomp_json.document(m)["targets"] == ["Windows", "Steam Deck", "macOS"]
    assert recomp_json.text(m).endswith("}\n")


def test_original_tables_and_lists(pub):  # noqa: F811
    root = pub["root"]
    with_recomp(
        root,
        'toolchain = ["xboxrecomp", "other"]\ntargets = []\n'
        '[[public.recomp.original]]\nregion = "USA"\n',
    )
    doc = recomp_json.document(manifest.load(root).m)
    assert doc["original"] == {"region": "USA"}
    assert doc["toolchain"] == ["xboxrecomp", "other"]
    assert "targets" not in doc


@pytest.mark.parametrize(
    "body,why",
    [
        ('status = "done"\n', "public.recomp: status: one of"),
        ('wikidata = "Q12x"\n', "public.recomp: wikidata"),
        ('colour = "red"\n', "public.recomp.colour: unknown key"),
    ],
)
def test_a_bad_table_does_not_load(pub, body, why):  # noqa: F811
    root = pub["root"]
    with_recomp(root, body)
    with pytest.raises(manifest.ManifestError, match=why):
        manifest.load(root)


def test_export_writes_the_file(pub, capsys):  # noqa: F811
    root = pub["root"]
    with_recomp(root, 'status = "exploring"\n')
    git(root, "commit", "-qam", "recomp.fyi")
    assert xbr(root, "public", "init", capsys=capsys)[0] == 0
    rc, out = xbr(root, "public", "audit", "--all", capsys=capsys)
    assert rc == 0 and ".recomp.json from [public.recomp]" in out.out, out.out + out.err
    rc, out = xbr(root, "public", "export", capsys=capsys)
    assert rc == 0 and ".recomp.json: from [public.recomp]" in out.out, out.out + out.err
    assert ".recomp.json" in tree_files(root, "refs/public/main")
    doc = json.loads(git(root, "show", "refs/public/main:.recomp.json").stdout)
    assert doc["status"] == "exploring" and recomp_json.validate(doc) == []
    rc, out = xbr(root, "public", "audit", capsys=capsys)
    assert rc == 0, out.out + out.err
    # Export mode makes the file, so --write would only leave a refused copy.
    rc, out = xbr(root, "public", "recomp", "--write", capsys=capsys)
    assert rc != 0 and "export mode" in out.out + out.err
    assert not os.path.exists(os.path.join(root, ".recomp.json"))


def test_export_refuses_a_second_source_and_a_leak(pub, capsys):  # noqa: F811
    root = pub["root"]
    with_recomp(root, 'status = "exploring"\n')
    write(os.path.join(root, ".recomp.json"), json.dumps({"game": "x"}) + "\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "two sources")
    assert xbr(root, "public", "init", capsys=capsys)[0] == 0
    rc, out = xbr(root, "public", "export", capsys=capsys)
    assert rc == 1 and "refused .recomp.json: tracked" in out.out
    manifest.use(manifest.load(root))
    assert any("remove the file" in p for p in layout.recomp_problems(manifest.current()))
    git(root, "rm", "-q", ".recomp.json")
    with_recomp(root, 'notes = "Benched on %s."\n' % HOSTNAME)
    git(root, "commit", "-qam", "a private note")
    rc, out = xbr(root, "public", "export", capsys=capsys)
    assert rc == 1 and ".recomp.json:" in out.out and "no ref moved" in out.out


def test_a_tracked_file_without_the_table_is_checked(pub, capsys):  # noqa: F811
    root = pub["root"]
    write(os.path.join(root, ".recomp.json"), json.dumps({"status": "done"}) + "\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "hand-kept")
    assert xbr(root, "public", "init", capsys=capsys)[0] == 0
    rc, out = xbr(root, "public", "export", capsys=capsys)
    assert rc == 1 and ".recomp.json: status: one of" in out.out
    rc, out = xbr(root, "public", "recomp", "--check", capsys=capsys)
    assert rc == 1 and "status: one of" in out.out
    write(os.path.join(root, "ok.json"), json.dumps(FULL))
    rc, out = xbr(root, "public", "recomp", "--check", os.path.join(root, "ok.json"), capsys=capsys)
    assert rc == 0 and "valid" in out.out


def test_history_mode_tracks_the_written_file(pub, capsys):  # noqa: F811
    root = pub["root"]
    with_recomp(root, 'status = "playable"\n')
    toml = read(os.path.join(root, "game.toml")).replace(
        'author = "%s"' % AUTHOR, 'author = "%s"\nmode = "history"' % AUTHOR
    )
    write(os.path.join(root, "game.toml"), toml)
    G = manifest.use(manifest.load(root))
    assert any("missing, wanted by" in p for p in layout.recomp_problems(G))
    rc, out = xbr(root, "public", "recomp", capsys=capsys)
    assert rc == 0 and json.loads(out.out)["status"] == "playable"
    rc, out = xbr(root, "public", "recomp", "--write", capsys=capsys)
    assert rc == 0
    assert layout.recomp_problems(G) == []
    with_recomp(root, 'notes = "More."\n')
    G = manifest.use(manifest.load(root))
    assert any("differs from" in p for p in layout.recomp_problems(G))


def test_no_table_is_a_note(pub, capsys):  # noqa: F811
    root = pub["root"]
    G = manifest.use(manifest.load(root))
    assert any("no [public.recomp]" in n for n in layout.report(G)["notes"])
    rc, out = xbr(root, "public", "recomp", capsys=capsys)
    assert rc != 0
