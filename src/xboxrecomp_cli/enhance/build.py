"""xbr enhance textures build: the pack itself (D4, D5, D7, D8).

Each entry goes through one pipeline, whichever upscaler it has: its texels,
the pad, the alpha handling, the upscale, down to the class's scale if the
upscaler only does another, the crop, the chain, the encode. A built-in does
one texture per task in a pool (the bytes do not depend on the job count); a
command takes batches, then the pool does the rest.

The pack is made from the owner's own game files and stays with the owner.
"""

import collections
import concurrent.futures
import fnmatch
import functools
import hashlib
import json
import math
import os
import struct
import threading
import time

from .. import buildstate, host, resources
from ..host import CliError
from . import (
    alpha,
    bc1,
    bc3,
    classes,
    dds,
    dering,
    sharpen,
    edges,
    estimate,
    inventory,
    mips,
    pack,
    paired,
    raw,
    recolour,
    seams,
    tga,
    tim2,
    detile,
    tone,
    xpr,
)
from .sources import SourceError
from .sources.dump import read_xti
from .upscalers import Upscaler, UpscalerError, UpscalerMissing, by_name, get
from .upscalers.builtin import resample

TOML_NAME = "textures-pack.toml"
PACK_NAME = "textures.pack"
KIND = {
    "ui": pack.KIND_ART,
    "font": pack.KIND_FONT,
    "text": pack.KIND_TEXT,
    "world": pack.KIND_WORLD,
}
# Labels of the rows in build-logs/timings.json, beside the upscalers' own.
STEPS = (
    "pad",
    "alpha split",
    "down-to-scale",
    "sharpen",
    "dering",
    "exact alpha",
    "mip chain",
    "bc1",
    "bc3",
)
TIMED = time.perf_counter
# Batches made and not yet finished, past which the parent reads no more
# sources: what it holds is that many batches' images, never a game's.
BACKLOG = 3


