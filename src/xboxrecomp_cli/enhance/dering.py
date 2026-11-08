"""The de-ringing clamp (`dering = true`): each upscaled pixel kept inside
the range of the texels around its source texel.

A CNN model sharpens, and a Lanczos down-to-scale overshoots: at a hard edge
against a saturated flat fill (a portrait's green frame) the pixels next to
it swing past anything the source holds there, which reads as a coloured
fringe. Clamped per channel to the min and max of the source's 3x3 window,
the overshoot goes and the detail inside the range stays.

The source is the image the upscaler was given: padded by the address mode
and split as sent, so the window at an edge is the one the model saw.
"""


def _window(w, h, rgba):
    """(lo, hi) per channel of each texel's 3x3 window, as lists of rows of
    w * 4 values; the image's own edge repeats past it."""

    def three(a, b, c, f):
        return list(map(f, a, b, c))

    rows_lo, rows_hi = [], []
    for y in range(h):
        row = list(rgba[y * w * 4 : (y + 1) * w * 4])
        # The left and right neighbour of each value, the same channel.
        left = row[:4] + row[:-4]
        right = row[4:] + row[-4:]
        rows_lo.append(three(left, row, right, min))
        rows_hi.append(three(left, row, right, max))
    lo, hi = [], []
    for y in range(h):
        up, down = max(y - 1, 0), min(y + 1, h - 1)
        lo.append(three(rows_lo[up], rows_lo[y], rows_lo[down], min))
        hi.append(three(rows_hi[up], rows_hi[y], rows_hi[down], max))
    return lo, hi


def _widen(row, s):
    """A row of w texels' values as w * s pixels': each texel's four repeated."""
    out = []
    for i in range(0, len(row), 4):
        out += row[i : i + 4] * s
    return out


def clamp(w, h, src, out, s):
    """`out` (w * s by h * s, RGBA) with each pixel clamped to the window of
    its source texel (x // s, y // s) in `src` (w by h, RGBA)."""
    if len(out) != w * s * h * s * 4:
        raise ValueError("%d bytes is not %dx%d at %dx" % (len(out), w, h, s))
    lo, hi = _window(w, h, src)
    stride = w * s * 4
    rows = []
    for y in range(h):
        wlo, whi = _widen(lo[y], s), _widen(hi[y], s)
        for k in range(s):
            off = (y * s + k) * stride
            row = out[off : off + stride]
            rows.append(bytes(map(min, map(max, row, wlo), whi)))
    return b"".join(rows)
