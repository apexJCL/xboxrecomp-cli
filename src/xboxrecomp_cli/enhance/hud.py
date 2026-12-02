"""xbr enhance hud: the HUD texture pack from the owner's own dump.

Reads game.toml's [enhance.hud] (manifest.py: the archives, the entry
name patterns, the default scale and the font atlas's rows), decodes the
selected DXT textures, hashes each data block as the runtime hashes the
guest texture, upscales them with the integer xBR kernel in parallel
processes (one texture per task, so the result is the same whatever the
job count), re-renders the Latin atlas from a font (--font, else the
font game.toml names when this host has it installed), and
writes <out>/hud.pack and <out>/hud-pack.toml. The dump is read, never
written; the output goes under dist/ by default, which is gitignored.

Each entry has a kind the runtime can switch off on its own: the font
atlas is FONT; baked text is TEXT, which is every entry of a language's
archives ([enhance.hud] languages, only the languages picked with
--language are read) and every entry the [enhance.hud] text patterns
name; the rest is art. Text is built at TEXT_SCALE in BC3 (a quarter of
the bytes, and the sources are DXT already), art and the atlas at the
scale given, raw. The MIX container alone does not make an entry text:
the game keeps pictures in .mix files too.
"""

import collections
import concurrent.futures
import fnmatch
import hashlib
import os
import struct
import time

from .. import host, resources
from ..host import CliError
from . import atlas, bc3, dds, font, imported, pack, scaler, sources, texhash, xpr

# Its duration in build-logs/timings.json, for package's plan estimate.
TIMING_LABEL = "enhance hud"

# Baked text: 2x is sharp at the native 640x480 layout's sizes up to 4K
# and a quarter of 4x's bytes; BC3 quarters it again.
TEXT_SCALE = 2
TEXT_BC3 = True


def font_hint(name):
    if name:
        return (
            "no font: the atlas is upscaled like every other texture. For real\n"
            "  glyphs, install %s (game.toml [enhance.hud] font; this host's font\n"
            "  folders were searched) or point --font at its .ttf or .ttc file" % name
        )
    return (
        "no font: the atlas is upscaled like every other texture. For real\n"
        "  glyphs, point --font at a TrueType file or an installed font's full name"
    )


def resolve_font(arg, name):
    """(path, face name) of the font to draw: --font as a file, else --font
    or game.toml's font as an installed font's full name; (None, name)."""
    if arg and os.path.isfile(arg):
        return arg, name
    want = arg or name
    if not want:
        return None, ""
    path = font.find(want)
    if path is None and arg:
        raise CliError("--font %s: no such file, and no installed font has that full name" % arg)
    return path, want


def configure(p):
    p.add_argument(
        "--scale", type=int, choices=(2, 3, 4), help="upscale factor (default: game.toml's)"
    )
    p.add_argument("--out", help="output directory (default dist/enhance/hud/)")
    p.add_argument(
        "--font",
        help="a TrueType file (.ttf, .ttc) or an installed font's full name for the "
        "Latin atlas (default: game.toml's [enhance.hud] font, if installed)",
    )
    resources.add_jobs(
        p,
        "processes for the upscale (default: as many as the free memory and the cores allow)",
    )
    resources.add_flag(p)
    p.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="PATTERN",
        help="narrow the set to entries matching this pattern (repeatable)",
    )
    p.add_argument(
        "--language",
        action="append",
        default=[],
        metavar="LANG",
        help="a language of game.toml's [enhance.hud] languages to build the text of "
        "(repeatable; default: the first listed)",
    )
    p.add_argument(
        "--list", action="store_true", help="print the set and its hashes, write nothing"
    )
    p.add_argument(
        "--import",
        dest="import_dir",
        metavar="DIR",
        help="make the pack from this folder's <hash>.png files, each at its own size "
        "(default output dist/enhance/import/; no [enhance.hud] needed). A folder "
        "enhance textures unpack wrote is repacked whole, to dist/enhance/repack/",
    )
    p.add_argument(
        "--from-dumps",
        action="append",
        default=[],
        metavar="DIR",
        help="a directory a run wrote with RECOMP_DEBUG=tex_dump=DIR (repeatable): its "
        "textures upscaled into a pack; with --import, what the PNGs are checked against",
    )
    p.add_argument(
        "--misses",
        action="append",
        default=[],
        metavar="LOG",
        help="with --from-dumps: only the textures this RECOMP_TRACE=tex_pack log missed "
        "(repeatable)",
    )
    p.add_argument(
        "--mips",
        choices=("auto", "full", "none"),
        default="auto",
        help="with --import or --from-dumps: a new mip chain from the entry's level 0 for "
        "a guest with mips or an unknown guest (auto), for every entry (full), or for none",
    )


