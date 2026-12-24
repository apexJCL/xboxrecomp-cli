"""report inspect and replay (pad-recording-ui R6) on bundles made here:
fake saves (random bytes signed by hand) and synthetic recordings, never
game data. Each refusal is the toolkit's (saves_zip.c, saves_sign.c)."""

import hashlib
import hmac
import io
import os
import random
import types
import zipfile
import zlib

import pytest

from xboxrecomp_cli import golden_run
from xboxrecomp_cli import report as R
from xboxrecomp_cli.saves.importer import Config

TID = 0x4D530065
T = "4d530065"
SIZE = 4096
RECIPE = {"glob": "*/game.bin", "size": SIZE, "data": [0, 1000], "digest": 1000, "key": "roamable"}
PAD = (
    "# xbr-export: pad 1\n"
    '# xbr-pad: game = "testgame"\n'
    '# xbr-pad: title_id = "4d530065"\n'
    '# xbr-pad: origin = "session"\n'
    '# xbr-pad: requires = ["mods.debug_menu.enable"]\n'
    "g0:!debug_menu.open,g45:a:4,g120:@end\n"
)
BOOT = "# xbr-export: pad 1\nf400:@end\n"


def cfg(**kw):
    base = dict(
        name="Test Game",
        slug="testgame",
        exe="test_recomp",
        title_ids=[TID],
        signing="resign",
        signed=[RECIPE],
    )
    base.update(kw)
    return Config(**base)


def blob(seed, key=b"\x11" * 16):
    """A save file signed under some console's key (not this build's)."""
    b = bytearray(random.Random(seed).randbytes(SIZE))
    b[1000:1020] = hmac.new(key, bytes(b[0:1000]), hashlib.sha1).digest()
    return bytes(b)


def manifest(files, size, chain=("pad/1-run.pad",), keys="console-abc", **kw):
    lines = [
        "format = %d" % kw.get("format", 1),
        'kind = "%s"' % kw.get("kind", "report"),
        'title_id = "%s"' % kw.get("tid", T),
        'title = "Test Game"',
        'created = "2026-11-07T10:00:00Z"',
        'keys = "%s"' % keys,
        "files = %d" % files,
        "bytes = %d" % size,
        'game = "testgame"',
        'host_os = "windows"',
        'note = "falls through the floor"',
        "chain = [%s]" % ", ".join('"%s"' % c for c in chain),
    ]
    return "\n".join(lines) + "\n"


def bundle(path, saves=None, pads=None, keys="console-abc", extra=(), tdir=T, **kw):
    """A report zip as the menu writes it: stored, the manifest first."""
    saves = {} if saves is None else saves
    pads = {"pad/1-run.pad": PAD} if pads is None else pads
    files = {"hdd/UDATA/%s/%s" % (tdir, k): v for k, v in saves.items()}
    m = manifest(len(files), sum(len(v) for v in files.values()), chain=list(pads), keys=keys, **kw)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
        z.writestr("xbr-report.toml", m)
        for k, v in pads.items():
            z.writestr(k, v)
        for k, v in files.items():
            z.writestr(k, v)
        for k, v in extra:
            z.writestr(zipfile.ZipInfo(k), v)
    return str(path)


def read(p, c=None):
    return R.read_report(p, TID, "Test Game", c or cfg())


def refused(p, match, c=None):
    with pytest.raises(R.ReportError, match=match):
        read(p, c)


# ---- the zip ----


@pytest.mark.parametrize(
    "name, why",
    [
        ("../x", "'.' or '..'"),
        ("/etc/x", "an absolute path"),
        ("C:/x", "drive letter"),
        ("a\\b", "backslash"),
        ("/".join("d" * 9) + "/f", "nested too deep"),
        ("x" * 43, "over 42 bytes"),
        ("con.txt", "device name"),
        ("a./b", "dot or space"),
        ("a\x01b", "control character"),
        ("a*b", "Windows refuses"),
    ],
)
def test_names_the_game_refuses(tmp_path, name, why):
    assert why in R.name_ok(name.encode())
    p = bundle(tmp_path / "r.zip", extra=[(name, b"x")])
    refused(p, "This zip has .*" + why.replace("(", "\\(").replace("'", "."))


