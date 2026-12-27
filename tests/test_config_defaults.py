"""The toolkit's option defaults the CLI holds (config_defaults): the
config.default.toml `new` writes, and doctor's line on where a game's own
file differs. The real toolkit is read when a checkout is beside this one,
so a default that moves there shows up here.

  uv run pytest tests/test_config_defaults.py
"""

import os
import re
import tomllib

import pytest

from xboxrecomp_cli import config_defaults

HERE = os.path.dirname(os.path.abspath(__file__))
# As test_scaffold finds it: $XBOXRECOMP_DIR, else a checkout beside this one.
TOOLKIT = next(
    (
        p
        for p in (
            os.environ.get("XBOXRECOMP_DIR", ""),
            os.path.join(HERE, "..", "..", "xboxrecomp"),
        )
        if p and os.path.isfile(os.path.join(p, "src", "enhance", "enhance.c"))
    ),
    "",
)

# What the toolkit's enhancements layer defaults to (enhance.c, mod.c for
# menu.enabled, recomp_env.h).
WANT = {
    "render.scale": 1,
    "render.aniso": 0,
    "render.snap_2d": False,
    "render.ao": False,
    "render.ao_strength": 1.5,
    "render.ao_radius": 20.0,
    "render.ao_suited": True,
    "display.aspect": "4:3",
    "display.movie": "black",
    "display.overscan": 0,
    "display.hud_aspect": "display",
    "display.hud_margin": 0,
    "present.filter": "nearest",
    "present.fullscreen": False,
    "present.pacing": "sleep",
    "present.vsync": "stock",
    "present.surface": "auto",
    "present.shader_lines": "auto",
    "storage.ram_cache": True,
    "system.language": "en",
    "det.pipe": False,
    "audio.volume": 100,
    "overlay.ui_scale": 1.0,
    "menu.enabled": False,
}

# Keys the template names only in a comment, as the [textures] table: their
# stock is unset or "none" (the build's own librashader; no shader, no
# profile), so the line shows the key without setting it. present.shader and
# present.profile are read outside enhance.c (shader_profile_req.c),
# present.shader_lib inside it.
COMMENTED = {"present.shader", "present.profile", "present.shader_lib"}


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def test_the_template_carries_the_toolkit_defaults():
    assert config_defaults.toolkit_defaults() == WANT
    # The ports' own: the template ships the menu on, as every game does.
    assert config_defaults.template_defaults() == {**WANT, "menu.enabled": True}
    text = config_defaults.template_text("Some Game")
    assert text.startswith("# Some Game options: every key at its default.")
    # Every placeholder filled; a binding's hold ("@400") is no placeholder.
    assert not re.search(r"@[A-Z_]+@", text)
    # No [textures] table: package --hud-pack refuses a file that has one.
    assert "textures" not in tomllib.loads(text)
    for key in COMMENTED:
        table, name = key.split(".")
        section = text.split("[%s]" % table, 1)[1].split("\n[", 1)[0]
        assert re.search(r"^# %s = " % name, section, re.M), key
    # Every value line has its comment at the same column, as the games'.
    for line in text.splitlines():
        if re.match(r"^[a-z_0-9]+ = ", line):
            assert line.index("#") == 26, line
        elif re.match(r"^# [a-z_0-9]+ = ", line):
            assert line.index("#", 1) == 26, line
        elif line.startswith(" ") and line.strip():
            assert line.index("#") == 26, line


