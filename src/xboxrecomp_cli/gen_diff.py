"""Whether two gen/ trees differ in names and comments only.

A symbol map ([pipeline] symbols) renames functions and adds comments; it
must never change what the code does. This compares an old and a new gen/
with every comment blanked and every name the maps give a function put
back to its sub_XXXXXXXX form (and its _gen body), so any other difference
(a changed instruction, a new or lost function) shows.

  python -m xboxrecomp_cli.gen_diff OLD_GEN NEW_GEN --map config/symbols.toml \\
      [--map config/names.toml] [--old-map FILE] [--allow-new recomp_names.h] [--functions] \\
      [--prefix cri]

Later maps win over earlier ones: give them lowest first (an imported file,
then the symbol map). --old-map gives the old tree its own maps, for a
change that moves a name to another address (a better import): without it
both trees use --map.

--prefix folds a middleware prefix's placeholder names (cri_XXXXXXXX for a
function in a [[pipeline.middleware]] range that nothing names) back to
sub_XXXXXXXX as well.

--functions compares function by function, for a change that adds
functions (new seeds): the split files move, but no existing body may.

Exit 0 when the trees agree, 1 with the first differing lines per file.
Files only one side has are listed (--allow-new for the expected ones).
"""

import argparse
import os
import re
import sys
import tomllib

COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
IDENT = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


class Names(dict):
    """{name: sub_XXXXXXXX}, which also folds <prefix>_XXXXXXXX for each
    middleware prefix given."""

    def __init__(self, items=(), prefixes=()):
        super().__init__(items)
        alt = "|".join(re.escape(p) for p in prefixes)
        self.placeholder = re.compile(r"^(?:%s)_([0-9A-F]{8})$" % alt) if alt else None

    def __contains__(self, w):
        return super().__contains__(w) or bool(self.placeholder and self.placeholder.match(w))

    def __missing__(self, w):
        m = self.placeholder.match(w) if self.placeholder else None
        if m is None:
            raise KeyError(w)
        return "sub_" + m.group(1)


def renames(paths, prefixes=()):
    """{name: sub_XXXXXXXX} for the functions the maps name (and the
    placeholders of prefixes)."""
    out = Names(prefixes=prefixes)
    for p in paths:
        with open(p, "rb") as f:
            d = tomllib.load(f)
        for e in d.get("symbol", []) + d.get("name", []):
            if e.get("kind") == "function" and isinstance(e.get("addr"), int):
                out[e["name"]] = "sub_%08X" % e["addr"]
    return out


def normal(text, names):
    text = COMMENT.sub(" ", text)

    def sub(m):
        w = m.group(0)
        if w in names:
            return names[w]
        if w.endswith("_gen") and w[:-4] in names:
            return names[w[:-4]] + "_gen"
        return w

    lines = []
    for line in text.split("\n"):
        line = " ".join(IDENT.sub(sub, line).split())
        if line:
            lines.append(line)
    return lines


def compare(old, new, names, allow_new=(), limit=3, old_names=None):
    """[(file, message)] for every difference that is not a name or a
    comment."""
    old_names = names if old_names is None else old_names
    out = []
    fo = {f for f in os.listdir(old) if f.endswith((".c", ".h"))}
    fn = {f for f in os.listdir(new) if f.endswith((".c", ".h"))}
    for f in sorted(fo - fn):
        out.append((f, "only in the old tree"))
    for f in sorted(fn - fo):
        if f not in allow_new:
            out.append((f, "only in the new tree"))
    for f in sorted(fo & fn):
        with open(os.path.join(old, f), encoding="utf-8", errors="replace") as h:
            a = normal(h.read(), old_names)
        with open(os.path.join(new, f), encoding="utf-8", errors="replace") as h:
            b = normal(h.read(), names)
        if a == b:
            continue
        shown = 0
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                out.append((f, "line %d: %r != %r" % (i + 1, x[:120], y[:120])))
                shown += 1
                if shown >= limit:
                    break
        if len(a) != len(b):
            out.append((f, "%d lines != %d lines" % (len(a), len(b))))
    return out


DEF = re.compile(r"^void ([A-Za-z_][A-Za-z0-9_]*)\(void\)\s*\{?$")


def split_tree(d, names):
    """({function: normalized body lines}, Counter of other lines) over every
    .c and .h in d: function-level, so a function added or moved between
    the split files does not count as a change."""
    from collections import Counter

    funcs, other = {}, Counter()
    for f in sorted(os.listdir(d)):
        if not f.endswith((".c", ".h")):
            continue
        with open(os.path.join(d, f), encoding="utf-8", errors="replace") as h:
            cur = None
            for line in normal(h.read(), names):
                m = DEF.match(line)
                if m:
                    cur = funcs.setdefault(m.group(1), [])
                    cur.append(line)
                elif cur is not None:
                    # A body runs to the next definition: what follows the
                    # last one in a file (a split file ends with it) is
                    # part of it on both sides alike.
                    cur.append(line)
                else:
                    other[line] += 1
    return funcs, other


def compare_functions(old, new, names, old_names=None):
    """(changed, lost, added, other_lost, other_added): function bodies that
    differ, functions only the old or the new tree has, and how many other
    lines (declarations, table rows) each side lacks."""
    fo, oo = split_tree(old, names if old_names is None else old_names)
    fn, on = split_tree(new, names)
    changed = sorted(k for k in fo.keys() & fn.keys() if fo[k] != fn[k])
    lost = sorted(fo.keys() - fn.keys())
    added = sorted(fn.keys() - fo.keys())
    return changed, lost, added, sum((oo - on).values()), sum((on - oo).values())


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m xboxrecomp_cli.gen_diff", description=__doc__)
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--map", action="append", default=[])
    p.add_argument("--old-map", action="append", default=None)
    p.add_argument("--allow-new", action="append", default=[])
    p.add_argument(
        "--prefix",
        action="append",
        default=[],
        help="a [[pipeline.middleware]] prefix: fold its <prefix>_XXXXXXXX names to sub_",
    )
    p.add_argument(
        "--functions",
        action="store_true",
        help="compare function by function: new functions are allowed, a changed or lost one is not",
    )
    a = p.parse_args(argv)
    names = renames(a.map, a.prefix)
    old_names = renames(a.old_map, a.prefix) if a.old_map is not None else None
    if a.functions:
        changed, lost, added, o_lost, o_added = compare_functions(a.old, a.new, names, old_names)
        for k in changed[:20]:
            print("changed: %s" % k)
        for k in lost[:20]:
            print("lost: %s" % k)
        print(
            "%d function(s) changed, %d lost, %d new; %d other line(s) gone, %d added"
            % (len(changed), len(lost), len(added), o_lost, o_added)
        )
        return 1 if changed or lost or o_lost else 0
    diffs = compare(a.old, a.new, names, a.allow_new, old_names=old_names)
    for f, msg in diffs:
        print("%s: %s" % (f, msg))
    print(
        "%d name(s) folded; %s"
        % (len(names), "names and comments only" if not diffs else "%d difference(s)" % len(diffs))
    )
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
