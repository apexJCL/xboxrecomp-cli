"""`<game> mods`: the package manager (drop-in mods D8).

  list      every package: origin, in build, why it cannot build here, cost
  show      one package; --describe reads a built exe's descriptor
  add       a folder, a zip or a git URL into the mods folder
  remove    a third-party package (switched off first where installed)
  exclude   leave a third-party package out of the build, keeping it
  include   put it back
  enable    switch a mod on in an install's config, or a seed; no build
  disable   switch it off (--unload: not even started)
  check     the static checks (--compile, --describe, --test)
  generate  the generated table without a build (--builtin, --out)
  new       a package from the toolkit's mod template
  update    a git package at a ref, after showing what changes

Every verb that reports takes --json (schema 1), which the wizard reads.
A refusal exits 1; with --json it prints {"ok": false, "code", "message"}.
"""

import json
import os
import re
import shutil
import subprocess
import sys

from .. import host
from ..host import CliError, Refusal
from . import config as cfg
from . import effective, fetch, registry
from . import manifest as mm

SCHEMA = 1
VERBS = (
    "list",
    "show",
    "add",
    "remove",
    "exclude",
    "include",
    "enable",
    "disable",
    "check",
    "generate",
    "new",
    "update",
)
NATIVE_WARNING = (
    "A mod is native code from a third party: it is compiled into the game and runs with "
    "your rights, with no sandbox. Its code is in the game even while it is off (off, it is "
    "not started). Add only mods whose source you trust."
)

# The stages a package's rebuild cost class adds (D9), by the names the
# plan and build-logs/timings.json use.
ANALYZE_STAGES = ("parse", "disasm", "funcid", "abi", "names", "hooks", "recomp")
COST_STAGES = {
    "compile": ("build",),
    "recomp": ("hooks", "recomp", "build"),
    "analyze": ANALYZE_STAGES + ("build",),
}


def g():
    return host.g()


# ── arguments ────────────────────────────────────────────────────────────


def add_dir_flags(p):
    p.add_argument(
        "--mods-dir",
        metavar="DIR",
        help="the mods folder (default: the one this clone recorded, else "
        "<git-dir>/xbr/mods; also XBR_MODS_DIR)",
    )
    p.add_argument(
        "--mods-dir-move",
        action="store_true",
        help="use --mods-dir from now on, though this clone recorded another",
    )


def add_build_flags(p):
    """package, build, all and the pipeline stages: which mods folder, and
    whether its packages join the build."""
    add_dir_flags(p)
    p.add_argument(
        "--no-user-mods",
        action="store_true",
        help="build the game's own mods only, leaving out every third-party package",
    )


def configure(p):
    sub = p.add_subparsers(dest="verb", metavar="verb")
    sub.required = True

    def verb(name, desc):
        q = sub.add_parser(name, description=desc)
        add_dir_flags(q)
        q.add_argument("--json", action="store_true", help="the result as JSON (schema 1)")
        return q

    verb("list", "every package: origin, in build, why it cannot build here, rebuild cost")
    q = verb("show", "one package: its manifest, hooks, names and what adding it costs")
    q.add_argument("id")
    q.add_argument(
        "--describe", action="store_true", help="the settings, from a built exe's descriptor"
    )
    q.add_argument("--exe", metavar="P", help="the exe --describe runs (default: this host's)")
    q = verb("add", "a folder, a .zip or a git URL[#REF] into the mods folder, checked")
    q.add_argument("source")
    q.add_argument("--replace", action="store_true", help="replace a package of the same id")
    q = verb("remove", "delete a third-party package (switched off first where installed)")
    q.add_argument("id")
    q.add_argument(
        "--purge-config", action="store_true", help="also drop its keys from the install's config"
    )
    q.add_argument("--yes", action="store_true", help="do not ask")
    for name, desc in (
        ("exclude", "leave a third-party package out of the build without deleting it"),
        ("include", "put an excluded third-party package back in the build"),
    ):
        q = verb(name, desc)
        q.add_argument("id")
    for name in ("enable", "disable"):
        q = verb(name, "switch a mod %s in an install's config, or a seed; no build" % name[:-3])
        q.add_argument("id")
        w = q.add_mutually_exclusive_group()
        w.add_argument(
            "--target",
            choices=("windows", "macos", "steamos", "linux"),
            help="the install on this computer (default: the one this host has)",
        )
        w.add_argument("--seed", metavar="FILE", help="a config seed for another device")
        if name == "disable":
            q.add_argument(
                "--unload",
                action="store_true",
                help="mods.<id> = false: the mod is not even started (built-ins too)",
            )
    q = verb("check", "the static checks; exit 1 on any problem")
    q.add_argument("ids", nargs="*", metavar="ID|DIR")
    q.add_argument("--compile", action="store_true", help="build each package's objects too")
    q.add_argument(
        "--describe", action="store_true", help="compare defaults with a built exe's descriptor"
    )
    q.add_argument("--exe", metavar="P", help="the exe --describe runs")
    q.add_argument("--test", action="store_true", help="run each package's tests/")
    q = verb("generate", "write the generated table without a build")
    w = q.add_mutually_exclusive_group()
    w.add_argument(
        "--builtin",
        action="store_true",
        help="the game's tracked mods/xbr_mods.builtin.{c,cmake}",
    )
    w.add_argument("--out", metavar="DIR", help="into DIR, for a hand configure (iOS)")
    q.add_argument("--no-user-mods", action="store_true", help="the game's own mods only")
    q = verb("new", "a package from the toolkit's mod template; edits nothing else")
    q.add_argument("id")
    q.add_argument("--builtin", action="store_true", help="in the game's mods/ (a built-in)")
    q.add_argument("--out", metavar="DIR", help="the folder it goes in (default: ./ID)")
    q = verb("update", "a git package at a ref: shows what changes, applies with --yes")
    q.add_argument("id")
    q.add_argument("--ref", help="the branch, tag or commit (default: the one it was added at)")
    q.add_argument("--yes", action="store_true", help="apply the update")


