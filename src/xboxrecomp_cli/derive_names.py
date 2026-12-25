"""Derived names: names for a game's own code from what the analysis
already knows, each with a confidence tier.

The XDK libraries name the library side (xdklib, xbsdb); a game's own code
stays sub_XXXXXXXX until someone learns what it does. Some of it can be
named from facts the analysis holds, without reading the code:

- strings: middleware writes its function names into its own error text
  ("E02080804 ADXT_Create: parameter error", "cvFsClose #1:handle error",
  "...is NULL.(ADXF_Stop)"). A function whose strings all name one
  identifier, and no other function's strings name it, is that function;
- thunk: a function that is one jmp to a named function is
  <name>_thunk;
- alias: a tail-jump entry inside a named function's body is
  <name>_at_<offset>;
- wrap: a small function whose only call is to a named function, and that
  reads no data, is <name>_wrap;
- table: a function in a named table of function pointers is
  <table>_<index>;
- cross: with a second game of the same engine (--peer), the release
  matcher pairs their functions and each carries the other's names, the
  derived ones too.

A name given inside a [[pipeline.middleware]] range takes that range's
prefix unless it is in the library's own spelling (middleware.py):
ADXT_Create stays, a wrapper of an XDK call is cri_xapi_close_handle_wrap.

The passes run until nothing new comes, so a name one pass gives can seed
another (a CRI name crosses to the other game, where its thunk gets one).

Tiers (the `tier` key of each row, docs/derive.md):

- exact: the name follows from the bytes or the strings with no judgement
  (the function's own error string, a jmp to a named function, equal
  masked bytes in the other game);
- likely: strong evidence, not proof (a similar body in the other game,
  most of a function's strings naming one identifier);
- guess: weak evidence. A guess name ends in GUESS_SUFFIX, so it never
  reads as certain where it is called; every tier but exact starts its
  note with the tier.

A derived row never overrides a name the game already has (the symbol map,
the port names, the XDK names): those are read first and only addresses
still called sub_XXXXXXXX get a row.

  python -m xboxrecomp_cli.derive_names --game NAME XBE DISASM MAP[,MAP] \\
      [--peer NAME XBE DISASM MAP[,MAP]] --out DIR
"""

import argparse
import bisect
import difflib
import json
import os
import re
import struct
import sys
import tomllib
from collections import Counter, defaultdict

from . import cross_match, match, middleware, symbols

TIERS = ("exact", "likely", "guess")
# Passes whose names come from the function's place in its own game.
STRUCTURAL = ("thunk", "alias", "wrap", "table")
GUESS_SUFFIX = "_guess"
# A wrapper is at most this many instructions.
WRAP_MAX_INSNS = 12
# The rounds the passes get before the result is final (each round only
# adds names, so this bounds a chain, never loops).
MAX_ROUNDS = 6
SUB = re.compile(r"^sub_[0-9A-F]{8}$")

# Identifier shapes middleware error text names its functions with. The
# token must look like an API name: a module prefix and a verb (ADXT_Create,
# mwSfdPause, cvFsClose, adxt_trap_entry), never a plain word.
_ID = r"([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+|[a-z]+[A-Z][A-Za-z0-9]*[A-Z][A-Za-z0-9]*)"
STRING_PATTERNS = [
    # "E02080804 ADXT_Create: parameter error", "E1122604 mwSfdPause; ..."
    re.compile(r"^[EW]?[0-9A-F]{3,}[A-Z]?\s*[: ]\s*" + _ID + r"\s*[:;,]"),
    # "E202011: SfxAHn: can't create.", "1071201:SVM_SetCbSvrId:illegal id"
    re.compile(r"^[EW]?[0-9A-F]{3,}[A-Z]?\s*:\s*" + _ID + r"\s*:"),
    # "E1212:mwlRnaStartTrans rna->sj=NULL", "E1204:mwRnaCreate Cannot open"
    re.compile(r"^[EW]?[0-9A-F]{3,}[A-Z]?\s*:\s*" + _ID + r"\s"),
    # "cvFsClose #1:handle error"
    re.compile(r"^" + _ID + r"\s+#\d+\s*:"),
    # "...is NULL.(ADXF_Stop)", "buf is null.(wxCiReqRd)"
    re.compile(r"\(" + _ID + r"\)\s*$"),
    # "Illigal parameter(MAXNCH) in mwSndOpenPort"
    re.compile(r"\bin\s+" + _ID + r"\s*$"),
]
# Tokens the patterns catch that are types, handles or objects, never a
# function of their own.
NOT_FUNCTIONS = {"DirectSound", "IDirectSoundBuffer"}


