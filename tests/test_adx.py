"""adx.py: CRI ADX detection and the notice, on synthetic XBEs (never a
dump).

  uv run pytest tests/test_adx.py
"""

import struct

from test_xbe import SECTIONS_AT, image

from xboxrecomp_cli import adx, xbe

ERRORS = (
    b"1060102: Internal Error: adxm_goto_mwidle_border\0"
    b"02100903: Timeout Error: adxm_destroy_thrd (mwidle)\0"
)


def scan(data):
    return adx.scan(lambda off, n: data[off : off + n])


def test_adxm_strings_and_sofdec_sections():
    data = image(
        [
            (".text", 0x6, b"\x90" * 32),
            (".rdata", 0x0, b"\0" * 8 + ERRORS),
            ("PSFD_I", 0x6, b"\x90" * 8),
            ("PSGSFD00", 0x6, b"\x90" * 8),
            ("PSXSFD", 0x6, b"\x90" * 8),
        ]
    )
    f = scan(data)
    assert f.adxm == ["adxm_destroy_thrd", "adxm_goto_mwidle_border"]
    assert f.sofdec == ["PSFD_I", "PSGSFD00"]
    assert f.truncated == [] and adx.found(f)
    assert adx.record(f)["cri_adx"] is True
    assert adx.describe(f) == (
        "CRI ADX: found: adxm_ strings (adxm_destroy_thrd, adxm_goto_mwidle_border) "
        "and Sofdec sections (PSFD_I, PSGSFD00)"
    )


def test_nothing_in_a_title_without_cri():
    # adxt_ (the ADX stream player) alone is not the manager whose lock
    # matters, and DOLBY/XMV are other middleware.
    f = scan(image([(".text", 0x6, b"\x90" * 32), (".rdata", 0, b"adxt_x\0"), ("XMV", 0x6, b"")]))
    assert not adx.found(f)
    assert adx.describe(f) == "CRI ADX: not found"
    assert adx.record(f) == {
        "cri_adx": False,
        "adxm_strings": [],
        "sofdec_sections": [],
        "truncated_sections": [],
    }


def test_a_truncated_dump_is_named():
    data = image([(".text", 0x6, b"\x90" * 32), (".rdata", 0, b"\0" * 64 + ERRORS)])
    f = scan(data[: len(data) - 40])
    assert f.truncated == [".rdata"]
    assert "truncated sections: .rdata" in adx.describe(f)


def test_a_corrupt_raw_size_reads_no_more_than_the_file():
    data = bytearray(image([(".text", 0x6, b"\x90" * 32), (".rdata", 0, ERRORS)]))
    struct.pack_into("<I", data, SECTIONS_AT + xbe.SECTION_LEN + 0x10, 0xFFFFFFF0)
    asked = []

    def read(off, n):
        asked.append(n)
        return bytes(data[off : off + n])

    f = adx.scan(read)
    assert max(asked) <= max(adx.CHUNK, 0x10000)
    assert f.truncated == [".rdata"]
    assert f.adxm == ["adxm_destroy_thrd", "adxm_goto_mwidle_border"]


def test_a_name_across_two_pieces_is_read_whole(monkeypatch):
    monkeypatch.setattr(adx, "CHUNK", 16)
    monkeypatch.setattr(adx, "OVERLAP", 32)
    for pad in range(16):
        f = scan(image([(".rdata", 0, b"\0" * pad + b"x adxm_goto_mwidle_border\0" + b"\0" * 40)]))
        assert f.adxm == ["adxm_goto_mwidle_border"], pad
        assert f.truncated == []


def test_defaults_rows():
    am = '#define RECOMP_ENV_GAME_DEFAULTS(D) \\\n    D(GUEST_LOCK, "1") \\\n    D(GUEST_SCHED, "1")\n'
    assert adx.defaults_rows(am) == {"GUEST_LOCK", "GUEST_SCHED"}
    assert adx.defaults_rows('D( GUEST_LOCK ,"0")') == {"GUEST_LOCK"}
    # Another key, or the name in prose, is not a row.
    assert adx.defaults_rows('D(DISPATCH_GATE, "1") /* GUEST_LOCK is off */') == set()
    assert adx.defaults_rows(adx.HEADER_TEXT) == set(adx.ROWS)


def test_notice_is_the_measured_text():
    f = adx.Found(["adxm_goto_mwidle_border"], [], [])
    lines = adx.notice(f, "")
    text = " ".join(" ".join(lines).split())
    assert lines[0] == "CRI ADX: found: adxm_ strings (adxm_goto_mwidle_border)"
    assert "      RECOMP_GUEST_LOCK=1 RECOMP_DEBUG=guest_sched=1" in lines
    for want in (
        "This game uses CRI ADX streaming. If it freezes at boot, in a menu or at a load "
        "(the picture stops while the sound may keep looping), try:",
        "Keep RECOMP_GUEST_CPUS at the game's default (do not set all).",
        "Go back to RECOMP_GUEST_LOCK=1 without guest_sched, or to the lock off, whichever works.",
        "Do not use RECOMP_GUEST_LOCK=1 alone as a first try. It hung at boot on two of "
        "four ADX titles.",
        'D(GUEST_LOCK, "1") and D(GUEST_SCHED, "1") in RECOMP_ENV_GAME_DEFAULTS '
        "(src/env/recomp_env_game.h ([game] env_header))",
        "[pipeline] adx_notice = false",
    ):
        assert want in text, want
    assert all(len(x) <= 78 for x in lines)
    text = " ".join(" ".join(adx.notice(f, "src/env/g.h")).split())
    assert 'D(GUEST_SCHED, "1") in RECOMP_ENV_GAME_DEFAULTS (src/env/g.h)' in text


def test_a_long_finding_is_wrapped():
    # BLiNX 2's finding runs past 120 columns on one line.
    f = adx.Found(
        ["adxm_destroy_thrd", "adxm_goto_mwidle_border"],
        ["PSFD_I", "PSFD_B", "PSFD_P", "PSFD00", "PSGSFD01", "PSGSFD02", "PSGSFD03"],
        [".rdata", "PSFD00"],
    )
    for lines in (adx.finding(f), adx.notice(f, "")):
        assert all(len(x) <= 78 for x in lines), lines
    lines = adx.finding(f)
    assert len(lines) > 1 and all(x.startswith("  ") for x in lines[1:])
    assert " ".join(" ".join(lines).split()) == adx.describe(f)


def test_toolkit_gap():
    assert adx.toolkit_gap(None) == "the toolkit has no recomp_env table"
    assert adx.toolkit_gap("X(GUEST_LOCK, CONFIG, ...)") == (
        "the toolkit's recomp_env table has no GUEST_SCHED row"
    )
    assert adx.toolkit_gap("X(GUEST_LOCK, ...)\nX(GUEST_SCHED, ...)") == ""
