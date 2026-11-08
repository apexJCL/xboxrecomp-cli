"""A rule's upscaler this machine lacks: its entries fall back to their class's
upscaler, the build says so, and the record and the input key are not those
of the build that had it."""

import argparse
import os
import sys
import tomllib

import pytest

from xboxrecomp_cli import host
from xboxrecomp_cli.enhance import build, classes, textures, textures_cfg
from xboxrecomp_cli.enhance.upscalers import UpscalerMissing, command

sys.path.insert(0, os.path.dirname(__file__))
from test_cli import fake_tree, raises, write  # noqa: E402
from test_enhance import dds_file, dxt1_blocks, write_archive  # noqa: E402
from test_enhance_build import _plugin, build_args, fake_tool, world_config  # noqa: E402
from test_enhance_textures import game_with, inv_args  # noqa: E402

# A game's tracked config as one names a portrait upscaler: the torch plugin
# on a model file the local table names (cat's BLiNX 2 portrait rule).
PORTRAIT = """
[upscaler.portrait]
preset = "torch"
sha256 = "1641f8c4464b9f097c9fdda5589273713f67cf59f3d909e0bd688f0cee269dca"

[rule."*mess_mix/face_*"]
upscaler = "portrait"
dering = true
edges = "clamp"

[rule."*_kao*"]
upscaler = "portrait"
dering = true
edges = "clamp"
"""

GAME = """
[enhance.textures]
sources = ["archive", "dump"]
archives = ["media"]
[enhance.textures.classes]
world = ["world/*", "mess_mix/*", "chara/*"]
"""

NAMES = ("world\\wall.dds", "mess_mix\\face_01.dds", "chara\\b_kao01.dds")


def portrait_game():
    G = game_with(GAME)
    # Texels of their own each, or the three are one hash.
    files = [
        (n, dds_file(16, 16, b"DXT1", dxt1_blocks(16, 16, i)), False) for i, n in enumerate(NAMES)
    ]
    write_archive(G.game_files, "media", files)
    return G


@pytest.fixture
def no_tools(d, monkeypatch):
    """A PATH with none of the presets' programs on it."""
    empty = os.path.join(d, "nobin")
    os.makedirs(empty, exist_ok=True)
    monkeypatch.setenv("PATH", empty)
    return empty


def record(G):
    path = os.path.join(G.dist, "enhance", "textures", "textures-pack.toml")
    with open(path, "rb") as f:
        return tomllib.load(f)


def fell_from(rec):
    return {e["name"]: e.get("fell_back_from") for e in rec["entry"]}


def test_a_world_build_without_the_plugin_falls_back_and_says_which(d, no_tools, capsys):
    with fake_tree(d):
        G = portrait_game()
        assert textures.run(inv_args()) == 0
        cfgp = world_config(d, PORTRAIT)
        assert textures.run(build_args(preset="world", config=cfgp)) == 0
        out = capsys.readouterr().out
        assert "2 textures fell back from portrait to their class's lanczos" in out
        assert "not installed" in out
        rec = record(G)
        assert rec["fell_back"] == 2
        assert fell_from(rec) == {
            "world/wall.dds": None,
            "mess_mix/face_01.dds": "portrait",
            "chara/b_kao01.dds": "portrait",
        }
        # What ran is what the record names: lanczos alone, so the pack is as
        # reproducible as a built-in's.
        assert set(rec["upscaler"]) == {"lanczos"}
        assert rec["reproducible_scope"] == "any"


def test_the_plugin_without_its_model_falls_back_too(d, no_tools, capsys):
    """The tracked table names the preset; the model file is the local
    table's, and this machine has none."""
    _plugin(no_tools, "1.1")
    with fake_tree(d):
        G = portrait_game()
        assert textures.run(inv_args()) == 0
        cfgp = world_config(d, PORTRAIT)
        assert textures.run(build_args(preset="world", config=cfgp)) == 0
        assert "no model here" in capsys.readouterr().out
        assert record(G)["fell_back"] == 2


def test_no_fallback_refuses_a_missing_rule_upscaler(d, no_tools):
    with fake_tree(d):
        G = portrait_game()
        assert textures.run(inv_args()) == 0
        cfgp = world_config(d, PORTRAIT)
        raises(
            textures.run,
            build_args(preset="world", config=cfgp, no_fallback=True),
            match="not installed",
        )
        assert not os.path.exists(os.path.join(G.dist, "enhance", "textures", "textures.pack"))


