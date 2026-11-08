"""The de-ringing clamp (`dering`) and the torch plugin's denoise blend
(`denoise`), on synthetic texels and a fake plugin."""

import os
import sys

import pytest

from xboxrecomp_cli.enhance import build, classes, dering, serve, textures_cfg
from xboxrecomp_cli.enhance.upscalers import Upscaler, UpscalerError, command, get

GREEN = (36, 255, 41, 255)
WHITE = (240, 240, 240, 255)


def portrait(w=16, h=16):
    """A light face on a pure green fill: the edge a model rings at."""
    out = bytearray()
    for y in range(h):
        for x in range(w):
            out += bytes(WHITE if 4 <= x < 12 and 4 <= y < 12 else GREEN)
    return bytes(out)


def outside(w, h, src, out, s):
    """How many output values sit outside their source texel's 3x3 window."""
    n = 0
    for y in range(h * s):
        for x in range(w * s):
            sx, sy = x // s, y // s
            for c in range(4):
                near = [
                    src[(min(max(sy + dy, 0), h - 1) * w + min(max(sx + dx, 0), w - 1)) * 4 + c]
                    for dy in (-1, 0, 1)
                    for dx in (-1, 0, 1)
                ]
                v = out[(y * w * s + x) * 4 + c]
                n += v < min(near) or v > max(near)
    return n


def test_the_clamp_keeps_each_pixel_inside_its_window():
    w, h = 5, 4
    src = bytes(range(w * h * 4))
    # Every value of the output pushed past anything the source holds.
    over = bytes((0 if i % 2 else 255) for i in range(w * 3 * h * 3 * 4))
    out = dering.clamp(w, h, src, over, 3)
    assert len(out) == len(over)
    assert outside(w, h, src, out, 3) == 0
    with pytest.raises(ValueError):
        dering.clamp(w, h, src, over[:-4], 3)


def test_the_clamp_leaves_what_is_already_in_range():
    w, h = 6, 5
    src = portrait(w, h)
    near = get("nearest").upscale_one(w, h, src, 3, {})
    assert dering.clamp(w, h, src, near, 3) == near


class Four(Upscaler):
    """A 4x-only model that rings: Lanczos, which overshoots at a hard edge."""

    name = "four"
    kind = "command"
    scales = (4,)
    alpha = "rgb"

    def upscale_one(self, iw, ih, img, s, params):
        return get("lanczos").upscale_one(iw, ih, img, s, {})


def test_a_job_with_dering_has_no_overshoot_past_the_model_and_the_shrink():
    w, h = 16, 16
    src = portrait(w, h)
    up = Four()
    t = {"scale": 3, "alpha": "split", "edges": "wrap"}
    plain = build.make_job(up, w, h, src, t, {})
    _, _, rung = plain.finish(up.upscale(plain.images(), 4))
    job = build.make_job(up, w, h, src, dict(t, dering=True), {})
    assert job.dering
    uw, uh, out = job.finish(up.upscale(job.images(), 4))
    assert (uw, uh) == (48, 48)
    assert outside(w, h, src, rung, 3) > 0
    assert outside(w, h, src, out, 3) == 0
    assert job.seconds["dering"] > 0
    # Off, the job is as it was: no step, no copy of what it sent.
    assert plain.seconds["dering"] == 0 and plain.sent == []


def test_dering_in_split_mode_clamps_colour_and_alpha_each_to_its_own_cell():
    # Half alpha: split, so each cell sends a colour and an alpha image, and
    # each output is clamped to its own. Paired wrongly, the colour would be
    # clamped to the alpha's grey.
    w, h = 16, 16
    src = bytearray(portrait(w, h))
    src[3::4] = b"\x80" * (w * h)
    src = bytes(src)
    up = Four()
    for t in (
        {"scale": 3, "alpha": "split", "edges": "wrap"},
        {"scale": 3, "alpha": "split", "edges": "cells", "cell": [8, 8]},
    ):
        plain = build.make_job(up, w, h, src, t, {})
        _, _, rung = plain.finish(up.upscale(plain.images(), 4))
        job = build.make_job(up, w, h, src, dict(t, dering=True), {})
        assert job.alpha_mode == "split"
        _, _, out = job.finish(up.upscale(job.images(), 4))
        assert len(job.sent) == 2 * len(job._tiles())
        assert outside(w, h, src, rung, 3) > 0
        assert outside(w, h, src, out, 3) == 0


