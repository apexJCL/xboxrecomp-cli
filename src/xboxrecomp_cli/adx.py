"""CRI ADX in an XBE, and what to try when the port of such a title hangs.

CRI's ADX manager (adxm_*) keeps its threads apart by priority and
SuspendThread alone: its lock raises the holder to time critical and
suspends the helper threads, which on the console's one CPU stops them. On
several host cores they keep running, the handshake races, and the port
hangs or starves its audio unless the guest CPU lock is on, and on some
titles the guest scheduler too. `new` and `analyze` look for it: the
manager's error strings (adxm_goto_mwidle_border, adxm_destroy_thrd) in any
section, and Sofdec's sections (PSGSFD00 and its kin, PSFD_* in some
builds), since Sofdec plays its movies' audio through ADX.

`new` gives an ADX title the two defaults; `analyze` records what it found
in the analysis output and, for a game whose defaults have neither, prints
the notice. It never edits a game's defaults.
"""

import re
import textwrap
from collections import namedtuple

from . import xbe

ADXM = re.compile(rb"adxm_[a-z_]+")
SOFDEC_PREFIXES = ("PSGSFD", "PSFD")
# The game defaults the notice is about, as RECOMP_ENV_GAME_DEFAULTS rows.
ROWS = ("GUEST_LOCK", "GUEST_SCHED")
OUTPUT = "middleware.json"
# How much of a section scan reads at a time, and how far back each piece
# starts so a name split across two is read whole (the names are short).
CHUNK = 1 << 22
OVERLAP = 256

Found = namedtuple("Found", "adxm sofdec truncated")


def found(f):
    return bool(f.adxm or f.sofdec)


def scan(read):
    """Found(adxm names, Sofdec section names, truncated section names) in
    the XBE read(off, n) gives bytes of. Sections are read in CHUNK pieces,
    so a corrupt raw size reads no more than the file holds; a section
    shorter than its header says is scanned as far as the file goes and
    named in truncated."""
    head = xbe.headers(read)
    names, sofdec, short = set(), [], []
    for s in xbe.sections(head):
        if s.name.startswith(SOFDEC_PREFIXES):
            sofdec.append(s.name)
        pos, left, buf = s.raw_off, s.raw_size, b""
        while left:
            want = min(CHUNK, left)
            chunk = read(pos, want)
            buf += chunk
            pos, left = pos + len(chunk), left - len(chunk)
            end = len(chunk) < want or not left
            # A match that touches the end of a piece may go on in the
            # next one, which starts OVERLAP bytes back and finds it whole.
            names.update(
                m.group().decode("ascii") for m in ADXM.finditer(buf) if end or m.end() < len(buf)
            )
            if len(chunk) < want:
                short.append(s.name)
                break
            buf = buf[-OVERLAP:]
    return Found(sorted(names), sofdec, short)


def scan_file(path):
    with open(path, "rb") as f:

        def read(off, n):
            f.seek(off)
            return f.read(n)

        return scan(read)


def record(f):
    """The analysis output's entry."""
    return {
        "cri_adx": found(f),
        "adxm_strings": f.adxm,
        "sofdec_sections": f.sofdec,
        "truncated_sections": f.truncated,
    }


def describe(f):
    """'CRI ADX: ...' for a summary line."""
    if not found(f):
        why = "not found"
    else:
        parts = []
        if f.adxm:
            parts.append("adxm_ strings (%s)" % ", ".join(f.adxm))
        if f.sofdec:
            parts.append("Sofdec sections (%s)" % ", ".join(f.sofdec))
        why = "found: " + " and ".join(parts)
    if f.truncated:
        why += "; truncated sections: %s" % ", ".join(f.truncated)
    return "CRI ADX: " + why


def finding(f):
    """describe(f) as lines of at most 78 columns, the rest indented."""
    return textwrap.wrap(
        describe(f), 78, subsequent_indent="  ", break_long_words=False, break_on_hyphens=False
    )


def defaults_rows(text):
    """The ROWS a game's env header gives a default (a D(KEY, ...) row).
    A plain text match: a row commented out or under #if 0 counts too, so
    a game that wrote one down and set it aside is not told again."""
    return {k for k in ROWS if re.search(r"\bD\(\s*%s\s*," % k, text)}


# The combination to suggest and the symptoms that point to it, measured
# over the guest lock x guest_sched x guest CPUs matrix on seven titles
# (four with ADX). Suggested only for a game with neither row: a game that
# gave either a default of its own has made its choice.
NOTICE = (
    "This game uses CRI ADX streaming. If it freezes at boot, in a menu or at a "
    "load (the picture stops while the sound may keep looping), try:",
    "",
    "    RECOMP_GUEST_LOCK=1 RECOMP_DEBUG=guest_sched=1",
    "",
    "Keep RECOMP_GUEST_CPUS at the game's default (do not set all). Check it with "
    "RECOMP_TRACE=pacing: the [PACING] guest cpu: ... longest wait and guest "
    "sched: ... valve N lines. If the valve count rises or [GUEST] ... has waited "
    "N ms lines appear, the game spins on its ADX worker, and the scheduler starves "
    "that worker. You may hear repeated audio fragments. Go back to "
    "RECOMP_GUEST_LOCK=1 without guest_sched, or to the lock off, whichever works.",
    "",
    "Do not use RECOMP_GUEST_LOCK=1 alone as a first try. It hung at boot on two "
    "of four ADX titles.",
)


