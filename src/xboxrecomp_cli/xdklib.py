"""XDK library names from the XDK's own .lib files (docs/xdklib.md).

A title links the XDK's libraries statically, so each library function's
code sits in the XBE byte for byte, except the fields the linker patched
(call targets, data addresses). `xdklib` reads the release .lib archives
of the title's XDK build (xapilib, d3d8, d3dx8, dsound, xgraphics; never the
debug *d.lib, which retail titles do not link), masks each function's
relocated bytes and matches it against every function start the analysis
found: an exact masked match, unique both ways. Each match's relocations
then name what it calls and the globals it uses (a REL32 to a function, a
DIR32 to a datum), and cross-check the direct matches.

The .lib files are the user's own (a licensed XDK): the path comes from
--lib or XBR_XDK_LIBS, never from a committed file, and nothing of them
reaches a repo but the names, in [pipeline] imported_symbols's first file,
tagged `source = "xdk-<build>"`. Names follow xbsdb's <lib>_<snake case>
(xbsdb.name_for), and the file sits above XbSymbolDatabase's: an exact
match beats a signature.
"""

import bisect
import os
import re
from collections import defaultdict, namedtuple

from . import coff, host, xbe, xbsdb
from .host import CliError

# The release archives, by the XBE library name their code goes with.
LIBS = {
    "xapilib": "XAPILIB",
    "d3d8": "D3D8",
    "d3dx8": "D3DX8",
    "dsound": "DSOUND",
    "xgraphics": "XGRAPHC",
}
ENV = "XBR_XDK_LIBS"
DEFAULT_PATH = "config/symbols.xdk.toml"
# A function this short matches too much by chance unless its bytes are
# unique in the game; below MIN_FIXED fixed bytes it is never matched
# directly (relocations may still name it).
MIN_FIXED = 8

Match = namedtuple("Match", "va lib symbol how")


# ── names ───────────────────────────────────────────────────────────────

# MSVC's special names (??0 constructor, ??_H vector constructor iterator).
_SPECIAL = {
    "0": "ctor",
    "1": "dtor",
    "2": "operator_new",
    "3": "operator_delete",
    "4": "operator_assign",
    "7": "operator_not",
    "8": "operator_eq",
    "9": "operator_ne",
    "A": "operator_index",
    "B": "operator_cast",
    "C": "operator_arrow",
    "D": "operator_mul",
    "E": "operator_inc",
    "F": "operator_dec",
    "G": "operator_sub",
    "H": "operator_add",
    "K": "operator_div",
    "M": "operator_lt",
    "O": "operator_gt",
    "R": "operator_call",
    "X": "operator_mul_assign",
    "Y": "operator_add_assign",
    "Z": "operator_sub_assign",
    "_0": "operator_div_assign",
    "_7": "vftable",
    "_E": "vector_deleting_dtor",
    "_G": "scalar_deleting_dtor",
    "_H": "vector_ctor_iterator",
    "_I": "vector_dtor_iterator",
    "_L": "eh_vector_ctor_iterator",
    "_M": "eh_vector_dtor_iterator",
    "_U": "operator_new_array",
    "_V": "operator_delete_array",
}
# Symbols that name no function or global worth a name: string literals,
# float constants, RTTI, kernel import slots (the toolkit names those), and
# the game's own entry point (xapilib's mainCRTStartup calls it; the game
# wrote it).
_SKIP = re.compile(r"^(\?\?_C@|\?\?_R|__real@|__xmm@|__imp_|_main$|_?\$|\.)")


def _scopes(body):
    """The names of a decorated symbol's scope list up to its "@@", innermost
    first, with back references (a digit) and template scopes resolved."""
    parts = []
    while body and not body.startswith("@"):
        if body[0].isdigit():
            i = int(body[0])
            parts.append(parts[i] if i < len(parts) else "")
            body = body[1:]
            continue
        if body.startswith("?$"):
            end = body.find("@")
            parts.append(body[2:end])
            close = body.find("@@", end)
            body = body[close + 2 :] if close >= 0 else ""
            continue
        end = body.find("@")
        if end < 0:
            break
        parts.append(body[:end])
        body = body[end + 1 :]
    return parts