class Job:
    """One texture between its source texels and the upscaled, cropped image.
    `images()` is what goes to the upscaler at `native`; `finish(outs)` makes
    the texture of those images, whichever process they were upscaled in.
    Cells (D2) make a job of each cell's padded images, in the same one list.
    `sharpen` is (radius, amount256, threshold) of the unsharp mask on each
    colour result (sharpen.py), or None; `dering` then clamps each result to
    the images it was made of (dering.py). `exact` puts back alpha 0 and 255
    where the source samples exactly that (alpha.restore_exact)."""

    def __init__(
        self,
        w,
        h,
        rgba,
        scale,
        native,
        alpha_mode,
        mode_u,
        mode_v,
        cell=None,
        pad=None,
        dering=False,
        aprons=None,
        sharpen=None,
        exact=True,
    ):
        self.w, self.h, self.rgba = w, h, rgba
        self.scale, self.native = scale, native
        self.mode_u, self.mode_v = mode_u, mode_v
        self.cell = cell
        self.opaque = alpha.opaque(rgba)
        # The colour under alpha 0 is an image the game may draw: kept, never
        # replaced, and the mips average it straight.
        self.keep_colour = not self.opaque and alpha.colour_defined(rgba)
        self.alpha_mode = "native" if self.opaque else alpha_mode
        if self.keep_colour and self.alpha_mode == "native":
            # Upscaled with its alpha, the colour is premultiplied (resample,
            # an RGBA model), so a clear texel's turns black: colour and alpha
            # go apart, as split sends them.
            self.alpha_mode = "split"
        self.cover = alpha.coverage(rgba) if self.alpha_mode == "binary" else None
        self.pad = edges.PAD if pad is None else pad
        self.dering = dering
        self.sharpen = sharpen
        self.exact = exact
        # By side, the texels of the texture drawn against it (seams.py); a
        # whole image's only, a cell's neighbour is its own sheet's.
        self.aprons = aprons if mode_u != "cells" else None
        self.sent = []
        self.seconds = dict.fromkeys(STEPS, 0.0)
        # make_job's: the entry carries the detile mark (detile.decide), and
        # why a row's ask was refused.
        self.detile, self.detile_note = False, None

    def _tiles(self):
        """(x, y, w, h) of what is padded alone: the image, or each cell."""
        if self.mode_u != "cells":
            return [(0, 0, self.w, self.h)]
        cw, ch = self.cell
        return [
            (x, y, min(cw, self.w - x), min(ch, self.h - y))
            for y in range(0, self.h, ch)
            for x in range(0, self.w, cw)
        ]

    def images(self):
        out = []
        for x, y, w, h in self._tiles():
            t = TIMED()
            tile = edges.crop(self.w, self.h, self.rgba, x, y, w, h)
            aprons = self.aprons
            if self.alpha_mode != "native" and not self.keep_colour:
                # By the cell: the colour under a clear texel comes from its own
                # cell, or a kernel carries the neighbour's across the border.
                tile = alpha.extend_colour(w, h, tile)
                aprons = aprons and {k: _extended(k, w, h, a) for k, a in aprons.items()}
            mode_u = "clamp" if self.mode_u == "cells" else self.mode_u
            mode_v = "clamp" if self.mode_v == "cells" else self.mode_v
            if self.pad:
                pw, ph, padded = edges.pad(w, h, tile, mode_u, mode_v, self.pad, aprons)
            else:
                pw, ph, padded = w, h, tile
            self.seconds["pad"] += TIMED() - t
            t = TIMED()
            if self.alpha_mode == "native":
                out.append((pw, ph, padded))
            else:
                out.append((pw, ph, alpha.colour_image(padded)))
                out.append((pw, ph, alpha.alpha_image(padded)))
            self.seconds["alpha split"] += TIMED() - t
        if self.dering:
            self.sent = list(out)
        return out

    def _down(self, img, w, h, sent, colour=True):
        """`img` at the target scale of a padded (w, h), sharpened when it is
        colour and `sharpen` is set, and clamped to the next image sent when
        `dering` is on; premultiplied, then the colour under transparent
        texels is put back for the mips and the sampler."""
        if self.native == self.scale:
            return self._clamped(self._sharpened(img[2], w, h, colour), sent)
        t = TIMED()
        out = resample(img[0], img[1], img[2], w * self.scale, h * self.scale)
        self.seconds["down-to-scale"] += TIMED() - t
        # On the padded image, whose pad is the address mode's texels: the
        # kernel's reach (8 pixels at most) stays inside it.
        out = self._sharpened(out, w, h, colour)
        # Before the colour is put back: what was sent holds the raw colour
        # under clear texels, so a clamp after it would pull the put-back
        # colour to that again.
        out = self._clamped(out, sent)
        t = TIMED()
        if not self.keep_colour and not alpha.opaque(out):
            out = alpha.extend_colour(w * self.scale, h * self.scale, out)
        self.seconds["down-to-scale"] += TIMED() - t
        return out

    def _sharpened(self, img, w, h, colour):
        """The unsharp mask on a colour image at the target scale; an alpha
        image (split) is coverage and stays as it is."""
        if not self.sharpen or not colour:
            return img
        t = TIMED()
        img = sharpen.apply(w * self.scale, h * self.scale, img, *self.sharpen)
        self.seconds["sharpen"] += TIMED() - t
        return img

    def _clamped(self, img, sent):
        """The dering clamp, after the down-to-scale, whose overshoot it takes
        too."""
        if not self.dering:
            return img
        t = TIMED()
        sw, sh, src = next(sent)
        img = dering.clamp(sw, sh, src, img, self.scale)
        self.seconds["dering"] += TIMED() - t
        return img

    def finish(self, outs):
        """(w, h, rgba) at the target scale, past the crop."""
        s = self.scale
        uw, uh = self.w * s, self.h * s
        full = bytearray(uw * uh * 4)
        outs = iter(outs)
        sent = iter(self.sent)
        for x, y, w, h in self._tiles():
            pw, ph = w + 2 * self.pad, h + 2 * self.pad
            n = self.pad * s
            colour = self._down(next(outs), pw, ph, sent)
            rgba = colour
            t = TIMED()
            if self.alpha_mode != "native":
                grey = self._down(next(outs), pw, ph, sent, colour=False)
                rgba = alpha.recombine(colour, grey)
            self.seconds["alpha split"] += TIMED() - t
            t = TIMED()
            cell = edges.crop(pw * s, ph * s, rgba, n, n, w * s, h * s) if n else rgba
            self.seconds["pad"] += TIMED() - t
            if self.exact and self.opaque:
                # Every texel 255: so is every sample. An RGBA model may not
                # say so.
                t = TIMED()
                cell = bytearray(cell)
                cell[3::4] = b"\xff" * (len(cell) // 4)
                cell = bytes(cell)
                self.seconds["exact alpha"] += TIMED() - t
            elif self.exact:
                # Per tile, as the game samples it: a cell clamps at its own
                # border, a whole image by its address mode.
                t = TIMED()
                src = edges.crop(self.w, self.h, self.rgba, x, y, w, h)[3::4]
                cell = alpha.restore_exact(
                    w, h, src, w * s, h * s, cell, self.mode_u == "wrap", self.mode_v == "wrap"
                )
                self.seconds["exact alpha"] += TIMED() - t
            t = TIMED()
            edges.blit(uw, full, x * s, y * s, w * s, h * s, cell)
            self.seconds["pad"] += TIMED() - t
        rgba = bytes(full)
        # After the exact values: the threshold then never cuts into an area
        # the source holds clear or opaque.
        if self.cover is not None:
            rgba = alpha.binarize(rgba, self.cover)
        return uw, uh, rgba


def _extended(side, w, h, strip):
    """An apron with the colour under its clear texels put back, as its tile's."""
    if "-" in side:
        # A corner's: square.
        sw = sh = math.isqrt(len(strip) // 4)
        return alpha.extend_colour(sw, sh, strip)
    n = len(strip) // 4 // (h if side in ("left", "right") else w)
    sw, sh = (n, h) if side in ("left", "right") else (w, n)
    return alpha.extend_colour(sw, sh, strip)


def needs_pad(up, mode_u, mode_v, native, scale, aprons=None):
    """No pad where the kernel's own edge is the pad's: each built-in repeats the
    edge texel past the image, within 8 texels of its reach, so a clamp pad costs
    56% more texels on a 64x64 for the same result. A neighbour's apron is
    not the edge texel, so it is padded."""
    if up.kind == "builtin" and native == scale and mode_u == mode_v == "clamp" and not aprons:
        return 0
    return edges.PAD


def make_job(up, w, h, rgba, t, entry):
    native = up.native_for(t["scale"])
    if native is None:
        raise CliError(
            "%s cannot reach %dx: its scales are %s"
            % (up.name, t["scale"], ", ".join(str(s) for s in up.scales))
        )
    mode = t["alpha"]
    if mode == "native" and up.alpha != "rgba":
        # A model that drops alpha would drop the texture's: the split is what
        # keeps it. Said once, by notes_of.
        mode = "split"
    mode_u, mode_v = edges.resolve(t["edges"], entry)
    # On the game's texels, before the tone: the guard reads their lines.
    mark, why = detile.decide(
        t.get("detile", "none"),
        t.get("kind_as", entry.get("class")),
        mode_u,
        mode_v,
        entry,
        w,
        h,
        rgba,
    )
    if tone.applies(t.get("tone", "none"), mode_u, mode_v):
        rgba = tone.flatten(w, h, rgba, strength=t.get("tone_strength", tone.STRENGTH))
    job = Job(
        w,
        h,
        rgba,
        t["scale"],
        native,
        mode,
        mode_u,
        mode_v,
        t.get("cell"),
        needs_pad(up, mode_u, mode_v, native, t["scale"], t.get("aprons")),
        t.get("dering", False),
        t.get("aprons"),
        sharpen.params(t["sharpen"]) if t.get("sharpen") else None,
        t.get("alpha_exact", True),
    )
    job.detile, job.detile_note = mark, why
    return job


def resolve_encode(e, t, rgba):
    """(encode, note). `auto` trusts the texels over the inventory's fact, which
    a file with no dump only guessed from its format: BC1 of a texture that
    does use alpha would lose it."""
    enc = t["encode"]
    if enc != "auto":
        # bc1.py writes the four-colour form only: the owner asked, the owner is told.
        lost = enc == "bc1" and not alpha.opaque(rgba)
        return enc, "encode bc1 drops the alpha it uses" if lost else ""
    enc = classes.encode_of(e, "auto")
    used = not alpha.opaque(rgba)
    fmt = e.get("format", "").removeprefix("LIN_")
    if enc == "bc1" and used and fmt not in classes.OPAQUE_FORMATS:
        return "bc3", "its texels use alpha, its format says no: BC3"
    return enc, ""


def encode_chain(uw, uh, rgba, e, t, seconds, keep_colour=False):
    """(levels, payload, bc3, bc1, notes) of an upscaled base; `keep_colour` the
    job's: straight mips (mips.down2), and BC3 fits the colour under alpha 0."""
    enc, note = resolve_encode(e, t, rgba)
    notes = [note] if note else []
    if enc in ("bc1", "bc3") and (uw % 4 or uh % 4):
        # The runtime takes block formats in whole blocks only.
        notes.append("%dx%d is not whole blocks, kept raw" % (uw, uh))
        enc = "raw"
    tt = TIMED()
    levels = mips.chain(
        uw, uh, rgba, t["mips"], e.get("levels", 1), keep_colour, classes.pack_scale(uw, e.get("width", 0))
    )
    seconds["mip chain"] = seconds.get("mip chain", 0.0) + TIMED() - tt
    tt = TIMED()
    if enc == "bc3":
        payload = b"".join(bc3.encode(*lv, keep_colour=keep_colour) for lv in levels)
    elif enc == "bc1":
        payload = b"".join(bc1.encode(*lv) for lv in levels)
    else:
        payload = b"".join(pack.rgba_to_argb(lv[2]) for lv in levels)
    if enc != "raw":
        seconds[enc] = seconds.get(enc, 0.0) + TIMED() - tt
    return len(levels), payload, enc == "bc3", enc == "bc1", notes


def decode_source(src):
    """(w, h, rgba) of a task's source: DXT blocks, uncompressed texels or a
    dump's BGRA, decoded in the worker, since a game's are a third of the
    parent's time otherwise."""
    kind = src[0]
    if kind == "dxt":
        _, fourcc, w, h, data = src
        return w, h, dds.decode_level(fourcc, w, h, data)
    if kind == "raw":
        _, fmt, w, h, data, swizzled, palette = src
        return w, h, raw.decode_level(fmt, w, h, data, swizzled, palette)
    if kind == "plane":
        # A recolour entry seen as one image (preview, compare): its probe.
        _, w, h, idx, colours = src
        return w, h, recolour.probes(w, h, idx, colours)[0]
    _, w, h, bgra = src
    return w, h, pack.rgba_to_argb(bgra)


class RecolourJob:
    """A recolour entry's job (recolour.py): the plane's two probes, each a
    Job of its own through the same upscaler, pad and crop, sent as one list;
    `encode` reads the index pairs back out of the upscaled probes. No tone
    and no detile: either would move a probe off the colours the
    decomposition compares it with, and no sharpen, for the same reason."""

    def __init__(self, up, w, h, idx, colours, t, entry):
        file_rgba, grey_rgba = recolour.probes(w, h, idx, colours)
        # Nor the sharpen: its overshoot on the probes would read back as
        # index pairs the texture never had.
        plain = dict(t, tone="none", detile="none", sharpen=None)
        self.file = make_job(up, w, h, file_rgba, plain, entry)
        self.grey = make_job(up, w, h, grey_rgba, plain, entry)
        self.w, self.h, self.idx, self.colours = w, h, idx, colours
        self.native, self.scale = self.file.native, self.file.scale
        self.detile, self.detile_note = False, None
        self.seconds = self.file.seconds
        self.n_file = 0

    def images(self):
        out = self.file.images()
        self.n_file = len(out)
        return out + self.grey.images()

    def finish(self, outs):
        uw, uh, f = self.file.finish(outs[: self.n_file])
        _, _, g = self.grey.finish(outs[self.n_file :])
        if self.file.exact:
            # A flat run of one index reads back as that index alone, not a
            # pair the model's film tips toward its neighbour: the probes
            # take the source's values wherever the sample reads one.
            t = TIMED()
            f, g = (self._flat(job, img) for job, img in ((self.file, f), (self.grey, g)))
            self.seconds["exact alpha"] += TIMED() - t
        for k, v in self.grey.seconds.items():
            self.seconds[k] += v
        return uw, uh, (f, g)

    def _flat(self, job, img):
        s = job.scale
        full = bytearray(img)
        for x, y, w, h in job._tiles():
            src = edges.crop(job.w, job.h, job.rgba, x, y, w, h)
            cell = edges.crop(job.w * s, job.h * s, img, x * s, y * s, w * s, h * s)
            cell = alpha.restore_flat(
                w, h, src, w * s, h * s, cell, job.mode_u == "wrap", job.mode_v == "wrap"
            )
            edges.blit(job.w * s, full, x * s, y * s, w * s, h * s, cell)
        return bytes(full)

    def encode(self, uw, uh, probes, e, t):
        """(levels, payload, bc3, bc1, notes), as encode_chain's."""
        tt = TIMED()
        n = e.get("levels", 1)
        s = classes.pack_scale(uw, self.w)
        files = mips.chain(uw, uh, probes[0], t["mips"], n, True, s)
        greys = mips.chain(uw, uh, probes[1], t["mips"], n, True, s)
        self.seconds["mip chain"] += TIMED() - tt
        payload = recolour.chain_payload(
            self.w,
            self.h,
            self.idx,
            self.colours,
            files,
            greys,
            self.file.mode_u,
            self.file.mode_v,
        )
        return len(files), payload, False, False, []


def _job_of(up, src, t, e):
    """The job of a task's source: a plane's is a RecolourJob."""
    if src[0] == "plane":
        _, w, h, idx, colours = src
        return RecolourJob(up, w, h, idx, colours, t, e)
    w, h, rgba = decode_source(src)
    return make_job(up, w, h, rgba, t, e)


def _complete(job, outs, e, t):
    """(uw, uh, encode_chain's result) of a job's upscaled images."""
    uw, uh, out = job.finish(outs)
    if isinstance(job, RecolourJob):
        return uw, uh, job.encode(uw, uh, out, e, t)
    return uw, uh, encode_chain(uw, uh, out, e, t, job.seconds, job.keep_colour)


def _work(task):
    """One entry in a worker: everything from source texels to the payload."""
    e, t, src, name, params = task
    t0 = TIMED()
    up = get(name)
    job = _job_of(up, src, t, e)
    imgs = job.images()
    t1 = TIMED()
    outs = up.upscale(imgs, job.native, params)
    upscale_s = TIMED() - t1
    uw, uh, done = _complete(job, outs, e, t)
    return (
        e["hash"],
        job.w,
        job.h,
        uw,
        uh,
        done,
        job.seconds,
        upscale_s,
        TIMED() - t0,
        resources.self_peak(),
        (job.detile, job.detile_note),
    )


class Shape(Upscaler):
    """What make_job reads of a batch backend, sent to a worker in its place:
    a command's own object holds the parent's state (its report, a child)."""

    def __init__(self, up):
        self.name, self.kind, self.alpha = up.name, up.kind, up.alpha
        self.scales = tuple(up.scales)


def _prep_task(task):
    """A batch backend's texture in a worker, up to the images it is sent:
    the decode, the pad and the split cost the parent the GPU's idle time."""
    e, t, src, shape = task
    job = _job_of(shape, src, t, e)
    return e["hash"], job, job.images(), resources.self_peak()


def _finish_task(task):
    """A batch backend's result, on through the crop and the encode."""
    job, outs, e, t = task
    uw, uh, done = _complete(job, outs, e, t)
    return (
        e["hash"],
        job.w,
        job.h,
        uw,
        uh,
        done,
        job.seconds,
        0.0,
        0.0,
        resources.self_peak(),
        (job.detile, job.detile_note),
    )


class Row:
    """One texture a file holds: `fmt` the guest's format name, `data` level
    0 onwards as the file has it, `swizzled` whether that is the guest's
    layout already (XPR0) or rows (DDS, TGA), `colors` a P8 file's map."""

    __slots__ = ("width", "height", "fmt", "data", "swizzled", "colors")

    def __init__(self, width, height, fmt, data, swizzled=False, colors=None):
        self.width = width
        self.height = height
        self.fmt = fmt
        self.data = data
        self.swizzled = swizzled
        self.colors = colors

    def source(self, key=None):
        """The task's source tuple for level 0, or None when nothing here
        decodes it. `key`: the palette entry the load made transparent."""
        w, h = self.width, self.height
        if self.fmt.encode() in dds.BLOCK_BYTES:
            n = dds.BLOCK_BYTES[self.fmt.encode()] * ((w + 3) // 4) * ((h + 3) // 4)
            return ("dxt", self.fmt.encode(), w, h, self.data[:n])
        bpp = raw.bytes_per_texel(self.fmt)
        if not bpp or (self.fmt == "P8" and self.colors is None):
            return None
        palette = tga.keyed(self.colors, key) if self.colors is not None else None
        data = self.data[: w * h * bpp]
        return ("raw", self.fmt, w, h, data, self.swizzled, palette)

    def plane_source(self):
        """A P8 row's source for its recolour entry: level 0's indices, rows
        top down, and the file's colours as the probe's palette."""
        if self.fmt != "P8" or self.colors is None:
            return None
        idx = recolour.plane_indices(self.width, self.height, self.data, self.swizzled)
        return ("plane", self.width, self.height, idx, list(self.colors))


def _dds_row(data):
    d = dds.parse(data)
    if d.dxt:
        return Row(d.width, d.height, d.fourcc.decode(), d.data)
    fmt, _ = inventory.dds_format(data)
    return Row(d.width, d.height, fmt or "", d.data) if fmt else None


def _xpr_row(d):
    return Row(d.width, d.height, d.fourcc.decode(), d.data, swizzled=not d.dxt)


def _paired_rows(data, path):
    """A paired file's rows: each (texture, palette), then the plane under
    its first palette (none: the plane has no colours to probe with)."""
    out = []
    for t in paired.textures(data):
        rows = [
            Row(t.width, t.height, "P8", t.indices, True, recolour.colours_of_d3d(pal))
            for _, pal in t.palettes
        ]
        out += [(t.name(path, k), r) for k, r in enumerate(rows)]
        if rows:
            out.append((t.name(path), rows[0]))
    return out


def _tim2_rows(data, path, opts):
    """A TIM2 file's rows: per picture its exact entry under the file's
    colours (when the options say the port binds them), then the plane."""
    pics, skipped = tim2.pictures(data, *opts)
    out = []
    for t, pname in inventory.tim2_names(path, pics, skipped):
        row = Row(t.width, t.height, "P8", t.indices, False, t.colours)
        if t.exact and t.bits == 8 and len(t.colours) == 256:
            out.append((pname + "/clut", row))
        out.append((pname, row))
    return out


def name_rows(data, path, source="", tim2_opts=None):
    """[(name, Row)] of the textures the file holds; the same names the
    inventory gave them (inventory.candidates, which `source` and
    `tim2_opts` steer too)."""
    if source == "paired":
        return _paired_rows(data, path)
    if tim2.is_tim2(data):
        return _tim2_rows(data, path, tim2_opts or inventory.TIM2_DEFAULTS)
    if xpr.is_mix(data):
        rows = xpr.parse_mix(data, raw=True)
        return [(path + "/" + sub.lower() if sub else path, _xpr_row(d)) for sub, d, _ in rows if d]
    if data[:4] == xpr.XPR_MAGIC:
        rows = [("#%d" % i,) + r for i, r in enumerate(xpr.parse_xpr(data, 0, raw=True))]
        return [(path + "/" + sub, _xpr_row(d)) for sub, d, _ in rows if d]
    if data[:4] == dds.MAGIC:
        row = _dds_row(data)
        return [(path, row)] if row else []
    if path.endswith(".tga"):
        try:
            t = tga.parse_indexed(data)
        except tga.TgaError:
            return []
        return [(path, Row(t.width, t.height, "P8", t.indices, colors=t.colors))]
    return []


def _key_of(e, source, name):
    """The palette key of the entry's origin in this file, if it has one."""
    for o in e.get("origins", ()):
        if o["source"] == source and o["name"] == name:
            return o.get("key")
    return None


def sources_of(picked, feeders, dumps):
    """Yields (entry, treatment, source) per picked entry, and then
    (entry, treatment, None) for what nothing can decode. A feeder's texels
    first, the very bytes the hash is over (DXT as `enhance hud` reads them,
    uncompressed and P8 through raw.py, which decodes as the runtime does); an
    entry only a dump holds, or a format with no decoder here, from the dump."""
    todo = dict(picked)
    by_origin = collections.defaultdict(list)
    for h, (e, _t) in picked.items():
        for o in e.get("origins", ()):
            by_origin[o["source"], o["name"]].append(h)
    tops = {src for src, _ in by_origin}
    for f in feeders:
        if f.name not in tops:
            continue
        for path, data in f.items():
            try:
                rows = name_rows(data, path, f.name, getattr(f, "tim2", None))
            except (dds.DdsError, xpr.XprError, tim2.Tim2Error, struct.error, ValueError):
                continue
            for name, row in rows:
                for h in by_origin.get((f.name, name), ()):
                    pair = todo.get(h)
                    if pair is None:
                        continue
                    if pair[0].get("recolour"):
                        src = row.plane_source()
                    else:
                        src = row.source(_key_of(pair[0], f.name, name))
                    if src is None:
                        continue
                    # The worker decodes it later, so an entry these texels
                    # fail to decode then is not retried from a dump.
                    del todo[h]
                    yield (*pair, src)
    for h in sorted(todo):
        e, t = todo[h]
        if e.get("recolour"):
            yield e, t, plane_of(e, dumps)
            continue
        tex = dump_of(h, dumps)
        if tex is None:
            yield e, t, None
            continue
        try:
            w, ht, bgra = tex.read().levels_bgra()[0]
        except SourceError as ex:
            host.say("%s: %s" % (h, ex))
            yield e, t, None
            continue
        yield e, t, ("bgra", w, ht, bgra)


def xti_of(h, dumps):
    """The .xti path of a plane in the first dump with one, or None."""
    return next((d.planes[h][0] for d in dumps if h in d.planes), None)


def plane_of(e, dumps):
    """A recolour entry's source from a dump: the .xti's indices, under a
    palette a sidecar of the plane holds; None when the dumps lack either."""
    path = xti_of(e["hash"], dumps)
    colours = None
    for d in dumps:
        for p in e.get("palettes", ()):
            t = d.textures.get(p)
            if t is not None and t.meta.get("palette_argb"):
                colours = recolour.colours_of_argb(t.meta["palette_argb"])
                break
        if colours:
            break
    if path is None or not colours:
        return None
    try:
        x = read_xti(path, e["hash"])
        idx = recolour.plane_indices(x.width, x.height, x.data, True)
    except (SourceError, ValueError) as ex:
        host.say("%s: %s" % (e["hash"], ex))
        return None
    return ("plane", x.width, x.height, idx, colours)


def params_of(config, up):
    """The config's [upscaler.NAME] keys a built-in has: the others (`preset`,
    `model`, `tile`) are for command backends."""
    table = config.get("upscaler", {}).get(up.name, {})
    names = {p.name for p in up.params}
    return {k: v for k, v in table.items() if k in names}


def filter_only(picked, only):
    """--only: a name pattern, or a hash."""
    if not only:
        return picked
    pats = [p.lower().replace("\\", "/") for p in only]

    def hit(e):
        if classes.matches(e, pats):
            return True
        return any(fnmatch.fnmatchcase(e["hash"].lower(), p) for p in pats)

    return [(e, t) for e, t in picked if hit(e)]


def pack_key(e):
    """The hash an entry goes into the pack under: its file's level-0 key when
    it has one (inventory `top`; the runtime's fallback finds every chain the
    game builds on that level 0), else the hash a dump or the file gave."""
    return e.get("top") or e["hash"]


def _rule_rank(t, order):
    ranks = [order[r] for r in t.get("rules", ()) if r in order]
    return min(ranks) if ranks else len(order)


def _label(e):
    return e["origins"][0]["name"] if e.get("origins") else e["hash"]


def key_by_top(picked, config, skipped=()):
    """(picked, shared, dropped): one entry per pack key. Entries whose files
    share a level 0 (two names over the same bytes, or one file the dumps saw
    under several chains) would write that key twice; the same bytes make the
    same picture, so one is kept. Which, deterministically: the one whose
    rule comes first in the config, then the one with more levels (a `keep`
    class then gets the whole chain), then one a dump saw (its facts), then
    the first name, then the hash. `shared` lists each key that merged
    entries of more than one base name, for the record: the treatments may
    differ. skipped: the preset's entries the rules left out (a skip rule, a
    skip fact, a class off, a language not picked). The runtime's fallback
    would serve such an entry's uploads from a built entry of its key, so a
    key any of them holds is not written; `dropped` lists those keys with
    the names on both sides."""
    order = {k: i for i, k in enumerate(config.get("rule", {}))}
    left = collections.defaultdict(list)
    for e in skipped:
        left[pack_key(e)].append(e)
    groups = collections.defaultdict(list)
    for e, t in picked:
        groups[pack_key(e)].append((e, t))
    out = []
    shared = []
    dropped = []
    for key in sorted(groups):
        rows = groups[key]
        rows.sort(
            key=lambda r: (
                _rule_rank(r[1], order),
                -r[0].get("levels", 1),
                0 if r[0].get("status") == "joined" else 1,
                _label(r[0]),
                r[0]["hash"],
            )
        )
        if key in left:
            dropped.append(
                {
                    "key": key,
                    "built": sorted(_label(e) for e, _ in rows),
                    "skipped": sorted(_label(e) for e in left[key]),
                }
            )
            continue
        out.append(rows[0])
        names = sorted({o["name"] for e, _ in rows for o in e.get("origins", ())})
        # One file in two archives (a stage's copy of a shared texture, a
        # container's entry named without its .dds) is the same texture; only
        # other base names are worth a look.
        bases = {os.path.splitext(n.rsplit("/", 1)[-1])[0].lower() for n in names}
        # One entry of several names is files of one chain's bytes, merged by
        # the inventory before level-0 keys: nothing new to look at.
        if len(rows) > 1 and len(bases) > 1:
            shared.append({"key": key, "chosen": _label(rows[0][0]), "names": names})
    return out, shared, dropped


def skipped_of(entries, picked, preset, cfg):
    """The preset's entries treated() left out, for key_by_top."""
    kept = {id(e) for e, _ in picked}
    return [e for e in entries if id(e) not in kept and classes.in_preset(e, preset, cfg)]


def listing(entries, preset, config, cfg):
    """--list: every entry of the preset with its class, its rules, what it gets
    or why it does not."""
    rows = []
    use = {e["hash"]: t for e, t in estimate.treated(entries, preset, config, cfg)}
    for e in entries:
        if not classes.in_preset(e, preset, cfg):
            continue
        t = use.get(e["hash"]) or classes.treatment(e, config, preset, cfg)
        name = e["origins"][0]["name"] if e.get("origins") else ""
        rules = ",".join(t["rules"]) or "-"
        if e["hash"] in use:
            what = "%dx %s alpha=%s edges=%s mips=%s encode=%s" % (
                t["scale"],
                t["upscaler"],
                t["alpha"],
                t["edges"],
                t["mips"],
                t["encode"],
            )
            if t.get("sharpen"):
                what += " sharpen=r%d:%g" % (t["sharpen"].get("radius", 1), t["sharpen"]["amount"])
            if t.get("dering"):
                what += " dering"
            if not t.get("alpha_exact", True):
                what += " alpha_exact=false"
            if t.get("tone", "none") != "none":
                what += " tone=%s:%g" % (t["tone"], t.get("tone_strength", tone.STRENGTH))
            if t.get("detile", "none") != "none":
                # Asked for: the build's guard on the texels has the last word.
                what += " detile=%s?" % t["detile"]
            if seams.candidate(e, t):
                # May take an apron, read from the texels at build time, and
                # then the guest's levels (seams.mips).
                what += " seams?"
        else:
            what = "skipped: %s" % classes.why(t["skip"] or classes.TRACE_SKIP)
        rows.append("%s %-5s rule=%s %s %s" % (e["hash"], e["class"], rules, what, name))
    return rows


def _toml(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[%s]" % ", ".join(_toml(x) for x in v)
    if isinstance(v, dict):
        # The torch plugin reports its library versions as a table: an inline
        # table keeps them readable as TOML, where str() wrote a Python repr.
        return "{%s}" % ", ".join(
            "%s = %s" % (json.dumps(str(k)), _toml(x)) for k, x in sorted(v.items())
        )
    # An escaped JSON string is a valid TOML basic string, as in hud-pack.toml.
    return json.dumps(str(v), ensure_ascii=True)


def scope_of(ups, font=None):
    """`any` when each upscaler gives one result on any machine, `host` when on
    this one, `none` otherwise: the weakest one sets it. An atlas drawn from a
    font of this machine's is at best `host`, whatever drew the rest."""
    order = ["any", "host", "none"]
    worst = max((order.index(u.reproducible_scope) for u in ups.values()), default=0)
    return order[max(worst, order.index("host") if font else 0)]


def _kernel(name):
    """The upscaler a treatment's name runs: `atlas` is the kernel the fit
    starts from."""
    return "xbr" if name == "atlas" else name


def upscalers_of(picked, config, strict=False):
    """(picked, {name: upscaler}, fell) for what the entries use, each known to
    run and to reach its scales, before a texture is read: a missing tool or a
    plugin of another contract costs nothing this way.

    A rule's upscaler this machine lacks (UpscalerMissing: no tool, plugin or
    model file) leaves its entries to their class's upscaler, the one that
    sized their scale; their other keys (dering, edges) stay. Such an entry's
    treatment says so in `fell_back`, so the input key and the record are not
    those of the build that had it. `fell` is {(rule's, class's): (count,
    why)}. `strict` (--no-fallback), a class's own upscaler, or any other
    error refuses the build."""
    ups, broken, out, fell = {}, {}, [], {}
    tables = config.get("upscaler", {})

    def resolve(name):
        if name in broken:
            raise broken[name]
        up = ups.get(name)
        if up is None:
            try:
                up = by_name(name, tables)
                # ready first: identity() reads the denoise twin off the
                # model's name, and with no model that is no config error.
                up.ready()
                up.identity()
            except UpscalerError as ex:
                broken[name] = ex
                raise
            ups[name] = up
        return up

    for e, t in picked:
        name = _kernel(t["upscaler"])
        try:
            try:
                up = resolve(name)
            except UpscalerMissing as ex:
                base = t.get("class_upscaler")
                if strict or base is None:
                    raise
                t = dict(t, upscaler=base, fell_back=t["upscaler"])
                n, _ = fell.get((name, base), (0, ""))
                fell[name, base] = (n + 1, str(ex))
                up = resolve(_kernel(base))
        except UpscalerError as ex:
            raise CliError(str(ex)) from ex
        if up.native_for(t["scale"]) is None:
            raise CliError(
                "%s cannot reach %dx: its scales are %s"
                % (up.name, t["scale"], ", ".join(str(s) for s in up.scales))
            )
        out.append((e, t))
    return out, ups, fell


def fallback_notes(fell):
    """The build summary's lines for what fell back, one per (rule's, class's)."""
    return [
        "%d textures fell back from %s to their class's %s: %s (--no-fallback refuses)"
        % (n, frm, to, why)
        for (frm, to), (n, why) in sorted(fell.items())
    ]


def notes_of(picked, ups):
    """What the treatments change of what was asked, each said once."""
    lines = []
    capped = sum(1 for _, t in picked if "clamped_from" in t)
    if capped:
        lines.append("%d textures at a lower scale than asked: max_side" % capped)
    split = collections.Counter(
        t["upscaler"]
        for _, t in picked
        if t["alpha"] == "native" and ups[_kernel(t["upscaler"])].alpha != "rgba"
    )
    for name, n in sorted(split.items()):
        lines.append("%d textures: %s drops alpha, so split and not native" % (n, name))
    for up in ups.values():
        if getattr(up, "warning", ""):
            lines.append(up.warning)
    return lines


def wrap_defaulted(picked, entries):
    """The names of the pack's entries (PackEntry) padded by edges.UNRECORDED
    on an axis no dump recorded a mode for. Only what made the pack counts: an
    entry left out was padded as nothing."""
    built = {p.hash for p in entries}
    return sorted(
        e["origins"][0]["name"] if e.get("origins") else e["hash"]
        for e, t in picked
        if int(pack_key(e), 16) in built and edges.defaulted(e, t["edges"])
    )


def dump_of(h, dumps):
    """The texture of the first dump with this hash's texels, or None."""
    return next(
        (d.textures[h] for d in dumps if h in d.textures and d.textures[h].path),
        None,
    )


# How often a run saw an entry: for `estimate` and the owner's reading, read by
# nothing that makes a pack, and raised by every scene added. Keep a fact out of
# this list unless the build never reads it, or a pack goes stale in silence.
COUNTS_ONLY = ("scenes", "uses", "draws")


def input_key(picked, dumps, ups, font, cfg):
    """{name: digest} of what the pack's bytes follow beyond the game files, the
    config's text and the CLI: each entry with its resolved treatment and every
    fact of it but COUNTS_ONLY, the dump file its texels would come from, the
    game's HUD table, the font's bytes, the tools' and models' bytes. A moved
    class pattern or a new dump lands here, through what it did to an entry;
    one that changed no entry costs no rebuild."""
    rows = []
    for e, t in sorted(picked, key=lambda p: p[0]["hash"]):
        tex = dump_of(e["hash"], dumps)
        facts = {k: v for k, v in e.items() if k not in COUNTS_ONLY}
        # class_upscaler says what a fallback would be, not what ran: `upscaler`
        # and `fell_back` say that. Left out, a new class upscaler does not
        # rebuild the entries a rule's upscaler ran for, which it never touched.
        treat = {k: v for k, v in t.items() if k != "class_upscaler"}
        path = xti_of(e["hash"], dumps) if e.get("recolour") else tex.path if tex else None
        rows.append([facts, treat, buildstate.sha256_file(path) if path else ""])
    atlas = cfg["hud"] if any(t["upscaler"] == "atlas" for _, t in picked) else {}
    return {
        "entries": buildstate.digest(rows),
        "hud": buildstate.digest(atlas),
        "font": buildstate.sha256_file(font[0]) if font else "",
        "tools": buildstate.digest(
            {k: u.input_key() for k, u in ups.items() if u.kind != "builtin"}
        ),
    }


def record_text(entries, ctx):
    """textures-pack.toml: the owner's record of the pack; the runtime never
    reads it. Names, hashes and identities, no texel, path or URL."""
    lines = [
        "# Texture pack record, written by xbr enhance textures build. The pack is made",
        "# from your own game files: keep it private.",
        "schema = 1",
        "tool = %s" % _toml(ctx["tool"]),
        "scale = %d" % ctx["scale"],
        "text_scale = %d" % ctx["text_scale"],
        "preset = %s" % _toml(ctx["preset"]),
        "xbe_sha256 = %s" % _toml(ctx["xbe_sha256"]),
        "pack_sha256 = %s" % _toml(ctx["pack_sha256"]),
        "config_path = %s" % _toml(ctx["config_path"]),
        "config_sha256 = %s" % _toml(ctx["config_sha256"]),
        "config = %s" % _toml(ctx["config_sha256"]),
        "reproducible = %s" % _toml(ctx["scope"] == "any"),
        "reproducible_scope = %s" % _toml(ctx["scope"]),
        "languages = [%s]" % ", ".join(_toml(x) for x in ctx["languages"]),
        "only = [%s]" % ", ".join(_toml(x) for x in ctx["only"]),
        "# World entries no dump recorded an address mode for, padded as wrap.",
        "wrap_defaulted = %d" % ctx.get("wrap_defaulted", 0),
        "fell_back = %d" % len(ctx.get("fell_back", {})),
        "entries = %d" % len(entries),
        "# Level-0 keys shared by textures of other names: one entry was kept.",
        "shared_top_keys = %d" % len(ctx.get("shared_top", ())),
        "dropped_top_keys = %d" % len(ctx.get("dropped_top", ())),
    ]
    font = ctx.get("font")
    if font:
        lines.append("font = %s" % _toml(font["name"]))
        if font.get("face"):
            lines.append("font_face = %s" % _toml(font["face"]))
        lines.append("font_sha256 = %s" % _toml(font["sha256"]))
    lines.append("")
    stats = pack.kind_stats(entries)
    for k in pack.ALL_KINDS:
        if k not in stats:
            continue
        n, bc, size = stats[k]
        blocks = sum(1 for e in entries if pack.ALL_KINDS[e.kind] == k and (e.bc1 or e.bc3))
        lines += [
            "[classes.%s]" % ("ui" if k == "art" else k),
            "entries = %d" % n,
            "block_entries = %d" % blocks,
            "bytes = %d" % size,
            "",
        ]
        del bc
    for name, up in sorted(ctx["upscalers"].items()):
        lines.append("[upscaler.%s]" % name)
        ident = up.identity()
        lines += ["%s = %s" % (k, _toml(v)) for k, v in sorted(ident.items())]
        if up.kind == "command" and "model_sha256" not in ident:
            # An ncnn tool reports nothing of its model: the files the build
            # hashed for the pack's key say which bytes made it.
            files = up.model_files()
            if files:
                lines.append("model_files = %s" % _toml(files))
        lines.append("")
    for e in sorted(entries, key=lambda x: x.hash):
        lines += [
            "[[entry]]",
            'hash = "%016X"' % e.hash,
            "name = %s" % _toml(e.name.replace("\\", "/")),
            "source = %s" % _toml(e.source),
            "guest = [%d, %d]" % e.guest,
            "size = [%d, %d]" % (e.width, e.height),
            "levels = %d" % e.levels,
            'kind = "%s"' % pack.ALL_KINDS[e.kind],
            'encode = "%s"' % ("bc3" if e.bc3 else "bc1" if e.bc1 else "raw"),
        ]
        if e.detile:
            lines.append('detile = "hex"')
        if e.recolour:
            lines.append("recolour = true")
        if e.blend:
            lines.append("mip_blend = true")
        if not e.alpha_exact:
            # The upscaler's alpha as it came, near-0 film and all.
            lines.append("alpha_exact = false")
        sh = e.sharpen
        if sh:
            r, a256, th = sharpen.params(sh)
            lines.append(
                "sharpen = { radius = %d, amount_256ths = %d, threshold = %d }" % (r, a256, th)
            )
        lines += [
            'texels_sha256 = "%s"' % e.texels_sha256,
        ]
        if e.hash in ctx.get("fell_back", {}):
            # The rule's upscaler this machine lacked: the class's ran instead.
            lines.append("fell_back_from = %s" % _toml(ctx["fell_back"][e.hash]))
        lines.append("")
    for s in ctx.get("shared_top", ()):
        lines += [
            "[[shared_top]]",
            'key = "%s"' % s["key"],
            "chosen = %s" % _toml(s["chosen"]),
            "names = [%s]" % ", ".join(_toml(n) for n in s["names"]),
            "",
        ]
    for d in ctx.get("dropped_top", ()):
        lines += [
            "[[dropped_top]]",
            'key = "%s"' % d["key"],
            "built = [%s]" % ", ".join(_toml(n) for n in d["built"]),
            "skipped = [%s]" % ", ".join(_toml(n) for n in d["skipped"]),
            "",
        ]
    return "\n".join(lines)


def _done(fn, arg):
    """fn(arg) as a finished future: jobs 1 runs everything in the parent."""
    f = concurrent.futures.Future()
    try:
        f.set_result(fn(arg))
    except Exception as ex:  # noqa: BLE001
        # Raised where the parent reads it, as a pool's would be.
        f.set_exception(ex)
    return f


class Lanes:
    """The build's one process pool and its one upscale thread, made once
    for the whole build. A pool per batch cost Windows a spawn of every
    worker per 64 textures, and one made inside another's window broke
    there at 16 jobs (WinError 6 in the queue's semaphore). The thread runs
    a batch backend's calls one after another, so the GPU has the next batch
    while the pool crops and encodes the last; jobs 1 runs all of it here."""

    def __init__(self, jobs, pool=None):
        self.jobs = jobs
        pool = pool or concurrent.futures.ProcessPoolExecutor
        self.pool = pool(max_workers=jobs) if jobs > 1 else None
        try:
            self.lane = (
                concurrent.futures.ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="xbr-upscale"
                )
                if jobs > 1
                else None
            )
        except BaseException:
            if self.pool is not None:
                self.pool.shutdown(wait=True, cancel_futures=True)
            raise
        self.resident = {}  # id(plugin) -> Resident
        # The first batch's failure: the batches queued behind it say it
        # again rather than run, so a tool that fails or hangs costs one
        # timeout, not one a queued batch.
        self.failure = ""

    def submit(self, fn, arg):
        return self.pool.submit(fn, arg) if self.pool else _done(fn, arg)

    def upscale(self, fn, arg):
        run = functools.partial(self._guarded, fn)
        return self.lane.submit(run, arg) if self.lane else _done(run, arg)

    def _guarded(self, fn, arg):
        if self.failure:
            raise CliError(self.failure)
        try:
            return fn(arg)
        except Exception as ex:
            self.failure = self.failure or str(ex)
            raise

    def backend(self, up):
        """What runs a batch of `up`: the torch plugin as one worker for the
        whole build (its model loaded once; a process per batch started
        Python, torch and CUDA again every 64 textures), anything else as it
        is. The worker runs the image through the same forward as the
        folder mode, so a texture's bytes are the same either way. A
        template of the owner's own is run as written: the worker would
        drop what it adds."""
        if (
            not getattr(up, "is_plugin", False)
            or up.mode != "dir"
            or up.min_side
            or "template" in up.table
        ):
            return up
        r = self.resident.get(id(up))
        if r is None:
            r = self.resident[id(up)] = Resident(up)
        return r

    def close(self, failed=False):
        # A failure drops what has not started and kills a worker in a
        # frame; a folder call already running runs out, within its own
        # timeout.
        if failed:
            self.failure = self.failure or "the build stopped"
            for r in self.resident.values():
                r.kill()
        for ex in (self.lane, self.pool):
            if ex is not None:
                ex.shutdown(wait=True, cancel_futures=failed)
        self.pool = self.lane = None
        for r in self.resident.values():
            r.stop()
        self.resident = {}

    def __enter__(self):
        return self

    def __exit__(self, kind, value, tb):
        self.close(failed=kind is not None)


class Watch:
    """A call's timeout over a child it may not have yet: the timer starts
    before the spawn, so a model load that hangs is cut too. It kills, never
    clears, the child: the thread in its frame sees the end of its output."""

    def __init__(self, seconds):
        self.lock = threading.Lock()
        self.proc = None
        self.fired = False
        self.timer = threading.Timer(seconds, self.fire)
        self.timer.daemon = True
        self.timer.start()

    def fire(self):
        with self.lock:
            self.fired = True
            p = self.proc
        if p is not None:
            p.kill()

    def hold(self, proc):
        with self.lock:
            self.proc = proc
            fired = self.fired
        if fired:
            proc.kill()

    def cancel(self):
        self.timer.cancel()


class Resident(Upscaler):
    """A plugin's batches through its `worker` mode (serve.Worker), one
    image a frame. The record still says what ran: the worker's load answer
    is the report the folder mode prints, taken the same way, once a build
    (one worker, one load)."""

    def __init__(self, cmd):
        self.cmd = cmd
        self.name = cmd.name
        self.kind = cmd.kind
        self.alpha = cmd.alpha
        self.scales = tuple(cmd.scales)
        self.batch = cmd.batch
        self.table = cmd.table
        self.worker = None
        self.watch = None

    def upscale(self, images, scale, params=None):
        from .serve import Worker

        # The folder mode's timeout is per call, its start and a batch: the
        # same here, from before the spawn.
        watch = self.watch = Watch(self.cmd.timeout)
        try:
            if self.worker is None:
                w = Worker(self.cmd)
                try:
                    w.start(on_spawn=watch.hold)
                except BaseException:
                    w.abort()
                    raise
                self.worker = w
                # Sorted as the folder mode prints it: the record keeps a
                # nested dict (versions) in the order it was read.
                self.cmd._take_report(json.dumps(w.report, sort_keys=True))
            elif self.worker.proc is None:
                raise UpscalerError("%s: the worker stopped" % self.name)
            else:
                watch.hold(self.worker.proc)
            return [
                (w * scale, h * scale, self.worker.upscale_one(w, h, px, scale, None))
                for w, h, px in images
            ]
        except UpscalerError as ex:
            if watch.fired:
                raise UpscalerError("%s: over its %d s" % (self.name, self.cmd.timeout)) from ex
            raise
        finally:
            watch.cancel()
            self.watch = None

    def kill(self):
        """From the parent, on a failure: the child dies under the thread,
        which then ends its frame and raises."""
        watch = self.watch
        if watch is not None:
            watch.fire()
        elif self.worker is not None and self.worker.proc is not None:
            self.worker.proc.kill()

    def stop(self):
        if self.worker is not None:
            self.worker.stop()
            self.worker = None


def _run_batch(arg):
    """A batch backend's calls, one per native scale, in the upscale thread:
    (finish tasks, seconds). The seconds are the upscaler's own, with its
    start-up, which is what an estimate pays."""
    up, table, pending = arg
    t0 = TIMED()
    queues = {}
    try:
        for nat in sorted({job.native for job, _, _, _ in pending}):
            group = [i for job, _, _, imgs in pending if job.native == nat for i in imgs]
            queues[nat] = iter(up.upscale(group, nat, table))
    except UpscalerError as ex:
        raise CliError(str(ex)) from ex
    tasks = [(job, [next(queues[job.native]) for _ in imgs], e, t) for job, e, t, imgs in pending]
    return tasks, TIMED() - t0


class Build:
    """One build's state. `run` puts each entry's payload in the spill file, in
    the order they finish; pack.write puts them in hash order, so the bytes do
    not depend on the job count."""

    def __init__(
        self, picked, config, cfg, feeders, dumps, spill, jobs, font=None, ups=None, each_note=False
    ):
        self.config = config
        self.each_note = each_note
        self.cfg = cfg
        self.feeders = feeders
        self.dumps = dumps
        self.spill = spill
        self.jobs = jobs
        self.font = font  # (path, face) when a font was found
        self.entries = []
        self.notes = collections.Counter()
        self.upscalers = dict(ups or {})
        self.steps = collections.Counter()
        self.upscale_seconds = collections.Counter()
        self.texels = collections.Counter()
        self.left_out = []
        self.font_info = None
        self.peaks = []
        self.by_hash = {e["hash"]: (e, t) for e, t in picked}
        # Treatments _sources changed for the build (an apron and its chain):
        # the batch path finishes from the hash, so it reads them here.
        self.treats = {}

    def _up(self, name):
        u = self.upscalers.get(name)
        if u is None:
            try:
                u = by_name(name, self.config.get("upscaler", {}))
            except UpscalerError as ex:
                raise CliError(str(ex)) from ex
            self.upscalers[name] = u
        return u

    def _add(self, r, source):
        h, w, ht, uw, uh, done, seconds, upscale_s, _, _, (mark, why) = r
        levels, payload, is_bc3, is_bc1, notes = done
        if why:
            notes = list(notes) + [why]
        e, t = self.by_hash[h]
        t = self.treats.get(h, t)
        label = e["origins"][0]["name"] if e.get("origins") else h
        for n in notes:
            # One count per kind of note: a game has dozens of each, and the
            # names are for whoever asks (--notes).
            self.notes[n if "whole" not in n else "not whole blocks, kept raw"] += 1
            if self.each_note:
                host.say("%s: %s" % (label, n))
        entry = pack.PackEntry(
            int(pack_key(e), 16),
            uw,
            uh,
            None,
            levels=levels,
            name=label,
            source=source,
            guest=(w, ht),
            kind=KIND[t.get("kind_as", e["class"])],
            bc3=is_bc3,
            bc1=is_bc1,
            detile=mark,
            recolour=bool(e.get("recolour")),
            # A guest-sized chain is for 2D drawn minified: the runtime
            # blends its levels rather than snapping to the nearest. Only
            # where it takes the entry's scale (an exact multiple), else the
            # mark would ask for a chain the runtime never forces.
            blend=t["mips"] == "guest" and levels > 1 and classes.pack_scale(uw, w) > 1,
        )
        # For the record: the pass changed the texels, the config says how.
        entry.sharpen = t.get("sharpen")
        entry.alpha_exact = t.get("alpha_exact", True)
        self.spill.add(entry, payload)
        self.entries.append(entry)
        for k, v in seconds.items():
            self.steps[k] += v
        self.upscale_seconds[source] += upscale_s
        self.texels[source] += w * ht

    def _font_entry(self, e, t, src):
        """In the parent: the atlas fit reads the upscale's result as a whole."""
        from . import hud

        w, h, rgba = decode_source(src)
        up = self._up("xbr")
        job = make_job(up, w, h, rgba, t, e)
        uw, uh, out = job.finish(up.upscale(job.images(), job.native, {}))

        class It:
            pass

        it = It()
        it.rgba, it.entry = (w, h, rgba), It()
        it.entry.path = e["origins"][0]["name"] if e.get("origins") else e["hash"]
        fit, n, self.font_info = hud.render_font(
            it, out, self.cfg["hud"], self.font[0], self.font[1], t["scale"]
        )
        host.say(
            "%s: %d glyphs rendered from %s"
            % (it.entry.path, n, self.font_info.get("face") or self.font_info["name"])
        )
        done = encode_chain(uw, uh, fit, e, t, job.seconds)
        return (
            (e["hash"], w, h, uw, uh, done, job.seconds, 0.0, 0.0, 0, (False, None)),
            "font (%d glyphs)" % n,
        )

    def _aprons(self):
        """{hash: {side: rgba}} of the edges another entry is drawn against
        (seams.py), read from the texels of the entries that share a picture's
        name: a pass of their own, since an apron is the neighbour's."""
        for name, n in seams.crowded(self.by_hash).items():
            host.say(
                "%s: %d textures share the name, past %d: no aprons"
                % (name, n, seams.FAMILY_MAX)
            )
        fams = seams.families(self.by_hash)
        subset = {h: self.by_hash[h] for hs in fams.values() for h in hs}
        if not subset:
            return {}
        tiles = {}
        for e, _t, src in sources_of(subset, self.feeders, self.dumps):
            if src is not None and src[0] != "plane":
                tiles[e["hash"]] = decode_source(src)
        out = {}
        for hs in fams.values():
            out.update(seams.aprons({h: tiles[h] for h in hs if h in tiles}))
        n = sum(1 for v in out.values() for k in v if "-" not in k)
        if n:
            capped = sum(1 for h in out if self.by_hash[h][1]["mips"] == "full")
            host.say(
                "%d edges of %d textures padded with their neighbour's texels"
                "%s" % (n, len(out), ", %d chains kept at the guest's levels" % capped if capped else "")
            )
        return out

    def _sources(self):
        """(kind, upscaler, task) per entry, in the sources' order: `work` a
        built-in's whole entry, `prep` a batch backend's up to its images. A
        font fit is done here, in the parent."""
        aprons = self._aprons()
        for e, t, src in sources_of(self.by_hash, self.feeders, self.dumps):
            if src is None:
                self.left_out.append(e)
                continue
            if e["hash"] in aprons:
                # A copy: the picked treatment is the input key's, and holds no texels.
                t = dict(t, aprons=aprons[e["hash"]], mips=seams.mips(t["mips"]))
                self.treats[e["hash"]] = t
            name = t["upscaler"]
            if name == "atlas":
                if self.font:
                    r, source = self._font_entry(e, t, src)
                    self._add(r, source)
                    continue
                name = "xbr"
            up = self._up(name)
            if up.kind == "builtin":
                yield "work", name, (e, t, src, name, params_of(self.config, up))
            else:
                yield "prep", name, (e, t, src, Shape(up))

    def run(self, lanes=None):
        with lanes or Lanes(self.jobs) as ln:
            self._drive(ln)

    def _drive(self, lanes):
        """Everything through one pool: at most two tasks a worker in flight
        (the parent holds a window, never a game's textures) and at most
        BACKLOG batches made and not yet finished. A batch backend's
        textures are batched in the sources' order whatever order the pool
        prepares them in, so a batch holds what it did when the parent did
        it all; the pack sorts its entries by hash, so the order they finish
        in changes no byte."""
        window = 2 * lanes.jobs
        work = {}  # pool future -> (kind, upscaler)
        preps = collections.defaultdict(collections.deque)  # prepared, in order
        queues = collections.defaultdict(list)
        batches = {}  # upscale future -> upscaler
        sources = self._sources()
        more = True

        def flush(name):
            table = self.config.get("upscaler", {}).get(name, {})
            up = lanes.backend(self._up(name))
            batches[lanes.upscale(_run_batch, (up, table, queues[name]))] = name
            queues[name] = []

        def full(name):
            return sum(len(x[3]) for x in queues[name]) >= self._up(name).batch

        def held():
            # In the pool, or prepared and waiting behind a slower one: the
            # window bounds both, or a slow head lets the parent read on.
            return len(work.keys() | {f for q in preps.values() for f in q})

        while True:
            while more and held() < window and len(batches) < BACKLOG:
                try:
                    kind, name, task = next(sources)
                except StopIteration:
                    more = False
                    break
                f = lanes.submit(_work if kind == "work" else _prep_task, task)
                work[f] = (kind, name)
                if kind == "prep":
                    preps[name].append(f)
            # A full batch waits for room in the backlog, and the prepared
            # textures behind it wait in the window.
            for name, q in preps.items():
                while q and q[0].done():
                    if full(name):
                        if len(batches) >= BACKLOG:
                            break
                        flush(name)
                    h, job, imgs, peak = q.popleft().result()
                    self.peaks.append(peak)
                    e, t = self.by_hash[h]
                    queues[name].append((job, e, self.treats.get(h, t), imgs))
                if full(name) and len(batches) < BACKLOG:
                    flush(name)
            if not more and not any(preps.values()):
                for name in [n for n, q in queues.items() if q]:
                    if len(batches) < BACKLOG:
                        flush(name)
                if not work and not batches and not any(queues.values()):
                    return
            done, _ = concurrent.futures.wait(
                list(work) + list(batches), return_when=concurrent.futures.FIRST_COMPLETED
            )
            for f in done:
                if f in batches:
                    name = batches.pop(f)
                    tasks, seconds = f.result()
                    self.upscale_seconds[name] += seconds
                    for task in tasks:
                        work[lanes.submit(_finish_task, task)] = ("finish", name)
                    continue
                kind, name = work.pop(f)
                if kind == "prep":
                    continue  # taken in order above, once the ones before it are
                r = f.result()
                # The worker's peak memory sits before the detile mark.
                self.peaks.append(r[9])
                self._add(r, name)


def save_timings(b, logs):
    """Rows for the next estimate (D6): a step's seconds per megatexel of the
    guest texels that went through it."""
    total = sum(b.texels.values())
    for name, s in b.upscale_seconds.items():
        if s and b.texels[name]:
            estimate.save_rate(logs, name, s / (b.texels[name] / 1e6))
    if total:
        for k, s in b.steps.items():
            if s:
                estimate.save_rate(logs, k, s / (total / 1e6))


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def header_scales(preset, picked, cfg):
    """(scale, text scale) of the header, which the runtime only logs: a text
    scale is said when it differs from the rest's."""
    if preset == "hud":
        scale = cfg["hud"].get("scale", 4)
    else:
        scale = max((t["scale"] for e, t in picked if e["class"] != "text"), default=0)
    text = max((t["scale"] for e, t in picked if e["class"] == "text"), default=0)
    return scale or text, text if text and text != scale else 0
