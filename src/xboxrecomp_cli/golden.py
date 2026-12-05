#!/usr/bin/env python3
"""Golden-frame compare for RECOMP_DEBUG=d3d11_dump frames. Standard library only.

Run as `<game> golden <subcommand>` (the game's wrapper passes its
golden.json and frames dir from game.toml), or as
`python -m xboxrecomp_cli.golden [--golden-json J] [--golden-frames F]
[--game-root R] <subcommand>` (without them: the game.toml in the current
directory). Below, golden.json and frames/ are the game's.

  golden.py plan                  scenario<TAB>seconds<TAB>min_flips<TAB>env lines, for blinx2 bench
  golden.py frames SCEN           the dump indexes (NNNN) SCEN checks
  golden.py diff A B [TOL]                     per-channel stats for two images (BMP or PNG)
  golden.py check [--window K] [--log SCEN=LOG]... [--allow-enhance KEY=VALUE]...
                [--used FILE] [--host-os OS] SCEN=DIR...
                                  compare each scenario's dumped frames with
                                  analysis/golden/golden.json; exit 1 on a
                                  regression, 2 on a missing frame or reference.
                                  A run whose [ENHANCE] lines show a non-stock
                                  render.scale, display.aspect,
                                  display.overscan, present.pacing, the menu
                                  or stats strip on (menu.enabled,
                                  overlay.stats) or game key (game.toml
                                  golden.enhance_stock)
                                  FAILs unless that KEY=VALUE is allowed (an
                                  evaluation run, noted; record refuses the
                                  flag)
                                  --used FILE: per scenario, the images its
                                  verdict read, every frame's plain dump and
                                  the verdict (what a prune keeps)
                                  --host-os OS: the run host's OS, posix or
                                  windows (bench passes it on Windows only),
                                  for frames with a known_divergence there
  golden.py prune [--dry-run] [check options] SCEN=DIR...
                                  for a scenario that passes, remove the
                                  flip dumps the check did not read (plain
                                  dumps, verdict images and the window's best
                                  stay); bench golden does this on its own runs
  golden.py dumpat SCEN [--slack W] [--window K]
                                  the RECOMP_DEBUG=fb_dump_at= flip list that makes a
                                  run (Metal, CPU) dump SCEN's frames by flip
  golden.py anchors LOG           each anchor event's flip in a run's log
  golden.py pulls SCEN LOG [--window K]
                                  the flip_NNNNN.bmp files a check of SCEN
                                  reads, given the run's flip log
  golden.py run [SCEN...] [--backend metal|cpu|gles] [--secs S] [--exe PATH]
                [--out DIR] [--keep-frames] [--bmp-frames] [--lock-wait S] [VAR=val...]
                                  macOS: run the scenarios on this machine's
                                  build, headless and silent, under the Mac
                                  run lock, each stopped once its last
                                  checked frame is dumped, then check them
                                  (golden_run.py has the details)
  golden.py play SCEN --record FILE [--secs S] [--no-script] [--exe PATH]
                [--out DIR] [--lock-wait S] [VAR=val...]
                                  macOS: SCEN's boot (its env, its hdd seed
                                  copied, its pad_script unless --no-script)
                                  in a window, with sound, for a person to
                                  play; the pads' presses are recorded to
                                  FILE as a flip-timed pad_script
                                  (golden_run.py has the details)
  golden.py pad REC [--from F] [--to F] [--shift N]
                                  a pad_record file as the comma-joined
                                  pad_script a scenario's RECOMP_DEBUG takes
                                  (steps starting at flips [F, T), moved by N)
  golden.py refs                  name each frame whose reference PNG is
                                  missing, and a worktree that has it
                                  (exit 2 if any)
  golden.py record [--only NAME[,NAME]] SCEN=DIR...
                                  copy the chosen frames (or only the named
                                  ones, leaving the others' references) to
                                  analysis/golden/frames/<name>.png and write
                                  their hashes into golden.json; a frame
                                  with references (below) is left alone. An
                                  anchored frame also takes the run's anchor
                                  flip as its ref_flip (from the run's log)
  golden.py reference SCEN NAME LABEL DIR
                                  record DIR's dump of frame NAME as its
                                  reference LABEL (added, or replaced if
                                  LABEL exists), e.g. one camera view

DIR is a run's frame directory, holding the dumper's frame_NNNN.bmp files
(d3d11_dump: dump k is present 60k+1) or flip_NNNNN.bmp files
(fb_dump_at, named by flip; flip N is present N), or the PNGs the CLI
turns them into after a run (same names, .png; read first when both are
there). Dump k is looked up as frame_000k, else as flip 60k+1.

Skips. A scenario's (or frame's) "skip_backends" list, e.g. ["cpu"], with
"skip_why", leaves its frames unchecked on a run whose flip log shows that
backend (D3D11, METAL or GLES flip lines, else cpu): SKIP, which neither passes
nor fails. For a scenario whose timeline a slow backend cannot follow.
A run on that backend (golden run's stop, bench golden's dumpat, frames
and pulls with --backend) plans no dumps for those frames and does not
wait for them.

No reference. A frame with neither "sha256" nor "references" (added
before golden reference recorded it) is NOREF, which counts as
INCOMPLETE; the run still dumps it, so the reference can be recorded.

Masks. A frame's "masks" list ({"rect": [x, y, w, h], "why": ...}) takes
those pixels out of the compare: the run's pixels there are replaced by
the reference's, and a split frame leaves them out of its panel, overlay
and background. For a part of the screen that animates on a clock the
anchor does not follow (a pulsing button, a blinking prompt); keep each
rect to the pixels that differ. A mask may carry "presence": {"pixel_tol",
"max_bad_fraction", "max_channel_mae"}: its pixels may animate but must
stay that close to the reference (the thing is still there).

Event anchors. A frame may name an anchor, "anchor": {"event": E,
"ref_flip": R}, where the scenario's "anchors" define E as the first flip at
or after `after_flip` where the run's flip log (RECOMP_TRACE=flip lines
"[D3D11] flip N batches B" or "[METAL] flip N batches B") crosses into at
least `min_batches` (or at most `max_batches`) batches: this flip and the
next qualify, the one before does not. An anchor with "after": NAME
starts past the scenario's anchor NAME instead of (or as well as) a fixed
after_flip, so a run at another pace still finds its own screen (an input
script that waits on wall time puts an event at a lower flip on a slower
run). R is that flip in the reference run (a reference in
`references` may carry its own "anchor_flip"). With the run's log (--log, or
DIR/../game-stdio.log, or DIR.log) giving the run's anchor A, the frame is
checked at flip A + (60*dump + 1 - R): the same distance from the event as
the reference, so a run whose timeline starts a few presents early or late
is compared with the frame it means. That needs flip_NNNNN dumps; a run
with no flip dumps, no anchor in its log, or not the target flip is
INCOMPLETE (exit 2) for that frame, never compared at the plain dump. --window K (default 2) also
compares the flips within K of the target and prints the best one: a
diagnostic, the verdict is the target's. A frame whose content runs on a
clock the anchor does not follow (a menu's animated background) may set
"verdict_window": {"flips": K, "why": ...}: when the target is outside its limits,
the frame passes (CLOSE, the passing offset noted) if a flip within K of it
is within them, unless the target is off by pace_fail_bad (default 0.5) of
its pixels or more (a black or torn present stays FAIL). Split frames
ignore it. dumpat, pulls and golden run's stop point widen that frame's
range by K.

Pace. Some content follows wall time, not flips (the title's cloud movie),
so a run flipping at another rate lands elsewhere in it. The run's pace
(flips per wall second from its anchor to the target, from the "[GPU] flip
N T ms" lines) is compared with the reference run's over the same span (the
anchor's "ref_pace", or a reference's "pace"; written by record/reference).
Off by more than max_pace_diff (frame, scenario or compare; default 0.10),
an EXACT or in-limits frame still passes (CLOSE notes the mismatch); one
outside its limits is INCOMPLETE "pace mismatch (run X fps vs ref Y fps)",
not FAIL, unless every reference is off by pace_fail_bad (default 0.5) of
its pixels or more: a wrong screen at any pace, FAIL. No recorded pace, a
target not after the anchor, or max_pace_diff null is no check. The limit
is a ratio, but the harm is drift (span x ratio): a long span drifts
further at the same ratio, so set a frame's max_pace_diff to its span.

The verdict: exit 1 on any FAIL, else 2 on any INCOMPLETE (counts printed).

Known divergence. A frame that fails on one host for a filed bug may carry
"known_divergence": [{"host": "windows", "item": "<tracker item>", "why":
...}]. Checked with --host-os windows, it is compared as usual and reported
as KNOWN with its numbers and the item, never counted as a pass; other
hosts ignore the entry. Only an ordinary outside-limits compare reads
KNOWN: a size mismatch, a missing reference or a wrong screen (bad at or
past pace_fail_bad) stays FAIL. With nothing else wrong the verdict is
PASS-with-known (exit 0) and names each item; --used gives that scenario
verdict 3, so no prune removes its frames. A marked frame that passes is
KNOWN-NOW-PASSES, named in the verdict, so the entry is dropped once the
fix lands; an INCOMPLETE marked frame stays INCOMPLETE. A host other than
posix or windows is refused. The item ref is private: the public export
drops known_divergence entries.
Backend limits. A run on the OpenGL ES backend (its "[GLES] flip" lines)
is a third renderer next to the references, which Metal, D3D11 or the CPU
path recorded: its rasteriser rounds differently (another GPU and driver,
the 2z - w clip epilogue where it has no clip control), so each of its
limits is at least that backend's entry in compare's "backends" map, e.g.
"compare": {..., "backends": {"gles": {"pixel_tol": 24, "max_channel_mae":
3.0, "max_bad_fraction": 0.03}}}, over the frame's own and the defaults.
Without that map the CLI's BACKEND_LIMITS stand. A backend limit only ever
loosens; the other backends are unchanged.

golden.json names, per scenario, the frames to check (by dump index) and the
thresholds; it holds hashes and metrics only. The reference PNGs live in
analysis/golden/frames/, which is gitignored: they are game frames.

The hash is SHA-256 of the RGB pixels (rows top-down, 3 bytes a pixel, alpha
dropped), so it does not depend on the file format. A frame passes when its
hash equals the reference's, or else when every channel's mean absolute
difference from the reference PNG is at most `max_channel_mae` (0..255) and
the share of pixels differing by more than `pixel_tol` in any channel is at
most `max_bad_fraction`, and in no 64x64 tile is that share above
`max_tile_bad_fraction`; each frame may override any of the limits, and
its `regions` may set their own tile limit (see tile_violation()). A frame with a reference hash and no reference PNG
can only pass by hash.

A frame whose content legitimately comes in a few fixed forms (the hub's
camera opens on one of several views at random) lists them as
`references`: [{"label", "sha256", "size"}, ...], with the PNGs at
frames/<name>.<label>.png, instead of one sha256. It passes when it matches
any one of them by hash or within the frame's limits, the same limits for
each, so every reference is checked as strictly as a single one.

A frame with `split` (the hub: a fixed 2D panel over a random 3D view) is
judged in parts instead: the panel's opaque overlay strictly in any view,
the panel rects strictly and the background loosely against the view the
background matches. A view not seen before is NEWVIEW, which is
INCOMPLETE: someone looks at it and records it. See "split frames" below.

`dumpat` and `check` print a WARNING (stderr; never a failure) when a game
process of the game's exe is running (running_game.py): an installed copy left open
beside a Metal or CPU golden run makes its timings noisy.
"""

import contextlib
import hashlib
import io
import json
import os
import re
import struct
import subprocess
import sys
import zlib

from . import frames

# The game's golden.json, its reference frames and its root (configure()).
REPO = None
GOLDEN_DIR = None
GOLDEN_JSON = None
FRAMES_DIR = None
# The game's own enhancement keys and their stock values (game.toml
# golden.enhance_stock), beside the toolkit's in ENHANCE_STOCK.
GAME_ENHANCE = {}


def configure(json_path, frames_dir=None, root=None, enhance=None):
    global REPO, GOLDEN_DIR, GOLDEN_JSON, FRAMES_DIR, GAME_ENHANCE
    GOLDEN_JSON = os.path.abspath(json_path)
    GOLDEN_DIR = os.path.dirname(GOLDEN_JSON)
    FRAMES_DIR = os.path.abspath(frames_dir) if frames_dir else os.path.join(GOLDEN_DIR, "frames")
    REPO = os.path.abspath(root) if root else GOLDEN_DIR
    GAME_ENHANCE = dict(enhance or {})
    _MAIN_REFS.clear()
    _MAIN_FRAMES[:] = []


CONFIG_FLAGS = ("--golden-json", "--golden-frames", "--game-root")
ENHANCE_FLAG = "--enhance-stock"


def enhance_args(table):
    """--enhance-stock KEY=VALUE per entry of a game's enhance_stock."""
    out = []
    for k, v in sorted(table.items()):
        out += [ENHANCE_FLAG, "%s=%s" % (k, v)]
    return out