def undecorate(sym):
    """(readable name, short name): the C or MSVC C++ symbol as
    `Scope::Name` and as `Class_Name` (the innermost scope and the name, as
    XbSymbolDatabase spells members: CDevice_KickOff, D3D_SetFence).
    __ehhandler$X, the exception handler the compiler wrote for X, is
    X's short name with _EhHandler."""
    if sym.startswith("__ehhandler$"):
        readable, short = undecorate(sym[len("__ehhandler$") :])
        return readable + " (exception handler)", short + "_EhHandler"
    if sym.startswith("??$"):
        # A template function: its name, and its first class argument.
        name = sym[3 : sym.find("@")]
        arg = re.match(r"[VU](\w+?)@", sym[3 + len(name) + 1 :])
        short = "%s_%s" % (name.strip("_"), arg.group(1)) if arg else name.strip("_")
        return "%s<%s>" % (name, arg.group(1) if arg else ""), short
    if sym.startswith("??"):
        key = sym[2:4] if sym[2] == "_" else sym[2]
        special = _SPECIAL.get(key, "operator")
        scopes = _scopes(sym[2 + len(key) :])
        readable = "::".join(list(reversed(scopes)) + [special])
        return readable, "_".join(([scopes[0]] if scopes else []) + [special])
    if sym.startswith("?"):
        end = sym.find("@")
        if end < 0:
            return sym, re.sub(r"\W", "_", sym).strip("_")
        name = sym[1:end]
        scopes = _scopes(sym[end + 1 :])
        readable = "::".join(list(reversed(scopes)) + [name])
        return readable, "_".join(([scopes[0]] if scopes else []) + [name])
    s = sym[1:] if sym[:1] in ("_", "@") else sym
    s = re.sub(r"@\d+$", "", s)
    return s, s


# ── matching ────────────────────────────────────────────────────────────


def _fixed_spans(mask):
    spans, i, n = [], 0, len(mask)
    while i < n:
        if mask[i]:
            i += 1
            continue
        j = i
        while j < n and not mask[j]:
            j += 1
        spans.append((i, j))
        i = j
    return spans


class Image:
    """The XBE's bytes by VA."""

    def __init__(self, path):
        with open(path, "rb") as f:
            self.data = f.read()
        head = self.data[: xbe.header_size(self.data)]
        # (start, end of the raw bytes, end in memory, file offset)
        self.sections = sorted(
            (s.va, s.va + min(s.vsize, s.raw_size), s.va + max(s.vsize, s.raw_size), s.raw_off)
            for s in xbe.sections(head)
        )
        self.libraries = xbe.libraries(head)
        self._starts = [s[0] for s in self.sections]

    def read(self, va, n):
        i = bisect.bisect_right(self._starts, va) - 1
        if i < 0:
            return b""
        lo, hi, _end, off = self.sections[i]
        if not lo <= va < hi:
            return b""
        return self.data[off + va - lo : off + min(va + n, hi) - lo]

    def dword(self, va):
        b = self.read(va, 4)
        return int.from_bytes(b, "little") if len(b) == 4 else None

    def contains(self, va):
        i = bisect.bisect_right(self._starts, va) - 1
        return i >= 0 and self.sections[i][0] <= va < self.sections[i][2]


def candidates(funcs):
    """Library functions worth matching directly, deduplicated: one per
    (name, masked bytes), with enough fixed bytes. Compiler labels ($L45066,
    $E1: exception unwind funclets) still end the function before them, but
    are never names."""
    seen, out = set(), []
    for lib, f in funcs:
        fixed = len(f.code) - sum(f.mask)
        if fixed < MIN_FIXED or _SKIP.match(f.name):
            continue
        key = (f.name, bytes(b if not m else 0 for b, m in zip(f.code, f.mask)), f.mask)
        if key in seen:
            continue
        seen.add(key)
        out.append((lib, f))
    return out