def test_name_ok_utf8():
    assert R.name_ok("caf\u00e9/sl\u00f6t") is None
    assert "UTF-8" in R.name_ok(b"a\xc0\xafb")  # an overlong '/'
    assert "UTF-8" in R.name_ok(b"a\xed\xa0\x80")  # a surrogate
    assert "UTF-8" in R.name_ok(b"\xf5\x80\x80\x80")
    assert R.name_ok("com10") is None and "device" in R.name_ok("LPT1")


def test_zip_shape_refusals(tmp_path):
    p = tmp_path / "x.zip"
    p.write_bytes(b"PK")
    refused(str(p), "not a zip file")
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xbr-report.toml", "x" * 100)
    p.write_bytes(b.getvalue())
    refused(str(p), "not key = value")  # deflate is read; the manifest is not one
    good = bundle(tmp_path / "g.zip")
    data = bytearray(open(good, "rb").read())
    i = data.index(b"falls through")
    data[i] ^= 0x20
    p.write_bytes(bytes(data))
    refused(str(p), "bad checksum in xbr-report.toml")
    p = bundle(tmp_path / "dup.zip", extra=[("PAD/1-RUN.PAD", b"x")])
    refused(p, "same name twice")


def repack(src, dst, method=zipfile.ZIP_DEFLATED):
    """src's entries in a zip a desktop zipper would make (deflate)."""
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, "w", method) as zo:
        for info in zi.infolist():
            zo.writestr(info.filename, zi.read(info))
    return str(dst)


def deflate_last(src, dst, tail):
    """src with its last entry deflated by hand and tail after the stream."""
    with zipfile.ZipFile(src) as zi:
        infos = [(i.filename, zi.read(i)) for i in zi.infolist()]
    name, data = infos[-1]
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    stream = co.compress(data) + co.flush() + tail
    with zipfile.ZipFile(dst, "w") as zo:
        for n, d in infos[:-1]:
            zo.writestr(n, d)
        zo.writestr(name, stream)  # stored, then patched into method 8
    t = bytearray(open(dst, "rb").read())
    cd = t.rindex(b"PK\x01\x02")
    lo = int.from_bytes(t[cd + 42 : cd + 46], "little")
    for o in (cd + 10, lo + 8):
        t[o : o + 2] = (8).to_bytes(2, "little")
    for o in (cd + 16, lo + 14):
        t[o : o + 4] = zlib.crc32(data).to_bytes(4, "little")
    for o in (cd + 24, lo + 22):
        t[o : o + 4] = len(data).to_bytes(4, "little")
    open(dst, "wb").write(bytes(t))
    return str(dst)


def test_deflated_zip(tmp_path):
    saves = {"AAAA/game.bin": bytes(range(256)) * 16}
    stored = read(bundle(tmp_path / "s.zip", saves=saves))
    deflated = read(repack(tmp_path / "s.zip", tmp_path / "d.zip"))

    def shape(r):
        return vars(r.m), r.trees, [(e.name, e.is_dir, e.data, e.crc) for e in r.entries]

    assert shape(deflated) == shape(stored)
    refused(repack(tmp_path / "s.zip", tmp_path / "b.zip", zipfile.ZIP_BZIP2), "compressed")
    # the index declares one byte less, then one more, than the stream holds
    z = open(tmp_path / "d.zip", "rb").read()
    cd = z.rindex(b"PK\x01\x02")
    for lie in (-1, 1):
        bad = bytearray(z)
        usize = int.from_bytes(bad[cd + 24 : cd + 28], "little")
        bad[cd + 24 : cd + 28] = (usize + lie).to_bytes(4, "little")
        lo = int.from_bytes(bad[cd + 42 : cd + 46], "little")
        bad[lo + 22 : lo + 26] = (usize + lie).to_bytes(4, "little")
        (tmp_path / "lie.zip").write_bytes(bytes(bad))
        refused(str(tmp_path / "lie.zip"), "damaged")
    # the stream cut short: its index and local header still agree
    bad = bytearray(z)
    csize = int.from_bytes(bad[cd + 20 : cd + 24], "little")
    lo = int.from_bytes(bad[cd + 42 : cd + 46], "little")
    bad[cd + 20 : cd + 24] = (csize - 8).to_bytes(4, "little")
    bad[lo + 18 : lo + 22] = (csize - 8).to_bytes(4, "little")
    (tmp_path / "cut.zip").write_bytes(bytes(bad))
    refused(str(tmp_path / "cut.zip"), "damaged")
    # a byte after the final block, inside the entry's compressed size
    read(deflate_last(tmp_path / "s.zip", tmp_path / "t0.zip", b""))
    refused(deflate_last(tmp_path / "s.zip", tmp_path / "t1.zip", b"\0"), "damaged")


