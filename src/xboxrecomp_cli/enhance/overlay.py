"""xbr enhance overlay: the overlay's game colour theme from the owner's dump.

The toolkit's overlay (the in-game menu, the stats strip, the toasts) can
draw in the game's colours (overlay.theme = game, openspec change
overlay-menu-rework D9). Its every colour comes from two seeds, an accent
and a tint, through a contrast solver (the toolkit's
src/kernel/nv2a_overlay_theme.c) that holds each to its guard over a white
and a black frame behind the translucent panel.

This command finds the two seeds in the game's own UI textures:

1. It reads the textures game.toml's [overlay.theme] textures name, through
   the same sources as `enhance textures` (an archive, a hook, loose files,
   paired palettes), and decodes them.
2. It crops each to the 640x480 the game draws in, and drops texels that are
   near black, near white or mostly transparent.
3. It runs an alpha-weighted k-means (k = 6) in OKLab over a 5-bit RGB
   histogram of what is left. The accent is the cluster with the most
   chroma times population whose lightness is .55 to .85 (any cluster when
   none is); the tint is the most populous cluster with some chroma.
4. It runs this module's mirror of the solver and prints every colour the
   seeds give, with each token the solver sent back to stock.
5. It writes theme.toml ([overlay.theme] accent, tint) for the runtime,
   which reads it from enhance/overlay/ beside config/ or the executable.

The printed hex values are for a maintainer to review: once approved, the
two seeds go in game.toml's [overlay.theme] as the game's public preset.
The textures, the clusters and the swatch (--swatch) stay on this machine:
they come from the game's art and are never committed or shared.

The C solver is the authority. The mirror follows it step for step, and both
test suites pin the same seeds (tests/overlay_theme in the toolkit,
tests/test_enhance_overlay.py here), so a change to one that the other
lacks fails a test.
"""

import fnmatch
import math
import os
import re

from .. import host
from ..host import CliError
from . import build, classes, inventory, png
from .sources import SourceError

# ── The solver's mirror (nv2a_overlay_theme.c) ──

OVL_SURFACE_ALPHA_MIN = 235
OVL_ALPHA_SCRIM = 170
OVL_ALPHA_BACKDROP = 217
OVL_ALPHA_WASH = 110
OVL_ALPHA_SOFT = 60
OVL_ALPHA_OPAQUE = 255

# D8's stock colours (nv2a_overlay_ui.c s_stock): (rgb, alpha).
STOCK = {
    "surface": (0x101418, OVL_SURFACE_ALPHA_MIN),
    "surface_2": (0x1A2027, 230),
    "hover": (0x2A3440, 255),
    "rule": (0x2E3843, 255),
    "line": (0x627180, 255),
    "sel_fill": (0x243A4E, 255),
    "focus_ring": (0x4FB3FF, 255),
    "accent": (0x4FB3FF, 255),
    "accent_wash": (0x4FB3FF, OVL_ALPHA_WASH),
    "accent_soft": (0x4FB3FF, OVL_ALPHA_SOFT),
    "on_accent": (0x0B1620, 255),
    "text": (0xE8EDF2, 255),
    "text_dim": (0xA3AFBB, 255),
    "header_text": (0x4FB3FF, 255),
    "warn": (0xFFB84F, 255),
    "bad": (0xFF7A7A, 255),
    "good": (0x4AA761, 255),
    "scrim": (0x101418, OVL_ALPHA_SCRIM),
    "backdrop": (0x101418, OVL_ALPHA_BACKDROP),
    "popup": (0x101418, 255),
    "keycap_ink": (0x101418, 255),
}
# The order tokens print in.
TOKENS = tuple(STOCK)

# The tokens that can fall back, as the C's NV2A_OVL_TOK_* bits.
TOK_ACCENT, TOK_TEXT, TOK_TEXT_DIM, TOK_LINE, TOK_WARN, TOK_BAD, TOK_GOOD, TOK_KEYCAP_INK = range(8)
# The bits that fail a whole source (NV2A_OVL_THEME_REJECT): the accent,
# or a status set that cannot pass its guards. The runtime falls through
# to its next source rather than ship a colour under its guard.
REJECT = (1 << TOK_ACCENT) | (1 << TOK_WARN) | (1 << TOK_BAD) | (1 << TOK_GOOD)