# ── output ───────────────────────────────────────────────────────────────


class Done(Exception):
    """A verb's result, printed by run()."""


def emit(a, doc, lines):
    if a.json:
        print(json.dumps(dict({"schema": SCHEMA}, **doc), indent=1, sort_keys=True))
    else:
        for line in lines:
            host.say(line)


def refuse(msg, code):
    raise Refusal(msg, code)


def run(a):
    try:
        return VERB_FN[a.verb](a) or 0
    except CliError as e:
        if not getattr(a, "json", False):
            raise
        code = e.code if isinstance(e, Refusal) else "error"
        print(
            json.dumps(
                {"schema": SCHEMA, "ok": False, "code": code, "message": str(e)},
                indent=1,
                sort_keys=True,
            )
        )
        return 1


# ── the state ────────────────────────────────────────────────────────────


def mods_dir(a):
    return registry.resolve_dir(g().root, getattr(a, "mods_dir", None), a.mods_dir_move)


def builtin_doc(G, mid):
    """The built-in package folder of id, or None."""
    for path in effective.builtin_paths(G):
        try:
            doc = mm.read(path)
        except mm.PackageError:
            continue
        if doc.get("mod", {}).get("id") == mid:
            return path, doc
    return None


def refuse_builtin(G, mid, verb, path, doc):
    """remove, exclude and include on a built-in: nothing changes (D8)."""
    golden = doc.get("mod", {}).get("golden", "inert")
    ref = (
        " It is part of the game's reference look, which the goldens compare against."
        if golden == "reference"
        else ""
    )
    refuse(
        "%s is part of the game and is always built; it cannot be %s.%s To stop it, switch it "
        "off: `%s mods disable %s` (add --unload so it is not even started)."
        % (
            mid,
            {"remove": "removed", "exclude": "left out", "include": "put back"}[verb],
            ref,
            host.cli_name(),
            mid,
        ),
        "builtin",
    )


def cost(pkg_doc, timings, target=None):
    """{class, stages, estimate_s} of a package (D9), from its manifest."""
    hk = pkg_doc["hooks"]
    if hk["seeds"]:
        k = "analyze"
    elif hk["functions"] or pkg_doc["name"] or _has_releases(pkg_doc):
        k = "recomp"
    else:
        k = "compile"
    stages = COST_STAGES[k]
    vals = []
    for s in stages:
        if s == "build":
            v = _build_time(timings, target)
        else:
            v = timings.get(s)
        if isinstance(v, (int, float)):
            vals.append(v)
    return {
        "class": k,
        "stages": list(stages),
        "estimate_s": round(sum(vals), 1) if vals else None,
    }


def _has_releases(pkg_doc):
    p = pkg_doc.get("_path")
    return bool(p) and bool(effective.package_release_files(_Pkg(p)))


class _Pkg:
    def __init__(self, path):
        self.path = path


def _build_time(timings, target=None):
    from .. import build as build_mod

    t = target or build_mod.default_build_target()
    for k, v in timings.items():
        if k.startswith("build %s (" % t):
            return v
    return None


def timings():
    from ..package.progress import load_timings

    return load_timings(g().logs)


def _load_any(path, origin, G, builtin_ids):
    ctx = effective.context(G, path, builtin_ids if origin == mm.THIRD else ())
    p, probs = mm.load(path, origin, ctx)
    doc = None
    if p is None:
        try:
            doc = mm.norm(mm.read(path), origin)
        except (mm.PackageError, Exception):  # noqa: BLE001 (a broken manifest is a problem)
            doc = None
    else:
        doc = p.doc
    if doc is not None:
        doc["_path"] = path
    return p, probs, doc


