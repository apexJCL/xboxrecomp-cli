"""The build set and its merge into the game (drop-in mods D4).

apply(G) runs right after the manifest loads, for the commands that
generate or build. It finds every built-in package (<game>/mods/<id>/) and
the registry's in_build third-party packages, checks them against the game
and each other, and points the Game's fields at merged copies the pipeline
already reads, so hooks.py, names.py and pipeline.py change little:

- [mods] hook_functions, st0, no_st0 and signatures: the game's, then each
  package's in (order, id) order, entries deduplicated by spelling here
  and by the VA they resolve to in the hooks stage (hooks.resolve). When a
  package adds an entry, the slot json goes to <out>/hooks/ (G.hook_functions),
  so the game's tracked config/hook_functions.json stays its own input;
- names: <out>/mods/names.toml, the game's rows then the packages'
  [[name]] rows, and <out>/mods/releases/ with each package's
  releases/<rel>.toml rows added to the game's file (G.names, G.releases);
- seeds: <out>/mods/seeds.json added to G.seeds;
- the packages' sources, include dirs, defines and env rows, for the
  generated table (generate.py).

With no package at all nothing changes: the Game, its generation key and
gen/ are what they were.

The game wins over a third-party package: one that clashes with the game
or a built-in (a name, a hook the manual file owns, a second skipper, an
env row, a built-in's id) is left out with its reason and the build goes
on; between two third-party packages the later in (order, id) is left out,
naming both. Clashes among the game and its built-ins stop the build:
those are the game developer's to fix. The checks that need the
disassembly (hooks.resolve) run in the hooks stage, the second pass
(refuse_after_resolve), whose refusals are kept in <out>/mods/refused.json
so the next build's static pass leaves the package out again while it and
the analysis are unchanged.
"""

import copy
import hashlib
import json
import os
import re
import tomllib

from .. import hooks, host
from .. import manifest as game_manifest
from .. import names as names_mod
from ..host import CliError
from . import manifest as mm
from . import registry

OUT = "mods"
REFUSED = "refused.json"
# The toolkit's hook table (recomp_hook.c HOOK_MAX): each hooked slot takes
# a chain, so more slots than this cannot all be hooked at once.
HOOK_MAX = 64


class BuildSet:
    """What apply() found: the packages in the build, in (order, id)
    order, and those left out with why."""

    def __init__(self):
        self.packages = []  # mm.Package, (order, id) order
        self.skipped = []  # {"id", "origin", "reason"}
        self.builtin_ids = []
        self.mods_dir = None
        self.mods_dir_how = None
        self.registry = None
        self.owners = {}  # hook entry (as merged) -> package id, for package-only entries
        self.skippers = {}  # hook entry -> [package ids] that may skip it
        self.overrides = {}  # hook entry -> {package id: True (st0) | False (no_st0)}
        self.adds_hooks = False
        self.user = True
        self.dir = None  # <out>/mods
        self.excluded = set()
        self.state = None
        self.candidates = []  # (id, sha256) of every package that loaded
        self.claims = {}  # hook entry -> {third-party id: st0?} on entries they do not own

    @property
    def third(self):
        return [p for p in self.packages if p.origin == mm.THIRD]

    @property
    def builtins(self):
        return [p for p in self.packages if p.origin == mm.BUILTIN]

    def get(self, mid):
        for p in self.packages:
            if p.id == mid:
                return p
        return None

    def origin_of(self, p):
        """built-in, or the registry's origin (path, zip, git)."""
        if p.origin == mm.BUILTIN:
            return mm.BUILTIN
        row = self.registry.get(p.id) if self.registry else None
        return (row or {}).get("origin", "path")


def builtin_dir(G):
    return G.path("mods")


def out_dir(G):
    return os.path.join(G.out, OUT)


def context(G, path=None, builtin_ids=()):
    from .. import toolkit

    try:
        tk = toolkit.toolkit_dir()
    except Exception:  # noqa: BLE001 (no toolkit yet: the API is unknown)
        tk = None
    return mm.Context(
        game=G.slug,
        builtin_ids=builtin_ids,
        api=mm.toolkit_api(tk),
        has_names=bool(G.names),
        path=path,
    )


