"""Tone flattening of a repeating texture before its upscale: a tile's
low-frequency tone (a moss blotch, a dark stain, a lighter band) is what the
eye picks out as the repeat once the surface shows a few periods, more than
its detail. Each channel is divided by its own wrap-periodic blur, its sigma
an eighth of the tile, so the tile keeps its texels' detail and mean
colour while the blotches flatten. Opt-in per row (`tone = "flatten"`), and
only on a texture that wraps both ways: a clamped one is drawn once.
`tone_strength` is the share of the tone taken out, as an exponent on the
gain: at 1 a moss blotch goes whole, and with it some of the relief a rock's
light and dark carry, so it reads flat and grey up close; STRENGTH keeps a
little of both.

An image is (w, h, rgba), RGBA bytes top down, as in edges.
"""

MODES = ("none", "flatten")
# Blur sigma = the longer side / DIV. The blur keeps exp(-2 pi^2 / DIV^2) of a
# blotch one tile wide: 73% at 8, 29% at 4, so 8 divides out most of the tone
# that repeats per tile, and detail of a few texels never reaches the blur.
DIV = 8
# The gain is clamped, so a near-black crack or a highlight is not pulled to
# the mean: only the tone around it moves.
GAIN_MIN = 0.5
GAIN_MAX = 2.0
# tone_strength when a row does not say: tiled cliff rock, canyon walls, brick,
# sand and grass at 0.7 lose the repeating blotches and keep the rock's relief,
# which went dull and grey at 1.
STRENGTH = 0.7


def _box_wrap(vals, n, stride, start, r):
    """In place: one box blur of radius r along a line of n values at
    vals[start + i * stride], wrapping at its ends (a radius past n wraps more
    than once, as the sampler would)."""
    line = [vals[start + i * stride] for i in range(n)]
    pre = [0.0] * (n + 1)
    for i, v in enumerate(line):
        pre[i + 1] = pre[i] + v
    total = pre[n]

    def upto(x):  # sum of the periodic line's values at 0 .. x - 1
        q, m = divmod(x, n)
        return q * total + pre[m]

    k = 2 * r + 1
    for i in range(n):
        vals[start + i * stride] = (upto(i + r + 1) - upto(i - r)) / k


def blur_wrap(w, h, vals, sigma):
    """A wrap-periodic blur of a w x h plane: three box passes per axis, whose
    variance is the Gaussian's sigma squared."""
    out = list(vals)
    for n, lines, stride, step in ((w, h, 1, w), (h, w, w, 1)):
        r = max(0, round(((4 * sigma * sigma + 1) ** 0.5 - 1) / 2))
        if not r:
            continue
        for _ in range(3):
            for j in range(lines):
                _box_wrap(out, n, stride, j * step, r)
    return out


def flatten(w, h, rgba, div=DIV, strength=STRENGTH):
    """The rgba with each colour channel's low-frequency tone divided out, to
    the power `strength` (0 < strength <= 1); alpha untouched.

    Means and blurs are weighted by alpha: the colour under a clear texel is
    never drawn (or is a fill), and counted it would pull the drawn half's
    tone toward it. A texel no drawn texel reaches keeps its colour."""
    weight = [a / 255.0 for a in rgba[3::4]]
    total = sum(weight)
    if not total:
        return bytes(rgba)
    sigma = max(w, h) / div
    opaque = total == len(weight)
    # A wholly opaque tile weighs 1 everywhere, so its blurred weight is 1.
    low_w = None if opaque else blur_wrap(w, h, weight, sigma)
    out = bytearray(rgba)
    for c in range(3):
        # +1 keeps a black texel's gain finite, as the blur's never is zero.
        plane = [v + 1.0 for v in rgba[c::4]]
        mean = sum(a * v for a, v in zip(weight, plane)) / total
        if opaque:
            low = blur_wrap(w, h, plane, sigma)
        else:
            low_c = blur_wrap(w, h, [a * v for a, v in zip(weight, plane)], sigma)
            low = [lc / lw if lw > 1e-9 else mean for lc, lw in zip(low_c, low_w)]
        new = [
            v * min(GAIN_MAX, max(GAIN_MIN, (mean / lo) ** strength)) for v, lo in zip(plane, low)
        ]
        # The clamped gain is not mean-free: a tile of two hard tones loses a
        # fifth of its level at strength 1. Scaled back, the tile keeps the
        # mean colour the game's art and lighting were made for.
        k = mean / (sum(a * v for a, v in zip(weight, new)) / total)
        for i, v in enumerate(new):
            out[i * 4 + c] = min(255, max(0, round(v * k - 1.0)))
    return bytes(out)


def applies(tone, mode_u, mode_v):
    return tone == "flatten" and mode_u == mode_v == "wrap"


def strength_ok(v):
    """A row's tone_strength: a number over 0, at most 1 (a bool is not one)."""
    return type(v) in (int, float) and 0 < v <= 1
