"""XDK library names from XbSymbolDatabase (docs/xbsdb.md).

XbSymbolDatabase (Cxbx-Reloaded's, MIT) holds byte signatures of the XDK
library functions an HLE emulator patches: D3D8, DSOUND, XAPI, part of
XGRAPHICS, XACTENG, XNET, XONLINE. `xbsdb` scans the game's XBE with it and
writes the names it finds as a symbol map of their own ([pipeline]
imported_symbols), VA-keyed and below every hand name: an address or name the
game's symbol map or port names hold is left out and reported, never
overwritten. The committed file is what builds read; XbSymbolDatabase itself
is fetched at the pinned commit and built (by its own CMake, under the small
harness in xbsdb_harness/) only on a maintainer's machine, when `xbsdb` runs.

The names are `<lib>_<snake case>`: CreateThread in XAPILIB is
xapi_create_thread, CDirectSound_CreateSoundBuffer is
dsound_create_sound_buffer. The class letter of a C++ class (CDevice,
IDirectSound) and the words that repeat the library (D3D, DirectSound, Xapi)
are dropped; a name two symbols would share gets a suffix, listed in the
file's header.
"""

import json
import os
import re
import shutil
import subprocess
from collections import namedtuple

from . import host, symbols
from .host import CliError

URL = "https://github.com/Cxbx-Reloaded/XbSymbolDatabase.git"
COMMIT = "20eced544726f5558c5a408458f38a086cc4e543"
SOURCE = "xbsymboldb %s" % COMMIT[:7]
HARNESS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "xbsdb_harness")
EXE = "xbr_xbsdb"
DEFAULT_PATH = "config/symbols.xbsdb.toml"

# The library's prefix, by the XBE library name XbSymbolDatabase reports.
PREFIXES = {
    "XAPILIB": "xapi",
    "D3D8": "d3d8",
    "D3D8LTCG": "d3d8",
    "D3DX8": "d3dx8",
    "DSOUND": "dsound",
    "XGRAPHC": "xgraphic",
    "XACTENG": "xacteng",
    "XNET": "xnet",
    "XNETS": "xnet",
    "XNETN": "xnet",
    "XONLINE": "xonline",
    "XONLINES": "xonline",
    "XONLINLS": "xonline",
    "JVS": "jvs",
}
# Leading words a symbol repeats of its library, dropped after the prefix
# (longest first): D3DDevice_Swap is d3d8_device_swap, not d3d8_d3d_device_swap.
LIB_WORDS = {
    "xapi": ("xapi",),
    "d3d8": ("d3d8", "d3d"),
    "d3dx8": ("d3dx8", "d3dx"),
    "dsound": ("direct_sound", "d_sound", "dsound"),
    "xgraphic": ("xgraphic", "xg"),
    "xacteng": ("xact",),
    "xnet": ("xnet",),
    "xonline": ("xonline",),
}

Scan = namedtuple("Scan", "db libs hits")
Hit = namedtuple("Hit", "lib build type callconv name va params")


# ── the harness's output ────────────────────────────────────────────────


def parse(text):
    """The harness's rows (xbsdb_harness/harness.c) as a Scan."""
    db, libs, hits = None, [], []
    for n, line in enumerate(text.splitlines(), 1):
        if not line:
            continue
        p = line.split("\t")
        try:
            if p[0] == "db":
                db = p[1]
            elif p[0] == "lib":
                libs.append((p[1], int(p[2]), int(p[3])))
            elif p[0] == "sym":
                hits.append(
                    Hit(
                        p[1], int(p[2]), p[3], p[4], p[5], int(p[6], 16), p[7] if len(p) > 7 else ""
                    )
                )
            else:
                raise ValueError(p[0])
        except (IndexError, ValueError) as e:
            raise CliError("xbsdb harness output, line %d: %r (%s)" % (n, line, e)) from e
    if db is None:
        raise CliError("xbsdb harness output has no db line")
    return Scan(db, libs, hits)


# ── names ───────────────────────────────────────────────────────────────

# One word of a CamelCase part: an acronym before a capitalised word (D3D in
# D3DDevice), a word with its capital, or a run of capitals or digits.
_WORD = re.compile(r"[A-Z0-9]+(?=[A-Z][a-z])|[A-Z]?[a-z][a-z0-9]*|[A-Z0-9]+")


def _words(part):
    words = _WORD.findall(part)
    # An X-prefixed API keeps its X on the word (XGetDevices, XInputOpen:
    # xget_devices, xinput_open), as the hand names spell them.
    while len(words) > 1 and words[0] == "X":
        words[1:2] = ["X" + words[1]]
        words.pop(0)
    return words


