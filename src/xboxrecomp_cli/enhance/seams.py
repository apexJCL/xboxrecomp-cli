"""Neighbour aprons: the pad of an edge another texture is drawn against.

A picture too big for one texture is cut into tiles the game draws edge to edge
(BLiNX 2's loading screens: 128x128 DXT tiles, drawn 2D once each). Each tile is
upscaled alone, so what its pad holds past an edge is the kernel's whole idea of
the picture there. The game's address mode says wrap, and a wrap pad puts the
tile's far edge (black, on one of them) beside an edge the screen continues in
the next tile: the upscaler bakes a dark line and a bright halo into the texels
at the joint, and no sampler setting hides what the texture holds.

The pad of such an edge takes the neighbour's first texels instead, so the kernel
sees what the screen will show. Which texture is the neighbour is read from the
texels: the files a picture is cut into share a name but for the last part, and
the column (or row) on each side of a real joint continues the other, as the
lines inside each do. An edge is paired only when one texture continues it far
better than any other, its own far edge (a texture that repeats) among them; a
plain or transparent edge pairs with anything, so it keeps its pad, which is as
good there.

A tile is (w, h, rgba), RGBA bytes top down. The aprons of an edge are what
edges.pad puts on that side, PAD texels deep; of a corner between two aprons,
the PAD x PAD texels of the tile across both joints.
"""

import collections
import re

from . import edges

# Sides, and the side of the neighbour each one meets.
SIDES = ("left", "right", "top", "bottom")
FACING = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
# Corners, as edges.pad names them: (side across, side down).
CORNERS = (("left", "top"), ("right", "top"), ("left", "bottom"), ("right", "bottom"))
# Mean change between texels along an edge, of 255 a channel, under which the
# edge is plain: every plain edge of a family continues every other one.
BUSY = 1.0
# Mean change across a joint, of 255 a channel, past which no texture is the
# neighbour: a tile's own lines change at most a few levels from one to the next.
CROSS = 8.0
# How much better than the next candidate the best must continue an edge.
RATIO = 0.5
# Families past this are a directory of unrelated textures, not one picture,
# and the pairs to compare grow with its square.
FAMILY_MAX = 48
# The part of a name after the last separator, and its extension: the tile's
# place in the picture (y03, p00, maru).
_TAIL = re.compile(r"[_\-][^_\-./]*(\.[^./]*)?$")


def family(e):
    """The name an entry's picture goes by: its first origin's name but the last
    part, or None when it has no name to split."""
    if not e.get("origins"):
        return None
    # The name alone: a source's own path (load_a.xpr) is not a tile's place.
    name = e["origins"][0]["name"].lower()
    stem = _TAIL.sub("", name)
    if not stem or stem.endswith("/") or stem == name:
        return None
    return e["origins"][0]["source"] + ":" + stem


def candidate(e, t):
    """Whether an entry may take an apron: padded whole (not by the cell, not a
    font's atlas), padded as auto or clamp (an owner's wrap or mirror is kept),
    not a recolour plane, and drawn 2D by every scene that drew it. A screen
    picture is drawn 2D; a world texture's sibling may continue its edge by
    chance, and one that repeats would lose its wrap there (in BLiNX 2's
    media, 37 families pair edges without the 2D fact, walls and hulls among
    them; 4 with it: the loading screen, the save frame, a speech bubble and
    the save icon's frames, of which joints() keeps the loading screen's).
    A guest-sized chain (`mips = "guest"`, text) is a glyph sheet's, blended
    as it shrinks; an apron would cap it at the guest's levels, so it keeps
    its pad. `seams = true` takes an entry no dump saw, for a build without
    dumps; `seams = false` none."""
    asked = t.get("seams")
    return (
        asked is not False
        and t.get("mips") != "guest"
        and (e.get("drawn_2d") is True or (asked is True and e.get("drawn_2d") is not False))
        and not t.get("skip")
        and t.get("edges") in ("auto", "clamp")
        and t.get("upscaler") != "atlas"
        and not e.get("recolour")
        and family(e) is not None
    )


def _groups(by_hash):
    out = collections.defaultdict(list)
    for h, (e, t) in by_hash.items():
        if candidate(e, t):
            out[family(e)].append(h)
    return out


def families(by_hash):
    """{family: [hash]} of the candidates that have another to pair with."""
    return {k: sorted(v) for k, v in _groups(by_hash).items() if 2 <= len(v) <= FAMILY_MAX}


def crowded(by_hash):
    """{family: count} of the names past FAMILY_MAX, which get no aprons."""
    return {k: len(v) for k, v in sorted(_groups(by_hash).items()) if len(v) > FAMILY_MAX}


def line(tile, side, k=0):
    """The texels `k` in from a side, as a list of 4-byte texels, top down or
    left to right."""
    w, h, rgba = tile
    if side in ("left", "right"):
        x = k if side == "left" else w - 1 - k
        return [rgba[(y * w + x) * 4 : (y * w + x) * 4 + 4] for y in range(h)]
    y = k if side == "top" else h - 1 - k
    o = y * w * 4
    return [rgba[o + x * 4 : o + x * 4 + 4] for x in range(w)]