def test_a_dering_job_keeps_what_it_sent_across_a_pickle():
    # The pool pickles a job from its prep to its finish.
    import pickle

    w, h = 16, 16
    src = portrait(w, h)
    up = Four()
    job = build.make_job(
        up, w, h, src, {"scale": 3, "alpha": "split", "edges": "wrap", "dering": True}, {}
    )
    outs = up.upscale(job.images(), 4)
    moved = pickle.loads(pickle.dumps(job))
    assert moved.sent == job.sent and moved.sent
    assert moved.finish(outs) == job.finish(outs)
    assert outside(w, h, src, moved.finish(outs)[2], 3) == 0


class FourRGBA(Four):
    alpha = "rgba"


def test_dering_in_native_alpha_keeps_the_colour_put_back_under_clear_texels():
    # A cutout: green and white, then clear texels with no colour of their own.
    w, h = 16, 16
    src = bytearray(portrait(w, h))
    for y in range(h):
        for x in range(10, w):
            src[(y * w + x) * 4 : (y * w + x) * 4 + 4] = bytes(4)
    src = bytes(src)
    up = FourRGBA()
    job = build.make_job(up, w, h, src, {"scale": 3, "alpha": "native", "edges": "clamp"}, {})
    job.dering = True
    assert job.alpha_mode == "native" and not job.keep_colour
    uw, uh, out = job.finish(up.upscale(job.images(), 4))
    clear = [i for i in range(uw * uh) if out[i * 4 + 3] == 0]
    assert clear
    # The colour under them comes from the nearest drawn texel; clamped after
    # it was put back, it would be the sent black again.
    assert all(out[i * 4 : i * 4 + 3] != bytes(3) for i in clear)


def test_dering_is_in_the_rebuild_key():
    e = {"hash": "7BCA82FF6D6CE324", "class": "world", "names": ["x"], "facts": []}
    t = {"scale": 3, "upscaler": "lanczos"}
    off = build.input_key([(e, t)], [], {}, None, {})
    on = build.input_key([(e, dict(t, dering=True))], [], {}, None, {})
    assert off["entries"] != on["entries"]


def test_dering_is_a_class_and_rule_key_and_said_in_the_listing():
    doc = {"rule": {"*face_*": {"dering": True}}}
    textures_cfg.validate(doc)
    with pytest.raises(textures_cfg.ConfigError, match="dering = 1: true or false"):
        textures_cfg.validate({"rule": {"*face_*": {"dering": 1}}})
    textures_cfg.validate({"class": {"world": {"dering": False}}})
    e = {
        "hash": "7BCA82FF6D6CE324",
        "class": "world",
        "names": ["mess_mix/face_man_00"],
        "origins": [{"name": "mess_mix/face_man_00"}],
        "facts": [],
        "width": 128,
        "height": 128,
    }
    t = classes.treatment(e, doc)
    assert t["dering"] is True and t["rules"] == ["*face_*"]
    assert "dering" not in classes.treatment(dict(e, names=["x"], origins=[{"name": "x"}]), doc)