def snake(name):
    """(snake case of name, class rank): rank 0 for a C++ class's member
    (CDevice_KickOff), 2 for an interface's (IDirectSound_...), else 1.
    The class letter is dropped, as is a leading g (a global's)."""
    out, rank = [], 1
    parts = [p for p in name.split("_") if p]
    for i, part in enumerate(parts):
        words = _words(part)
        if len(words) > 1 and words[0] in ("C", "I") and words[1][:1].isupper():
            if i == 0:
                rank = 0 if words[0] == "C" else 2
            words = words[1:]
        if i == 0 and words == ["g"] and len(parts) > 1:
            continue
        out += [w.lower() for w in words]
    if out and out[0] == "g" and len(out) > 1:
        out = out[1:]
    return "_".join(out), rank


def name_for(lib, symbol):
    """(name, class rank) for one XbSymbolDatabase symbol."""
    prefix = PREFIXES.get(lib.upper(), re.sub(r"[^a-z0-9]", "", lib.lower()) or "xdk")
    s, rank = snake(symbol)
    rest = s
    for w in LIB_WORDS.get(prefix, ()):
        if rest.startswith(w + "_"):
            rest = rest[len(w) + 1 :]
            break
    # A leading g left once the library's word is gone (D3D_g_pDevice).
    if rest.startswith("g_") and len(rest) > 2:
        rest = rest[2:]
    return "%s_%s" % (prefix, rest or s or "unnamed"), rank


# ── the plan: what the file names, and what it leaves to the hand names ─

Plan = namedtuple("Plan", "rows hand renamed aliases skipped")


def _note(h):
    args = ", ".join(p.rsplit(" ", 1)[-1] for p in h.params.split(", ") if p)
    if h.type == "fun":
        return "%s: XDK %s, %s(%s)" % (h.name, h.lib, h.callconv, args)
    return "%s: XDK %s" % (h.name, h.lib)


def plan(scan, hand, functions=None, image=None, source=SOURCE, note=None, imported=()):
    """The file's [[symbol]] rows from a Scan.

    hand: the game's checked map entries (symbol map and port names), which
    win: an address they hold is left out (Plan.hand: (va, symbol, hand
    name)), and a name they hold is never taken. functions: {va: name} from
    functions.json, or None; with it, a function that is no function start
    is left out (Plan.skipped) and a name another function has is not taken.
    Plan.renamed: (va, symbol, wanted, given) for names made unique;
    Plan.aliases: (va, kept symbol, other symbol) for two symbols at one VA.
    image: (base, end) of the XBE's image, or None; a symbol outside it (an
    offset such as _tls_array's, not an address) is left out. source and
    note(hit) fill each row's source and note (xdklib's rows have theirs).
    imported: the names the imported files hold (an earlier run put them in
    functions.json); a function keeps the right to its own name, and an
    imported name elsewhere does not block one.
    """
    hand_addr = {}
    for e in hand:
        if e.get("addr") is not None and e.get("kind") != "field":
            hand_addr.setdefault(e["addr"], e["name"])
    taken = {e["name"] for e in hand}
    held = {}  # name -> the VA functions.json gives it
    if functions:
        imported = set(imported)
        for va, n in functions.items():
            if n and not symbols.GENERATED.match(n) and n not in imported:
                held.setdefault(n, va)

    by_va, aliases, skipped, hand_hits = {}, [], [], []
    for h in sorted({(h.va, h.name, h.lib): h for h in scan.hits}.values(), key=_order):
        if h.type not in ("fun", "var"):
            continue
        if image and not image[0] <= h.va < image[1]:
            skipped.append((h.va, h.name, "outside the XBE image"))
            continue
        if h.va in hand_addr:
            hand_hits.append((h.va, h.name, hand_addr[h.va]))
            continue
        if h.type == "fun" and functions is not None and h.va not in functions:
            skipped.append((h.va, h.name, "no function starts there"))
            continue
        if h.va in by_va:
            aliases.append((h.va, by_va[h.va].name, h.name))
            continue
        by_va[h.va] = h

    # Unique names: the C++ class member first, then a plain name, then the
    # interface wrapper (IDirectSound_X calls CDirectSound_X), by address.
    wanted = {va: name_for(h.lib, h.name) for va, h in by_va.items()}
    rows, renamed, used = [], [], set(taken)

    def clash(name, va):
        return name in used or held.get(name, va) != va or symbols.reserved(name)

    for va in sorted(by_va, key=lambda va: (wanted[va][1], va)):
        h, (want, _rank) = by_va[va], wanted[va]
        name = want
        if clash(name, va):
            base = want + "_iface" if wanted[va][1] == 2 else want
            name, n = base, 2
            while clash(name, va):
                name, n = "%s_%d" % (base, n), n + 1
            renamed.append((va, h.name, want, name))
        used.add(name)
        rows.append(
            {
                "addr": va,
                "name": name,
                "kind": "function" if h.type == "fun" else "global",
                "note": (note or _note)(h),
                "source": source,
            }
        )
    rows.sort(key=lambda r: r["addr"])
    return Plan(rows, sorted(hand_hits), sorted(renamed), sorted(aliases), sorted(skipped))


