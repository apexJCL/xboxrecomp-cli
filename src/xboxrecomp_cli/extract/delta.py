"""Placement deltas (xbr-placement-delta v1): what the export's editor
plugin saves, one TOML file per stage at <out>/edits/<stage>.toml, and
what a game's mod reads to move, remove and add placements in the
running game. `xbr extract delta-check` checks one against game.toml and
the export it was made over.

The file names records, never holds their bytes:

    format = "xbr-placement-delta"
    version = 1
    game = "<slug>"
    release = "7-1"         # the dump's region flags (hex) and version
    stage = "M21"
    stage_index = 5
    auto_restart = false    # optional

    [focus]                 # optional: where a restart or teleport lands
    pos = [x, y, z]

    [[edit]]                # a move: pos, rot or both
    set = "enemy"
    entry = 5               # absolute table index: stage index + layer
    index = 3               # the record in that entry
    check = "fnv1a32:9c1e22d0"
    pos = [x, y, z]         # the game's world, the record's own frame
    rot = [rx, ry, rz]      # radians, X first, then Y, then Z

    [[edit]]                # a remove
    set, entry, index, check
    remove = true

    [[edit]]                # an add: a copy of another record
    set, entry
    add = "a1"              # unique in the file
    from_entry, from_index, from_check
    pos, rot

Entries are absolute because stages share them: an edit of an entry
another stage also loads shows there too, which the check warns of. The
check is the FNV-1a hash of the record's stride bytes, as the export read
them (placements.check_of); the game compares it with its memory before
it writes, so the file cannot patch another release's bytes.

What the check refuses: the whole file for another format, game or
release, an export with no release, or a newer version; one row for a
set, entry or record the export does not hold, a hash that differs, a
bad value (a number past the f32 range too, as the game stores f32), a
row that both adds and removes, or adds and removes that take a set
past its cap ([[extract.placement_set]] cap, shared across a cap_pool).
Unknown keys are warnings, so a later v1 plugin may add hints. It is the
stricter side: what it passes, the mod takes.
"""

import json
import math
import os
import re
import tomllib

from ..host import CliError

FORMAT = "xbr-placement-delta"
VERSION = 1
GAME_FORMAT = "xbr-placement-game"
HEAD = ("format", "version", "game", "release", "stage", "stage_index", "auto_restart")
TABLES = ("focus", "edit")
MOVE = ("set", "entry", "index", "check", "pos", "rot")
REMOVE = ("set", "entry", "index", "check", "remove")
ADD = ("set", "entry", "add", "from_entry", "from_index", "from_check", "pos", "rot")


def game_info(slug, release, cfg):
    """game.json, the plugin's view of game.toml: the game, the dump's
    release, the frames, the sets with their caps and the stages with the
    entries each reads per set."""
    from . import placements

    sets = []
    for s in cfg["placement_set"]:
        row = {"name": s["name"], "stride": s["stride"], "layers": list(s["layers"])}
        if "cap" in s:
            row["cap"] = s["cap"]
            row["cap_pool"] = s.get("cap_pool", s["name"])
        sets.append(row)
    stages = [
        {
            "name": st["name"],
            "index": st["placements"],
            "layers": placements.stage_layers(cfg["placement_set"], st),
        }
        for st in cfg["stage"]
        if "placements" in st
    ]
    return {
        "format": GAME_FORMAT,
        "version": VERSION,
        "game": slug,
        "release": release,
        "placement_world": cfg["placement_world"],
        "up": cfg["up"],
        "sets": sets,
        "stages": stages,
    }


class Report:
    def __init__(self):
        self.file_errors, self.row_errors, self.warnings = [], [], []

    @property
    def ok(self):
        return not self.file_errors and not self.row_errors

    def lines(self):
        out = ["error: " + e for e in self.file_errors]
        out += ["error: " + e for e in self.row_errors]
        out += ["warning: " + w for w in self.warnings]
        return out


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


# The game stores pos and rot as f32: a finite double past this becomes
# inf there, so the check refuses it as the mod does.
F32_MAX = 3.4028234663852886e38


def _vec3(v):
    return (
        isinstance(v, list)
        and len(v) == 3
        and all(isinstance(a, int | float) and not isinstance(a, bool) for a in v)
        and all(math.isfinite(a) and abs(a) <= F32_MAX for a in v)
    )


def _key(v):
    """v when it can name a set, stage or record (a str or an int), else
    None: a hand-edited list or table must give a row error, not a crash."""
    return v if isinstance(v, str) or _is_int(v) else None


