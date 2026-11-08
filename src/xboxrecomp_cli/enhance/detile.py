"""The detile mark: a world entry the runtime samples hex-tiled when the player
turns textures.detile on (toolkit src/d3d/nv2a_hex_tile.h, texture-pack v4's
FLAG_DETILE_HEX). Three copies of the tile, each moved by an offset fixed per
cell of a triangle grid, blend into a surface that no longer repeats. That
suits organic ground (rock, sand, grass, dirt) and breaks anything drawn in
lines: a brick course or a plank's joint is cut and shifted at every cell
seam. So a row asks for it (`detile = "hex"`), the trace must show the
entry repeating on both axes (tiles.TILE), and the texels have the last
word: a tile with a line across it, or one that is not opaque, is refused,
whatever the row says.

The mark changes no texel; the payload is the same with or without it.

An image is (w, h, rgba), RGBA bytes top down, as in edges.
"""

from . import tiles

MODES = ("none", "hex")
# A brick course or a plank joint is a row (or column) of texels whose step to
# the next row is far over the tile's usual step. Noise of a rock or sand's
# kind keeps its busiest row near the median (each row's mean is over a whole
# side of texels); a one-texel mortar line puts its two edges at several
# times it. On one game's tiles rock and ground read 1.3 to 2.4 and a brick
# wall 3.35; a tread plate (2.37) and a riveted panel (2.94) pass, having no
# one line that stands out: the guard catches lines, the row picks the tile.
LINE_RATIO = 3.0
# A near-flat tile's median step is a texel's noise: the floor keeps a faint
# stain from reading as a line over it.
STEP_FLOOR = 2.0
# Under this many texels on a side there are too few rows to tell a line
# from detail.
MIN_SIDE = 8
# The copies blend alpha with the same weights as colour, so a cutout's
# alpha-test edge, a colour key's hole or a blended layer's coverage would
# move at every cell; an alpha-only format's colour is a constant, which the
# blend's luminance term cannot read. A tile with any texel under this alpha
# is refused. The game's rock and ground tiles are opaque (255 throughout).
OPAQUE_MIN = 250


def _luma(rgba):
    return [
        0.299 * rgba[i] + 0.587 * rgba[i + 1] + 0.114 * rgba[i + 2] for i in range(0, len(rgba), 4)
    ]


def _median(vals):
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def line_ratios(w, h, rgba):
    """(across, down): the largest mean step from one row to the next over the
    median of those means, wrapping at the edge as the tile does; then the same
    for columns. A line across the tile shows in the first, a line down it in
    the second."""
    y = _luma(rgba)
    rows = [
        sum(abs(y[j * w + i] - y[((j + 1) % h) * w + i]) for i in range(w)) / w for j in range(h)
    ]
    cols = [sum(abs(y[j * w + i] - y[j * w + (i + 1) % w]) for j in range(h)) / h for i in range(w)]
    return tuple(max(v) / max(STEP_FLOOR, _median(v)) for v in (rows, cols))


def lines(w, h, rgba, ratio=LINE_RATIO):
    """True when the tile has a line across or down it (bricks, planks, tiles
    of a floor): its hex blend would shift the line at every cell."""
    return any(r > ratio for r in line_ratios(w, h, rgba))


def opaque(rgba, floor=OPAQUE_MIN):
    """True when every texel's alpha is at or over floor."""
    return min(rgba[3::4], default=255) >= floor


def decide(mode, kind, mode_u, mode_v, entry, w, h, rgba):
    """(mark, note): whether the entry carries the mark, and why not when the
    row asked for it (None when it did not ask, or the mark holds)."""
    if mode != "hex":
        return False, None
    if kind != "world":
        return False, "detile: only world entries"
    if not mode_u == mode_v == "wrap":
        return False, "detile: does not wrap both ways"
    k = tiles.kind(entry)
    # The trace must show it repeating both ways (uv_span over
    # tiles.REPEATS), or there is no repeat to hide; an untraced entry is not
    # taken on the row's word.
    if k is None:
        return False, "detile: untraced (inventory --tiles after a tex_mag trace)"
    if k != tiles.TILE:
        return False, "detile: not a tile in the trace (%s)" % k
    if w < MIN_SIDE or h < MIN_SIDE:
        return False, "detile: too small to check for lines"
    if not opaque(rgba):
        return False, "detile: refused, not opaque (alpha test, key or blend)"
    if lines(w, h, rgba):
        return False, "detile: refused, lines across the tile (bricks, planks)"
    return True, None