def test_oversize_and_link(tmp_path):
    big = b"\0" * (R.SZ_MAX_FILE + 1)
    p = bundle(tmp_path / "big.zip", saves={"AAAA/game.bin": big})
    refused(p, "over 16 MiB")
    zi = zipfile.ZipInfo("hdd/UDATA/%s/AAAA/l" % T)
    zi.create_system = 3
    zi.external_attr = 0o120777 << 16
    with zipfile.ZipFile(tmp_path / "l.zip", "w") as z:
        z.writestr("xbr-report.toml", manifest(0, 0))
        z.writestr("pad/1-run.pad", PAD)
        z.writestr(zi, "/etc/passwd")
    refused(str(tmp_path / "l.zip"), "link or a special file")


# ---- the report ----


def test_reads_a_report_and_resigns(tmp_path):
    p = bundle(tmp_path / "r.zip", saves={"AAAA/game.bin": blob(1), "AAAA/meta.xbx": b"m"})
    rep = read(p)
    assert rep.m.note == "falls through the floor" and rep.m.chain == ["pad/1-run.pad"]
    assert [x[:2] for x in rep.resign.saves] == [("AAAA", R.RESIGNED)]
    got = R.find(rep.entries, "hdd/UDATA/%s/AAAA/game.bin" % T).data
    assert got[1000:1020] == hmac.new(bytes(16), got[:1000], hashlib.sha1).digest()
    assert rep.resign.lines() == ["AAAA: %s [%s]" % (R.SAID_RESIGNED, R.SAID_MARK)]
    # the same keys as this build: nothing re-signed
    p = bundle(tmp_path / "z.zip", saves={"AAAA/game.bin": blob(1)}, keys="zero")
    assert read(p).resign is None


def test_a_save_no_recipe_matches_is_skipped(tmp_path):
    saves = {"AAAA/game.bin": blob(1), "BBBB/other.bin": b"o" * 10, "CCCC/game.bin": b"s" * 5}
    rep = read(bundle(tmp_path / "r.zip", saves=saves))
    v = {s: (verdict, why) for s, verdict, why in rep.resign.saves}
    assert v["AAAA"][0] == R.RESIGNED
    assert v["BBBB"] == (R.SKIPPED, "no recipe matches its files")
    assert v["CCCC"] == (R.SKIPPED, "game.bin is 5 bytes, not 4096")
    names = {e.name for e in rep.entries}
    assert not any("/BBBB/" in n or "/CCCC/" in n for n in names)
    lines = rep.resign.lines()
    assert lines[-1] == R.SAID_WITHOUT
    assert "BBBB: %s (no recipe matches its files)" % R.SAID_SKIPPED in lines
    # nothing left to bring in: the game refuses the report
    p = bundle(tmp_path / "n.zip", saves={"BBBB/other.bin": b"o"})
    refused(p, "None of these saves can be re-signed")
    p = bundle(tmp_path / "u.zip", saves={"AAAA/game.bin": blob(1)})
    refused(p, "None of these saves", cfg(signing="", signed=[]))
    rep = read(p, cfg(signing="none", signed=[]))
    assert rep.resign.saves == [("AAAA", R.KEPT, "")]


@pytest.mark.parametrize(
    "kw, match",
    [
        (dict(kind="saves"), 'not a bug report \\(kind "saves"\\)'),
        (dict(format=2), "newer build"),
        (dict(tid="4541005b"), "another game \\(title 4541005b\\)"),
    ],
)
def test_manifest_refusals(tmp_path, kw, match):
    refused(bundle(tmp_path / "r.zip", **kw), match)


