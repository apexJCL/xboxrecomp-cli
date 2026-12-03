"""A texture pack opened up for editing, and put back together:

  enhance textures unpack PACK  each entry's level 0 as <hash>.png at the
                                pack's own size, and an index.json
  enhance textures repack DIR   the whole pack again, with the PNG files
                                that changed re-encoded (enhance hud --import
                                DIR does the same on such a folder)

So an owner customises the pack `enhance textures build` made without losing
it: the unchanged entries are copied from the pack byte for byte, and an
untouched folder repacks to the same file.

  enhance textures repack DIR --edits
                                only the edited entries, as an edit pack the
                                runtime layers over the pack (textures.edits,
                                toolkit docs/formats/texture-pack.md): a few
                                MB per round of edits, the pack left as it is

The index records, per entry, everything the pack's index holds (size, levels,
encoding, kind, detile and mip-blend marks) and three digests: of the payload,
which the copy checks so a pack changed since is never mixed in; of the PNG
file as written, so an untouched file costs no decode; and of its decoded
texels, so a file an editor saved again unchanged still counts as untouched.

An entry with no PNG is carried: copied as it is. A recolour entry is one
(its texels are palette index pairs, no picture to edit), and so is every
entry --only left out. A pack holds no cube map: the runtime looks none up.

An edited entry keeps its kind and marks. Its encoding stays, unless BC1
would drop the alpha the edit added (then BC3) or the new size is not whole
blocks (then raw). A full chain stays full at the new size; a shorter one
keeps its smallest level's size; one level stays one. The levels below 0 come
from the edit, by mips.down2: weighted by alpha, or straight with the colour
under alpha 0 kept in BC3 when that colour is an image (alpha.colour_defined),
as build makes them. Painted levels are not read.
"""

import fnmatch
import hashlib
import json
import os
import time
import tomllib

from .. import host, resources
from ..host import CliError
from . import alpha, dds, imported, mips, pack, png
from .sources.dump import HASH_NAME

INDEX = imported.INDEX
SCHEMA = 1
KIND = "unpacked"
ENCODINGS = ("raw", "bc1", "bc3")
FOURCC = {"bc1": b"DXT1", "bc3": b"DXT5"}
# Payload digests read this much at a time: a whole-game entry can be big.
CHUNK = 1 << 20


# ---- the index ------------------------------------------------------------------


def _encode_of(flags):
    return "bc3" if flags & pack.FLAG_BC3 else "bc1" if flags & pack.FLAG_BC1 else "raw"


def _flags_of(row):
    enc = row["encode"]
    return (
        pack.ALL_KINDS.index(row["kind"])
        | (pack.FLAG_BC3 if enc == "bc3" else 0)
        | (pack.FLAG_BC1 if enc == "bc1" else 0)
        | (pack.FLAG_DETILE_HEX if row.get("detile") else 0)
        | (pack.FLAG_RECOLOUR if row.get("recolour") else 0)
        | (pack.FLAG_MIP_BLEND if row.get("mip_blend") else 0)
    )


def read_index(directory):
    """The unpack index of this folder, or None when it has none (export's
    index, or no index at all)."""
    path = os.path.join(directory, INDEX)
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise CliError("%s: %s" % (path, e)) from e
    if not isinstance(doc, dict) or KIND not in doc:
        return None
    if doc.get("schema") != SCHEMA or not isinstance(doc.get("entries"), dict):
        raise CliError("%s: an unpack index of another schema than %d" % (path, SCHEMA))
    for h, row in doc["entries"].items():
        if not HASH_NAME.match(h) or not _row_ok(row):
            raise CliError("%s: entry %s is not as unpack wrote it" % (path, h))
    return doc


def _row_ok(row):
    if not isinstance(row, dict):
        return False
    ints = all(
        isinstance(row.get(k), int) and not isinstance(row.get(k), bool) and row[k] > 0
        for k in ("width", "height", "levels", "bytes")
    )
    return (
        ints
        and isinstance(row.get("offset"), int)
        and row.get("encode") in ENCODINGS
        and row.get("kind") in pack.ALL_KINDS
        and isinstance(row.get("payload_sha256"), str)
    )


def is_unpacked(directory):
    return read_index(directory) is not None