def test_drift_names_only_keys_set_to_another_value(tmp_path):
    p = str(tmp_path / "config.default.toml")
    write(p, config_defaults.template_text("G"))
    assert config_defaults.drift(p) == []
    assert config_defaults.doctor_line(p) == "config.default.toml: the toolkit's defaults"
    # Another value, a key left out, a game's own key, an [input] key.
    write(
        p,
        '[render]\nscale = 1\n[present]\npacing = "spin"\nfullscreen = 0\n'
        '[fps]\nmode = "lock30"\n[input]\nkeyboard = true\n',
    )
    assert config_defaults.drift(p) == [
        ("present.fullscreen", 0, False),
        ("present.pacing", "spin", "sleep"),
    ]
    assert config_defaults.doctor_line(p) == (
        "config.default.toml: differs from the toolkit's defaults: "
        'present.fullscreen = 0 (toolkit false), present.pacing = "spin" (toolkit "sleep")'
    )
    # A float key takes an int: the toolkit reads ao_radius = 20 as 20.0. An
    # int key does not take a float (enhance_cfg_int refuses 1.0 and falls
    # back), and a bool is no number.
    write(p, "[render]\nao_radius = 20\nao_strength = 1\nscale = 1.0\n")
    assert config_defaults.drift(p) == [
        ("render.scale", 1.0, 1),
        ("render.ao_strength", 1, 1.5),
    ]
    write(p, "[render]\nscale = true\nao_radius = true\n")
    assert config_defaults.drift(p) == [
        ("render.scale", True, 1),
        ("render.ao_radius", True, 20.0),
    ]
    # The menu on, as every game ships it, is no drift; off is, against the
    # ports' value rather than the toolkit's.
    write(p, "[menu]\nenabled = true\n")
    assert config_defaults.drift(p) == []
    write(p, "[menu]\nenabled = false\n")
    assert config_defaults.doctor_line(p) == (
        "config.default.toml: differs from the toolkit's defaults: "
        "menu.enabled = false (new games true)"
    )


def test_doctor_line_without_a_file_or_with_a_bad_one(tmp_path):
    assert config_defaults.doctor_line(str(tmp_path / "none.toml")) == ""
    p = str(tmp_path / "config.default.toml")
    write(p, "[present\n")
    assert config_defaults.doctor_line(p).startswith("config.default.toml: unreadable (")


def test_missing_names_the_template_rows_a_file_leaves_out(tmp_path):
    p = str(tmp_path / "config.default.toml")
    tmpl = config_defaults.template_text("G")
    write(p, tmpl)
    assert config_defaults.missing(p) == []
    assert config_defaults.missing_line(p) == ""
    # The template's commented rows count as rows: [present] shader and the
    # whole [textures] table are listed but not set.
    listed = config_defaults.listed_keys(tmpl)
    for k in ("present.shader", "present.profile", "textures.pack", "textures.text"):
        assert k in listed
    assert "render.scale" in listed and "system.language" in listed
    # A row set, or commented under its own header, is there; the menu rows
    # are menu_warnings' and never named here.
    write(
        p,
        tmpl.replace("ao_suited = true", "#ao_suited = true")
        .replace("\nvolume = 100", "\n")
        .replace('# shader = "none"', "")
        .replace("# [textures]", "")
        .replace("enabled = true", "")
        .replace("menu.open =", "menu.oops ="),
    )
    # Its header gone, the [textures] rows sit under [system] in a comment.
    assert config_defaults.missing(p) == [
        "present.shader",
        "audio.volume",
        "textures.pack",
        "textures.font",
        "textures.text",
    ]
    line = config_defaults.missing_line(p)
    assert line.startswith(
        "config.default.toml lacks the template's rows present.shader, audio.volume,"
    )
    assert line.endswith("templates/new-game/packaging/config.default.toml")
    # A comment's indented continuation is no row, nor is a key outside any
    # table; a quoted key is one.
    write(p, 'stray = 1\n[render]\n                # aniso = 0\n"scale" = 1\n')
    assert "render.aniso" in config_defaults.missing(p)
    assert "render.scale" not in config_defaults.missing(p)
    # No file, or an unreadable one: doctor_line says so, missing_line is quiet.
    assert config_defaults.missing_line(str(tmp_path / "none.toml")) == ""
    write(p, "[present\n")
    assert config_defaults.missing_line(p) == ""