def test_chain_and_pad_refusals(tmp_path):
    with zipfile.ZipFile(tmp_path / "n.zip", "w") as z:
        z.writestr("pad/1-run.pad", PAD)
    refused(str(tmp_path / "n.zip"), "no xbr-report.toml")
    # a chain outside pad/
    with zipfile.ZipFile(tmp_path / "o.zip", "w") as z:
        z.writestr("xbr-report.toml", manifest(0, 0, chain=["run.pad"]))
        z.writestr("run.pad", PAD)
    refused(str(tmp_path / "o.zip"), "chain names a recording it does not hold \\(run.pad\\)")
    with zipfile.ZipFile(tmp_path / "d.zip", "w") as z:
        z.writestr("xbr-report.toml", manifest(0, 0, chain=["pad/1-run.pad"] * 2))
        z.writestr("pad/1-run.pad", PAD)
    refused(str(tmp_path / "d.zip"), "names pad/1-run.pad twice")
    p = bundle(tmp_path / "x.zip", extra=[("pad/2-more.pad", b"f1:a\n")])
    refused(p, "which its chain does not name")
    p = bundle(tmp_path / "t.zip", extra=[("pad/notes.txt", b"x")])
    refused(p, "not a recording")
    p = bundle(tmp_path / "s.zip", extra=[("hdd/UDATA/4541005b/A/x", b"x")])
    refused(p, "outside the game's saves")
    other = PAD.replace("4d530065", "4541005b")
    p = bundle(tmp_path / "g.zip", pads={"pad/1-run.pad": other})
    refused(p, "^run.pad: a recording of")
    # a file count that does not match the manifest
    with zipfile.ZipFile(tmp_path / "c.zip", "w") as z:
        z.writestr("xbr-report.toml", manifest(1, 3))
        z.writestr("pad/1-run.pad", PAD)
    refused(str(tmp_path / "c.zip"), "incomplete")


def test_manifest_parser_edges():
    m = R.report_manifest_parse(manifest(0, 0, chain=["pad/a.pad", "pad/b.pad"]).encode())
    assert m.chain == ["pad/a.pad", "pad/b.pad"] and m.host_os == "windows"
    with pytest.raises(R.ReportError, match="more than 8"):
        R.report_manifest_parse(manifest(0, 0, chain=["pad/%d.pad" % i for i in range(9)]).encode())
    with pytest.raises(R.ReportError, match="not a list"):
        R.report_manifest_parse(manifest(0, 0).replace("chain = [", "chain = (").encode())
    with pytest.raises(R.ReportError, match="no chain"):
        R.report_manifest_parse(manifest(0, 0, chain=[]).encode())
    with pytest.raises(R.ReportError, match="required key missing"):
        R.report_manifest_parse(manifest(0, 0).replace("keys", "# keys").encode())
    # lines end at "\n" only, as in C: a lone "\r" leaves text after a value
    with pytest.raises(R.ReportError, match="cannot read"):
        R.report_manifest_parse(manifest(0, 0).replace('"\nchain', '"\rchain').encode())
    assert R.report_pad_file("pad/12-boss.pad") == "boss.pad"
    assert R.report_pad_file("pad/12-") == "12-"


# ---- inspect and replay ----


def test_inspect(tmp_path):
    out = []
    p = bundle(tmp_path / "r.zip", saves={"AAAA/game.bin": blob(1)})
    assert R.inspect_report(p, TID, "Test Game", cfg(), out.append) == 0
    text = "\n".join(out)
    assert "falls through the floor" in text and "requires: mods.debug_menu.enable" in text
    assert "actions: debug_menu.open" in text and "AAAA: re-signed" in text
    assert "replay:    plays (3 step(s)" in text
    pad = tmp_path / "x.pad"
    pad.write_text(BOOT)
    out = []
    assert R.inspect_pad(str(pad), TID, "Test Game", out.append) == 0
    assert "plays from boot" in out[-1]


@pytest.mark.parametrize("key", ["render.ao", "mods.debug_menu.god_mode", "mods.x.y.enable"])
def test_replay_requires_only_mod_switches(tmp_path, key):
    bad = PAD.replace("mods.debug_menu.enable", key)
    rep = read(bundle(tmp_path / "r.zip", pads={"pad/1-run.pad": bad}))
    with pytest.raises(R.ReportError, match="needs %s on .*a mod's switch" % key):
        R.chain_segments(rep, TID, "Test Game")


@pytest.mark.parametrize("key", ["mods.debug_menu.enable", "mods.debug_menu"])
def test_replay_turns_on_both_switch_lines(tmp_path, key):
    """Either form turns on the mod: its switch and its enable setting, the
    two xbox_mod_enabled needs."""
    pad = PAD.replace("mods.debug_menu.enable", key)
    rep = read(bundle(tmp_path / "r.zip", pads={"pad/1-run.pad": pad}))
    segs = R.chain_segments(rep, TID, "Test Game")
    assert R.required_mods(segs) == ["debug_menu"]
    text = R.config_text(segs)
    assert "\ndebug_menu = true\n" in text and '\n"debug_menu.enable" = "on"\n' in text
    assert "god_mode" not in text


