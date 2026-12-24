"""Cross-game matcher: carry names between two games of one engine.

Two games from one studio share much more than their XDK libraries: the
engine's own objects are often linked into both with few changes. The
release matcher (match.py) pairs the functions of two releases of one game
by masked bytes, the call graph and link order; run on two games, it pairs
what they share. This scores each pair and carries the names one game's
symbol map has to the other's functions that have none.

Confidence of a pair (the masked bytes' difflib ratio is `similar`):

- high: the exact pass on a function of at least HIGH_MIN_SIZE bytes, or
  any pass with similar >= HIGH_SIMILAR and sizes within HIGH_SIZE_RATIO;
- medium: similar >= MEDIUM_SIMILAR (listed for review, never applied);
- low: the rest (dropped).

A global is carried only from pairs of equal masked bytes, by at least
GLOBAL_MIN_VOTES votes with no conflicting one.

The symbol maps are read as the CLI reads them: [[symbol]] tables
(docs/symbols.md) and [[name]] tables (docs/names.md). Outputs, in --out:

- pairs.json: every pair with its pass, similarity and confidence;
- <game>.toml: [[symbol]] tables for game's map, the high-confidence names
  the other game gives it (sorted by address, the CLI's subset of TOML);
- review.md: the medium pairs where one side has a name.

  python -m xboxrecomp_cli.cross_match --a NAME XBE DISASM MAP[,MAP] \\
      --b NAME XBE DISASM MAP[,MAP] --out DIR
"""

import argparse
import difflib
import json
import os
import sys
import tomllib

from . import match

HIGH_MIN_SIZE = 16
HIGH_SIMILAR = 0.9
HIGH_SIZE_RATIO = 1.25
MEDIUM_SIMILAR = 0.6
GLOBAL_MIN_VOTES = 2
# Changed pairs longer than this get the quick ratio (an upper bound), so
# a huge pair is never scored high on it.
MAX_RATIO = 16384


def load_names(paths):
    """{va: (name, kind, note)} from symbol maps and port-name files."""
    out = {}
    for p in paths:
        if not p:
            continue
        with open(p, "rb") as f:
            d = tomllib.load(f)
        for e in d.get("symbol", []) + d.get("name", []):
            if e.get("kind") not in ("function", "global") or "addr" not in e:
                continue
            if e.get("in_gen", True) is False and e["kind"] == "function":
                continue
            out.setdefault(e["addr"], (e["name"], e["kind"], e.get("note", "")))
    return out


def similarity(ma, mb):
    if ma == mb:
        return 1.0
    sm = difflib.SequenceMatcher(None, ma, mb, autojunk=False)
    if max(len(ma), len(mb)) > MAX_RATIO:
        return min(sm.quick_ratio(), HIGH_SIMILAR - 0.01)
    return sm.ratio()


def confidence(how, size_a, size_b, similar):
    if how == "exact" and min(size_a, size_b) >= HIGH_MIN_SIZE:
        return "high"
    ratio = max(size_a, size_b) / max(1, min(size_a, size_b))
    if (
        similar >= HIGH_SIMILAR
        and ratio <= HIGH_SIZE_RATIO
        and min(size_a, size_b) >= HIGH_MIN_SIZE
    ):
        return "high"
    if similar >= MEDIUM_SIMILAR:
        return "medium"
    return "low"


def score(m):
    """[(a, b, how, size_a, size_b, similar, confidence)] for every pair."""
    rows = []
    for a, b in sorted(m.fn.items()):
        fa, fb = m.ref.by_start[a], m.other.by_start[b]
        ma, mb = m.ref.masked(fa)[0], m.other.masked(fb)[0]
        sim = similarity(ma, mb)
        rows.append(
            (a, b, m.how[a], len(ma), len(mb), sim, confidence(m.how[a], len(ma), len(mb), sim))
        )
    return rows


def global_pairs(m):
    """{ref va: other va} for globals voted by equal-bytes pairs only."""
    votes = {}
    for a, b in m.fn.items():
        if not m._same_shape(a, b):
            continue
        for x, y in m.aligned(a, b):
            if x.kind not in match.DATA_KINDS and x.kind != "imm":
                continue
            if x.kind == "kernel_call" or m.ref.func_at(x.va) is not None:
                continue
            votes.setdefault(x.va, {}).setdefault(y.va, 0)
            votes[x.va][y.va] += 1
    return {
        va: next(iter(c))
        for va, c in votes.items()
        if len(c) == 1 and next(iter(c.values())) >= GLOBAL_MIN_VOTES
    }