def _save_index(out_dir, doc):
    tmp = os.path.join(out_dir, INDEX + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, os.path.join(out_dir, INDEX))


def _record_of(pack_path):
    """{hash: (guest, name)} from the record build or hud wrote beside the
    pack, for the index only: the pack's own sizes are what count."""
    out = {}
    for name in ("textures-pack.toml", "hud-pack.toml"):
        p = os.path.join(os.path.dirname(pack_path), name)
        try:
            with open(p, "rb") as f:
                doc = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
            continue
        for e in doc.get("entry", []):
            try:
                g = [int(x) for x in e.get("guest", (0, 0))]
                out[str(e["hash"]).upper()] = (g if len(g) == 2 and all(g) else None, e.get("name"))
            except (KeyError, TypeError, ValueError):
                continue
    return out


# ---- unpack -----------------------------------------------------------------------


def _level0(path, off, w, h, enc):
    """(w, h, rgba) of an entry's level 0 in the pack at path."""
    n = pack.payload_bytes(
        w, h, 1, pack.FLAG_BC3 if enc == "bc3" else pack.FLAG_BC1 if enc == "bc1" else 0
    )
    with open(path, "rb") as f:
        f.seek(off)
        data = f.read(n)
    if len(data) != n:
        raise ValueError("the pack ends inside level 0")
    if enc == "raw":
        # The swap is its own inverse: B, G, R, A to R, G, B, A.
        return pack.rgba_to_argb(data)
    return dds.decode_level(FOURCC[enc], w, h, data)


def _payload_sha(path, off, n):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        f.seek(off)
        while n:
            b = f.read(min(n, CHUNK))
            if not b:
                raise ValueError("the pack ends inside the payload")
            h.update(b)
            n -= len(b)
    return h.hexdigest()


def _unpack_one(task):
    """(payload sha256, PNG file sha256, texels sha256, problem). In a worker
    process; a PNG is written only when `out` names one."""
    path, off, n, w, h, enc, out = task
    try:
        sha = _payload_sha(path, off, n)
        if not out:
            return sha, "", "", ""
        rgba = _level0(path, off, w, h, enc)
        data = png.encode(w, h, rgba)
        tmp = out + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, out)
        return sha, hashlib.sha256(data).hexdigest(), hashlib.sha256(rgba).hexdigest(), ""
    except (OSError, ValueError, png.PngError) as e:
        return "", "", "", str(e)


def _matches(h, only):
    return not only or any(fnmatch.fnmatchcase(h, p.upper()) for p in only)


def _why_carried(flags):
    if flags & pack.FLAG_RECOLOUR:
        return "recolour"
    return ""


