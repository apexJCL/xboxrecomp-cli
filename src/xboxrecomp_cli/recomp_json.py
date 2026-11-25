""".recomp.json: what the project says about itself, in the recomp.fyi
format (https://recomp.fyi/spec, schema https://recomp.fyi/schema/v1.json).

A game with [public.recomp] gets the file at the root of its public tree:
`public export` writes it from the manifest, so no game keeps a copy by
hand. In history mode the tree is pushed as it is, so the file is tracked,
written by `public recomp --write`, and the layout check wants it equal to
what the manifest says.

The checks below are the v1 schema's rules written out, stdlib only (the
CLI has no runtime dependencies, and a JSON Schema library would be one).
A field the schema adds later is an error here until the CLI learns it,
except the schema's own `x-` extensions, which any reader ignores."""

import datetime
import json
import re

FILE = ".recomp.json"
SCHEMA_URL = "https://recomp.fyi/schema/v1.json"
STATUS = ("exploring", "in-progress", "playable", "released", "complete", "paused", "unknown")
TYPES = ("recomp", "port", "decomp")
# [package] targets as the spec's suggested spellings (recomp.fyi/spec#names):
# the steamos package is the Steam Deck's.
TARGET_NAMES = {"windows": "Windows", "steamos": "Steam Deck", "linux": "Linux", "macos": "macOS"}
# The schema's order, so the file reads the same in every game.
ORDER = (
    "$schema",
    "game",
    "wikidata",
    "system",
    "type",
    "original",
    "project",
    "status",
    "targets",
    "toolchain",
    "approach",
    "started",
    "maintainers",
    "links",
    "mirrors",
    "launchers",
    "moved",
    "previously",
    "help",
    "tags",
    "notes",
)

# fullmatch, never match with $: Python's $ also matches before a final
# newline, so "Q1\n" would pass. HTTPS is a prefix, as in the schema.
WIKIDATA = re.compile(r"Q[1-9][0-9]*")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
HTTPS = re.compile(r"^https://")
SHA1 = re.compile(r"[0-9a-fA-F]{40}")
# ECMA-262's \w is ASCII, as the schema's readers match it.
LAUNCHER_PATH = re.compile(r"(?:\./)?[\w.-]+(?:/[\w.-]+)*", re.ASCII)


# ── the checks ───────────────────────────────────────────────────────────


def _str(v, min_len=0):
    return isinstance(v, str) and len(v) >= min_len


def _strs(v, min_len=0):
    return isinstance(v, list) and all(_str(x, min_len) for x in v)


def _one_or_list(errors, name, v):
    """A non-empty string, or a non-empty list of them (system, toolchain)."""
    if _str(v, 1) or (isinstance(v, list) and v and _strs(v, 1)):
        return
    errors.append("%s: a non-empty string or a non-empty list of them" % name)


def _objects(errors, name, v, keys, required=(), max_items=None):
    """A list of objects with only `keys` (name -> check) and `required`."""
    if not isinstance(v, list):
        errors.append("%s: a list" % name)
        return
    if max_items is not None and len(v) > max_items:
        errors.append("%s: at most %d" % (name, max_items))
    for i, o in enumerate(v):
        where = "%s[%d]" % (name, i)
        if not isinstance(o, dict):
            errors.append("%s: an object" % where)
            continue
        for k in required:
            if k not in o:
                errors.append("%s.%s: required" % (where, k))
        for k, x in o.items():
            if k not in keys:
                errors.append("%s.%s: unknown field" % (where, k))
            else:
                why = keys[k](x)
                if why:
                    errors.append("%s.%s: %s" % (where, k, why))


def _https(x):
    return "" if _str(x) and HTTPS.match(x) else "an https:// address"


def _original(errors, name, o):
    if not isinstance(o, dict):
        errors.append("%s: an object" % name)
        return
    if not o:
        errors.append("%s: at least one field" % name)
    for k, x in o.items():
        if k not in ("region", "revision", "serial", "sha1"):
            errors.append("%s.%s: unknown field" % (name, k))
        elif not _str(x):
            errors.append("%s.%s: a string" % (name, k))
        elif k == "sha1" and not SHA1.fullmatch(x):
            errors.append("%s.sha1: 40 hex digits" % name)


