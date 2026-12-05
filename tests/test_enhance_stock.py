"""xbr enhance textures stock: the version 7 pack (FLAG_ASTC), the TGA the
encoder reads and writes, which of a game's DXT textures go in and under what
key, and one texture through a stand-in astcenc. No test reads game files or
runs the real encoder.

  uv run pytest tests/test_enhance_stock.py
"""

import os
import struct
import sys
import textwrap

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_enhance import dds_file, dxt1_blocks  # noqa: E402

from xboxrecomp_cli import fetch  # noqa: E402
from xboxrecomp_cli.enhance import dds, inventory, pack, stock  # noqa: E402
from xboxrecomp_cli.enhance.sources import LooseSource  # noqa: E402


def astc_entry(h, w, ht, levels, side, **kw):
    e = pack.PackEntry(h, w, ht, bytes(pack.payload_bytes(w, ht, levels, flags_of(side))), levels)
    e.astc = side
    for k, v in kw.items():
        setattr(e, k, v)
    return e


def flags_of(side):
    return pack.FLAG_ASTC | pack.ASTC_SIDES.index(side) << pack.ASTC_SHIFT


def test_astc_sizes_match_the_toolkit():
    # The vectors of the toolkit's tests/tex_pack (test_v7).
    assert pack.payload_bytes(10, 6, 1, flags_of(6)) == 2 * 16
    assert pack.payload_bytes(16, 16, 5, flags_of(4)) == (16 + 4 + 1 + 1 + 1) * 16
    assert pack.payload_bytes(13, 7, 2, flags_of(8)) == (2 + 1) * 16


def test_v7_round_trip(tmp_path):
    p = str(tmp_path / "s.pack")
    pack.write(
        p,
        [astc_entry(0x30, 10, 6, 2, 6), astc_entry(0x10, 16, 16, 5, 4, kind=pack.KIND_WORLD)],
        1,
        version=pack.VERSION_ASTC,
    )
    version, _, _, _, rows = pack.read_index(p)
    assert version == 7
    assert [(r[0], r[4]) for r in rows] == [
        (0x10, pack.KIND_WORLD | pack.FLAG_ASTC),
        (0x30, pack.FLAG_ASTC | 2 << pack.ASTC_SHIFT),
    ]
    assert pack.read_header(p) == (2, 1)


def test_v7_refusals(tmp_path):
    p = str(tmp_path / "s.pack")
    with pytest.raises(ValueError, match="version 7"):
        pack.write(p, [astc_entry(1, 8, 8, 1, 4)], 1, version=pack.VERSION_BLEND)
    with pytest.raises(ValueError, match="two block formats"):
        pack.write(p, [astc_entry(1, 8, 8, 1, 4, bc1=True)], 1, version=pack.VERSION_ASTC)
    with pytest.raises(ValueError, match="not a footprint"):
        e = astc_entry(1, 8, 8, 1, 4)
        e.astc = 7
        pack.write(p, [e], 1, version=pack.VERSION_ASTC)
    # A reader's refusals, on a file written by hand.
    head = pack.HEADER.pack(pack.MAGIC, 7, 1, 1, pack.HEADER.size, 0)
    rec = pack.ENTRY.pack(1, 8, 8, 1, 2 << pack.ASTC_SHIFT, pack.HEADER.size + pack.ENTRY.size)
    with open(p, "wb") as f:
        f.write(head + rec + bytes(64))
    with pytest.raises(ValueError, match="without FLAG_ASTC"):
        pack.read_index(p)


def test_tga_round_trip_and_astcencs_bottom_up_rle():
    rgba = bytes(range(2 * 3 * 4))
    w, h, back = stock.tga_rgba(stock.tga_bytes(2, 3, rgba))
    assert (w, h, back) == (2, 3, rgba)
    # Two rows bottom up, run-length: a run of two red, then two raw texels.
    head = struct.pack("<BBBHHBHHHHBB", 0, 0, 10, 0, 0, 0, 0, 0, 2, 2, 32, 0x08)
    body = bytes([0x81, 0, 0, 255, 255, 0x01, 255, 0, 0, 255, 0, 255, 0, 255])
    w, h, back = stock.tga_rgba(head + body)
    red, blue, green = b"\xff\x00\x00\xff", b"\x00\x00\xff\xff", b"\x00\xff\x00\xff"
    assert back == blue + green + red + red


def test_error_of():
    a = bytes([10, 10, 10, 255] * 4)
    b = bytes([10, 10, 10, 255] * 3 + [40, 10, 10, 255])
    mae, bad = stock.error_of(a, b)
    assert mae == pytest.approx(30 / 16) and bad == 25.0


def game(tmp_path, files):
    root = tmp_path / "game"
    root.mkdir()
    for name, data in files.items():
        (root / name).write_bytes(data)
    return LooseSource(str(root), ["*.dds"])


def test_dxt_textures_keys_and_what_is_left_out(tmp_path):
    chain = dxt1_blocks(8, 8) + dxt1_blocks(4, 4, 1) + dxt1_blocks(2, 2, 2)
    src = game(
        tmp_path,
        {
            "a.dds": dds_file(8, 8, b"DXT1", chain, mips=3),
            "b.dds": dds_file(8, 8, b"DXT1", dxt1_blocks(8, 8, 3)),
            # The same level 0 as a.dds in one level: a's chain wins the key.
            "c.dds": dds_file(8, 8, b"DXT1", dxt1_blocks(8, 8)),
            # Not powers of two: the load resizes it, level 0 is not the file's.
            "d.dds": dds_file(12, 8, b"DXT1", dxt1_blocks(12, 8)),
        },
    )
    tex, skipped = stock.dxt_textures([src])
    a = inventory.candidates("loose", "a.dds", dds_file(8, 8, b"DXT1", chain, mips=3))[0]
    assert a.top_key and a.top_key != a.hashes[-1][1]
    assert set(tex) == {
        a.top_key,
        inventory.candidates("loose", "b.dds", src.read(src.entries[1]))[0].hashes[0][1],
    }
    assert tex[a.top_key].name == "a.dds" and tex[a.top_key].levels == 3
    assert len(tex[a.top_key].data) == 32 + 8 + 8
    assert [n for n, _ in skipped] == ["d.dds"]