def rows(G, a, md):
    """Every package, built-in then third-party: [{...}] for list."""
    reg = registry.Registry(md[0])
    ids = effective.builtin_ids(G)
    try:
        bs = effective.find(G, md, user=True)
        skipped = {s["id"]: s["reason"] for s in bs.skipped}
    except CliError as e:
        bs, skipped = None, {}
        host.say("mods: the build set cannot be made: %s" % e)
    t = timings()
    out = []
    for path in effective.builtin_paths(G):
        p, probs, doc = _load_any(path, mm.BUILTIN, G, ids)
        out.append(_row(doc, path, mm.BUILTIN, None, p, probs, skipped, t, True))
    for mid in reg.ids():
        r = reg.get(mid)
        path = reg.folder(mid)
        if os.path.isdir(path):
            p, probs, doc = _load_any(path, mm.THIRD, G, ids)
        else:
            p, probs, doc = None, ["its folder is gone"], None
        out.append(
            _row(doc, path, mm.THIRD, r, p, probs, skipped, t, r.get("in_build", True), mid=mid)
        )
    return out, bs


def _row(doc, path, origin, reg_row, p, probs, skipped, t, in_build, mid=None):
    m = (doc or {}).get("mod", {})
    mid = m.get("id") or mid or os.path.basename(path)
    reason = "; ".join(probs) if probs else skipped.get(mid)
    return {
        "id": mid,
        "name": m.get("name", ""),
        "version": m.get("version", ""),
        "origin": mm.BUILTIN if origin == mm.BUILTIN else (reg_row or {}).get("origin", "path"),
        "third_party": origin == mm.THIRD,
        "in_build": bool(in_build) and not (reg_row or {}).get("removed"),
        "removed": bool((reg_row or {}).get("removed")),
        "default": m.get("default", "off"),
        "golden": m.get("golden", "inert"),
        "enable": m.get("enable"),
        "cannot_build": reason or None,
        "license": m.get("license", ""),
        "homepage": m.get("homepage", ""),
        "source": (reg_row or {}).get("source", path if origin == mm.BUILTIN else ""),
        "ref": (reg_row or {}).get("ref") or None,
        "commit": (reg_row or {}).get("commit") or None,
        "sha256": p.sha256 if p else (reg_row or {}).get("sha256"),
        "added": (reg_row or {}).get("added"),
        "path": path,
        "rebuild_cost": cost(doc, t) if doc else None,
    }


# ── verbs ────────────────────────────────────────────────────────────────


def cmd_list(a):
    G = g()
    md = mods_dir(a)
    out, _bs = rows(G, a, md)
    lines = ["mods folder: %s (%s)" % md]
    for r in out:
        state = "in build" if r["in_build"] else "removed" if r["removed"] else "excluded"
        cost_ = r["rebuild_cost"]["class"] if r["rebuild_cost"] else "?"
        lines.append(
            "%-16s %-10s %-11s %-8s %s%s"
            % (
                r["id"],
                r["version"] or "?",
                r["origin"],
                state,
                cost_,
                ("  cannot build here: %s" % r["cannot_build"]) if r["cannot_build"] else "",
            )
        )
    if not out:
        lines.append("no mod packages")
    emit(a, {"ok": True, "mods_dir": md[0], "mods_dir_from": md[1], "mods": out}, lines)


def _find_pkg(G, a, mid):
    """(path, origin, registry row) of package mid; CliError when none."""
    b = builtin_doc(G, mid)
    if b:
        return b[0], mm.BUILTIN, None
    md = mods_dir(a)
    reg = registry.Registry(md[0])
    r = reg.get(mid)
    if r is None:
        raise Refusal("no mod package %s (mods list shows them)" % mid, "unknown")
    return reg.folder(mid), mm.THIRD, r


def describe(exe):
    """The exe's descriptor dump (RECOMP_MODS_DESCRIBE=json), parsed."""
    import tempfile

    if not exe or not os.path.isfile(exe):
        raise CliError("no exe at %s: build the game first, or pass --exe" % exe)
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "describe.json")
        env = dict(os.environ, RECOMP_MODS_DESCRIBE="json", RECOMP_MODS_DESCRIBE_OUT=out)
        env.setdefault("SDL_AUDIODRIVER", "dummy")
        r = subprocess.run(
            [exe], cwd=d, env=env, capture_output=True, text=True, timeout=120, check=False
        )
        try:
            with open(out, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError) as e:
            raise CliError(
                "%s wrote no descriptor dump (exit %d): %s"
                % (exe, r.returncode, (r.stderr or r.stdout).strip()[-400:])
            ) from e