def match(image, starts, funcs):
    """Direct matches: {va: [(lib, Function)]} for every function start
    whose bytes equal a library function's outside its masked fields."""
    index = defaultdict(list)  # (prefix len, prefix) -> [(lib, f, spans)]
    for lib, f in candidates(funcs):
        spans = _fixed_spans(f.mask)
        a, b = spans[0]
        if a != 0:
            # Starts with a relocated field: key on its first fixed run.
            index[("@", a, min(b - a, 16))].append((lib, f, spans))
            continue
        index[(0, min(b, 16))].append((lib, f, spans))
    keys = defaultdict(set)
    for k in index:
        if k[0] == "@":
            keys["@"].add((k[1], k[2]))
        else:
            keys[0].add(k[1])
    hits = defaultdict(list)
    for va in starts:
        head = image.read(va, 64)
        probes = [((0, n), head[:n]) for n in keys[0]]
        probes += [(("@", a, n), head[a : a + n]) for a, n in keys["@"]]
        for k, prefix in probes:
            for lib, f, spans in index.get(k, ()):
                if (k[0] == 0 and f.code[: k[1]] != prefix) or (
                    k[0] == "@" and f.code[k[1] : k[1] + k[2]] != prefix
                ):
                    continue
                body = image.read(va, len(f.code))
                if len(body) != len(f.code):
                    continue
                if all(body[a:b] == f.code[a:b] for a, b in spans):
                    hits[va].append((lib, f))
    return hits


Result = namedtuple("Result", "functions globals ambiguous checks folded")


def _targets(image, va, f):
    """{offset: (target symbol, address the field points at)} of f's call
    fields at va: REL32 and DIR32 to a function, addend 0."""
    out = {}
    for off, target, typ in f.relocs:
        if target is None or not target.name or field_addend(f, off) != 0:
            continue
        field = image.dword(va + off)
        if field is None:
            continue
        if typ == coff.REL32:
            out[off] = (target.name, (va + off + 4 + field) & 0xFFFFFFFF)
        elif typ == coff.DIR32 and target.type & 0xF0 == coff.TYPE_FUNCTION:
            out[off] = (target.name, field)
    return out


def _support(image, va, fs, known):
    """{name: (lib, support)} of the candidates fs at va that the named
    functions back. Only discriminating fields count: a field where the
    candidates name different callees (a ??_G body's destructor call), not
    one they all share (its operator delete). A candidate one of whose
    fields lands on a function named otherwise is out; one with no backed
    discriminating field has support 0."""
    targets = {f.name: _targets(image, va, f) for _lib, f in fs}
    offsets = set().union(*(t.keys() for t in targets.values()))
    discriminating = {
        off for off in offsets if len({t.get(off, (None, None))[0] for t in targets.values()}) > 1
    }
    out = {}
    for lib, f in fs:
        if f.name in out:
            continue
        support, ok = 0, True
        for off, (name, to) in targets[f.name].items():
            if to in known:
                if known[to] != name:
                    ok = False
                    break
                if off in discriminating:
                    support += 1
        if ok:
            out[f.name] = (lib, support)
    return out