def run_unpack(a):
    G = host.g()
    t0 = time.time()
    src = os.path.abspath(a.pack)
    try:
        version, scale, text_scale, classes, rows = pack.read_index(src)
    except OSError as e:
        raise CliError("%s: %s" % (a.pack, e)) from e
    except ValueError as e:
        raise CliError("%s: not a texture pack this CLI reads: %s" % (a.pack, e)) from e
    record = _record_of(src)
    entries = {}
    for h, w, ht, levels, flags, off in rows:
        name = "%016X" % h
        guest, label = record.get(name, (None, None))
        row = {
            "width": w,
            "height": ht,
            "levels": levels,
            "encode": _encode_of(flags),
            "kind": pack.ALL_KINDS[flags & pack.KIND_MASK],
            "offset": off,
            "bytes": pack.payload_bytes(w, ht, levels, flags),
            "full_chain": levels == imported.chain_length(w, ht),
        }
        for key, bit in (
            ("detile", pack.FLAG_DETILE_HEX),
            ("recolour", pack.FLAG_RECOLOUR),
            ("mip_blend", pack.FLAG_MIP_BLEND),
        ):
            if flags & bit:
                row[key] = True
        if guest:
            row["guest"] = guest
        if label:
            row["name"] = label
        why = _why_carried(flags) or ("" if _matches(name, a.only) else "only")
        if why:
            row["carried"] = why
        entries[name] = row
    if a.list:
        for name, row in entries.items():
            host.say(
                "%s  %dx%d x%d %s %s%s"
                % (
                    name,
                    row["width"],
                    row["height"],
                    row["levels"],
                    row["encode"],
                    row["kind"],
                    "  carried (%s)" % row["carried"] if row.get("carried") else "",
                )
            )
        _say_counts(entries)
        return 0
    out_dir = os.path.abspath(a.out) if a.out else os.path.join(G.dist, "enhance", "unpack")
    old = read_index(out_dir) if os.path.isdir(out_dir) else None
    if old is None and os.path.exists(os.path.join(out_dir, INDEX)):
        raise CliError(
            "%s holds another tool's %s: unpack into a folder of its own" % (G.rel(out_dir), INDEX)
        )
    if old is not None:
        _same_pack(old, entries, src, a.jobs, G.rel(out_dir))
    need = sum(r["width"] * r["height"] * 4 for r in entries.values() if not r.get("carried"))
    resources.check_disk(
        [resources.Need("enhance textures unpack", out_dir, need, "the PNG files")],
        a.ignore_disk_space,
    )
    os.makedirs(out_dir, exist_ok=True)
    tasks, kept = [], 0
    for name, row in entries.items():
        if row.get("carried") == "only" and os.path.exists(os.path.join(out_dir, name + ".png")):
            # Unpacked by an earlier run: still the owner's to edit.
            del row["carried"]
        out = "" if row.get("carried") else os.path.join(out_dir, name + ".png")
        if out and os.path.exists(out):
            # A second unpack, a wider --only, must never undo an edit.
            out = ""
            kept += 1
        tasks.append(
            (src, row["offset"], row["bytes"], row["width"], row["height"], row["encode"], out)
        )
    problems = []
    for (name, row), t, r in zip(
        entries.items(), tasks, imported._results(_unpack_one, tasks, a.jobs)
    ):
        sha, png_sha, texels_sha, problem = r
        if problem:
            problems.append("%s: %s" % (name, problem))
            continue
        row["payload_sha256"] = sha
        prev = (old or {}).get("entries", {}).get(name)
        if t[-1]:
            row["png_sha256"], row["texels_sha256"] = png_sha, texels_sha
        elif prev and prev.get("payload_sha256") == sha and not row.get("carried"):
            for k in ("png_sha256", "texels_sha256"):
                if prev.get(k):
                    row[k] = prev[k]
    if problems:
        raise CliError("\n  ".join(["%d entries cannot be read:" % len(problems)] + problems))
    _fill_baselines(entries, src)
    doc = {
        "schema": SCHEMA,
        KIND: {
            "pack": src,
            "name": os.path.basename(src),
            "size": os.path.getsize(src),
            "version": version,
            "scale": scale,
            "text_scale": text_scale,
            "classes": classes,
        },
        "entries": entries,
    }
    _save_index(out_dir, doc)
    wrote = sum(1 for t in tasks if t[-1])
    host.say(
        "wrote %d PNG files to %s (level 0 of each, at the pack's size), %.0f s"
        % (wrote, G.rel(out_dir), time.time() - t0)
    )
    if kept:
        host.say("%d were there already and are left as they are" % kept)
    _say_counts(entries)
    host.say(
        "edit the ones you want, at any size of the same aspect, then: enhance textures repack %s"
        % G.rel(out_dir)
    )
    host.say("they are your game's textures: keep them private")
    return 0


_SHAPE = ("width", "height", "levels", "encode", "kind", "offset", "bytes")


def _same_pack(old, entries, src, jobs, where):
    """Refuses a folder that holds another pack's unpack, before any PNG is
    written: a PNG of this pack in it (one the other's owner deleted) would
    pass for an edit at that pack's next repack. Rows first, then payloads."""
    refuse = CliError(
        "%s holds the unpack of another pack: unpack into a folder of its own" % where
    )
    theirs = old["entries"]
    if set(theirs) != set(entries) or any(
        tuple(r[k] for k in _SHAPE) != tuple(theirs[h].get(k) for k in _SHAPE)
        or _flags_of(r) != _flags_of(theirs[h])
        for h, r in entries.items()
    ):
        raise refuse
    names = sorted(entries)
    tasks = [(src, entries[h]["offset"], entries[h]["bytes"], 0, 0, "", "") for h in names]
    for h, (sha, _p, _t, problem) in zip(names, imported._results(_unpack_one, tasks, jobs)):
        if problem:
            raise CliError("%s: %s" % (h, problem))
        if sha != theirs[h]["payload_sha256"]:
            raise refuse