def hud_config():
    G = host.g()
    cfg = G.m.get("enhance", {}).get("hud")
    if not cfg or not cfg.get("archives") or not cfg.get("textures"):
        raise CliError(
            "game.toml has no [enhance.hud] table with archives and textures: this game "
            "names no HUD set (docs/manifest.md)"
        )
    return cfg


def _match(path, patterns):
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def languages(cfg, picked=()):
    """The language names to build, checked against game.toml's table:
    `picked` (--language), else the first one listed, else none."""
    table = cfg.get("languages", {})
    for lang in picked:
        if lang not in table:
            raise CliError(
                "--language %s: game.toml [enhance.hud] languages has %s"
                % (lang, ", ".join(table) or "none")
            )
    if picked:
        return list(dict.fromkeys(picked))
    return list(table)[:1]


def archive_languages(cfg):
    """{archive: language} of every language's archives."""
    return {a: lang for lang, arcs in cfg.get("languages", {}).items() for a in arcs}


def archives(cfg, langs):
    """The archives to read: game.toml's archives that belong to no
    language, then those of the languages picked, each once."""
    by = archive_languages(cfg)
    names = [a for a in cfg["archives"] if a not in by]
    for lang in langs:
        names += cfg["languages"][lang]
    return list(dict.fromkeys(names))


def select(game_files, cfg, only=(), langs=None, repo=None):
    """[(archive, entry)] of the set, in archive and index order. repo: the
    game's root, where a hook source's script is (default the game's)."""
    patterns = [p.lower().replace("\\", "/") for p in cfg["textures"]]
    exclude = [p.lower().replace("\\", "/") for p in cfg.get("exclude", [])]
    only = [p.lower().replace("\\", "/") for p in only]
    out = []
    names = archives(cfg, languages(cfg) if langs is None else langs)
    repo = repo or host.g().root
    for name in names:
        try:
            arc = sources.open_source(game_files, name, cfg, repo)
        except (OSError, sources.SourceError) as e:
            raise CliError("%s: %s" % (sources.label(game_files, name, cfg), e)) from e
        for e in arc.entries:
            if not _match(e.path, patterns) or _match(e.path, exclude):
                continue
            if only and not (_match(e.path, only) or _match(os.path.basename(e.path), only)):
                continue
            out.append((arc, e))
    return out


class Item:
    __slots__ = ("archive", "entry", "sub", "dds", "hash", "rgba", "note", "kind", "language")

    def __init__(self, archive, entry, sub=""):
        self.archive = archive
        self.entry = entry
        self.sub = sub  # the texture's name inside a .mix, else ""
        self.dds = None
        self.hash = 0
        self.rgba = None
        self.note = ""
        self.kind = pack.KIND_ART
        self.language = ""

    @property
    def label(self):
        # entry.path is lower-cased for matching; the label follows it.
        return self.entry.path + ("/" + self.sub.lower() if self.sub else "")

    @property
    def name(self):
        return "%s:%s" % (self.archive.name, self.entry.name) + ("/" + self.sub if self.sub else "")


def assign_kinds(items, cfg):
    """Each item's kind and language (see the module doc)."""
    font_atlas = cfg.get("font_atlas", "").lower().replace("\\", "/")
    text = [p.lower().replace("\\", "/") for p in cfg.get("text", [])]
    by = archive_languages(cfg)
    for it in items:
        it.language = by.get(it.archive.name, "") if it.archive else ""
        if font_atlas and it.entry.path == font_atlas and not it.sub:
            it.kind = pack.KIND_FONT
        elif it.language or _match(it.label, text):
            it.kind = pack.KIND_TEXT
        else:
            it.kind = pack.KIND_ART
    return items


def policy(it, art_scale):
    """(scale, bc3) of an item's kind."""
    if it.kind == pack.KIND_TEXT:
        return TEXT_SCALE, TEXT_BC3
    return art_scale, False


def _pow2(n):
    return n > 0 and n & (n - 1) == 0