def default_exe():
    from .. import build as build_mod

    t = build_mod.default_build_target()
    return g().exe(g().build_dir(t), t)


def describe_problems(pkg_doc, dump):
    """A manifest against the exe's descriptor (D10): default, and a
    built-in's [mod] enable key and kind."""
    mid = pkg_doc["mod"]["id"]
    entry = next((m for m in dump.get("mods", []) if m.get("id") == mid), None)
    if entry is None:
        return ["the exe registers no mod %s" % mid]
    if not entry.get("descriptor"):
        return []
    enable_key = entry.get("enable")
    setting = None
    for s in entry.get("settings", []):
        k = s.get("key", "")
        if enable_key and (k == enable_key or k == "mods." + enable_key):
            setting = s
    out = []
    want = pkg_doc["mod"].get("enable")
    if setting is None:
        if want:
            out.append(
                "mod.enable names %s, and the descriptor has no enable setting" % want["key"]
            )
        return out
    key = setting.get("key", "")
    key = key[len("mods.") :] if key.startswith("mods.") else key
    kind = setting.get("kind")
    if kind == "link":
        # A setting that follows another key (display.aspect).
        kind = "aspect"
    if pkg_doc["origin"] == mm.BUILTIN:
        if not want:
            out.append(
                "mod.enable: missing, and the descriptor's enable setting is %s (%s)" % (key, kind)
            )
        else:
            wk = want["key"][len("mods.") :] if want["key"].startswith("mods.") else want["key"]
            if wk != key:
                out.append("mod.enable.key: %s, the descriptor's is %s" % (want["key"], key))
            if want["kind"] != kind and not (want["kind"] == "aspect" and kind in ("bool", "enum")):
                out.append("mod.enable.kind: %s, the descriptor's is %s" % (want["kind"], kind))
    d = setting.get("default")
    on = d is True or (
        isinstance(d, str)
        and d not in ("off", "")
        and not (want and want.get("kind") == "enum" and d == want.get("off"))
    )
    if (pkg_doc["mod"]["default"] == "on") != on:
        out.append(
            'mod.default: "%s", and the descriptor defaults its enable setting %s'
            % (pkg_doc["mod"]["default"], "on" if on else "off")
        )
    return out


def cmd_show(a):
    G = g()
    path, origin, r = _find_pkg(G, a, a.id)
    p, probs, doc = _load_any(path, origin, G, effective.builtin_ids(G))
    if doc is None:
        raise CliError("%s: %s" % (a.id, "; ".join(probs)))
    out = {
        "ok": True,
        "id": a.id,
        "origin": mm.BUILTIN if origin == mm.BUILTIN else (r or {}).get("origin"),
        "path": path,
        "readme": os.path.join(path, "README.md"),
        "manifest": {k: v for k, v in doc.items() if not k.startswith("_")},
        "problems": probs,
        "rebuild_cost": cost(doc, timings()),
        "registry": r,
    }
    lines = [
        "%s %s (%s): %s" % (a.id, doc["mod"]["version"], out["origin"], doc["mod"]["name"]),
        "  %s" % doc["mod"]["description"],
        "  licence %s; %s" % (doc["mod"]["license"], doc["mod"].get("homepage") or "no homepage"),
        "  folder: %s" % path,
        "  hooks: %s" % (", ".join(doc["hooks"]["functions"]) or "none"),
        "  names it adds: %s" % (", ".join(r_["name"] for r_ in doc["name"]) or "none"),
        "  adding or removing it costs: %s (%s)"
        % (out["rebuild_cost"]["class"], ", ".join(out["rebuild_cost"]["stages"])),
    ]
    lines += ["  problem: %s" % x for x in probs]
    if a.describe:
        dump = describe(a.exe or default_exe())
        entry = next((m for m in dump.get("mods", []) if m.get("id") == a.id), None)
        out["describe"] = entry
        lines.append("  descriptor: %s" % (json.dumps(entry) if entry else "none in the exe"))
    emit(a, out, lines)