def take_config(argv):
    """argv without the --golden-json/--golden-frames/--game-root pairs and
    the --enhance-stock KEY=VALUE ones, which configure the engine; without
    them, the game.toml in the current directory does."""
    vals, rest, it, enhance = {}, [], iter(argv), {}
    for a in it:
        if a in CONFIG_FLAGS:
            vals[a] = next(it, None)
        elif a == ENHANCE_FLAG:
            kv = next(it, "")
            if "=" not in kv:
                sys.exit("golden: %s takes KEY=VALUE, not %r" % (ENHANCE_FLAG, kv))
            k, v = kv.split("=", 1)
            enhance[k] = v
        else:
            rest.append(a)
    if vals.get("--golden-json"):
        configure(
            vals["--golden-json"], vals.get("--golden-frames"), vals.get("--game-root"), enhance
        )
    elif GOLDEN_JSON is None:
        from . import manifest

        try:
            g = manifest.load(os.getcwd())
        except manifest.ManifestError as e:
            sys.exit("golden: %s" % e)
        if not g.golden_json:
            sys.exit("golden: game.toml sets no golden.json")
        configure(g.golden_json, g.golden_frames, g.root, g.m["golden"]["enhance_stock"])
    return rest


# ---- images: (width, height, rgb bytes top-down) ----------------------------


def read_bmp(path):
    with open(path, "rb") as f:
        d = f.read()
    if d[:2] != b"BM":
        raise ValueError(f"{path}: not a BMP")
    off = struct.unpack_from("<I", d, 10)[0]
    w, h = struct.unpack_from("<ii", d, 18)
    bpp = struct.unpack_from("<H", d, 28)[0]
    if bpp not in (24, 32):
        raise ValueError(f"{path}: {bpp} bpp BMP not supported")
    bypp = bpp // 8
    stride = (w * bypp + 3) & ~3
    rows = range(abs(h)) if h < 0 else range(h - 1, -1, -1)
    out = bytearray()
    for y in rows:
        row = d[off + y * stride : off + y * stride + w * bypp]
        px = bytearray(w * 3)
        px[0::3] = row[2::bypp]
        px[1::3] = row[1::bypp]
        px[2::3] = row[0::bypp]
        out += px
    return w, abs(h), bytes(out)


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def read_png(path):
    """(w, h, RGB pixels top-down) of an 8-bit RGB or RGBA PNG (alpha
    dropped, as read_bmp drops a 32 bpp dump's fourth byte)."""
    with open(path, "rb") as f:
        d = f.read()
    try:
        w, h, bpp, px = frames.decode_png(d, path)
    except frames.FrameError as e:
        raise ValueError(str(e)) from None
    if bpp == 4:
        rgb = bytearray(w * h * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = px[0::4], px[1::4], px[2::4]
        px = bytes(rgb)
    return w, h, px


def write_png(path, w, h, rgb):
    stride = w * 3
    raw = b"".join(b"\x00" + rgb[y * stride : (y + 1) * stride] for y in range(h))

    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b))

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(raw, 9)))
        f.write(chunk(b"IEND", b""))


def read_image(path):
    with open(path, "rb") as f:
        magic = f.read(2)
    return read_bmp(path) if magic == b"BM" else read_png(path)


def pixel_sha(img):
    w, h, rgb = img
    return hashlib.sha256(struct.pack("<II", w, h) + rgb).hexdigest()


TILE = 64