def test_confirm_actions_at_a_terminal(monkeypatch):
    seg = types.SimpleNamespace(actions=["debug_menu.open"])
    tty = io.StringIO("")
    tty.isatty = lambda: True
    monkeypatch.setattr("sys.stdin", tty)
    out = []
    R.confirm_actions([seg], False, out.append, ask=lambda q: "y")
    assert "debug_menu.open" in out[0]
    with pytest.raises(R.ReportError, match="not confirmed"):
        R.confirm_actions([seg], False, out.append, ask=lambda q: "n")
    R.confirm_actions([types.SimpleNamespace(actions=[])], False, out.append, ask=None)


def test_replay_dry_path(tmp_path, monkeypatch):
    """Everything up to the game's launch: the run dir, the env, the run's
    config and the actions' confirmation."""
    root = tmp_path / "game"
    (root / "game_files").mkdir(parents=True)
    pads = {"pad/1-to-title.pad": BOOT, "pad/2-run.pad": PAD}
    p = bundle(tmp_path / "r.zip", saves={"AAAA/game.bin": blob(1)}, pads=pads)
    G = types.SimpleNamespace(
        root=str(root),
        game_files=str(root / "game_files"),
        name="Test Game",
        m={"xbe": {"title_id": TID}, "bench": {"crash_tag": "[CRASH]"}},
    )
    seen = {}

    def fake_local(G, a, run_dir, env, nsegs, out):
        seen.update(env=env, run_dir=run_dir, nsegs=nsegs)
        seen["config"] = open(os.path.join(run_dir, "config.toml"), encoding="utf-8").read()
        seen["save"] = open(
            os.path.join(run_dir, "hdd", "UDATA", T, "AAAA", "game.bin"), "rb"
        ).read()
        return 0

    monkeypatch.setattr(R, "_replay_local", fake_local)
    a = types.SimpleNamespace(
        zip=p, det=False, trace="input", keep=False, bench=False, confirm_actions=False
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    with pytest.raises(R.ReportError, match="--confirm-actions"):
        R.replay(G, a, cfg(), print)
    a.confirm_actions = True
    out = []
    assert R.replay(G, a, cfg(), out.append) == 0
    env, run_dir = seen["env"], seen["run_dir"]
    assert run_dir.startswith(str(root / "runs" / "report"))
    pad = os.path.join(run_dir, "pad")
    assert env["RECOMP_PAD_SCRIPT"] == "@%s/1.pad;@%s/2.pad;" % (pad, pad)
    assert seen["nsegs"] == 2
    assert env["RECOMP_HDD_DIR"] == env["RECOMP_SAVE_DIR"] == os.path.join(run_dir, "hdd")
    assert env["RECOMP_DEBUG"] == "pad_quit" and env["RECOMP_TRACE"] == "input"
    assert env["RECOMP_CONFIG"] == os.path.join(run_dir, "config.toml")
    # The harness's log level, so a player-quiet build still prints the
    # [PADREC] play ... ended line the verdict reads.
    assert env["RECOMP_LOG"] == "info" and env["RECOMP_LOG_KERNEL_FILE"] == "1"
    assert env["RECOMP_LOG_MAX_MB"] == "0"
    assert '"debug_menu.enable" = "on"' in seen["config"]
    assert "debug_menu = true" in seen["config"]
    assert "the run's config.toml turns on: debug_menu" in out
    assert (
        seen["save"][1000:1020] == hmac.new(bytes(16), seen["save"][:1000], hashlib.sha1).digest()
    )
    assert any("debug_menu.open" in x for x in out)
    # the copies go after the run unless --keep; the run dir stays
    assert not os.path.exists(pad) and os.path.isdir(run_dir)


def _game(tmp_path):
    root = tmp_path / "game"
    (root / "game_files").mkdir(parents=True)
    return types.SimpleNamespace(
        root=str(root),
        game_files=str(root / "game_files"),
        name="Test Game",
        m={"xbe": {"title_id": TID}, "bench": {"crash_tag": "[CRASH]"}},
    )


def test_replay_semicolon_name_and_uppercase_tid(tmp_path, monkeypatch):
    """A recording named "boss;fight" plays as <pos>.pad (RECOMP_PAD_SCRIPT
    splits on ";"), and saves under an uppercase title folder land in the
    game's own spelling. The keys match, so no re-sign runs."""
    G = _game(tmp_path)
    pads = {"pad/1-to-title.pad": BOOT, "pad/2-boss;fight.pad": PAD}
    save = blob(2, key=bytes(16))
    p = bundle(
        tmp_path / "r.zip",
        saves={"AAAA/game.bin": save},
        pads=pads,
        keys=R.KEYS_HERE,
        tdir=T.upper(),
    )
    rep = read(p)
    assert rep.resign is None
    seen = {}

    def fake_local(G, a, run_dir, env, nsegs, out):
        seen["env"] = env
        seen["pads"] = sorted(os.listdir(os.path.join(run_dir, "pad")))
        seen["save"] = open(
            os.path.join(run_dir, "hdd", "UDATA", T, "AAAA", "game.bin"), "rb"
        ).read()
        return 0

    monkeypatch.setattr(R, "_replay_local", fake_local)
    a = types.SimpleNamespace(
        zip=p, det=False, trace="", keep=False, bench=False, confirm_actions=True
    )
    assert R.replay(G, a, cfg(), lambda x: None) == 0
    assert seen["pads"] == ["1.pad", "2.pad"]
    chain = seen["env"]["RECOMP_PAD_SCRIPT"]
    assert chain.count(";") == 2 and chain.endswith("/2.pad;")
    assert seen["save"] == save


def test_run_dirs_never_clash(tmp_path):
    G = _game(tmp_path)
    a = R.use_run_dir(G, "20261107-120000")
    b = R.use_run_dir(G, "20261107-120000")
    assert a != b and b.endswith("20261107-120000-2")


def test_use_hdd_split(tmp_path):
    d = tmp_path / "hdd"
    (d / "UDATA").mkdir(parents=True)
    os.chmod(d / "UDATA", 0o555)
    env = {}
    assert golden_run.use_hdd(env, str(d)) == str(d)
    assert env == {"RECOMP_HDD_DIR": str(d), "RECOMP_SAVE_DIR": str(d)}
    assert os.access(d / "UDATA", os.W_OK)


def test_end_verdict(tmp_path):
    (tmp_path / "game-stdio.log").write_text(
        "  PAD: a chain of recordings from RECOMP_PAD_SCRIPT\n"
        "[PADREC] play run (1/1): 3 step(s), 0 anchor(s), poll clock from 0\n"
        "[PADREC] play run ended (poll 120)\n"
    )
    (tmp_path / "exit-code").write_text("0\n")
    out = []
    assert R.end_verdict(str(tmp_path), "[CRASH]", out.append) == 0
    assert out[-1] == "end: exit 0, the chain played to its end"
    (tmp_path / "exit-code").write_text("124\n")
    assert R.end_verdict(str(tmp_path), "[CRASH]", out.append) == 1
    with open(tmp_path / "game-stdio.log", "a", encoding="utf-8") as f:
        f.write("[CRASH] access violation\n")
    assert R.end_verdict(str(tmp_path), "[CRASH]", out.append) == 1
    assert out[-1].startswith("end: FAIL crashed")


def test_end_verdict_needs_the_last_segment(tmp_path):
    """Only the setup ended, then exit 0: not the chain's end."""
    log = tmp_path / "game-stdio.log"
    log.write_text(
        "[PADREC] play 1 (1/2): 7 step(s), 0 anchor(s), flip clock from 0\n"
        "[PADREC] play 1 ended (flip 540); the next segment starts\n"
        "[PADREC] play 2 (2/2): 3 step(s), 0 anchor(s), poll clock from 543\n"
    )
    (tmp_path / "exit-code").write_text("0\n")
    out = []
    assert R.end_verdict(str(tmp_path), "[CRASH]", out.append, 2) == 1
    assert out[-1] == "end: exit 0"
    with open(log, "a", encoding="utf-8") as f:
        f.write("[PADREC] play boss;fight ended (poll 120)\n")
    assert R.end_verdict(str(tmp_path), "[CRASH]", out.append, 2) == 0
    assert out[-1] == "end: exit 0, the chain played to its end"


def test_terminal_text_is_cleaned(tmp_path):
    p = bundle(tmp_path / "r.zip", extra=[("a\x1b[31mb", b"x")])
    with pytest.raises(R.ReportError) as e:
        read(p)
    assert "\x1b" not in str(e.value)
    assert R.shown_text("a\x1b[2Jb\x9b") == "a?[2Jb?"