def _texel(u, v):
    # Two clear texels are the same: the colour under alpha 0 is whatever the
    # encoder left there (DXT noise), and nothing draws it.
    if u[3] == 0 and v[3] == 0:
        return 0
    return sum(abs(p - q) for p, q in zip(u, v))


def _step(a, b):
    """Mean change between two lines of texels, of 255 a channel."""
    return sum(_texel(u, v) for u, v in zip(a, b)) / (4 * len(a))


def busy(texels):
    """Mean change from one texel of a line to the next."""
    return _step(texels[:-1], texels[1:])


def _length(tile, side):
    return tile[1] if side in ("left", "right") else tile[0]


def _depth(tile, side):
    return tile[0] if side in ("left", "right") else tile[1]


def neighbour(tiles, h, side):
    """The hash whose facing edge continues this side of `h`'s, or None: the
    best by far of its family, its own far edge among them, and not itself."""
    a = tiles[h]
    if _length(a, side) < 2 or _depth(a, side) < 2:
        return None
    mine = line(a, side)
    if busy(mine) < BUSY:
        return None
    inner = _step(mine, line(a, side, 1))
    scores = []
    for k, b in tiles.items():
        far = FACING[side]
        if _length(b, far) != _length(a, side) or _depth(b, far) < edges.PAD:
            continue
        scores.append((_step(mine, line(b, far)), k))
    if not scores:
        return None
    scores.sort()
    best = scores[0]
    second = scores[1][0] if len(scores) > 1 else float("inf")
    # A busy joint may change as much as the lines beside it do.
    if best[1] == h or best[0] > max(CROSS, 2 * inner) or best[0] > RATIO * second:
        return None
    return best[1]


def strip(tile, side, n=edges.PAD):
    """The `n` texels of a tile nearest a side, as the image edges.pad puts on
    the facing side of its neighbour: n wide for left and right, n high else."""
    w, h, rgba = tile
    if side in ("left", "right"):
        x0 = 0 if side == "left" else w - n
        return edges.crop(w, h, rgba, x0, 0, n, h)
    y0 = 0 if side == "top" else h - n
    return edges.crop(w, h, rgba, 0, y0, w, n)


def corner(tile, across, down, n=edges.PAD):
    """The n x n texels of a tile at the corner nearest (across, down)."""
    w, h, rgba = tile
    return edges.crop(
        w, h, rgba, 0 if across == "left" else w - n, 0 if down == "top" else h - n, n, n
    )


def joints(tiles):
    """{(hash, side): hash} of the joints of one family. A joint has two
    sides, and neither picks elsewhere: an edge that continues another's
    best while that one picks a third tile, or is plain, is laid over it
    (BLiNX 2's save frame under a highlight whose edge is one flat line),
    not drawn beside it. A busy facing edge may pick nothing: one that
    continues its own far edge as well (the loading screen's y01, 1.32
    against y03's 1.37) still meets the tile that picked it. And an edge
    two others both pick is no joint: the frames of an animation (BLiNX 2's
    save icon, seven frames that share a border) each pick the same frame's
    edge, and none of them is drawn beside it."""
    best = {}
    for h in sorted(tiles):
        for side in SIDES:
            k = neighbour(tiles, h, side)
            if k is not None:
                best[h, side] = k
    claims = collections.Counter((k, FACING[side]) for (_h, side), k in best.items())

    def back(h, k, far):
        if (k, far) in best:
            return best[k, far] == h
        return busy(line(tiles[k], far)) >= BUSY

    return {
        (h, side): k
        for (h, side), k in best.items()
        if claims[k, FACING[side]] == 1 and back(h, k, FACING[side])
    }


def aprons(tiles):
    """{hash: {side: rgba}} of the tiles of one family: each side of a joint
    gets the other tile's texels nearest it, and a corner between two such
    sides the texels of the tile across both, when the two ways round it
    (across then down, down then across) agree on one."""
    pairs = joints(tiles)
    out = {}
    for (h, side), k in sorted(pairs.items()):
        out.setdefault(h, {})[side] = strip(tiles[k], FACING[side])
    for h, got in out.items():
        for across, down in CORNERS:
            if across not in got or down not in got:
                continue
            ways = {pairs.get((pairs[h, across], down)), pairs.get((pairs[h, down], across))}
            if len(ways) == 1 and None not in ways:
                got[across + "-" + down] = corner(tiles[ways.pop()], FACING[across], FACING[down])
    return out


def mips(policy):
    """The chain of a tile with an apron: the guest's own levels, no more.
    The runtime samples each level with the guest's wrap, so past the top a
    joint texel blends the level's own far edge (cropped back, the apron is
    not in it): on BLiNX 2's loading screen at render scale 2 a full chain
    drew the line again from level 1, the guest's one level did not. A
    guest-sized chain never gets here (candidate)."""
    return "keep" if policy == "full" else policy