FAKE = textwrap.dedent(
    """\
    #!{py}
    # A stand-in astcenc: -cl writes a header and zero blocks of the asked
    # footprint; -dl writes the TGA of mid-grey it "decodes".
    import struct, sys
    def tga_size(p):
        d = open(p, "rb").read()
        return struct.unpack_from("<HH", d, 12)
    if sys.argv[1] == "-cl":
        w, h = tga_size(sys.argv[2])
        bx, by = (int(x) for x in sys.argv[4].split("x"))
        n = -(-w // bx) * -(-h // by)
        open(sys.argv[3], "wb").write(
            bytes([0x13, 0xAB, 0xA1, 0x5C, bx, by, 1]) + w.to_bytes(3, "little")
            + h.to_bytes(3, "little") + (1).to_bytes(3, "little") + bytes(16 * n))
        open(sys.argv[3] + ".size", "w").write("%d %d" % (w, h))
    else:
        w, h = (int(x) for x in open(sys.argv[2] + ".size").read().split())
        head = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, w, h, 32, 0x28)
        open(sys.argv[3], "wb").write(head + bytes([128, 128, 128, 255]) * (w * h))
    """
)


@pytest.mark.skipif(os.name == "nt", reason="the stand-in encoder is a script")
def test_encode_texture_through_a_stand_in(tmp_path):
    exe = tmp_path / "astcenc"
    exe.write_text(FAKE.format(py=sys.executable))
    exe.chmod(0o755)
    chain = dxt1_blocks(8, 8) + dxt1_blocks(4, 4, 1) + dxt1_blocks(2, 2, 2)
    task = ("00000000000000AA", b"DXT1", 8, 8, 3, chain, 6, "medium", str(exe), str(tmp_path), True)
    key, payload, mae, bad, _ = stock.encode_texture(task)
    assert key == "00000000000000AA"
    assert len(payload) == pack.payload_bytes(8, 8, 3, flags_of(6)) == (4 + 1 + 1) * 16
    # Level 0 is red (index 0) against grey: off by 127, 128 and 0 or 127.
    red = dds.decode_level(b"DXT1", 8, 8, dxt1_blocks(8, 8), nv2a=True)
    assert red[:4] == b"\xff\x00\x00\xff"
    assert mae == pytest.approx((127 + 128 + 128 + 0) / 4) and bad == 100.0
    assert [n for n in os.listdir(tmp_path) if not n.endswith(".size")] == ["astcenc"]


def test_fetch_astcenc_is_pinned(tmp_path, monkeypatch):
    calls = []

    def download(url, dest, sha, size=None, timeout=None):
        calls.append((url, sha, size))
        open(dest, "wb").close()

    def extract(archive, dest, strip=1):
        os.makedirs(os.path.join(dest, "bin"))
        open(os.path.join(dest, "bin", "astcenc"), "wb").close()

    monkeypatch.setattr(fetch, "download", download)
    monkeypatch.setattr(fetch, "extract", extract)
    pins = {
        "astcenc": {
            "version": "9.9",
            "hosts": {
                "macos-arm64": {
                    "url": "https://x/a.zip",
                    "sha256": "ab",
                    "size": 3,
                    "binary": "astcenc",
                }
            },
        }
    }
    exe = stock.fetch_astcenc(pins, str(tmp_path), "macos-arm64")
    assert exe == os.path.join(str(tmp_path), "astcenc-9.9", "bin", "astcenc")
    assert calls == [("https://x/a.zip", "ab", 3)]
    # Once there, nothing is fetched again.
    assert stock.fetch_astcenc(pins, str(tmp_path), "macos-arm64") == exe and len(calls) == 1


def test_the_pins_name_every_android_host():
    from xboxrecomp_cli.android import sdk

    pins = sdk.load_pins()
    for key in sdk.HOSTS:
        h = pins["astcenc"]["hosts"][key]
        assert h["url"].startswith(
            "https://github.com/ARM-software/astc-encoder/releases/download/"
        )
        assert len(h["sha256"]) == 64 and h["binary"]


def test_the_cache_is_not_offered_as_an_hd_pack():
    # The runtime menu lists *.pack (any case) in the textures folder as
    # textures.pack choices; the stock cache must not be one of them, and
    # layout.py refuses it by name instead of by extension.
    from xboxrecomp_cli import layout

    assert not stock.PACK_NAME.lower().endswith(".pack")
    assert stock.PACK_NAME in layout.REFUSED_NAMES
    assert "textures-stock.toml" in layout.REFUSED_NAMES


def test_out_refuses_a_pack_name(tmp_path):
    from xboxrecomp_cli.host import CliError

    assert stock.out_path(str(tmp_path), None) == os.path.join(
        str(tmp_path), "dist", "enhance", "textures", stock.PACK_NAME
    )
    assert stock.out_path(str(tmp_path), "x/mine.xrtp").endswith("mine.xrtp")
    with pytest.raises(CliError, match="not named"):
        stock.out_path(str(tmp_path), "textures/stock.PACK")