def stats(a, b, pixel_tol):
    """Per-channel mean abs diff, max diff, and the share of pixels with any
    channel off by more than pixel_tol."""
    (wa, ha, pa), (wb, hb, pb) = a, b
    if (wa, ha) != (wb, hb):
        return None
    n = wa * ha
    sums, maxs = [0, 0, 0], [0, 0, 0]
    if pa == pb:
        return {
            "mae": [0.0] * 3,
            "max": [0] * 3,
            "bad_fraction": 0.0,
            "worst_tile": 0.0,
            "worst_tile_at": (0, 0),
            "tiles": [],
        }
    # Histogram of |a-b| per channel via a difference table: fast enough in
    # pure Python for 640x480 (a second or two).
    bad = 0
    for c in range(3):
        ca, cb = pa[c::3], pb[c::3]
        if ca == cb:
            continue
        hist = [0] * 256
        for x, y in zip(ca, cb):
            hist[x - y if x >= y else y - x] += 1
        sums[c] = sum(i * k for i, k in enumerate(hist))
        maxs[c] = max(i for i, k in enumerate(hist) if k)
    # Bad pixels, also counted per TILE x TILE tile: run-to-run noise (timer
    # digits, an idle pose) is scattered or small, a missing HUD element or an
    # inset is a contiguous block, so the worst tile catches what the global
    # share is too coarse for. Two grids, the second shifted by TILE/2 in x
    # and y: a block straddling a corner of one grid lies mostly in one tile
    # of the other, so the max over both does not depend on the grid's phase.
    # The shifted grid keeps only its full tiles; the strips it drops (up to
    # TILE-1 px wide) are covered by the first grid's tiles, partial ones
    # with their true area.
    H = TILE // 2
    tw, th = (wa + TILE - 1) // TILE, (ha + TILE - 1) // TILE
    tbad = [0] * (tw * th)
    sw, sh = (wa + H) // TILE + 1, (ha + H) // TILE + 1
    sbad = [0] * (sw * sh)
    if any(maxs) and max(maxs) > pixel_tol:
        for y in range(ha):
            row = 3 * y * wa
            ty = (y // TILE) * tw
            sy = ((y + H) // TILE) * sw
            for x in range(wa):
                j = row + 3 * x
                if (
                    abs(pa[j] - pb[j]) > pixel_tol
                    or abs(pa[j + 1] - pb[j + 1]) > pixel_tol
                    or abs(pa[j + 2] - pb[j + 2]) > pixel_tol
                ):
                    bad += 1
                    tbad[ty + x // TILE] += 1
                    sbad[sy + (x + H) // TILE] += 1
    worst, wt, tiles = 0.0, (0, 0), []
    for t, k in enumerate(tbad):
        if not k:
            continue
        tx, ty = t % tw, t // tw
        area = (min(TILE, wa - tx * TILE)) * (min(TILE, ha - ty * TILE))
        tiles.append((tx * TILE, ty * TILE, k / area))
    for t, k in enumerate(sbad):
        x0, y0 = (t % sw) * TILE - H, (t // sw) * TILE - H
        if k and x0 >= 0 and y0 >= 0 and x0 + TILE <= wa and y0 + TILE <= ha:
            tiles.append((x0, y0, k / (TILE * TILE)))
    for x0, y0, frac in tiles:
        if frac > worst:
            worst, wt = frac, (x0, y0)
    return {
        "mae": [s / n for s in sums],
        "max": maxs,
        "bad_fraction": bad / n,
        "worst_tile": worst,
        "worst_tile_at": wt,
        "tiles": tiles,
    }


def tile_limit(x, y, frame_limit, regions):
    """The limit for the tile at x,y and the region that set it (or None)."""
    for r in regions:
        rx, ry, rw, rh = r["rect"]
        if x < rx + rw and x + TILE > rx and y < ry + rh and y + TILE > ry:
            return r["max_tile_bad_fraction"], r
    return frame_limit, None


def tile_violation(s, frame_limit, regions):
    """The tile furthest over its limit, as (x, y, share, limit), or None. A
    region {"rect": [x, y, w, h], "max_tile_bad_fraction": v} sets the limit
    of every tile that overlaps it (first match wins): a shifted tile that
    straddles the rect's edge holds the region's noise too. Its part outside
    the rect is still judged at the frame's limit by the aligned tiles under
    it when the rect lies on TILE bounds (keep it so)."""
    worst = None
    for x, y, frac in s["tiles"]:
        lim, _ = tile_limit(x, y, frame_limit, regions)
        if frac > lim and (worst is None or frac - lim > worst[2] - worst[3]):
            worst = (x, y, frac, lim)
    return worst


# ---- split frames: a fixed overlay over a 3D view that varies ---------------
#
# A frame with "split" is judged in parts instead of as a whole. Its panel is
# the 2D overlay (text, a counter, a prompt) at fixed rects; the rest is the
# 3D background. golden.json:
#
#   "split": {
#     "panel":      {"rects": [[x, y, w, h], ...], <limits>},
#     "overlay":    {"max_spread": S, "min_luma": L, "min_pixels": N,
#                    "max_bad_fraction": F},
#     "background": {<limits>, "new_view_min_mae": M, "min_luma_std": D}
#   }
#
# <limits> are max_channel_mae, max_bad_fraction and max_tile_bad_fraction,
# over the selected pixels only (a tile's share is of its selected pixels;
# tiles with under TILE*TILE/8 of them are not judged on their own).
#
# 1. Overlay (view-independent, strict). The pixels in the panel rects where
#    every reference agrees within S in each channel and is at least L luma
#    are the opaque overlay: the same in every view. Fewer than N such pixels
#    is a setup error. The frame must match them (within the frame's
#    pixel_tol of the references' range) with at most F bad, whatever the
#    view; otherwise FAIL.
# 2. Known view. A reference whose background matches within the
#    background's (loose) limits names the view; the panel rects must then
#    match that reference within the panel's (strict) limits: CLOSE, else
#    FAIL.
# 3. Unknown view. No background matches. If the panel rects match a view
#    (their translucent parts show the scene, so other views do not), or the
#    closest background is within mae M of it (new_view_min_mae; different
#    views are far apart), it is that view rendered differently: FAIL. A flat
#    background (luma standard deviation under D, min_luma_std): FAIL.
#    Otherwise NEWVIEW, which is INCOMPLETE, not a pass: the overlay holds
#    the opaque text, but the scene is unchecked and a broken render can
#    look like a new view. Look at it; if it is right, record it (golden.py
#    reference) so it is held from then on.


def luma(p, j):
    return (299 * p[j] + 587 * p[j + 1] + 114 * p[j + 2]) // 1000


def rect_mask(w, h, rects):
    m = bytearray(w * h)
    for rx, ry, rw, rh in rects:
        x0, x1 = max(0, rx), min(w, rx + rw)
        for y in range(max(0, ry), min(h, ry + rh)):
            m[y * w + x0 : y * w + x1] = b"\x01" * (x1 - x0)
    return m


def masked_stats(a, b, tol, idx):
    """stats() over the pixel indexes idx only. Tiles: the aligned grid, each
    tile's share of bad pixels among its selected ones."""
    (w, h, pa), (wb, hb, pb) = a, b
    if (w, h) != (wb, hb):
        return None
    tw = (w + TILE - 1) // TILE
    tsel, tbad = {}, {}
    sums, maxs, bad = [0, 0, 0], [0, 0, 0], 0
    for i in idx:
        j = 3 * i
        d0, d1, d2 = abs(pa[j] - pb[j]), abs(pa[j + 1] - pb[j + 1]), abs(pa[j + 2] - pb[j + 2])
        sums[0] += d0
        sums[1] += d1
        sums[2] += d2
        if d0 > maxs[0]:
            maxs[0] = d0
        if d1 > maxs[1]:
            maxs[1] = d1
        if d2 > maxs[2]:
            maxs[2] = d2
        t = (i // w // TILE) * tw + (i % w) // TILE
        tsel[t] = tsel.get(t, 0) + 1
        if d0 > tol or d1 > tol or d2 > tol:
            bad += 1
            tbad[t] = tbad.get(t, 0) + 1
    n = max(1, len(idx))
    worst, wt = 0.0, (0, 0)
    for t, k in tbad.items():
        if tsel[t] >= TILE * TILE // 8 and k / tsel[t] > worst:
            worst, wt = k / tsel[t], ((t % tw) * TILE, (t // tw) * TILE)
    return {
        "mae": [x / n for x in sums],
        "max": maxs,
        "bad_fraction": bad / n,
        "worst_tile": worst,
        "worst_tile_at": wt,
        "n": len(idx),
    }


def within(s, lim):
    return (
        max(s["mae"]) <= lim["max_channel_mae"]
        and s["bad_fraction"] <= lim["max_bad_fraction"]
        and s["worst_tile"] <= lim["max_tile_bad_fraction"]
    )


def apply_masks(img, ref, fr):
    """img with the pixels under fr's masks taken from ref (see Masks)."""
    rects = [m["rect"] for m in fr.get("masks", [])]
    if not rects or (img[0], img[1]) != (ref[0], ref[1]):
        return img
    w, h, p = img
    out, src = bytearray(p), ref[2]
    for rx, ry, rw, rh in rects:
        x0, x1 = max(0, rx), min(w, rx + rw)
        for y in range(max(0, ry), min(h, ry + rh)):
            a, b = 3 * (y * w + x0), 3 * (y * w + x1)
            out[a:b] = src[a:b]
    return w, h, bytes(out)


def mask_presence(img, ref, fr):
    """None, or why a mask's "presence" check failed: the masked pixels may
    animate, but must still be roughly the reference's (the button is
    there, not some other screen): at most max_bad_fraction off by more
    than pixel_tol, and every channel's mae at most max_channel_mae."""
    w, h, _ = img
    for m in fr.get("masks", []):
        pr = m.get("presence")
        if not pr:
            continue
        mk = rect_mask(w, h, [m["rect"]])
        st = masked_stats(img, ref, pr["pixel_tol"], [i for i in range(w * h) if mk[i]])
        if st is None:
            return "size differs"
        if st["bad_fraction"] > pr["max_bad_fraction"] or max(st["mae"]) > pr["max_channel_mae"]:
            return (
                "masked rect %s: mae %s, %.1f%% off by more than %d (presence limits mae %s,"
                " %.1f%%)"
                % (
                    ",".join(map(str, m["rect"])),
                    "/".join("%.1f" % x for x in st["mae"]),
                    100 * st["bad_fraction"],
                    pr["pixel_tol"],
                    pr["max_channel_mae"],
                    100 * pr["max_bad_fraction"],
                )
            )
    return None


def split_parts(fr, refs):
    """(panel idx, background idx, overlay [(i, lo, hi)]) for a split frame,
    from its references' images refs (a list). Masked pixels are in none."""
    sp = fr["split"]
    w, h, _ = refs[0]
    pm = rect_mask(w, h, sp["panel"]["rects"])
    mm = rect_mask(w, h, [m["rect"] for m in fr.get("masks", [])])
    panel = [i for i in range(w * h) if pm[i] and not mm[i]]
    back = [i for i in range(w * h) if not pm[i] and not mm[i]]
    ov, S, L = [], sp["overlay"]["max_spread"], sp["overlay"]["min_luma"]
    for i in panel:
        j = 3 * i
        lo = [min(r[2][j + c] for r in refs) for c in range(3)]
        hi = [max(r[2][j + c] for r in refs) for c in range(3)]
        if max(hi[c] - lo[c] for c in range(3)) <= S and min(luma(r[2], j) for r in refs) >= L:
            ov.append((i, lo, hi))
    return panel, back, ov


def overlay_bad(img, ov, tol):
    p, bad = img[2], 0
    for i, lo, hi in ov:
        j = 3 * i
        for c in range(3):
            if p[j + c] < lo[c] - tol or p[j + c] > hi[c] + tol:
                bad += 1
                break
    return bad / max(1, len(ov))


def luma_std(img, idx):
    p = img[2]
    v = [luma(p, 3 * i) for i in idx]
    m = sum(v) / max(1, len(v))
    return (sum((x - m) ** 2 for x in v) / max(1, len(v))) ** 0.5


def split_fmt(s):
    return "mae %s bad %.3f%% tile %.1f%% at %d,%d" % (
        "/".join("%.2f" % m for m in s["mae"]),
        100 * s["bad_fraction"],
        100 * s["worst_tile"],
        *s["worst_tile_at"],
    )


def check_split(tag, fr, th, refs, have, imgs):
    """Judge a split frame (see above); print the verdict, return 0/1/2."""
    sp = fr["split"]
    tol = fr.get("pixel_tol", th["pixel_tol"])
    present = [r for r in refs if os.path.exists(r[2])]
    if len(present) != len(refs):
        for r in refs:
            if r not in present:
                print(f"FAIL     {tag}: no reference PNG at {r[2]}")
                print("         " + missing_ref_hint(fr, r))
        print("         (a split frame's overlay needs every reference)")
        return 1
    ref_imgs = {r[0]: read_image(r[2]) for r in present}
    panel, back, ov = split_parts(fr, list(ref_imgs.values()))
    if len(ov) < sp["overlay"]["min_pixels"]:
        print(
            f"FAIL     {tag}: overlay has {len(ov)} pixels, under min_pixels "
            f"{sp['overlay']['min_pixels']} (panel rects or references wrong?)"
        )
        return 1
    # The view-independent overlay, on any target (they differ only by anchor).
    img0 = imgs[next(iter(have.values()))]
    ob = overlay_bad(img0, ov, tol)
    ov_ok = ob <= sp["overlay"]["max_bad_fraction"]
    ov_line = "overlay %d px, bad %.3f%% (limit %.2f%%)" % (
        len(ov),
        100 * ob,
        100 * sp["overlay"]["max_bad_fraction"],
    )
    results = []
    for label, _, _ in refs:
        if label not in have:
            continue
        img = imgs[have[label]]
        ps = masked_stats(img, ref_imgs[label], tol, panel)
        bs = masked_stats(img, ref_imgs[label], tol, back)
        if ps is None or bs is None:
            print(f"FAIL     {tag}: size {img[0]}x{img[1]} differs from {label}")
            return 1
        results.append((within(bs, sp["background"]), within(ps, sp["panel"]), ps, bs, label))
    # The view is the reference whose background matches; then its panel
    # must too. Else the closest background.
    views = [r for r in results if r[0]]
    best = (
        ([r for r in views if r[1]] or views)[0]
        if views
        else min(results, key=lambda r: max(r[3]["mae"]))
    )
    _, panel_ok, ps, bs, label = best
    detail = "panel %s; background %s" % (split_fmt(ps), split_fmt(bs))
    if not ov_ok:
        print(f"FAIL     {tag}: {ov_line}")
        print(f"         closest view {label}: {detail}")
        return 1
    if views:
        print(f"{'CLOSE   ' if panel_ok else 'FAIL    '} {tag} vs {label}: {ov_line}")
        print(f"         {detail}" + ("" if panel_ok else " (panel outside its limits)"))
        return 0 if panel_ok else 1
    # The panel's translucent text shows the background through it, so a
    # panel that matches a view whose background does not is that view
    # with its scene rendered differently (lighting, fog, missing models).
    twin = [r for r in results if r[1]]
    if twin:
        _, _, tps, tbs, tlabel = twin[0]
        print(
            f"FAIL     {tag}: panel matches view {tlabel} but its background "
            f"does not: that view, rendered differently"
        )
        print(f"         {ov_line}; panel {split_fmt(tps)}; background {split_fmt(tbs)}")
        return 1
    near = sp["background"]["new_view_min_mae"]
    if max(bs["mae"]) < near:
        print(
            f"FAIL     {tag}: background is near view {label} (mae {max(bs['mae']):.2f} < "
            f"{near}) but outside its limits: that view, rendered differently"
        )
        print(f"         {ov_line}; {detail}")
        return 1
    std = luma_std(img0, back)
    floor = sp["background"]["min_luma_std"]
    if std < floor:
        print(
            f"FAIL     {tag}: no known view, and the background is flat "
            f"(luma std {std:.1f} < {floor})"
        )
        print(f"         {ov_line}; closest view {label}: {detail}")
        return 1
    print(f"NEWVIEW  {tag}: matches no known view; {ov_line}; background luma std {std:.1f}")
    print(f"         closest view {label}: {detail}")
    print(
        f"         if the view is right, record it: golden.py reference "
        f"{tag.split('/')[0]} {fr['name']} LABEL DIR"
    )
    # Not a pass: the text agrees but the scene is unchecked, and a broken
    # render of a known view can look like a new one. Someone looks first.
    return 2


# The main checkout's frames dir when REPO is a linked worktree ([dir] or
# [None]; [] until looked up) and the references read from it.
_MAIN_FRAMES = []
_MAIN_REFS = {}


def main_frames_dir():
    """FRAMES_DIR's place in the repo's main checkout when REPO is a linked
    git worktree, else None. The reference PNGs are gitignored, so a
    worktree has none of its own until someone copies them."""
    if not _MAIN_FRAMES:
        found = None
        try:
            common = subprocess.run(
                ["git", "-C", REPO, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            top = subprocess.run(
                ["git", "-C", REPO, "rev-parse", "--show-toplevel"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            main = os.path.dirname(common) if os.path.basename(common) == ".git" else None
            rel = os.path.relpath(FRAMES_DIR, top)
            if (
                main
                and os.path.realpath(main) != os.path.realpath(top)
                and not rel.startswith("..")
            ):
                found = os.path.join(main, rel)
        except (OSError, subprocess.SubprocessError):
            pass
        _MAIN_FRAMES[:] = [found]
    return _MAIN_FRAMES[0]


def ref_path(name, sha):
    """frames/<name> here; in a worktree without it, the main checkout's
    copy when that has the recorded pixels (never another picture). Only
    reads go there: record and reference write to FRAMES_DIR."""
    path = os.path.join(FRAMES_DIR, name)
    if sha is None or os.path.exists(path):
        return path
    main = main_frames_dir()
    if not main:
        return path
    cand = os.path.join(main, name)
    key = (cand, sha)
    if key not in _MAIN_REFS:
        try:
            _MAIN_REFS[key] = os.path.exists(cand) and pixel_sha(read_image(cand)) == sha
        except Exception:
            _MAIN_REFS[key] = False
    return cand if _MAIN_REFS[key] else path


def frame_refs(fr):
    """(label, sha256, PNG path) of each reference of a frame: its
    `references`, or its one sha256 (label None) at frames/<name>.png. A
    frame with neither (just added, before golden reference records it) has
    one entry with sha256 None: check says NOREF, refs skips it, and the
    run still dumps it so it can be recorded. In a git worktree a missing
    PNG is read from the main checkout (ref_path)."""
    if fr.get("references"):
        return [
            (
                r["label"],
                r["sha256"],
                ref_path("%s.%s.png" % (fr["name"], r["label"]), r["sha256"]),
            )
            for r in fr["references"]
        ]
    return [(None, fr.get("sha256"), ref_path(fr["name"] + ".png", fr.get("sha256")))]


def missing_ref_hint(fr, ref=None):
    """'reference missing: ...' naming a git worktree of this repo whose copy
    of the PNG has the recorded hash. The PNGs are gitignored (game frames),
    so a merge carries the hash but not the picture. ref: one of
    frame_refs(fr), default the first."""
    _, sha, path = ref or frame_refs(fr)[0]
    if sha is None:
        return "no reference yet (golden reference records one)"
    rel = os.path.relpath(path, REPO)
    found = []
    try:
        out = subprocess.run(
            ["git", "-C", REPO, "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for line in out.splitlines():
            if not line.startswith("worktree "):
                continue
            wt = line[len("worktree ") :]
            cand = os.path.join(wt, rel)
            if os.path.realpath(wt) == os.path.realpath(REPO) or not os.path.exists(cand):
                continue
            try:
                ok = pixel_sha(read_image(cand)) == sha
            except Exception:
                ok = False
            found.append((ok, cand))
    except Exception:
        pass
    good = [c for ok, c in found if ok]
    if good:
        return f"reference missing: {rel}; copy from {good[0]}"
    if found:
        return (
            f"reference missing: {rel}; {found[0][1]} exists but its hash is not the "
            f"recorded {sha[:16]}"
        )
    return f"reference missing: {rel}; no worktree has it (record it, or copy it from the recording checkout)"


def cmd_refs(args):
    """Name every frame whose reference PNG is missing; exit 2 if any."""
    g = load_golden()
    miss = 0
    for scen, sc in g["scenarios"].items():
        for fr in sc["frames"]:
            for ref in frame_refs(fr):
                if ref[1] is not None and not os.path.exists(ref[2]):
                    lab = f" ({ref[0]})" if ref[0] else ""
                    print(f"golden: WARNING {scen}/{fr['name']}{lab}: " + missing_ref_hint(fr, ref))
                    miss += 1
    return 2 if miss else 0


def refs_missing():
    """cmd_refs' warnings printed; True if any reference PNG is missing."""
    return cmd_refs([]) != 0


def config_argv():
    """The engine's configuration as arguments, for a subprocess of it."""
    return [
        "--golden-json",
        GOLDEN_JSON,
        "--golden-frames",
        FRAMES_DIR,
        "--game-root",
        REPO,
    ] + enhance_args(GAME_ENHANCE)


# ---- golden.json ---------------------------------------------------------------


def load_golden():
    with open(GOLDEN_JSON, encoding="utf-8") as f:
        g = json.load(f)
    check_stock_pins(g)
    check_anchor_chains(g)
    check_pad_scripts(g)
    return g


# The env every golden.json pins for all its scenarios: the menu and the
# stats strip draw over the frame, and a ported game ships the menu on
# (config.default.toml), so a golden must say off itself; RECOMP_CONFIG=none
# keeps the player's saved config, and the defaults file, out of the run.
# A scenario may not lift them: its frames would not be stock.
STOCK_PINS = {"RECOMP_MENU": "0", "RECOMP_OVERLAY_STATS": "0", "RECOMP_CONFIG": "none"}


def stock_pin_errors(g):
    """What golden.json leaves out of STOCK_PINS, or a scenario overrides."""
    env = g.get("env", {})
    out = [
        "env pins %s=%s, not %r" % (k, v, env[k]) if k in env else "env lacks %s=%s" % (k, v)
        for k, v in STOCK_PINS.items()
        if env.get(k) != v
    ]
    for scen, sc in g.get("scenarios", {}).items():
        over = [k for k in STOCK_PINS if k in sc.get("env", {})]
        if over:
            out.append("%s: sets %s, which golden.json env pins" % (scen, ", ".join(over)))
    return out


def check_stock_pins(g):
    """Exit when golden.json does not keep every scenario stock: the menu,
    the stats strip and the player's config off (STOCK_PINS)."""
    errs = stock_pin_errors(g)
    if errs:
        sys.exit(
            "golden: golden.json must pin %s in env and no scenario may set them: %s"
            % (" ".join("%s=%s" % kv for kv in STOCK_PINS.items()), "; ".join(errs))
        )


def check_pad_scripts(g):
    """Exit on a scenario pad_script the runtime would misread (an unknown
    button presses nothing, a bad entry ends the script): found at load,
    not minutes into a run whose route never happens."""
    from .pad_script import scenario_errors

    for scen in g.get("scenarios", {}):
        for e in scenario_errors(scenario_env(g, scen), REPO):
            sys.exit(f"golden: {scen}: {e}")


def check_anchor_chains(g):
    """Exit on an anchor whose "after" names no other anchor of its scenario
    or leads round to itself: found at load, not mid-run at the first
    find_anchor."""
    for scen, sc in g.get("scenarios", {}).items():
        anchors = sc.get("anchors", {})
        for name in anchors:
            seen, cur = [name], anchors[name]
            while "after" in cur:
                nxt = cur["after"]
                if nxt not in anchors or nxt in seen:
                    sys.exit(
                        f"golden: {scen} anchor {name!r}: 'after' chain "
                        f"{' -> '.join(seen + [str(nxt)])} does not end at another anchor"
                    )
                seen.append(nxt)
                cur = anchors[nxt]


# A dump is read as the CLI's PNG of it when there is one, else as the
# dumper's BMP (frames.existing): a run's kept frames turn PNG after it.
def frame_path(d, index):
    return frames.existing(os.path.join(d, "frame_%04d.bmp" % index))


def flip_path(d, flip):
    return frames.existing(os.path.join(d, "flip_%05d.bmp" % flip))


def dump_image_path(d, index):
    """Dump `index` of DIR: frame_NNNN, else flip 60*index + 1 (.png or .bmp)."""
    p = frame_path(d, index)
    if os.path.exists(p):
        return p
    q = flip_path(d, 60 * index + 1)
    return q if os.path.exists(q) else p


FLIP_RE = None


def flip_batches(log):
    """{flip: batches} from a run's RECOMP_TRACE=flip lines (the backend's
    "[D3D11]", "[METAL]" or "[GLES] flip N batches B", else the CPU
    path's "[GPU] flip N ... batches B"), or None. Under a backend the walker
    prints a "[GPU]" line too, with batches 0; the backend's line wins."""
    global FLIP_RE
    import re

    if FLIP_RE is None:
        FLIP_RE = re.compile(r"^\[(D3D11|METAL|GLES|GPU)\] flip (\d+)\b.*?\bbatches (\d+)")
    out = {}
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = FLIP_RE.match(line)
                if m:
                    flip, b = int(m.group(2)), int(m.group(3))
                    if m.group(1) == "GPU":
                        out.setdefault(flip, b)
                    else:
                        out[flip] = b
    except OSError:
        return None
    return out or None


TIME_RE = None


def flip_times(log):
    """{flip: wall ms} from the walker's "[GPU] flip N T ms" lines, which
    every backend prints under RECOMP_TRACE=flip, or None."""
    global TIME_RE
    import re

    if TIME_RE is None:
        TIME_RE = re.compile(r"^\[GPU\] flip (\d+) (\d+) ms\b")
    out = {}
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = TIME_RE.match(line)
                if m:
                    out.setdefault(int(m.group(1)), int(m.group(2)))
    except (OSError, TypeError):
        return None
    return out or None


def pace(times, a, b):
    """Flips per wall second from flip a to flip b, or None if either flip
    has no time in the log or b is not after a."""
    if not times or a not in times or b not in times or b <= a:
        return None
    dt = times[b] - times[a]
    return (b - a) * 1000.0 / dt if dt > 0 else None


DEFAULT_MAX_PACE_DIFF = 0.10


def ref_pace(fr, label):
    """The reference run's pace (flips/s from its anchor to the frame) for
    reference `label` of frame fr, or None when not recorded."""
    for r in fr.get("references", []):
        if r["label"] == label and "anchor_flip" in r:
            return r.get("pace")
    return fr["anchor"].get("ref_pace")


def pace_report(fr, sc, th, batches, times, backend=None):
    """For an anchored frame: (mismatch, notes). Each reference with a
    recorded pace is compared with the run's pace over the same span (its
    anchor to its target flip). mismatch is "pace mismatch (run X fps vs
    ref Y fps)", or None: the run is off past max_pace_diff from every
    reference of its own backend (a label of backend or backend-...), or,
    with none of those paced, from every reference. Backends pace a frame
    differently (one game's idle scene: D3D11 60 fps, Metal 50), so one off
    from the other backend's reference is no mismatch: that one would turn
    every regression on both into an INCOMPLETE. An unknown pace on either
    side is no check."""
    if "anchor" not in fr or not batches:
        return None, []
    ev = sc.get("anchors", {}).get(fr["anchor"]["event"])
    A = find_anchor(batches, ev, sc.get("anchors")) if ev else None
    if A is None:
        return None, []
    lim = DEFAULT_MAX_PACE_DIFF
    for src in (fr, sc, th):
        if "max_pace_diff" in src:
            lim = src["max_pace_diff"]
            break
    if lim is None:  # the frame follows flips, not wall time: no pace check
        return None, []
    notes, paced = [], []  # paced: (label, run, ref) with both paces known
    for label, _, _ in frame_refs(fr):
        target = A + 60 * fr["dump"] + 1 - ref_anchor_flip(fr, label)
        run = pace(times, A, target)
        ref = ref_pace(fr, label)
        who = "" if label is None else " (%s)" % label
        if target <= A:
            notes.append(
                "pace%s: target flip %d not after anchor %d; not checked" % (who, target, A)
            )
        elif run is None:
            notes.append(
                "pace%s: flips %d-%d not timed in the run's log; not checked" % (who, A, target)
            )
        elif ref is None:
            notes.append(
                "pace%s: run %.1f fps over flips %d-%d, reference unknown; not checked"
                % (who, run, A, target)
            )
        else:
            notes.append(
                "pace%s: run %.1f fps vs ref %.1f fps over flips %d-%d (limit +-%.0f%%)"
                % (who, run, ref, A, target, 100 * lim)
            )
            paced.append((label, run, ref))
    own = [x for x in paced if backend and own_backend(x[0], backend)]
    judged = own or paced
    off = [x for x in judged if abs(x[1] / x[2] - 1) > lim]
    if judged and len(off) == len(judged):
        return "pace mismatch (run %.1f fps vs ref %.1f fps)" % off[0][1:], notes
    return None, notes


def own_backend(label, backend):
    """A reference label recorded on backend: "metal", "d3d11-b"."""
    return label is not None and (label == backend or label.startswith(backend + "-"))


DEFAULT_PACE_FAIL_BAD = 0.5


def pace_fail_bad(fr, sc, th):
    """The bad-pixel share at which a pace-mismatched frame FAILs anyway."""
    for src in (fr, sc, th):
        if "pace_fail_bad" in src:
            return src["pace_fail_bad"]
    return DEFAULT_PACE_FAIL_BAD


def raw_compares(refs, have, imgs, fr, th):
    """[(label, whole-frame stats)] against each reference with a PNG."""
    out = []
    for lab, _, rp in refs:
        if lab in have and os.path.exists(rp):
            _, st, _ = compare(imgs[have[lab]], rp, fr, th)
            if st is not None:
                out.append((lab, st))
    return out


def run_backend(log):
    """The run's render backend from its flip log: d3d11 or metal when that
    backend printed flip lines, cpu when only the walker did, None without a
    log or flip lines."""
    seen = None
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("[D3D11] flip "):
                    return "d3d11"
                if line.startswith("[METAL] flip "):
                    return "metal"
                if line.startswith("[GLES] flip "):
                    return "gles"
                if seen is None and line.startswith("[GPU] flip "):
                    seen = "cpu"
    except (OSError, TypeError):
        return None
    return seen


ENHANCE_SCALE_RE = re.compile(r"\[ENHANCE\] render\.scale=(\d+) ")
ENHANCE_ASPECT_RE = re.compile(r"\[ENHANCE\].*display\.aspect=([0-9:]+)")
# The summary line's value, which the toolkit has already clamped and
# folded (1 is off, so it logs 0); the "out of range" warning before it
# carries the raw value and is not matched.
ENHANCE_ANISO_RE = re.compile(r"\[ENHANCE\] render\.scale=\S+ render\.aniso=(\d+)\s")
ENHANCE_PACING_RE = re.compile(r"\[ENHANCE\].* present\.pacing=(\w+)")
# Only on the summary line, inside its parentheses and only when non-zero:
# the clamp warning, the hor+ refusal and the CPU rasteriser's line carry
# the raw value and are not matched, so a refused crop is stock.
ENHANCE_OVERSCAN_RE = re.compile(
    r"\[ENHANCE\] render\.scale=.*\(display\.aspect=\S+ display\.overscan=(\d+)\)"
)
# "[ENHANCE] textures.pack=none", or "=<path> (N entries, scale S)", or
# "=<path>: <reason>; no pack" (refused, so stock: the value is "none").
ENHANCE_PACK_RE = re.compile(r"\[ENHANCE\] textures\.pack=(?!.*; no pack$)(\S+?):?(?:\s|$)")
# "[ENHANCE] textures.edits=<path> (N entries: ...)" when an edit pack loaded
# over the pack; refused ("...; base pack alone") or with no base ("...
# ignored: no base pack") it changes nothing, so it reads as none. Unset
# logs no line: stock.
ENHANCE_EDITS_RE = re.compile(
    r"\[ENHANCE\] textures\.edits=(?!.*(?:; base pack alone| ignored: no base pack)$)"
    r"(\S+?):?(?:\s|$)"
)

# "[ENHANCE] textures.stock=<path> (N entries; ...)" when a stock transcode
# cache loaded (lossy ASTC in place of the decoded DXT, GLES only); refused
# ("...; textures decoded as stock") it changes nothing. Unset logs no line.
ENHANCE_STOCK_CACHE_RE = re.compile(
    r"\[ENHANCE\] textures\.stock=(?!.*; textures decoded as stock$)(\S+?):?(?:\s|$)"
)

# "[ENHANCE] textures.glyphs=<path> (N glyphs, ...)" when a glyph file
# loaded; refused ("...; stock text") it changes nothing. Unset logs no
# line: stock.
ENHANCE_GLYPHS_RE = re.compile(r"\[ENHANCE\] textures\.glyphs=(?!.*; stock text$)(\S+?):?(?:\s|$)")


def game_key_re(key):
    """A game key's value on an [ENHANCE] line: the key starts a word and
    ends at '=', so fx.glow= never matches fx.glow_intensity=."""
    return re.compile(r"\[ENHANCE\](?:.*\s)?" + re.escape(key) + r"=(\S+)")


# The toolkit's keys: key -> (pattern, stock value). A game's own keys
# (fps.mode, fx.glow for BLiNX 2) come from its game.toml (GAME_ENHANCE).
# The menu and the stats strip draw over the frame, so a golden run with
# either on (RECOMP_MENU=1, RECOMP_OVERLAY_STATS=1, or the user's saved
# config) is not stock; each logs its own "[ENHANCE] key=on|off" line.
ENHANCE_STOCK = (
    ("render.scale", ENHANCE_SCALE_RE, "1"),
    ("render.aniso", ENHANCE_ANISO_RE, "0"),
    ("display.aspect", ENHANCE_ASPECT_RE, "4:3"),
    ("display.overscan", ENHANCE_OVERSCAN_RE, "0"),
    ("present.pacing", ENHANCE_PACING_RE, "spin"),
    ("textures.pack", ENHANCE_PACK_RE, "none"),
    ("textures.edits", ENHANCE_EDITS_RE, "none"),
    ("textures.glyphs", ENHANCE_GLYPHS_RE, "none"),
    ("textures.stock", ENHANCE_STOCK_CACHE_RE, "none"),
    # On the pack's own line, so only a run with a pack shows them.
    ("textures.art", game_key_re("textures.art"), "on"),
    ("textures.font", game_key_re("textures.font"), "on"),
    ("textures.text", game_key_re("textures.text"), "on"),
    ("textures.world", game_key_re("textures.world"), "on"),
    # Logged only when on; the goldens read the frame before the present,
    # but a golden run is stock all the same.
    ("present.shader", game_key_re("present.shader"), "none"),
    # Logged only when on or off: a golden keeps each presenter's own vsync,
    # since a wait inside the flip changes the pacing the frames see.
    ("present.vsync", game_key_re("present.vsync"), "stock"),
    ("menu.enabled", game_key_re("menu.enabled"), "off"),
    ("overlay.stats", game_key_re("overlay.stats"), "off"),
    # The mods that change what the game draws or runs: "none" unless one
    # is on, its follows key is set and it has not reported itself idle
    # (api->active); a toolkit without the token logs nothing, which is stock.
    ("mods", game_key_re("mods"), "none"),
)


def enhance_table():
    """(key, pattern, stock) of the toolkit's keys, then the game's."""
    return ENHANCE_STOCK + tuple((k, game_key_re(k), v) for k, v in sorted(GAME_ENHANCE.items()))


def stock_value(value, stock):
    """Whether a logged value is the stock one: as numbers when both read
    as numbers (fx.glow_intensity=1.0 is stock 1), else as strings."""
    try:
        return float(value) == float(stock)
    except ValueError:
        return value == stock


def enhance_nonstock(log, allow=()):
    """Why a run is not a stock run, from its enhancements lines, or None.
    Goldens always run at the title's stock resolution, aspect, pacing and
    frame rate: a render.scale other than 1, a render.aniso other than 0,
    a display.aspect other than 4:3, a display.overscan other than 0, a
    present.pacing other than spin, a present.shader other than none, a
    present.vsync other than stock, the menu or the stats strip on
    (menu.enabled, overlay.stats), a mod at work (mods= other than none) or an fps.mode other than lock30 (asked
    for, even where the game falls back) makes the run unusable as a
    golden, whatever its frames look like. No [ENHANCE] line (a build
    without the layer) is stock.

    allow: "key=value" strings an evaluation run asked for on purpose
    (--allow-enhance); those are left out here and reported by
    enhance_allowed instead."""
    why = []
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "[ENHANCE]" not in line:
                    continue
                for key, rx, stock in enhance_table():
                    m = rx.search(line)
                    kv = f"{key}={m.group(1)}" if m else None
                    if (
                        m
                        and not stock_value(m.group(1), stock)
                        and kv not in why
                        and kv not in allow
                    ):
                        why.append(kv)
    except (OSError, TypeError):
        return None
    return ", ".join(why) or None


def enhance_allowed(log, allow):
    """The --allow-enhance settings this run's log does show, for the note."""
    if not allow or not log:
        return []
    seen = []
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "[ENHANCE]" not in line:
                    continue
                for key, rx, _ in enhance_table():
                    m = rx.search(line)
                    kv = f"{key}={m.group(1)}" if m else None
                    if kv in allow and kv not in seen:
                        seen.append(kv)
    except OSError:
        return []
    return seen


def find_anchor(batches, ev, anchors=None, _seen=()):
    """The first flip at or after ev's after_flip where the batch count
    crosses into the event: at least min_batches (or, with max_batches
    instead, at most that many) on this flip and the next, and not on the
    flip before. One stray flip (a black or loading frame, or a flip whose
    backend line is missing so the walker's "batches 0" stands in) is not an
    event; flips missing from the log break a run of hits.

    With "after": NAME, the search also starts past the flip of the
    scenario's anchor NAME (anchors: the scenario's "anchors"), and there is
    no event without it. A fixed after_flip only holds while the run keeps
    the reference's pace: input scripts that wait on wall time put an event
    at a lower flip on a slower run, and an after_flip above it then picks
    the next screen that matches. Chained to the event before it, an anchor
    finds its own screen at any pace."""
    lo = ev.get("after_flip", 0)
    if "after" in ev:
        name = ev["after"]
        prior = (anchors or {}).get(name)
        if prior is None or name in _seen:
            sys.exit(f"golden: anchor 'after': {name!r} is not another anchor of the scenario")
        p = find_anchor(batches, prior, anchors, _seen + (name,))
        if p is None:
            return None
        lo = max(lo, p + 1)

    def hit(n):
        if "min_batches" in ev:
            return n >= ev["min_batches"]
        return n <= ev["max_batches"]

    for fl in sorted(batches):
        if (
            fl >= lo
            and hit(batches[fl])
            and fl - 1 in batches
            and not hit(batches[fl - 1])
            and fl + 1 in batches
            and hit(batches[fl + 1])
        ):
            return fl
    return None


def run_log(d, logs, scen):
    if scen in logs:
        return logs[scen]
    for cand in (
        os.path.join(os.path.dirname(os.path.normpath(d)), "game-stdio.log"),
        os.path.normpath(d) + ".log",
    ):
        if os.path.exists(cand):
            return cand
    return None


def ref_anchor_flip(fr, label):
    """The reference run's anchor flip for reference `label` of frame fr."""
    for r in fr.get("references", []):
        if r["label"] == label and "anchor_flip" in r:
            return r["anchor_flip"]
    return fr["anchor"]["ref_flip"]


def parse_scen_args(args):
    out = {}
    for a in args:
        if "=" not in a:
            sys.exit(f"golden: expected SCENARIO=DIR, got {a}")
        k, v = a.split("=", 1)
        out[k] = v
    return out


def fmt(s):
    return "mae %s max %s bad %.4f%% worst tile %.1f%% at %d,%d" % (
        "/".join("%.3f" % m for m in s["mae"]),
        "/".join(map(str, s["max"])),
        100 * s["bad_fraction"],
        100 * s["worst_tile"],
        *s["worst_tile_at"],
    )


def compare(img, ref_path, fr, th):
    """(ok, stats, tile violation) of img against one reference PNG."""
    tol = fr.get("pixel_tol", th["pixel_tol"])
    mae_lim = fr.get("max_channel_mae", th["max_channel_mae"])
    bad_lim = fr.get("max_bad_fraction", th["max_bad_fraction"])
    tile_lim = fr.get("max_tile_bad_fraction", th["max_tile_bad_fraction"])
    ref = read_image(ref_path)
    s = stats(apply_masks(img, ref, fr), ref, tol)
    if s is None:
        return False, None, None
    pres = mask_presence(img, ref, fr)
    if pres:
        s["presence"] = pres
        return False, s, tile_violation(s, tile_lim, fr.get("regions", []))
    tv = tile_violation(s, tile_lim, fr.get("regions", []))
    return max(s["mae"]) <= mae_lim and s["bad_fraction"] <= bad_lim and tv is None, s, tv


def frame_targets(d, fr, sc, batches):
    """{reference label: (image path, note)} for frame fr in run dir d. An
    anchored frame maps each reference to the flip at the same distance from
    the run's anchor event as the reference was from its own; without flip
    dumps or a log, the plain dump (and a note why). An anchored frame
    whose run misses the anchor, the target flip, or flip dumps altogether
    (none pulled, say) gets path None: the check cannot be made as
    recorded, so it is INCOMPLETE, not a compare of the plain dump."""
    out = {}
    plain = dump_image_path(d, fr["dump"])
    for label, _, _ in frame_refs(fr):
        if "anchor" not in fr:
            out[label] = (plain, None)
            continue
        ev = sc.get("anchors", {}).get(fr["anchor"]["event"])
        if ev is None:
            sys.exit(
                f"golden: {fr['name']}: no anchor event {fr['anchor']['event']!r} in its scenario"
            )
        R = ref_anchor_flip(fr, label)
        A = find_anchor(batches, ev, sc.get("anchors")) if batches else None
        if A is None:
            why = (
                "not in the run's flip log" if batches else "no flip log (RECOMP_TRACE=flip; --log)"
            )
            out[label] = (None, "anchor %s: %s" % (fr["anchor"]["event"], why))
            continue
        target = A + 60 * fr["dump"] + 1 - R
        fp = flip_path(d, target)
        if os.path.exists(fp):
            out[label] = (
                fp,
                "anchor %s at flip %d (reference %d): flip %d"
                % (fr["anchor"]["event"], A, R, target),
            )
        else:
            out[label] = (
                None,
                "anchor %s at flip %d (reference %d): no %s (not dumped or"
                " not pulled; dump_slack?)" % (fr["anchor"]["event"], A, R, os.path.basename(fp)),
            )
    return out


def verdict_window(fr):
    """A frame's verdict_window in flips: {"flips": K, "why": ...} or K; 0 off."""
    v = fr.get("verdict_window", 0)
    return v.get("flips", 0) if isinstance(v, dict) else v


def window_report(d, img_path, ref, fr, th, k):
    """Compare the flips within k of img_path's flip with ref; the best, as
    (offset, ok, stats, path)."""
    import re

    m = re.search(r"flip_(\d+)\.(?:bmp|png)$", img_path)
    if not m or k <= 0 or not os.path.exists(ref[2]):
        return None
    t = int(m.group(1))
    best = None
    for off in range(-k, k + 1):
        p = flip_path(d, t + off)
        if not os.path.exists(p):
            continue
        ok, s, _ = compare(read_image(p), ref[2], fr, th)
        if s is not None and (best is None or s["bad_fraction"] < best[2]["bad_fraction"]):
            best = (off, ok, s, p)
    return best


def parse_check_args(args):
    """check's options and its SCEN=DIR arguments: (window, logs, allow,
    used_file, host_os, dirs). The value after an option is never a
    SCEN=DIR."""
    window, logs, rest, allow, used_file, host_os = 2, {}, [], [], None, None
    it = iter(args)
    for a in it:
        if a == "--window":
            window = int(next(it))
        elif a == "--host-os":
            host_os = next(it)
            if host_os not in KNOWN_HOSTS:
                sys.exit("golden: --host-os takes " + " or ".join(KNOWN_HOSTS))
        elif a == "--used":
            used_file = next(it)
        elif a == "--log":
            logs.update(parse_scen_args([next(it)]))
        elif a == "--allow-enhance":
            kv = next(it)
            if "=" not in kv or kv.split("=", 1)[0] not in {k for k, _, _ in enhance_table()}:
                sys.exit(
                    "golden: --allow-enhance takes KEY=VALUE with KEY one of "
                    + ", ".join(k for k, _, _ in enhance_table())
                )
            allow.append(kv)
        else:
            rest.append(a)
    return window, logs, allow, used_file, host_os, parse_scen_args(rest)


def cmd_check(args):
    g = load_golden()
    th = g["compare"]
    window, logs, allow, used_file, host_os, dirs = parse_check_args(args)
    rcs = []  # per frame: 1 FAIL, 2 INCOMPLETE (MISSING, NEWVIEW too)
    # Per scenario, the images its verdict read and every frame's plain dump
    # (what record and reference read): what a prune keeps (--used).
    used, scen_rc = {}, {}
    for scen, d in dirs.items():
        sc = g["scenarios"].get(scen)
        if sc is None:
            sys.exit(f"golden: no scenario {scen} in {GOLDEN_JSON}")
        first = len(rcs)
        keep = used.setdefault(scen, [])
        for fr in sc["frames"]:
            keep.append(dump_image_path(d, fr["dump"]))
        check_scenario(scen, d, sc, g, th, window, logs, allow, rcs, keep, host_os)
        part = rcs[first:]
        # 3: a known divergence and nothing worse. Not a pass, so no prune
        # removes the frames its tracker item reads.
        known = any(isinstance(r, tuple) for r in part)
        scen_rc[scen] = 1 if 1 in part else 2 if 2 in part else 3 if known else 0
    if used_file:
        write_used(used_file, used, scen_rc)
    return verdict(rcs)


def write_used(path, used, scen_rc):
    """SCEN<TAB>path per kept image, SCEN<TAB>#verdict<TAB>rc per scenario."""
    with open(path, "w", encoding="utf-8") as f:
        for scen, paths in used.items():
            for p in dict.fromkeys(paths):
                f.write("%s\t%s\n" % (scen, p))
            f.write("%s\t#verdict\t%d\n" % (scen, scen_rc[scen]))


def read_used(path):
    """{scen: (rc, [paths])} from a --used file."""
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 3 and parts[1] == "#verdict":
                rc, paths = out.get(parts[0], (None, []))
                out[parts[0]] = (int(parts[2]), paths)
            elif len(parts) == 2:
                rc, paths = out.get(parts[0], (None, []))
                paths.append(parts[1])
                out[parts[0]] = (rc, paths)
    return out


FLIP_NAME_RE = re.compile(r"^flip_\d+\.(?:bmp|png)$")


def prune_frames(d, keep, dry_run=False):
    """Remove the flip dumps in run frames dir d that `keep` does not name;
    plain frame dumps and every other file stay. (removed, bytes, kept)."""
    real = os.path.realpath(d)
    kept_names = {os.path.basename(p) for p in keep if os.path.realpath(os.path.dirname(p)) == real}
    removed = size = kept = 0
    for n in sorted(os.listdir(d)):
        p = os.path.join(d, n)
        if not FLIP_NAME_RE.match(n) or os.path.islink(p) or not os.path.isfile(p):
            continue
        if n in kept_names:
            kept += 1
            continue
        size += os.path.getsize(p)
        removed += 1
        if dry_run:
            print("would remove " + p)
        else:
            os.remove(p)
    return removed, size, kept


IMAGE_SUFFIXES = (".bmp", ".png", ".ppm", ".tga")


def drop_frames(d):
    """Remove every image dump under run frames dir d: a clean pass needs
    none of them once its verdict is written. Text files
    (pulls.txt) and links stay. (removed, bytes)."""
    removed = size = 0
    if not os.path.isdir(d) or os.path.islink(d):
        return removed, size
    for dp, _dirs, files in os.walk(d, followlinks=False):
        for n in sorted(files):
            p = os.path.join(dp, n)
            if not n.lower().endswith(IMAGE_SUFFIXES) or os.path.islink(p):
                continue
            if not os.path.isfile(p):
                continue
            size += os.path.getsize(p)
            os.remove(p)
            removed += 1
    return removed, size


def cmd_prune(args):
    """prune [--dry-run] [check options] SCEN=DIR...: check each scenario
    quietly and, when its verdict is a pass, remove the flip dumps the
    check did not read (the plain dumps, the verdict images and the
    window's best stay). For runs made by hand; bench golden prunes its
    own runs itself."""
    import tempfile

    dry = "--dry-run" in args
    args = [a for a in args if a != "--dry-run"]
    fd, tmp = tempfile.mkstemp(prefix="golden-used-")
    os.close(fd)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_check(args + ["--used", tmp])
        res = read_used(tmp)
    finally:
        os.remove(tmp)
    dirs = parse_check_args(args)[5]
    for scen, (rc, paths) in res.items():
        if rc != 0:
            print(f"golden: {scen}: verdict {rc}, nothing pruned (only a pass is)")
            continue
        n, size, kept = prune_frames(dirs[scen], paths, dry)
        print(
            "golden: %s: %s %d flip dumps (%.1f MB), kept %d"
            % (scen, "would prune" if dry else "pruned", n, size / 1e6, kept)
        )
    return 0


def check_scenario(scen, d, sc, g, th, window, logs, allow, rcs, keep, host_os=None):
    """One scenario of check: print its frames' verdicts, append their rcs,
    and add the images they read to keep."""
    log = run_log(d, logs, scen)
    batches = flip_batches(log) if log else None
    times = flip_times(log) if log else None
    backend = run_backend(log) if log else None
    nonstock = enhance_nonstock(log, allow) if log else None
    if nonstock:
        print(
            f"FAIL     {scen}: not a stock run ({nonstock} in {log}); goldens run"
            " at the stock resolution, aspect, pacing and frame rate, frames"
            " not compared"
        )
        rcs.append(1)
        return
    for kv in enhance_allowed(log, allow):
        print(
            f"NOTE     {scen}: evaluation run with {kv} (--allow-enhance);"
            " not a stock run, never recorded"
        )
    pad = check_pad_steps(scen, scenario_env(g, scen), log)
    if pad:
        print(pad[1])
        rcs.append(pad[0])
        return
    for fr in sc["frames"]:
        known = known_divergence(fr, host_os)
        if not known:
            rc = check_frame(scen, d, fr, sc, th, window, batches, times, backend, keep)
            if rc:
                rcs.append(rc)
            continue
        buf, info = io.StringIO(), {}
        with contextlib.redirect_stdout(buf):
            rc = check_frame(scen, d, fr, sc, th, window, batches, times, backend, keep, info)
        if rc is None:
            sys.stdout.write(buf.getvalue())
            continue
        tag = f"{scen}/{fr['name']}"
        rcs.append(report_known(tag, buf.getvalue(), rc, known, host_os, info.get("ordinary")))


KNOWN_HOSTS = ("posix", "windows")


def known_divergence(fr, host_os):
    """The frame's known_divergence entry for host_os, or None. Each entry
    names the host, the tracker item and why; another host ignores it. A
    misspelt host ("Windows", "win") would silently never match, so it
    stops the check on every host."""
    found = None
    for k in fr.get("known_divergence", []):
        if k.get("host") not in KNOWN_HOSTS:
            sys.exit(
                f"golden: {fr['name']}: known_divergence host {k.get('host')!r} is not "
                + " or ".join(KNOWN_HOSTS)
            )
        if host_os and k["host"] == host_os and found is None:
            if not k.get("item"):
                sys.exit(f"golden: {fr['name']}: a known_divergence entry needs an item")
            found = k
    return found


VERDICT_HEADS = ("EXACT", "CLOSE", "FAIL", "INCOMPLETE", "MISSING", "NEWVIEW")


def report_known(tag, out, rc, known, host_os, ordinary=False):
    """Print a known-divergence frame's verdict and return its rcs entry.
    An ordinary outside-limits FAIL (ordinary: check_frame's info) is
    KNOWN, never a pass: ("known", tag, item, False). A size mismatch, a
    missing reference or a wrong screen at any pace stays FAIL: the marking
    covers the divergence its item describes, not a new regression on that
    host. A frame that now passes is KNOWN-NOW-PASSES, ("known", tag, item,
    True), so the marking is dropped once the fix lands. An INCOMPLETE
    stays 2: an unjudged frame confirms nothing, known or not."""
    item = known["item"]
    why = f" ({known['why']})" if known.get("why") else ""
    if rc == 2:
        sys.stdout.write(out)
        print(f"         marked as known on {host_os}: {item}{why}; not judged here")
        return 2
    if rc == 1 and not ordinary:
        sys.stdout.write(out)
        print(
            f"         marked as known on {host_os}: {item}, but this is not an ordinary"
            " outside-limits compare (size, missing reference or wrong screen); a FAIL"
        )
        return 1
    # The verdict line, not a WARNING about a missing reference before it.
    lines = out.splitlines(keepends=True)
    at = next((i for i, x in enumerate(lines) if x.split(" ", 1)[0] in VERDICT_HEADS), 0)
    first = lines[at].rstrip("\n") if lines else ""
    rest = "".join(lines[:at] + lines[at + 1 :])
    head, _, detail = first.partition(" ")
    detail = detail.lstrip()
    if rc == 0:
        print(f"KNOWN-NOW-PASSES {detail}")
        print(
            f"         was {head}; marked as known on {host_os}: {item}{why}."
            " Drop its known_divergence once the fix is confirmed"
        )
    else:
        print(f"KNOWN    {detail}")
        print(f"         known divergence on {host_os}: {item}{why}; not counted as a pass")
    sys.stdout.write(rest)
    return ("known", tag, item, rc == 0)


# The floor of each limit on a backend that recorded no reference (see
# "Backend limits" above), unless golden.json's compare.backends names it.
# gles: measured on BLiNX 1's attract against the Metal and CPU references
# (gles-backend P2).
BACKEND_LIMITS = {
    "gles": {
        "pixel_tol": 24,
        "max_channel_mae": 3.0,
        "max_bad_fraction": 0.03,
        "max_tile_bad_fraction": 0.25,
    },
}
LIMIT_KEYS = ("pixel_tol", "max_channel_mae", "max_bad_fraction", "max_tile_bad_fraction")


def backend_limits(fr, th, backend):
    """fr with each limit raised to backend's floor (compare.backends, else
    BACKEND_LIMITS), or fr itself for a backend with none."""
    floor = th.get("backends", {}).get(backend, BACKEND_LIMITS.get(backend))
    if not floor:
        return fr
    out = dict(fr)
    for k in LIMIT_KEYS:
        if k in floor:
            out[k] = max(fr.get(k, th[k]), floor[k])
    return out


def check_frame(scen, d, fr, sc, th, window, batches, times, backend, keep, info=None):
    """One frame of check: print its verdict and return its rc (0 pass, 1
    FAIL, 2 INCOMPLETE, None when skipped on this backend). info, when
    given, gains ordinary=True for a FAIL that is a plain outside-limits
    compare under the frame's pace_fail_bad (what a known divergence may
    cover)."""
    if info is None:
        info = {}
    fr = backend_limits(fr, th, backend)
    tag = f"{scen}/{fr['name']} (dump {fr['dump']}, present {fr['dump'] * 60 + 1})"
    if skipped_on(fr, sc, backend):
        print(
            f"SKIP     {tag}: not checked on the {backend} backend "
            f"({fr.get('skip_why', sc.get('skip_why', 'see golden.json'))})"
        )
        return None
    refs = frame_refs(fr)
    if refs[0][1] is None:
        print(
            f"NOREF    {tag}: no reference yet; record one with golden reference"
            f" {scen} {fr['name']} LABEL DIR"
        )
        return 2
    targets = frame_targets(d, fr, sc, batches)
    multi = len(refs) > 1 or refs[0][0] is not None
    notes = sorted({n for _, n in targets.values() if n})
    if any(p is None for p, _ in targets.values()):
        print(f"INCOMPLETE {tag}: the anchored flip is not checkable in this run")
        for n in notes:
            print("         " + n)
        return 2
    have = {lab: p for lab, (p, _) in targets.items() if os.path.exists(p)}
    if not have:
        p = targets[refs[0][0]][0]
        print(f"MISSING  {tag}: {p} not dumped (run too short or crashed?)")
        for n in notes:
            print("         " + n)
        return 2
    imgs = {p: read_image(p) for p in set(have.values())}
    keep.extend(sorted(imgs))
    mismatch, pnotes = pace_report(fr, sc, th, batches, times, backend)
    notes += pnotes
    hit = [r for r in refs if r[0] in have and pixel_sha(imgs[have[r[0]]]) == r[1]]
    if hit:
        print(f"EXACT    {tag}" + (f" = {hit[0][0]}" if multi else ""))
        for n in notes:
            print("         " + n)
        return 0
    floor = pace_fail_bad(fr, sc, th)
    if "split" in fr:
        if not mismatch:
            rc = check_split(tag, fr, th, refs, have, imgs)
            if rc == 1:
                raw = raw_compares(refs, have, imgs, fr, th)
                info["ordinary"] = len(raw) == len(refs) and all(
                    st["bad_fraction"] < floor for _, st in raw
                )
            for n in notes:
                print("         " + n)
            return rc
        # Pace mismatch: the split verdict stands when it passes
        # (CLOSE) or is already INCOMPLETE (NEWVIEW); a FAIL is
        # INCOMPLETE unless the frame is a wrong screen at any pace.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = check_split(tag, fr, th, refs, have, imgs)
        raw = raw_compares(refs, have, imgs, fr, th)
        if rc == 1:
            gross = bool(raw) and min(st["bad_fraction"] for _, st in raw) >= floor
            rc = 1 if gross else 2
            print(
                (
                    f"FAIL     {tag}: wrong screen at any pace ({mismatch}): "
                    f"every reference off by {100 * floor:.0f}%+ of pixels"
                )
                if gross
                else f"INCOMPLETE {tag}: {mismatch}; the split compare failed, not judged"
            )
            for line in buf.getvalue().splitlines():
                print("         for information: " + line.strip())
        else:
            sys.stdout.write(buf.getvalue())
            if rc == 0:
                print(f"         {mismatch}, but within limits")
        for n in notes:
            print("         " + n)
        for lab, st in raw:
            print("         for information, whole frame vs %s: %s" % (lab, fmt(st)))
        return rc
    tol = fr.get("pixel_tol", th["pixel_tol"])
    mae_lim = fr.get("max_channel_mae", th["max_channel_mae"])
    bad_lim = fr.get("max_bad_fraction", th["max_bad_fraction"])
    tile_lim = fr.get("max_tile_bad_fraction", th["max_tile_bad_fraction"])
    lims = (
        f"(limits mae {mae_lim}, bad {100 * bad_lim:.2f}%, tile {100 * tile_lim:.0f}% at tol {tol})"
    )
    # One result per reference with a PNG and an image: (ok, s, tv, label).
    results, absent = [], []
    for ref in refs:
        if not os.path.exists(ref[2]):
            absent.append(ref)
            continue
        if ref[0] not in have:
            continue
        ok, s, tv = compare(imgs[have[ref[0]]], ref[2], fr, th)
        results.append((ok, s, tv, ref[0]))
    for ref in absent:
        sha = pixel_sha(next(iter(imgs.values())))
        print(
            f"{'WARNING ' if results else 'FAIL    '} {tag}: no reference PNG at {ref[2]} "
            f"(got {sha[:16]}, want {ref[1][:16]})"
        )
        print("         " + missing_ref_hint(fr, ref))
    if not results:
        return 1
    # Report the passing reference, else the closest one.
    ok, s, tv, label = max(
        results,
        key=lambda r: (r[0], r[1] is not None, -(r[1]["bad_fraction"] if r[1] else 1)),
    )
    name = f" vs {label}" if multi else ""
    if s is None:
        img = imgs[have[label]]
        print(f"FAIL     {tag}{name}: size {img[0]}x{img[1]} differs from the reference")
        return 1
    k = verdict_window(fr)
    target_bad = min((r[1]["bad_fraction"] for r in results if r[1] is not None), default=1)
    if not ok and k and target_bad < floor:
        # Content on its own clock (a menu's background art) sits a few
        # flips either side of the anchored target from run to run: the
        # frame passes when a flip within k of the target does. Not when
        # the target itself is off by pace_fail_bad or more: a black,
        # torn or flickering present on that flip is a regression a
        # clean neighbour must not hide.
        near = []
        for r in refs:
            if r[0] in have and os.path.exists(r[2]):
                b = window_report(d, have[r[0]], r, fr, th, k)
                if b is not None and b[1]:
                    near.append((b, r[0]))
        if near:
            (off, _, ws, wp), label = min(near, key=lambda n: n[0][2]["bad_fraction"])
            notes.insert(
                0,
                "verdict_window +-%d: flip offset %+d passes (%s); the target gave %s"
                % (k, off, os.path.basename(wp), fmt(s)),
            )
            keep.append(wp)
            ok, s, tv = True, ws, None
            name = f" vs {label}" if multi else ""
    rc, why = (0 if ok else 1), ""
    # A missing reference PNG or a size mismatch with any reference is not
    # an ordinary compare, even when another reference compared normally.
    info["ordinary"] = (
        not ok and target_bad < floor and not absent and all(r[1] is not None for r in results)
    )
    if ok:
        head = "CLOSE   "
        if mismatch:
            notes.append(f"{mismatch}, but within limits")
    elif not mismatch:
        head = "FAIL    "
    elif min(r[1]["bad_fraction"] for r in results if r[1] is not None) >= floor:
        # Off at every reference by this much: a wrong screen, which
        # no flip rate explains.
        head, why = "FAIL    ", f"wrong screen at any pace ({mismatch}): "
    else:
        # Wall-time content (the title's cloud movie) sits elsewhere
        # at another flip rate: not a verdict on the rendering.
        head, rc = "INCOMPLETE", 2
        why = f"{mismatch}; outside limits, not judged: "
    print(f"{head} {tag}{name}: {why}{fmt(s)} {lims}")
    for n in notes:
        print("         " + n)
    if multi and not ok:
        for o in results:
            if o[3] != label and o[1] is not None:
                print(f"         vs {o[3]}: {fmt(o[1])}")
    if s.get("presence"):
        print("         presence: " + s["presence"])
    if tv:
        print(
            "         tile %d,%d: %.1f%% of its pixels off (limit %.0f%%)"
            % (tv[0], tv[1], 100 * tv[2], 100 * tv[3])
        )
    else:
        # The printed tile limit is the frame's; say so when a region
        # set the worst tile's limit, or a pass looks like a bug.
        wl, wr = tile_limit(*s["worst_tile_at"], tile_lim, fr.get("regions", []))
        if wr is not None and s["worst_tile"] > tile_lim:
            print(
                "         worst tile is in region %s: limit %.0f%% there"
                % (",".join(map(str, wr["rect"])), 100 * wl)
            )
    ref = [r for r in refs if r[0] == label][0]
    best = window_report(d, have[label], ref, fr, th, window)
    if best is not None:
        keep.append(best[3])
        print(
            "         window +-%d: best flip offset %+d: %s%s"
            % (window, best[0], fmt(best[2]), "" if best[1] else " (outside limits)")
        )
    return rc


def verdict(rcs):
    """Print the run's verdict; exit 1 on any FAIL, else 2 on any
    INCOMPLETE, else 0. A FAIL is never hidden behind an INCOMPLETE. Known
    divergences (report_known) are counted and named, never as a pass: with
    nothing else wrong the verdict is PASS-with-known, exit 0."""
    nf, ni = rcs.count(1), rcs.count(2)
    known = [r for r in rcs if isinstance(r, tuple) and r[0] == "known"]
    counts = ", ".join(
        c
        for c in (
            "%d FAIL" % nf if nf else "",
            "%d INCOMPLETE" % ni if ni else "",
            "%d KNOWN" % len(known) if known else "",
        )
        if c
    )
    for _, tag, item, _ in known:
        print(f"golden: KNOWN {tag}: {item}")
    for _, tag, item, now in known:
        if now:
            print(
                f"golden: KNOWN-NOW-PASSES {tag}: it matches now; drop its"
                f" known_divergence ({item}) once the fix is confirmed"
            )
    if nf:
        print("golden: REGRESSION (%s)" % counts)
        return 1
    if ni:
        print("golden: INCOMPLETE (%s)" % counts)
        return 2
    if known:
        print("golden: PASS-with-known (%s)" % counts)
        return 0
    print("golden: pass")
    return 0


def cmd_dumpat(args):
    """The RECOMP_DEBUG=fb_dump_at= list for SCEN: each frame's flip (60*dump + 1),
    widened by --slack W (default the scenario's dump_slack, else 12; an
    anchored frame's run anchor may sit a few flips from the reference's)
    plus --window K (default 2). --backend B leaves out the frames B skips."""
    if not args:
        sys.exit("golden: dumpat SCEN [--slack W] [--window K] [--backend B]")
    scen, slack, window, backend = args[0], None, 2, None
    it = iter(args[1:])
    for a in it:
        if a == "--slack":
            slack = int(next(it))
        elif a == "--window":
            window = int(next(it))
        elif a == "--backend":
            backend = next(it)
        else:
            sys.exit(f"golden: dumpat: unknown option {a}")
    sc = load_golden()["scenarios"].get(scen)
    if sc is None:
        sys.exit(f"golden: no scenario {scen} in {GOLDEN_JSON}")
    print(dumpat_ranges(sc, slack, window, backend))
    return 0


def skipped_on(fr, sc, backend):
    """Whether frame fr of scenario sc is left unchecked on backend
    (skip_backends, the frame's else the scenario's). None skips nothing."""
    return backend is not None and backend in fr.get("skip_backends", sc.get("skip_backends", []))


def backend_frames(sc, backend=None):
    """sc's frames a run on backend checks: a run plans its dumps and its
    stop only for these, so a frame skipped there neither keeps the run
    going to the time limit nor costs dumps."""
    return [fr for fr in sc["frames"] if not skipped_on(fr, sc, backend)]


def dump_slack(sc, slack=None):
    """(before, after): how far an anchored frame's dumps reach either side
    of its reference flip. dump_slack is a count, or [before, after] when a
    host runs early or late of the reference only: a slower host can reach
    a game's screens hundreds of flips before the Mac, never after, and a
    symmetric slack wide enough for it dumps as many flips that no check
    reads."""
    if slack is None:
        slack = sc.get("dump_slack", 12)
    if isinstance(slack, (list, tuple)):
        if len(slack) != 2 or any(not isinstance(x, int) or x < 0 for x in slack):
            sys.exit("golden: dump_slack is a flip count or [before, after], not %r" % (slack,))
        return slack[0], slack[1]
    return slack, slack


def dumpat_ranges(sc, slack=None, window=2, backend=None):
    """dumpat's list for scenario sc, as the string fb_dump_at takes: the
    frames a run on backend checks (all of them for None)."""
    before, after = dump_slack(sc, slack)
    ranges = []
    for fr in backend_frames(sc, backend):
        f = 60 * fr["dump"] + 1
        w = max(window, verdict_window(fr))
        a = "anchor" in fr
        ranges.append((max(1, f - w - (before if a else 0)), f + w + (after if a else 0)))
    ranges.sort()
    merged = []
    for a, b in ranges:
        if merged and a <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return ",".join("%d-%d" % r if r[0] != r[1] else "%d" % r[0] for r in merged)


def cmd_pulls(args):
    """pulls SCEN LOG [--window K] [--backend B]: the flip_NNNNN.bmp names a
    check of SCEN reads from a run with this flip log: each anchored frame's
    target flip per reference, +-K (default 2, as check's --window), and
    flip 60*dump+1 +-K for the others, leaving out the frames B skips. For
    pulling only those from the bench host."""
    if len(args) < 2:
        sys.exit("golden: pulls SCEN LOG [--window K] [--backend B]")
    scen, log, window, backend = args[0], args[1], 2, None
    it = iter(args[2:])
    for a in it:
        if a == "--window":
            window = int(next(it))
        elif a == "--backend":
            backend = next(it)
        else:
            sys.exit(f"golden: pulls: unknown option {a}")
    sc = load_golden()["scenarios"].get(scen)
    if sc is None:
        sys.exit(f"golden: no scenario {scen} in {GOLDEN_JSON}")
    batches = flip_batches(log)
    want = set()
    dumped = []
    for part in filter(None, dumpat_ranges(sc, backend=backend).split(",")):
        a, _, b = part.partition("-")
        dumped.append((int(a), int(b or a)))
    for fr in backend_frames(sc, backend):
        centres = [60 * fr["dump"] + 1]
        if "anchor" in fr and batches:
            ev = sc.get("anchors", {}).get(fr["anchor"]["event"])
            A = find_anchor(batches, ev, sc.get("anchors")) if ev else None
            if A is not None:
                centres += [
                    A + 60 * fr["dump"] + 1 - ref_anchor_flip(fr, lab)
                    for lab, _, _ in frame_refs(fr)
                ]
        w = max(window, verdict_window(fr))
        for c in centres:
            want.update(range(max(1, c - w), c + w + 1))
    for f in sorted(want):
        if any(a <= f <= b for a, b in dumped):  # only what the run dumped
            print("flip_%05d.bmp" % f)
    return 0


def cmd_anchors(args):
    """Each scenario's anchor events as found in LOG."""
    if len(args) != 1:
        sys.exit("golden: anchors LOG")
    b = flip_batches(args[0])
    if not b:
        sys.exit(f"golden: no flip-log lines in {args[0]} (RECOMP_TRACE=flip)")
    for scen, sc in load_golden()["scenarios"].items():
        for name, ev in sc.get("anchors", {}).items():
            print("%s\t%s\t%s" % (scen, name, find_anchor(b, ev, sc.get("anchors"))))
    return 0


def record_anchor(fr, sc, d, scen):
    """For recording an anchored frame from run dir d: the run's anchor flip
    (it becomes the reference's), or exit if the run's log lacks it, since a
    reference with the wrong anchor flip would shift every later check."""
    if "anchor" not in fr:
        return None
    ev = sc.get("anchors", {}).get(fr["anchor"]["event"])
    if ev is None:
        sys.exit(f"golden: {fr['name']}: no anchor event {fr['anchor']['event']!r} in its scenario")
    log = run_log(d, {}, scen)
    batches = flip_batches(log) if log else None
    A = find_anchor(batches, ev, sc.get("anchors")) if batches else None
    if A is None:
        sys.exit(
            f"golden: {scen}/{fr['name']}: anchor {fr['anchor']['event']} not found in "
            f"{log or 'the run (no game-stdio.log next to ' + d + ')'}; not recording"
        )
    return A


def record_pace(fr, sc, d, scen, A):
    """The recording run's pace from its anchor flip A to the recorded
    flip (60*dump + 1), rounded, or None if its log has no flip times."""
    if A is None:
        return None
    log = run_log(d, {}, scen)
    p = pace(flip_times(log) if log else None, A, 60 * fr["dump"] + 1)
    return None if p is None else round(p, 2)


def cmd_record(args):
    """All or nothing: every frame must exist and decode before any reference
    changes; PNGs and the JSON are written as .tmp files and renamed last, so
    a short run cannot leave new PNGs next to old hashes."""
    g = load_golden()
    only = None
    if "--allow-enhance" in args:
        sys.exit(
            "golden: --allow-enhance is for evaluating runs (check); references"
            " are recorded from stock runs only"
        )
    if args[:1] == ["--only"] and len(args) > 1:
        only, args = set(args[1].split(",")), args[2:]
    dirs = parse_scen_args(args)
    todo, missing = [], []
    for scen, d in dirs.items():
        if scen not in g["scenarios"]:
            sys.exit(f"golden: no scenario {scen} in {GOLDEN_JSON}")
        for fr in g["scenarios"][scen]["frames"]:
            if only is not None and fr["name"] not in only:
                continue
            if "references" in fr:
                if only is not None:
                    sys.exit(
                        f"golden: {fr['name']} has references; record one with "
                        f"golden.py reference {scen} {fr['name']} LABEL DIR"
                    )
                print(
                    f"golden: {scen}/{fr['name']} has references ("
                    + ",".join(r["label"] for r in fr["references"])
                    + "); left as they are (golden.py reference records one)"
                )
                continue
            p = dump_image_path(d, fr["dump"])
            A = record_anchor(fr, g["scenarios"][scen], d, scen)
            (todo if os.path.exists(p) else missing).append((scen, fr, p, A))
    if only is not None:
        unknown = only - {t[1]["name"] for t in todo + missing}
        if unknown:
            sys.exit(
                "golden: --only names no frame in these scenarios: " + ",".join(sorted(unknown))
            )
    if missing:
        for scen, fr, p, _ in missing:
            print(f"MISSING  {scen}/{fr['name']}: {p}")
        print("golden: not recording: frames missing; references unchanged")
        return 2
    os.makedirs(FRAMES_DIR, exist_ok=True)
    renames = []
    try:
        for scen, fr, p, A in todo:
            img = read_image(p)
            fr["sha256"] = pixel_sha(img)
            fr["size"] = [img[0], img[1]]
            if A is not None:
                fr["anchor"]["ref_flip"] = A
                fr["anchor"]["why"] = "the recording run's anchor (golden.py record, %s)" % (
                    os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(p))))
                )
                P = record_pace(fr, g["scenarios"][scen], os.path.dirname(p), scen, A)
                if P is None:
                    fr["anchor"].pop("ref_pace", None)
                else:
                    fr["anchor"]["ref_pace"] = P
            dst = os.path.join(FRAMES_DIR, fr["name"] + ".png")
            write_png(dst + ".tmp", *img)
            renames.append((dst + ".tmp", dst))
            print(
                f"recorded {scen}/{fr['name']} dump {fr['dump']} {fr['sha256'][:16]}"
                + ("" if A is None else f" (anchor {fr['anchor']['event']} at flip {A})")
            )
        with open(GOLDEN_JSON + ".tmp", "w", encoding="utf-8") as f:
            json.dump(g, f, indent=2)
            f.write("\n")
        renames.append((GOLDEN_JSON + ".tmp", GOLDEN_JSON))
    except BaseException:
        for tmp, _ in renames:
            if os.path.exists(tmp):
                os.remove(tmp)
        raise
    for tmp, dst in renames:
        os.replace(tmp, dst)
    return 0


def cmd_reference(args):
    """reference SCEN NAME LABEL DIR: DIR's dump of frame NAME becomes its
    reference LABEL. A frame with a single sha256 is turned into a list."""
    if len(args) != 4:
        sys.exit("golden: reference SCEN NAME LABEL DIR")
    scen, name, label, d = args
    if not label or not all(c.isalnum() or c in "-_" for c in label):
        sys.exit(f"golden: bad label {label!r} (letters, digits, - and _)")
    g = load_golden()
    sc = g["scenarios"].get(scen)
    if sc is None:
        sys.exit(f"golden: no scenario {scen} in {GOLDEN_JSON}")
    frs = [f for f in sc["frames"] if f["name"] == name]
    if not frs:
        sys.exit(f"golden: no frame {name} in {scen}")
    fr = frs[0]
    p = dump_image_path(d, fr["dump"])
    if not os.path.exists(p):
        print(f"MISSING  {scen}/{name}: {p}")
        return 2
    if "references" not in fr and "sha256" in fr:
        sys.exit(f"golden: {name} has a single reference; give it a `references` list first")
    A = record_anchor(fr, sc, d, scen)
    img = read_image(p)
    entry = {"label": label, "sha256": pixel_sha(img), "size": [img[0], img[1]]}
    if A is not None:
        entry["anchor_flip"] = A
        P = record_pace(fr, sc, d, scen, A)
        if P is not None:
            entry["pace"] = P
    refs = [r for r in fr.get("references", []) if r["label"] != label]
    refs.append(entry)
    refs.sort(key=lambda r: r["label"])
    fr["references"] = refs
    os.makedirs(FRAMES_DIR, exist_ok=True)
    dst = os.path.join(FRAMES_DIR, f"{name}.{label}.png")
    write_png(dst + ".tmp", *img)
    with open(GOLDEN_JSON + ".tmp", "w", encoding="utf-8") as f:
        json.dump(g, f, indent=2)
        f.write("\n")
    os.replace(dst + ".tmp", dst)
    os.replace(GOLDEN_JSON + ".tmp", GOLDEN_JSON)
    print(f"recorded {scen}/{name} reference {label} dump {fr['dump']} {entry['sha256'][:16]}")
    return 0


# RECOMP_HDD_DIR=@seed:PATH in a scenario's env: every run boots on its own
# copy of the hdd tree at PATH (relative to the game root; gitignored, as the
# reference frames are: it holds a save game and the title's cache), so a
# scenario can start from a save without touching anyone's own saves.
HDD_SEED = "@seed:"


def hdd_seed(env):
    """The hdd seed path a scenario env names (relative to the game root),
    or None."""
    v = env.get("RECOMP_HDD_DIR", "")
    return v[len(HDD_SEED) :] if v.startswith(HDD_SEED) else None


class SeedError(ValueError):
    pass


class SeedMissing(SeedError):
    pass


def seed_dir(seed, root=None, game_files=None):
    """The real path of hdd seed `seed`, checked: a non-empty path relative
    to the game root, with no ".." part, whose real path sits strictly
    under the root's and is neither it nor the game files (game_files,
    default root/game_files), a directory with a UDATA/ (the save the
    scenario boots on: without one the runtime falls back to the game
    dir's) and no symlink anywhere in it. Every copy of a seed (golden run,
    bench golden's rsync to the host, run_game.sh's copy there) starts
    here: a seed of "" or "../x" would have rsync --delete empty the wrong
    host directory, and a symlinked UDATA would let a run save into
    whatever it points at, a player's own saves included. SeedMissing when
    the path is fine but not on disk; SeedError for the rest."""
    root = root or REPO
    if not seed or os.path.isabs(seed) or seed.startswith("~"):
        raise SeedError("hdd seed %r: a path relative to the game root, please" % seed)
    if ".." in seed.replace("\\", "/").split("/"):
        raise SeedError("hdd seed %r: no '..' in a seed path" % seed)
    real_root = os.path.realpath(root)
    real = os.path.realpath(os.path.join(root, seed))
    if real == real_root or os.path.commonpath([real, real_root]) != real_root:
        raise SeedError("hdd seed %r: %s is not inside the game root %s" % (seed, real, real_root))
    gf = os.path.realpath(game_files or os.path.join(root, "game_files"))
    if real == gf or os.path.commonpath([real, gf]) == gf:
        raise SeedError("hdd seed %r: inside the game files %s" % (seed, gf))
    if not os.path.isdir(real):
        raise SeedMissing("no hdd seed %s/" % seed)
    if not os.path.isdir(os.path.join(real, "UDATA")):
        raise SeedError("hdd seed %r: no UDATA/ in it (the save it boots on)" % seed)
    for d, dirs, files in os.walk(real):
        for n in dirs + files:
            if os.path.islink(os.path.join(d, n)):
                raise SeedError(
                    "hdd seed %r: %s is a symlink; a seed holds plain files only"
                    % (seed, os.path.relpath(os.path.join(d, n), real))
                )
    return real


def seeds_missing(g, game_files=None):
    """Name every scenario whose hdd seed or pad script file is not on disk
    or not a safe one (seed_dir, pad_file); True if any."""
    miss = False
    for scen in g["scenarios"]:
        env = scenario_env(g, scen)
        seed = hdd_seed(env)
        if seed is not None:
            try:
                seed_dir(seed, REPO, game_files)
            except SeedMissing:
                print(
                    f"golden: {scen}: no hdd seed {seed}/ (RECOMP_HDD_DIR=@seed:; private, "
                    "never in git: copy it in from where golden.json's notes say)"
                )
                miss = True
            except SeedError as e:
                print(f"golden: {scen}: {e}")
                miss = True
        pad = pad_seed(env)
        if pad is not None:
            try:
                pad_file(pad, REPO, game_files)
            except SeedMissing:
                print(
                    f"golden: {scen}: no pad script {pad} (RECOMP_PAD_SCRIPT=@; private, "
                    "never in git: copy it in from where golden.json's notes say)"
                )
                miss = True
            except SeedError as e:
                print(f"golden: {scen}: {e}")
                miss = True
    return miss


# RECOMP_PAD_SCRIPT=@PATH in a scenario's env, PATH relative to the game
# root: a recorded route (golden play --record) too long to inline. A
# recording runs to thousands of steps, past the 32767 characters Windows
# allows one variable, and it is a person's play, kept private beside the
# hdd seeds. golden run starts the game in the root, so the runtime reads
# PATH as it is; bench golden ships it as it ships a seed.


def pad_seed(env):
    """The pad script file a scenario env names (RECOMP_DEBUG's
    pad_script=@PATH, or the older RECOMP_PAD_SCRIPT=@PATH; PATH relative to
    the game root), or None. An absolute or ~ @path never gets here:
    load_golden refuses it (check_pad_scripts)."""
    from .pad_script import script_of

    for v in (script_of(env.get("RECOMP_DEBUG")), env.get("RECOMP_PAD_SCRIPT")):
        if not v or not v.startswith("@") or v.startswith(HDD_SEED):
            continue
        # A path has no commas; what follows one is the list's next key.
        path = v[1:].split(",", 1)[0]
        return None if os.path.isabs(path) or path.startswith("~") else path
    return None


_PAD_LOADED = re.compile(r"PAD: script of (\d+) step")


def pad_steps_expected(env, root=None):
    """The step count of the pad script a scenario env names, as the CLI's
    parser reads it, or None when there is none to count here (no script,
    an HDD seed's, or a file not on disk: seeds_missing names that)."""
    from .pad_script import PadScriptError, parse, script_of

    v = script_of(env.get("RECOMP_DEBUG"))
    if v is None:
        v = env.get("RECOMP_PAD_SCRIPT")
    if not v:
        return None
    if v.startswith(HDD_SEED):
        return None
    if v.startswith("@"):
        path = v[1:].split(",", 1)[0]
        try:
            with open(os.path.join(root or REPO, path), encoding="utf-8") as f:
                v = f.read()
        except OSError:
            return None
    try:
        return len(parse(v))
    except PadScriptError:
        return None  # load_golden refuses it before any run


def pad_steps_loaded(log):
    """The step count the runtime printed ("PAD: script of N step(s)") in
    a run's log, or None without the line."""
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = _PAD_LOADED.search(line)
                if m:
                    return int(m.group(1))
    except (OSError, TypeError):
        pass
    return None


def check_pad_steps(scen, env, log):
    """None when the run's runtime loaded the scenario's whole pad script,
    else (rc, line): a run whose route did not play cannot pass or fail on
    its frames. A different count is an older toolkit's parser, or a step
    the runtime refuses that the CLI takes: FAIL. No count line at all:
    INCOMPLETE."""
    want = pad_steps_expected(env)
    if want is None or not log:
        return None
    got = pad_steps_loaded(log)
    if got is None:
        return 2, (
            f"INCOMPLETE {scen}: the run's log has no 'PAD: script of N step(s)'"
            f" line; the scenario's pad script has {want} step(s), frames not compared"
        )
    if got != want:
        return 1, (
            f"FAIL     {scen}: the runtime loaded {got} pad script step(s), the"
            f" scenario's script has {want} (a toolkit whose parser reads it"
            " differently, or a step it refuses); frames not compared"
        )
    return None


def pad_file(path, root=None, game_files=None):
    """The real path of pad script file `path`, checked as seed_dir checks a
    seed (relative, no "..", strictly under the root, outside the game
    files), and a regular file that is no symlink. SeedMissing when the path
    is fine but not on disk; SeedError for the rest."""
    root = root or REPO
    if not path or ".." in path.replace("\\", "/").split("/"):
        raise SeedError("pad script %r: a path under the game root with no '..', please" % path)
    real_root = os.path.realpath(root)
    full = os.path.join(root, path)
    real = os.path.realpath(full)
    if real == real_root or os.path.commonpath([real, real_root]) != real_root:
        raise SeedError(
            "pad script %r: %s is not inside the game root %s" % (path, real, real_root)
        )
    gf = os.path.realpath(game_files or os.path.join(root, "game_files"))
    if os.path.commonpath([real, gf]) == gf:
        raise SeedError("pad script %r: inside the game files %s" % (path, gf))
    if os.path.islink(full):
        raise SeedError("pad script %r: a symlink; it must be a plain file" % path)
    if not os.path.exists(real):
        raise SeedMissing("no pad script %s" % path)
    if not os.path.isfile(real):
        raise SeedError("pad script %r: not a file" % path)
    return real


def scenario_env(g, scen):
    """golden.json's env for scen: the shared pins, then the scenario's."""
    env = dict(g.get("env", {}))
    for k, v in g["scenarios"][scen].get("env", {}).items():
        # The list variables add up; any other pin is replaced.
        if k in ("RECOMP_TRACE", "RECOMP_DEBUG") and env.get(k):
            v = env[k] + "," + v
        env[k] = v
    return env


def cmd_plan(args):
    g = load_golden()
    for scen, sc in g["scenarios"].items():
        env = scenario_env(g, scen)
        print(
            "%s\t%d\t%s\t%s"
            % (
                scen,
                sc["seconds"],
                sc.get("min_flips", 0),
                " ".join(f"{k}={v}" for k, v in env.items()),
            )
        )
    return 0


def cmd_pad(args):
    """golden pad REC [--from F] [--to F] [--shift N]: print the recording's
    steps as one comma-joined pad_script, for golden.json."""
    from .pad_script import PadScriptError, from_record, to_script

    opts, rec = {"--from": None, "--to": None, "--shift": 0}, None
    it = iter(args)
    for a in it:
        if a in opts:
            try:
                opts[a] = int(next(it))
            except (StopIteration, ValueError):
                print("golden pad: %s takes a flip count" % a, file=sys.stderr)
                return 2
        elif rec is None and not a.startswith("-"):
            rec = a
        else:
            print("golden pad: unexpected %s" % a, file=sys.stderr)
            return 2
    if rec is None:
        print("golden pad: usage: golden pad REC [--from F] [--to F] [--shift N]", file=sys.stderr)
        return 2
    try:
        with open(rec, encoding="utf-8") as f:
            steps = from_record(f.read(), opts["--from"], opts["--to"], opts["--shift"])
    except OSError as e:
        print("golden pad: %s" % e, file=sys.stderr)
        return 1
    except PadScriptError as e:
        print("golden pad: %s" % e, file=sys.stderr)
        return 1
    print(to_script(steps))
    if steps:
        print(
            "golden pad: %d steps, flips %d..%d"
            % (len(steps), steps[0].at, max(s.at + s.hold for s in steps)),
            file=sys.stderr,
        )
    return 0


def cmd_frames(args):
    """frames SCEN [--backend B]: the dump indices of SCEN's frames, leaving
    out the ones B skips."""
    backend = args[2] if args[1:2] == ["--backend"] and len(args) > 2 else None
    for fr in backend_frames(load_golden()["scenarios"][args[0]], backend):
        print("%04d" % fr["dump"])
    return 0


def cmd_diff(args):
    a, b = read_image(args[0]), read_image(args[1])
    tol = int(args[2]) if len(args) > 2 else 8
    sa, sb = pixel_sha(a), pixel_sha(b)
    s = stats(a, b, tol)
    print(
        f"{'same' if sa == sb else 'differ'}  {sa[:16]} {sb[:16]}  "
        + (fmt(s) if s else "size differs")
    )
    return 0 if sa == sb else 1


def warn_running_game():
    """A game outside the run (the installed copy, or one started by hand)
    makes a Metal or CPU golden run's timing-sensitive frames noisy. Warn
    only: on the Mac nothing holds a run lock that would make the match
    certainly foreign, and the caller may be running the game on purpose."""
    try:
        # The CLI's matcher, for the exe the game's manifest names.
        from . import manifest
        from . import running_game as rg

        exe = manifest.load(REPO).exe_name
        games = rg.find_games(rg.list_processes(exe), os.getpid(), exe)
    except Exception:  # a listing failure must never fail a golden check
        return
    for pid, cmd in games:
        print(
            "golden: WARNING a game process is running (pid %d: %s); a run "
            "overlapping it has noisy timings" % (pid, cmd[:160]),
            file=sys.stderr,
        )


def main(argv=None):
    argv = take_config(sys.argv[1:] if argv is None else list(argv))
    if len(argv) < 1:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd in ("dumpat", "check", "prune"):
        warn_running_game()
    if cmd == "run":
        from .golden_run import cmd_run

        return cmd_run(args)
    if cmd == "play":
        from .golden_run import cmd_play

        return cmd_play(args)
    return {
        "check": cmd_check,
        "record": cmd_record,
        "diff": cmd_diff,
        "plan": cmd_plan,
        "frames": cmd_frames,
        "refs": cmd_refs,
        "reference": cmd_reference,
        "dumpat": cmd_dumpat,
        "anchors": cmd_anchors,
        "pulls": cmd_pulls,
        "pad": cmd_pad,
        "prune": cmd_prune,
    }.get(cmd, lambda a: (print(__doc__), 2)[1])(args)


if __name__ == "__main__":
    sys.exit(main())