@pytest.mark.skipif(
    not TOOLKIT,
    reason="no toolkit checkout beside the CLI",
)
def test_the_defaults_match_the_toolkit_beside():
    """Each key's default in the toolkit's enhance.c, as the code passes it."""
    enhance = os.path.join(TOOLKIT, "src", "enhance")
    with open(os.path.join(enhance, "enhance.c"), encoding="utf-8") as f:
        src = f.read()
    lists = {
        m.group(1): re.findall(r'"(\w+)"', m.group(2))
        for m in re.finditer(r"static const char \*const (s_\w+)\[\] = \{([^}]*)\}", src)
    }
    # render.ao_strength and ao_radius default to nv2a_ao_cfg_default's
    # fields (c.strength): read them where it sets them.
    with open(os.path.join(TOOLKIT, "src", "kernel", "nv2a_scene_ao.c"), encoding="utf-8") as f:
        ao = dict(re.findall(r"c->(\w+) = ([0-9.]+)f?;", f.read()))
    seen = {}
    for kind, key, arg in re.findall(
        r'enhance_cfg_(int|bool|choice|string|float)\("([a-z_]+\.[a-z_0-9]+)",\s*([^)]*)\)', src
    ):
        if kind == "choice":
            table, dflt = [x.strip() for x in arg.split(",")]
            words = lists[table]
            if dflt.isdigit():
                seen[key] = words[int(dflt)]
            else:
                # An enum default (XBOX_PACING_SLEEP) names its word last, as
                # the lists' "Indexes match ..." comments pair them.
                word = dflt.rsplit("_", 1)[-1].lower()
                if word not in words:
                    pytest.fail("%s: enum %s has no word in %s %s" % (key, dflt, table, words))
                seen[key] = word
        elif kind == "bool":
            seen[key] = arg.strip() != "0"
        elif kind == "int":
            seen[key] = int(arg)
        elif kind == "float":
            arg = arg.strip()
            field = re.fullmatch(r"c\.(\w+)", arg)
            if field:
                if field.group(1) not in ao:
                    pytest.fail("%s: %s is not set in nv2a_ao_cfg_default" % (key, arg))
                arg = ao[field.group(1)]
            seen[key] = float(arg.rstrip("f"))
        else:
            seen[key] = arg.strip().strip('"')
    # menu.enabled is read by the mods layer (mod.c), not enhance.c.
    with open(os.path.join(enhance, "mod.c"), encoding="utf-8") as f:
        menu = re.findall(r'enhance_cfg_bool\("menu\.enabled",\s*([^)]*)\)', f.read())
    assert menu, "menu.enabled: not read by this toolkit's mod.c"
    seen["menu.enabled"] = menu[0].strip() != "0"
    # Every key any enhance source names, for the commented lines' keys.
    named = set()
    for name in os.listdir(enhance):
        if name.endswith(".c"):
            with open(os.path.join(enhance, name), encoding="utf-8") as f:
                named.update(re.findall(r'enhance_cfg_\w+\("([a-z_]+\.[a-z_0-9]+)"', f.read()))
    assert COMMENTED <= named, sorted(COMMENTED - named)
    # textures.* stay commented out in the template (--hud-pack adds them).
    keys = {k for k in seen if not k.startswith("textures.")}
    assert keys - COMMENTED == set(WANT), sorted((keys - COMMENTED) ^ set(WANT))
    for key, want in WANT.items():
        assert key in seen, f"{key}: not read by this toolkit"
        assert seen[key] == want and type(seen[key]) is type(want), key


# The one menu setup every game ships: the toolkit's sources for
# menu.open, F3 for the strip.
MENU_OPEN = ["F10", "guide+a", "paddle1", "back+left_thumb@400"]