def test_a_class_upscaler_this_machine_lacks_still_refuses(d, no_tools):
    """The class's upscaler is what an entry falls back to: with it missing
    there is nothing to fall back on."""
    with fake_tree(d):
        portrait_game()
        assert textures.run(inv_args()) == 0
        cfgp = world_config(d, PORTRAIT + '\n[class.world]\nupscaler = "portrait"\n')
        raises(textures.run, build_args(preset="world", config=cfgp), match="not installed")


def test_a_plugin_of_another_contract_refuses_rather_than_falls_back(d, no_tools):
    """A tool that is here but wrong is the owner's to fix, not to hide."""
    _plugin(no_tools, "2.0")
    with fake_tree(d):
        portrait_game()
        assert textures.run(inv_args()) == 0
        cfgp = world_config(d, PORTRAIT)
        write(textures_cfg.local_path_of(cfgp), '[upscaler.portrait]\nmodel = "x.pth"\n')
        raises(textures.run, build_args(preset="world", config=cfgp), match="contract 2.0")


def test_the_fallen_back_build_has_its_own_record_and_key(d, no_tools, capsys):
    """One tracked config on two machines: one has the rule's tool, one has
    not. Neither build is the other's, either way round."""
    tool = fake_tool(d)
    tracked = (
        '[upscaler.portrait]\npreset = "realesrgan-ncnn-vulkan"\n\n'
        '[rule."*mess_mix/face_*"]\nupscaler = "portrait"\ndering = true\nedges = "clamp"\n'
    )
    local_text = '[upscaler.portrait]\npath = "%s"\n' % tool.replace("\\", "/")
    with fake_tree(d):
        G = portrait_game()
        assert textures.run(inv_args()) == 0
        cfgp = world_config(d, tracked)
        local = textures_cfg.local_path_of(cfgp)
        write(local, local_text)
        assert textures.run(build_args(preset="world", config=cfgp)) == 0
        real = record(G)
        assert real["fell_back"] == 0 and "portrait" in real["upscaler"]
        assert all(v is None for v in fell_from(real).values())
        capsys.readouterr()
        os.remove(local)
        assert textures.run(build_args(preset="world", config=cfgp)) == 0
        out = capsys.readouterr().out
        assert "is current" not in out and "1 textures fell back" in out
        fallen = record(G)
        assert fallen["fell_back"] == 1 and "portrait" not in fallen["upscaler"]
        assert fell_from(fallen)["mess_mix/face_01.dds"] == "portrait"
        # The texels are one colour, so both upscalers give the same bytes:
        # the key and the record still tell the two builds apart.
        # The same machine again: the fallen-back pack is current.
        assert textures.run(build_args(preset="world", config=cfgp)) == 0
        assert "is current" in capsys.readouterr().out
        # The tool back: the fallen-back pack is not the real one's.
        write(local, local_text)
        assert textures.run(build_args(preset="world", config=cfgp)) == 0
        assert "is current" not in capsys.readouterr().out
        assert record(G) == real


def test_the_input_key_follows_what_ran():
    e = {"hash": "0123456789ABCDEF", "class": "world", "facts": []}
    config = {"rule": {"*": {"upscaler": "portrait", "dering": True}}}
    t = classes.treatment(dict(e, origins=[{"source": "m", "name": "a"}]), config)
    assert t["upscaler"] == "portrait" and t["class_upscaler"] == "lanczos"
    fell = dict(t, upscaler="lanczos", fell_back="portrait")
    cfg = {"hud": {}}
    real = build.input_key([(e, t)], [], {}, None, cfg)["entries"]
    assert build.input_key([(e, fell)], [], {}, None, cfg)["entries"] != real
    # class_upscaler is no fact of what ran.
    plain = {k: v for k, v in t.items() if k != "class_upscaler"}
    assert build.input_key([(e, plain)], [], {}, None, cfg)["entries"] == real


def test_a_rule_that_names_no_upscaler_has_nothing_to_fall_back_from():
    e = {"hash": "1", "class": "world", "facts": [], "origins": [{"source": "m", "name": "a"}]}
    t = classes.treatment(e, {"rule": {"*": {"dering": True}}})
    assert "class_upscaler" not in t


