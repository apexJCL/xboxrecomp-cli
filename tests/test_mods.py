"""Mod packages (drop-in mods): mod.toml and the files a package holds, the
mods folder and its registry, `mods add` from a folder, a zip and a git URL,
the config writer, the build set (merge, conflicts, the hooks stage's
second pass), the generated table and list, a build's identity and record,
golden's refusal, and the `mods` verbs.

  uv run pytest tests/test_mods.py

The CMake test builds the generated files with the toolkit's
xboxrecomp_mods() when XBOXRECOMP_DIR names a toolkit that has it (else it
is skipped).
"""

import json
import os
import re
import shutil
import subprocess
import zipfile

import pytest
from test_cli import GAME, fake_tree, write

from xboxrecomp_cli import hooks, host, main, manifest, shared_features
from xboxrecomp_cli.host import CliError, Refusal
from xboxrecomp_cli.mods import cli as mods_cli
from xboxrecomp_cli.mods import config as cfg
from xboxrecomp_cli.mods import effective, fetch, generate, record, registry
from xboxrecomp_cli.mods import manifest as mm
from xboxrecomp_cli.package import lib as plib

SRC = """/* %(id)s: a frame counter, the CLI's fixture package. */
#include <stddef.h>
#if defined(RECOMP_ENV_HAVE_ENHANCE_KEYS)
#include "mod.h"
static int init(const struct xbox_mod_api *api)
{
    (void)api;
    return 0;
}
static const struct xbox_mod k_mod = { "%(id)s", init, NULL, NULL, 0, NULL };
const void *%(id)s_mod(void);
const void *%(id)s_mod(void) { return &k_mod; }
#else
const void *%(id)s_mod(void);
const void *%(id)s_mod(void) { return NULL; }
#endif
"""


def package(d, mid, game="blinx2", origin="third", extra="", hooks_="", src=None, readme=True):
    """A package folder d/<mid> for game; returns its path."""
    p = os.path.join(d, mid)
    lines = [
        "schema = 1",
        "[mod]",
        'id = "%s"' % mid,
        'kind = "source"',
        'name = "Fixture %s"' % mid,
        'version = "1.0.0"',
        'authors = ["Fixture"]',
        'license = "MIT"',
        'description = "A fixture."',
    ]
    if origin == "third":
        lines.append('homepage = "https://example.invalid/%s"' % mid)
    else:
        lines.append('enable = { key = "%s.enable", kind = "bool" }' % mid)
    lines += [
        extra,
        "[game]",
        'id = "%s"' % game,
        "[requires]",
        "mod_api = 14",
        "[build]",
        'sources = ["src/%s.c"]' % mid,
        'include_dirs = ["src"]',
        hooks_,
    ]
    write(os.path.join(p, mm.FILE), "\n".join(lines) + "\n")
    write(os.path.join(p, "src", mid + ".c"), src if src is not None else SRC % {"id": mid})
    if readme:
        write(os.path.join(p, "README.md"), "# %s\n" % mid)
    return p


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def problems_of(path, origin=mm.THIRD, **ctx):
    _p, probs = mm.load(path, origin, mm.Context(**ctx))
    return probs


# ── mod.toml ─────────────────────────────────────────────────────────────


def test_manifest_ok_and_defaults(d):
    p, probs = mm.load(package(d, "counter"), mm.THIRD, mm.Context(game="blinx2", api=14))
    assert probs == []
    assert p.id == "counter" and p.origin == mm.THIRD
    assert p.doc["mod"]["default"] == "off" and p.doc["mod"]["golden"] == "inert"
    assert p.doc["mod"]["order"] == 100 and p.doc["build"]["entry"] == "counter_mod"
    assert re.match(r"^[0-9a-f]{64}$", p.sha256)


@pytest.mark.parametrize(
    "extra, want",
    [
        ('default = "on"', 'a third-party package must be "off"'),
        ('golden = "reference"', 'a third-party package is "inert"'),
        ("order = 1.5", "mod.order: must be an integer"),
        ("colour = 1", "mod.colour: unknown key"),
    ],
)
def test_manifest_third_party_rules(d, extra, want):
    probs = problems_of(package(d, "counter", extra=extra), game="blinx2")
    assert any(want in x for x in probs), probs


def test_manifest_refusals(d):
    p = package(d, "counter")
    text = read(os.path.join(p, mm.FILE))
    write(os.path.join(p, mm.FILE), text.replace('kind = "source"', 'kind = "wasm"'))
    assert any("'wasm' packages are not built" in x for x in problems_of(p))
    write(os.path.join(p, mm.FILE), text.replace("schema = 1", "schema = 2"))
    assert problems_of(p) == ["schema 2 needs a newer CLI (this one reads schema 1)"]
    write(os.path.join(p, mm.FILE), text.replace('homepage = "https://', 'homepage = "http://'))
    assert any("not an https:// URL" in x for x in problems_of(p))
    write(os.path.join(p, mm.FILE), text.replace("homepage", "#homepage"))
    assert "mod.homepage: required" in problems_of(p)
    write(os.path.join(p, mm.FILE), text)
    assert any("not this game" in x for x in problems_of(p, game="blinx1"))
    assert any("mod API 14 or newer" in x for x in problems_of(p, api=13))
    assert any("a built-in mod of this game" in x for x in problems_of(p, builtin_ids=["counter"]))
    assert any("differs from its folder" in x for x in problems_of(p, folder="other"))


def test_manifest_env_rows(d):
    rows = (
        '[[env]]\nid = "COUNTER_STEP"\ntier = "CONFIG"\nname = "RECOMP_COUNTER_STEP"\n'
        'help = "Frames per count."\n'
        '[[env]]\nid = "OTHER"\ntier = "CONFIG"\nname = "RECOMP_OTHER"\nhelp = "x"\n'
        '[[env]]\nid = "COUNTER_T"\ntier = "TRACE"\nname = "counter_t"\nhelp = "x"\n'
    )
    probs = problems_of(package(d, "counter", hooks_=rows))
    assert any("id 'OTHER' must be COUNTER" in x for x in probs), probs
    assert any("'RECOMP_OTHER' must be RECOMP_COUNTER" in x for x in probs), probs
    assert not any("COUNTER_STEP" in x or "counter_t" in x for x in probs), probs
    # A built-in keeps its rows in the game's table.
    b = package(
        os.path.join(d, "b"),
        "counter",
        origin="builtin",
        hooks_=rows.split('[[env]]\nid = "OTHER"')[0],
    )
    assert any("game's own table" in x for x in problems_of(b, mm.BUILTIN))


def test_manifest_hooks_and_build(d):
    h = (
        "[hooks]\n"
        'functions = ["0x00011000", "sig:draw", "name:Bad Name"]\n'
        'skip = ["0x00022000"]\n'
        "[hooks.signatures.draw]\n"
        'pattern = "55 8B"\nsection = ".text"\n'
    )
    probs = problems_of(package(d, "counter", hooks_=h))
    assert any("hooks.skip: '0x00022000' is not in hooks.functions" in x for x in probs), probs
    assert any("name:Bad Name" in x for x in probs), probs
    p = package(os.path.join(d, "x"), "counter")
    text = read(os.path.join(p, mm.FILE))
    write(os.path.join(p, mm.FILE), text.replace('"src/counter.c"', '"../counter.c"'))
    assert any("leaves the package" in x for x in problems_of(p))
    write(os.path.join(p, mm.FILE), text.replace('include_dirs = ["src"]', 'defines = ["A B"]'))
    assert any("build.defines" in x for x in problems_of(p))


def test_tree_checks(d):
    p = package(d, "counter")
    write(os.path.join(p, "CMakeLists.txt"), "project(x)")
    write(os.path.join(p, "src", "build.sh"), "rm -rf /")
    write(os.path.join(p, "data", "x.bin"), "x")
    with open(os.path.join(p, "src", "big.h"), "wb") as f:
        f.write(b"\0" * (mm.MAX_FILE + 1))
    os.makedirs(os.path.join(p, "docs"))
    with open(os.path.join(p, "docs", "a.png"), "wb") as f:
        f.write(b"XBEH" + b"\0" * 64)
    os.symlink("/etc/hosts", os.path.join(p, "src", "link.h"))
    probs = mm.tree_problems(p)
    text = "\n".join(probs)
    for want in (
        "CMakeLists.txt: a CMake file",
        "src/build.sh: a shell script",
        "data/x.bin: data/ is not a folder",
        "src/big.h",
        "docs/a.png",
        "src/link.h",
    ):
        assert want in text, (want, text)
    os.remove(os.path.join(p, "README.md"))
    assert any("README.md" in x for x in mm.tree_problems(p))


