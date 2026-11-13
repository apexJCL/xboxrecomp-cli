"""game.toml: the schema, its defaults and errors, and BLiNX 2's manifest
(testdata/game) giving exactly the constants its single-file CLI carried
(blinx2-recomp 70bf5c8: blinx2.py and scripts/package_lib.py).

  uv run pytest tests/test_manifest.py
"""

import os

import pytest

from xboxrecomp_cli import build, manifest, pipeline
from xboxrecomp_cli import doctor as doctor_mod
from xboxrecomp_cli import package as pkg
from xboxrecomp_cli.package import lib as pl

HERE = os.path.dirname(os.path.abspath(__file__))
GAME = os.path.join(HERE, "testdata", "game")
SHA = "0123456789abcdef0123456789abcdef01234567"

MINIMAL = """schema = 1
[game]
name = "Some Game"
slug = "some-game"
[xbe]
title_id = 0x12345678
[cli]
commit = "%s"
[toolkit]
url = "https://example.invalid/tk.git"
branch = "main"
commit = "%s"
[pipeline]
game_name = "some"
gen = "src/gen"
[build]
exe = "some_recomp"
""" % (SHA, SHA)


def parse(text):
    return manifest.parse_text(text)


def test_minimal_defaults():
    m = parse(MINIMAL)
    assert m["xbe"]["path"] == "game_files/default.xbe"
    assert m["xbe"]["sha256"] == []
    assert m["pipeline"]["out"] == "analysis" and m["pipeline"]["split"] == 250
    assert m["pipeline"]["disasm"] == {"text_only": False, "extra_sections": []}
    assert m["build"]["targets"] == ["windows"]
    assert m["toolchain"] == {"llvm_mingw": "", "nsis": "3.13", "sdl3": ""}
    assert m["build"]["stock_cmake"] == ["-DXBOXRECOMP_ENHANCE=ON", "-DXBOXRECOMP_APU_DSP=ON"]
    assert m["data"]["dir_env"] == "SOME_GAME_DATA_DIR"
    assert m["data"]["steamos"] == "~/Games/some-game"
    assert m["golden"] == {"json": "", "frames": "", "audio": "", "enhance_stock": {}}
    assert m["bench"]["gc"] == {"refs": [], "refs_exclude": [], "keep": 3, "days": 7}
    assert m["bench"]["main_branch"] == "main" and m["bench"]["toolkit_tests"] is True
    assert "package" not in m  # optional: package says so when asked


def test_package_defaults():
    m = parse(MINIMAL + '[package]\napp = "SomeGame"\n')
    p = m["package"]
    assert p["product"] == "some-game-recomp" and p["targets"] == ["windows", "steamos"]
    assert m["data"]["windows"] == "%LOCALAPPDATA%\\SomeGame"
    assert m["data"]["dir_env"] == "SOMEGAME_DATA_DIR"