def test_a_model_path_that_is_not_here_is_missing(d):
    tool = fake_tool(d)
    up = command.from_config(
        "p", {"p": {"preset": "realesrgan-ncnn-vulkan", "path": tool}}, {"p": {"model": "/no/m"}}
    )
    with pytest.raises(UpscalerMissing, match="no model file"):
        up.ready()
    with pytest.raises(host.CliError, match="no model file"):
        build.upscalers_of(
            [({"hash": "1"}, {"upscaler": "p", "scale": 2})],
            {
                "upscaler": {
                    "p": {"preset": "realesrgan-ncnn-vulkan", "path": tool, "model": "/no/m"}
                }
            },
        )


def _portrait_picked():
    return [({"hash": "1"}, {"upscaler": "portrait", "class_upscaler": "lanczos", "scale": 2})]


def test_denoise_without_a_model_falls_back(no_tools):
    """denoise reads its twin off the model's name: with no model here that is
    the model missing, not a config to fix."""
    _plugin(no_tools, "1.1")
    tab = {"preset": "torch", "denoise": 0.5}
    out, ups, fell = build.upscalers_of(_portrait_picked(), {"upscaler": {"portrait": tab}})
    assert out[0][1]["upscaler"] == "lanczos" and out[0][1]["fell_back"] == "portrait"
    assert "no model here" in fell["portrait", "lanczos"][1]


def test_a_denoise_twin_that_is_not_here_falls_back(d, no_tools):
    _plugin(no_tools, "1.1")
    model = os.path.join(d, "realesr-general-x4v3.pth")
    write(model, "weights")
    tab = {"preset": "torch", "denoise": 0.5, "model": model}
    out, ups, fell = build.upscalers_of(_portrait_picked(), {"upscaler": {"portrait": tab}})
    assert out[0][1]["fell_back"] == "portrait"
    assert "realesr-general-wdn-x4v3.pth" in fell["portrait", "lanczos"][1]
    with pytest.raises(host.CliError, match="denoise: no file"):
        build.upscalers_of(_portrait_picked(), {"upscaler": {"portrait": tab}}, strict=True)


def test_fell_back_counts_what_the_pack_holds(d, no_tools, monkeypatch, capsys):
    """A fallen-back entry no source could read is left out: the record's
    count is over the pack, beside its entries."""
    real = build.sources_of

    def face_unread(*a, **k):
        for e, t, src in real(*a, **k):
            yield e, t, None if "face_01" in e["origins"][0]["name"] else src

    monkeypatch.setattr(build, "sources_of", face_unread)
    with fake_tree(d):
        G = portrait_game()
        assert textures.run(inv_args()) == 0
        cfgp = world_config(d, PORTRAIT)
        assert textures.run(build_args(preset="world", config=cfgp)) == 0
        out = capsys.readouterr().out
        assert "2 textures fell back" in out and " 1 left out" in out
        rec = record(G)
        assert rec["fell_back"] == 1
        assert [n for n, f in fell_from(rec).items() if f] == ["chara/b_kao01.dds"]


def test_a_kept_fallen_back_pack_says_so(d, no_tools, capsys):
    with fake_tree(d):
        portrait_game()
        assert textures.run(inv_args()) == 0
        cfgp = world_config(d, PORTRAIT)
        assert textures.run(build_args(preset="world", config=cfgp)) == 0
        capsys.readouterr()
        assert textures.run(build_args(preset="world", config=cfgp)) == 0
        out = capsys.readouterr().out
        assert "is current" in out and "a fallen-back pack: portrait not here" in out


def test_a_mistyped_tool_path_is_named(d):
    with pytest.raises(UpscalerMissing, match="/no/such/tool"):
        command.from_config(
            "p", {"p": {"preset": "realesrgan-ncnn-vulkan"}}, {"p": {"path": "/no/such/tool"}}
        )


def test_package_texture_preset_falls_back(d, no_tools):
    """The wizard's path: a player's machine has no owner's plugin, and still
    gets the world pack."""
    from xboxrecomp_cli import package as pkg

    with fake_tree(d):
        G = portrait_game()
        assert textures.run(inv_args()) == 0
        write(os.path.join(G.root, textures.DEFAULT_CONFIG), "schema = 1\n" + PORTRAIT)
        pkg.build_texture_preset(
            argparse.Namespace(texture_preset="world", jobs=1, ignore_disk_space=False)
        )
        assert record(G)["fell_back"] == 2
