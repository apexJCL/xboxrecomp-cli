"""mod.toml, schema 1 (drop-in mods D2), and the files a package may hold
(D10). Every check here reads only the package and a few facts of the
game and the toolkit (Context), so `mods check`, `mods add` and the build
set's static pass share it.

A refusal is a list of lines, each naming the key or the file, so a
developer sees every problem of a package at once.
"""

import os
import re
import tomllib
from collections import namedtuple

from .. import manifest as game_manifest
from .. import names as names_mod
from .. import symbols

SCHEMA = 1
FILE = "mod.toml"
BUILTIN = "built-in"
THIRD = "third-party"
KINDS = ("source",)
# Later kinds keep the manifest's shape; this CLI builds none of them.
RESERVED_KINDS = ("wasm", "native")
DEFAULTS = ("off", "on")
GOLDEN_ROLES = ("inert", "stock-at-1x", "reference")
ENABLE_KINDS = ("bool", "enum", "aspect")
ENV_TIERS = ("CONFIG", "TRACE", "DEBUG")
DEFAULT_ORDER = 100
# mod.order's range: the table's order is a C int, and a third-party
# package comes after every built-in (D4: built-ins below 100).
MAX_ORDER = 1000000
# The mod API version that holds a third-party package off unless the
# config turns it on (xbox_mod_register_origins, D11).
ORIGINS_API = 14

ID_RE = symbols.IDENT
DEFINE_RE = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*(=[A-Za-z0-9_.+-]*)?\Z")
SHA_RE = re.compile(r"\A[0-9a-f]{64}\Z")
# An SPDX id, a LicenseRef-..., or an expression of them with AND, OR and
# WITH (parentheses allowed).
_LICENSE_TOKEN = re.compile(r"\A(LicenseRef-[A-Za-z0-9.-]+|[A-Za-z0-9][A-Za-z0-9.+-]*)\Z")

# Files, by place (D2). Anything else is refused: a package runs no code at
# build time, so nothing the build could run may be in it.
MAX_FILE = 1 << 20
MAX_FILES = 2000
_DOCS = (".md", ".txt")
_IMAGES = (".png", ".jpg", ".jpeg")
_REFUSED_NAMES = ("cmakelists.txt",)
_REFUSED_EXT = {
    ".cmake": "a CMake file",
    ".sh": "a shell script",
    ".ps1": "a PowerShell script",
    ".bat": "a batch script",
    ".cmd": "a batch script",
    ".command": "a shell script",
    ".py": "a Python file outside tests/",
}
# Game files by name: the disc's own types. A package carries no game data.
GAME_EXT = (".xbe", ".xpr", ".xwb", ".xsb", ".xmv", ".wmv", ".iso", ".xiso")
_GIT_TEXT = (".gitignore", ".gitattributes")

Package = namedtuple(
    "Package",
    "id origin path doc sha256",
)


class PackageError(Exception):
    """A package that cannot be read at all (no mod.toml, bad TOML)."""


# ── reading ──────────────────────────────────────────────────────────────


def read(path):
    """The parsed mod.toml of the package folder at path; PackageError
    when there is none or it is not TOML."""
    f = os.path.join(path, FILE)
    try:
        with open(f, "rb") as fh:
            return tomllib.load(fh)
    except FileNotFoundError as e:
        raise PackageError("%s: no %s" % (path, FILE)) from e
    except OSError as e:
        raise PackageError("%s: %s" % (f, e.strerror or e)) from e
    except tomllib.TOMLDecodeError as e:
        raise PackageError("%s: %s" % (f, e)) from e