def notice(f, header):
    """The lines analyze prints for an ADX title whose defaults (in header,
    the game's env header or '') have neither of ROWS."""
    where = header or "src/env/recomp_env_game.h ([game] env_header)"
    tail = (
        "Once a run passes, make it the game's own: %s in RECOMP_ENV_GAME_DEFAULTS "
        "(%s). A game that settled on another choice sets [pipeline] adx_notice = "
        "false in game.toml." % (" and ".join('D(%s, "1")' % k for k in ROWS), where)
    )
    out = finding(f)
    for para in NOTICE + ("", tail):
        if not para or para.startswith("    "):
            out.append(("  " + para) if para else "")
        else:
            out += textwrap.wrap(para, 76, initial_indent="  ", subsequent_indent="  ")
    return out


# What `new` writes for an ADX title: the header, its CMake wiring and its
# document.
ENV_HEADER = "src/env/recomp_env_game.h"
ENV_DOC = "docs/env.md"

HEADER_TEXT = """\
/*
 * recomp_env_game.h - this game's own environment rows, added to the
 * toolkit's table (xboxrecomp src/platform/recomp_env.h, which includes this
 * file when RECOMP_ENV_HAVE_GAME_KEYS is defined; CMakeLists.txt sets it on
 * the recomp_env target). Every key and default has a row in docs/env.md.
 */
#ifndef RECOMP_ENV_GAME_H
#define RECOMP_ENV_GAME_H

/* Toolkit keys this game changes the default of; an explicit variable still
 * wins (recomp_env.h, RECOMP_ENV_GAME_DEFAULTS; =0 is the A/B). `xbr new`
 * wrote them because the XBE links CRI ADX (adxm_ strings or Sofdec
 * sections).
 *
 * GUEST_LOCK: CRI's ADX manager keeps its threads apart by priority and
 * SuspendThread alone. Its lock raises the holder to time critical and
 * suspends the helper threads, which on the console's one CPU stops them.
 * On several host cores they keep running and the handshake races: the game
 * hangs (in the intro, on a loading screen) or starves its audio. The lock
 * runs one guest thread at a time, as the console did.
 *
 * GUEST_SCHED: the lock alone hands the CPU over first come, first served,
 * blind to the priorities the ADX lock relies on, and hung at boot on two of
 * four ADX titles measured. With guest_sched the guest CPU follows the
 * title's thread priorities and counts another thread's suspend.
 *
 * If RECOMP_TRACE=pacing shows the guest sched valve count rising, or
 * [GUEST] ... has waited N ms lines appear, the game spins on its ADX worker
 * and the scheduler starves it: try RECOMP_DEBUG=guest_sched=0, then
 * RECOMP_GUEST_LOCK=0, and keep whichever works. */
#define RECOMP_ENV_GAME_DEFAULTS(D) \\
    D(GUEST_LOCK, "1") \\
    D(GUEST_SCHED, "1")

#endif /* RECOMP_ENV_GAME_H */
"""

DOC_TEXT = """\
# Environment

The toolkit's `recomp_env` table is documented in the toolkit
(`src/platform/recomp_env.h`; `RECOMP_TRACE=help` and `RECOMP_DEBUG=help`
print it). This page lists the keys this game adds and the toolkit keys it
gives its own default, in `src/env/recomp_env_game.h`. A variable in the
environment always wins over these defaults.

| Key | Default here | Why |
|---|---|---|
| `RECOMP_GUEST_LOCK` | `1` (toolkit: off) | The XBE links CRI ADX, whose lock raises the holder to time critical and suspends its helper threads. On several host cores they keep running: a hang in the intro or on a loading screen, or starved audio. One guest thread runs guest code at a time, as on the console. `=0` is the A/B. |
| `guest_sched` (`RECOMP_DEBUG`) | `1` (toolkit: 0) | With the lock on, the guest CPU follows the title's thread priorities, which the ADX lock relies on; the lock alone hung at boot on two of four ADX titles. If the `RECOMP_TRACE=pacing` valve count rises or `[GUEST] ... has waited` lines appear, try `RECOMP_DEBUG=guest_sched=0`, then `RECOMP_GUEST_LOCK=0`. |
"""

CMAKE_ANCHOR = "add_subdirectory(${XBOXRECOMP_DIR} ${CMAKE_BINARY_DIR}/xboxrecomp)"
CMAKE_TEXT = (
    CMAKE_ANCHOR + "\n\n"
    "# This game's own environment rows (src/env/recomp_env_game.h), added to the\n"
    "# toolkit's table: recomp_env.h includes the header when the target defines\n"
    "# RECOMP_ENV_HAVE_GAME_KEYS, and every target that reads the table sees them.\n"
    "target_compile_definitions(recomp_env PUBLIC RECOMP_ENV_HAVE_GAME_KEYS)\n"
    "target_include_directories(recomp_env PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/src/env)"
)


def toolkit_gap(env_h):
    """Why the toolkit's env table (its recomp_env.h text, None when it has
    none) cannot take the defaults, or ''."""
    if env_h is None:
        return "the toolkit has no recomp_env table"
    missing = [k for k in ROWS if not re.search(r"\bX\(\s*%s\s*," % k, env_h)]
    if missing:
        return "the toolkit's recomp_env table has no %s row" % " or ".join(missing)
    return ""