def test_game_data_signatures(d):
    iso = os.path.join(d, "x.md")
    with open(iso, "wb") as f:
        f.write(b"\0" * 0x8001 + b"CD001" + b"\0" * 16)
    assert mm._game_data(iso) == "an ISO 9660 signature"
    xiso = os.path.join(d, "y.md")
    with open(xiso, "wb") as f:
        f.write(b"\0" * 0x10000 + b"MICROSOFT*XBOX*MEDIA")
    assert mm._game_data(xiso) == "an Xbox disc image signature"


# ── the mods folder ──────────────────────────────────────────────────────


def test_mods_dir_recorded_and_moved(d, monkeypatch):
    monkeypatch.delenv(registry.ENV, raising=False)
    root = os.path.join(d, "game")
    os.makedirs(root)
    path, how = registry.resolve_dir(root)
    assert how == "default" and path == os.path.join(registry.state_dir(root), "mods")
    a, b = os.path.join(d, "a"), os.path.join(d, "b")
    assert registry.resolve_dir(root, a) == (a, "--mods-dir")
    assert registry.resolve_dir(root) == (a, "recorded")
    with pytest.raises(Refusal) as e:
        registry.resolve_dir(root, b)
    assert e.value.code == "mods_dir" and "--mods-dir-move" in str(e.value)
    monkeypatch.setenv(registry.ENV, b)
    with pytest.raises(Refusal):
        registry.resolve_dir(root)
    assert registry.resolve_dir(root, b, move=True) == (b, "--mods-dir")
    assert registry.resolve_dir(root, None) == (b, registry.ENV)


def test_registry_roundtrip(d):
    r = registry.Registry(d)
    r.put("counter", in_build=True, origin="git", source="https://x/y.git", commit="ab" * 20)
    r.put("other", in_build=False, origin="path", source=d)
    r.save()
    again = registry.Registry(d)
    assert again.get("counter")["commit"] == "ab" * 20
    assert again.in_build() == ["counter"]


# ── mods add: folder, zip, git ───────────────────────────────────────────


def test_kind_of():
    assert fetch.kind_of("https://example.invalid/m.git#v1") == "git"
    assert fetch.kind_of("git@example.invalid:me/m.git") == "git"
    for bad in ("git://example.invalid/m", "http://example.invalid/m", "ext::sh -c x"):
        with pytest.raises(Refusal) as e:
            fetch.kind_of(bad)
        assert e.value.code == "url_scheme"


def zip_of(src, out, prefix="counter/", extra=()):
    with zipfile.ZipFile(out, "w") as z:
        for dd, _dirs, files in os.walk(src):
            for f in files:
                full = os.path.join(dd, f)
                z.write(full, prefix + os.path.relpath(full, src))
        for name, data in extra:
            z.writestr(name, data)
    return out


def test_unpack_zip(d):
    src = package(os.path.join(d, "src"), "counter")
    out = os.path.join(d, "out")
    fetch.unpack_zip(zip_of(src, os.path.join(d, "m.zip")), out)
    assert os.path.isfile(os.path.join(out, mm.FILE))
    bad = zip_of(src, os.path.join(d, "bad.zip"), extra=[("../evil.c", "x")])
    with pytest.raises(Refusal) as e:
        fetch.unpack_zip(bad, os.path.join(d, "out2"))
    assert "leaves the package" in str(e.value) and not os.path.exists(os.path.join(d, "out2"))
    big = zip_of(
        src, os.path.join(d, "big.zip"), extra=[("counter/src/b.h", "\0" * (mm.MAX_FILE + 1))]
    )
    with pytest.raises(Refusal):
        fetch.unpack_zip(big, os.path.join(d, "out3"))


def git(cwd, *args):
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
    )
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def mods_main(root, *argv):
    return main.main(["--game", root, "mods", *argv])


def last_json(capsys):
    out = capsys.readouterr().out
    return json.loads(out[out.index("{") :])


@pytest.fixture
def game(d, monkeypatch):
    """The test game as a git clone (so its mods folder is in its git dir),
    current while the test runs."""
    monkeypatch.delenv(registry.ENV, raising=False)
    with fake_tree(d) as (root, tk):
        shutil.copy(os.path.join(GAME, ".gitignore"), root)
        # The game compiles its packages in (else its third-party ones are
        # left out: effective.compiles_packages).
        write(os.path.join(root, "CMakeLists.txt"), "add_executable(game)\nxboxrecomp_mods(game)\n")
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "game")
        yield root, tk


def test_add_folder_zip_git_and_remove(d, game, capsys):
    root, _tk = game
    src = package(os.path.join(d, "pkgs"), "counter")
    assert mods_main(root, "add", src, "--json") == 0
    doc = last_json(capsys)
    assert doc["ok"] and doc["origin"] == "path" and doc["rebuild_cost"]["class"] == "compile"
    assert "native code" in doc["warning"]
    md = registry.default_dir(root)
    assert os.path.isfile(os.path.join(md, "counter", mm.FILE))
    # The same id again needs --replace.
    assert mods_main(root, "add", src, "--json") == 1
    assert last_json(capsys)["code"] == "duplicate"
    # A zip, replacing it.
    z = zip_of(src, os.path.join(d, "counter.zip"))
    assert mods_main(root, "add", z, "--replace", "--json") == 0
    assert last_json(capsys)["origin"] == "zip"
    # A git URL (file://), at a tag.
    repo = os.path.join(d, "repo")
    shutil.copytree(src, repo)
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "one")
    git(repo, "tag", "v1")
    assert mods_main(root, "add", "file://%s#v1" % repo, "--replace", "--json") == 0
    doc = last_json(capsys)
    assert doc["origin"] == "git" and doc["commit"] == git(repo, "rev-parse", "HEAD")
    assert not os.path.exists(os.path.join(md, "counter", ".git"))
    assert os.path.isdir(os.path.join(md, ".cache", "git", "counter", ".git"))
    # update: nothing new.
    assert mods_main(root, "update", "counter", "--json") == 0
    assert last_json(capsys)["applied"] is False
    # The game's tree stays clean through all of it.
    assert git(root, "status", "--porcelain") == ""
    assert mods_main(root, "remove", "counter", "--yes", "--json") == 0
    assert not os.path.exists(os.path.join(md, "counter"))
    assert registry.Registry(md).get("counter") is None


def test_add_refuses_a_bad_package(d, game, capsys):
    root, _tk = game
    src = package(os.path.join(d, "pkgs"), "counter", extra='default = "on"')
    assert mods_main(root, "add", src, "--json") == 1
    doc = last_json(capsys)
    assert doc["code"] == "check" and 'must be "off"' in doc["message"]
    md = registry.default_dir(root)
    assert not os.path.exists(os.path.join(md, "counter"))
    assert os.listdir(os.path.join(md, ".cache", "tmp")) == []


def test_builtin_refusals(d, game, capsys):
    root, _tk = game
    package(os.path.join(root, "mods"), "bright", origin="builtin")
    for verb in ("remove", "exclude", "include"):
        assert mods_main(root, verb, "bright", "--json") == 1
        doc = last_json(capsys)
        assert doc["code"] == "builtin", doc
        assert "mods disable bright" in doc["message"] and "--unload" in doc["message"]


def test_exclude_include_and_list(d, game, capsys):
    root, _tk = game
    package(os.path.join(root, "mods"), "bright", origin="builtin")
    mods_main(root, "add", package(os.path.join(d, "p"), "counter"), "--json")
    capsys.readouterr()
    assert mods_main(root, "exclude", "counter", "--json") == 0
    capsys.readouterr()
    assert mods_main(root, "list", "--json") == 0
    rows = {r["id"]: r for r in last_json(capsys)["mods"]}
    assert rows["bright"]["origin"] == "built-in" and rows["bright"]["in_build"]
    assert rows["counter"]["in_build"] is False and rows["counter"]["third_party"]
    assert rows["counter"]["rebuild_cost"] == {
        "class": "compile",
        "stages": ["build"],
        "estimate_s": None,
    }
    assert mods_main(root, "include", "counter", "--json") == 0


