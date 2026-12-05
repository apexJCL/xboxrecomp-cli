"""What an upscaler gets of a texture with alpha (D7), and how it comes back.

split   the colour, with what lies under transparent texels replaced by the
        nearest opaque colour, then the alpha as a grey image, both through
        the same upscaler, recombined. A model trained on photographs has
        never seen a texture's undefined colour under alpha 0: unreplaced, it
        rings along the edge of every cutout. The default.
native  RGBA straight into an upscaler that takes it (the built-ins do).
binary  as split, then a threshold on the alpha chosen so the upscaled image
        covers the fraction of the source it covered, within 1%: a cutout
        stays a cutout, never a soft halo the game's alpha test would cut
        through unevenly.

split and binary replace only a fill: where the colour under alpha 0 is an
image (colour_defined), the game may show it, and it goes up as it is.

Whatever the mode, the exact values come back after the upscale
(restore_exact, `alpha_exact`, on by default): where the game's own bilinear
sample of the source would read alpha exactly 0, the output is 0, and 255
likewise. A model given the alpha as grey leaves 1 to 8 over a clear area
and 247 to 254 inside an opaque one, and a Lanczos shrink rings a few levels
past an edge; a blend draws that 1 as a faint film, and Auto Modellista's
hub cap, clear in stock, drew dark over the wheel's logo. Between texels of
different alpha (a cutout's edge, a glow's falloff) the upscaler's value
stays, so soft edges keep their gradient.
"""

import collections

MODES = ("split", "native", "binary")
# The alpha test's own cut: the source is binary, or near it, if nearly every
# texel is on one side or the other.
COVER_AT = 128
# colour_defined: the share of the clear texels one colour may cover before the
# colour under them counts as a fill (a cutout's black or flat background).
FILL_SHARE = 0.5


def opaque(rgba):
    return rgba[3::4].count(255) * 4 == len(rgba)


def colour_defined(rgba):
    """True when the colour under the fully transparent texels is an image, not
    a fill: there are some, and no one colour covers FILL_SHARE of them. A game
    can draw that colour: Burnout 3's grass verge blends its ground textures by
    their alpha in the combiners, where alpha 0 is the grass. Replaced by the
    nearest opaque colour, it came out as flat green polygons and camouflage
    blocks. A cutout's background is one colour, or nearly so once
    DXT-encoded (only the blocks along the edge vary). Such a texture keeps its
    colour as it is, and its mips average straight, as the guest's own do."""
    a = rgba[3::4]
    clear = a.count(0)
    if not clear or clear * 4 == len(rgba):
        return False
    counts = collections.Counter(rgba[i : i + 3] for i in range(0, len(rgba), 4) if not rgba[i + 3])
    return counts.most_common(1)[0][1] < FILL_SHARE * clear


def extend_colour(w, h, rgba):
    """rgba with every fully transparent texel's colour taken from the nearest
    texel that is not, by passes outward (a chessboard distance, in row order,
    so one result on any machine). The alpha is left as it is."""
    alpha = rgba[3::4]
    if alpha.count(0) == 0 or alpha.count(0) == w * h:
        return rgba
    out = bytearray(rgba)
    known = bytearray(1 if a else 0 for a in alpha)
    frontier = [i for i in range(w * h) if not known[i]]
    while frontier:
        filled = []
        for i in frontier:
            y, x = divmod(i, w)
            for ny in (y, y - 1, y + 1):
                if not 0 <= ny < h:
                    continue
                for nx in (x, x - 1, x + 1):
                    if 0 <= nx < w and known[ny * w + nx]:
                        filled.append((i, (ny * w + nx) * 4))
                        break
                else:
                    continue
                break
        for i, src in filled:
            out[i * 4 : i * 4 + 3] = out[src : src + 3]
            known[i] = 1
        # Only a neighbour of what this pass filled can be filled by the next:
        # rescanning every empty texel per pass took a text atlas minutes. The
        # pass reads `known` as it stood, so the order here changes nothing.
        frontier = set()
        for i, _ in filled:
            y, x = divmod(i, w)
            for ny in range(max(0, y - 1), min(h, y + 2)):
                for nx in range(max(0, x - 1), min(w, x + 2)):
                    if not known[ny * w + nx]:
                        frontier.add(ny * w + nx)
    return bytes(out)


