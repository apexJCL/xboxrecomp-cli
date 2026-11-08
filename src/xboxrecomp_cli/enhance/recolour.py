"""Recolour entries (pack v5, toolkit docs/formats/texture-pack.md): the
upscale of a P8 texture's index plane, two palette indices and a weight per
output texel, which the runtime turns into colours with whatever palette the
game binds at the upload. One entry serves every palette of the plane, the
ones built at run time (a character editor's tints) included, which no dump
can ever list.

An upscaler makes colours, not indices, so the build upscales two probes of
the plane and reads the pair back out of them:

  file   the plane through a palette the build knows (the file's map, or a
         palette a dump saw): what the art looks like, edges and all
  grey   each index as its own grey: tells apart indices the file palette
         gives one colour (three blacks of a glove, the whites of a glass)

Each output texel takes, of the indices around its source texel (its 3x3
footprint; a coarser level's whole footprint, its most frequent few), the
pair (i0, i1) and weight w whose blend is nearest both upscaled probes, the
grey counted three times, as its three equal channels. A level is decomposed
at its own size from the probes' own mips, never blended from a finer
level's pairs.

Quality, measured on BLiNX 2's character parts against upscaling the live
palette's image itself: about 31 dB (26 to 34) where a palette-space
lookup reaches 10 to 17 dB. An exact entry the dump confirms stays the better
one for its palette, and wins at the runtime's lookup.
"""

from . import edges, swizzle

MAGENTA = (255, 0, 255, 255)
GREY_WEIGHT = 3
# A coarse level's footprint covers many source texels: its most frequent
# indices are the candidates, so a level costs the same per texel as level 0.
MAX_CANDIDATES = 8
# Equal errors keep the pair with the source texel's own index.
TIE = 1e-3


def plane_indices(w, h, data, swizzled):
    """Level 0's indices, rows top down, from a plane's bytes (all levels
    when swizzled, as the guest holds them)."""
    n = w * h
    if len(data) < n:
        raise ValueError("an index plane of %dx%d needs %d bytes, has %d" % (w, h, n, len(data)))
    return swizzle.unswizzle(data[:n], w, h, 1) if swizzled else bytes(data[:n])


def colours_of_argb(words):
    """[(r, g, b, a)] of a dump sidecar's palette_argb: 8 hex digits an entry,
    AARRGGBB."""
    out = []
    for i in range(0, len(words) - 7, 8):
        v = int(words[i : i + 8], 16)
        out.append(((v >> 16) & 255, (v >> 8) & 255, v & 255, v >> 24))
    return out


def colours_of_d3d(data):
    """[(r, g, b, a)] of a palette's D3DCOLOR words (B, G, R, A bytes)."""
    return [(data[i + 2], data[i + 1], data[i], data[i + 3]) for i in range(0, len(data) - 3, 4)]


def probes(w, h, idx, colours):
    """(file, grey) RGBA images of the plane: through `colours` (an index past
    them reads magenta, as the decode), and each index as its grey."""
    pal = [bytes(c) for c in colours[:256]] + [bytes(MAGENTA)] * (256 - min(256, len(colours)))
    grey = [bytes((i, i, i, 255)) for i in range(256)]
    return b"".join(pal[i] for i in idx), b"".join(grey[i] for i in idx)


def _vectors(colours):
    """Each index's probe values: file R, G, B, A, then grey."""
    out = []
    for i in range(256):
        r, g, b, a = colours[i] if i < len(colours) else MAGENTA
        out.append((r, g, b, a, i))
    return out


def _spans(n_src, n_out, mode):
    """Per output texel along an axis: (source texels of its footprint, edge
    resolved, its own source texel)."""
    mode = "clamp" if mode == "cells" else mode
    out = []
    for x in range(n_out):
        x0 = x * n_src // n_out
        x1 = ((x + 1) * n_src - 1) // n_out
        own = (2 * x + 1) * n_src // (2 * n_out)
        out.append(
            (
                tuple(edges._index(i, n_src, mode) for i in range(x0 - 1, x1 + 2)),
                min(own, n_src - 1),
            )
        )
    return out


