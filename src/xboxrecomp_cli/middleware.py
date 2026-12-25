"""Third-party code a game links in ([[pipeline.middleware]],
docs/symbols.md): address ranges and sections whose functions carry a
prefix, so a reader of gen sees at a glance which code is a library the
port has no reason to read yet (CRI's ADX and Sofdec, say).

The rule reaches names two ways:

- derive (derive_names) prefixes the names it gives a function in a
  range, except a name already in the library's own spelling (`own`, a
  list of the library's name prefixes): `ADXT_Create` and
  `mwRnaCreate_thunk` stay as they are, a wrapper named after an XDK
  callee becomes `cri_xapi_close_handle_wrap`;
- the symbol stage (symbols.apply_names) calls every function in a range
  that no names file names `<prefix>_XXXXXXXX` instead of `sub_XXXXXXXX`.

Hand names are written in the map itself, with the prefix unless they
are in the library's own spelling: the map is what hand-written code and
the game's tests read. A map name shaped like a placeholder is refused
(placeholder_names), so the placeholders stay the symbol stage's.
"""

import re

KEYS = ("prefix", "note", "ranges", "sections", "own")
PREFIX = re.compile(r"^[a-z][a-z0-9]*$")
OWN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def check(rows):
    """Problems in [[pipeline.middleware]] (validated manifest rows), as
    'pipeline.middleware[i]...: why' strings."""
    errors, seen = [], []  # (start, end, row) of every range so far
    for i, e in enumerate(rows):
        name = "pipeline.middleware[%d]" % i
        bad = sorted(set(e) - set(KEYS))
        if bad:
            errors.append("%s: unknown key %s" % (name, ", ".join(bad)))
        p = e.get("prefix")
        if not isinstance(p, str) or not PREFIX.match(p):
            errors.append('%s.prefix: a lower-case word such as "cri"' % name)
        elif p in ("sub", "loc"):
            errors.append("%s.prefix: %s_ is the generated names' own" % (name, p))
        if "note" in e and not isinstance(e["note"], str):
            errors.append("%s.note: a string" % name)
        ranges, sections = e.get("ranges", []), e.get("sections", [])
        if not ranges and not sections:
            errors.append("%s: needs ranges or sections" % name)
        if not isinstance(ranges, list):
            errors.append("%s.ranges: a list of [start, end] pairs" % name)
            ranges = []
        for j, r in enumerate(ranges):
            ok = (
                isinstance(r, list)
                and len(r) == 2
                and all(isinstance(v, int) and not isinstance(v, bool) for v in r)
                and 0 <= r[0] < r[1] <= 1 << 32
            )
            if not ok:
                errors.append(
                    "%s.ranges[%d]: [start, end], guest addresses with start < end" % (name, j)
                )
                continue
            other = next((o for lo, hi, o in seen if r[0] < hi and lo < r[1]), None)
            if other:
                errors.append("%s.ranges[%d]: overlaps a range of %s" % (name, j, other))
            seen.append((r[0], r[1], name))
        if not isinstance(sections, list) or not all(isinstance(s, str) and s for s in sections):
            errors.append("%s.sections: a list of section names" % name)
        own = e.get("own", [])
        if not isinstance(own, list) or not all(isinstance(s, str) and OWN.match(s) for s in own):
            errors.append('%s.own: a list of name prefixes such as "ADXT_"' % name)
    return errors


class Rule:
    """The prefix each function start gets, from validated rows."""

    def __init__(self, rows=()):
        self.ranges = []  # (start, end, prefix), end exclusive
        self.sections = {}  # section name -> prefix
        self.own = {}  # prefix -> the library's own name prefixes
        for e in rows or ():
            for lo, hi in e.get("ranges", []):
                self.ranges.append((lo, hi, e["prefix"]))
            for s in e.get("sections", []):
                self.sections[s] = e["prefix"]
            self.own.setdefault(e["prefix"], set()).update(e.get("own", []))

    def __bool__(self):
        return bool(self.ranges or self.sections)

    def prefixes(self):
        return {p for _lo, _hi, p in self.ranges} | set(self.sections.values())

    def prefix(self, va, section=None):
        """The prefix of the function starting at va (in section), or None."""
        if section in self.sections:
            return self.sections[section]
        for lo, hi, p in self.ranges:
            if lo <= va < hi:
                return p
        return None

    def name(self, name, va, section=None):
        """name with the prefix of va's range, when it lacks it and is not
        in the library's own spelling."""
        p = self.prefix(va, section)
        if p is None or name.startswith(p + "_") or self.is_own(name, p):
            return name
        return "%s_%s" % (p, name)

    def is_own(self, name, prefix):
        """Whether name is in the own spelling of prefix's library
        (ADXT_Create, mwSfdStop): it marks itself, so it takes no prefix."""
        return any(name.startswith(o) for o in self.own.get(prefix, ()))

    def placeholder_names(self, names):
        """The names shaped like one of this rule's placeholders
        (<prefix>_XXXXXXXX), which a names file may not give: the symbol
        stage owns them, and a pasted placeholder list would read as names."""
        shape = re.compile(
            r"^(%s)_[0-9A-Fa-f]{8}$" % "|".join(re.escape(p) for p in sorted(self.prefixes()))
        )
        return sorted(n for n in names if shape.match(n)) if self else []

    def placeholder(self, va, section=None):
        """<prefix>_XXXXXXXX for a function in a range, or None."""
        p = self.prefix(va, section)
        return None if p is None else "%s_%08X" % (p, va)

    def key(self):
        """A stable text of the rule, for the generation key. own is left
        out: it changes only derive's names, which reach the key through
        the derived names file."""
        parts = ["%s:%08X-%08X" % (p, lo, hi) for lo, hi, p in sorted(self.ranges)]
        parts += ["%s:%s" % (p, s) for s, p in sorted(self.sections.items())]
        return ",".join(parts)