def test_denoise_is_the_torch_plugins_and_a_number_from_0_to_1():
    ok = {"upscaler": {"t": {"preset": "torch", "denoise": 0.25}}}
    textures_cfg.validate(ok)
    textures_cfg.validate({"upscaler": {"torch": {"denoise": 1}}})
    for v in (1.5, -0.1, True, "0.5"):
        with pytest.raises(textures_cfg.ConfigError, match="denoise: a number from 0 to 1"):
            textures_cfg.validate({"upscaler": {"t": {"preset": "torch", "denoise": v}}})
    with pytest.raises(textures_cfg.ConfigError, match="torch plugin"):
        textures_cfg.validate(
            {"upscaler": {"e": {"preset": "realesrgan-ncnn-vulkan", "denoise": 0.5}}}
        )
    # A path, so the machine's, and refused in the tracked file.
    assert "denoise_model" in textures_cfg.LOCAL_KEYS
    # A hash, so the tracked file's, with the denoise it pins.
    assert "denoise_sha256" not in textures_cfg.LOCAL_KEYS
    textures_cfg.validate({"upscaler": {"t": dict(ok["upscaler"]["t"], denoise_sha256="ab" * 32)}})
    with pytest.raises(textures_cfg.ConfigError, match="denoise_sha256: 64 hex digits"):
        textures_cfg.validate({"upscaler": {"t": dict(ok["upscaler"]["t"], denoise_sha256="x")}})
    with pytest.raises(textures_cfg.ConfigError, match="with denoise"):
        textures_cfg.validate({"upscaler": {"t": {"preset": "torch", "denoise_sha256": "ab" * 32}}})


def _plugin(d, contract="1.1"):
    """A plugin that answers its version, logs its argv and writes nothing."""
    path = os.path.join(d, "xbr-upscale-torch")
    with open(path, "w", encoding="utf-8") as f:
        f.write(
            "#!/bin/sh\n"
            'if [ "$1" = --version ]; then echo "xbr-upscale-torch 0.1.0 contract %s"; exit 0; fi\n'
            'echo "$@" > "%s/argv"\nexit 1\n' % (contract, d)
        )
    os.chmod(path, 0o755)
    return path


def _models(d):
    general = os.path.join(d, "realesr-general-x4v3.pth")
    twin = os.path.join(d, "realesr-general-wdn-x4v3.pth")
    for p, data in ((general, b"general"), (twin, b"wdn")):
        with open(p, "wb") as f:
            f.write(data)
    return general, twin


def test_denoise_hands_the_plugin_its_twin_and_the_twins_bytes_count(d):
    general, twin = _models(d)
    table = {"t": {"preset": "torch", "path": _plugin(d), "model": general, "denoise": 0.25}}
    up = command.from_config("t", table, {})
    with pytest.raises(UpscalerError, match="exit 1"):
        up.upscale([(4, 4, bytes(64))], 4)
    with open(os.path.join(d, "argv"), encoding="utf-8") as f:
        argv = f.read().split()
    at = argv.index("--blend")
    assert argv[at : at + 4] == ["--blend", twin, "--blend-weight", "0.75"]
    assert not any(a.startswith("--blend-expected-sha256") for a in argv)
    idn = up.identity()
    assert idn["denoise"] == 0.25 and idn["denoise_model"] == "realesr-general-wdn-x4v3.pth"
    assert d not in " ".join(str(v) for v in idn.values())
    files = up.input_key()["model"]
    assert files["realesr-general-wdn-x4v3.pth"] == command._sha256_file(twin)
    assert command.stage_table({"denoise_model": twin})["denoise_model"] == os.path.basename(twin)
    # The record's TOML keeps it a number.
    assert build._toml(0.25) == "0.25"


