"""The sharpen pass (`sharpen = { radius, amount, threshold }`): an unsharp
mask on the upscaled colour, after the down-to-scale and before `dering`.

A model that keeps a plain wall plain (no drawn outlines) tends to be soft;
an unsharp mask after the shrink gives back the edge contrast without the
model's own inventions, and the dering clamp after it takes the overshoot
the mask puts next to a hard edge.

All integer, so a pack is the same bytes on any machine:
- the blur is a binomial kernel, `radius` 1 (1 4 6 4 1, sigma 1) or 2 (the
  17 taps of C(16, k), sigma 2), made as that many [1, 1] passes each way
  and rounded once at the end;
- the blur weighs each texel by its alpha (premultiplied colour over the
  blurred alpha): a clear texel's colour is nothing the player sees, and
  read plainly it would put a bright or dark ring on the opaque texels of a
  cut-out's edge. With every texel opaque this is the plain blur, and a
  texel with no opaque texel in reach (or clear itself) is left alone;
- each colour value becomes p + d * amount256 / 256 with d = p - blur,
  rounded half away from zero (so +d and -d move alike), held to 0..255,
  with amount256 the amount in 256ths; a d no larger than `threshold` is
  left alone;
- alpha is never touched: a cut-out's edge is the game's coverage.

The image it is given is the padded one the build upscaled, so past the
texture's own edge it reads the address mode's texels (wrap, mirror or
clamp, edges.py); the image's outer edge repeats, which only the pad sees.
"""

from operator import add

# The passes of [1, 1] per axis, by radius: the kernel's taps are passes + 1.
PASSES = {1: 4, 2: 16}
RADII = tuple(PASSES)
MAX_AMOUNT = 2.0


def amount256(amount):
    """The amount in 256ths, as the config's number rounds to."""
    return int(round(amount * 256))


def ok(v):
    """Whether a config's `sharpen` table is one: radius 1 or 2, amount 0 to
    2, threshold 0 to 255 (both optional but amount)."""
    if not isinstance(v, dict) or "amount" not in v:
        return False
    if set(v) - {"radius", "amount", "threshold"}:
        return False
    r, a, th = v.get("radius", 1), v["amount"], v.get("threshold", 0)
    return (
        type(r) is int
        and r in RADII
        and type(a) in (int, float)
        and 0 <= a <= MAX_AMOUNT
        and type(th) is int
        and 0 <= th <= 255
    )


def params(v):
    """(radius, amount256, threshold) of a valid table."""
    return v.get("radius", 1), amount256(v["amount"]), v.get("threshold", 0)


def _blur(w, h, rgba, n):
    """Each value's binomial sum over (n + 1) taps each way, not yet divided:
    rows of w * 4 ints. The interleaved row is summed with its neighbour four
    values on, so every channel passes at once."""
    r = n // 2
    rows = []
    for y in range(h):
        row = rgba[y * w * 4 : (y + 1) * w * 4]
        line = list(row[:4]) * r + list(row) + list(row[-4:]) * r
        for _ in range(n):
            line = list(map(add, line[:-4], line[4:]))
        rows.append(line)
    rows = [rows[0]] * r + rows + [rows[-1]] * r
    for _ in range(n):
        rows = [list(map(add, a, b)) for a, b in zip(rows, rows[1:])]
    return rows


def _move(v, d, amount, threshold):
    if -threshold <= d <= threshold:
        return v
    m = (amount * abs(d) + 128) >> 8
    v = v + m if d > 0 else v - m
    return 0 if v < 0 else 255 if v > 255 else v


def apply(w, h, rgba, radius, amount, threshold=0):
    """`rgba` (w by h) with its colour sharpened; `amount` in 256ths."""
    if amount == 0:
        return bytes(rgba)
    n = PASSES[radius]
    shift = 2 * n
    half = 1 << (shift - 1)
    stride = w * 4
    out = bytearray(rgba)
    alphas = rgba[3::4]
    if alphas.count(255) == len(alphas):
        for y, line in enumerate(_blur(w, h, rgba, n)):
            p = rgba[y * stride : (y + 1) * stride]
            out[y * stride : (y + 1) * stride] = bytes(
                _move(v, v - ((s + half) >> shift), amount, threshold) for v, s in zip(p, line)
            )
    else:
        pm = []
        for i in range(0, len(rgba), 4):
            a = rgba[i + 3]
            pm += (rgba[i] * a, rgba[i + 1] * a, rgba[i + 2] * a, a)
        for y, line in enumerate(_blur(w, h, pm, n)):
            for x in range(w):
                o = y * stride + x * 4
                sa = line[x * 4 + 3]
                if not sa or not rgba[o + 3]:
                    continue
                for c in range(3):
                    v = rgba[o + c]
                    b = (2 * line[x * 4 + c] + sa) // (2 * sa)  # rounded half up
                    out[o + c] = _move(v, v - b, amount, threshold)
    # Alpha as it came.
    out[3::4] = rgba[3::4]
    return bytes(out)