def cmd_add(a):
    G = g()
    md = mods_dir(a)
    os.makedirs(md[0], exist_ok=True)
    staged, origin, source, ref, commit = fetch.fetch(a.source, md[0])
    try:
        ids = effective.builtin_ids(G)
        try:
            doc = mm.read(staged)
            mid = doc.get("mod", {}).get("id")
        except mm.PackageError:
            mid = None
        if not isinstance(mid, str) or not mm.ID_RE.match(mid):
            mid = None
        ctx = effective.context(G, staged, ids)
        ctx.folder = mid
        p, probs = mm.load(staged, mm.THIRD, ctx)
        if mid in ids:
            refuse(
                "%s is a built-in mod of this game; a third-party package needs another id" % mid,
                "builtin",
            )
        if probs:
            refuse("%s: refused:\n  %s" % (a.source, "\n  ".join(probs)), "check")
        reg = registry.Registry(md[0])
        if reg.get(p.id) and not reg.get(p.id).get("removed") and not a.replace:
            refuse(
                "a package %s is in the mods folder already (from %s); pass --replace"
                % (p.id, reg.get(p.id).get("source")),
                "duplicate",
            )
        if origin == "git":
            fetch.keep_clone(staged, md[0], p.id)
        final = fetch.install(staged, md[0], p.id)
    except BaseException:
        fetch.discard(staged)
        raise
    reg.put(
        p.id,
        in_build=True,
        origin=origin,
        source=source,
        ref=ref or None,
        commit=commit or None,
        sha256=p.sha256,
        added=registry.now(),
    )
    reg.save()
    t = timings()
    c = cost(dict(p.doc, _path=final), t)
    emit(
        a,
        {
            "ok": True,
            "id": p.id,
            "origin": origin,
            "source": source,
            "commit": commit or None,
            "sha256": p.sha256,
            "path": final,
            "rebuild_cost": c,
            "warning": NATIVE_WARNING,
        },
        [
            "added %s %s from %s%s"
            % (p.id, p.doc["mod"]["version"], source, (" at " + commit[:12]) if commit else ""),
            "  in the next build (%s: %s); off until you switch it on (`%s mods enable %s`)"
            % (c["class"], ", ".join(c["stages"]), host.cli_name(), p.id),
            "  " + NATIVE_WARNING,
        ],
    )


def installs_holding(G, mid):
    """[(target, config path, seed)] of the installs on this computer whose
    manifest lists mod mid."""
    from ..package import patch

    out = []
    app = G.m.get("package", {}).get("app", "")
    for t in cfg.host_targets():
        try:
            base = patch.host_base(t, app, G.m)
        except Exception:  # noqa: BLE001
            base = None
        if base is None:
            continue
        mods = (base.manifest or {}).get("mods") or []
        if any(isinstance(m, dict) and m.get("id") == mid for m in mods):
            out.append((t, cfg.config_path(t, G.m), cfg.install_seed(t, G.m, app)))
    return out


def cmd_remove(a):
    G = g()
    b = builtin_doc(G, a.id)
    if b:
        refuse_builtin(G, a.id, "remove", *b)
    md = mods_dir(a)
    reg = registry.Registry(md[0])
    r = reg.get(a.id)
    if r is None:
        refuse("no third-party package %s in %s" % (a.id, md[0]), "unknown")
    if not a.yes and not a.json and sys.stdin.isatty():
        ans = input("remove %s from %s? [y/N] " % (a.id, md[0]))
        if ans.strip().lower() not in ("y", "yes"):
            raise CliError("not removed")
    held = installs_holding(G, a.id)
    written = []
    for _t, path, seed in held:
        cfg.write(path, a.id, False, seed=seed, drop_prefix=a.id if a.purge_config else None)
        written.append(path)
    folder = reg.folder(a.id)
    if os.path.isdir(folder):
        shutil.rmtree(folder)
    cache = os.path.join(md[0], ".cache", "git", a.id)
    if os.path.isdir(cache):
        shutil.rmtree(cache, ignore_errors=True)
    if held:
        # An install still holds its code until an update without it
        # applies: the row says so.
        r = dict(r, removed=True, in_build=False)
        reg.put(a.id, **r)
    else:
        del reg.rows[a.id]
    reg.save()
    emit(
        a,
        {
            "ok": True,
            "id": a.id,
            "removed": True,
            "kept_as_removed": bool(held),
            "configs": written,
        },
        ["removed %s" % a.id]
        + ["  switched off in %s" % p for p in written]
        + (["  listed as removed until an update without it is applied"] if held else []),
    )


def _set_in_build(a, value):
    G = g()
    b = builtin_doc(G, a.id)
    if b:
        refuse_builtin(G, a.id, a.verb, *b)
    md = mods_dir(a)
    reg = registry.Registry(md[0])
    r = reg.get(a.id)
    if r is None or r.get("removed"):
        refuse("no third-party package %s in %s" % (a.id, md[0]), "unknown")
    r["in_build"] = value
    reg.put(a.id, **r)
    reg.save()
    emit(
        a,
        {"ok": True, "id": a.id, "in_build": value},
        ["%s %s the next build" % (a.id, "is in" if value else "is left out of")],
    )


def cmd_exclude(a):
    _set_in_build(a, False)


def cmd_include(a):
    _set_in_build(a, True)