def _check_text(v):
    """Exactly fnv1a32: and 8 hex digits, as the runtime's parse_check
    takes it: int(..., 16) would also pass "+", " ", "0x" and "_" forms
    the game's mod refuses, so a delta that checks here would fail there."""
    return isinstance(v, str) and re.fullmatch(r"fnv1a32:[0-9A-Fa-f]{8}", v) is not None


def shared_entries(info):
    """{(set, entry): [stage names]} for entries more than one stage reads."""
    by = {}
    for st in info["stages"]:
        for name, offsets in st["layers"].items():
            for off in offsets:
                by.setdefault((name, st["index"] + off), []).append(st["name"])
    return {k: v for k, v in by.items() if len(v) > 1}


def check(delta, info, export):
    """A Report for delta (the parsed TOML) against info (game_info) and
    export (the stage's placements.json, or None when not at hand: then
    the records, hashes and caps go unchecked, with a warning)."""
    rep = Report()
    if not isinstance(delta, dict):
        rep.file_errors.append("not a TOML table")
        return rep
    f = rep.file_errors
    if delta.get("format") != FORMAT:
        f.append("format: %r, not %r" % (delta.get("format"), FORMAT))
    v = delta.get("version")
    if not _is_int(v) or v < 1:
        f.append("version: %r, not a version" % (v,))
    elif v > VERSION:
        f.append("version %d: newer than this check reads (%d)" % (v, VERSION))
    if delta.get("game") != info["game"]:
        f.append("game: %r, this is %r" % (delta.get("game"), info["game"]))
    want = (export or {}).get("release") or info.get("release")
    if not want:
        # The mod refuses a file with no release, so the check does too.
        f.append("release: the export recorded none (no readable certificate)")
    elif delta.get("release") != want:
        f.append("release: %r, the export is %r" % (delta.get("release"), want))
    stages = {st["name"]: st for st in info["stages"]}
    st = stages.get(_key(delta.get("stage")))
    if st is None:
        f.append("stage: %r has no placements in game.toml" % (delta.get("stage"),))
    elif delta.get("stage_index") != st["index"]:
        f.append("stage_index: %r, %s is %d" % (delta.get("stage_index"), st["name"], st["index"]))
    if "auto_restart" in delta and not isinstance(delta["auto_restart"], bool):
        f.append("auto_restart: true or false")
    for k in delta:
        if k not in HEAD and k not in TABLES:
            rep.warnings.append("unknown key %r" % k)
    focus = delta.get("focus")
    if focus is not None:
        if not isinstance(focus, dict) or not _vec3(focus.get("pos")):
            f.append("focus.pos: three finite numbers")
        else:
            for k in focus:
                if k != "pos":
                    rep.warnings.append("focus: unknown key %r" % k)
    edits = delta.get("edit", [])
    if not isinstance(edits, list) or not all(isinstance(e, dict) for e in edits):
        f.append("edit: an array of tables ([[edit]])")
        return rep
    if f or st is None:
        return rep
    _rows(rep, edits, info, st, export)
    return rep