def toolkit_api(tk):
    """XBOX_MOD_API_VERSION of the toolkit at tk, or None when it has no
    mod API (or tk is None)."""
    if not tk:
        return None
    try:
        with open(os.path.join(tk, "src", "enhance", "mod.h"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    m = re.search(r"^#define\s+XBOX_MOD_API_VERSION\s+(\d+)u?\b", text, re.M)
    return int(m.group(1)) if m else None


# ── the manifest ─────────────────────────────────────────────────────────

# (table, key): (type, required). Types: str, int, bool, strs (list of
# str), table, any. Required: True, False, or "third" (third-party only).
_SPEC = {
    "mod": {
        "id": ("str", True),
        "kind": ("str", True),
        "name": ("str", True),
        "version": ("str", True),
        "authors": ("strs", True),
        "license": ("str", True),
        "description": ("str", True),
        "homepage": ("str", "third"),
        "default": ("str", False),
        "enable": ("table", False),
        "order": ("int", False),
        "golden": ("str", False),
    },
    "game": {"id": ("str", True), "releases": ("strs", False), "fingerprints": ("strs", False)},
    "requires": {"mod_api": ("int", True), "toolkit": ("str", False), "cli": ("str", False)},
    "names": {"uses": ("strs", False), "optional": ("strs", False)},
    "hooks": {
        "functions": ("strs", False),
        "skip": ("strs", False),
        "seeds": ("strs", False),
        "st0": ("strs", False),
        "no_st0": ("strs", False),
        "signatures": ("table", False),
    },
    "build": {
        "sources": ("strs", True),
        "include_dirs": ("strs", False),
        "defines": ("strs", False),
        "entry": ("str", False),
    },
}
_ROW_SPEC = {
    "name": {"name": "str", "kind": "str", "addr": "int", "value": "num", "note": "str"},
    "env": {"id": "str", "tier": "str", "name": "str", "alias": "str", "help": "str"},
    "config": {"key": "str", "value": "any", "note": "str"},
}
_TOP = {"schema"} | set(_SPEC) | set(_ROW_SPEC) | {"deps"}


def _type_ok(kind, v):
    if kind == "str":
        return isinstance(v, str)
    if kind == "int":
        return isinstance(v, int) and not isinstance(v, bool)
    if kind == "num":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if kind == "strs":
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    if kind == "table":
        return isinstance(v, dict)
    return True


def norm(doc, origin):
    """The manifest with every optional key filled in, as the rest of the
    CLI reads it. Call after problems() found none."""
    mod, game = dict(doc.get("mod", {})), dict(doc.get("game", {}))
    mod.setdefault("default", "off")
    mod.setdefault("order", DEFAULT_ORDER)
    mod.setdefault("golden", "inert")
    mod.setdefault("homepage", "")
    mod.setdefault("enable", None)
    game.setdefault("releases", [])
    game.setdefault("fingerprints", [])
    req = dict(doc.get("requires", {}))
    req.setdefault("toolkit", "")
    req.setdefault("cli", "")
    nm = dict(doc.get("names", {}))
    nm.setdefault("uses", [])
    nm.setdefault("optional", [])
    hk = dict(doc.get("hooks", {}))
    for k in ("functions", "skip", "seeds", "st0", "no_st0"):
        hk.setdefault(k, [])
    hk.setdefault("signatures", {})
    b = dict(doc.get("build", {}))
    b.setdefault("include_dirs", [])
    b.setdefault("defines", [])
    b.setdefault("entry", "%s_mod" % mod.get("id", ""))
    return {
        "schema": doc.get("schema"),
        "mod": mod,
        "game": game,
        "requires": req,
        "names": nm,
        "name": list(doc.get("name", [])),
        "hooks": hk,
        "build": b,
        "env": list(doc.get("env", [])),
        "config": list(doc.get("config", [])),
        "origin": origin,
    }


def license_ok(text):
    toks = [t for t in re.split(r"[()\s]+", text) if t]
    if not toks:
        return False
    want_id = True
    for t in toks:
        if want_id:
            if not _LICENSE_TOKEN.match(t) or t in ("AND", "OR", "WITH"):
                return False
        elif t not in ("AND", "OR", "WITH"):
            return False
        want_id = not want_id
    return not want_id


def url_ok(url):
    """A homepage: https, or http on the loopback (a local test page)."""
    return bool(re.fullmatch(r"https://[^\s/]+(/\S*)?", url))


def _inside(rel):
    """Whether a relative path stays inside its package: no absolute
    path, no drive, no '..' part."""
    if not rel or os.path.isabs(rel) or re.match(r"^[A-Za-z]:", rel) or rel.startswith(("/", "\\")):
        return False
    parts = re.split(r"[\\/]+", rel)
    return ".." not in parts


def _hook_entry_problem(e, sigs):
    if game_manifest.HOOK_VA.match(e):
        return None
    m = game_manifest.HOOK_SIG.match(e)
    if m:
        return None if m.group(1) in sigs else "%r has no [hooks.signatures.%s]" % (e, m.group(1))
    if game_manifest.HOOK_NAME.match(e):
        return None
    return "%r is neither a VA (0x...), sig:<name> nor name:<name>" % e


def _seed_problem(e):
    if game_manifest.HOOK_VA.match(e) or game_manifest.HOOK_NAME.match(e):
        return None
    return "%r is neither a VA (0x...) nor name:<name>" % e


def problems(doc, origin, ctx=None):
    """Every problem of one manifest (D2, D10), as lines. ctx: the facts
    of the game and the toolkit it is checked against (Context), or None
    to check the manifest alone."""
    ctx = ctx or Context()
    out = []
    third = origin == THIRD
    if not isinstance(doc, dict):
        return ["not a table"]
    schema = doc.get("schema")
    if not (isinstance(schema, int) and not isinstance(schema, bool)):
        return ["schema: required, the integer %d" % SCHEMA]
    if schema > SCHEMA:
        return ["schema %d needs a newer CLI (this one reads schema %d)" % (schema, SCHEMA)]
    if schema != SCHEMA:
        return ["schema %d: this CLI reads schema %d" % (schema, SCHEMA)]
    for k in sorted(set(doc) - _TOP):
        out.append("%s: unknown key" % k)
    for table, keys in _SPEC.items():
        t = doc.get(table, {})
        if not isinstance(t, dict):
            out.append("[%s]: must be a table" % table)
            continue
        for k in sorted(set(t) - set(keys)):
            out.append("%s.%s: unknown key" % (table, k))
        for k, (kind, req) in keys.items():
            if k not in t:
                if req is True or (req == "third" and third):
                    out.append("%s.%s: required" % (table, k))
                continue
            if not _type_ok(kind, t[k]):
                out.append("%s.%s: must be %s" % (table, k, _KIND_WORDS[kind]))
    for table, keys in _ROW_SPEC.items():
        rows = doc.get(table, [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            out.append("[[%s]]: must be an array of tables" % table)
            continue
        for i, r in enumerate(rows):
            for k in sorted(set(r) - set(keys)):
                out.append("[[%s]] #%d: %s: unknown key" % (table, i + 1, k))
            for k, kind in keys.items():
                if k in r and not _type_ok(kind, r[k]):
                    out.append("[[%s]] #%d: %s must be %s" % (table, i + 1, k, _KIND_WORDS[kind]))
    deps = doc.get("deps", {})
    if deps:
        out.append("[deps]: library packages are not supported yet; leave it empty")
    if out:
        return out
    m = norm(doc, origin)
    mod = m["mod"]
    mid = mod["id"]
    # [mod]
    if not ID_RE.match(mid):
        out.append("mod.id: %r is not a C identifier" % mid)
    if ctx.folder is not None and mid != ctx.folder:
        out.append("mod.id: %r differs from its folder's name %r" % (mid, ctx.folder))
    if mod["kind"] in RESERVED_KINDS:
        out.append(
            'mod.kind: %r packages are not built by this CLI, which builds "source" '
            "packages only" % mod["kind"]
        )
    elif mod["kind"] not in KINDS:
        out.append('mod.kind: %r: this CLI builds "source" packages only' % mod["kind"])
    for k in ("name", "version", "description"):
        if not mod[k].strip():
            out.append("mod.%s: empty" % k)
    if not mod["authors"] or not all(a.strip() for a in mod["authors"]):
        out.append("mod.authors: at least one, none empty")
    if not license_ok(mod["license"]):
        out.append("mod.license: %r is not an SPDX id or a LicenseRef-..." % mod["license"])
    if not 0 <= mod["order"] <= MAX_ORDER:
        out.append("mod.order: %d is outside 0..%d" % (mod["order"], MAX_ORDER))
    elif third and mod["order"] < DEFAULT_ORDER:
        out.append(
            "mod.order: %d; a third-party package comes after the built-ins (%d or more)"
            % (mod["order"], DEFAULT_ORDER)
        )
    elif not third and "order" in doc.get("mod", {}) and mod["order"] >= DEFAULT_ORDER:
        # Written out, a built-in's order stays below the third-party
        # packages' floor (D4: 10..70 today); left out, it is the default.
        out.append(
            "mod.order: %d; a built-in comes before the third-party packages (under %d)"
            % (mod["order"], DEFAULT_ORDER)
        )
    if mod["homepage"] and not url_ok(mod["homepage"]):
        out.append("mod.homepage: %r is not an https:// URL" % mod["homepage"])
    if mod["default"] not in DEFAULTS:
        out.append('mod.default: %r is not "off" or "on"' % mod["default"])
    if mod["golden"] not in GOLDEN_ROLES:
        out.append("mod.golden: %r is none of %s" % (mod["golden"], ", ".join(GOLDEN_ROLES)))
    if third:
        if mod["default"] != "off":
            out.append('mod.default: a third-party package must be "off" (it is held off anyway)')
        if mod["golden"] != "inert":
            out.append('mod.golden: a third-party package is "inert"')
        if mod["enable"] is not None:
            out.append(
                "mod.enable: a third-party package's switch is mods.%s; leave enable out" % mid
            )
        if mid in ctx.builtin_ids:
            out.append(
                "mod.id: %r is a built-in mod of this game; a third-party package needs "
                "another id" % mid
            )
    if mod["enable"] is not None:
        out += _enable_problems(mod["enable"], mid)
    # [game]
    g = m["game"]
    if ctx.game is not None and g["id"] != ctx.game:
        out.append("game.id: %r, not this game (%s)" % (g["id"], ctx.game))
    for s in g["fingerprints"]:
        if not SHA_RE.match(s):
            out.append("game.fingerprints: %r is not a lowercase sha256" % s)
    # [requires]
    api = m["requires"]["mod_api"]
    if api < 1:
        out.append("requires.mod_api: %d is not a version" % api)
    if ctx.api is not None:
        if api > ctx.api:
            out.append(
                "requires.mod_api: needs mod API %d, and this game's toolkit has %d"
                % (api, ctx.api)
            )
        if third and ctx.api < ORIGINS_API:
            out.append(
                "a third-party package needs a toolkit at mod API %d or newer (third-party "
                "mods off by default); this game's toolkit has %d" % (ORIGINS_API, ctx.api)
            )
    # [names] and [[name]]
    for k in ("uses", "optional"):
        for n in m["names"][k]:
            if not ID_RE.match(n):
                out.append("names.%s: %r is not a C identifier" % (k, n))
    out += _name_rows_problems(m["name"])
    # [hooks]
    hk = m["hooks"]
    sigs = hk["signatures"]
    seen = set()
    for e in hk["functions"]:
        p = _hook_entry_problem(e, sigs)
        if p:
            out.append("hooks.functions: " + p)
        if e in seen:
            out.append("hooks.functions: %r is listed twice" % e)
        seen.add(e)
    for k in ("skip", "st0", "no_st0"):
        for e in hk[k]:
            if e not in hk["functions"]:
                out.append("hooks.%s: %r is not in hooks.functions" % (k, e))
    for e in sorted(set(hk["st0"]) & set(hk["no_st0"])):
        out.append("hooks: %r is in both st0 and no_st0" % e)
    for e in hk["seeds"]:
        p = _seed_problem(e)
        if p:
            out.append("hooks.seeds: " + p)
    for name, row in sigs.items():
        where = "hooks.signatures.%s" % name
        if not isinstance(row, dict):
            out.append("%s: must be a table" % where)
            continue
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            out.append("%s: a name of letters, digits, '_' and '-'" % where)
        for k in sorted(set(row) - set(game_manifest.SIG_KEYS)):
            out.append("%s.%s: unknown key" % (where, k))
        for k in game_manifest.SIG_KEYS:
            if not isinstance(row.get(k), str) or not row.get(k):
                out.append("%s.%s: required" % (where, k))
        if isinstance(row.get("pattern"), str) and row.get("pattern"):
            from .. import hooks

            try:
                hooks.pattern_regex(row["pattern"])
            except ValueError as e:
                out.append("%s.pattern: %s" % (where, e))
    if ("name:" in " ".join(hk["functions"] + hk["seeds"])) and ctx.has_names is False:
        out.append("hooks: name: entries need a game with [pipeline] names")
    # [build]
    b = m["build"]
    if not b["sources"]:
        out.append("build.sources: at least one")
    for s in b["sources"]:
        if not _inside(s):
            out.append("build.sources: %r leaves the package" % s)
        elif not s.endswith(".c") or not s.replace("\\", "/").startswith("src/"):
            out.append("build.sources: %r is not a .c file under src/" % s)
        elif ctx.path and not os.path.isfile(os.path.join(ctx.path, *s.split("/"))):
            out.append("build.sources: %r is not there" % s)
    for s in b["include_dirs"]:
        if not _inside(s):
            out.append("build.include_dirs: %r leaves the package" % s)
        elif ctx.path and not os.path.isdir(os.path.join(ctx.path, *s.split("/"))):
            out.append("build.include_dirs: %r is not a folder of the package" % s)
    for d in b["defines"]:
        if not DEFINE_RE.match(d):
            out.append(
                "build.defines: %r is not NAME or NAME=VALUE (a C identifier, a value with "
                "no space, quote or backslash)" % d
            )
    if not ID_RE.match(b["entry"]):
        out.append("build.entry: %r is not a C identifier" % b["entry"])
    elif third and not b["entry"].startswith(mid + "_"):
        out.append(
            "build.entry: %r must start with %s_ (the package's own symbols)" % (b["entry"], mid)
        )
    # [[env]]
    if m["env"] and not third:
        out.append(
            "[[env]]: a built-in keeps its env rows in the game's own table (recomp_env_game.h)"
        )
    out += _env_problems(m["env"], mid)
    # [[config]]
    for i, r in enumerate(m["config"]):
        if not isinstance(r.get("key"), str) or not r.get("key"):
            out.append("[[config]] #%d: key required" % (i + 1))
        if "value" not in r:
            out.append("[[config]] #%d: value required" % (i + 1))
    return out


_KIND_WORDS = {
    "str": "a string",
    "int": "an integer",
    "num": "a number",
    "strs": "a list of strings",
    "table": "a table",
    "any": "a value",
}


def _enable_problems(e, mid):
    out = []
    if not isinstance(e, dict):
        return ["mod.enable: must be a table { key, kind }"]
    allowed = {"key", "kind", "on", "off"}
    for k in sorted(set(e) - allowed):
        out.append("mod.enable.%s: unknown key" % k)
    key, kind = e.get("key"), e.get("kind")
    if not isinstance(key, str) or not key:
        out.append("mod.enable.key: required, the enable setting's key")
    elif not key.startswith(mid + "."):
        out.append("mod.enable.key: %r must start with %s. (the mod's own settings)" % (key, mid))
    if kind not in ENABLE_KINDS:
        out.append("mod.enable.kind: %r is none of %s" % (kind, ", ".join(ENABLE_KINDS)))
    if kind == "enum":
        for k in ("on", "off"):
            if not isinstance(e.get(k), str) or not e.get(k):
                out.append("mod.enable.%s: an enum's %s choice, required" % (k, k))
    elif kind in ("bool", "aspect"):
        for k in ("on", "off"):
            if k in e:
                out.append("mod.enable.%s: only an enum has choices" % k)
    return out


def _name_rows_problems(rows):
    out, seen = [], set()
    for i, r in enumerate(rows):
        where = "[[name]] #%d" % (i + 1)
        n = r.get("name")
        if not isinstance(n, str) or not ID_RE.match(n):
            out.append("%s: name %r is not a C identifier" % (where, n))
            continue
        where = "%s (%s)" % (where, n)
        why = symbols.reserved(n)
        if why:
            out.append("%s: %s is reserved: %s" % (where, n, why))
        if n in seen:
            out.append("%s: listed twice" % where)
        seen.add(n)
        kind = r.get("kind")
        if kind not in names_mod.KINDS:
            out.append("%s: kind %r is none of %s" % (where, kind, ", ".join(names_mod.KINDS)))
        elif kind == "value":
            if "value" not in r:
                out.append("%s: a value needs value = an integer or a finite float" % where)
            if "addr" in r:
                out.append("%s: a value has no addr" % where)
        elif not (isinstance(r.get("addr"), int) and 0 <= r.get("addr", -1) < 1 << 32):
            out.append("%s: addr %r is not a 32-bit VA" % (where, r.get("addr")))
    return out


def env_prefixes(mid):
    """(the env row id's prefix, the CONFIG name's prefix) a package's rows
    must carry: <ID> and RECOMP_<ID>, <ID> its id in upper case."""
    up = mid.upper()
    return up, "RECOMP_" + up


def _env_problems(rows, mid):
    out, seen = [], set()
    up, name_pre = env_prefixes(mid)
    for i, r in enumerate(rows):
        where = "[[env]] #%d" % (i + 1)
        for k in ("id", "tier", "name", "help"):
            if not isinstance(r.get(k), str) or not r.get(k):
                out.append("%s: %s required" % (where, k))
        rid, tier, name = r.get("id", ""), r.get("tier", ""), r.get("name", "")
        if not isinstance(rid, str) or not isinstance(name, str):
            continue
        if rid and not re.fullmatch(r"[A-Z_][A-Z0-9_]*", rid):
            out.append("%s: id %r is not an upper-case C identifier" % (where, rid))
        elif rid and not (rid == up or rid.startswith(up + "_")):
            out.append("%s: id %r must be %s or start with %s_" % (where, rid, up, up))
        if rid in seen:
            out.append("%s: id %r is listed twice" % (where, rid))
        seen.add(rid)
        if tier and tier not in ENV_TIERS:
            out.append("%s: tier %r is none of %s" % (where, tier, ", ".join(ENV_TIERS)))
        if tier == "CONFIG":
            if name and not (name == name_pre or name.startswith(name_pre + "_")):
                out.append(
                    "%s: name %r must be %s or start with %s_" % (where, name, name_pre, name_pre)
                )
        elif tier in ("TRACE", "DEBUG"):
            # A RECOMP_TRACE or RECOMP_DEBUG token: the id in lower case.
            lo = mid.lower()
            if name and not re.fullmatch(r"[a-z0-9_]+", name):
                out.append("%s: name %r is not a token of a-z, 0-9 and _" % (where, name))
            elif name and not (name == lo or name.startswith(lo + "_")):
                out.append("%s: name %r must be %s or start with %s_" % (where, name, lo, lo))
        for k in ("name", "alias", "help"):
            v = r.get(k)
            if isinstance(v, str) and ('"' in v or "\\" in v or "\n" in v):
                out.append("%s: %s holds a quote, a backslash or a newline" % (where, k))
            elif isinstance(v, str) and "??" in v:
                # A C string: "??" may start a trigraph.
                out.append("%s: %s holds '??'" % (where, k))
            elif isinstance(v, str) and any(ord(c) < 0x20 or ord(c) == 0x7F for c in v):
                out.append("%s: %s holds a control character" % (where, k))
        alias = r.get("alias")
        if (
            isinstance(alias, str)
            and alias
            and not (alias == name_pre or alias.startswith(name_pre + "_"))
        ):
            out.append("%s: alias %r must start with %s" % (where, alias, name_pre))
    return out


class Context:
    """What a package is checked against: the game's slug, its built-in
    ids, whether it has [pipeline] names, the toolkit's mod API, and the
    package's own folder (its name and files). None: not checked."""

    def __init__(self, game=None, builtin_ids=(), api=None, has_names=None, path=None, folder=None):
        self.game = game
        self.builtin_ids = frozenset(builtin_ids)
        self.api = api
        self.has_names = has_names
        self.path = path
        self.folder = folder


# ── the files ────────────────────────────────────────────────────────────


def _place_ok(rel):
    """None when rel (with /) may sit in a package, else why not."""
    parts = rel.split("/")
    name = parts[-1]
    low = name.lower()
    ext = os.path.splitext(low)[1]
    top = parts[0] if len(parts) > 1 else ""
    if low in _REFUSED_NAMES:
        return "a CMake file"
    if ext in _REFUSED_EXT and not (ext == ".py" and top == "tests"):
        return _REFUSED_EXT[ext]
    if ext in GAME_EXT:
        return "named like the game's data (%s)" % ext
    if len(parts) == 1:
        # A package kept in git carries these; the build never reads them,
        # and the toolkit's staging skips dot entries.
        if name == FILE or ext in _DOCS or low.startswith("license") or name in _GIT_TEXT:
            return None
        return "not a file a package holds at its top (mod.toml, README.md, LICENSE)"
    if ext in _DOCS or low.startswith("license"):
        return None
    if top == "src":
        return None if ext in (".c", ".h") else "only .c and .h files go under src/"
    if top in ("releases", "examples"):
        return None if ext == ".toml" or ext in _DOCS else "only .toml and .md under %s/" % top
    if top == "tests":
        if ext in (".py", ".toml", ".json"):
            return None
        return "only .py, .toml and .json under tests/"
    if top == "docs":
        if ext in _IMAGES:
            return None
        return "only .md, .png and .jpg under docs/"
    return "%s/ is not a folder a package has (src, releases, examples, tests, docs)" % top


def _game_data(path):
    """Why the file at path looks like game data, or None: an XBE header,
    an XISO's or an ISO 9660 volume's signature."""
    try:
        with open(path, "rb") as f:
            head = f.read(4)
            if head == b"XBEH":
                return "an XBE header"
            f.seek(0x8001)
            if f.read(5) == b"CD001":
                return "an ISO 9660 signature"
            f.seek(0x10000)
            if f.read(20) == b"MICROSOFT*XBOX*MEDIA":
                return "an Xbox disc image signature"
    except OSError:
        return None
    return None


def tree_problems(root):
    """Every problem with the files of the package folder at root (D2,
    D10): a link, a path that leaves it, a file over 1 MiB, more than
    2,000 files, a type or place outside the format, likely game data.
    `.git/` is skipped (never part of a package)."""
    out, n = [], 0
    root = os.path.abspath(root)
    for d, dirs, files in os.walk(root, followlinks=False):
        rel_d = os.path.relpath(d, root).replace(os.sep, "/")
        rel_d = "" if rel_d == "." else rel_d + "/"
        keep = []
        for x in sorted(dirs):
            if rel_d == "" and x == ".git":
                continue
            if os.path.islink(os.path.join(d, x)):
                out.append("%s%s: a link; a package holds no links" % (rel_d, x))
                continue
            keep.append(x)
        dirs[:] = keep
        for f in sorted(files):
            rel = rel_d + f
            p = os.path.join(d, f)
            n += 1
            if os.path.islink(p):
                out.append("%s: a link; a package holds no links" % rel)
                continue
            why = _place_ok(rel)
            if why:
                out.append("%s: %s" % (rel, why))
            try:
                size = os.path.getsize(p)
            except OSError:
                size = 0
            if size > MAX_FILE:
                out.append("%s: %d bytes, over the 1 MiB a package file may have" % (rel, size))
            gd = _game_data(p)
            if gd:
                out.append("%s: %s: a package carries no game data" % (rel, gd))
    if n > MAX_FILES:
        out.append("%d files, over the %d a package may have" % (n, MAX_FILES))
    if not os.path.isfile(os.path.join(root, "README.md")):
        out.append("README.md: required (what the mod does, its settings, its licence)")
    return out


def content_sha256(root):
    """The package's content digest: every file's path and bytes, sorted,
    .git left out. Whatever the filesystem's mtimes or order."""
    import hashlib

    rows = []
    root = os.path.abspath(root)
    for d, dirs, files in os.walk(root, followlinks=False):
        rel_d = os.path.relpath(d, root).replace(os.sep, "/")
        rel_d = "" if rel_d == "." else rel_d + "/"
        dirs[:] = sorted(x for x in dirs if not (rel_d == "" and x == ".git"))
        for f in files:
            p = os.path.join(d, f)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                for b in iter(lambda fh=fh: fh.read(1 << 20), b""):
                    h.update(b)
            rows.append("%s\0%s\n" % (rel_d + f, h.hexdigest()))
    h = hashlib.sha256()
    for r in sorted(rows):
        h.update(r.encode("utf-8"))
    return h.hexdigest()


def load(path, origin, ctx=None, files=True):
    """(Package or None, problems) for the package folder at path: the
    manifest's problems and, with files, the folder's."""
    ctx = ctx or Context()
    if ctx.path is None:
        ctx.path = path
    if ctx.folder is None:
        ctx.folder = os.path.basename(os.path.normpath(path))
    try:
        doc = read(path)
    except PackageError as e:
        return None, [str(e)]
    probs = problems(doc, origin, ctx)
    if files:
        probs += tree_problems(path)
    if probs:
        return None, probs
    m = norm(doc, origin)
    return Package(m["mod"]["id"], origin, os.path.abspath(path), m, content_sha256(path)), []