def colour_image(rgba):
    """The RGB with the alpha at 255."""
    out = bytearray(rgba)
    out[3::4] = b"\xff" * (len(rgba) // 4)
    return bytes(out)


def alpha_image(rgba):
    """The alpha as an opaque grey image."""
    a = rgba[3::4]
    out = bytearray(len(rgba))
    out[0::4] = a
    out[1::4] = a
    out[2::4] = a
    out[3::4] = b"\xff" * len(a)
    return bytes(out)


def recombine(colour, grey):
    """The colour image's RGB with the grey image's red as alpha."""
    out = bytearray(colour)
    out[3::4] = grey[0::4]
    return bytes(out)


def coverage(rgba):
    """The fraction of texels at or over COVER_AT."""
    a = rgba[3::4]
    return sum(1 for v in a if v >= COVER_AT) / max(1, len(a))


def binarize(rgba, cover):
    """Alpha to 0 or 255, at the threshold whose coverage is nearest `cover`;
    the lowest such threshold on a tie."""
    a = rgba[3::4]
    hist = [0] * 256
    for v in a:
        hist[v] += 1
    n = len(a)
    want = cover * n
    # hist[t:] summed is what a threshold of t keeps.
    best_t, best_d = 256, want
    kept = 0
    for t in range(255, -1, -1):
        kept += hist[t]
        d = abs(kept - want)
        if d <= best_d:
            best_t, best_d = t, d
    table = bytes(255 if v >= best_t else 0 for v in range(256))
    out = bytearray(rgba)
    out[3::4] = a.translate(table)
    return bytes(out)


def _taps(n_src, n_out, wrap):
    """Per output texel along an axis: the two source texels a bilinear sample
    at its centre weighs (one twice where the centre falls on a texel's),
    past the edge by the address mode. A mirror's first texel past the edge
    is the edge texel, as a clamp's."""
    out = []
    for x in range(n_out):
        # The centre in source texels, less a half, in units of 1 / (2 n_out).
        j, frac = divmod((2 * x + 1) * n_src - n_out, 2 * n_out)
        pair = (j, j + 1) if frac else (j, j)
        out.append(tuple(t % n_src if wrap else min(max(t, 0), n_src - 1) for t in pair))
    return out


def exact_bounds(sw, sh, src_alpha, ow, oh, wrap_u=False, wrap_v=False):
    """Yields per output row (lo, hi): the least and greatest source alpha
    the stock bilinear sample at each pixel's centre weighs. hi 0 is a pixel
    the game draws fully clear, lo 255 one it draws fully opaque."""
    tx = _taps(sw, ow, wrap_u)
    t0 = [a for a, _ in tx]
    t1 = [b for _, b in tx]
    rows = {}

    def row(r):
        if r not in rows:
            line = src_alpha[r * sw : (r + 1) * sw]
            a0 = [line[i] for i in t0]
            a1 = [line[i] for i in t1]
            rows[r] = (list(map(min, a0, a1)), list(map(max, a0, a1)))
        return rows[r]

    for r0, r1 in _taps(sh, oh, wrap_v):
        lo0, hi0 = row(r0)
        lo1, hi1 = row(r1)
        yield list(map(min, lo0, lo1)), list(map(max, hi0, hi1))


def restore_exact(sw, sh, src_alpha, ow, oh, out, wrap_u=False, wrap_v=False):
    """`out` (ow x oh RGBA) with alpha 0 wherever the source (sw x sh, its
    alpha bytes) would sample exactly 0, and 255 where exactly 255. The colour
    is left as it is: under a clear texel it is already the fill the build
    put there, or the image a colour_defined texture keeps."""
    a = bytearray(out[3::4])
    for y, (lo, hi) in enumerate(exact_bounds(sw, sh, src_alpha, ow, oh, wrap_u, wrap_v)):
        o = y * ow
        a[o : o + ow] = bytes(
            0 if top == 0 else 255 if low == 255 else v
            for v, low, top in zip(a[o : o + ow], lo, hi)
        )
    res = bytearray(out)
    res[3::4] = a
    return bytes(res)


def inexact(sw, sh, src_alpha, ow, oh, out, wrap_u=False, wrap_v=False):
    """(clear, clear_off, opaque, opaque_off): how many output pixels the
    source samples as exactly 0 and how many of those are not 0, then the same
    for 255. The measure restore_exact brings to (n, 0, m, 0)."""
    a = out[3::4]
    clear = clear_off = full = full_off = 0
    for y, (lo, hi) in enumerate(exact_bounds(sw, sh, src_alpha, ow, oh, wrap_u, wrap_v)):
        o = y * ow
        for v, low, top in zip(a[o : o + ow], lo, hi):
            if top == 0:
                clear += 1
                clear_off += v != 0
            elif low == 255:
                full += 1
                full_off += v != 255
    return clear, clear_off, full, full_off


def restore_flat(sw, sh, src, ow, oh, out, wrap_u=False, wrap_v=False):
    """`out` with every pixel whose bilinear sample reads one source value
    (all four channels the same in each weighed texel) set to that value: a
    recolour entry's probes, where a flat run of one index must read back as
    that index alone, its alpha and colour exact."""
    tx = _taps(sw, ow, wrap_u)
    res = bytearray(out)
    for y, (r0, r1) in enumerate(_taps(sh, oh, wrap_v)):
        rows = (r0 * sw, r1 * sw)
        o = y * ow * 4
        for x, (c0, c1) in enumerate(tx):
            i = (rows[0] + c0) * 4
            v = src[i : i + 4]
            if all(src[(r + c) * 4 : (r + c) * 4 + 4] == v for r in rows for c in (c0, c1)):
                res[o + x * 4 : o + x * 4 + 4] = v
    return bytes(res)