def _check(it, d, max_texels, pow2=False):
    """Set it.dds and it.hash, or it.note with why the texture is left out."""
    if not d.dxt:
        it.note = "skipped: not DXT (%s)" % (d.fourcc.decode("latin-1") or "uncompressed")
    elif d.levels != 1:
        it.note = "skipped: %d mip levels" % d.levels
    elif pow2 and not (_pow2(d.width) and _pow2(d.height)):
        # The engine resizes it before upload: the guest copy never hashes
        # like the file.
        it.note = "skipped: %dx%d is not a power of two (pow2)" % (d.width, d.height)
    elif max_texels and d.width * d.height > max_texels:
        it.note = "skipped: %dx%d is over max_texels %d" % (d.width, d.height, max_texels)
    else:
        it.dds = d
        it.hash = texhash.tex_hash(d.data)


def load_items(selected, max_texels=0, pow2=False):
    items = []
    for arc, e in selected:
        try:
            data = arc.read(e)
            if xpr.is_mix(data):
                # Pre-rendered text: one texture per name in the MIX.
                for sub, d, note in xpr.parse_mix(data):
                    it = Item(arc, e, sub)
                    if d is None:
                        it.note = note
                    else:
                        _check(it, d, max_texels, pow2)
                    items.append(it)
                continue
            d = dds.parse(data)
        except (sources.SourceError, dds.DdsError, xpr.XprError) as ex:
            it = Item(arc, e)
            it.note = "skipped: %s" % ex
            items.append(it)
            continue
        it = Item(arc, e)
        _check(it, d, max_texels, pow2)
        items.append(it)
    return items


def dedupe(usable, font_atlas=""):
    """One item per hash: the pack's index holds each hash once. The same
    texture in two archives is kept once (the font atlas, if it is one of
    them) and said; two different textures with one hash are refused."""
    kept = {}
    for it in usable:
        prev = kept.get(it.hash)
        if prev is None:
            kept[it.hash] = it
            continue
        a, b = prev.dds, it.dds
        if (a.width, a.height, a.data) != (b.width, b.height, b.data):
            raise CliError(
                "%s and %s hash alike (%016X) but differ; a pack holds one texture per hash"
                % (prev.label, it.label, it.hash)
            )
        keep, drop = prev, it
        if font_atlas and it.entry.path == font_atlas:
            keep, drop = it, prev
            kept[it.hash] = it
        host.say("%s: same texels as %s, one copy kept" % (drop.label, keep.label))
    return list(kept.values())


def _scale_task(args):
    w, h, rgba, s = args
    return scaler.scale(w, h, rgba, s)


def _pool_task(args):
    """A worker's result and its own peak so far, for the sizing of the
    next run (resources.hud_jobs)."""
    return _scale_task(args), resources.self_peak()


def upscale_all(items, s, jobs):
    """Yield each item's rgba at its scale (s: one for all, or one per
    item), in item order whatever the job count. Each item is decoded (its
    guest rgba in it.rgba) only when its task is sent, and at most two
    tasks per worker are in flight, so the parent holds a window of
    results, never the whole set. jobs 0: as many workers as the free
    memory holds (resources.hud_jobs)."""
    scales = s if isinstance(s, (list, tuple)) else [s] * len(items)

    def task(i):
        it = items[i]
        w, h, rgba = dds.decode(it.dds)
        it.rgba = (w, h, rgba)
        return (w, h, rgba, scales[i])

    n = len(items)
    if not jobs and n > 1:
        jobs = resources.hud_jobs(n)
    if jobs == 1 or n <= 1:
        for i in range(n):
            yield _scale_task(task(i))
        return
    peaks = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as ex:
        pending = collections.deque()
        nxt = 0
        while nxt < n or pending:
            while nxt < n and len(pending) < 2 * jobs:
                pending.append(ex.submit(_pool_task, task(nxt)))
                nxt += 1
            r, p = pending.popleft().result()
            if p:
                peaks.append(p)
            yield r
    if peaks:
        resources.record("hud:worker", max(peaks), jobs)