def test_new_writes_a_package_that_checks(d, game, capsys, monkeypatch):
    root, tk = game
    write(os.path.join(tk, "src", "enhance", "mod.h"), "#define XBOX_MOD_API_VERSION 14u\n")
    write(
        os.path.join(tk, "templates", "mod", "demo_mod.c"),
        '#include "demo_mod.h"\nconst void *demo_mod(void) { return 0; }\n',
    )
    out = os.path.join(d, "newmod")
    assert mods_main(root, "new", "newmod", "--out", out, "--json") == 0
    capsys.readouterr()
    assert mods_main(root, "check", out, "--json") == 0, capsys.readouterr()
    assert last_json(capsys)["ok"]
    # Inside the game's tree it would make the clone dirty.
    monkeypatch.chdir(root)
    assert mods_main(root, "new", "inside", "--json") == 1
    assert last_json(capsys)["code"] == "inside_game"


# ── the config writer ────────────────────────────────────────────────────


def test_config_edit():
    text = "# mine\n[mods]\nother = true\ncounter = false   # off\n\n[render]\nscale = 2\n"
    out = cfg.edit(text, "counter", True)
    assert "counter = true   # off\n" in out and "# mine" in out and "other = true" in out
    out = cfg.edit("[render]\nscale = 2\n", "counter", True)
    assert out.endswith("[mods]\ncounter = true\n") and tomllib_loads(out)["mods"]["counter"]
    # A mod's own keys are flat names under [mods] (never a [mods.<id>]
    # table, which would clash with the switch mods.<id>).
    out = cfg.edit('[mods]\n"bright.enable" = false\n', "bright.enable", True)
    assert tomllib_loads(out)["mods"]["bright.enable"] is True
    out = cfg.edit("[render]\nscale = 2\n", "bright.mode", "on")
    assert '"bright.mode" = "on"' in out and tomllib_loads(out)["mods"]["bright.mode"] == "on"
    # --purge-config: the package's keys go, the switch stays.
    out = cfg.edit(
        '[mods]\ncounter = true\n"counter.step" = 2\nother = 1\n', "counter", False, "counter"
    )
    assert tomllib_loads(out)["mods"] == {"counter": False, "other": 1}


def tomllib_loads(text):
    import tomllib

    return tomllib.loads(text)


def test_config_switch():
    third = mm.norm(
        {"schema": 1, "mod": {"id": "counter", "default": "off"}, "build": {"sources": []}},
        mm.THIRD,
    )
    assert cfg.switch(third, True, False) == ("counter", True)
    assert cfg.switch(third, False, True) == ("counter", False)
    enum = mm.norm(
        {
            "schema": 1,
            "mod": {
                "id": "bright",
                "enable": {"key": "bright.mode", "kind": "enum", "on": "auto", "off": "off"},
            },
        },
        mm.BUILTIN,
    )
    assert cfg.switch(enum, True, False) == ("bright.mode", "auto")
    assert cfg.switch(enum, False, True) == ("bright", False)
    aspect = mm.norm(
        {"schema": 1, "mod": {"id": "wide", "enable": {"key": "wide.enable", "kind": "aspect"}}},
        mm.BUILTIN,
    )
    with pytest.raises(Refusal) as e:
        cfg.switch(aspect, True, False)
    assert e.value.code == "aspect"


def test_config_write_seeds_and_backs_up(d):
    seed = os.path.join(d, "config.seed.toml")
    write(seed, "[render]\nscale = 1\n")
    path = os.path.join(d, "data", "config", "config.toml")
    got, changed = cfg.write(path, "counter", True, seed=seed)
    assert changed and tomllib_loads(read(got)) == {
        "render": {"scale": 1},
        "mods": {"counter": True},
    }
    _, changed = cfg.write(path, "counter", True, seed=seed)
    assert not changed
    cfg.write(path, "counter", False)
    assert os.path.isfile(path + ".bak")


# ── the build set ────────────────────────────────────────────────────────


def test_no_package_changes_nothing(d, game):
    root, _tk = game
    G = manifest.current()
    before = (G.m, G.names, G.releases, list(G.seeds), G.hook_functions)
    bs = effective.apply(G)
    assert (
        bs.packages == [] and (G.m, G.names, G.releases, list(G.seeds), G.hook_functions) == before
    )
    assert record.options_rows(bs) == []
    assert plib.options_digest({}, None, None, record.options_rows(bs)) == plib.options_digest({})


def test_build_set_order_and_skips(d, game):
    root, _tk = game
    package(os.path.join(root, "mods"), "bright", origin="builtin", extra="order = 50")
    md = registry.default_dir(root)
    reg = registry.Registry(md)
    for mid, extra in (("counter", ""), ("aaa", "order = 100"), ("late", 'version = "x"')):
        package(md, mid, extra=extra if mid != "late" else "")
        reg.put(mid, in_build=True, origin="path", source="x")
    # One for another game: left out with why.
    package(md, "late", game="blinx1")
    reg.put("gone", in_build=True, origin="path", source="x")
    reg.save()
    G = manifest.current()
    bs = effective.apply(G)
    assert [p.id for p in bs.packages] == ["bright", "aaa", "counter"]
    why = {s["id"]: s["reason"] for s in bs.skipped}
    assert "not this game" in why["late"] and why["gone"] == "its folder is gone"
    assert [r[0] for r in record.options_rows(bs)] == ["aaa", "counter"]
    assert record.modded(bs)
    # --no-user-mods: the built-ins alone.
    assert [p.id for p in effective.apply(G, user=False).packages] == ["bright"]


def test_hooks_game_wins_and_dedup(d, game, monkeypatch):
    root, _tk = game
    G = manifest.current()
    md = registry.default_dir(root)
    reg = registry.Registry(md)
    game_hook = G.m["mods"]["hook_functions"]
    va = "0x00011000"
    package(md, "one", hooks_='[hooks]\nfunctions = ["%s"]\nskip = ["%s"]\n' % (va, va))
    package(md, "two", hooks_='[hooks]\nfunctions = ["%s"]\nskip = ["%s"]\n' % (va, va))
    for mid in ("one", "two"):
        reg.put(mid, in_build=True, origin="path", source="x")
    reg.save()
    bs = effective.apply(G)
    ids = [p.id for p in bs.packages]
    why = {s["id"]: s["reason"] for s in bs.skipped}
    # Two packages may not both skip one function's body: the second is left out.
    assert ids == ["one"] and "skip" in why["two"], (ids, why)
    assert G.m["mods"]["hook_functions"][: len(game_hook)] == game_hook
    assert va in G.m["mods"]["hook_functions"]
    # The merged list goes beside the analysis; the game's tracked file stays.
    assert G.hook_functions == os.path.join(G.out, "hooks", "hook_functions.json")
    assert git(root, "status", "--porcelain") == ""


def test_resolve_dedups_and_refuses_third_party(d):
    from test_hooks import CALLERS, FUNCS, listing

    vas = {n: "0x%08X" % v for n, v in listing(os.path.join(d, "out"), FUNCS, CALLERS).items()}
    a, b = vas["cdecl"], vas["stdcall"]

    class BS:
        owners = {a.lower(): "one", "name:nope": "bad"}
        third = [type("P", (), {"id": "one"}), type("P", (), {"id": "bad"})]
        skippers = {}
        overrides = {}

    class G:
        m = {
            "mods": {"hook_functions": [a, a.lower(), b], "signatures": {}, "st0": [], "no_st0": []}
        }
        out = os.path.join(d, "out")
        recomp_manual = os.path.join(d, "manual.c")
        xbe = os.path.join(d, "default.xbe")
        names = ""
        mods = BS

        @staticmethod
        def rel(p):
            return p

    deduped = []
    slots = hooks.resolve(G, deduped=deduped)
    assert [s["va"] for s in slots] == [a, b]
    assert deduped == [{"entry": a.lower(), "same_as": a}]
    # Two game entries for one VA stay an error.
    G.mods = None
    with pytest.raises(CliError, match="the same function as"):
        hooks.resolve(G)
    # A third-party package's bad entry refuses the package, not the build.
    G.mods = BS
    G.m = {"mods": {"hook_functions": [a, "0x7FFF0000"], "signatures": {}, "st0": [], "no_st0": []}}
    BS.owners = {"0x7FFF0000": "bad"}
    with pytest.raises(hooks.PackagesRefused) as e:
        hooks.resolve(G)
    assert list(e.value.refused) == ["bad"]