def resolve(image, hits, funcs, lib_of=None):
    """Names from the direct hits and their relocations.

    functions: {va: Match}. A VA two names match, or a name two VAs match,
    is settled by the relocations: the candidate with the most
    discriminating call fields (_support) landing on functions already
    named as its relocations say wins, if it beats every other candidate
    at that VA and every other VA wanting that name outright. Otherwise it
    is left out (ambiguous: [(va, names)]). Then each unique match's relocations name
    what it calls (REL32) and the globals it uses (DIR32 to a datum), when
    every caller agrees. checks: (agree, [(name, matched at, called at)])
    between direct matches and the calls into them. folded: [(va, kept,
    other)] for a call target already named otherwise: the linker folded
    identical functions (/OPT:ICF) into one."""
    by_name = defaultdict(set)
    for va, fs in hits.items():
        for _lib, f in fs:
            by_name[f.name].add(va)
    lib_of = lib_of or (lambda name: "CRT")
    out = {}
    for va, fs in sorted(hits.items()):
        names = {f.name for _, f in fs}
        if len(names) == 1 and len(by_name[next(iter(names))]) == 1:
            lib, f = fs[0]
            out[va] = Match(va, lib, f.name, "exact")
    for _round in range(8):
        known = {va: m.symbol for va, m in out.items()}
        used = {m.symbol for m in out.values()}
        proposals = {}  # va -> (name, lib, support)
        for va, fs in sorted(hits.items()):
            if va in out:
                continue
            ranked = sorted(
                (
                    (sup, name, lib)
                    for name, (lib, sup) in _support(image, va, fs, known).items()
                    if name not in used
                ),
                reverse=True,
            )
            # The best must be backed and beat the runner-up outright.
            if ranked and ranked[0][0] > 0 and (len(ranked) == 1 or ranked[1][0] < ranked[0][0]):
                sup, name, lib = ranked[0]
                proposals[va] = (name, lib, sup)
        # A name two VAs propose goes to the one backed strictly most.
        by_name = defaultdict(list)
        for va, (name, lib, sup) in proposals.items():
            by_name[name].append((sup, va, lib))
        added = 0
        for name, cands in by_name.items():
            cands.sort(reverse=True)
            if len(cands) > 1 and cands[1][0] >= cands[0][0]:
                continue
            sup, va, lib = cands[0]
            out[va] = Match(va, lib, name, "exact")
            added += 1
        if not added:
            break
    calls, data = defaultdict(set), defaultdict(set)
    for va, m in out.items():
        f = next(f for _, f in hits[va] if f.name == m.symbol)
        for off, target, typ in f.relocs:
            if target is None or not target.name or _SKIP.match(target.name):
                continue
            field = image.dword(va + off)
            if field is None or field_addend(f, off) != 0:
                continue
            if typ == coff.REL32:
                calls[target.name].add((va + off + 4 + field) & 0xFFFFFFFF)
            elif typ == coff.DIR32:
                if target.type & 0xF0 == coff.TYPE_FUNCTION:
                    calls[target.name].add(field)
                else:
                    data[target.name].add(field)
    agree, disagree, folded = 0, [], []
    named_va = {m.symbol: va for va, m in out.items()}
    for name, vas in sorted(calls.items()):
        if len(vas) != 1:
            continue
        (to,) = vas
        if name in named_va:
            if named_va[name] == to:
                agree += 1
            elif out[named_va[name]].how == "exact":
                disagree.append((name, named_va[name], to))
            continue
        if to in out:
            if out[to].symbol != name:
                folded.append((to, out[to].symbol, name))
            continue
        if not image.contains(to):
            continue
        out[to] = Match(to, lib_of(name), name, "relocation")
        named_va[name] = to
    ambiguous = [
        (va, sorted({f.name for _, f in fs})) for va, fs in sorted(hits.items()) if va not in out
    ]
    globs = {}
    for name, vas in sorted(data.items()):
        if len(vas) == 1:
            (to,) = vas
            if image.contains(to) and to not in out:
                globs[to] = Match(to, lib_of(name), name, "relocation")
    return Result(out, globs, ambiguous, (agree, disagree), folded)


def field_addend(f, off):
    """The addend the object stores in a relocated field (0 for most)."""
    if off + 4 > len(f.code):
        return None
    return int.from_bytes(f.code[off : off + 4], "little", signed=True)


# ── the command ─────────────────────────────────────────────────────────


def lib_dir(arg, image):
    """The folder of the title's XDK build: --lib or XBR_XDK_LIBS, its
    <build> subfolder (the XBE's XAPILIB build) when there is one, else
    itself."""
    d = arg or os.environ.get(ENV)
    if not d:
        raise CliError(
            "xdklib reads your XDK's .lib files: pass --lib DIR or set %s (never a committed "
            "path; docs/xdklib.md)" % ENV
        )
    build = next((v.rsplit(".", 1)[-1] for n, v in image.libraries if n == "XAPILIB"), None)
    for cand in ([os.path.join(d, build)] if build else []) + [d]:
        if any(os.path.isfile(os.path.join(cand, n + ".lib")) for n in LIBS):
            return cand, build or "unknown"
    raise CliError("no XDK .lib files (%s) in %s" % (", ".join(n + ".lib" for n in LIBS), d))


def load_libs(d):
    """([(lib, coff.Function)], {symbol: lib}) of the release archives in d:
    the functions, and the library defining each external symbol."""
    funcs, defs = [], {}
    for stem, lib in LIBS.items():
        p = os.path.join(d, stem + ".lib")
        if not os.path.isfile(p):
            continue
        with open(p, "rb") as f:
            data = f.read()
        found = coff.library(data)
        funcs += [(crt_or(lib, fn.name), fn) for fn in found]
        for name in coff.definitions(data) + [fn.name for fn in found]:
            defs.setdefault(name, crt_or(lib, name))
    return funcs, defs