def _fill_baselines(entries, src):
    """A PNG kept from before with no record left (a lost index): its
    baseline is the pack's own texels, never the file's, so an edit stays one."""
    for row in entries.values():
        if row.get("carried") or row.get("texels_sha256"):
            continue
        try:
            rgba = _level0(src, row["offset"], row["width"], row["height"], row["encode"])
        except (OSError, ValueError):
            continue
        row["texels_sha256"] = hashlib.sha256(rgba).hexdigest()


def _say_counts(entries):
    carried = {}
    for row in entries.values():
        why = row.get("carried")
        if why:
            carried[why] = carried.get(why, 0) + 1
    n = len(entries) - sum(carried.values())
    host.say("%d entries to edit, %d carried as they are" % (n, sum(carried.values())))
    if carried.get("recolour"):
        host.say(
            "  %d recolour entries: palette indices, not a picture; repack copies them"
            % carried["recolour"]
        )
    if carried.get("only"):
        host.say("  %d left out by --only; repack copies them" % carried["only"])


# ---- repack ---------------------------------------------------------------------


def levels_after(row, w, h):
    """The level count of an edit at w x h: one stays one, a full chain stays
    full, a shorter one keeps its smallest level's size."""
    if row["levels"] == 1:
        return 1
    full = imported.chain_length(w, h)
    if row.get("full_chain"):
        return full
    lw, lh = pack.level_sizes(row["width"], row["height"], row["levels"])[-1]
    n = 1
    while n < full and (w > lw or h > lh):
        w, h = max(1, w // 2), max(1, h // 2)
        n += 1
    return n


def _encode(row, w, h, rgba):
    """(levels, payload, encoding, note) of an edited level 0."""
    enc, note = row["encode"], ""
    if enc == "bc1" and png.has_alpha(rgba):
        enc, note = "bc3", "uses alpha now, so BC3 instead of BC1"
    if enc != "raw" and (w % 4 or h % 4):
        enc, note = "raw", "%dx%d is not whole blocks, kept raw" % (w, h)
    levels = levels_after(row, w, h)
    # As build: a colour under alpha 0 that is an image (Burnout 3's grass
    # verge) is kept by the encoder and averaged straight in the mips.
    keep = alpha.colour_defined(rgba)
    parts = []
    for i in range(levels):
        if i:
            w, h, rgba = mips.down2(w, h, rgba, straight=keep)
        if enc == "bc3":
            from . import bc3

            parts.append(bc3.encode(w, h, rgba, keep_colour=keep))
        elif enc == "bc1":
            from . import bc1

            parts.append(bc1.encode(w, h, rgba))
        else:
            parts.append(pack.rgba_to_argb(rgba))
    return levels, b"".join(parts), enc, note


def _repack_one(task):
    """(state, w, h, levels, payload, encoding, note, problem); state is
    "kept" or "edited". In a worker process."""
    name, path, row, only_check = task
    if not os.path.exists(path):
        return "kept", 0, 0, 0, None, "", "", ""
    try:
        if row.get("png_sha256") and host.sha256_path(path) == row["png_sha256"]:
            return "kept", 0, 0, 0, None, "", "", ""
        w, h = png.size(path)
        if w > imported.MAX_DIM or h > imported.MAX_DIM:
            why = "%s.png is %dx%d, over the runtime's %d a side" % (name, w, h, imported.MAX_DIM)
            return "", w, h, 0, None, "", "", why
        w, h, rgba = png.read(path)
    except (OSError, png.PngError) as e:
        return "", 0, 0, 0, None, "", "", "%s.png: %s" % (name, e)
    if (w, h) == (row["width"], row["height"]) and hashlib.sha256(rgba).hexdigest() == row.get(
        "texels_sha256"
    ):
        return "kept", w, h, 0, None, "", "", ""
    if w * row["height"] != h * row["width"]:
        return (
            "",
            w,
            h,
            0,
            None,
            "",
            "",
            "%s.png is %dx%d, the entry %dx%d: the runtime compares the aspect exactly and "
            "would ignore it" % (name, w, h, row["width"], row["height"]),
        )
    if only_check:
        return "edited", w, h, levels_after(row, w, h), None, row["encode"], "", ""
    levels, payload, enc, note = _encode(row, w, h, rgba)
    return "edited", w, h, levels, payload, enc, note, ""


def _odd_files(directory, entries):
    """(PNG files of no entry, PNG files of carried entries): both left out."""
    odd, carried = [], []
    for f in sorted(os.listdir(directory)):
        stem, ext = os.path.splitext(f)
        if ext.lower() != ".png":
            continue
        row = entries.get(stem.upper())
        if row is None:
            odd.append(f)
        elif row.get("carried"):
            carried.append(f)
    return odd, carried


def _growth(tasks):
    """What edits at another size may add to the pack, from the PNG headers
    alone: the new chain raw, at most w * h * 4 * 4/3."""
    n = 0
    for _h, path, row, _only in tasks:
        try:
            w, h = png.size(path)
        except (OSError, png.PngError):
            continue
        if (w, h) != (row["width"], row["height"]):
            n += w * h * 16 // 3
    return n


def _edits_need(directory, tasks):
    """What an edit pack may take, from the files changed since the unpack
    (newer than its index.json): each one's chain raw at its new size, or
    its payload at the same size. An estimate for the disk check only: the
    repack itself compares digests."""
    try:
        since = os.path.getmtime(os.path.join(directory, INDEX))
    except OSError:
        since = 0
    n = 0
    for _h, path, row, _only in tasks:
        try:
            if os.path.getmtime(path) <= since:
                continue
            w, h = png.size(path)
        except (OSError, png.PngError):
            continue
        n += row["bytes"] if (w, h) == (row["width"], row["height"]) else w * h * 16 // 3
    return n


def edits_name(name):
    """The edit pack's file name beside the pack's: textures.edits.pack."""
    stem, ext = os.path.splitext(name or "textures.pack")
    return stem + ".edits" + (ext or ".pack")


def _same_head(path, base, count):
    """Whether two packs' header and index are the same bytes."""
    n = pack.HEADER.size + count * pack.ENTRY.size
    with open(path, "rb") as f, open(base, "rb") as g:
        return f.read(n) == g.read(n)


def run_repack(a):
    from .. import __version__

    G = host.g()
    t0 = time.time()
    directory = os.path.abspath(a.dir)
    if not os.path.isdir(directory):
        raise CliError("%s: no such folder" % a.dir)
    doc = read_index(directory)
    if doc is None:
        raise CliError(
            "%s: no index.json that unpack wrote: for a folder export wrote, "
            "use enhance hud --import" % a.dir
        )
    info = doc[KIND]
    base = os.path.abspath(a.base) if getattr(a, "base", None) else info["pack"]
    if not os.path.isfile(base):
        raise CliError(
            "%s: the pack this folder was unpacked from is not there: give it with --base" % base
        )
    try:
        version, scale, text_scale, _classes, rows = pack.read_index(base)
    except (OSError, ValueError) as e:
        raise CliError("%s: %s" % (base, e)) from e
    entries = doc["entries"]
    have = {"%016X" % r[0]: r for r in rows}
    if set(have) != set(entries) or any(
        (have[h][1], have[h][2], have[h][3], have[h][4], have[h][5])
        != (r["width"], r["height"], r["levels"], _flags_of(r), r["offset"])
        for h, r in entries.items()
    ):
        raise CliError("%s is not the pack %s was unpacked from" % (base, a.dir))
    odd, carried = _odd_files(directory, entries)
    if odd:
        host.say(
            "%d PNG files are no entry of the pack, left out (a new texture goes in a pack "
            "of its own, with enhance hud --import): %s" % (len(odd), imported._few(odd))
        )
    if carried:
        host.say(
            "%d PNG files are of entries the pack keeps as they are (recolour, or left out "
            "by --only: unpack again with a wider --only to edit them), left out: %s"
            % (len(carried), imported._few(carried))
        )
    names = [h for h in sorted(entries) if not entries[h].get("carried")]
    tasks = [(h, os.path.join(directory, h + ".png"), entries[h], a.list) for h in names]
    edits_only = bool(getattr(a, "edits", False))
    out_dir = os.path.abspath(a.out) if a.out else os.path.join(G.dist, "enhance", "repack")
    name = info.get("name") or "textures.pack"
    path = os.path.join(out_dir, edits_name(name) if edits_only else name)
    if os.path.abspath(path) == os.path.abspath(base):
        raise CliError("--out %s would write over the pack it reads from" % G.rel(out_dir))
    if not a.list:
        need = (
            2 * _edits_need(directory, tasks)
            if edits_only
            else 2 * (os.path.getsize(base) + _growth(tasks))
        )
        resources.check_disk(
            [
                resources.Need(
                    "enhance textures repack",
                    out_dir,
                    need,
                    "the edit pack" if edits_only else "the pack",
                )
            ],
            a.ignore_disk_space,
        )
        os.makedirs(out_dir, exist_ok=True)
    spill = None if a.list else pack.Spill(path + ".payload.tmp")
    built, problems, notes, edited, missing = [], [], [], [], 0
    try:
        # Streamed: each edit goes to the spill as it comes, never all at once.
        results = zip(names, imported._results(_repack_one, tasks, a.jobs))
        for h in sorted(entries):
            row = entries[h]
            e = pack.PackEntry(
                int(h, 16),
                row["width"],
                row["height"],
                None,
                levels=row["levels"],
                name=h,
                source="pack",
                guest=tuple(row.get("guest") or (0, 0)),
                kind=pack.ALL_KINDS.index(row["kind"]),
                bc3=row["encode"] == "bc3",
                bc1=row["encode"] == "bc1",
                detile=bool(row.get("detile")),
                recolour=bool(row.get("recolour")),
                blend=bool(row.get("mip_blend")),
            )
            if row.get("carried"):
                r = ("kept", 0, 0, 0, None, "", "", "")
            else:
                got, r = next(results)
                assert got == h
            state, w, ht, levels, payload, enc, note, problem = r
            r = None
            if problem:
                problems.append(problem)
                continue
            if not row.get("carried") and not os.path.exists(os.path.join(directory, h + ".png")):
                missing += 1
            if state == "edited":
                edited.append(h)
                if a.list:
                    host.say("%s  edited, %dx%d x%d" % (h, w, ht, levels))
                    continue
                e.width, e.height, e.levels = w, ht, levels
                e.bc3, e.bc1 = enc == "bc3", enc == "bc1"
                if note:
                    notes.append("%s: %s" % (h, note))
                spill.add(e, payload)
                payload = None
            elif edits_only:
                # The runtime takes the base's own entry for every hash the
                # edit pack lacks.
                continue
            else:
                e.spilled = (row["offset"], row["bytes"], row["payload_sha256"])
                e.from_base = True
            built.append(e)
        if problems:
            raise CliError(
                "\n  ".join(["%d PNG files cannot go in the pack:" % len(problems)] + problems)
            )
        if a.list:
            host.say(
                "%d edited, %d as unpacked, %d carried"
                % (len(edited), len(names) - len(edited), len(entries) - len(names))
            )
            return 0
        spill.close()
        if edits_only and not edited:
            host.say("nothing was edited: no edit pack written")
            return 0
        try:
            sha = pack.write(
                path, built, scale, text_scale, spill=spill.path, version=version, base=base
            )
            pack.read_index(path)
        except ValueError as e:
            raise CliError("%s: %s" % (G.rel(path), e)) from e
    finally:
        if spill is not None:
            spill.discard()
    if edits_only:
        return _say_edits(a, G, path, base, built, edited, scale, sha, info, notes, missing, t0)
    _write_record(path, built, edited, scale, sha, info, "xboxrecomp-cli " + __version__)
    for n in notes:
        host.say(n)
    if missing:
        host.say(
            "%d PNG files are gone from the folder: their entries are kept as they were" % missing
        )
    # Every payload was copied and checked against its digest, and they tile
    # the file after the index: the same size and the same header and index
    # make it the same file, with no read of the whole pack.
    same = (
        not edited
        and os.path.getsize(path) == os.path.getsize(base)
        and _same_head(path, base, len(built))
    )
    host.say(
        "wrote %s: %d entries, %d edited, %d as unpacked, %d carried, %.1f MB, sha256 %s, %.0f s"
        % (
            G.rel(path),
            len(built),
            len(edited),
            len(names) - len(edited),
            len(entries) - len(names),
            os.path.getsize(path) / 1e6,
            sha[:12],
            time.time() - t0,
        )
    )
    if same:
        host.say("nothing was edited: the pack is byte for byte the one unpacked")
    kind = "--hud-pack" if os.path.basename(path) == "hud.pack" else "--texture-pack"
    host.say(
        'to use it: textures.pack = "%s" in config.toml, or package %s %s'
        % (path, kind, G.rel(out_dir))
    )
    host.say("the pack is made from your game files: keep it private")
    return 0


def _say_edits(a, G, path, base, built, edited, scale, sha, info, notes, missing, t0):
    from .. import __version__

    _write_record(
        path,
        built,
        edited,
        scale,
        sha,
        info,
        "xboxrecomp-cli " + __version__,
        base=(os.path.basename(base), _head_sha256(base)),
    )
    for n in notes:
        host.say(n)
    if missing:
        host.say(
            "%d PNG files are gone from the folder: the pack keeps their entries as they are"
            % missing
        )
    host.say(
        "wrote %s: an edit pack of %d entries over %s, %.1f MB, sha256 %s, %.0f s"
        % (
            G.rel(path),
            len(built),
            os.path.basename(base),
            os.path.getsize(path) / 1e6,
            sha[:12],
            time.time() - t0,
        )
    )
    host.say(
        'to use it: textures.edits = "%s" in config.toml, beside textures.pack = "%s"'
        % (path, base)
    )
    host.say("the edit pack is made from your game files: keep it private")
    return 0


def _head_sha256(path):
    """The sha256 of a pack's header and index: which base an edit pack was
    made over, without reading a pack of gigabytes."""
    _v, _s, _t, _c, rows = pack.read_index(path)
    with open(path, "rb") as f:
        return hashlib.sha256(f.read(pack.HEADER.size + len(rows) * pack.ENTRY.size)).hexdigest()


def _write_record(path, built, edited, scale, sha, info, tool, base=None):
    """The record beside the pack, in build's file name: what was repacked,
    no path. It has no config key, so package never tries to remake it."""
    hud = os.path.basename(path) in ("hud.pack", edits_name("hud.pack"))
    name = "hud-pack.toml" if hud else "textures-pack.toml"
    if base is not None:
        name = name.replace("-pack.toml", "-edits.toml")
    lines = [
        "# Texture pack record, written by xbr enhance textures repack. The pack is",
        "# made from your own game files: keep it private.",
        "schema = 1",
        'tool = "%s"' % tool,
        "scale = %d" % scale,
        'pack_sha256 = "%s"' % sha,
        "repacked = true",
        "version = %d" % info.get("version", 0),
        "entries = %d" % len(built),
        "edited = [%s]" % ", ".join('"%s"' % h for h in edited),
    ]
    if base is not None:
        # The runtime layers it over whatever pack loads: the record says
        # which one it was made over.
        lines += [
            "edits = true",
            'base = "%s"' % base[0],
            'base_index_sha256 = "%s"' % base[1],
        ]
    lines += [
        "",
    ]
    with open(os.path.join(os.path.dirname(path), name), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))


# ---- enhance hud --import on an unpacked folder ------------------------------------


def from_import(a):
    """`enhance hud --import DIR` where DIR is an unpack: the repack, with the
    import options that mean nothing to it refused rather than ignored."""
    for flag, on in (
        ("--from-dumps", a.from_dumps),
        ("--misses", a.misses),
        ("--only", a.only),
        ("--scale", a.scale),
        ("--font", a.font),
        ("--language", a.language),
        ("--mips", a.mips != "auto"),
    ):
        if on:
            raise CliError(
                "%s: %s is an unpacked pack, repacked whole as it was: %s does not apply"
                % (flag, a.import_dir, flag)
            )
    args = type(a)(**dict(vars(a)))
    args.dir, args.base = a.import_dir, None
    return run_repack(args)