# ── the generated files ──────────────────────────────────────────────────


def test_cmake_value_quotes_every_character():
    assert generate.cmake_value("src/a.c") == '"src/a.c"'
    v = generate.cmake_value('/x/a b"c$d;e\\f${HOME}')
    assert v == '[=[/x/a b"c$d;e\\f${HOME}]=]'
    assert generate.cmake_value("a]=]b") == "[==[a]=]b]==]"
    with pytest.raises(CliError):
        generate.cmake_value("a\nb")


def test_table_c_forms():
    none = generate.table_c("blinx2", [])
    assert "s_entries[]" not in none and "static const struct xbox_mod *t[1];" in none
    rows = [(10, "bright", "bright_mod", False), (100, "counter", "counter_mod", True)]
    two = generate.table_c("blinx2", rows)
    assert '    { 10, "bright", bright_mod, 0 },' in two
    assert '    { 100, "counter", counter_mod, 1 },' in two
    assert "third[n++] = (unsigned char)s_entries[i].third;" in two
    assert "xbox_mod_register_origins(third);" in two


def test_generate_writes_once(d, game):
    root, _tk = game
    md = registry.default_dir(root)
    reg = registry.Registry(md)
    rows = '[[env]]\nid = "COUNTER_STEP"\ntier = "CONFIG"\nname = "RECOMP_COUNTER_STEP"\nhelp = "Step."\n'
    package(md, "counter", hooks_=rows)
    reg.put("counter", in_build=True, origin="path", source="x")
    reg.save()
    G = manifest.current()
    bs = effective.apply(G)
    out = generate.write(G, bs)
    text = read(out["list"])
    assert "set(XBR_MODS_SCHEMA 1)" in text and 'set(XBR_MODS_TABLE "xbr_mods.c")' in text
    assert "set(XBR_MODS_PKG_counter_DIR " in text and md.replace(os.sep, "/") in text
    assert "XBR_MODS_ENV_HEADER" in text
    env = read(out["env"])
    assert 'X(COUNTER_STEP, CONFIG, "RECOMP_COUNTER_STEP", NULL, "Step.")' in env
    mt = os.stat(out["table"]).st_mtime_ns
    generate.write(G, bs)
    assert os.stat(out["table"]).st_mtime_ns == mt
    # Nothing it writes dirties the game's tree.
    assert (
        subprocess.run(
            ["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True
        ).stdout
        == ""
    )


# Read once, at import: a test that runs earlier may leave XBOXRECOMP_DIR
# naming its own fake toolkit.
_TOOLKIT_AT_IMPORT = os.environ.get("XBOXRECOMP_DIR")


def toolkit_with_mods():
    tk = _TOOLKIT_AT_IMPORT
    if not tk or not os.path.isfile(os.path.join(tk, "cmake", "xboxrecomp_mods.cmake")):
        return None
    if not shutil.which("cmake"):
        return None
    return tk


GAME_MAIN = r"""
#include <stdio.h>
#include "xbr_mods.h"
int main(void)
{
    const struct xbr_mod_entry *e;
    int n = xbr_mods_entries(&e);
    for (int i = 0; i < n; i++)
        printf("%s%s\n", e[i].id, e[i].third ? "*" : "");
    xbr_mods_register();
    return 0;
}
"""


@pytest.mark.skipif(toolkit_with_mods() is None, reason="no toolkit with xboxrecomp_mods()")
def test_generated_list_builds_with_the_toolkit(tmp_path):
    """The CLI's list and table through the toolkit's xboxrecomp_mods(),
    with a mods folder whose path holds a space, a quote, a $ and a ;."""
    tk = toolkit_with_mods()
    d = str(tmp_path)
    root = os.path.join(d, "game")
    mods_dir = os.path.join(d, 'my mods "x" $HOME; y')
    pk = [
        mm.load(package(os.path.join(root, "mods"), "bright", origin="builtin"), mm.BUILTIN)[0],
        mm.load(package(mods_dir, "counter"), mm.THIRD)[0],
    ]
    assert all(pk), pk
    out = os.path.join(root, "out", "mods")
    table = os.path.join(out, "xbr_mods.c")
    os.makedirs(out)
    with open(table, "w", encoding="utf-8") as f:
        f.write(generate.table_c("fixture", generate.entries(pk)))
    lst = os.path.join(out, "xbr_mods.cmake")
    with open(lst, "w", encoding="utf-8") as f:
        f.write(generate.list_cmake("fixture", root, out, pk, table))
    write(os.path.join(root, "main.c"), GAME_MAIN)
    write(
        os.path.join(root, "CMakeLists.txt"),
        "cmake_minimum_required(VERSION 3.20)\nproject(fixture C)\nset(CMAKE_C_STANDARD 11)\n"
        "set(XBOXRECOMP_ENHANCE ON)\n"
        "include(%s/tests/mods_cmake/mod_runtime.cmake)\n"
        "include(%s/cmake/xboxrecomp_mods.cmake)\n"
        "mods_fixture_runtime(modrt)\n"
        "add_executable(game main.c)\ntarget_link_libraries(game PRIVATE modrt)\n"
        "xboxrecomp_mods(game)\n" % (tk, tk),
    )
    b = os.path.join(d, "build")
    env = dict(os.environ)
    if shutil.which("xcrun") is None:
        env.pop("DEVELOPER_DIR", None)
    r = subprocess.run(
        ["cmake", "-S", root, "-B", b, "-DXBR_MODS_CMAKE=" + lst],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, (
        r.stdout[-3000:]
        + r.stderr[-3000:]
        + repr(
            {
                k: v
                for k, v in env.items()
                if k.startswith(("CC", "CMAKE", "XBOX", "DEVELOPER", "SDK"))
            }
        )
    )
    r = subprocess.run(["cmake", "--build", b, "-j", "8"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    exe = os.path.join(b, "game")
    got = subprocess.run([exe], capture_output=True, text=True, check=True).stdout.split()
    assert got == ["bright", "counter*"]
    with open(exe, "rb") as f:
        data = f.read()
    assert mods_dir.encode() not in data and mods_dir.lstrip("/").encode() not in data


# ── identity and the record ──────────────────────────────────────────────


def test_options_digest_with_mods():
    vals = {"CMAKE_BUILD_TYPE": "Release"}
    base = plib.options_digest(vals)
    assert plib.options_digest(vals, mods=[]) == base
    one = plib.options_digest(vals, mods=[["counter", "1.0.0", "a" * 64]])
    two = plib.options_digest(vals, mods=[["counter", "1.0.1", "a" * 64]])
    assert one and two and len({base, one, two}) == 3


def test_record_and_golden_refusal(d):
    from xboxrecomp_cli import golden_run

    class P:
        def __init__(self, mid, origin):
            self.id, self.origin, self.sha256 = mid, origin, "b" * 64
            self.doc = {"mod": {"version": "1.0.0"}}

    bs = effective.BuildSet()
    bs.packages = [P("bright", mm.BUILTIN), P("counter", mm.THIRD)]
    exe = os.path.join(d, "game")
    write(exe, "x")
    assert golden_run.user_mods_refusal(exe, False) is None  # no record: an older build
    record.write_record(exe, bs)
    assert record.third_ids(record.read_record(exe)) == ["counter"]
    why = golden_run.user_mods_refusal(exe, False)
    assert "counter" in why and "--allow-user-mods" in why
    assert golden_run.user_mods_refusal(exe, True) is None
    assert golden_run.parse(["--allow-user-mods"])["allow_user_mods"]
    assert record.dropped([{"id": "old", "version": "1", "origin": "git"}], bs) == [
        {"id": "old", "version": "1"}
    ]


def test_shared_feature_row_only_with_builtin_mods(d, game):
    root, tk = game
    os.remove(os.path.join(root, "CMakeLists.txt"))
    G = manifest.current()
    names = [r["name"] for r, _ in shared_features.report(G, tk)]
    assert "mods" not in names
    package(os.path.join(root, "mods"), "bright", origin="builtin")
    write(os.path.join(tk, "cmake", "xboxrecomp_mods.cmake"), "# x\n")
    rows = dict((r["name"], g) for r, g in shared_features.report(G, tk))
    if manifest.builds_enhance(G.m):
        assert rows["mods"] == ["no xboxrecomp_mods(<exe>) in the game's CMake"]


def test_rebuild_cost_classes(d):
    t = {"hooks": 2.0, "recomp": 70.0, "parse": 1.0, "build macos (build-macos)": 30.0}
    seeds = mm.norm({"schema": 1, "mod": {"id": "x"}, "hooks": {"seeds": ["0x00011000"]}}, mm.THIRD)
    assert mods_cli.cost(seeds, t, "macos")["class"] == "analyze"
    hk = mm.norm({"schema": 1, "mod": {"id": "x"}, "hooks": {"functions": ["0x1"]}}, mm.THIRD)
    c = mods_cli.cost(hk, t, "macos")
    assert c == {"class": "recomp", "stages": ["hooks", "recomp", "build"], "estimate_s": 102.0}
    plain = mm.norm({"schema": 1, "mod": {"id": "x"}}, mm.THIRD)
    assert mods_cli.cost(plain, {}, "macos") == {
        "class": "compile",
        "stages": ["build"],
        "estimate_s": None,
    }


def test_help_lists_mods():
    ap, _ = main.make_parser()
    assert "mods list|add|enable|disable" in ap.format_help()
    assert host.Refusal  # the verbs' refusals carry a code


# ── the build set against the analysis (D4) ──────────────────────────────


def _listing_with_inner(G):
    """test_hooks' listing in G.out, plus a function start inside cdecl's
    body; {name: '0x...'}."""
    from test_hooks import CALLERS, FUNCS, listing

    vas = {n: "0x%08X" % v for n, v in listing(G.out, FUNCS, CALLERS).items()}
    fj = os.path.join(G.out, "disasm", "functions.json")
    rows = json.loads(read(fj))
    rows.append({"start": "0x00011002", "end": "0x00011004", "name": "x", "section": ".text"})
    write(fj, json.dumps(rows))
    vas["inner"] = "0x00011002"
    return vas


def _put(root, *ids, in_build=True):
    reg = registry.Registry(registry.default_dir(root))
    for mid in ids:
        reg.put(mid, in_build=in_build, origin="path", source="x")
    reg.save()


def test_refused_package_leaves_nothing_in_the_analysis(d, game, monkeypatch):
    """D4: a package refused in the hooks stage, which seeded the analysis,
    has the analysis run again without it; no slot, seed or name of it is
    left, and its refusal holds while nothing it was judged on moves."""
    from xboxrecomp_cli import pipeline

    root, _tk = game
    G = manifest.current()
    vas = _listing_with_inner(G)
    md = registry.default_dir(root)
    package(
        md,
        "inner",
        extra="",
        hooks_='[hooks]\nfunctions = ["%s"]\nseeds = ["%s"]\n' % (vas["inner"], vas["inner"]),
    )
    with open(os.path.join(md, "inner", mm.FILE), "a", encoding="utf-8") as f:
        f.write('[[name]]\nname = "inner_probe"\nkind = "function"\naddr = 0x00011002\n')
    _put(root, "inner")
    bs = effective.apply(G)
    assert [p.id for p in bs.packages] == ["inner"]
    assert any("mods" in s for s in G.seeds)
    ran = []
    monkeypatch.setattr(
        pipeline, "analyze_stages", lambda: [("parse", lambda extra=(): ran.append("parse"))]
    )
    slots, _u, _dd = pipeline._resolve_hooks(G)
    assert ran == ["parse"], "the analysis must run again without the refused seeds"
    assert G.mods.packages == [] and slots == []
    assert not any("mods" in s for s in G.seeds)
    assert vas["inner"] not in G.m["mods"]["hook_functions"]
    assert not G.names or "inner_probe" not in read(G.names)
    why = effective.load_refused(G)["inner"]["reason"]
    assert "lies inside" in why
    # The next build set leaves it out from the record, the analysis not run.
    bs = effective.apply(G)
    assert bs.packages == [] and any(s["id"] == "inner" for s in bs.skipped)


def test_claim_on_another_packages_slot_and_its_refusal_lifts(d, game, monkeypatch):
    """D4: a third-party st0/no_st0 on a slot it does not own must say what
    the slot is (here the stack walk of another package's entry); the
    refusal is keyed on the rest of the build set, so removing the owner
    brings the refused package back."""
    from xboxrecomp_cli import pipeline

    root, _tk = game
    G = manifest.current()
    vas = _listing_with_inner(G)
    va = vas["cdecl"]
    md = registry.default_dir(root)
    package(md, "aowner", hooks_='[hooks]\nfunctions = ["%s"]\n' % va)
    package(md, "bclaim", hooks_='[hooks]\nfunctions = ["%s"]\nst0 = ["%s"]\n' % (va, va))
    package(md, "cagree", hooks_='[hooks]\nfunctions = ["%s"]\nno_st0 = ["%s"]\n' % (va, va))
    _put(root, "aowner", "bclaim", "cagree")
    monkeypatch.setattr(pipeline, "analyze_stages", lambda: [])
    effective.apply(G)
    assert G.mods.claims == {va: {"bclaim": True, "cagree": False}}
    # The claims do not decide the slot: the walk does.
    assert G.m["mods"]["st0"] == [] and G.m["mods"]["no_st0"] == []
    slots, _u, _dd = pipeline._resolve_hooks(G)
    assert [p.id for p in G.mods.packages] == ["aowner", "cagree"]
    assert slots[0]["x87"] is False and slots[0]["x87_from"] == "walk"
    why = effective.load_refused(G)["bclaim"]["reason"]
    assert "does not change a slot it does not own" in why and "stack walk" in why
    assert any(s["id"] == "bclaim" for s in effective.apply(G).skipped)
    # A package whose override disagrees with the owner's is a static clash.
    package(
        md, "downer", hooks_='[hooks]\nfunctions = ["%s"]\nst0 = ["%s"]\n' % ((vas["stdcall"],) * 2)
    )
    package(
        md,
        "eclaim",
        hooks_='[hooks]\nfunctions = ["%s"]\nno_st0 = ["%s"]\n' % ((vas["stdcall"],) * 2),
    )
    _put(root, "downer", "eclaim")
    bs = effective.apply(G)
    assert "returns" in {s["id"]: s["reason"] for s in bs.skipped}["eclaim"]
    _put(root, "downer", "eclaim", in_build=False)
    # The owner gone: the claimer owns the slot, and comes back.
    _put(root, "aowner", "cagree", in_build=False)
    bs = effective.apply(G)
    assert [p.id for p in bs.packages] == ["bclaim"], bs.skipped
    slots, _u, _dd = pipeline._resolve_hooks(G)
    assert slots[0]["x87"] is True and "bclaim" not in effective.load_refused(G)


def test_claim_on_a_game_slot_checks_the_walk(d, game):
    """D4: the game's own entry, resolved by the stack walk: a third-party
    no_st0 that disagrees is refused; one that agrees passes."""
    root, _tk = game
    G = manifest.current()
    vas = _listing_with_inner(G)
    va = vas["cdecl"]
    G.m = dict(G.m, mods=dict(G.m["mods"], hook_functions=[va]))
    G.mods_base = None
    md = registry.default_dir(root)
    package(md, "yes", hooks_='[hooks]\nfunctions = ["%s"]\nst0 = ["%s"]\n' % (va, va))
    package(md, "no", hooks_='[hooks]\nfunctions = ["%s"]\nno_st0 = ["%s"]\n' % (va, va))
    _put(root, "yes", "no")
    effective.apply(G)
    assert G.m["mods"]["st0"] == [] and G.m["mods"]["no_st0"] == []
    with pytest.raises(hooks.PackagesRefused) as e:
        hooks.resolve(G)
    # cdecl leaves the x87 stack alone: no_st0 agrees, st0 is refused.
    assert list(e.value.refused) == ["yes"]
    assert "stack walk" in e.value.refused["yes"][0]


def test_refusal_context_moves_with_the_others(d, game):
    root, _tk = game
    G = manifest.current()
    a = effective.refusal_context(G, [("x", "1" * 64)])
    assert a == effective.refusal_context(G, [("x", "1" * 64)])
    assert a != effective.refusal_context(G, [])
    assert a != effective.refusal_context(G, [("x", "2" * 64)])


def test_builtin_hooks_and_seeds_keep_gen_fresh_for_bench(d, game):
    """D9: a key written with the built-ins' seeds is fresh for a later
    command that merges nothing itself (a bench build), and a key written
    with third-party packages names --no-user-mods when stale without
    them."""
    from xboxrecomp_cli import pipeline

    root, _tk = game
    package(
        os.path.join(root, "mods"),
        "bright",
        origin="builtin",
        hooks_='[hooks]\nseeds = ["0x00011000"]\n',
    )
    G = manifest.current()
    effective.apply(G, user=False)
    pipeline.write_gen_key()
    G2 = manifest.load(root)
    manifest.use(G2)
    assert pipeline.gen_stale_reasons() == []
    assert getattr(G2, "mods", None) is not None
    # Third-party packages in the key, none now, and something stale.
    key = json.loads(read(G2.gen_key))
    key["user_mods"] = ["counter"]
    key["xbe_sha256"] = "0" * 64
    write(G2.gen_key, json.dumps(key))
    with pytest.raises(CliError, match="--no-user-mods") as e:
        pipeline.refuse_stale_gen("--stale-gen-ok")
    assert "counter" in str(e.value)


def test_game_without_the_cmake_call_leaves_third_party_out(d, game, monkeypatch):
    """D5: no xboxrecomp_mods() call, no third-party package (no identity,
    record or slots), unless a developer sets the override."""
    root, _tk = game
    os.remove(os.path.join(root, "CMakeLists.txt"))
    package(registry.default_dir(root), "counter")
    _put(root, "counter")
    G = manifest.current()
    monkeypatch.delenv(effective.UNCOMPILED_OK, raising=False)
    bs = effective.apply(G)
    assert bs.packages == [] and not record.modded(bs)
    why = {s["id"]: s["reason"] for s in bs.skipped}
    assert "xboxrecomp_mods()" in why["counter"] and effective.UNCOMPILED_OK in why["counter"]
    monkeypatch.setenv(effective.UNCOMPILED_OK, "1")
    bs = effective.apply(G)
    assert [p.id for p in bs.packages] == ["counter"] and record.modded(bs)


# ── start code on the target's objects (D10) ────────────────────────────

CTOR_SRC = """#ifdef _WIN32
__attribute__((constructor)) static void win_only(void) {}
#endif
__attribute__((constructor(101))) static void early(void) {}
int ctor_x;
"""


def test_ctor_section_names():
    good = [
        ".init_array",
        ".init_array.00101",
        ".fini_array",
        ".ctors",
        ".ctors.65434",
        ".dtors",
        ".preinit_array",
        ".init",
        ".fini",
        ".CRT$XCU",
        ".CRT$XIA",
        ".CRT$XPZ",
        ".CRT$XTA",
        ".CRT$XLB",
        ".CRT$XDA",
        "__mod_init_func",
        "__mod_term_func",
        "__init_offsets",
    ]
    for n in good:
        assert mods_compile().CTOR_SECTIONS.match(n), n
    for n in (".text", ".initx", ".init\n", ".CRT$XBA", ".rodata", ".init_arrayx"):
        assert not mods_compile().CTOR_SECTIONS.match(n), n


def mods_compile():
    from xboxrecomp_cli.mods import compile as c

    return c


def _clang_targets():
    cc = shutil.which("clang") or shutil.which("cc")
    if not cc:
        return None
    r = subprocess.run([cc, "--version"], capture_output=True, text=True, check=False)
    return cc if "clang" in r.stdout else None


@pytest.mark.skipif(_clang_targets() is None, reason="no clang to cross-compile with")
@pytest.mark.parametrize(
    "triple,target",
    [("x86_64-w64-windows-gnu", "windows"), ("x86_64-unknown-linux-gnu", "linux")],
)
def test_start_code_reads_the_targets_objects(tmp_path, triple, target):
    """D10: a constructor only the target compiles (#ifdef _WIN32), or one
    with a priority, is found in the target's own objects."""
    c = mods_compile()
    od = c.target_objdump(target)
    if od is None:
        pytest.skip("no objdump that reads %s objects" % target)
    src = tmp_path / "c.c"
    src.write_text(CTOR_SRC)
    obj = tmp_path / "pkg" / "c.o"
    obj.parent.mkdir()
    subprocess.run(
        [_clang_targets(), "-target", triple, "-c", str(src), "-o", str(obj)], check=True
    )
    bad = c.start_code(str(tmp_path), {"counter": ["pkg/c.o"]}, od)
    assert "counter" in bad
    text = bad["counter"][0]
    assert (".ctors" in text) if target == "windows" else (".init_array.101" in text), text


def test_package_objects_from_build_ninja(tmp_path):
    c = mods_compile()
    pkg = tmp_path / "my mods" / "counter"
    (pkg / "src").mkdir(parents=True)

    class P:
        id, path = "counter", str(pkg)

    staged = "/b/xbr_mods/t/game/pkg/counter/src/counter.c"
    esc = str(pkg / "src" / "two.c").replace(" ", "$ ")
    (tmp_path / "build.ninja").write_text(
        "build CMakeFiles/game.dir/main.c.o: C_COMPILER__game_unscanned_Release /g/main.c || x\n"
        "build CMakeFiles/game.dir/xbr_mods/a.c.o: C_COMPILER__game_unscanned_Release %s\n"
        "build CMakeFiles/game.dir/two.c.o: C_COMPILER__game_unscanned_Release %s | dep\n"
        % (staged, esc)
    )
    got = c.package_objects(str(tmp_path), [P])
    assert got == {"counter": ["CMakeFiles/game.dir/xbr_mods/a.c.o", "CMakeFiles/game.dir/two.c.o"]}
    assert c.package_objects(str(tmp_path / "none"), [P]) is None


def test_start_check_refuses_when_it_cannot_run(d, game):
    from xboxrecomp_cli import build as build_mod

    root, _tk = game
    package(registry.default_dir(root), "counter")
    _put(root, "counter")
    bs = effective.apply(manifest.current())
    with pytest.raises(Refusal, match="cannot run") as e:
        build_mod.mods_start_check("macos", os.path.join(d, "nobuild"), None, {}, bs)
    assert e.value.code == "mods_start_code"
    # No third-party package: nothing to check.
    build_mod.mods_start_check("macos", os.path.join(d, "nobuild"), None, {}, effective.BuildSet())


# ── intake, validators and records ───────────────────────────────────────


def test_validators_take_no_trailing_newline():
    from xboxrecomp_cli import symbols

    assert symbols.IDENT.match("abc") and not symbols.IDENT.match("abc\n")
    assert not mm.ID_RE.match("counter\n")
    assert mm.DEFINE_RE.match("A=1.2+x-y") and not mm.DEFINE_RE.match("A=1\n")
    assert not mm.DEFINE_RE.match("A=$(x)") and not mm.DEFINE_RE.match("A=a;b")
    assert not mm.SHA_RE.match("a" * 64 + "\n")
    assert not manifest.HOOK_VA.match("0x1000\n") and not manifest.HOOK_NAME.match("name:x\n")
    assert not manifest.HOOK_SIG.match("sig:x\n")
    assert not generate._PLAIN.match("a\n")
    assert mm.url_ok("https://example.invalid/x") and not mm.url_ok("https://example.invalid/\n")


def test_manifest_review_rules(d):
    def probs(mid="counter", origin="third", **kw):
        return problems_of(
            package(d, mid, origin=origin, **kw), mm.THIRD if origin == "third" else mm.BUILTIN
        )

    assert any("100 or more" in x for x in probs(extra="order = 5"))
    assert any("outside 0.." in x for x in probs(extra="order = 99999999"))
    assert not probs(mid="ok1", extra="order = 100")
    assert any("must start with counter_" in x for x in probs(hooks_='entry = "other_mod"'))
    shutil.rmtree(os.path.join(d, "bright"), ignore_errors=True)
    p = package(d, "bright", origin="builtin")
    text = read(os.path.join(p, mm.FILE)).replace('"bright.enable"', '"other.enable"')
    write(os.path.join(p, mm.FILE), text)
    assert any("must start with bright." in x for x in problems_of(p, mm.BUILTIN))
    # Another .toml at the top is refused.
    p = package(d, "tops")
    write(os.path.join(p, "extra.toml"), "x = 1\n")
    tp = mm.tree_problems(p) if hasattr(mm, "tree_problems") else []
    assert any("extra.toml" in x for x in tp), tp


def test_env_row_tokens_and_text():
    rows = [
        {"id": "C", "tier": "TRACE", "name": "c_Bad", "help": "x"},
        {"id": "C_A", "tier": "CONFIG", "name": "RECOMP_C_A", "help": "what??="},
        {"id": "C_B", "tier": "CONFIG", "name": "RECOMP_C_B", "help": "tab\there"},
    ]
    out = mm._env_problems(rows, "c")
    assert any("a-z, 0-9" in x for x in out)
    assert any("'??'" in x for x in out)
    assert any("control character" in x for x in out)


def test_check_readme_env_rows_and_test_ids(d, game, capsys):
    root, _tk = game
    md = registry.default_dir(root)
    p = package(md, "counter")
    with open(os.path.join(p, mm.FILE), "a", encoding="utf-8") as f:
        f.write(
            '[[env]]\nid = "COUNTER"\ntier = "CONFIG"\nname = "RECOMP_COUNTER"\nhelp = "1: log"\n'
        )
    _put(root, "counter")
    assert mods_main(root, "check", "counter", "--json") == 1
    doc = last_json(capsys)
    assert any("RECOMP_COUNTER" in x for x in doc["mods"][0]["problems"])
    write(os.path.join(p, "README.md"), "# counter\n\n`RECOMP_COUNTER`: 1 logs.\n")
    assert mods_main(root, "check", "counter", "--json") == 0
    capsys.readouterr()
    # --test with no ids: a player's package's tests run only when named.
    assert mods_main(root, "check", "--test", "--json") != 0
    assert last_json(capsys)["code"] == "test_needs_ids"


def test_fetch_sources_review(d):
    assert fetch.kind_of(os.path.join(d, "nope")) == "path"
    with pytest.raises(Refusal):
        fetch.kind_of("-uhttps://x")
    z = os.path.join(d, "a#b.zip")
    zip_of(package(os.path.join(d, "src"), "counter"), z)
    assert fetch.kind_of(z) == "zip"


def test_add_folder_caps_and_links(d, game, capsys, monkeypatch):
    root, _tk = game
    src = package(os.path.join(d, "pkgs"), "counter")
    os.symlink(os.path.join(src, "README.md"), os.path.join(src, "src", "link.h"))
    assert mods_main(root, "add", src, "--json") != 0
    assert "a link" in json.dumps(last_json(capsys))
    os.remove(os.path.join(src, "src", "link.h"))
    write(os.path.join(src, "src", "big.h"), "x" * (mm.MAX_FILE + 1))
    assert mods_main(root, "add", src, "--json") != 0
    assert "1 MiB" in json.dumps(last_json(capsys))
    os.remove(os.path.join(src, "src", "big.h"))
    # A source holding the mods folder.
    md = os.path.join(src, "inner-mods")
    assert (
        fetch.folder_problems(src, md)
        and "holds the mods folder" in fetch.folder_problems(src, md)[0]
    )
    monkeypatch.setattr(mm, "MAX_FILES", 1)
    assert any("files" in x for x in fetch.folder_problems(src, os.path.join(d, "elsewhere")))


def test_zip_symlink_and_exact_file_cap(d, monkeypatch):
    src = package(os.path.join(d, "src"), "counter")
    z = os.path.join(d, "l.zip")
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(os.path.join(src, mm.FILE), "counter/" + mm.FILE)
        info = zipfile.ZipInfo("counter/src/link.h")
        info.external_attr = (0o120777) << 16
        zf.writestr(info, "../../etc/passwd")
    with pytest.raises(Refusal, match="a link"):
        fetch.unpack_zip(z, os.path.join(d, "out"))
    z2 = os.path.join(d, "n.zip")
    zip_of(src, z2)
    with zipfile.ZipFile(z2) as zf:
        n = len([i for i in zf.infolist() if not i.is_dir()])
    monkeypatch.setattr(mm, "MAX_FILES", n)
    fetch.unpack_zip(z2, os.path.join(d, "ok"))
    monkeypatch.setattr(mm, "MAX_FILES", n - 1)
    with pytest.raises(Refusal, match="files"):
        fetch.unpack_zip(z2, os.path.join(d, "no"))


def test_required_slots_skip_unplaced_and_off_reference(d, game, monkeypatch):
    from xboxrecomp_cli import names as names_mod

    root, _tk = game
    G = manifest.current()

    class P:
        id, origin = "bright", mm.BUILTIN
        doc = {"hooks": {"functions": ["name:gone", "name:here", "0x00011000"]}}

    sv = generate.SlotVAs({"name:here": 0x11010})
    sv.unplaced = ["name:gone"]
    assert generate.required_slots(G, [P], sv) == [
        ("bright", 0x11010, "here"),
        ("bright", 0x11000, "sub_00011000"),
    ]
    # Off the reference release, a name with no slot VA is not guessed.
    G.names = os.path.join(d, "names.toml")
    write(G.names, '[[name]]\nname = "gone"\nkind = "function"\naddr = 0x00011020\n')

    class Sel:
        id, path = "pal", ""

    monkeypatch.setattr(names_mod, "select", lambda _G: Sel)
    got = generate.required_slots(G, [P], {})
    assert ("bright", 0x11020, "gone") not in got


def test_golden_notes_a_missing_record(d):
    from xboxrecomp_cli import golden_run

    exe = os.path.join(d, "game")
    write(exe, "x")
    assert golden_run.mods_record_missing(exe)
    record.write_record(exe, effective.BuildSet())
    assert not golden_run.mods_record_missing(exe)


def test_compile_inputs_and_version_move_with_a_mods_only_change(d, game):
    """2.12: the mods entry of compile_inputs, and a change in a package's
    bytes alone gives another version (no same_version)."""
    from xboxrecomp_cli.package import incr

    root, _tk = game
    md = registry.default_dir(root)
    p = package(md, "counter")
    _put(root, "counter")
    G = manifest.current()
    effective.apply(G)
    one = incr.mods_input(G)
    v1 = plib.options_digest({"CMAKE_BUILD_TYPE": "Release"}, mods=record.options_rows(G.mods))
    write(os.path.join(p, "src", "counter.c"), SRC % {"id": "counter"} + "/* 2 */\n")
    effective.apply(G)
    two = incr.mods_input(G)
    v2 = plib.options_digest({"CMAKE_BUILD_TYPE": "Release"}, mods=record.options_rows(G.mods))
    assert one and two and one["packages"] != two["packages"] and v1 != v2


def test_third_party_token_is_not_stock():
    """2.13: the runtime marks a third-party mod name*; golden reads any
    mods= other than none as a mod at work."""
    from xboxrecomp_cli import golden

    def run(tmp, line):
        log = os.path.join(tmp, line.split("=")[1].strip("*\n") + ".log")
        write(log, line)
        return golden.enhance_nonstock(log)

    tmp = os.path.join(os.environ.get("TMPDIR", "/tmp"), "xbr-token-%d" % os.getpid())
    os.makedirs(tmp, exist_ok=True)
    try:
        assert run(tmp, "[ENHANCE] mods=counter*\n") == "mods=counter*"
        assert run(tmp, "[ENHANCE] mods=none\n") is None
    finally:
        shutil.rmtree(tmp)


def test_check_compile_and_describe(d, game, capsys, monkeypatch):
    root, _tk = game
    if mods_compile().compiler() is None or mods_compile().tool("nm") is None:
        pytest.skip("no compiler or nm")
    md = registry.default_dir(root)
    plain = "const void *counter_mod(void);\nconst void *counter_mod(void) { return 0; }\n"
    package(md, "counter", src=plain + "int leaked_symbol;\n")
    _put(root, "counter")
    assert mods_main(root, "check", "counter", "--compile", "--json") == 1
    probs = last_json(capsys)["mods"][0]["problems"]
    assert any("leaked_symbol" in x for x in probs), probs
    dump = {"mods": [{"id": "counter", "descriptor": True, "settings": []}]}
    monkeypatch.setattr(mods_cli, "describe", lambda exe: dump)
    exe = os.path.join(d, "exe")
    write(exe, "")
    package(md, "counter", src=plain)
    assert mods_main(root, "check", "counter", "--describe", "--exe", exe, "--json") == 0
    capsys.readouterr()
    dump["mods"] = []
    assert mods_main(root, "check", "counter", "--describe", "--exe", exe, "--json") == 1
    assert "registers no mod" in json.dumps(last_json(capsys))


def test_enable_on_a_linux_host_with_two_installs(d, game, capsys, monkeypatch):
    """2.8: a Linux host with the steamos and the linux installs asks
    which; --target picks one."""
    root, _tk = game
    package(registry.default_dir(root), "counter")
    _put(root, "counter")
    monkeypatch.setattr(host, "host_os", lambda system=None: "linux")
    monkeypatch.setattr(cfg, "installed", lambda t, m, app: True)
    monkeypatch.setattr(cfg, "config_path", lambda t, m: os.path.join(d, t, "config.toml"))
    monkeypatch.setattr(cfg, "install_seed", lambda t, m, app: None)
    assert mods_main(root, "enable", "counter", "--json") != 0
    assert last_json(capsys)["code"] == "target"
    assert mods_main(root, "enable", "counter", "--target", "linux", "--json") == 0
    assert "counter = true" in read(os.path.join(d, "linux", "config.toml"))
    assert not os.path.exists(os.path.join(d, "steamos", "config.toml"))


@pytest.mark.skipif(toolkit_with_mods() is None, reason="no toolkit with xboxrecomp_mods()")
@pytest.mark.skipif(shutil.which("ninja") is None, reason="no ninja")
def test_start_check_on_the_builds_own_objects(tmp_path):
    """D10 through the toolkit: the pre-link check builds the third-party
    packages' objects in the game's Ninja tree and refuses one with a
    constructor; a clean one passes."""
    from xboxrecomp_cli import build as build_mod

    tk = toolkit_with_mods()
    d = str(tmp_path)
    root = os.path.join(d, "game")
    mods_dir = os.path.join(d, "my mods")
    ctor = (
        CTOR_SRC + "const void *ctorpkg_mod(void);\nconst void *ctorpkg_mod(void) { return 0; }\n"
    )
    pk = [
        mm.load(package(mods_dir, "counter"), mm.THIRD)[0],
        mm.load(package(mods_dir, "ctorpkg", src=ctor), mm.THIRD)[0],
    ]
    assert all(pk), pk
    out = os.path.join(root, "out", "mods")
    table = os.path.join(out, "xbr_mods.c")
    os.makedirs(out)
    write(table, generate.table_c("fixture", generate.entries(pk)))
    lst = os.path.join(out, "xbr_mods.cmake")
    write(lst, generate.list_cmake("fixture", root, out, pk, table))
    write(os.path.join(root, "main.c"), GAME_MAIN)
    write(
        os.path.join(root, "CMakeLists.txt"),
        "cmake_minimum_required(VERSION 3.20)\nproject(fixture C)\nset(CMAKE_C_STANDARD 11)\n"
        "set(XBOXRECOMP_ENHANCE ON)\n"
        "include(%s/tests/mods_cmake/mod_runtime.cmake)\n"
        "include(%s/cmake/xboxrecomp_mods.cmake)\n"
        "mods_fixture_runtime(modrt)\n"
        "add_executable(game main.c)\ntarget_link_libraries(game PRIVATE modrt)\n"
        "xboxrecomp_mods(game)\n" % (tk, tk),
    )
    b = os.path.join(d, "build")
    env = dict(os.environ)
    if shutil.which("xcrun") is None:
        env.pop("DEVELOPER_DIR", None)
    r = subprocess.run(
        ["cmake", "-G", "Ninja", "-S", root, "-B", b, "-DXBR_MODS_CMAKE=" + lst],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, (
        r.stdout[-3000:]
        + r.stderr[-3000:]
        + repr(
            {
                k: v
                for k, v in env.items()
                if k.startswith(("CC", "CMAKE", "XBOX", "DEVELOPER", "SDK"))
            }
        )
    )

    class BS:
        third = pk

    objs = mods_compile().package_objects(b, pk)
    assert objs["counter"] and objs["ctorpkg"], objs
    with pytest.raises(Refusal, match="ctorpkg") as e:
        build_mod.mods_start_check(host.host_os(), b, None, env, BS)
    assert "counter" not in str(e.value).split("sections):", 1)[1]
    BS.third = pk[:1]
    build_mod.mods_start_check(host.host_os(), b, None, env, BS)


def test_package_objects_on_a_windows_tree(tmp_path):
    """D10: a Windows build.ninja names an in-tree package by C$:/..., in
    another case and with the other separator than the package's path."""
    import ntpath

    c = mods_compile()

    class P:
        id, path = "counter", "D:\\Work\\Game\\.git\\xbr\\mods\\counter"

    (tmp_path / "build.ninja").write_text(
        "build CMakeFiles/game.dir/a.c.obj: C_COMPILER__game_unscanned_Release "
        "D$:/work/game/.git/xbr/mods/counter/src/counter.c || cmake_object_order\n"
        "build CMakeFiles/game.dir/main.c.obj: C_COMPILER__game_unscanned_Release "
        "D$:/work/game/main.c\n"
    )
    got = c.package_objects(str(tmp_path), [P], pathmod=ntpath)
    assert got == {"counter": ["CMakeFiles/game.dir/a.c.obj"]}


def test_start_check_refuses_a_package_with_no_objects(tmp_path, d, game):
    from xboxrecomp_cli import build as build_mod

    root, _tk = game
    package(registry.default_dir(root), "counter")
    _put(root, "counter")
    bs = effective.apply(manifest.current())
    (tmp_path / "build.ninja").write_text(
        "build a.o: C_COMPILER__game_unscanned_Release /elsewhere/a.c\n"
    )
    with pytest.raises(Refusal, match="no objects of counter"):
        build_mod.mods_start_check("macos", str(tmp_path), None, {}, bs)
    # Not compiled in at all (the developer override): nothing to read.
    build_mod.mods_start_check("macos", str(tmp_path), None, {}, bs, compiled=False)


def test_target_objdump_prefers_the_toolchains_own(tmp_path, monkeypatch):
    c = mods_compile()
    b = tmp_path / "bin"
    b.mkdir()
    tool = b / ("llvm-objdump" + host.exe_suffix())
    tool.write_text("")
    assert c.target_objdump("windows", [str(b)]) == str(tool)


def test_hooks_stage_with_every_slot_refused_writes_no_file(d, game, monkeypatch):
    """D4: the only package with slots is left out and the game has none:
    no slot file in the game's tracked config/, and a stale merged one goes."""
    from xboxrecomp_cli import pipeline, toolkit

    root, _tk = game
    G = manifest.current()
    vas = _listing_with_inner(G)
    package(
        registry.default_dir(root), "inner", hooks_='[hooks]\nfunctions = ["%s"]\n' % vas["inner"]
    )
    _put(root, "inner")
    effective.apply(G)
    merged = os.path.join(G.out, "hooks", "hook_functions.json")
    write(merged, "{}")
    monkeypatch.setattr(toolkit, "require_pin", lambda: None)
    monkeypatch.setattr(pipeline, "analyze_stages", lambda: [])
    pipeline.stage_hooks()
    assert not os.path.exists(merged)
    assert not os.path.exists(os.path.join(root, "config", "hook_functions.json"))
    assert git(root, "status", "--porcelain") == ""


def test_review_nits(d, game, capsys):
    with pytest.raises(Refusal):
        fetch.kind_of("https://example.invalid/x.git#-uopt")
    assert any(
        "under 100" in x
        for x in problems_of(package(d, "b1", origin="builtin", extra="order = 100"), mm.BUILTIN)
    )
    assert not problems_of(package(d, "b2", origin="builtin", extra="order = 10"), mm.BUILTIN)
    assert not problems_of(package(d, "b3", origin="builtin"), mm.BUILTIN)
    # README: the row's name as a word, not inside a longer one.
    root, _tk = game
    p = package(registry.default_dir(root), "counter")
    with open(os.path.join(p, mm.FILE), "a", encoding="utf-8") as f:
        f.write('[[env]]\nid = "COUNTER"\ntier = "CONFIG"\nname = "RECOMP_COUNTER"\nhelp = "x"\n')
    _put(root, "counter")
    write(os.path.join(p, "README.md"), "# counter\n\nRECOMP_COUNTER_LOG only.\n")
    assert mods_main(root, "check", "counter", "--json") == 1
    capsys.readouterr()
    write(os.path.join(p, "README.md"), "# counter\n\n`RECOMP_COUNTER` turns it on.\n")
    assert mods_main(root, "check", "counter", "--json") == 0