# C runtime functions a library carries its own copy of (dsound's log10,
# fabsf): crt_, like the ones no archive defines, not the library's prefix.
# fabsf, _log10f@4, ?log10@@YAMM@Z (the C++ float overload).
_CRT = re.compile(
    r"(a?(sin|cos|tan)h?|atan2|sqrt|pow|exp|log|log10|fabs|floor|ceil|fmod|frexp|ldexp"
    r"|modf)f?|(mem|str|wcs)[a-z]+"
)


def crt_or(lib, name):
    return "CRT" if _CRT.fullmatch(undecorate(name)[1]) else lib


def lib_for(defs):
    """The library a symbol comes from: the archive defining it; a symbol
    none defines is the C runtime's (libcmt: memmove, _allmul, sprintf);
    an exception handler goes with its function."""

    def lib_of(name):
        if name.startswith("__ehhandler$"):
            return lib_of(name[len("__ehhandler$") :])
        return defs.get(name, "CRT")

    return lib_of


def plan_name(lib, symbol):
    """The Hit name xbsdb.name_for turns into <lib>_<snake case>."""
    _readable, short = undecorate(symbol)
    # Direct3D_X is D3D_X to XbSymbolDatabase and the hand names; split as
    # words it would read direct3_d.
    short = short.replace("Direct3D", "D3D")
    # C runtime names are lower case already (_SEH_prolog, _CIpow): kept
    # whole, not split as C++ class names.
    return short.lower() if lib == "CRT" else short


def hits_for_plan(res):
    """The matches as xbsdb Hits (callconv: how it matched; params: the
    decorated symbol), so xbsdb.plan names them alike."""
    out = []
    for kind, ms in (("fun", res.functions), ("var", res.globals)):
        for m in ms.values():
            out.append(xbsdb.Hit(m.lib, 0, kind, m.how, plan_name(m.lib, m.symbol), m.va, m.symbol))
    return out


def note(h):
    readable = undecorate(h.params)[0]
    how = "exact masked match" if h.callconv == "exact" else "a matched caller's relocation"
    lib = "C runtime" if h.lib == "CRT" else "XDK %s" % h.lib
    return "%s: %s, %s" % (readable, lib, how)


def compare(rows, other):
    """xdklib's rows against xbsdb's ([pipeline] imported_symbols): (same
    address, other name: [(va, xdklib name, xbsdb name)]; xbsdb's function
    names at an address xdklib names nothing: [(va, name)]; one name at two
    addresses: [(name, xdklib va, xbsdb va)])."""
    mine = {r["addr"]: r["name"] for r in rows}
    by_name = {r["name"]: r["addr"] for r in rows}
    spelled, only, moved = [], [], []
    for r in other:
        va, name = r["addr"], r["name"]
        if va in mine:
            if mine[va] != name:
                spelled.append((va, mine[va], name))
        elif r["kind"] == "function":
            only.append((va, name))
        if name in by_name and by_name[name] != va:
            moved.append((name, by_name[name], va))
    return spelled, only, moved


def configure(p):
    p.add_argument("--lib", metavar="DIR", help="your XDK's lib folder (default: $%s)" % ENV)
    p.add_argument(
        "--check",
        action="store_true",
        help="write nothing; fail when the committed file differs from a fresh match",
    )