def carry(pairs, donor, target, donor_label, item):
    """[[symbol]] dicts for target: donor names on high pairs (donor va ->
    target va) whose target has no name, and whose name the target does
    not use already. Returns (entries, skipped [(va, name, why)])."""
    used = {n for n, _, _ in target.values()}
    out, skipped = [], []
    for dva, (tva, how, sim, kind) in sorted(pairs.items()):
        if dva not in donor:
            continue
        name, dkind, note = donor[dva]
        if dkind != kind:
            continue
        if tva in target:
            if target[tva][0] != name:
                skipped.append((tva, name, "already %s" % target[tva][0]))
            continue
        if name in used:
            skipped.append((tva, name, "name used elsewhere"))
            continue
        used.add(name)
        what = "%s match 0x%08X, %s" % (donor_label, dva, how)
        if sim is not None:
            what += " %.2f" % sim
        out.append(
            {
                "addr": tva,
                "name": name,
                "kind": kind,
                "note": ("(%s) %s" % (what, note)).strip(),
                "source": "cross-match %s 0x%08X%s"
                % (donor_label, dva, "; " + item if item else ""),
            }
        )
    return out, skipped


def _q(s):
    return '"%s"' % s.replace("\\", "\\\\").replace('"', "'").replace("*/", "* /")


def toml_text(entries):
    lines = []
    for e in sorted(entries, key=lambda e: e["addr"]):
        lines += [
            "[[symbol]]",
            "addr = 0x%08X" % e["addr"],
            "name = %s" % _q(e["name"]),
            "kind = %s" % _q(e["kind"]),
            "note = %s" % _q(e["note"]),
            "source = %s" % _q(e["source"]),
            "",
        ]
    return "\n".join(lines)


def review_text(rows, na, nb, la, lb):
    out = [
        "# Medium-confidence pairs (%s <-> %s), not applied" % (la, lb),
        "",
        "| %s | %s name | %s | %s name | pass | similar |" % (la, la, lb, lb),
        "|---|---|---|---|---|---:|",
    ]
    for a, b, how, _, _, sim, conf in rows:
        if conf != "medium" or (a not in na and b not in nb):
            continue
        out.append(
            "| 0x%08X | %s | 0x%08X | %s | %s | %.2f |"
            % (a, na.get(a, ("",))[0], b, nb.get(b, ("",))[0], how, sim)
        )
    return "\n".join(out) + "\n"


def run(a, b, out, item=""):
    """a, b: (label, xbe, disasm dir, [map paths]). Writes the outputs and
    returns a summary dict."""
    m = match.Match(match.load(a[1], a[2]), match.load(b[1], b[2]))
    passes = m.run()
    rows = score(m)
    na, nb = load_names(a[3]), load_names(b[3])
    fwd = {r[0]: (r[1], r[2], r[5], "function") for r in rows if r[6] == "high"}
    rev = {r[1]: (r[0], r[2], r[5], "function") for r in rows if r[6] == "high"}
    for ga, gb in global_pairs(m).items():
        fwd.setdefault(ga, (gb, "global", None, "global"))
        rev.setdefault(gb, (ga, "global", None, "global"))
    to_b, skip_b = carry(fwd, na, nb, a[0], item)
    to_a, skip_a = carry(rev, nb, na, b[0], item)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "pairs.json"), "w", encoding="utf-8") as f:
        json.dump(
            [
                {
                    a[0]: "0x%08X" % r[0],
                    b[0]: "0x%08X" % r[1],
                    "how": r[2],
                    "size": [r[3], r[4]],
                    "similar": round(r[5], 3),
                    "confidence": r[6],
                }
                for r in rows
            ],
            f,
            indent=0,
        )
    for label, ents in ((a[0], to_a), (b[0], to_b)):
        with open(os.path.join(out, "%s.toml" % label), "w", encoding="utf-8", newline="\n") as f:
            f.write(toml_text(ents))
    with open(os.path.join(out, "review.md"), "w", encoding="utf-8") as f:
        f.write(review_text(rows, na, nb, a[0], b[0]))
    conf = {}
    for r in rows:
        conf[r[6]] = conf.get(r[6], 0) + 1
    return {
        "functions": {a[0]: len(m.ref.funcs), b[0]: len(m.other.funcs)},
        "pairs": len(rows),
        "passes": passes,
        "confidence": conf,
        "carried": {a[0]: len(to_a), b[0]: len(to_b)},
        "skipped": {a[0]: len(skip_a), b[0]: len(skip_b)},
    }


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m xboxrecomp_cli.cross_match", description=__doc__)
    p.add_argument("--a", nargs=4, metavar=("NAME", "XBE", "DISASM", "MAPS"), required=True)
    p.add_argument("--b", nargs=4, metavar=("NAME", "XBE", "DISASM", "MAPS"), required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--item", default="", help="a tracker ref for the source key")
    o = p.parse_args(argv)
    side = lambda v: (v[0], v[1], v[2], [x for x in v[3].split(",") if x])  # noqa: E731
    print(json.dumps(run(side(o.a), side(o.b), o.out, o.item), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