def render_font(it, up, cfg, font_path, face, s):
    """The atlas item's rgba with the font's glyphs; (rgba, glyphs, info)."""
    try:
        f = font.load(font_path, face)
    except (OSError, font.FontError, struct.error) as e:
        raise CliError("font %s: %s" % (font_path, e)) from e
    try:
        rgba, n, notes = atlas.render(
            it.rgba,
            cfg["font_rows"],
            f,
            s,
            up,
            cfg.get("font_margin") or None,
            cfg.get("font_stretch", 0),
            cfg.get("font_full_height", ""),
            cfg.get("font_gap"),
        )
    except atlas.AtlasError as e:
        raise CliError("%s: %s (game.toml [enhance.hud] font_rows)" % (it.entry.path, e)) from e
    for note in notes:
        host.say("  %s" % note)
    with open(font_path, "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()
    info = {"name": os.path.basename(font_path), "sha256": sha}
    if f.name:
        info["face"] = f.name
    return rgba, n, info


def _upscale_into(usable, plans, s, a, cfg, font_path, face, spill):
    """(entries, font info or None): the pack's entries, each payload in
    the spill file. The guest rgba of each item is dropped once its entry
    is made; the font atlas keeps its own."""
    font_info = None
    ups = upscale_all(usable, [p[0] for p in plans], a.jobs)
    entries = []
    for it, up, (si, want_bc3) in zip(usable, ups, plans):
        w, h, _ = it.rgba
        rgba = up
        source = "xbr"
        if it.kind == pack.KIND_FONT and font_path:
            rgba, n, font_info = render_font(it, up, cfg, font_path, face, si)
            source = "font (%d glyphs)" % n
            host.say(
                "%s: %d glyphs rendered from %s"
                % (it.entry.path, n, font_info.get("face") or font_info["name"])
            )
        uw, uh = w * si, h * si
        # The runtime takes BC3 in whole blocks only.
        use_bc3 = want_bc3 and uw % 4 == 0 and uh % 4 == 0
        if want_bc3 and not use_bc3:
            host.say("%s: %dx%d is not whole BC3 blocks, kept raw" % (it.label, uw, uh))
        texels = bc3.encode(uw, uh, rgba) if use_bc3 else pack.rgba_to_argb(rgba)
        e = pack.PackEntry(
            it.hash,
            uw,
            uh,
            None,
            name=it.name,
            source=source,
            guest=(w, h),
            kind=it.kind,
            bc3=use_bc3,
        )
        spill.add(e, texels)
        entries.append(e)
        if it.kind != pack.KIND_FONT:
            it.rgba = None
    return entries, font_info


def run(a):
    from .. import __version__

    # package's remake passes a namespace of its own, with none of these.
    if imported.wanted(a):
        return imported.run(a)
    G = host.g()
    cfg = hud_config()
    s = a.scale or cfg["scale"]
    out_dir = os.path.abspath(a.out) if a.out else os.path.join(G.dist, "enhance", "hud")
    host.require(G.xbe, "enhance hud")
    t0 = time.time()
    langs = languages(cfg, getattr(a, "language", []))
    for lang, arcs in cfg.get("languages", {}).items():
        if lang not in langs:
            host.say("language %s (%s): not picked, its text is left out" % (lang, ", ".join(arcs)))
    st = rec = None
    # package's remake of a kept pack (D4) writes into a folder of its own
    # and records nothing: the stage stays the player's own pack's.
    record = not getattr(a, "no_record", False)
    if not a.list and record:
        st, rec = hud_record(a, cfg, s, langs, out_dir)
        why = st.check("hud", *rec)
        if not why:
            host.say(
                "%s is current (same game files, settings and CLI): kept"
                % G.rel(os.path.join(out_dir, "hud.pack"))
            )
            return 0
        resources.check_disk([resources.hud_need(out_dir)], getattr(a, "ignore_disk_space", False))
        st.begin("hud")
    items = load_items(
        select(G.game_files, cfg, a.only, langs), cfg["max_texels"], cfg.get("pow2", False)
    )
    assign_kinds(items, cfg)
    usable = [it for it in items if it.dds]
    if a.list:
        for it in items:
            kind = pack.KINDS[it.kind] + ("/" + it.language if it.language else "")
            if it.dds:
                host.say(
                    "%016X  %-40s %-7s %s %dx%d"
                    % (
                        it.hash,
                        it.label,
                        kind,
                        it.dds.fourcc.decode(),
                        it.dds.width,
                        it.dds.height,
                    )
                )
            else:
                host.say("%16s  %-40s %-7s %s" % ("-", it.label, kind, it.note))
        counts = [sum(1 for it in usable if it.kind == k) for k in range(len(pack.KINDS))]
        host.say(
            "%d entries, %d usable (%s)"
            % (
                len(items),
                len(usable),
                ", ".join("%d %s" % (n, k) for n, k in zip(counts, pack.KINDS)),
            )
        )
        return 0
    if not usable:
        raise CliError("no DXT texture matched [enhance.hud] textures in %s" % G.game_files)
    for it in items:
        if it.note:
            host.say("%s: %s" % (it.label, it.note))
    font_atlas = cfg.get("font_atlas", "").lower().replace("\\", "/")
    usable = dedupe(usable, font_atlas)
    font_path, face = resolve_font(a.font, cfg.get("font", ""))
    if font_path is None:
        host.say(font_hint(face))
    elif not a.font or not os.path.isfile(a.font):
        host.say("font: %s, %s" % (face, font_path))
    plans = [policy(it, s) for it in usable]
    n_text = sum(1 for it in usable if it.kind == pack.KIND_TEXT)
    host.say(
        "upscaling %d textures (%s): art and font %dx, %d text %dx%s..."
        % (len(usable), scaler.KERNEL, s, n_text, TEXT_SCALE, " BC3" if TEXT_BC3 else "")
    )
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "hud.pack")
    # Each payload goes to the spill file as it is made; only the entries'
    # metadata stays here (a 4x art set of 39 M guest texels is 2.5 GB).
    spill = pack.Spill(path + ".payload.tmp")
    try:
        entries, font_info = _upscale_into(usable, plans, s, a, cfg, font_path, face, spill)
        spill.close()
        text_scale = TEXT_SCALE if n_text else 0
        sha = pack.write(path, entries, s, text_scale, spill=spill.path)
    finally:
        spill.discard()
    # The pack names the dump the game runs: a variant's patched bytes.
    from .. import fingerprint

    fingerprint.ensure()
    with open(G.xbe, "rb") as f:
        xbe_sha = hashlib.sha256(f.read()).hexdigest()
    with open(os.path.join(out_dir, "hud-pack.toml"), "w", encoding="utf-8", newline="\n") as f:
        f.write(
            pack.manifest_text(
                entries,
                s,
                scaler.KERNEL,
                "xboxrecomp-cli " + __version__,
                xbe_sha,
                font_info,
                text_scale,
                langs,
                made={
                    "pack_sha256": sha,
                    "only": list(a.only or ()),
                    "config": config_digest(cfg),
                },
            )
        )
    stats = pack.kind_stats(entries)
    host.say(
        "wrote %s: %d entries (%s), %.1f MB, sha256 %s, %.0f s"
        % (
            G.rel(path),
            len(entries),
            ", ".join("%d %s" % (stats[k][0], k) for k in pack.KINDS),
            os.path.getsize(path) / 1e6,
            sha[:12],
            time.time() - t0,
        )
    )
    host.say("the pack is made from your game files: keep it private (see hud-pack.toml beside it)")
    if record:
        st.record(
            "hud", rec[0], rec[1], [path, os.path.join(out_dir, "hud-pack.toml")], upstream=rec[2]
        )
    host.progress_lib().save_timing(G.logs, TIMING_LABEL, time.time() - t0)
    return 0