def _order(h):
    return (h.va, snake(h.name)[1], h.name)


# ── the file ────────────────────────────────────────────────────────────


def _s(v):
    return json.dumps(v, ensure_ascii=False)


def render(rel, scan, p, xbe_sha256, intro=None, meta=None, extra=(), tool="XbSymbolDatabase"):
    """The names file: a header with what the hand names keep and what was
    renamed, the [import] table, then one [[symbol]] per name. intro (the
    first comment lines), meta (the [import] lines) and extra (comment
    lines after the plan's lists) let xdklib write its own; tool names
    whose symbol the header lists beside a hand name."""
    out = intro or [
        "# %s: XDK library names XbSymbolDatabase finds in this game's XBE." % rel,
        "# Written by `%s xbsdb`; do not edit. A hand name (the symbol map, the port" % host.prog(),
        "# names) wins over every name here; put corrections there (docs/xbsdb.md).",
    ]
    if p.hand:
        out += ["#", "# Addresses a hand name holds (%s's name, then the hand name):" % tool]
        out += ["#   0x%08X %s: %s" % row for row in p.hand]
    if p.renamed:
        out += [
            "#",
            "# Names made unique (the symbol, the name it would have had, the name it has):",
        ]
        out += ["#   0x%08X %s: %s -> %s" % row for row in p.renamed]
    if p.aliases:
        out += ["#", "# Second symbols at one address (kept, left out):"]
        out += ["#   0x%08X %s, %s" % row for row in p.aliases]
    if p.skipped:
        out += ["#", "# Left out:"]
        out += ["#   0x%08X %s: %s" % row for row in p.skipped]
    out += list(extra)
    out += [""] + (
        meta
        or [
            "[import]",
            'tool = "XbSymbolDatabase"',
            "url = %s" % _s(URL),
            "commit = %s" % _s(COMMIT),
            "db_version = %s" % _s(scan.db),
            "xbe_sha256 = %s" % _s(xbe_sha256),
            "libraries = [%s]" % ", ".join(_s("%s %d.%d" % lib) for lib in scan.libs),
        ]
    )
    for r in p.rows:
        out += [
            "",
            "[[symbol]]",
            "addr = 0x%08X" % r["addr"],
            "name = %s" % _s(r["name"]),
            "kind = %s" % _s(r["kind"]),
            "note = %s" % _s(r["note"]),
            "source = %s" % _s(r["source"]),
        ]
    return "\n".join(out) + "\n"


def report(p, rel):
    lines = [
        "%s: %d names (%d functions, %d globals)"
        % (
            rel,
            len(p.rows),
            sum(r["kind"] == "function" for r in p.rows),
            sum(r["kind"] == "global" for r in p.rows),
        )
    ]
    if p.hand:
        lines.append("hand names win at %d address(es):" % len(p.hand))
        lines += ["  0x%08X %s: %s" % row for row in p.hand]
    if p.renamed:
        lines.append("%d name(s) made unique:" % len(p.renamed))
        lines += ["  0x%08X %s: %s -> %s" % row for row in p.renamed]
    if p.aliases:
        lines.append("%d second symbol(s) at one address left out" % len(p.aliases))
    if p.skipped:
        lines.append("%d left out:" % len(p.skipped))
        lines += ["  0x%08X %s: %s" % row for row in p.skipped]
    return "\n".join(lines)


# ── fetch and build (maintainers' machines only) ────────────────────────


def work_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "xboxrecomp", "xbsdb", COMMIT[:12])


def _git(args, cwd):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()


def fetch(src):
    """XbSymbolDatabase at COMMIT in src (a shallow fetch of that commit);
    refuses a checkout at any other commit."""
    if os.path.isdir(os.path.join(src, ".git")):
        try:
            if _git(["rev-parse", "HEAD"], src) == COMMIT:
                return
        except subprocess.CalledProcessError:
            pass
        raise CliError("%s is not XbSymbolDatabase at %s: remove it and run again" % (src, COMMIT))
    if not shutil.which("git"):
        raise CliError("xbsdb fetches XbSymbolDatabase with git, which is not on PATH")
    os.makedirs(src, exist_ok=True)
    host.say("fetching XbSymbolDatabase %s into %s" % (COMMIT[:12], src))
    try:
        _git(["init", "-q"], src)
        _git(["fetch", "-q", "--depth", "1", URL, COMMIT], src)
        _git(["checkout", "-q", "--detach", "FETCH_HEAD"], src)
        head = _git(["rev-parse", "HEAD"], src)
    except subprocess.CalledProcessError as e:
        raise CliError("fetching XbSymbolDatabase: %s" % (e.stderr or e).strip()) from e
    if head != COMMIT:
        raise CliError("XbSymbolDatabase fetched %s, not the pinned %s" % (head, COMMIT))