def test_denoise_without_a_twin_or_on_an_old_plugin_or_another_tool_is_refused(d):
    general, twin = _models(d)
    path = _plugin(d)
    other = os.path.join(d, "mine.pth")
    up = command.from_config(
        "t", {"t": {"preset": "torch", "path": path, "model": other, "denoise": 0.5}}, {}
    )
    with pytest.raises(UpscalerError, match="denoise_model"):
        up.identity()
    # Named, any file serves.
    up = command.from_config(
        "t",
        {"t": {"preset": "torch", "path": path, "model": other, "denoise": 0.5}},
        {"t": {"denoise_model": twin}},
    )
    assert up.denoise_model() == twin
    os.remove(twin)
    up = command.from_config(
        "t", {"t": {"preset": "torch", "path": path, "model": general, "denoise": 0.5}}, {}
    )
    with pytest.raises(UpscalerError, match="no file"):
        up.denoise_model()
    _models(d)
    old = _plugin(d, "1.0")
    up = command.from_config(
        "t", {"t": {"preset": "torch", "path": old, "model": general, "denoise": 0.5}}, {}
    )
    with pytest.raises(UpscalerError, match="contract 1.1"):
        up.upscale([(4, 4, bytes(64))], 4)
    assert not os.path.exists(os.path.join(d, "argv"))
    # Without denoise a 1.0 plugin still serves.
    up = command.from_config("t", {"t": {"preset": "torch", "path": old, "model": general}}, {})
    assert up.identity()["model"] == "realesr-general-x4v3.pth"
    tool = os.path.join(d, "realesrgan-ncnn-vulkan")
    with open(tool, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(tool, 0o755)
    with pytest.raises(UpscalerError, match="torch plugin"):
        command.from_config(
            "e", {"e": {"preset": "realesrgan-ncnn-vulkan", "path": tool, "denoise": 0.5}}, {}
        )


def test_the_no_denoise_model_has_its_row():
    row = command.presets()["model"]["realesr-general-wdn-x4v3"]
    assert row["licence"] == "BSD-3-Clause" and row["native_scale"] == 4
    assert "v0.2.5.0" in row["homepage"]


def test_the_twins_hash_goes_to_the_plugin_and_its_report_to_the_record(d):
    general, twin = _models(d)
    sha = command._sha256_file(twin)
    t = {"preset": "torch", "path": _plugin(d), "model": general}
    up = command.from_config("t", {"t": dict(t, denoise=0.25, denoise_sha256=sha)}, {})
    with pytest.raises(UpscalerError, match="exit 1"):
        up.upscale([(4, 4, bytes(64))], 4)
    with open(os.path.join(d, "argv"), encoding="utf-8") as f:
        assert "--blend-expected-sha256=" + sha in f.read().split()
    up._take_report('{"arch": "SRVGG", "blend_sha256": "%s", "blend_weight": 0.75}' % sha)
    idn = up.identity()
    assert idn["blend_sha256"] == sha and idn["blend_weight"] == 0.75


ECHO_WORKER = r"""#!%s
# The worker protocol; the load answer carries the head it was sent.
import json, struct, sys
if sys.argv[1:] == ["--version"]:
    print("xbr-upscale-torch 0.2.0 contract 1.1")
    sys.exit(0)
i, o = sys.stdin.buffer, sys.stdout.buffer
while True:
    n = i.read(4)
    if len(n) < 4:
        break
    head = json.loads(i.read(struct.unpack("<I", n)[0]))
    out = {"ok": True, "id": 0, "arch": "SRVGG", "native_scale": 4, "model_sha256": "ab" * 32,
           "device": "cpu", "dtype": "fp32", "head": head}
    if head.get("blend"):
        out.update(blend_sha256="cd" * 32, blend_weight=head["blend_weight"])
    raw = json.dumps(dict(out, size=0)).encode()
    o.write(struct.pack("<I", len(raw)) + raw)
    o.flush()
"""


@pytest.mark.skipif(sys.platform == "win32", reason="a shebang script stands in for the plugin")
def test_the_worker_loads_the_blend_the_command_line_has(d):
    general, twin = _models(d)
    tool = os.path.join(d, "xbr-upscale-torch")
    with open(tool, "w", encoding="utf-8") as f:
        f.write(ECHO_WORKER % sys.executable)
    os.chmod(tool, 0o755)
    t = {"preset": "torch", "path": tool, "model": general}
    w = serve.Worker(
        command.from_config("t", {"t": dict(t, denoise=0.25, denoise_sha256="ef" * 32)}, {})
    )
    w.start()
    try:
        head = w.report["head"]
        assert head["blend"] == twin and head["blend_weight"] == 0.75
        assert head["blend_expected_sha256"] == "ef" * 32
        idn = w.identity()
        assert idn["blend_sha256"] == "cd" * 32 and idn["blend_weight"] == 0.75
        assert idn["denoise"] == 0.25
    finally:
        w.abort()
    # Without denoise the head names no blend.
    w = serve.Worker(command.from_config("t", {"t": t}, {}))
    w.start()
    try:
        assert "blend" not in w.report["head"] and "blend_sha256" not in w.identity()
    finally:
        w.abort()