def decompose(sw, sh, idx, colours, lw, lh, file_rgba, grey_rgba, mode_u, mode_v):
    """One level's payload: (i0, i1, w, 0) per texel of the lw x lh level,
    from the plane's level-0 indices (sw x sh, rows top down) and the
    probes upscaled and mipped to this level."""
    P = _vectors(colours)
    gw = GREY_WEIGHT
    cols = _spans(sw, lw, mode_u)
    rows = _spans(sh, lh, mode_v)
    pairs = {}  # (a, b) -> (d, den): the palette's alone
    out = bytearray(lw * lh * 4)
    o = 0
    for y in range(lh):
        ys, cy = rows[y]
        bases = [r * sw for r in ys]
        for x in range(lw):
            xs, cx = cols[x]
            seen = [idx[b + c] for b in bases for c in xs]
            cands = sorted(set(seen))
            if len(cands) == 1:
                out[o] = out[o + 1] = cands[0]
                o += 4
                continue
            if len(cands) > MAX_CANDIDATES:
                counts = {}
                for i in seen:
                    counts[i] = counts.get(i, 0) + 1
                cands = sorted(sorted(cands, key=lambda i: -counts[i])[:MAX_CANDIDATES])
            centre = idx[cy * sw + cx]
            q = o
            u0, u1, u2, u3 = file_rgba[q], file_rgba[q + 1], file_rgba[q + 2], file_rgba[q + 3]
            ug = (grey_rgba[q] + grey_rgba[q + 1] + grey_rgba[q + 2]) / 3.0
            diffs = []
            for a in cands:
                p = P[a]
                d = (u0 - p[0], u1 - p[1], u2 - p[2], u3 - p[3], ug - p[4])
                err = d[0] * d[0] + d[1] * d[1] + d[2] * d[2] + d[3] * d[3] + gw * d[4] * d[4]
                diffs.append((a, d, err))
            best = None
            for ia in range(len(diffs)):
                a, da, ea = diffs[ia]
                for ib in range(ia + 1, len(diffs)):
                    b = diffs[ib][0]
                    pr = pairs.get((a, b))
                    if pr is None:
                        pa, pb = P[a], P[b]
                        dv = tuple(pb[k] - pa[k] for k in range(5))
                        den = (
                            dv[0] * dv[0]
                            + dv[1] * dv[1]
                            + dv[2] * dv[2]
                            + dv[3] * dv[3]
                            + gw * dv[4] * dv[4]
                        )
                        pr = pairs[a, b] = (dv, den)
                    dv, den = pr
                    if den:
                        num = (
                            da[0] * dv[0]
                            + da[1] * dv[1]
                            + da[2] * dv[2]
                            + da[3] * dv[3]
                            + gw * da[4] * dv[4]
                        )
                        w = num / den
                        w = 0.0 if w < 0 else 1.0 if w > 1 else w
                        err = ea - 2 * w * num + w * w * den
                    else:
                        w, err = 0.0, ea
                    if a != centre and b != centre:
                        err += TIE
                    if best is None or err < best[0]:
                        best = (err, a, b, w)
            _, a, b, w = best
            w8 = int(w * 255 + 0.5)
            if w8 == 0:
                b = a
            elif w8 == 255:
                a, w8 = b, 0
            out[o] = a
            out[o + 1] = b
            out[o + 2] = w8
            o += 4
    return bytes(out)


def chain_payload(sw, sh, idx, colours, file_levels, grey_levels, mode_u, mode_v):
    """The entry's payload, level 0 first: file_levels and grey_levels are
    the probes' chains [(w, h, rgba)], the same sizes."""
    return b"".join(
        decompose(sw, sh, idx, colours, lw, lh, f, g, mode_u, mode_v)
        for (lw, lh, f), (_, _, g) in zip(file_levels, grey_levels)
    )


def recolour(payload, palette):
    """The runtime's recolour (nv2a_tex_pack_recolour) of a payload under a
    palette of A8R8G8B8 words: [word] per texel. For tests and previews."""
    out = []
    n = len(palette)
    for o in range(0, len(payload), 4):
        i0, i1, w = payload[o], payload[o + 1], payload[o + 2]
        c0 = palette[i0] if i0 < n else 0xFFFF00FF
        c1 = palette[i1] if i1 < n else 0xFFFF00FF
        v = 0
        for s in (0, 8, 16, 24):
            a, b = (c0 >> s) & 255, (c1 >> s) & 255
            v |= ((a * (255 - w) + b * w + 127) // 255) << s
        out.append(v)
    return out
