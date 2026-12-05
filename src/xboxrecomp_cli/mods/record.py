"""A build's mods, as its identity and its record (drop-in mods D11).

- options_rows: the third-party packages, sorted (id, version, sha256),
  for the version's options digest; none leaves the digest as it was;
- manifest_rows: every package in the build, {id, version, origin,
  sha256}, for manifest.json and the package plan;
- the build record, xbr_mods.json beside the exe, which `build`,
  `package` and `bench` write and `golden` reads, since golden builds
  nothing: the build set with origins, and what was left out.
"""

import json
import os

from . import manifest as mm

RECORD = "xbr_mods.json"
SCHEMA = 1


def manifest_rows(bs):
    if bs is None:
        return []
    return [
        {
            "id": p.id,
            "version": p.doc["mod"]["version"],
            "origin": bs.origin_of(p),
            "sha256": p.sha256,
        }
        for p in bs.packages
    ]


def options_rows(bs):
    """[[id, version, sha256]] of the third-party packages, by id."""
    if bs is None:
        return []
    return sorted([p.id, p.doc["mod"]["version"], p.sha256] for p in bs.third)


def modded(bs):
    return bool(bs is not None and bs.third)


def record_doc(bs):
    return {
        "schema": SCHEMA,
        "mods": [dict(r, third=r["origin"] != mm.BUILTIN) for r in manifest_rows(bs)],
        "skipped": list(bs.skipped) if bs is not None else [],
    }


def record_path(exe):
    return os.path.join(os.path.dirname(exe), RECORD)


def write_record(exe, bs):
    """xbr_mods.json beside exe (replaced): the build set it was built
    with. A build with no package records an empty set, so golden can
    tell it from an exe built before records existed."""
    path = record_path(exe)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(record_doc(bs), f, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except OSError as e:
        # A folder the build may not write (the exe's own is the build
        # tree's, so only an odd layout): golden then finds no record.
        from .. import host

        host.say("mods: no build record beside %s (%s)" % (exe, e.strerror or e))
        return None
    return path


def read_record(exe):
    """The build record beside exe, or None when there is none."""
    try:
        with open(record_path(exe), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def third_ids(doc):
    """The third-party packages a build record lists."""
    if not doc:
        return []
    return [m.get("id") for m in doc.get("mods") or [] if m.get("third")]


def dropped(base_mods, bs):
    """Third-party mods a base install's manifest lists that this build
    set lacks (D3): [{id, version}]."""
    have = {p.id for p in bs.packages} if bs is not None else set()
    out = []
    for m in base_mods or []:
        if isinstance(m, dict) and m.get("origin") != mm.BUILTIN and m.get("id") not in have:
            out.append({"id": m.get("id"), "version": m.get("version")})
    return out