def run(a):
    from . import pipeline, symbols

    G = host.g()
    if not G.xdk_symbols:
        raise CliError(
            "xdklib writes [pipeline] xdk_symbols, which game.toml does not set "
            '(xdk_symbols = "%s"; docs/xdklib.md)' % DEFAULT_PATH
        )
    if not os.path.isfile(G.xbe):
        raise CliError("xdklib reads %s, which is not there: import the dump first" % G.rel(G.xbe))
    functions = xbsdb._functions(G)
    if functions is None:
        raise CliError(
            "xdklib matches function starts: run '%s analyze' first (%s)"
            % (host.prog(), G.rel(os.path.join(G.out, "disasm", "functions.json")))
        )
    image = Image(G.xbe)
    d, build = lib_dir(a.lib, image)
    funcs, defs = load_libs(d)
    res = resolve(image, match(image, sorted(functions), funcs), funcs, lib_for(defs))
    scan = xbsdb.Scan("-", image.libraries, hits_for_plan(res))
    hand = pipeline.symbol_entries(imported=False) or []
    p = xbsdb.plan(
        scan,
        hand,
        functions,
        xbsdb.image_range(G.xbe),
        source="xdk-%s" % build,
        note=note,
        imported=xbsdb.imported_names(G),
    )
    other = []
    if G.imported_symbols and os.path.isfile(G.imported_symbols):
        other = symbols.load(G.imported_symbols)
    cmp = compare(p.rows, other)
    rel = G.rel(G.xdk_symbols)
    text = render(rel, build, scan, p, res, cmp, host.sha256_path(G.xbe))
    host.say(xbsdb.report(p, rel))
    host.say(summary(res, cmp, other))
    if a.check:
        try:
            with open(G.xdk_symbols, encoding="utf-8") as f:
                have = f.read()
        except OSError:
            have = None
        if have != text:
            raise CliError("%s is not what xdklib writes now: run '%s xdklib'" % (rel, host.prog()))
        host.say("%s is current" % rel)
        return
    os.makedirs(os.path.dirname(G.xdk_symbols), exist_ok=True)
    with open(G.xdk_symbols, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    host.say("wrote %s" % rel)


def summary(res, cmp, other):
    spelled, only, moved = cmp
    lines = [
        "%d function(s) by exact match, %d by relocation, %d global(s); %d ambiguous left out"
        % (
            sum(m.how == "exact" for m in res.functions.values()),
            sum(m.how != "exact" for m in res.functions.values()),
            len(res.globals),
            len(res.ambiguous),
        ),
        "calls into exact matches: %d agree, %d disagree; %d folded function(s)"
        % (res.checks[0], len(res.checks[1]), len(res.folded)),
    ]
    if other:
        lines.append(
            "against xbsdb: %d spelled otherwise at one address, %d xbsdb-only function(s), "
            "%d name(s) at another address" % (len(spelled), len(only), len(moved))
        )
    return "\n".join(lines)


def render(rel, build, scan, p, res, cmp, xbe_sha256):
    """The names file, in xbsdb's layout (xbsdb.render) with xdklib's
    header, its checks and [import] table."""
    intro = [
        "# %s: XDK library names, by exact match of the XDK %s .lib files'" % (rel, build),
        "# functions (relocated bytes masked) against this game's function starts.",
        "# Written by `%s xdklib`; do not edit. A hand name (the symbol map, the" % host.prog(),
        "# port names) wins over every name here; put corrections there. Only the",
        "# names come from the libraries (docs/xdklib.md).",
    ]
    extra = []
    spelled, only, moved = cmp
    if res.checks[1]:
        extra += ["#", "# Calls that disagree with an exact match (symbol, matched at, called at):"]
        extra += ["#   %s: 0x%08X, 0x%08X" % row for row in res.checks[1]]
    if res.folded:
        extra += ["#", "# Folded functions (one body, kept name, other name):"]
        extra += ["#   0x%08X %s, %s" % row for row in res.folded]
    if res.ambiguous:
        extra += ["#", "# Ambiguous, left out (address, names whose code it matches):"]
        extra += ["#   0x%08X %s" % (va, ", ".join(ns)) for va, ns in res.ambiguous]
    if spelled:
        extra += ["#", "# XbSymbolDatabase spells otherwise (address, this name, its name):"]
        extra += ["#   0x%08X %s: %s" % row for row in spelled]
    if moved:
        extra += ["#", "# XbSymbolDatabase puts a name elsewhere (name, here, there):"]
        extra += ["#   %s: 0x%08X, 0x%08X" % row for row in moved]
    if only:
        extra += ["#", "# XbSymbolDatabase names, no match here (its name stays):"]
        extra += ["#   0x%08X %s" % row for row in only]
    meta = [
        "[import]",
        'tool = "xdklib"',
        "xdk_build = %s" % xbsdb._s(build),
        "archives = [%s]" % ", ".join(xbsdb._s(n + ".lib") for n in LIBS),
        "xbe_sha256 = %s" % xbsdb._s(xbe_sha256),
        "libraries = [%s]" % ", ".join(xbsdb._s("%s %s" % lib) for lib in scan.libs),
    ]
    return xbsdb.render(
        rel, scan, p, xbe_sha256, intro=intro, meta=meta, extra=extra, tool="the XDK library"
    )