def builtin_paths(G):
    """The built-in package folders: <game>/mods/<id>/ with a mod.toml."""
    d = builtin_dir(G)
    if not os.path.isdir(d):
        return []
    return [
        os.path.join(d, n)
        for n in sorted(os.listdir(d))
        if os.path.isfile(os.path.join(d, n, mm.FILE))
    ]


def builtin_ids(G):
    out = []
    for p in builtin_paths(G):
        try:
            doc = mm.read(p)
        except mm.PackageError:
            out.append(os.path.basename(p))
            continue
        mid = doc.get("mod", {}).get("id") if isinstance(doc.get("mod"), dict) else None
        out.append(mid if isinstance(mid, str) else os.path.basename(p))
    return out


# ── the game's own facts ────────────────────────────────────────────────

_ENV_ROW_RE = re.compile(r"\bX\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*,\s*([A-Z]+)\s*,\s*\"([^\"]*)\"")


def env_rows_in(path):
    """{id: name} of the X(ID, TIER, "NAME", ...) rows in a C header."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return {}
    return {m.group(1): m.group(3) for m in _ENV_ROW_RE.finditer(text)}


def taken_env(G):
    """{id: name} of the toolkit's and the game's env rows."""
    from .. import toolkit

    out = {}
    try:
        tk = toolkit.toolkit_dir()
        out.update(env_rows_in(os.path.join(tk, "src", "platform", "recomp_env.h")))
    except Exception:  # noqa: BLE001
        pass
    if G.m["game"].get("env_header"):
        out.update(env_rows_in(G.path(G.m["game"]["env_header"])))
    return out


def _selection(G):
    """The names selection for this dump, or None (no names, no dump)."""
    if not G.names:
        return None
    try:
        return names_mod.select(G)
    except (CliError, OSError):
        return None


def release_ok(doc, sel):
    """Why a package does not build for the selected release, or None."""
    rels = doc["game"]["releases"]
    if not rels or sel is None:
        return None
    ids = {sel.id}
    if not sel.path:
        ids.add(names_mod.REFERENCE)
    else:
        ids.add(os.path.splitext(os.path.basename(sel.path))[0])
    if ids & set(rels):
        return None
    return "made for release %s, and this dump is %s" % (", ".join(rels), sel.id)


# ── the static pass ─────────────────────────────────────────────────────


class _State:
    """What the build set holds so far: names, hook entries, skippers,
    env rows, signature rows."""

    def __init__(self, G):
        self.names = {}  # name -> (row, owner)
        if G.names and os.path.isfile(G.names):
            for r in names_mod.load(G.names):
                self.names[r["name"]] = (r, "game")
        mods = G.m["mods"]
        self.entries = list(mods["hook_functions"])  # merged, in order
        self.entry_owner = {e: "game" for e in self.entries}
        self.st0 = {e: True for e in mods["st0"]}
        self.st0.update({e: False for e in mods["no_st0"]})
        self.signatures = dict(mods["signatures"])
        self.skip = {}  # entry -> owner
        self.env = {}  # id -> (name, owner)
        self.env_names = {}  # name -> owner
        for i, n in taken_env(G).items():
            self.env[i] = (n, "game")
            self.env_names[n] = "game"
        self.claims = {}  # entry -> {third-party id: st0?}, entries they do not own
        self.manual_defined = hooks.manual_defined(G.recomp_manual)
        self.manual_wrapped = hooks.manual_wrapped(G.recomp_manual)
        self.recomp_manual = G.recomp_manual


def _merged_entry(p, e):
    """A package's hook entry as the merged list spells it: its signature
    rows are namespaced <id>.<row>."""
    if e.startswith("sig:"):
        return "sig:%s.%s" % (p.id, e[4:])
    return e


def conflicts(st, p, G):
    """Why package p clashes with what st holds, as lines (none: it fits).
    Does not change st."""
    out = []
    doc = p.doc
    who = lambda o: "the game" if o == "game" else o  # noqa: E731
    # Names: one row per name; the same name must be the same thing.
    for r in doc["name"]:
        have = st.names.get(r["name"])
        if have is None:
            continue
        row, owner = have
        same = row.get("kind") == r.get("kind") and names_mod.ref_of(row) == names_mod.ref_of(r)
        if not same:
            out.append(
                "name %s: %s has it as a %s at %s, %s as a %s at %s"
                % (
                    r["name"],
                    who(owner),
                    row.get("kind"),
                    _addr_text(row),
                    p.id,
                    r.get("kind"),
                    _addr_text(r),
                )
            )
    for n in doc["names"]["uses"]:
        if n not in st.names and n not in {r["name"] for r in doc["name"]}:
            out.append("uses name %s, which neither the game nor the package has" % n)
    # Hooks: the manual file owns what it defines or wraps; one skipper per
    # entry; st0 overrides agree.
    for e in doc["hooks"]["functions"]:
        me = _merged_entry(p, e)
        if game_manifest.HOOK_VA.match(me):
            va = int(me, 16)
            if va in st.manual_defined or va in st.manual_wrapped:
                out.append(
                    "hooks %s: the game's %s defines or wraps it, and a function has one owner"
                    % (e, os.path.basename(st.recomp_manual))
                )
        elif me.startswith("name:") and hooks.manual_named(st.recomp_manual, me[5:]):
            out.append(
                "hooks %s: the game's %s defines or wraps it, and a function has one owner"
                % (e, os.path.basename(st.recomp_manual))
            )
        if e in doc["hooks"]["skip"] and me in st.skip:
            out.append(
                "hooks %s: %s may already skip its body there, and only one mod may"
                % (e, who(st.skip[me]))
            )
        want = True if e in doc["hooks"]["st0"] else False if e in doc["hooks"]["no_st0"] else None
        if want is not None and me in st.st0 and st.st0[me] != want:
            out.append(
                "hooks %s: %s says it %s on the x87 stack, %s says it %s"
                % (
                    e,
                    who(st.entry_owner.get(me, "game")),
                    "returns" if st.st0[me] else "does not return",
                    p.id,
                    "does" if want else "does not",
                )
            )
    # Env rows: a new id and a new name.
    for r in doc["env"]:
        if r["id"] in st.env:
            out.append("env row %s: %s has that id" % (r["id"], who(st.env[r["id"]][1])))
        if r["name"] in st.env_names:
            out.append("env row %s: %s has that name" % (r["name"], who(st.env_names[r["name"]])))
    return out


def _addr_text(r):
    if r.get("kind") == "value":
        return repr(r.get("value"))
    a = r.get("addr")
    return "0x%08X" % a if isinstance(a, int) else repr(a)


def take(st, p):
    """Add package p to st."""
    doc = p.doc
    for r in doc["name"]:
        st.names.setdefault(r["name"], (r, p.id))
    for e in doc["hooks"]["functions"]:
        me = _merged_entry(p, e)
        if me not in st.entry_owner:
            st.entries.append(me)
            st.entry_owner[me] = p.id
        if e in doc["hooks"]["skip"]:
            st.skip[me] = p.id
        want = True if e in doc["hooks"]["st0"] else False if e in doc["hooks"]["no_st0"] else None
        if want is None:
            continue
        if p.origin == mm.THIRD and st.entry_owner.get(me) != p.id and me not in st.st0:
            # A player's package does not decide a slot it does not own:
            # its claim must match the stack walk, checked when the hooks
            # stage has it (hooks.resolve).
            st.claims.setdefault(me, {})[p.id] = want
        else:
            st.st0[me] = want
    for name, row in doc["hooks"]["signatures"].items():
        st.signatures["%s.%s" % (p.id, name)] = dict(row)
    for r in doc["env"]:
        st.env[r["id"]] = (r["name"], p.id)
        st.env_names[r["name"]] = p.id


def _source_uses(p, sel, known):
    """Lines for each name use in p's sources the release cannot build
    (names.check_sources' rules, for one package)."""
    if sel is None:
        return []
    have = {q.name for q in names_mod.placed(sel)} | {
        r["name"] for r in p.doc["name"] if r.get("kind")
    }
    bad = []
    for rel in sources_of(p):
        try:
            with open(
                os.path.join(p.path, *rel.split("/")), encoding="utf-8", errors="replace"
            ) as f:
                text = f.read()
        except OSError:
            continue
        found, haves = names_mod._scan(text)
        for line, name, plain in haves:
            if not plain:
                bad.append("%s:%d: XBR_HAVE(%s) is not a plain #if line" % (rel, line, name))
            elif name not in known:
                bad.append("%s:%d: XBR_HAVE(%s): not a name" % (rel, line, name))
        for line, form, name, guards in found:
            if name not in known:
                bad.append("%s:%d: XBR_%s(%s): not a name" % (rel, line, form, name))
            elif name not in have and name not in guards:
                bad.append(
                    "%s:%d: XBR_%s(%s): release %s has no %s, and the use is not under "
                    "#if XBR_HAVE(%s)" % (rel, line, form, name, sel.id, name, name)
                )
    return bad


def sources_of(p):
    """Every .c and .h of the package's src/, as paths relative to it."""
    out = []
    src = os.path.join(p.path, "src")
    for d, dirs, files in os.walk(src):
        dirs.sort()
        for f in sorted(files):
            if f.endswith((".c", ".h")):
                out.append(os.path.relpath(os.path.join(d, f), p.path).replace(os.sep, "/"))
    return out


def _refused_path(G):
    return os.path.join(out_dir(G), REFUSED)


def refusal_context(G, others):
    """What a hooks-stage refusal was judged against (D4): the game's own
    analysis inputs (what pipeline.group_inputs' analysis group reads, the
    XBE, the toolkit's tools, the CLI's generator code, the release maps,
    manual file and [mods] table: G holds the game's own fields when this
    runs) and the rest of the build set, [(id, sha256)].
    Not the disassembly, which the refused package's own seeds move: a
    refusal must neither flip-flop with it nor outlive the package it
    clashed with."""
    from .. import pipeline, toolkit

    try:
        tk = toolkit.toolkit_state()
    except Exception:  # noqa: BLE001 (no toolkit here: the rest still keys it)
        tk = None
    files = list(G.seeds) + [pipeline.icall_db(), G.ghidra_export] + list(G.names_hooks)
    files += [G.xbe, G.recomp_manual, G.names]
    if G.releases and os.path.isdir(G.releases):
        files += [os.path.join(G.releases, n) for n in sorted(os.listdir(G.releases))]
    doc = {
        "files": pipeline._digests([f for f in files if f]),
        "toolkit": tk,
        "cli": pipeline.cli_gen_digest(),
        "mods": hooks.mods_digest(G.m),
        "others": sorted([list(x) for x in others]),
    }
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()


def load_refused(G):
    try:
        with open(_refused_path(G), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def save_refused(G, rows):
    path = _refused_path(G)
    if not rows:
        if os.path.exists(path):
            os.remove(path)
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _write_if_changed(path, json.dumps(rows, indent=1, sort_keys=True) + "\n")


# A developer's override: a game with no xboxrecomp_mods() call takes its
# third-party packages into the build set anyway (names, slots, identity),
# with a warning that none is compiled in.
UNCOMPILED_OK = "XBR_MODS_UNCOMPILED_OK"


def compiles_packages(G):
    """Whether the game's CMake compiles the build set in, or the override
    says to take the packages anyway."""
    from .. import shared_features

    return os.environ.get(UNCOMPILED_OK) == "1" or shared_features.calls_mods(G)


def find(G, md=None, user=True, exclude=()):
    """The build set (BuildSet) of G, before any file is written: the
    static pass. md: (mods folder, how it was chosen), for user; exclude:
    third-party ids the hooks stage refused this run."""
    bs = BuildSet()
    bs.user = user
    ids = builtin_ids(G)
    bs.builtin_ids = ids
    sel = None
    builtins = []
    for path in builtin_paths(G):
        ctx = context(G, path, ())
        p, probs = mm.load(path, mm.BUILTIN, ctx)
        if probs:
            api = [x for x in probs if x.startswith("requires.mod_api:")]
            if api and len(api) == len(probs):
                bs.skipped.append(
                    {"id": os.path.basename(path), "origin": mm.BUILTIN, "reason": api[0]}
                )
                host.say("mods: built-in %s left out: %s" % (os.path.basename(path), api[0]))
                continue
            raise CliError("built-in mod package %s:\n  %s" % (G.rel(path), "\n  ".join(probs)))
        builtins.append(p)
    thirds = []
    if user:
        bs.mods_dir, bs.mods_dir_how = md
        bs.registry = registry.Registry(bs.mods_dir)
        refused = load_refused(G)
        loaded = []
        for mid in bs.registry.in_build():
            path = bs.registry.folder(mid)
            if not os.path.isdir(path):
                bs.skipped.append({"id": mid, "origin": mm.THIRD, "reason": "its folder is gone"})
                continue
            ctx = context(G, path, ids)
            p, probs = mm.load(path, mm.THIRD, ctx)
            if probs:
                bs.skipped.append({"id": mid, "origin": mm.THIRD, "reason": "; ".join(probs)})
                continue
            loaded.append(p)
        bs.candidates = [(p.id, p.sha256) for p in builtins + loaded]
        if loaded and not compiles_packages(G):
            # Not compiled in, they would still mark the build as modded:
            # left out, unless a developer asks for the identity anyway.
            why = (
                "the game's CMake has no xboxrecomp_mods() call, so no package is compiled "
                "in (%s=1 builds the set anyway)" % UNCOMPILED_OK
            )
            for p in loaded:
                bs.skipped.append({"id": p.id, "origin": mm.THIRD, "reason": why})
            loaded = []
        for p in loaded:
            if p.id in exclude:
                continue
            r = refused.get(p.id)
            if r and r.get("sha256") == p.sha256:
                ctx = refusal_context(G, [c for c in bs.candidates if c[0] != p.id])
                if r.get("context") == ctx:
                    bs.skipped.append(
                        {"id": p.id, "origin": mm.THIRD, "reason": r.get("reason", "")}
                    )
                    continue
            thirds.append(p)
    if builtins or thirds:
        sel = _selection(G)
    st = _State(G)
    for p in sorted(builtins, key=lambda q: (q.doc["mod"]["order"], q.id)):
        why = release_ok(p.doc, sel)
        if why:
            bs.skipped.append({"id": p.id, "origin": mm.BUILTIN, "reason": why})
            host.say("mods: built-in %s left out: %s" % (p.id, why))
            continue
        c = conflicts(st, p, G)
        if c:
            raise CliError("built-in mod %s clashes with the game:\n  %s" % (p.id, "\n  ".join(c)))
        take(st, p)
        bs.packages.append(p)
    for p in sorted(thirds, key=lambda q: (q.doc["mod"]["order"], q.id)):
        why = release_ok(p.doc, sel) or "; ".join(conflicts(st, p, G))
        if not why:
            known = set(st.names) | {r["name"] for r in p.doc["name"]}
            why = "; ".join(_source_uses(p, sel, known))
        if why:
            bs.skipped.append({"id": p.id, "origin": mm.THIRD, "reason": why})
            continue
        take(st, p)
        bs.packages.append(p)
    bs.packages.sort(key=lambda q: (q.doc["mod"]["order"], q.id))
    bs.state = st
    return bs


# ── the merged files ────────────────────────────────────────────────────


def _write_if_changed(path, text):
    try:
        with open(path, encoding="utf-8", newline="") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)
    return True


def _toml_num(v, kind):
    if kind == "value":
        return names_mod.c_value(v)
    return "0x%08X" % v


def name_rows_text(p):
    out = ["", "# mod package %s" % p.id]
    for r in p.doc["name"]:
        out += [
            "",
            "[[name]]",
            "name = %s" % json.dumps(r["name"]),
            "kind = %s" % json.dumps(r["kind"]),
        ]
        if r["kind"] == "value":
            out.append("value = %s" % names_mod.c_value(r["value"]))
        else:
            out.append("addr = 0x%08X" % r["addr"])
        if r.get("note"):
            out.append("note = %s" % json.dumps(r["note"]))
    return "\n".join(out) + "\n"


def names_text(G, bs):
    """<out>/mods/names.toml: the game's names.toml as it is, then each
    package's new rows (a row the game or an earlier package has already
    is left out)."""
    with open(G.names, encoding="utf-8") as f:
        text = f.read()
    if not text.endswith("\n"):
        text += "\n"
    seen = {r["name"] for r in names_mod.load(G.names)}
    for p in bs.packages:
        rows = [r for r in p.doc["name"] if r["name"] not in seen]
        if not rows:
            continue
        seen |= {r["name"] for r in rows}
        text += name_rows_text(p._replace(doc=dict(p.doc, name=rows)))
    return text


def package_release_files(p):
    d = os.path.join(p.path, "releases")
    if not os.path.isdir(d):
        return {}
    return {
        os.path.splitext(n)[0]: os.path.join(d, n)
        for n in sorted(os.listdir(d))
        if n.endswith(".toml")
    }


def release_rows_text(p, path):
    """A package's releases/<rel>.toml rows ([[name]] tables) as text to
    append to the game's file of that release."""
    try:
        with open(path, "rb") as f:
            doc = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise CliError("mod package %s: %s: %s" % (p.id, path, e)) from e
    rows = doc.get("name", [])
    out = ["", "# mod package %s" % p.id]
    for r in rows:
        out += ["", "[[name]]"]
        for k, v in r.items():
            if isinstance(v, bool):
                out.append("%s = %s" % (k, "true" if v else "false"))
            elif isinstance(v, int) and k in ("addr", "ref"):
                out.append("%s = 0x%08X" % (k, v))
            elif isinstance(v, (int, float)):
                out.append("%s = %s" % (k, names_mod.c_value(v)))
            else:
                out.append("%s = %s" % (k, json.dumps(v)))
    return "\n".join(out) + "\n"


def seeds_rows(G, bs):
    rows = []
    for p in bs.packages:
        for e in p.doc["hooks"]["seeds"]:
            if e.startswith("name:"):
                rows.append({"name": e[5:], "note": "mod package %s" % p.id})
            else:
                rows.append({"start": "0x%08X" % int(e, 16), "note": "mod package %s" % p.id})
    return rows


def merge(G, bs):
    """Point G at the merged inputs of build set bs, writing them under
    <out>/mods/ (only when their bytes change). Nothing when bs has no
    package."""
    bs.dir = out_dir(G)
    G.mods = bs
    if not bs.packages:
        return
    st = bs.state
    game = G.m["mods"]
    added = [e for e in st.entries if e not in game["hook_functions"]]
    game_st0 = {e: True for e in game["st0"]}
    game_st0.update({e: False for e in game["no_st0"]})
    if added or len(st.signatures) != len(game["signatures"]) or st.st0 != game_st0:
        m = copy.copy(G.m)
        mods = dict(game)
        mods["hook_functions"] = list(st.entries)
        mods["st0"] = [e for e in st.entries if st.st0.get(e) is True]
        mods["no_st0"] = [e for e in st.entries if st.st0.get(e) is False]
        mods["signatures"] = dict(st.signatures)
        m["mods"] = mods
        G.m = m
    for e, owner in st.entry_owner.items():
        if owner != "game":
            bs.owners[e] = owner
    bs.claims = {e: dict(v) for e, v in st.claims.items()}
    for p in bs.packages:
        for e in p.doc["hooks"]["functions"]:
            me = _merged_entry(p, e)
            if e in p.doc["hooks"]["skip"]:
                bs.skippers.setdefault(me, []).append(p.id)
            if e in p.doc["hooks"]["st0"] or e in p.doc["hooks"]["no_st0"]:
                bs.overrides.setdefault(me, {})[p.id] = e in p.doc["hooks"]["st0"]
    if added:
        # The game's tracked file stays its own input (D4.3): the clone
        # stays clean, which the wizard's Ensure needs.
        bs.adds_hooks = True
        G.hook_functions = os.path.join(G.out, "hooks", "hook_functions.json")
    if len(st.entries) > HOOK_MAX:
        host.say(
            "mods: warning: %d hook slots, over the %d the toolkit can hook at once; a mod "
            "whose hook does not fit fails its init with a log line" % (len(st.entries), HOOK_MAX)
        )
    if any(p.doc["name"] for p in bs.packages) and G.names:
        path = os.path.join(bs.dir, "names.toml")
        _write_if_changed(path, names_text(G, bs))
        G.names = path
    rels = {}
    for p in bs.packages:
        for rel, path in package_release_files(p).items():
            rels.setdefault(rel, []).append((p, path))
    if rels and G.names:
        merged = os.path.join(bs.dir, "releases")
        want = set()
        game_dir = G.releases
        names = sorted(os.listdir(game_dir)) if os.path.isdir(game_dir) else []
        for n in names:
            if not n.endswith(".toml"):
                continue
            rel = os.path.splitext(n)[0]
            with open(os.path.join(game_dir, n), encoding="utf-8") as f:
                text = f.read()
            if not text.endswith("\n"):
                text += "\n"
            for p, path in rels.get(rel, ()):
                text += release_rows_text(p, path)
            _write_if_changed(os.path.join(merged, n), text)
            want.add(n)
        for rel in sorted(set(rels) - {os.path.splitext(n)[0] for n in names}):
            host.say(
                "mods: %s: the game has no release map %s.toml; its rows there are not used"
                % (", ".join(p.id for p, _ in rels[rel]), rel)
            )
        if os.path.isdir(merged):
            for n in os.listdir(merged):
                if n not in want:
                    os.remove(os.path.join(merged, n))
        G.releases = merged
    seeds = seeds_rows(G, bs)
    if seeds:
        path = os.path.join(bs.dir, "seeds.json")
        _write_if_changed(path, json.dumps(seeds, indent=2) + "\n")
        G.seeds = list(G.seeds) + [path]


def apply(G, mods_dir_flag=None, move=False, user=True, exclude=()):
    """The build set of G, merged into it (find, then merge). Returns the
    BuildSet, also as G.mods. A second call starts again from the game's
    own fields."""
    base = getattr(G, "mods_base", None)
    if base is None:
        G.mods_base = snapshot(G)
    else:
        _restore(G, base)
    md = None
    if user:
        md = registry.resolve_dir(G.root, mods_dir_flag, move)
    bs = find(G, md, user, exclude)
    bs.excluded = set(exclude)
    merge(G, bs)
    return bs


def ensure(G, user=True):
    """G's build set: the one apply() made, else apply() with the clone's
    recorded mods folder."""
    bs = getattr(G, "mods", None)
    if bs is not None:
        return bs
    return apply(G, user=user)


# ── the second pass: what hooks.resolve refuses ─────────────────────────


def refuse_after_resolve(G, refused):
    """After hooks.resolve refused entries of third-party packages
    ({package id: [reasons]}): leave those packages out, remember why
    (refused.json), and merge the build set again from the game's own
    fields. Returns the new BuildSet."""
    bs = G.mods
    rows = load_refused(G)
    _restore(G, G.mods_base)
    for mid, why in refused.items():
        p = bs.get(mid)
        rows[mid] = {
            "reason": "; ".join(why),
            "sha256": p.sha256 if p else "",
            "context": refusal_context(G, [c for c in bs.candidates if c[0] != mid]),
        }
        host.say("mods: %s left out: %s" % (mid, "; ".join(why)))
    save_refused(G, rows)
    md = (bs.mods_dir, bs.mods_dir_how) if bs.user else None
    excluded = set(refused) | set(bs.excluded)
    nb = find(G, md, bs.user, exclude=excluded)
    nb.excluded = excluded
    for mid in refused:
        nb.skipped.append({"id": mid, "origin": mm.THIRD, "reason": rows[mid]["reason"]})
    merge(G, nb)
    return nb


def forget_refusals(G, ids):
    """A package that resolved cleanly leaves refused.json."""
    rows = load_refused(G)
    if any(i in rows for i in ids):
        save_refused(G, {k: v for k, v in rows.items() if k not in ids})


# The Game fields merge() may repoint; snapshot() keeps the game's own, so
# a second merge starts from them.
_FIELDS = ("m", "names", "releases", "seeds", "hook_functions")


def snapshot(G):
    return {k: getattr(G, k) for k in _FIELDS}


def _restore(G, snap):
    for k, v in snap.items():
        setattr(G, k, v)
