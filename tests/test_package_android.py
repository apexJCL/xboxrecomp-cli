"""package android (android-build-anywhere D6): the APK copied into the
output folder, the plan the wizard reads, and the flags android refuses.
The build is faked (an APK file), as test_incremental fakes the exe."""

import json
import os

import pytest
from test_incremental import PLAN_FIXTURE
from test_incremental import game as game  # noqa: F401 (the fixture)

from xboxrecomp_cli import build as build_mod
from xboxrecomp_cli import host
from xboxrecomp_cli import package as pkg
from xboxrecomp_cli.android import setup as android_setup
from xboxrecomp_cli.host import CliError
from xboxrecomp_cli.package import android as pkg_android


class View:
    plan = []

    def say(self, msg):
        print(msg)

    def begin(self, msg):
        pass

    def set_stage(self, s):
        print(s)

    def end(self, ok):
        pass


@pytest.fixture
def droid(game, monkeypatch):  # noqa: F811 (the imported fixture)
    G = game["G"]
    G.m["package"]["targets"] = ["windows", "steamos", "android"]
    G.m["build"]["targets"] = ["windows", "android"]
    G.m["android"] = {"package": "com.example.second", "label": "Second"}
    built = []

    def fake_build(target, *a, **k):
        assert target == "android"
        apk = os.path.join(G.build_dir("android"), "Second.apk")
        os.makedirs(os.path.dirname(apk), exist_ok=True)
        with open(apk, "w", encoding="utf-8") as f:
            f.write("apk %d" % len(built))
        built.append(k)
        return apk

    monkeypatch.setattr(build_mod, "build", fake_build)
    monkeypatch.setattr(host, "VIEW", View())
    monkeypatch.setattr(android_setup, "needs", lambda env=None: [])
    monkeypatch.setattr(pkg_android.android_setup, "needs", lambda env=None: [])
    a = game["a"]
    a.target = "android"
    for k in (
        "dump",
        "patch_from",
        "texture_pack",
        "texture_preset",
        "clean",
        "keep_bundles",
        "plan",
        "json",
    ):
        setattr(a, k, None)
    a.replace = a.no_setup = False
    game["built"] = built
    return game


def test_package_android_copies_the_apk(droid):
    G = droid["G"]
    out = droid["run"]()
    apks = [n for n in os.listdir(G.path("dist")) if n.endswith("-android.apk")]
    assert len(apks) == 1 and apks[0].startswith(pkg.app() + "-")
    assert "bundle: %s" % G.path("dist", apks[0]) in out
    assert "android install --apk" in out
    assert droid["built"][0]["stock"] is True


def test_package_android_keeps_two(droid):
    G = droid["G"]
    for i in range(3):
        os.makedirs(G.path("dist"), exist_ok=True)
        old = G.path("dist", "%s-2026010%d.0000-old-android.apk" % (pkg.app(), i))
        with open(old, "w", encoding="utf-8") as f:
            f.write("x")
        os.utime(old, (1000 + i, 1000 + i))
    droid["run"]()
    left = sorted(n for n in os.listdir(G.path("dist")) if n.endswith("-android.apk"))
    assert len(left) == 2 and any("old" in n for n in left)


@pytest.mark.parametrize(
    "attr,value",
    [("patch_from", "x"), ("texture_preset", "hd"), ("hud_pack", ""), ("seed_config", "s.toml")],
)
def test_package_android_refuses(droid, attr, value):
    with pytest.raises(CliError, match="package android"):
        droid["run"](**{attr: value})
    assert droid["built"] == []


def test_package_android_plan_json(droid):
    doc = json.loads(droid["run"](plan=True, json=True))
    assert doc["target"] == "android" and doc["output"]["kind"] == "full"
    assert [r["stage"] for r in doc["stages"]] == [
        "import",
        "setup",
        "generate",
        "build",
        "package",
    ]
    assert doc["stages"][1]["action"] == "reuse" and doc["stages"][3]["action"] == "run"
    assert droid["built"] == []
    # Every key the wizard's ParsePlan reads is there.
    with open(PLAN_FIXTURE, encoding="utf-8") as f:
        fixture = json.load(f)
    assert set(fixture) <= set(doc)


def test_setup_bytes_and_names():
    assert pkg_android.setup_bytes(["no JDK", "no SDK packages"]) > 3 * 1024**3
    assert pkg_android.setup_bytes(["no cmake"]) == 0
    assert pkg_android.apk_name("B1", "v") == "B1-v-android.apk"
    assert host.cli_name()