def _rows(rep, edits, info, st, export):
    sets = {s["name"]: s for s in info["sets"]}
    records = None
    if export is None:
        rep.warnings.append("no export at hand: records, hashes and caps not checked")
    else:
        records = {(r["set"], r["entry"], r["index"]): r for r in export.get("placements", [])}
    from .placements import check_of

    shared = shared_entries(info)
    keys, ids, delta_n = set(), set(), {}
    for i, e in enumerate(edits):
        where = "edit %d" % (i + 1)
        errs = []
        s = sets.get(_key(e.get("set")))
        if s is None:
            rep.row_errors.append("%s: set %r is not a placement set" % (where, e.get("set")))
            continue
        entry = e.get("entry")
        loads = [st["index"] + off for off in st["layers"].get(s["name"], [])]
        if not _is_int(entry):
            errs.append("entry: an integer")
        elif entry not in loads:
            errs.append("entry %d: %s does not load %s from it" % (entry, st["name"], s["name"]))
        if "add" in e and "remove" in e:
            rep.row_errors.append("%s (%s): both add and remove" % (where, s["name"]))
            continue
        if "add" in e:
            kind, allowed = "add", ADD
            if not isinstance(e["add"], str) or not e["add"]:
                errs.append("add: an id string")
            elif e["add"] in ids:
                errs.append("add: id %r twice" % e["add"])
            ids.add(e["add"] if isinstance(e["add"], str) else None)
            src = ("from_entry", "from_index", "from_check")
            if not (_is_int(e.get("from_entry")) and _is_int(e.get("from_index"))):
                errs.append("from_entry, from_index: integers")
            if not _check_text(e.get("from_check")):
                errs.append("from_check: fnv1a32:<8 hex digits>")
            if not _vec3(e.get("pos")):
                errs.append("pos: three finite numbers")
            ref = (s["name"], e.get(src[0]), e.get(src[1]))
            hash_key = "from_check"
        else:
            kind = "remove" if "remove" in e else "move"
            allowed = REMOVE if kind == "remove" else MOVE
            if not _is_int(e.get("index")):
                errs.append("index: an integer")
            if not _check_text(e.get("check")):
                errs.append("check: fnv1a32:<8 hex digits>")
            if kind == "remove" and e["remove"] is not True:
                errs.append("remove: true (or no remove key)")
            if kind == "move":
                if "pos" not in e and "rot" not in e:
                    errs.append("a move needs pos, rot or both")
                if "pos" in e and not _vec3(e["pos"]):
                    errs.append("pos: three finite numbers")
            ref = (s["name"], entry, e.get("index"))
            hash_key = "check"
            if not errs:
                if ref in keys:
                    errs.append("%s %d/%d edited twice" % ref)
                keys.add(ref)
        if "rot" in e and kind != "remove" and not _vec3(e["rot"]):
            errs.append("rot: three finite numbers (radians)")
        for k in e:
            if k not in allowed:
                rep.warnings.append("%s: unknown key %r for a %s" % (where, k, kind))
        if records is not None and not errs:
            r = records.get(ref)
            if r is None:
                errs.append("%s entry %r index %r: no such record in the export" % ref)
            elif check_of(bytes.fromhex(r["raw"])) != e[hash_key]:
                errs.append(
                    "%s: %s, the export's record is %s"
                    % (hash_key, e[hash_key], check_of(bytes.fromhex(r["raw"])))
                )
        if errs:
            rep.row_errors += ["%s (%s %s): %s" % (where, kind, s["name"], x) for x in errs]
            continue
        if kind != "move":
            delta_n[s["name"]] = delta_n.get(s["name"], 0) + (1 if kind == "add" else -1)
        if (s["name"], entry) in shared:
            rep.warnings.append(
                "%s: %s entry %d is also loaded by %s"
                % (
                    where,
                    s["name"],
                    entry,
                    ", ".join(n for n in shared[(s["name"], entry)] if n != st["name"]),
                )
            )
    if records is not None:
        _caps(rep, sets, export, delta_n)


def counts(sets, export, delta_n=None):
    """{pool: (records after the delta, cap, the delta's net change)} for
    the capped sets (game_info's) of the stage export holds."""
    loaded = {}
    for r in export.get("placements", []):
        loaded[r["set"]] = loaded.get(r["set"], 0) + 1
    pools = {}
    for s in sets:
        if "cap" not in s:
            continue
        pool = s.get("cap_pool", s["name"])
        n, cap, d = pools.get(pool, (0, s["cap"], 0))
        dn = (delta_n or {}).get(s["name"], 0)
        pools[pool] = (n + loaded.get(s["name"], 0) + dn, min(cap, s["cap"]), d + dn)
    return pools


def _caps(rep, sets, export, delta_n):
    for pool, (n, cap, d) in sorted(counts(sets.values(), export, delta_n).items()):
        if n <= cap:
            continue
        msg = "%s: %d records after the delta, past the cap of %d" % (pool, n, cap)
        # A stock stage past its cap is the game's; only adds are refused.
        if d > 0:
            rep.row_errors.append(msg)
        else:
            rep.warnings.append(msg + " (the stock stage already is)")


def load(path):
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except OSError as e:
        raise CliError("%s: %s" % (path, e)) from e
    except tomllib.TOMLDecodeError as e:
        raise CliError("%s: not TOML: %s" % (path, e)) from e


def export_dir(path, default):
    """The export a delta belongs to: the directory above its edits/ when
    that holds stages/, else default ([extract] out)."""
    d = os.path.dirname(os.path.abspath(path))
    if os.path.basename(d) == "edits" and os.path.isdir(os.path.join(d, "..", "stages")):
        return os.path.dirname(d)
    return default


def read_export(out, stage):
    if not isinstance(stage, str):
        return None
    p = os.path.join(out, "stages", stage, "placements.json")
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)