def _switch(a, on):
    G = g()
    path, origin, _r = _find_pkg(G, a, a.id)
    try:
        doc = mm.norm(mm.read(path), origin)
    except mm.PackageError as e:
        raise CliError(str(e)) from e
    key, value = cfg.switch(doc, on, unload=getattr(a, "unload", False))
    app = G.m.get("package", {}).get("app", "")
    if a.seed:
        target, seed, where = None, None, os.path.abspath(a.seed)
    else:
        target = a.target
        if target is None:
            have = [t for t in cfg.host_targets() if cfg.installed(t, G.m, app)]
            if len(have) > 1:
                refuse(
                    "this computer has %s installs; pass --target" % " and ".join(have), "target"
                )
            if not have:
                refuse(
                    "no install of %s on this computer: install it first, or pass --seed FILE "
                    "for a build meant for another device" % G.name,
                    "no_install",
                )
            target = have[0]
        where = cfg.config_path(target, G.m)
        seed = cfg.install_seed(target, G.m, app)
    path_, changed = cfg.write(where, key, value, seed=seed)
    emit(
        a,
        {
            "ok": True,
            "id": a.id,
            "key": "mods." + key,
            "value": value,
            "config": path_,
            "target": target,
            "changed": changed,
        },
        [
            "%s: [mods] %s = %s in %s%s"
            % (
                a.id,
                cfg.toml_key(key),
                cfg.toml_value(value),
                path_,
                "" if changed else " (already)",
            ),
            "  at the next start of the game; no build needed",
        ],
    )


def cmd_enable(a):
    _switch(a, True)


def cmd_disable(a):
    _switch(a, False)


def _check_targets(G, a):
    """[(path, origin)] for check's arguments: ids, folders, or (none)
    every built-in and every third-party package in the registry."""
    out = []
    ids = list(a.ids)
    md = mods_dir(a)
    reg = registry.Registry(md[0])
    if not ids:
        out += [(p, mm.BUILTIN) for p in effective.builtin_paths(G)]
        out += [(reg.folder(i), mm.THIRD) for i in reg.ids() if not reg.get(i).get("removed")]
        return out, md
    bdir = os.path.realpath(effective.builtin_dir(G))
    for x in ids:
        if os.path.isdir(x) and os.path.isfile(os.path.join(x, mm.FILE)):
            inside = os.path.realpath(x).startswith(bdir + os.sep)
            out.append((os.path.abspath(x), mm.BUILTIN if inside else mm.THIRD))
            continue
        path, origin, _r = _find_pkg(G, a, x)
        out.append((path, origin))
    return out, md


