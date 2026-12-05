"""xbr enhance textures stock: the stock transcode cache, the game's own DXT
textures re-encoded as ASTC for a GPU without BC (a Mali phone).

Such a GPU cannot sample DXT, so the runtime's GLES backend decodes every DXT
texture to RGBA8 on the CPU at its upload: four to eight times the bytes in
video memory and in every sample. The cache holds each texture at its own
size and levels as ASTC blocks, keyed as the HD pack keys a file texture (the
hash of level 0, toolkit texture-pack.md "Level-0 key"; a one-level file's
hash is its full hash), in a version 7 pack (pack.py, FLAG_ASTC). The runtime
loads it from `textures.stock` and uploads a hit's blocks as they are; a miss
is decoded as before. It is the guest's texture in another codec, not a
replacement: no upscale, and the HD pack still answers first.

The encoder is Arm's astcenc, pinned by version and sha256 in
android/pins.json and fetched into third_party/ on first use (or --astcenc
PATH, whose sha256 the record keeps). Each level is decoded from the file's
blocks as the runtime decodes it (dds.decode_level with nv2a rounding),
handed to astcenc as a TGA, and the .astc's header dropped. A texture whose
level 0 the load rebuilds (sides not powers of two) is left out, as the HD
pack leaves it.

Footprints: a mipped texture is the scene's (a world texture drawn at a
distance and filtered), `--astc`; a one-level texture is mostly 2D art,
text and the HUD, drawn texel for texel, `--astc-flat`. Both default to 4x4
(8 bits a texel, the closest to DXT): on the Mali phone the scene's texture
bandwidth was too small a share to move GPU time (BLiNX 1 rd12: 45.2 vs 45.3
ms a flip), while 6x6 sextupled the error for 19% fewer bytes.

What it writes is made from the player's game files: dist/enhance/textures/
textures.stock.xrtp and textures-stock.toml, never published (layout.py
refuses both names in a repository). The cache is in the pack's format but
not named *.pack, so the runtime menu's Pack page, which lists every *.pack
in the textures folder as an HD textures.pack choice, never offers it.
"""

import concurrent.futures
import hashlib
import os
import shutil
import struct
import subprocess
import tempfile
import time

from .. import fetch, host
from ..android import sdk
from ..host import CliError
from . import classes, dds, inventory, pack
from .build import name_rows
from .sources import SourceError

FOOTPRINTS = {"4x4": 4, "5x5": 5, "6x6": 6, "8x8": 8}
QUALITIES = ("fastest", "fast", "medium", "thorough")
PACK_NAME = "textures.stock.xrtp"
RECORD_NAME = "textures-stock.toml"
ASTC_MAGIC = b"\x13\xab\xa1\x5c"
ASTC_HEADER = 16
# A texel whose channel is off by more than this from the RGBA decode counts
# as bad in the record (the check's bad%).
BAD_DIFF = 16


# ── the encoder ──────────────────────────────────────────────────────────


def astcenc_pin(pins=None, key=None):
    pins = pins or sdk.load_pins()
    try:
        return pins["astcenc"], pins["astcenc"]["hosts"][key or sdk.host_key()]
    except KeyError:
        raise CliError("android/pins.json pins no astcenc for this host") from None


def astcenc_dir(pin, root=None):
    return os.path.join(root or host.g().third_party, "astcenc-%s" % pin["version"])


def fetch_astcenc(pins=None, root=None, key=None):
    """The pinned astcenc's path, downloaded and unpacked on first use. The
    download is checked against the pinned sha256 before it is unpacked."""
    top, h = astcenc_pin(pins, key)
    d = astcenc_dir(top, root)
    exe = os.path.join(d, "bin", h["binary"])
    if os.path.isfile(exe):
        return exe
    os.makedirs(d, exist_ok=True)
    zpath = os.path.join(d, os.path.basename(h["url"]))
    host.say("astcenc %s: fetching %s" % (top["version"], h["url"]))
    fetch.download(h["url"], zpath, h["sha256"], h.get("size"))
    fetch.extract(zpath, d, strip=0)
    os.remove(zpath)
    if not os.path.isfile(exe):
        raise CliError("%s holds no bin/%s" % (os.path.basename(h["url"]), h["binary"]))
    os.chmod(exe, 0o755)
    return exe


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# ── TGA in and out (what astcenc reads and writes) ───────────────────────


def tga_bytes(w, h, rgba):
    """An uncompressed 32-bit TGA, rows top down (descriptor bit 5)."""
    head = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, w, h, 32, 0x28)
    bgra = bytearray(len(rgba))
    bgra[0::4] = rgba[2::4]
    bgra[1::4] = rgba[1::4]
    bgra[2::4] = rgba[0::4]
    bgra[3::4] = rgba[3::4]
    return head + bytes(bgra)