# Keys added after the first packs, with their defaults. A key at its
# default is left out of the digest, so a table that does not use it
# digests as it did before the key existed: a kept pack is not remade, nor
# reported changed by package, over a CLI update.
LATER_DEFAULTS = {"source": "ipk", "hook": "", "exclude": [], "pow2": False, "font_gap": None}


def config_digest(cfg):
    """The [enhance.hud] table's digest: a pack is made again the same only
    while it is unchanged."""
    from .. import buildstate

    return buildstate.digest(
        {k: v for k, v in cfg.items() if k not in LATER_DEFAULTS or v != LATER_DEFAULTS[k]}
    )


def hud_record(a, cfg, scale, langs, out_dir, st=None, imp=None):
    """(state, (key, inputs, upstream)) of the pack this run would make: the
    set and its settings, the font, the XBE, the CLI's code, and
    game_files/ by its import key (a new dump, or an edited archive,
    remakes the pack). st and imp: package's plan passes its read-only
    state and the import key it computed, so nothing is recorded."""
    from .. import buildstate
    from ..package import incr, plib

    G = host.g()
    lib = plib()
    st = st or buildstate.State(G.root)
    font_arg = a.font or cfg.get("font", "")
    inputs = {
        "config": config_digest(cfg),
        "scale": scale,
        "languages": list(langs),
        "only": list(a.only or ()),
        "font": incr._sha(font_arg) if font_arg and os.path.isfile(font_arg) else font_arg,
        "xbe": incr._sha(G.xbe),
        "out": st._store_path(out_dir),
        "cli": incr.tree_input(incr.cli_dir.source_dir(), lib),
    }
    if cfg.get("source", "ipk") == "hook":
        # The hook is code that picks the bytes: an edit remakes the pack.
        inputs["source"] = "hook"
        try:
            inputs["hook"] = incr._sha(sources.hook_path(G.root, cfg["hook"]))
        except sources.SourceError as e:
            raise CliError(str(e)) from e
    if imp is None:
        imp = incr.record_import(st, lib)
    up = {"import": imp}
    return st, (buildstate.stage_key(inputs, up), inputs, up)