def build(work):
    """The harness, built against work/src by CMake; returns its path."""
    src, out = os.path.join(work, "src"), os.path.join(work, "build")
    fetch(src)
    exe = os.path.join(out, EXE + host.exe_suffix())
    cmake = shutil.which("cmake")
    if not cmake:
        raise CliError("xbsdb builds XbSymbolDatabase with CMake, which is not on PATH")
    env = host.build_env()
    host.run(
        [
            cmake,
            "-S",
            HARNESS_DIR,
            "-B",
            out,
            "-DXBSDB_SOURCE=%s" % src,
            "-DCMAKE_BUILD_TYPE=Release",
        ],
        env=env,
    )
    host.run([cmake, "--build", out, "--target", EXE], env=env)
    if not os.path.isfile(exe):
        raise CliError("the xbsdb harness build made no %s" % exe)
    return exe


def scan_xbe(exe, xbe):
    r = subprocess.run([exe, xbe], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise CliError("%s %s failed (%d): %s" % (EXE, xbe, r.returncode, r.stderr.strip()[-400:]))
    return r.stdout


# ── the command ─────────────────────────────────────────────────────────


def image_range(xbe):
    """(base, end) of the XBE's image, from its header."""
    with open(xbe, "rb") as f:
        head = f.read(0x110)
    if len(head) < 0x110 or head[:4] != b"XBEH":
        raise CliError("%s is not an XBE" % xbe)
    base = int.from_bytes(head[0x104:0x108], "little")
    return base, base + int.from_bytes(head[0x10C:0x110], "little")


def _functions(G):
    path = os.path.join(G.out, "disasm", "functions.json")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return {symbols._va(e): e.get("name") for e in data}


def imported_names(G):
    """The names the game's imported files hold (plan's imported). derive's
    file is not one: it yields to library names, never the reverse."""
    out = set()
    for path in G.imported_files:
        if path == G.derived_symbols:
            continue
        if os.path.isfile(path):
            out |= {e["name"] for e in symbols.load(path)}
    return out


def configure(p):
    p.add_argument(
        "--harness-output",
        metavar="FILE",
        help="the harness's rows from an earlier run (or a test): no fetch, no build",
    )
    p.add_argument("--harness", metavar="EXE", help="a harness already built (xbr_xbsdb)")
    p.add_argument("--work", metavar="DIR", help="where XbSymbolDatabase is fetched and built")
    p.add_argument(
        "--check",
        action="store_true",
        help="write nothing; fail when the committed file differs from a fresh scan",
    )


def run(a):
    from . import pipeline

    G = host.g()
    if not G.imported_symbols:
        raise CliError(
            "xbsdb writes [pipeline] imported_symbols, which game.toml does not set "
            '(imported_symbols = "%s"; docs/xbsdb.md)' % DEFAULT_PATH
        )
    if not os.path.isfile(G.xbe):
        raise CliError("xbsdb scans %s, which is not there: import the dump first" % G.rel(G.xbe))
    if a.harness_output:
        with open(a.harness_output, encoding="utf-8") as f:
            text = f.read()
    else:
        exe = a.harness or build(a.work or work_dir())
        text = scan_xbe(exe, G.xbe)
    scan = parse(text)
    functions = _functions(G)
    if functions is None:
        host.say(
            "WARNING: no %s yet: function starts are not checked (run analyze first)"
            % G.rel(os.path.join(G.out, "disasm", "functions.json"))
        )
    p = plan(
        scan,
        pipeline.symbol_entries(imported=False) or [],
        functions,
        image_range(G.xbe),
        imported=imported_names(G),
    )
    rel = G.rel(G.imported_symbols)
    text = render(rel, scan, p, host.sha256_path(G.xbe))
    host.say(report(p, rel))
    if a.check:
        try:
            with open(G.imported_symbols, encoding="utf-8") as f:
                have = f.read()
        except OSError:
            have = None
        if have != text:
            raise CliError("%s is not what xbsdb writes now: run '%s xbsdb'" % (rel, host.prog()))
        host.say("%s is current" % rel)
        return
    os.makedirs(os.path.dirname(G.imported_symbols), exist_ok=True)
    with open(G.imported_symbols, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    host.say("wrote %s" % rel)