def tga_rgba(data):
    """(w, h, rgba rows top down) of a 24- or 32-bit TGA, raw or RLE (type 2
    or 10), either origin: what astcenc's decode writes."""
    idlen, cmtype, kind = data[0], data[1], data[2]
    w, h, bits, desc = struct.unpack_from("<HHBB", data, 12)
    if cmtype or kind not in (2, 10) or bits not in (24, 32):
        raise ValueError("TGA type %d, %d bits: not what astcenc writes" % (kind, bits))
    bpp = bits // 8
    off = 18 + idlen
    n = w * h
    if kind == 2:
        px = data[off : off + n * bpp]
    else:
        out = bytearray()
        while len(out) < n * bpp:
            c = data[off]
            off += 1
            k = (c & 0x7F) + 1
            if c & 0x80:
                out += data[off : off + bpp] * k
                off += bpp
            else:
                out += data[off : off + k * bpp]
                off += k * bpp
        px = bytes(out[: n * bpp])
    rgba = bytearray(n * 4)
    rgba[0::4] = px[2::bpp]
    rgba[1::4] = px[1::bpp]
    rgba[2::4] = px[0::bpp]
    rgba[3::4] = px[3::bpp] if bpp == 4 else b"\xff" * n
    if not desc & 0x20:  # bottom-up rows
        row = w * 4
        rgba = b"".join(bytes(rgba[y * row : (y + 1) * row]) for y in range(h - 1, -1, -1))
    return w, h, bytes(rgba)


def error_of(a, b):
    """(mean absolute error a channel, % of texels with a channel off by more
    than BAD_DIFF) of two RGBA images of one size."""
    n = len(a) // 4
    if not n:
        return 0.0, 0.0
    total = 0
    bad = 0
    for i in range(0, len(a), 4):
        d0 = abs(a[i] - b[i])
        d1 = abs(a[i + 1] - b[i + 1])
        d2 = abs(a[i + 2] - b[i + 2])
        d3 = abs(a[i + 3] - b[i + 3])
        total += d0 + d1 + d2 + d3
        if max(d0, d1, d2, d3) > BAD_DIFF:
            bad += 1
    return total / (n * 4.0), 100.0 * bad / n


# ── one texture ──────────────────────────────────────────────────────────