@pytest.mark.parametrize(
    "edit, key",
    [
        (lambda t: t.replace('name = "Some Game"\n', ""), "game.name: required"),
        (lambda t: t + "[bogus]\nx = 1\n", "bogus: unknown table"),
        (lambda t: t.replace("[build]\n", '[build]\nexe_name = "x"\n'), "build.exe_name: unknown"),
        (lambda t: t.replace("schema = 1", "schema = 2"), "schema: this CLI reads schema 1"),
        (lambda t: t.replace('slug = "some-game"', 'slug = "Some Game"'), "game.slug:"),
        (lambda t: t.replace("title_id = 0x12345678", 'title_id = "x"'), "xbe.title_id: must be"),
        (lambda t: t.replace(SHA, "abc", 1), "cli.commit: a full 40-character"),
        (lambda t: t.replace('gen = "src/gen"', 'gen = "/abs/gen"'), "pipeline.gen: a path"),
        (lambda t: t.replace('gen = "src/gen"', 'gen = "../gen"'), "pipeline.gen: must stay"),
        (
            lambda t: t.replace("[build]\n", '[build]\ntargets = ["steamos"]\n'),
            "build.targets: 'steamos'",
        ),
        (
            lambda t: t + '[package]\napp = "A"\ntargets = ["linux"]\n',
            "package.targets: linux needs build.targets",
        ),
        (
            lambda t: t + '[package]\napp = "A"\ntargets = ["macos"]\n',
            "package.targets: macos needs build.targets",
        ),
        (
            lambda t: t + '[package]\napp = "Some_Recomp"\n',
            "package.app: 'Some_Recomp' names the same file as build.exe",
        ),
        (lambda t: t + '[xbe.extra]\nx = "y"\n', "xbe.extra: unknown table"),
        (
            lambda t: t + '[golden]\nenhance_stock = { "render.scale" = "1" }\n',
            "golden.enhance_stock: 'render.scale' is a toolkit key",
        ),
        (
            lambda t: t + '[golden]\nenhance_stock = { "menu.enabled" = "off" }\n',
            "golden.enhance_stock: 'menu.enabled' is a toolkit key",
        ),
        (
            lambda t: t + '[golden]\nenhance_stock = { "fx.glow" = 1 }\n',
            "golden.enhance_stock: must be a table of strings",
        ),
        (lambda t: t + '[bench.gc]\nkeep = "3"\n', "bench.gc.keep: must be a integer"),
        (lambda t: t + '[bench.gc]\nrefs = ["/abs"]\n', "bench.gc.refs: '/abs' must be relative"),
        (lambda t: t + "[bench.gc]\nother = 1\n", "bench.gc.other: unknown key"),
    ],
)
def test_errors_name_the_key(edit, key):
    with pytest.raises(manifest.ManifestError, match=key.replace("(", r"\(")):
        parse(edit(MINIMAL))


def test_system_languages(monkeypatch, tmp_path):
    """[system] languages: dashboard codes, each once; build passes them
    to the toolkit and a cache with another list reconfigures."""
    import types

    assert parse(MINIMAL)["system"] == {"languages": []}
    m = parse(MINIMAL + '[system]\nlanguages = ["en", "ja", "fr", "es"]\n')
    assert m["system"]["languages"] == ["en", "ja", "fr", "es"]
    for bad, why in (
        ('["en", "EN"]', "'EN' is not one of"),
        ('["en", "us"]', "'us' is not one of"),
        ('["en", "en"]', "listed twice"),
        ('"en"', "system.languages: must be a"),
    ):
        with pytest.raises(manifest.ManifestError, match=why):
            parse(MINIMAL + "[system]\nlanguages = %s\n" % bad)
    monkeypatch.setattr(build.host, "g", lambda: types.SimpleNamespace(m=m))
    assert build.game_args() == ["-DXBOXRECOMP_LANGUAGES=en,ja,fr,es"]
    (tmp_path / "CMakeCache.txt").write_text("XBOXRECOMP_LANGUAGES:STRING=en,ja\n")
    assert build.pool_moved(str(tmp_path), build.game_args())
    (tmp_path / "CMakeCache.txt").write_text("XBOXRECOMP_LANGUAGES:STRING=en,ja,fr,es\n")
    assert not build.pool_moved(str(tmp_path), build.game_args())
    m["system"]["languages"] = []
    assert build.game_args() == []
    # A list dropped from game.toml: CMake keeps the cached one unless the
    # empty value replaces it.
    assert build.game_args(str(tmp_path)) == ["-DXBOXRECOMP_LANGUAGES="]
    assert build.pool_moved(str(tmp_path), build.game_args(str(tmp_path)))
    (tmp_path / "CMakeCache.txt").write_text("XBOXRECOMP_LANGUAGES:STRING=\n")
    assert build.game_args(str(tmp_path)) == []


def test_system_languages_need_the_toolkit(monkeypatch, tmp_path):
    """A toolkit without the language setting would only warn of the unused
    -D, so build refuses [system] languages with it."""
    import types

    m = parse(MINIMAL + '[system]\nlanguages = ["en", "fr"]\n')
    monkeypatch.setattr(build.host, "g", lambda: types.SimpleNamespace(m=m))
    with pytest.raises(build.CliError, match="needs a toolkit with the language setting"):
        build.check_game_args(str(tmp_path))
    (tmp_path / "src" / "kernel").mkdir(parents=True)
    (tmp_path / "src" / "kernel" / "kernel_language.c").write_text("")
    build.check_game_args(str(tmp_path))
    m["system"]["languages"] = []
    build.check_game_args(str(tmp_path / "old"))