def run_tests(G, pkg_path):
    """The package's tests/ under pytest, with the paths of D2; (ok, text)."""
    from .. import toolkit
    from ..cli_dir import source_dir

    tests = os.path.join(pkg_path, "tests")
    if not os.path.isdir(tests):
        return True, "no tests/"
    env = dict(
        os.environ,
        XBR_GAME_ROOT=G.root,
        XBR_TOOLKIT_DIR=toolkit.toolkit_dir(),
        XBR_CLI_DIR=source_dir() or "",
        XBR_MOD_DIR=pkg_path,
    )
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", tests],
        cwd=pkg_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def readme_env_problems(p):
    """A third-party package lists its [[env]] rows in its README (D7):
    each row's name must be there."""
    if p.origin != mm.THIRD or not p.doc.get("env"):
        return []
    try:
        with open(os.path.join(p.path, "README.md"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return ["README.md: missing; it lists the package's [[env]] rows"]
    return [
        "README.md: does not list the env row %s" % r["name"]
        for r in p.doc["env"]
        if not re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(r["name"]), text)
    ]


def cmd_check(a):
    G = g()
    targets, md = _check_targets(G, a)
    ids = effective.builtin_ids(G)
    try:
        bs = effective.find(G, md, user=True)
        skipped = {s["id"]: s["reason"] for s in bs.skipped}
    except CliError as e:
        bs, skipped = None, {}
        builtin_error = str(e)
    else:
        builtin_error = None
    t = timings()
    results = []
    loaded = []
    for path, origin in targets:
        p, probs, doc = _load_any(path, origin, G, ids)
        mid = (doc or {}).get("mod", {}).get("id") or os.path.basename(path)
        probs = list(probs)
        if not probs and origin == mm.THIRD and mid in skipped:
            probs.append(skipped[mid])
        if origin == mm.BUILTIN and builtin_error:
            probs.append(builtin_error)
        res = {
            "id": mid,
            "origin": origin,
            "path": path,
            "problems": probs,
            "warnings": [],
            "rebuild_cost": cost(doc, t) if doc else None,
        }
        results.append(res)
        if p is not None:
            loaded.append((p, res))
    if a.compile and loaded:
        from . import compile as cmod

        everything = list(bs.packages) if bs is not None else []
        have = {q.id for q in everything}
        everything += [p for p, _ in loaded if p.id not in have]
        found = cmod.check(G, [p for p, _ in loaded], everything)
        for p, res in loaded:
            pr, wr = found.get(p.id, ([], []))
            res["problems"] += pr
            res["warnings"] += wr
    if a.describe and loaded:
        dump = describe(a.exe or default_exe())
        for p, res in loaded:
            res["problems"] += describe_problems(p.doc, dump)
    for p, res in loaded:
        res["problems"] += readme_env_problems(p)
    if a.test:
        if not a.ids and any(p.origin == mm.THIRD for p, _ in loaded):
            # A player's package's tests are its author's code: they run
            # only when named.
            refuse(
                "check --test runs a package's own tests: name the third-party packages "
                "to run (%s)" % ", ".join(sorted(p.id for p, _ in loaded if p.origin == mm.THIRD)),
                "test_needs_ids",
            )
        for p, res in loaded:
            ok, text = run_tests(G, p.path)
            res["tests"] = {"ok": ok, "output": text[-4000:]}
            if not ok:
                res["problems"].append("its tests/ failed")
    ok = not any(r["problems"] for r in results)
    lines = []
    for r in results:
        lines.append(
            "%s (%s): %s" % (r["id"], r["origin"], "ok" if not r["problems"] else "PROBLEMS")
        )
        lines += ["  %s" % x for x in r["problems"]]
        lines += ["  warning: %s" % x for x in r["warnings"]]
    if not results:
        lines.append("no mod packages to check")
    emit(a, {"ok": ok, "mods": results}, lines)
    return 0 if ok else 1


def cmd_generate(a):
    from . import generate

    G = g()
    if a.builtin:
        bs = effective.find(G, None, user=False)
        res = generate.write_builtin(G, bs)
        emit(
            a,
            {"ok": True, "table": res["table"], "list": res["list"], "changed": res["changed"]},
            ["%s %s" % ("wrote" if res["changed"] else "unchanged:", G.rel(res["list"]))],
        )
        return
    md = None if a.no_user_mods else mods_dir(a)
    bs = effective.find(G, md, user=not a.no_user_mods)
    out = os.path.abspath(a.out) if a.out else None
    if out is None:
        effective.merge(G, bs)
    res = generate.write(G, bs, out)
    emit(
        a,
        {
            "ok": True,
            "list": res["list"],
            "table": res["table"],
            "env": res["env"],
            "skipped": bs.skipped,
        },
        ["wrote %s" % res["list"], "  configure with -DXBR_MODS_CMAKE=%s" % res["list"]]
        + ["  left out: %s: %s" % (s["id"], s["reason"]) for s in bs.skipped],
    )


def cmd_new(a):
    from .. import toolkit

    G = g()
    if not mm.ID_RE.match(a.id):
        raise CliError("%r is not a C identifier" % a.id)
    tk = toolkit.toolkit_dir()
    tpl = os.path.join(tk, "templates", "mod", "demo_mod.c")
    if not os.path.isfile(tpl):
        raise CliError("the toolkit at %s has no templates/mod/demo_mod.c" % tk)
    api = mm.toolkit_api(tk) or 1
    if a.builtin:
        dest = os.path.join(effective.builtin_dir(G), a.id)
    else:
        dest = os.path.abspath(a.out or a.id)
        root = os.path.realpath(G.root)
        if os.path.realpath(dest).startswith(root + os.sep) and not a.out:
            refuse(
                "%s is inside the game's tree, which would make it dirty: pass --out DIR "
                "outside it, or --builtin for one of the game's own mods" % dest,
                "inside_game",
            )
    if os.path.exists(dest):
        refuse("%s exists already" % dest, "exists")
    with open(tpl, encoding="utf-8") as f:
        src = f.read()
    up = a.id.upper()
    src = re.sub(r"\bDEMO_MOD\b", up + "_MOD", src)
    src = re.sub(r"\bDEMO_", up + "_", src)
    src = re.sub(r"\bdemo_mod\b", a.id + "_mod", src)
    src = re.sub(r'"demo"', '"%s"' % a.id, src)
    src = src.replace("mods.demo.", "mods.%s." % a.id)
    src = src.replace('#include "%s_mod.h"' % a.id, '#include "%s.h"' % a.id)
    third = not a.builtin
    os.makedirs(os.path.join(dest, "src"))
    with open(os.path.join(dest, "src", a.id + ".c"), "w", encoding="utf-8", newline="\n") as f:
        f.write(src)
    with open(os.path.join(dest, "src", a.id + ".h"), "w", encoding="utf-8", newline="\n") as f:
        f.write(
            "/* %s.h - the mod's one entry point. */\n#ifndef %s_H\n#define %s_H\n\n"
            "/* The mod's struct xbox_mod, or NULL when the toolkit has no mod API it can run "
            "on. */\nconst void *%s_mod(void);\n\n#endif\n" % (a.id, up, up, a.id)
        )
    lines = [
        "schema = 1",
        "",
        "[mod]",
        'id = "%s"' % a.id,
        'kind = "source"',
        'name = "%s"' % a.id.replace("_", " ").capitalize(),
        'version = "0.1.0"',
        'authors = ["you"]',
        'license = "MIT"',
        'description = "What it does, in one line."',
    ]
    if third:
        lines.append('homepage = "https://example.invalid/%s"   # where to report a problem' % a.id)
    else:
        lines.append('enable = { key = "%s.enable", kind = "bool" }' % a.id)
    lines += [
        'default = "off"',
        "",
        "[game]",
        'id = "%s"' % G.slug,
        "",
        "[requires]",
        "mod_api = %d" % api,
        "",
        "[build]",
        'sources = ["src/%s.c"]' % a.id,
        'include_dirs = ["src"]',
        'entry = "%s_mod"' % a.id,
        "",
    ]
    with open(os.path.join(dest, mm.FILE), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    with open(os.path.join(dest, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(
            "# %s\n\nWhat the mod does, its settings and their keys (`mods.%s.<name>`), "
            "its env rows, and its licence.\n" % (a.id, a.id)
        )
    emit(
        a,
        {"ok": True, "id": a.id, "path": dest},
        ["wrote %s (mod API %d)" % (dest, api)]
        + (["  then: %s mods add %s" % (host.cli_name(), dest)] if third else []),
    )


def cmd_update(a):
    G = g()
    md = mods_dir(a)
    reg = registry.Registry(md[0])
    r = reg.get(a.id)
    if r is None:
        b = builtin_doc(G, a.id)
        if b:
            refuse("%s is part of the game: it changes with the game" % a.id, "builtin")
        refuse("no third-party package %s" % a.id, "unknown")
    if r.get("origin") != "git":
        refuse(
            "%s was added from a %s, not a git URL: add it again with --replace"
            % (a.id, r.get("origin")),
            "not_git",
        )
    ref = a.ref if a.ref is not None else (r.get("ref") or "")
    url = r["source"] + ("#" + ref if ref else "")
    staged, _o, source, ref_, commit = fetch.fetch(
        url, md[0], cached=os.path.join(md[0], ".cache", "git", a.id)
    )
    try:
        cur = reg.folder(a.id)
        old_files, new_files = fetch.file_list(cur), fetch.file_list(staged)
        try:
            with open(os.path.join(cur, mm.FILE), encoding="utf-8") as f:
                old_m = f.read().splitlines()
        except OSError:
            old_m = []
        with open(os.path.join(staged, mm.FILE), encoding="utf-8") as f:
            new_m = f.read().splitlines()
        import difflib

        diff = list(
            difflib.unified_diff(old_m, new_m, "mod.toml (now)", "mod.toml (update)", lineterm="")
        )
        added = sorted(set(new_files) - set(old_files))
        gone = sorted(set(old_files) - set(new_files))
        ctx = effective.context(G, staged, effective.builtin_ids(G))
        ctx.folder = a.id
        p, probs = mm.load(staged, mm.THIRD, ctx)
        doc = {
            "ok": not probs,
            "id": a.id,
            "commit": commit,
            "from_commit": r.get("commit"),
            "manifest_diff": diff,
            "files_added": added,
            "files_removed": gone,
            "problems": probs,
            "applied": False,
        }
        lines = ["%s: %s -> %s" % (a.id, (r.get("commit") or "?")[:12], commit[:12])]
        lines += diff or ["mod.toml unchanged"]
        lines += ["+ %s" % f for f in added] + ["- %s" % f for f in gone]
        lines += ["problem: %s" % x for x in probs]
        if probs:
            fetch.discard(staged)
            emit(a, doc, lines)
            return 1
        if not a.yes:
            fetch.discard(staged)
            lines.append("nothing changed: run again with --yes to apply")
            emit(a, doc, lines)
            return 0
        fetch.keep_clone(staged, md[0], a.id)
        fetch.install(staged, md[0], a.id)
    except BaseException:
        fetch.discard(staged)
        raise
    reg.put(a.id, **dict(r, ref=ref_ or None, commit=commit, sha256=p.sha256, source=source))
    reg.save()
    doc["applied"] = True
    lines.append("applied: in the next build")
    emit(a, doc, lines)
    return 0


VERB_FN = {
    "list": cmd_list,
    "show": cmd_show,
    "add": cmd_add,
    "remove": cmd_remove,
    "exclude": cmd_exclude,
    "include": cmd_include,
    "enable": cmd_enable,
    "disable": cmd_disable,
    "check": cmd_check,
    "generate": cmd_generate,
    "new": cmd_new,
    "update": cmd_update,
}