L_SURFACE = 0.18
L_SURFACE_2 = 0.24
L_HOVER = 0.32
L_RULE = 0.32
L_LINE = 0.52
L_LINE_MAX = 0.72
C_SURFACE_MAX = 0.035
SEL_MIX = 0.18
L_ACC_LO = 0.30
L_ACC_HI = 0.98
L_ACC_STEP = 0.0025
STATUS_DL = 0.08


def col(rgb, a=255):
    return ((rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255, a)


def rgb_of(c):
    return c[0] << 16 | c[1] << 8 | c[2]


def hex_of(c):
    return "#%06X" % rgb_of(c)


_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def parse_hex(s):
    """'#RRGGBB' to an int, or None (manifest.HEX_COLOUR's form: int()
    alone would take '#1_2345' or '#+12345')."""
    if not isinstance(s, str) or not _HEX.match(s):
        return None
    return int(s[1:], 16)


def _lin(c):
    v = c / 255.0
    return v / 12.92 if v <= 0.04045 else math.pow((v + 0.055) / 1.055, 2.4)


def _unlin(v):
    return 12.92 * v if v <= 0.0031308 else 1.055 * math.pow(v, 1.0 / 2.4) - 0.055


def to_ok(c):
    """(L, a, b) of an sRGB colour."""
    r, g, b = _lin(c[0]), _lin(c[1]), _lin(c[2])
    l_ = math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    m = math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    s = math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
    return (
        0.2104542553 * l_ + 0.7936177850 * m - 0.0040720468 * s,
        1.9779984951 * l_ - 2.4285922050 * m + 0.4505937099 * s,
        0.0259040371 * l_ + 0.7827717662 * m - 0.8086757660 * s,
    )


def hue_of(o):
    return math.atan2(o[2], o[1])


def chroma_of(o):
    return math.sqrt(o[1] * o[1] + o[2] * o[2])


def _ok_lin(L, C, H):
    """Linear sRGB of an OKLCH colour, and whether it is in gamut."""
    a, b = C * math.cos(H), C * math.sin(H)
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m = L - 0.1055613458 * a - 0.0638541728 * b
    s = L - 0.0894841775 * a - 1.2914855480 * b
    l_, m, s = l_ * l_ * l_, m * m * m, s * s * s
    rgb = (
        4.0767416621 * l_ - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l_ + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l_ - 0.7034186147 * m + 1.7076147010 * s,
    )
    return rgb, all(-1e-7 <= v <= 1.0 + 1e-7 for v in rgb)


def _byte(v):
    s = _unlin(min(max(v, 0.0), 1.0)) * 255.0 + 0.5
    return int(min(max(s, 0.0), 255.0))


def from_oklch(L, C, H, a=255):
    """sRGB bytes of an OKLCH colour, the chroma cut to the gamut."""
    L = min(max(L, 0.0), 1.0)
    rgb, ok = _ok_lin(L, C, H)
    if not ok:
        lo, hi = 0.0, C
        for _ in range(24):
            mid = (lo + hi) / 2
            if _ok_lin(L, mid, H)[1]:
                lo = mid
            else:
                hi = mid
        rgb = _ok_lin(L, lo, H)[0]
    return (_byte(rgb[0]), _byte(rgb[1]), _byte(rgb[2]), a)


def _lum(c):
    return 0.2126 * _lin(c[0]) + 0.7152 * _lin(c[1]) + 0.0722 * _lin(c[2])


def ratio(a, b):
    x, y = _lum(a), _lum(b)
    return (x + 0.05) / (y + 0.05) if x > y else (y + 0.05) / (x + 0.05)


def over(c, under):
    """c over an opaque under, rounded as the 8-bit presenters blend."""
    a = c[3]
    return tuple((c[i] * a + under[i] * (255 - a) + 127) // 255 for i in range(3)) + (255,)


def _mix(a, b, k):
    return tuple(int(a[i] * k + b[i] * (1 - k) + 0.5) for i in range(3)) + (255,)


FRAMES = ((255, 255, 255, 255), (0, 0, 0, 255))
PANEL = (0, 0, 0, 0)


def worst(t, fg, bg):
    """fg on bg over the panel over each frame: the lower ratio."""
    w = 1e9
    for fr in FRAMES:
        panel = over(t["surface"], fr)
        under = over(bg, panel) if bg[3] else panel
        w = min(w, ratio(over(fg, under), under))
    return w


class _Miss:
    def __init__(self):
        self.guard, self.got, self.min = None, 0.0, 0.0


def _need(m, guard, got, mn):
    if got >= mn:
        return True
    if m is not None and (m.guard is None or got / mn < m.got / m.min):
        m.guard, m.got, m.min = guard, got, mn
    return False


def _accent_ok(t, m=None):
    ok = _need(m, "accent as text on surface", worst(t, t["accent"], PANEL), 4.5)
    ok &= _need(m, "accent as text on surface_2", worst(t, t["accent"], t["surface_2"]), 4.5)
    ok &= _need(m, "focus_ring on sel_fill", worst(t, t["focus_ring"], t["sel_fill"]), 3.0)
    ok &= _need(m, "on_accent on accent", worst(t, t["on_accent"], t["accent"]), 4.5)
    ok &= _need(m, "text on sel_fill", worst(t, t["text"], t["sel_fill"]), 4.5)
    ok &= _need(m, "text_dim on sel_fill", worst(t, t["text_dim"], t["sel_fill"]), 4.5)
    ok &= _need(m, "text on a focused button", worst(t, t["text"], t["accent_wash"]), 4.5)
    ok &= _need(m, "text on a latched button", worst(t, t["text"], t["accent_soft"]), 4.5)
    return ok


def _text_ok(t, tok, m=None):
    if tok == "text":
        ok = _need(m, "text on surface", worst(t, t["text"], PANEL), 7.0)
        ok &= _need(m, "text on surface_2", worst(t, t["text"], t["surface_2"]), 7.0)
        ok &= _need(m, "text on hover", worst(t, t["text"], t["hover"]), 4.5)
        return ok
    ok = _need(m, "text_dim on surface", worst(t, t["text_dim"], PANEL), 4.5)
    ok &= _need(m, "text_dim on surface_2", worst(t, t["text_dim"], t["surface_2"]), 4.5)
    ok &= _need(m, "text_dim on hover", worst(t, t["text_dim"], t["hover"]), 4.5)
    return ok


def _status_ok(t, which, c, m=None):
    ok = _need(m, "status on surface", worst(t, c, PANEL), 4.5)
    if which == TOK_GOOD:
        ok &= _need(m, "good on surface_2", worst(t, c, t["surface_2"]), 4.5)
    else:
        ok &= _need(m, "status on sel_fill", worst(t, c, t["sel_fill"]), 4.5)
    return ok


def _keycap_ok(t, m=None):
    """A key cap's label, the panel's colour on a light cap (G:160-169)."""
    ink = t["keycap_ink"]
    ok = _need(m, "keycap_ink on a text cap", worst(t, over(ink, t["text"]), t["text"]), 4.5)
    ok &= _need(
        m, "keycap_ink on a text_dim cap", worst(t, over(ink, t["text_dim"]), t["text_dim"]), 4.5
    )
    return ok


def stock():
    return {k: col(*v) for k, v in STOCK.items()}


class _Solve:
    def __init__(self, t, accent, tint):
        self.t, self.accent, self.tint = t, accent, tint
        self.st = stock()
        self.fell = 0
        self.lines = []

    def say(self, token, name, m, how):
        self.fell |= 1 << token
        seeds = "seed accent #%06X tint #%06X" % (self.accent, self.tint)
        if m is not None and m.guard:
            self.lines.append(
                "theme: %s %s (%s): %s %.2f:1, guard %.1f:1"
                % (name, how, seeds, m.guard, m.got, m.min)
            )
        else:
            self.lines.append("theme: %s %s (%s)" % (name, how, seeds))


def _fall(s, token, name, m, check):
    """A token back at stock: says so, and says when stock still breaks a
    guard over this theme (check(miss) re-runs the token's guards)."""
    still = _Miss()
    if check(still):
        s.say(token, name, m, "falls back to stock")
    else:
        s.say(token, name, still, "falls back to stock and still breaks")


def _set_accent(t, acc):
    acc = acc[:3] + (255,)
    t["accent"] = t["focus_ring"] = acc
    t["accent_wash"] = acc[:3] + (OVL_ALPHA_WASH,)
    t["accent_soft"] = acc[:3] + (OVL_ALPHA_SOFT,)
    t["sel_fill"] = _mix(acc, t["surface_2"], SEL_MIX)
    k, w = (0, 0, 0, 255), (255, 255, 255, 255)
    t["on_accent"] = k if ratio(k, acc) >= ratio(w, acc) else w


def _solve_accent(s):
    t = s.t
    seed = to_ok(col(s.accent))
    H, C = hue_of(seed), chroma_of(seed)
    _set_accent(t, col(s.accent))
    if _accent_ok(t):
        return
    m = _Miss()
    _accent_ok(t, m)
    best, bestd = -1.0, 1e9
    L = L_ACC_LO
    while L <= L_ACC_HI + 1e-9:
        d = abs(L - seed[0])
        if d < bestd:
            _set_accent(t, from_oklch(L, C, H))
            if _accent_ok(t):
                best, bestd = L, d
        L += L_ACC_STEP
    if best >= 0:
        _set_accent(t, from_oklch(best, C, H))
        return
    for k in ("accent", "focus_ring", "accent_wash", "accent_soft", "on_accent", "sel_fill"):
        t[k] = s.st[k]
    s.say(TOK_ACCENT, "accent", m, "falls back to stock")


def _solve_text(s, tok, H, cmax, token):
    t = s.t
    o = to_ok(s.st[tok])
    C = min(chroma_of(o), cmax)
    m = _Miss()
    L = o[0]
    while L <= 1.0 + 1e-9:
        t[tok] = from_oklch(L, C, H)
        if _text_ok(t, tok):
            return
        if L == o[0]:
            _text_ok(t, tok, m)
        L += 0.005
    t[tok] = s.st[tok]
    _fall(s, token, tok, m, lambda mm: _text_ok(t, tok, mm))


def _status_climb(t, tid, o, L):
    """The status colour at its hue and chroma from lightness L up to the
    first that passes its guards: (colour, L) or (None, None)."""
    while L <= 1.0 + 1e-9:
        c = from_oklch(L, chroma_of(o), hue_of(o))
        if _status_ok(t, tid, c):
            return c, L
        L += 0.005
    return None, None


def _solve_status(s):
    t = s.t
    names = ("warn", "bad", "good")
    ids = (TOK_WARN, TOK_BAD, TOK_GOOD)
    o = [to_ok(s.st[n]) for n in names]
    m = _Miss()
    why = None
    for i, (name, tid) in enumerate(zip(names, ids, strict=True)):
        # Stock's own value where it passes; else the hue is fixed (D8)
        # and only the lightness moves, up from stock's, so a theme never
        # darkens a status colour.
        t[name] = s.st[name]
        if _status_ok(t, tid, t[name]):
            continue
        _status_ok(t, tid, t[name], m)
        c, _ = _status_climb(t, tid, o[i], o[i][0] + 0.005)
        if c is None:
            why = "%s tops out under its guard" % name
            break
        t[name] = c
    if why is None:
        # D8's spacing: lowest first, each pushed up (never down, so its
        # contrast only grows) to the spacing over the one below it.
        order = sorted(range(3), key=lambda i: to_ok(t[names[i]])[0])
        for lo, hi in zip(order, order[1:]):
            l_lo = to_ok(t[names[lo]])[0]
            if to_ok(t[names[hi]])[0] - l_lo >= STATUS_DL:
                continue
            L = l_lo + STATUS_DL
            c = None
            while L <= 1.0 + 1e-9:
                c, L = _status_climb(t, ids[hi], o[hi], L)
                if c is None or to_ok(c)[0] - l_lo >= STATUS_DL:
                    break
                L += 0.005
            # As the C: a climb that tops out still under the gap fails too.
            if c is None or to_ok(c)[0] - l_lo < STATUS_DL:
                why = "%s and %s OKLab dL under %.2f at the top" % (names[lo], names[hi], STATUS_DL)
                break
            t[names[hi]] = c
    if why is None:
        return
    # A status colour under its guard is never shipped: the three go back
    # to stock together and the source fails (REJECT), as for the accent.
    for name, tid in zip(names, ids, strict=True):
        t[name] = s.st[name]
        s.say(tid, name, m if m.guard else None, "falls back to stock and fails the source: " + why)


def _solve_line(s, C, H):
    t = s.t
    m = _Miss()
    L = L_LINE
    t["line"] = from_oklch(L, C, H)
    if not _need(m, "line on surface", worst(t, t["line"], PANEL), 3.0):
        while L < L_LINE_MAX - 1e-9:
            L += 0.005
            t["line"] = from_oklch(L, C, H)
            if worst(t, t["line"], PANEL) >= 3.0:
                break
        if worst(t, t["line"], PANEL) < 3.0:
            t["line"] = s.st["line"]
            _fall(
                s,
                TOK_LINE,
                "line",
                m,
                lambda mm: _need(mm, "line on surface", worst(t, t["line"], PANEL), 3.0),
            )
            return
    while worst(t, t["line"], t["sel_fill"]) < 3.0 and L < L_LINE_MAX - 1e-9:
        L += 0.005
        t["line"] = from_oklch(L, C, H)
    if worst(t, t["line"], t["sel_fill"]) < 3.0:
        s.lines.append(
            "theme: line on sel_fill %.2f:1 under 3:1 at its ceiling (seed accent #%06X "
            "tint #%06X); no guard, kept" % (worst(t, t["line"], t["sel_fill"]), s.accent, s.tint)
        )


def solve(accent, tint):
    """({token: (r, g, b, a)}, fallback bits, trace lines) of two seeds
    (0xRRGGBB), as nv2a_ovl_theme_solve gives them."""
    accent &= 0xFFFFFF
    tint &= 0xFFFFFF
    t = stock()
    s = _Solve(t, accent, tint)
    a, ti = to_ok(col(accent)), to_ok(col(tint))
    H, C = hue_of(ti), chroma_of(ti)
    cs = C_SURFACE_MAX
    if cs > 0.25 * chroma_of(a):
        cs = 0.25 * chroma_of(a)
    if cs > C:
        cs = C
    sa = max(STOCK["surface"][1], OVL_SURFACE_ALPHA_MIN)
    t["surface"] = from_oklch(L_SURFACE, cs, H, sa)
    t["surface_2"] = from_oklch(L_SURFACE_2, cs, H, STOCK["surface_2"][1])
    t["hover"] = from_oklch(L_HOVER, cs, H, STOCK["hover"][1])
    t["rule"] = from_oklch(L_RULE, cs, H, STOCK["rule"][1])
    t["scrim"] = t["surface"][:3] + (OVL_ALPHA_SCRIM,)
    t["backdrop"] = t["surface"][:3] + (OVL_ALPHA_BACKDROP,)
    t["popup"] = t["surface"][:3] + (OVL_ALPHA_OPAQUE,)
    t["keycap_ink"] = t["popup"]
    _solve_text(s, "text", H, C, TOK_TEXT)
    _solve_text(s, "text_dim", H, C, TOK_TEXT_DIM)
    _solve_accent(s)
    t["header_text"] = t["accent"] if worst(t, t["accent"], PANEL) >= 4.5 else t["text"]
    _solve_line(s, cs, H)
    _solve_status(s)
    m = _Miss()
    if not _keycap_ok(t, m):
        t["keycap_ink"] = s.st["keycap_ink"]
        _fall(s, TOK_KEYCAP_INK, "keycap_ink", m, lambda mm: _keycap_ok(t, mm))
    return t, s.fell, s.lines


# ── The palette ──

K = 6
# The live picture: a texture larger than the screen holds it at its
# top left (the full-screen backgrounds are 1024x512 for 640x480).
LIVE_W, LIVE_H = 640, 480
# Texels left out: mostly transparent, near black, near white.
ALPHA_MIN = 32
L_DARK, L_LIGHT = 0.12, 0.95
# An accent is a colour that reads on a dark panel as it is.
ACCENT_L = (0.55, 0.85)
# A tint needs a hue to give.
TINT_C_MIN = 0.02
ITERATIONS = 30


def histogram(images):
    """{5-bit RGB bin: alpha weight} of the texels kept (see the module
    doc), over [(w, h, rgba)]."""
    hist = {}
    for w, h, rgba in images:
        cw, ch = min(w, LIVE_W), min(h, LIVE_H)
        for y in range(ch):
            row = y * w * 4
            for x in range(cw):
                i = row + x * 4
                a = rgba[i + 3]
                if a < ALPHA_MIN:
                    continue
                key = (rgba[i] >> 3) << 10 | (rgba[i + 1] >> 3) << 5 | rgba[i + 2] >> 3
                hist[key] = hist.get(key, 0) + a
    out = {}
    for key, wt in hist.items():
        c = ((key >> 10) << 3 | 4, ((key >> 5) & 31) << 3 | 4, (key & 31) << 3 | 4, 255)
        L = to_ok(c)[0]
        if L_DARK <= L <= L_LIGHT:
            out[key] = wt
    return out


def _d2(p, c):
    return (p[0] - c[0]) ** 2 + (p[1] - c[1]) ** 2 + (p[2] - c[2]) ** 2


def kmeans(hist, k=K):
    """[(L, a, b, weight)] of k clusters of the histogram, heaviest first.
    Deterministic: the first seed is the heaviest bin, each next one the bin
    furthest from the seeds so far by weight times squared distance (k-means++
    without the dice), so a small bright badge gets a seed of its own."""
    pts = []
    for key, wt in sorted(hist.items()):
        c = ((key >> 10) << 3 | 4, ((key >> 5) & 31) << 3 | 4, (key & 31) << 3 | 4, 255)
        pts.append(to_ok(c) + (wt,))
    if not pts:
        return []
    total = sum(p[3] for p in pts)
    cents = [max(pts, key=lambda p: p[3])[:3]]
    near = [_d2(p, cents[0]) for p in pts]
    while len(cents) < min(k, len(pts)):
        i = max(range(len(pts)), key=lambda j: near[j] * pts[j][3])
        if near[i] == 0:
            break
        cents.append(pts[i][:3])
        near = [min(near[j], _d2(pts[j], cents[-1])) for j in range(len(pts))]
    for _ in range(ITERATIONS):
        sums = [[0.0, 0.0, 0.0, 0.0] for _ in cents]
        for p in pts:
            best = min(range(len(cents)), key=lambda c: _d2(p, cents[c]))
            s = sums[best]
            s[0] += p[0] * p[3]
            s[1] += p[1] * p[3]
            s[2] += p[2] * p[3]
            s[3] += p[3]
        new = [
            (s[0] / s[3], s[1] / s[3], s[2] / s[3]) if s[3] else cents[i]
            for i, s in enumerate(sums)
        ]
        if new == cents:
            break
        cents = new
    weights = [0.0] * len(cents)
    for p in pts:
        best = min(range(len(cents)), key=lambda c: _d2(p, cents[c]))
        weights[best] += p[3]
    out = [c + (w / total,) for c, w in zip(cents, weights, strict=True) if w > 0]
    return sorted(out, key=lambda c: -c[3])


def _ok_rgb(c):
    """0xRRGGBB of an OKLab centroid, in gamut."""
    L, a, b = c[0], c[1], c[2]
    return rgb_of(from_oklch(L, math.hypot(a, b), math.atan2(b, a)))


def seeds(clusters):
    """(accent, tint) as 0xRRGGBB from the clusters: see the module doc."""
    if not clusters:
        raise CliError("no texel left to take colours from (all near black, white or clear)")

    def score(c):
        return math.hypot(c[1], c[2]) * c[3]

    lit = [c for c in clusters if ACCENT_L[0] <= c[0] <= ACCENT_L[1]]
    accent = max(lit or clusters, key=score)
    hued = [c for c in clusters if math.hypot(c[1], c[2]) >= TINT_C_MIN]
    tint = max(hued or clusters, key=lambda c: c[3])
    return _ok_rgb(accent), _ok_rgb(tint)


# ── Reading the game's textures ──


def _match(name, patterns):
    low = name.lower()
    return any(fnmatch.fnmatchcase(low, p) for p in patterns)


def collect(feeders, patterns):
    """[(name, w, h, rgba)] of every texture the feeders hold whose name
    (as `enhance textures` names it) one of the patterns matches."""
    out = []
    for src in feeders:
        for path, data in src.items():
            rows = build.name_rows(data, path, src.name)
            for name, row in rows:
                if not (_match(name, patterns) or _match(path, patterns)):
                    continue
                s = row.source()
                if s is None:
                    continue
                w, h, rgba = build.decode_source(s)
                out.append((name, w, h, bytes(rgba)))
    return out


def theme_config(m):
    return m.get("overlay", {}).get("theme") or {}


def _open_feeders(G, cfg):
    kinds = [k for k in cfg["sources"] if k != "dump"]
    if {"archive", "hook"} & set(kinds) and not cfg["archives"]:
        kinds = [k for k in kinds if k not in ("archive", "hook")]
    try:
        feeders, _ = inventory.open_sources(cfg, kinds, (), G.game_files, G.root)
    except (OSError, SourceError) as e:
        raise CliError(str(e)) from e
    return feeders


# ── Output ──

TOML_NAME = "theme.toml"


def toml_text(accent, tint, note=""):
    lines = ["# The overlay's game theme seeds (xbr enhance overlay)."]
    if note:
        lines.append("# " + note)
    lines.append("# Derived from this machine's dump: never commit or share this file.")
    lines += ["[overlay.theme]", 'accent = "#%06X"' % accent, 'tint = "#%06X"' % tint, ""]
    return "\n".join(lines)


def report(accent, tint, t, fell, lines, clusters=()):
    """The lines the command prints."""
    out = []
    for c in clusters:
        out.append(
            "  cluster #%06X  L %.2f  C %.3f  %4.1f%%"
            % (_ok_rgb(c), c[0], math.hypot(c[1], c[2]), 100 * c[3])
        )
    out.append("seeds: accent #%06X  tint #%06X" % (accent, tint))
    for k in TOKENS:
        c = t[k]
        out.append("  %-12s %s%s" % (k, hex_of(c), "" if c[3] == 255 else "  alpha %d" % c[3]))
    for line in lines:
        out.append("  " + line)
    if fell & REJECT:
        out.append(
            "these seeds fail their guards (the accent or the status colours): the runtime "
            "falls through to its next source"
        )
    out.append("game.toml preset, once reviewed:")
    out.append("  [overlay.theme]")
    out.append('  accent = "#%06X"' % accent)
    out.append('  tint = "#%06X"' % tint)
    return out


SW, SH = 48, 48


def swatch(t, clusters=()):
    """(w, h, rgba) of a swatch: the clusters on top, then each token over
    a white and a black frame through the panel, with text samples."""
    cols = max(len(TOKENS), len(clusters), 1)
    w, h = cols * SW, SH * 3
    px = bytearray(w * h * 4)

    def box(x0, y0, x1, y1, c):
        for y in range(y0, y1):
            for x in range(x0, x1):
                i = (y * w + x) * 4
                px[i : i + 4] = bytes(c[:3]) + b"\xff"

    for i, c in enumerate(clusters):
        box(
            i * SW,
            0,
            (i + 1) * SW,
            SH,
            from_oklch(c[0], math.hypot(c[1], c[2]), math.atan2(c[2], c[1])),
        )
    for row, fr in enumerate(FRAMES):
        panel = over(t["surface"], fr)
        for i, k in enumerate(TOKENS):
            c = t[k]
            box(i * SW, SH * (row + 1), (i + 1) * SW, SH * (row + 2), panel)
            inner = over(c, panel)
            box(i * SW + 8, SH * (row + 1) + 8, (i + 1) * SW - 8, SH * (row + 2) - 8, inner)
            # A bar of text on it, as the menu draws on that fill.
            ink = (
                t["text"]
                if k not in ("accent", "focus_ring", "header_text", "text", "text_dim")
                else t["on_accent"]
            )
            box(i * SW + 14, SH * (row + 1) + 21, (i + 1) * SW - 14, SH * (row + 1) + 27, ink)
    return w, h, bytes(px)


def configure(p):
    p.add_argument(
        "--out",
        help="the folder theme.toml is written to (default dist/enhance/overlay/); the "
        "runtime reads it from enhance/overlay/ beside config/ or the executable",
    )
    p.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="PATTERN",
        help="the textures to read, by name pattern (repeatable; default game.toml's "
        "[overlay.theme] textures)",
    )
    p.add_argument(
        "--seeds",
        metavar="ACCENT,TINT",
        help="solve these two #RRGGBB seeds and print what they give: no texture is read "
        "and nothing is written (a preset's review)",
    )
    p.add_argument(
        "--swatch",
        metavar="PNG",
        help="also write a swatch of the clusters and the solved colours over a white and "
        "a black frame (from the game's art: keep it on this machine)",
    )
    p.add_argument("--list", action="store_true", help="print the textures read, write nothing")


def _parse_seeds(text):
    parts = (text or "").split(",")
    vals = [parse_hex(p.strip()) for p in parts]
    if len(vals) != 2 or None in vals:
        raise CliError("--seeds %s: two colours, #RRGGBB,#RRGGBB" % text)
    return vals


def run(a):
    G = host.g()
    clusters = ()
    if a.seeds:
        accent, tint = _parse_seeds(a.seeds)
    else:
        patterns = [
            p.lower().replace("\\", "/") for p in (a.only or theme_config(G.m).get("textures", []))
        ]
        if not patterns:
            raise CliError(
                "game.toml has no [overlay.theme] textures and no --only was given: name the "
                "game's menu textures to take the colours from"
            )
        cfg = classes.game_config(G.m)
        images = collect(_open_feeders(G, cfg), patterns)
        if not images:
            raise CliError("no texture matches %s" % ", ".join(patterns))
        if a.list:
            for name, w, h, _ in images:
                host.say("  %s  %dx%d" % (name, w, h))
            return 0
        host.say(
            "%d textures: %s"
            % (
                len(images),
                ", ".join(n for n, *_ in images[:8]) + (", ..." if len(images) > 8 else ""),
            )
        )
        clusters = kmeans(histogram([(w, h, rgba) for _, w, h, rgba in images]))
        accent, tint = seeds(clusters)
    t, fell, lines = solve(accent, tint)
    for line in report(accent, tint, t, fell, lines, clusters):
        host.say(line)
    if a.swatch:
        w, h, px = swatch(t, clusters)
        os.makedirs(os.path.dirname(os.path.abspath(a.swatch)), exist_ok=True)
        png.write(a.swatch, w, h, px, alpha=False)
        host.say("swatch: %s" % a.swatch)
    if a.seeds:
        return 0
    out = a.out or os.path.join(G.root, "dist", "enhance", "overlay")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, TOML_NAME)
    with open(path, "w", encoding="utf-8") as f:
        f.write(toml_text(accent, tint))
    host.say("wrote %s" % path)
    host.say(
        "package does not ship it (it comes from the game's art): copy it to "
        "enhance/overlay/%s beside config/ for overlay.theme = game" % TOML_NAME
    )
    return 0