def test_enhance_hud_table():
    """Optional; defaults; the font needs its rows; validation names keys."""
    m = parse(MINIMAL)
    assert "enhance" not in m
    hud = '[enhance.hud]\narchives = ["media"]\ntextures = ["dds/ui_*"]\n'
    m = parse(MINIMAL + hud)
    assert m["enhance"]["hud"] == {
        "archives": ["media"],
        "textures": ["dds/ui_*"],
        "exclude": [],
        "source": "ipk",
        "hook": "",
        "pow2": False,
        "scale": 4,
        "max_texels": 0,
        "font_atlas": "",
        "font_rows": [],
        "font_margin": [],
        "font_gap": None,
        "font_stretch": 0,
        "font_full_height": "",
        "font": "",
        "languages": {},
        "text": [],
    }
    m = parse(
        MINIMAL
        + hud
        + 'text = ["sm_*"]\n[enhance.hud.languages]\nus = ["lng_us"]\njp = ["lng_jp"]\n'
    )
    assert m["enhance"]["hud"]["languages"] == {"us": ["lng_us"], "jp": ["lng_jp"]}
    assert list(m["enhance"]["hud"]["languages"]) == ["us", "jp"]
    assert m["enhance"]["hud"]["text"] == ["sm_*"]
    m = parse(
        MINIMAL
        + hud
        + 'font_atlas = "dds/f.dds"\nfont_rows = ["AB", "c\\uFFFD"]\nfont = "PT Sans Narrow Bold"\n'
    )
    assert m["enhance"]["hud"]["font_rows"] == ["AB", "c\ufffd"]
    assert m["enhance"]["hud"]["font"] == "PT Sans Narrow Bold"
    assert parse(MINIMAL + hud + "font_margin = [1, 0, 1, 2]\n")["enhance"]["hud"][
        "font_margin"
    ] == [1, 0, 1, 2]
    assert parse(MINIMAL + hud + "font_gap = 0.5\n")["enhance"]["hud"]["font_gap"] == 0.5
    for extra, key in (
        ("scale = 5\n", "enhance.hud.scale: 2, 3 or 4"),
        ("max_texels = -1\n", "enhance.hud.max_texels"),
        ('font_atlas = "dds/f.dds"\n', "enhance.hud.font_rows: required with font_atlas"),
        ('font_atlas = "dds/f.dds"\nfont_rows = ["AB", " "]\n', "font_rows: row 1 names no glyph"),
        ("font_grid = 16\n", "enhance.hud.font_grid: unknown key"),
        ("font_margin = [1, 1]\n", "enhance.hud.font_margin: four texel counts"),
        ("font_margin = [1, -1, 1, 1]\n", "enhance.hud.font_margin: four texel counts"),
        ("font_gap = -1\n", "enhance.hud.font_gap: stock texels, 0 or more"),
        ("font_stretch = 100\n", "enhance.hud.font_stretch: a percent, 0 to 99"),
        ("font_stretch = -1\n", "enhance.hud.font_stretch: a percent, 0 to 99"),
        ('font_margin = ["1", 1, 1, 1]\n', "enhance.hud.font_margin: must be a list of integers"),
        ("languages = { us = [] }\n", "enhance.hud.languages.us: names no archive"),
        ('languages = { us = ["a"], uk = ["a"] }\n', "languages.uk: a is us's already"),
        ('languages = { us = "a" }\n', "enhance.hud.languages: must be a table of string lists"),
        ('source = "crf"\n', "enhance.hud.source: one of ipk, hook"),
        ('source = "hook"\n', 'enhance.hud.hook: required with source = "hook"'),
        ('hook = "scripts/x.py"\n', 'enhance.hud.hook: only with source = "hook"'),
        ('source = "hook"\nhook = "../x.py"\n', "enhance.hud.hook: '../x.py' must not hold .."),
        ('source = "hook"\nhook = "/abs/x.py"\n', "enhance.hud.hook: '/abs/x.py' must be relative"),
        ('source = "hook"\nhook = "C:/x.py"\n', "enhance.hud.hook: 'C:/x.py' must be relative"),
        ('source = "hook"\nhook = "s\\\\x.py"\n', "enhance.hud.hook: .* must use / separators"),
        ('languages = { us = ["../lng"] }\n', "enhance.hud.archives: '../lng' must not hold .."),
        ('source = "hook"\nhook = "./x.py"\n', "enhance.hud.hook: './x.py' must not hold \\."),
        ('source = "hook"\nhook = "s//x.py"\n', "enhance.hud.hook: 's//x.py' must not hold"),
        ('languages = { us = ["lng/"] }\n', "enhance.hud.archives: 'lng/' must not hold"),
        ('pow2 = "yes"\n', "enhance.hud.pow2: must be a boolean"),
        ('exclude = "a"\n', "enhance.hud.exclude: must be a list of strings"),
    ):
        with pytest.raises(manifest.ManifestError, match=key):
            parse(MINIMAL + hud + extra)