def fake_toolkit(root, menu_open, stats="NULL"):
    """A toolkit tree whose enhance_actions.c registers menu.open with
    menu_open and overlay.stats with stats (a list's name, or NULL)."""
    lists = "static const char *const menu_open[] = { %s, NULL };\n" % ", ".join(
        '"%s"' % b for b in menu_open
    )
    if stats != "NULL":
        lists += 'static const char *const stats_keys[] = { "F3", NULL };\n'
    write(
        os.path.join(root, "src", "enhance", "enhance_actions.c"),
        "void enhance_actions_init(void)\n{\n"
        + lists
        + '    s_menu_act = enhance_action_register("menu.open", "Open the menu", menu_open);\n'
        + '    s_stats_act = enhance_action_register("overlay.stats", "Stats strip", %s);\n' % stats
        + "}\n",
    )
    return str(root)


def test_the_template_carries_the_menu_setup():
    assert config_defaults.template_actions() == {
        "menu.open": MENU_OPEN,
        "overlay.stats": ["F3"],
    }
    # Host actions are not options: no drift line names them.
    assert not any(k.startswith("input.") for k in config_defaults.template_defaults())


def test_menu_warnings(tmp_path):
    p = str(tmp_path / "config.default.toml")
    new_tk = fake_toolkit(tmp_path / "new", MENU_OPEN, "stats_keys")
    old_tk = fake_toolkit(tmp_path / "old", MENU_OPEN[:3])
    tmpl = config_defaults.template_text("G")
    write(p, tmpl)
    assert config_defaults.menu_warnings(p) == []
    assert config_defaults.menu_warnings(p, old_tk) == []
    # The same words at another column (BLiNX 2 aligns at 28): no warning.
    write(p, tmpl.replace("\n" + " " * 26 + "#", "\n" + " " * 28 + "#"))
    assert config_defaults.menu_warnings(p) == []

    # SSX 3 before: no [menu], no [input.actions].
    write(p, "[render]\nscale = 1\n")
    w = config_defaults.menu_warnings(p, old_tk)
    assert w[0] == (
        "config.default.toml has no menu.enabled, so the toolkit's false holds: "
        "unlike every other game (the template's menu.enabled = true)"
    )
    assert w[1:] == [
        "config.default.toml has no menu.open under [input.actions], and the "
        "toolkit's defaults lack back+left_thumb@400: copy the template's line",
        "config.default.toml has no overlay.stats under [input.actions], and the "
        "toolkit's defaults lack F3: copy the template's line",
    ]
    # A toolkit whose defaults are the setup covers the lines left out.
    assert len(config_defaults.menu_warnings(p, new_tk)) == 1
    # No toolkit to read: it may lack them.
    assert "defaults may lack" in config_defaults.menu_warnings(p)[1]

    # Auto Modellista before: the menu on, and no Back+L3 line. A line with
    # no comment has another text than the template's, which is a warning
    # of its own.
    write(p, '[menu]\nenabled = true\n[input.actions]\nmenu.open = ["F10", "guide+a"]\n')
    w = config_defaults.menu_warnings(p, new_tk)
    assert [x for x in w if "comment" in x] == [
        "config.default.toml: the comment of [menu] enabled is not the template's "
        "(the same text in every game)",
        "config.default.toml: the comment of [input.actions] is not the template's "
        "(the same text in every game)",
        "config.default.toml: the comment of [input.actions] menu.open is not the "
        "template's (the same text in every game)",
    ]
    assert [x for x in w if "comment" not in x] == [
        "config.default.toml: menu.open leaves out paddle1, back+left_thumb@400, "
        "which every other game has"
    ]
    # A single binding is a list of one.
    write(p, '[menu]\nenabled = true\n[input.actions]\n"overlay.stats" = "F4"\n')
    assert [x for x in config_defaults.menu_warnings(p, new_tk) if "comment" not in x] == [
        "config.default.toml: overlay.stats leaves out F3, which every other game has"
    ]

    # Another comment text on the menu's lines.
    write(p, tmpl.replace("# false (the toolkit's default): no menu", "# false: no menu"))
    assert config_defaults.menu_warnings(p) == [
        "config.default.toml: the comment of [menu] enabled is not the template's "
        "(the same text in every game)"
    ]
    write(p, tmpl.replace('"F3"      # toggles', '"F3"      # flips'))
    assert config_defaults.menu_warnings(p) == [
        "config.default.toml: the comment of [input.actions] overlay.stats is not the "
        "template's (the same text in every game)"
    ]
    # A missing or unreadable file is doctor_line's to report.
    assert config_defaults.menu_warnings(str(tmp_path / "none.toml")) == []
    write(p, "[menu\n")
    assert config_defaults.menu_warnings(p) == []