def level_extents(fourcc, w, h, levels):
    bb = dds.BLOCK_BYTES[fourcc]
    return [((lw + 3) // 4) * ((lh + 3) // 4) * bb for lw, lh in pack.level_sizes(w, h, levels)]


def encode_texture(task):
    """A worker's job: (key, payload, mae, bad%, seconds) of one texture,
    every level decoded from its DXT blocks and encoded by astcenc. mae and
    bad% are level 0's against the RGBA decode, with `check` only (-1
    without)."""
    key, fourcc, w, h, levels, data, side, quality, exe, tmp, check = task
    t0 = time.monotonic()
    out = []
    mae = bad = -1.0
    off = 0
    base = os.path.join(tmp, key)
    for lv, ((lw, lh), n) in enumerate(
        zip(pack.level_sizes(w, h, levels), level_extents(fourcc, w, h, levels))
    ):
        rgba = dds.decode_level(fourcc, lw, lh, data[off : off + n], nv2a=True)
        off += n
        src, dst, dec = base + ".tga", base + ".astc", base + "-d.tga"
        with open(src, "wb") as f:
            f.write(tga_bytes(lw, lh, rgba))
        argv = [exe, "-cl", src, dst, "%dx%d" % (side, side), "-" + quality, "-j", "1", "-silent"]
        r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode:
            raise CliError(
                "astcenc failed on %s level %d: %s"
                % (key, lv, r.stdout.decode("utf-8", "replace").strip())
            )
        with open(dst, "rb") as f:
            blob = f.read()
        if blob[:4] != ASTC_MAGIC or blob[4] != side or blob[5] != side:
            raise CliError("astcenc wrote no %dx%d .astc for %s" % (side, side, key))
        want = ((lw + side - 1) // side) * ((lh + side - 1) // side) * 16
        body = blob[ASTC_HEADER:]
        if len(body) != want:
            raise CliError(
                "astcenc wrote %d bytes for %s level %d, not %d" % (len(body), key, lv, want)
            )
        out.append(body)
        if check and lv == 0:
            r = subprocess.run(
                [exe, "-dl", dst, dec, "-silent"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT
            )
            if r.returncode:
                raise CliError("astcenc could not decode %s" % key)
            with open(dec, "rb") as f:
                dw, dh, back = tga_rgba(f.read())
            if (dw, dh) != (lw, lh):
                raise CliError("astcenc decoded %s at %dx%d" % (key, dw, dh))
            mae, bad = error_of(rgba, back)
    for p in (base + ".tga", base + ".astc", base + "-d.tga"):
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
    return key, b"".join(out), mae, bad, time.monotonic() - t0


# ── the game's DXT textures ──────────────────────────────────────────────


class Texture:
    __slots__ = ("key", "name", "fourcc", "width", "height", "levels", "data")

    def __init__(self, key, name, fourcc, width, height, levels, data):
        self.key = key
        self.name = name
        self.fourcc = fourcc
        self.width = width
        self.height = height
        self.levels = levels
        self.data = data


def dxt_textures(feeders, reencodes=False):
    """(textures by key, skipped [(name, why)]) of every DXT texture the
    feeders' files hold. The key is the inventory's level-0 key, or the full
    hash for a one-level file; a key two files share (one level 0 under two
    names or chains) keeps the texture with more levels, then the first name."""
    out = {}
    skipped = []
    for src in feeders:
        tim2_opts = getattr(src, "tim2", None)
        for path, data in src.items():
            cands = {
                c.name: c for c in inventory.candidates(src.name, path, data, reencodes, tim2_opts)
            }
            try:
                rows = name_rows(data, path, src.name, tim2_opts)
            except (ValueError, struct.error, dds.DdsError) as e:
                skipped.append((path, str(e)))
                continue
            for name, row in rows:
                fourcc = row.fmt.encode()
                if fourcc not in dds.BLOCK_BYTES:
                    continue
                c = cands.get(name)
                if c is None or not c.hashes:
                    skipped.append((name, c.note if c else "no hash"))
                    continue
                # A guess (sides not powers of two, or small levels the load
                # re-encodes) has a level 0 key only when the load spares
                # level 0; a resized one has none.
                key = c.top_key or (c.hashes[0][1] if c.levels == 1 and not c.guess else "")
                if not key:
                    skipped.append((name, "its level 0 is rebuilt on load (sides not powers of 2)"))
                    continue
                levels = c.levels
                need = sum(level_extents(fourcc, row.width, row.height, levels))
                while levels > 1 and need > len(row.data):
                    levels -= 1
                    need = sum(level_extents(fourcc, row.width, row.height, levels))
                if need > len(row.data):
                    skipped.append((name, "data truncated"))
                    continue
                t = Texture(key, name, fourcc, row.width, row.height, levels, row.data[:need])
                old = out.get(key)
                if old is None or t.levels > old.levels:
                    out[key] = t
    return out, skipped


# ── the command ──────────────────────────────────────────────────────────


def configure(p):
    p.add_argument(
        "--astc",
        choices=sorted(FOOTPRINTS),
        default="4x4",
        help="the footprint of a mipped (scene) texture (default 4x4)",
    )
    p.add_argument(
        "--astc-flat",
        choices=sorted(FOOTPRINTS),
        default="4x4",
        help="the footprint of a one-level texture: 2D art, text, the HUD (default 4x4)",
    )
    p.add_argument(
        "--quality", choices=QUALITIES, default="medium", help="astcenc's preset (default medium)"
    )
    p.add_argument("--out", help="the cache file (default dist/enhance/textures/%s)" % PACK_NAME)
    p.add_argument(
        "--astcenc", metavar="PATH", help="an astcenc of yours instead of the pinned one"
    )
    p.add_argument(
        "--check",
        action="store_true",
        help="decode level 0 back and record its error against the RGBA decode (mae, bad%%)",
    )
    p.add_argument("--only", metavar="N", type=int, help="the first N textures by key (a trial)")
    p.add_argument(
        "--jobs", type=int, default=0, metavar="N", help="textures at once (default: the cores)"
    )


def out_path(root, out):
    """The cache's path: --out, else dist/enhance/textures/PACK_NAME. A
    *.pack name is refused: the menu's Pack page would offer it as an HD
    pack."""
    path = os.path.abspath(out or os.path.join(root, "dist", "enhance", "textures", PACK_NAME))
    if path.lower().endswith(".pack"):
        raise CliError(
            "%s: a stock cache is not named *.pack (the menu lists those as HD packs);"
            " use %s" % (path, PACK_NAME)
        )
    return path


def run_stock(a):
    G = host.g()
    out = out_path(G.root, a.out)
    cfg = classes.game_config(G.m)
    kinds = [k for k in cfg["sources"] if k not in ("dump", "paired")]
    if {"archive", "hook"} & set(kinds) and not cfg["archives"]:
        kinds = [k for k in kinds if k not in ("archive", "hook")]
    if not kinds:
        raise CliError("game.toml's [enhance.textures] names no source of game files to read")
    if a.astcenc:
        exe, tool_sha, version = os.path.abspath(a.astcenc), sha256_file(a.astcenc), "local"
    else:
        exe = fetch_astcenc()
        tool_sha, version = sha256_file(exe), astcenc_pin()[0]["version"]
    try:
        feeders, _ = inventory.open_sources(cfg, kinds, [], G.game_files, G.root)
        textures, skipped = dxt_textures(feeders, cfg["reencodes_small_levels"])
    except (OSError, SourceError) as e:
        raise CliError(str(e)) from e
    keys = sorted(textures)
    if a.only:
        keys = keys[: a.only]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".stock-", dir=os.path.dirname(out))
    side_mip, side_flat = FOOTPRINTS[a.astc], FOOTPRINTS[a.astc_flat]
    tasks = []
    for k in keys:
        t = textures[k]
        side = side_mip if t.levels > 1 else side_flat
        tasks.append(
            (k, t.fourcc, t.width, t.height, t.levels, t.data, side, a.quality, exe, tmp, a.check)
        )
    host.say(
        "stock: %d DXT textures (%d mipped at %s, %d flat at %s), %d left out; astcenc %s -%s"
        % (
            len(tasks),
            sum(1 for t in tasks if t[4] > 1),
            a.astc,
            sum(1 for t in tasks if t[4] == 1),
            a.astc_flat,
            len(skipped),
            version,
            a.quality,
        )
    )
    t0 = time.monotonic()
    entries = []
    errors = {}
    jobs = a.jobs or os.cpu_count() or 4
    try:
        with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as ex:
            for key, payload, mae, bad, _secs in ex.map(encode_texture, tasks, chunksize=4):
                t = textures[key]
                e = pack.PackEntry(
                    int(key, 16),
                    t.width,
                    t.height,
                    payload,
                    levels=t.levels,
                    name=t.name,
                    source="stock",
                    guest=(t.width, t.height),
                    kind=pack.KIND_WORLD if t.levels > 1 else pack.KIND_ART,
                )
                e.astc = side_mip if t.levels > 1 else side_flat
                entries.append(e)
                errors[key] = (mae, bad)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    sha = pack.write(out, entries, 1, version=pack.VERSION_ASTC)
    pack.read_index(out)
    secs = time.monotonic() - t0
    rgba = sum(4 * w * h for e in entries for w, h in pack.level_sizes(e.width, e.height, e.levels))
    size = os.path.getsize(out)
    with open(os.path.join(os.path.dirname(out), RECORD_NAME), "w", encoding="utf-8") as f:
        f.write(record_text(entries, errors, skipped, a, version, tool_sha, sha, rgba))
    host.say(
        "stock: %s, %d entries, %.1f MB (RGBA8 %.1f MB, %.1fx smaller), %.0f s"
        % (out, len(entries), size / 1e6, rgba / 1e6, rgba / max(size, 1), secs)
    )
    if a.check and errors:
        maes = [m for m, _ in errors.values()]
        bads = [b for _, b in errors.values()]
        host.say(
            "stock: level 0 against the RGBA decode: mae %.2f mean, %.2f worst; bad%% %.2f mean,"
            " %.2f worst" % (sum(maes) / len(maes), max(maes), sum(bads) / len(bads), max(bads))
        )
    host.say(
        'stock: made from your game files; keep it private. To use it: textures.stock = "%s"'
        % os.path.basename(out)
    )
    return 0


def record_text(entries, errors, skipped, a, version, tool_sha, sha, rgba):
    """textures-stock.toml: what the cache holds, for the owner; the runtime
    never reads it. Names and hashes of the game's files; no texels."""
    lines = [
        "# The stock transcode cache's record, written by xbr enhance textures stock.",
        "# Made from your own game files: keep it private.",
        "schema = 1",
        'astcenc = "%s"' % version,
        'astcenc_sha256 = "%s"' % tool_sha,
        'quality = "%s"' % a.quality,
        'astc = "%s"' % a.astc,
        'astc_flat = "%s"' % a.astc_flat,
        'pack_sha256 = "%s"' % sha,
        "entries = %d" % len(entries),
        "rgba_bytes = %d" % rgba,
        "skipped = %d" % len(skipped),
        "",
    ]
    for e in sorted(entries, key=lambda e: e.hash):
        lines.append("[[entry]]")
        lines.append('hash = "%016X"' % e.hash)
        lines.append('name = "%s"' % e.name.replace("\\", "/").replace('"', "'"))
        lines.append("size = [%d, %d]" % (e.width, e.height))
        lines.append("levels = %d" % e.levels)
        lines.append('astc = "%dx%d"' % (e.astc, e.astc))
        mae, bad = errors.get("%016X" % e.hash, (-1.0, -1.0))
        if mae >= 0:
            lines.append("mae = %.3f" % mae)
            lines.append("bad_pct = %.3f" % bad)
        lines.append("")
    for name, why in skipped:
        lines.append("[[skipped]]")
        lines.append('name = "%s"' % name.replace("\\", "/").replace('"', "'"))
        lines.append('why = "%s"' % str(why).replace('"', "'"))
        lines.append("")
    return "\n".join(lines)