def test_toolkit_enhance_keys_match_golden():
    """The manifest refuses a game's enhance_stock entry for a toolkit key
    because the golden check holds those itself: the two lists must agree,
    or a new toolkit key (render.aniso) slips through as a game key."""
    from xboxrecomp_cli import golden

    assert set(manifest.TOOLKIT_ENHANCE_KEYS) == {k for k, _, _ in golden.ENHANCE_STOCK}


def test_game_tables():
    """enhance_stock is one key holding a table; bench.gc's refs may leave
    the game root (the workspace's notes beside it), unlike other paths."""
    m = parse(
        MINIMAL
        + '[golden]\nenhance_stock = { "fps.mode" = "lock30", "fx.glow" = "on" }\n'
        + '[bench.gc]\nrefs = ["analysis", "../notes"]\nrefs_exclude = ["../notes/x/*"]\ndays = 3\n'
    )
    assert m["golden"]["enhance_stock"] == {"fps.mode": "lock30", "fx.glow": "on"}
    assert m["bench"]["gc"] == {
        "refs": ["analysis", "../notes"],
        "refs_exclude": ["../notes/x/*"],
        "keep": 3,
        "days": 3,
    }


def test_path_with_a_space(d):
    root = os.path.join(d, "my games", "some game")
    os.makedirs(root)
    with open(os.path.join(root, "game.toml"), "w", encoding="utf-8") as f:
        f.write(MINIMAL.replace('gen = "src/gen"', 'gen = "src/gen files"'))
    g = manifest.load(root)
    assert g.gen == os.path.join(root, "src", "gen files")
    assert g.rel(g.gen) == "src/gen files"


def disasm_flags(game):
    """The section flags of the disasm stage `game` runs: what text_only and
    extra_sections turn into, between the output dir and the seeds (or -v)."""
    saved = manifest.current()
    try:
        manifest.use(game)
        (cmd,) = [c for c in pipeline.disasm_cmds() if c[1] == "disasm"]
    finally:
        manifest.use(saved)
    args = cmd[2]
    end = args.index("--seed-functions") if "--seed-functions" in args else args.index("-v")
    return args[args.index("-o") + 2 : end]


def test_a_manifest_without_text_only_sweeps_every_section(d):
    """Without the key, disasm sweeps every code section: a .text-only sweep
    turns every call inside the XDK library sections into a stub (Spartan)."""
    g = manifest.Game(d, parse(MINIMAL))
    assert disasm_flags(g) == []


def test_shipped_games_disasm_flags_unchanged():
    """BLiNX 2 (text_only plus its code sections) and Burnout 3 (false, set
    explicitly) run the same disasm as when text_only defaulted to true."""
    assert disasm_flags(manifest.load(GAME)) == [
        "--text-only",
        "--extra-sections",
        "D3D,D3DX,XGRPH,DSOUND,PSFD_I,PSFD_B,PSFD_P,PSFD00,SRCADV,SRCED,SRCAC,XPP",
    ]
    assert disasm_flags(manifest.load(os.path.join(HERE, "testdata", "game2"))) == []