def test_comment_block_reads_past_strings():
    text = '[a]\nk = "x # y"  # one\n    # two\n[b]\n# head\n# more\nk = 1\n'
    assert config_defaults.comment_block(text, "a", "k") == "one two"
    assert config_defaults.comment_block(text, "b", None) == "head more"
    assert config_defaults.comment_block(text, "b", "k") == ""
    assert config_defaults.comment_block(text, "c", "k") is None
    # A literal string has no escapes, and a quote of the other kind inside
    # either string is a plain character.
    text = "[a]\nk = 'x # \"y'  # one\n    # two\n'q' = \"it's # \\\" no\"  # three\n"
    assert config_defaults.comment_block(text, "a", "k") == "one two"
    assert config_defaults.comment_block(text, "a", "q") == "three"
    assert config_defaults._comment_at("k = 'a\\' # c") == 9


def test_binding_key_reads_as_the_toolkit():
    same = config_defaults.binding_key
    assert same("back+left_thumb@400") == same(" left_stick_click + back @400")
    assert same("back+left_thumb@400") == same("pad1:back+left_thumb@0400")
    assert same("back+left_thumb@400") != same("pad2:back+left_thumb@400")
    assert same("back+left_thumb@400") != same("back+left_thumb")
    assert same("guide+a") == same("a+guide") == same("guide+south")
    assert same("white") == same("left_shoulder") and same("black") == same("right_shoulder")
    assert same("F10") == same("f10")
    assert same("ctrl+shift+F3") == same("Shift+Ctrl+f3")
    # A pad name only in lowercase: "A" is the key, "a" the button.
    assert same("A") != same("a")
    assert same("Back+left_thumb") != same("back+left_thumb")
    # What the parser refuses keeps its own text.
    assert same("F3@200")[0] == "raw" and same("back+")[0] == "raw"


def test_menu_warnings_read_bindings_as_the_toolkit(tmp_path):
    p = str(tmp_path / "config.default.toml")
    tmpl = config_defaults.template_text("G")
    line = 'menu.open = ["F10", "guide+a", "paddle1", "back+left_thumb@400"]'
    assert line in tmpl
    alias = 'menu.open = ["f10", "a+guide", "pad1:paddle1", "left_stick_click+back@400"]'
    write(p, tmpl.replace(line, alias).replace('"F3"', '"f3"'))
    assert config_defaults.menu_warnings(p) == []
    # The toolkit's own defaults in another spelling cover a line left out.
    tk = fake_toolkit(
        tmp_path / "tk", ["f10", "guide+south", "paddle1", "back+left_stick_click@400"]
    )
    write(p, tmpl.replace(line + "\n", "\n# "))
    assert not [w for w in config_defaults.menu_warnings(p, tk) if "menu.open" in w]
    write(p, tmpl.replace(line, line.replace("@400", "@200")))
    assert config_defaults.menu_warnings(p) == [
        "config.default.toml: menu.open leaves out back+left_thumb@400, which every other game has"
    ]


@pytest.mark.skipif(
    not TOOLKIT,
    reason="no toolkit checkout beside the CLI",
)
def test_the_menu_setup_matches_the_toolkit_beside():
    """The template's [input.actions] lines are the toolkit's own defaults,
    once the toolkit beside has them (enhance_actions.c)."""
    acts = config_defaults.toolkit_actions(TOOLKIT)
    assert acts is not None and "menu.open" in acts
    if "back+left_thumb@400" not in acts["menu.open"]:
        pytest.skip("the toolkit beside predates Back+L3 among its defaults")
    for act, want in config_defaults.template_actions().items():
        assert acts[act] == want, act
