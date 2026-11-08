"""Tiles from the trace's repeat span: which textures the game draws repeating.

A sidecar's `uv_span_u` and `uv_span_v` are the repeats of the texture one
draw covered across and down, the figure nine draws in ten stay at or under,
and `uv_span_u_max` / `uv_span_v_max` the most of any draw (RECOMP_TRACE=
tex_mag). The address mode cannot say this: WRAP is the default of nearly
every 3D surface, a UV-unwrapped prop's too. Per axis, since a strip (a
ground joint) repeats along one axis and is drawn once along the other: its
sidecar says wrap on both.
"""

import math

AXES = ("u", "v")
# Over this on an axis, nine draws in ten aside, the texture repeats there.
# Not 1: a texture drawn once can run a little past its edge (a model's UVs
# at 1.02, the sampled quads' 1/64 steps).
REPEATS = 1.25
# At or under this in every draw, it is drawn once on that axis.
ONCE = 1.05
REPEAT, ONE, MIXED = "repeats", "once", "mixed"
TILE, STRIP_U, STRIP_V, SINGLE, SOME = "tile", "strip-u", "strip-v", "once", "mixed"
KINDS = (TILE, STRIP_U, STRIP_V, SOME, SINGLE)
# A figure past this is a far coordinate, not a repeat count. The shader
# takes no coordinate past 2^18 either way, so a span, from lowest to
# highest, reaches 2^19 at most.
SPAN_BOUND = 2 * 262144.0
KEYS = ("uv_span_u", "uv_span_v", "uv_span_u_max", "uv_span_v_max")


def sane_span(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= SPAN_BOUND:
        return None
    return float(v)


def spans_of(meta):
    """{key: figure} of a sidecar's span keys, or None when the trace wrote
    none (or any is not a figure: the four come together)."""
    out = {k: sane_span(meta.get(k)) for k in KEYS}
    if any(v is None for v in out.values()):
        return None
    draws = meta.get("uv_span_draws", 0)
    out["uv_span_draws"] = (
        draws if isinstance(draws, int) and not isinstance(draws, bool) and draws >= 0 else 0
    )
    return out


def merge(e, spans):
    """Another scene's spans into an entry's: the larger of each figure, as
    the magnification's largest scene; the draws add up."""
    for k in KEYS:
        e[k] = max(e.get(k, 0.0), spans[k])
    e["uv_span_draws"] = e.get("uv_span_draws", 0) + spans["uv_span_draws"]


def axis(e, a):
    """REPEAT, ONE or MIXED for axis a of an entry; None when untraced."""
    p90, mx = e.get("uv_span_" + a), e.get("uv_span_%s_max" % a)
    if p90 is None or mx is None:
        return None
    if p90 > REPEATS:
        return REPEAT
    if mx <= ONCE:
        return ONE
    return MIXED


def kind(e):
    """The entry's kind: TILE (repeats on both axes), STRIP_U or STRIP_V (on
    one, drawn once on the other), SINGLE (once on both), SOME (the rest: a
    few draws repeat it); None when untraced."""
    u, v = axis(e, "u"), axis(e, "v")
    if u is None:
        return None
    if u == REPEAT and v == REPEAT:
        return TILE
    if u == REPEAT and v == ONE:
        return STRIP_U
    if v == REPEAT and u == ONE:
        return STRIP_V
    if u == ONE and v == ONE:
        return SINGLE
    return SOME


def score(e):
    """How visible a repeat is: the copies one draw shows (u times v, nine
    draws in ten) weighted by how often it is drawn."""
    return e["uv_span_u"] * e["uv_span_v"] * math.log10(10 + e.get("uv_span_draws", 0))


def counts(entries):
    """({axis: {state: n}}, {kind: n}) over the traced entries."""
    per_axis = {a: {REPEAT: 0, ONE: 0, MIXED: 0} for a in AXES}
    per_kind = dict.fromkeys(KINDS, 0)
    for e in entries:
        k = kind(e)
        if k is None:
            continue
        per_kind[k] += 1
        for a in AXES:
            per_axis[a][axis(e, a)] += 1
    return per_axis, per_kind


def ranked(entries, kinds=(TILE, STRIP_U, STRIP_V)):
    """The entries of those kinds, the most visible repeat first."""
    rows = [e for e in entries if kind(e) in kinds]
    return sorted(rows, key=lambda e: (-score(e), e["hash"]))
