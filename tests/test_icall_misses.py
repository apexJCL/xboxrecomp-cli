"""bench.checks.icall_summary: a run's `[ICALL] Failed to resolve VA` lines
as one warning, every distinct address with its count, bad pointers marked.

  uv run pytest tests/test_icall_misses.py
"""

import os
import tempfile

from xboxrecomp_cli.bench import checks

LOG = """\
boot
[ICALL] Failed to resolve VA 0x00213BE4 (total calls: 10)
  Recent ICALL targets:
    [ 0] 0x00213A80
[ICALL] Failed to resolve VA 0x00000100 (total calls: 11)
[ICALL] Failed to resolve VA 0x00213BE4 (total calls: 12)
[ICALL] Failed to resolve VA 0xFFFFFF00 (total calls: 13)
"""


def _run_dir(text):
    d = tempfile.mkdtemp(prefix="icall-")
    if text is not None:
        with open(os.path.join(d, "game-stdio.log"), "w", encoding="utf-8") as f:
            f.write(text)
    return d


def test_every_distinct_address_with_its_count():
    d = _run_dir(LOG)
    log = os.path.join(d, "game-stdio.log")
    assert checks.icall_misses(log) == {0x213BE4: 2, 0x100: 1, 0xFFFFFF00: 1}
    assert checks.icall_summary(log) == (
        "icall: 3 unresolved VA(s): 0x00000100 x1 (not code), 0x00213BE4 x2, "
        "0xFFFFFF00 x1 (not code)"
    )


def test_long_lists_are_cut():
    text = "".join(
        "[ICALL] Failed to resolve VA 0x%08X (total calls: 1)\n" % (0x20000 + i) for i in range(10)
    )
    line = checks.icall_summary(os.path.join(_run_dir(text), "game-stdio.log"), limit=3)
    assert line.startswith("icall: 10 unresolved VA(s): 0x00020000 x1, ")
    assert line.endswith(" +7 more")


def test_report_is_silent_without_misses_or_log():
    said = []
    checks.report_icall(_run_dir("no misses\n"), out=said.append)
    checks.report_icall(_run_dir(None), out=said.append)
    assert said == []
    checks.report_icall(_run_dir(LOG), out=said.append)
    assert said == [
        "WARNING icall: 3 unresolved VA(s): 0x00000100 x1 (not code), 0x00213BE4 x2, "
        "0xFFFFFF00 x1 (not code)"
    ]