def string_token(s):
    """The function name a middleware error string carries, or None."""
    s = s.strip()
    for p in STRING_PATTERNS:
        m = p.search(s)
        if m:
            tok = m.group(1)
            if tok in NOT_FUNCTIONS or tok.isupper() or len(tok) < 5:
                return None
            # "E1234:IDirectSoundBuffer_Lock return error": the callee that
            # failed (a COM method, or any name followed by what it
            # returned), not the function that says so; "E301273 :
            # chroma_format is invalid.": a variable.
            if re.match(r"I[A-Z][a-z]", tok) or re.match(
                r"\s*(return|returned|failed|function|is|are|was|must|should|=)\b", s[m.end(1) :]
            ):
                return None
            return tok
    return None


def map_functions(paths):
    """{va: (name, tier)} of every function the maps name, in_gen = false
    ones too (gen keeps its own name there, but the address is still
    taken). A row without a tier key is exact."""
    out = {}
    for p in paths:
        with open(p, "rb") as f:
            d = tomllib.load(f)
        for e in d.get("symbol", []) + d.get("name", []):
            if e.get("kind") == "function" and "addr" in e:
                out.setdefault(e["addr"], (e["name"], e.get("tier", "exact")))
    return out


class Game:
    """One game's analysis: its functions, the names it has, its strings
    and the data that points at its functions."""

    def __init__(self, label, xbe_path, disasm, maps, middleware_rows=()):
        self.label, self.xbe_path, self.disasm, self.maps = label, xbe_path, disasm, maps
        # [[pipeline.middleware]]: a name given in a middleware range takes
        # its prefix unless the library's own spelling marks it already.
        self.rule = middleware.Rule(middleware_rows)
        with open(os.path.join(disasm, "functions.json"), encoding="utf-8") as f:
            self.functions = json.load(f)
        self.by_start = {int(f["start"], 16): f for f in self.functions}
        self.starts = sorted(self.by_start)
        self.names = {}  # va -> name the game already has
        for va, f in self.by_start.items():
            # A name a names file put there (symbols.MARK) is read from that
            # file below, or, when it is derive's own, not a name at all:
            # derive works from the analysis's names, not its last output.
            if not SUB.match(f["name"]) and f.get(symbols.MARK) != f["name"]:
                self.names[va] = f["name"]
        mapped = map_functions(maps)
        # The tier of a name a map gives: a likely hand name hands on
        # likely names, never exact ones.
        self.name_tier = {}
        for va, (name, tier) in mapped.items():
            if va in self.by_start:
                self.names.setdefault(va, name)
                if self.names[va] == name:
                    self.name_tier[va] = tier
        # The names a map gives. A disassembler or Ghidra label crosses only
        # when it is more than one bare word: a C runtime label such as inc
        # or flush could clash with a host's or the runtime's own.
        self.mapped = set(mapped)
        self.globals = {
            va: name
            for va, (name, kind, _note) in cross_match.load_names(maps).items()
            if kind == "global"
        }
        self.strings = defaultdict(list)  # function va -> [string]
        path = os.path.join(disasm, "strings.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for s in json.load(f):
                    for r in s.get("referenced_from", []):
                        fn = self.owner(int(r, 16))
                        if fn is not None:
                            self.strings[fn].append(s["string"])
        self.xrefs = []
        path = os.path.join(disasm, "xrefs.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.xrefs = json.load(f)
        self.jumps = defaultdict(list)  # function va -> [(from, to, type)]
        for x in self.xrefs:
            fr = int(x["from"], 16)
            fn = self.func_at(fr)
            if fn is not None:
                self.jumps[fn].append((fr, int(x["to"], 16), x["type"]))
        self._xbe = None
        self._used = None
        self.derived = {}  # va -> row

    def func_at(self, va):
        i = bisect.bisect_right(self.starts, va) - 1
        if i < 0:
            return None
        f = self.by_start[self.starts[i]]
        return self.starts[i] if va < int(f["end"], 16) else None

    def owner(self, va):
        """The function a code address belongs to: the enclosing body when
        va sits in a tail-jump entry inside another function (the entry is
        a second door into that body, not a function of its own)."""
        fn = self.func_at(va)
        if fn is not None and self.by_start[fn]["detection_method"] == "tail_jump_alias":
            return self.enclosing(fn) or fn
        return fn

    def enclosing(self, va):
        """The function whose body holds va, other than one starting at
        va: the start of the nearest earlier function whose end is past va."""
        i = bisect.bisect_left(self.starts, va) - 1
        while i >= 0 and va - self.starts[i] < 0x10000:
            s = self.starts[i]
            if int(self.by_start[s]["end"], 16) > va and self.by_start[s]["detection_method"] != (
                "tail_jump_alias"
            ):
                return s
            i -= 1
        return None

    def xbe(self):
        if self._xbe is None:
            self._xbe = match.read_xbe(self.xbe_path)
        return self._xbe

    def name(self, va):
        """(name, tier) for va: the game's own name, with its map's tier
        (exact when the map gives none, or for an analysis name), or a
        derived one."""
        if va in self.names:
            return self.names[va], self.name_tier.get(va, "exact")
        d = self.derived.get(va)
        return (d["name"], d["tier"]) if d else (None, None)

    def has(self, name):
        """Whether a function already has name, bare or under a
        middleware prefix."""
        return name in self.used() or any(
            "%s_%s" % (p, name) in self.used() for p in self.rule.prefixes()
        )

    def used(self):
        if self._used is None:
            self._used = set(self.names.values()) | {d["name"] for d in self.derived.values()}
        return self._used

    def add(self, va, name, tier, how, note, source):
        """A derived row for va, unless va has a name or the name is taken.
        Returns True when the row was added."""
        if va in self.names or va in self.derived or va not in self.by_start:
            return False
        if tier == "guess" and not name.endswith(GUESS_SUFFIX):
            name += GUESS_SUFFIX
        name = self.rule.name(name, va, self.by_start[va].get("section"))
        if name in self.used() or symbols.reserved(name) or not symbols.IDENT.match(name):
            return False
        self.used().add(name)
        if tier != "exact":
            note = "%s: %s" % (tier, note)
        self.derived[va] = {
            "addr": va,
            "name": name,
            "kind": "function",
            "tier": tier,
            "how": how,
            "note": note,
            "source": source,
        }
        return True


def weaker(*tiers):
    return max(tiers, key=TIERS.index)


def moved(name, src_va, dst_va):
    """name for the other game's address: a name that ends in its own
    address (a disassembler's atexit_002D5678) gets the new one."""
    tail = "_%08X" % src_va
    return name[: -len(tail)] + "_%08X" % dst_va if name.endswith(tail) else name


def base_name(name):
    return name[: -len(GUESS_SUFFIX)] if name.endswith(GUESS_SUFFIX) else name


# ── passes ──────────────────────────────────────────────────────────────


def pass_strings(g):
    """Middleware functions named by their own error strings."""
    claims = defaultdict(set)  # token -> function vas
    votes = {}
    for va, strs in g.strings.items():
        # A name a function already has is a callee the text quotes.
        toks = Counter(t for t in map(string_token, strs) if t and not g.has(t))
        if toks:
            votes[va] = toks
            for t in toks:
                claims[t].add(va)
    n = 0
    for va, toks in sorted(votes.items()):
        tok, k = toks.most_common(1)[0]
        # Two functions naming one identifier: a caller quoting its callee,
        # or a body split in two. Either way neither is proven.
        if len(claims[tok]) != 1:
            continue
        tier = "exact" if len(toks) == 1 else ("likely" if k * 2 > sum(toks.values()) else None)
        if tier is None:
            continue
        others = sorted(set(toks) - {tok})
        note = "its error strings name %s" % tok
        if others:
            note += " (also %s)" % ", ".join(others)
        if g.add(va, tok, tier, "strings", note, "derive-names strings"):
            n += 1
    return n


def _thunk_target(g, va):
    f = g.by_start[va]
    if f["num_instructions"] != 1:
        return None
    for fr, to, typ in g.jumps.get(va, []):
        if fr == va and typ == "jump" and to in g.by_start and to != va:
            return to
    return None


def pass_thunks(g):
    """One jmp to a named function: <name>_thunk."""
    n = 0
    for va in g.starts:
        if g.name(va)[0]:
            continue
        to = _thunk_target(g, va)
        if to is None:
            continue
        name, tier = g.name(to)
        if not name:
            continue
        if g.add(
            va,
            base_name(name) + "_thunk",
            tier,
            "thunk",
            "jumps to %s (0x%08X)" % (name, to),
            "derive-names thunk",
        ):
            n += 1
    return n


def pass_aliases(g):
    """A tail-jump entry inside a named function: <name>_at_<offset>."""
    n = 0
    for va in g.starts:
        f = g.by_start[va]
        if f["detection_method"] != "tail_jump_alias" or g.name(va)[0]:
            continue
        parent = g.enclosing(va)
        if parent is None:
            continue
        name, tier = g.name(parent)
        if not name:
            continue
        if g.add(
            va,
            "%s_at_%X" % (base_name(name), va - parent),
            tier,
            "alias",
            "an entry %d bytes into %s (0x%08X), reached by tail jumps"
            % (va - parent, name, parent),
            "derive-names alias",
        ):
            n += 1
    return n


def pass_wraps(g):
    """A small function whose only call goes to a named function and that
    names no data: <name>_wrap (likely: it may still shape the arguments)."""
    n = 0
    for va in g.starts:
        f = g.by_start[va]
        if g.name(va)[0] or f["num_instructions"] > WRAP_MAX_INSNS:
            continue
        if f["detection_method"] == "tail_jump_alias":
            continue
        refs = g.jumps.get(va, [])
        calls = {to for _fr, to, typ in refs if typ in ("call", "jump") and to in g.by_start}
        data = [to for _fr, to, typ in refs if typ in ("data_read", "data_imm", "kernel_call")]
        if len(calls) != 1 or data:
            continue
        to = next(iter(calls))
        if to == va:
            continue
        name, tier = g.name(to)
        if not name:
            continue
        if g.add(
            va,
            base_name(name) + "_wrap",
            weaker(tier, "likely"),
            "wrap",
            "only calls %s (0x%08X), %d instructions" % (name, to, f["num_instructions"]),
            "derive-names wrap",
        ):
            n += 1
    return n


def function_tables(g, min_len=3):
    """[(table va, [function va])]: runs of at least min_len dwords in the
    data sections that are each a function start, keyed by the run's first
    address."""
    _base, _size, sections = g.xbe()
    code = {f["section"] for f in g.functions}
    out = []
    starts = set(g.starts)
    for name, va, raw in sections:
        if name in code:
            continue
        run, run_va = [], None
        for off in range(0, len(raw) - 3, 4):
            v = struct.unpack_from("<I", raw, off)[0]
            if v in starts:
                if not run:
                    run_va = va + off
                run.append(v)
                continue
            if len(run) >= min_len:
                out.append((run_va, run))
            run = []
        if len(run) >= min_len:
            out.append((run_va, run))
    return out


def pass_tables(g):
    """A function in a function-pointer table the map names (a global at
    the table's address): <table>_<index>."""
    n = 0
    for tva, fns in function_tables(g):
        tname = g.globals.get(tva)
        if not tname:
            continue
        for i, va in enumerate(fns):
            if g.name(va)[0]:
                continue
            if g.add(
                va,
                "%s_%d" % (tname, i),
                "exact",
                "table",
                "entry %d of %s (0x%08X)" % (i, tname, tva),
                "derive-names table",
            ):
                n += 1
    return n


def _callees(rel, start):
    """A function's callees, in the order of their call sites."""
    fields = rel.masked(rel.by_start[start])[1]
    return [f.va for f in fields if f.kind == "call" and f.va in rel.by_start]


def call_sequences(m):
    """Callee pairs inside changed pairs (match.Match m): each pair's
    ordered callees aligned with the paired ones as anchors; a run of
    unpaired callees as long on both sides pairs in order where
    m.plausible allows. Returns the pairs added."""
    n = 0
    for a, b in list(m.fn.items()):
        sa, sb = _callees(m.ref, a), _callees(m.other, b)
        if not sa or not sb:
            continue
        # An unpaired callee is a token of its own on each side, so only
        # the anchors align and the unpaired runs between them come out as
        # replace blocks.
        ta = [m.fn.get(x, ("a", i)) for i, x in enumerate(sa)]
        tb = [y if y in m.rev else ("b", i) for i, y in enumerate(sb)]
        sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op != "replace" or i2 - i1 != j2 - j1:
                continue
            for x, y in zip(sa[i1:i2], sb[j1:j2]):
                if x in m.fn or y in m.rev:
                    continue
                if m.plausible(x, y) and m.pair(x, y, "callseq"):
                    n += 1
    return n


class Cross:
    """The pairs of two games' functions, scored once (cross_match)."""

    def __init__(self, a, b):
        m = match.Match(match.load(a.xbe_path, a.disasm), match.load(b.xbe_path, b.disasm))
        m.run()
        self.callseq = 0
        for _ in range(MAX_ROUNDS):
            n = call_sequences(m)
            if not n:
                break
            self.callseq += n + m.order() + m.calls()
        self.rows = cross_match.score(m)

    @staticmethod
    def tier(how, size_a, size_b, similar):
        conf = cross_match.confidence(how, size_a, size_b, similar)
        if conf == "high":
            return "exact" if how == "exact" else "likely"
        return "guess" if conf == "medium" else None


def pass_cross(cross, a, b):
    """Each game's names (its own and derived) onto the other's pairs."""
    n = {a.label: 0, b.label: 0}
    for va_a, va_b, how, sa, sb, sim, _conf in cross.rows:
        t = Cross.tier(how, sa, sb, sim)
        if t is None:
            continue
        for src, dst, sva, dva in ((a, b, va_a, va_b), (b, a, va_b, va_a)):
            name, tier = src.name(sva)
            if not name or dst.name(dva)[0]:
                continue
            # A thunk, alias, wrap or table name says where the function
            # sits in its own game; the other game's passes work out its own.
            if src.derived.get(sva, {}).get("how") in STRUCTURAL:
                continue
            if sva not in src.mapped and sva not in src.derived and "_" not in name:
                continue
            tt = weaker(tier, t)
            what = "%s match 0x%08X, %s %.2f" % (src.label, sva, how, sim)
            if dst.add(
                dva,
                moved(base_name(name), sva, dva),
                tt,
                "cross",
                "%s is %s there" % (what, name),
                "derive-names cross %s 0x%08X" % (src.label, sva),
            ):
                n[dst.label] += 1
    return n


def derive(games, cross=None, passes=("strings", "thunk", "alias", "wrap", "table", "cross")):
    """Run the passes over games (one or two) to a fixed point. Returns
    {label: Counter(how -> rows)}."""
    for r in range(MAX_ROUNDS):
        added = 0
        for g in games:
            if "strings" in passes and r == 0:
                added += pass_strings(g)
            if "table" in passes:
                added += pass_tables(g)
            if "thunk" in passes:
                added += pass_thunks(g)
            if "alias" in passes:
                added += pass_aliases(g)
            if "wrap" in passes:
                added += pass_wraps(g)
        if cross is not None and "cross" in passes and len(games) == 2:
            added += sum(pass_cross(cross, games[0], games[1]).values())
        if not added:
            break
    return {g.label: Counter((d["how"], d["tier"]) for d in g.derived.values()) for g in games}


# ── output ──────────────────────────────────────────────────────────────


def _q(s):
    return '"%s"' % s.replace("\\", "\\\\").replace('"', "'").replace("*/", "* /")


def toml_text(g, header):
    lines = ["# " + h if h else "#" for h in header] + [""]
    for d in sorted(g.derived.values(), key=lambda d: d["addr"]):
        lines += [
            "[[symbol]]",
            "addr = 0x%08X" % d["addr"],
            "name = %s" % _q(d["name"]),
            "kind = %s" % _q(d["kind"]),
            "tier = %s" % _q(d["tier"]),
            "note = %s" % _q(d["note"]),
            "source = %s" % _q(d["source"]),
            "",
        ]
    return "\n".join(lines)


def summary(g):
    return {
        "functions": len(g.by_start),
        "named": len(g.names),
        "derived": dict(Counter(d["tier"] for d in g.derived.values())),
        "derived_by_pass": dict(Counter(d["how"] for d in g.derived.values())),
    }


DEFAULT_PATH = "config/symbols.derived.toml"


def game_of(G):
    """A Game from a loaded manifest (manifest.Game): its XBE, analysis and
    every names file but derive's own."""
    maps = [G.symbols]
    if G.names and os.path.realpath(G.names) != os.path.realpath(G.symbols or ""):
        maps.append(G.names)
    maps += [f for f in (G.xdk_symbols, G.imported_symbols) if f]
    return Game(
        G.slug,
        G.xbe,
        os.path.join(G.out, "disasm"),
        [m for m in maps if m and os.path.isfile(m)],
        G.middleware,
    )


def render(g, peer, rel):
    tiers = Counter(d["tier"] for d in g.derived.values())
    hows = Counter(d["how"] for d in g.derived.values())
    head = [
        "%s: names derive worked out for functions nothing else names" % rel,
        "(docs/derive.md). Written by `%s derive%s`; do not edit: a hand name"
        % (g.label, " --peer <%s>" % peer.label if peer else ""),
        "(the symbol map, the port names) and the XDK names win over every",
        "row here, so promote a row by moving it, with a source, to the map.",
        "",
        "tier: exact (follows from the bytes or strings), likely (strong",
        "evidence), guess (weak; the name ends in %s)." % GUESS_SUFFIX,
        "",
        "%d rows: %s; by pass: %s"
        % (
            len(g.derived),
            ", ".join("%d %s" % (tiers[t], t) for t in TIERS if tiers[t]),
            ", ".join("%d %s" % (n, h) for h, n in sorted(hows.items())),
        ),
    ]
    return toml_text(g, head)


def configure(p):
    p.add_argument(
        "--peer",
        metavar="DIR",
        help="another game of the same engine (its folder): names cross both ways",
    )
    p.add_argument(
        "--check",
        action="store_true",
        help="write nothing; fail when the committed file differs from a fresh run",
    )


def run(a):
    from . import host, manifest
    from .host import CliError

    G = host.g()
    if not G.derived_symbols:
        raise CliError(
            "derive writes [pipeline] derived_symbols, which game.toml does not set "
            '(derived_symbols = "%s"; docs/derive.md)' % DEFAULT_PATH
        )
    sides = [G]
    if a.peer:
        sides.append(manifest.load(a.peer))
    for s in sides:
        fj = os.path.join(s.out, "disasm", "functions.json")
        if not os.path.isfile(fj):
            raise CliError("derive reads %s: run analyze there first" % fj)
        if not os.path.isfile(s.xbe):
            raise CliError("derive reads %s, which is not there: import the dump first" % s.xbe)
    games = sorted((game_of(s) for s in sides), key=lambda x: x.label)
    cross = Cross(*games) if len(games) == 2 else None
    derive(games, cross)
    mine = next(x for x in games if x.label == G.slug)
    peer = next((x for x in games if x is not mine), None)
    rel = G.rel(G.derived_symbols)
    text = render(mine, peer, rel)
    s = summary(mine)
    host.say(
        "%d derived name(s) for %d sub_ function(s): %s"
        % (
            len(mine.derived),
            s["functions"] - s["named"],
            ", ".join("%s %d" % (k, v) for k, v in sorted(s["derived_by_pass"].items())),
        )
    )
    if a.check:
        try:
            with open(G.derived_symbols, encoding="utf-8") as f:
                have = f.read()
        except OSError:
            have = None
        if have != text:
            raise CliError("%s is not what derive writes now: run '%s derive'" % (rel, host.prog()))
        host.say("%s is current" % rel)
        return
    os.makedirs(os.path.dirname(G.derived_symbols), exist_ok=True)
    with open(G.derived_symbols, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    host.say("wrote %s" % rel)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m xboxrecomp_cli.derive_names", description=__doc__)
    p.add_argument("--game", nargs=4, metavar=("NAME", "XBE", "DISASM", "MAPS"), required=True)
    p.add_argument("--peer", nargs=4, metavar=("NAME", "XBE", "DISASM", "MAPS"))
    p.add_argument("--out", required=True)
    p.add_argument("--passes", default="strings,thunk,alias,wrap,table,cross")
    o = p.parse_args(argv)
    side = lambda v: Game(v[0], v[1], v[2], [x for x in v[3].split(",") if x])  # noqa: E731
    games = sorted([side(o.game)] + ([side(o.peer)] if o.peer else []), key=lambda g: g.label)
    passes = tuple(x for x in o.passes.split(",") if x)
    cross = Cross(*games) if len(games) == 2 and "cross" in passes else None
    derive(games, cross, passes)
    os.makedirs(o.out, exist_ok=True)
    for g in games:
        with open(os.path.join(o.out, "%s.toml" % g.label), "w", encoding="utf-8") as f:
            f.write(toml_text(g, ["derive-names: %s" % g.label]))
    print(json.dumps({g.label: summary(g) for g in games}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