def validate(doc):
    """The problems with a .recomp.json document (parsed), [] when it
    passes the v1 schema."""
    if not isinstance(doc, dict):
        return ["the file is not a JSON object"]
    errors = []
    for k, v in doc.items():
        if k.startswith("x-"):
            continue
        if k not in ORDER:
            errors.append("%s: unknown field (x-%s for one reader's own)" % (k, k))
        elif k in ("$schema", "approach", "notes"):
            if not _str(v):
                errors.append("%s: a string" % k)
        elif k in ("game", "project"):
            if not _str(v, 1):
                errors.append("%s: a non-empty string" % k)
        elif k == "wikidata":
            if not (_str(v) and WIKIDATA.fullmatch(v)):
                errors.append("wikidata: Q and digits (Q3142278)")
        elif k in ("system", "toolchain"):
            _one_or_list(errors, k, v)
        elif k == "type":
            if isinstance(v, list):
                if not v or any(x not in TYPES for x in v) or len(set(map(str, v))) != len(v):
                    errors.append("type: a non-empty list of distinct %s" % ", ".join(TYPES))
            elif v not in TYPES:
                errors.append("type: one of %s" % ", ".join(TYPES))
        elif k == "original":
            if isinstance(v, list):
                if not v:
                    errors.append("original: an object or a non-empty list")
                for i, o in enumerate(v):
                    _original(errors, "original[%d]" % i, o)
            else:
                _original(errors, "original", v)
        elif k == "status":
            if v not in STATUS:
                errors.append("status: one of %s" % ", ".join(STATUS))
        elif k in ("targets", "help", "tags"):
            if not _strs(v, 1):
                errors.append("%s: a list of non-empty strings" % k)
        elif k == "started":
            if not (_str(v) and DATE.fullmatch(v) and _date(v)):
                errors.append("started: a date, YYYY-MM-DD")
        elif k == "maintainers":
            _objects(
                errors,
                k,
                v,
                {"name": lambda x: "" if _str(x, 1) else "a non-empty string", "link": _https},
                required=("name",),
            )
        elif k == "links":
            _objects(
                errors,
                k,
                v,
                {"label": lambda x: "" if _str(x) else "a string", "url": _https},
                required=("url",),
            )
        elif k == "mirrors":
            if not (isinstance(v, list) and all(not _https(x) for x in v)):
                errors.append("mirrors: a list of https:// addresses")
            elif len(v) > 4:
                errors.append("mirrors: at most 4")
        elif k == "launchers":
            _objects(
                errors,
                k,
                v,
                {
                    "path": lambda x: (
                        ""
                        if _str(x) and len(x) <= 160 and LAUNCHER_PATH.fullmatch(x)
                        else "a relative path, 160 characters at most"
                    ),
                    "in": lambda x: "" if x in ("repo", "release") else "repo or release",
                    "format": lambda x: "" if _str(x) and len(x) <= 40 else "40 characters at most",
                },
                required=("path",),
                max_items=4,
            )
        elif k in ("moved", "previously"):
            why = _https(v)
            if why:
                errors.append("%s: %s" % (k, why))
    return errors


def _date(s):
    try:
        datetime.date.fromisoformat(s)
    except ValueError:
        return False
    return True


def check_text(text):
    """The problems with a .recomp.json file's text."""
    try:
        doc = json.loads(text)
    except ValueError as e:
        return ["not JSON: %s" % e]
    return validate(doc)


# ── from the manifest ────────────────────────────────────────────────────


def wanted(m):
    """Whether the manifest's public tree carries a .recomp.json made from
    [public.recomp]."""
    return "recomp" in m.get("public", {})


def _project(m):
    from . import manifest

    rid = manifest.repo_id(m["public"]["url"])
    return rid.split("/")[-1] if rid else ""


def _one(v):
    return v[0] if isinstance(v, list) and len(v) == 1 else v


def document(m):
    """The .recomp.json document [public.recomp] says, in the schema's
    order: empty keys are left out (unknown, as the spec reads a missing
    field), and the derived ones filled from the rest of the manifest."""
    r = m["public"]["recomp"]
    doc = {"$schema": SCHEMA_URL, "game": r["game"] or m["game"]["name"]}
    if r["wikidata"]:
        doc["wikidata"] = r["wikidata"]
    doc["system"] = _one(r["system"])
    doc["type"] = _one(r["type"])
    if r["original"]:
        doc["original"] = _one([dict(o) for o in r["original"]])
    doc["project"] = r["project"] or _project(m)
    if r["status"]:
        doc["status"] = r["status"]
    targets = r.get("targets")
    if targets is None:
        targets = [TARGET_NAMES.get(t, t) for t in m.get("package", {}).get("targets", []) if t]
    if targets:
        doc["targets"] = list(targets)
    doc["toolchain"] = _one(r["toolchain"])
    for k in ("approach", "started"):
        if r[k]:
            doc[k] = r[k]
    for k in ("maintainers", "links", "launchers"):
        if r[k]:
            doc[k] = [dict(o) for o in r[k]]
    for k in ("mirrors",):
        if r[k]:
            doc[k] = list(r[k])
    for k in ("moved", "previously"):
        if r[k]:
            doc[k] = r[k]
    for k in ("help", "tags"):
        if r[k]:
            doc[k] = list(r[k])
    if r["notes"]:
        doc["notes"] = r["notes"]
    return doc


def text(m):
    """The file as written: two-space JSON, UTF-8, one newline at the end."""
    return json.dumps(document(m), indent=2, ensure_ascii=False) + "\n"