def test_no_manifest(d):
    with pytest.raises(manifest.ManifestError, match="game.toml"):
        manifest.load(d)


def test_blinx2_constants():
    """The values blinx2.py and package_lib.py held at 70bf5c8."""
    g = manifest.use(manifest.load(GAME))
    m = g.m
    assert m["pipeline"]["game_name"] == "cat"  # GAME_NAME
    assert (
        ",".join(m["pipeline"]["disasm"]["extra_sections"])
        == "D3D,D3DX,XGRPH,DSOUND,PSFD_I,PSFD_B,PSFD_P,PSFD00,SRCADV,SRCED,SRCAC,XPP"
    )  # DISASM_EXTRA_SECTIONS
    assert build.stock_cmake_args() == (
        "-DCMAKE_BUILD_TYPE=Release",
        "-DXBOXRECOMP_ENHANCE=ON",
        "-UCAT_GEN_OPT",
    )  # STOCK_CMAKE_ARGS
    assert {t: pkg.data_paths(t) for t in ("windows", "steamos", "macos")} == {
        "windows": "  %LOCALAPPDATA%\\BLiNX2\\   (hdd, config, logs)",
        "steamos": "  ~/Games/BLiNX2/   (hdd, config, logs; the program is in versions/)",
        "macos": "  ~/Library/Application Support/BLiNX2/   (hdd, config, logs)",
    }  # DATA_PATHS
    assert doctor_mod.brew_formulae() == ["sdl3", "openssl", "libepoxy"]  # brew_missing
    pkg.plib()
    assert pl.TITLE_ID == 0x4D530065
    assert pl.PRODUCT == "blinx2-recomp" and pl.PRODUCT_NAME == "BLiNX 2"
    assert pl.GAME_FILES_EXCLUDE == (
        "default_analysis.json",
        "UDATA",
        "TDATA",
        ".DS_Store",
        ".xbr-dump.json",
    )
    assert m["data"]["dir_env"] == "BLINX2_DATA_DIR"
    assert m["build"]["exe"] == "cat_recomp" and g.exe_name == "cat_recomp"
    assert pipeline.split_size() == "250" or os.environ.get("SPLIT")
    assert g.analysis_json == os.path.join(GAME, "game_files", "default_analysis.json")
    assert g.regen_marker == os.path.join(GAME, "src", "recomp", ".gen-regenerating")
    assert g.gen_key == os.path.join(GAME, "src", "recomp", "gen.key.json")


@pytest.mark.parametrize(
    "url",
    [
        "git@github.example:Owner/Repo.git",
        "ssh://git@github.example/owner/repo",
        "https://github.example/owner/repo.git/",
        "https://github.example/owner/repo",
    ],
)
def test_repo_id_normalises(url):
    assert manifest.repo_id(url) == "owner/repo"


def test_public_table():
    pub = '\n[public]\nurl = "git@github.example:o/r.git"\nauthor = "A B <a@example.invalid>"\n'
    m = manifest.parse_text(MINIMAL + pub)
    p = m["public"]
    assert (p["remote"], p["branch"], p["mode"], p["exclude"]) == ("public", "main", "export", [])
    for bad, why in (
        (pub.replace("git@github.example:o/r.git", "https://github.example/o/r"), "ssh form"),
        (pub + 'mode = "mirror"\n', "public.mode"),
        (pub.replace("A B <a@example.invalid>", "nobody"), "public.author"),
        (pub + 'branch = "../x"\n', "public.branch"),
    ):
        with pytest.raises(manifest.ManifestError, match=why):
            manifest.parse_text(MINIMAL + bad)


def test_layout_table():
    m = manifest.parse_text(MINIMAL + '\n[layout]\nmain = "src/host/main.c"\nextra = ["tools"]\n')
    assert m["layout"] == {"main": "src/host/main.c", "extra": ["tools"]}
