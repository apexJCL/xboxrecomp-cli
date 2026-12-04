"""The `afs` source: CRI AFS archives under globs of game_files.

  "AFS\\0", u32 count, count x (u32 offset, u32 size), then (u32 offset,
  u32 size) of the name table; when that pair is zero, the same pair sits
  in the 8 bytes before the first entry's data. The name table has one
  0x30-byte row per entry: a 32-byte name (NUL-padded), six u16 date
  fields and the u32 size.

An entry is named `<archive>/<name>`, the archive's path below game_files
(`data/a.afs/tex.bin`); an archive with no name table, or a row
with an empty or repeated name, names it `#<index>`. With a `codec`, each
entry that is not already an offset table is decoded first; with a `split`,
an entry that splits is read as its subfiles, `<entry>/<slot>`. An entry the
codec or the split refuses is read as it is: the readers then list it, by
its magic, as nothing they know, or take it by its own magic (a bare TIM2).
Each entry is decoded once per walk, and the walk is the source's `items()`.
"""

import fnmatch
import os
import struct

from .. import packed
from .base import Entry, Source, SourceError

MAGIC = b"AFS\x00"
NAME_ROW = 0x30
# More entries than any disc archive holds: a header that says more is not
# an AFS archive's.
MAX_ENTRIES = 1 << 20


def read_index(f, size):
    """[(name or "", offset, size)] of an open AFS file of `size` bytes;
    SourceError when it is not one."""
    head = f.read(8)
    if len(head) < 8 or head[:4] != MAGIC:
        raise SourceError("not an AFS archive")
    n = struct.unpack_from("<I", head, 4)[0]
    if n > MAX_ENTRIES:
        raise SourceError("%d entries" % n)
    table = f.read(8 * n + 8)
    if len(table) < 8 * n + 8:
        raise SourceError("the entry table runs past the end")
    rows = [struct.unpack_from("<II", table, 8 * i) for i in range(n)]
    for i, (o, s) in enumerate(rows):
        if o + s > size:
            raise SourceError("entry %d: %d bytes at %d run past the end" % (i, s, o))
    nt_off, nt_size = struct.unpack_from("<II", table, 8 * n)
    used = [o for o, s in rows if s]
    if not nt_off and used and min(used) >= 8:
        f.seek(min(used) - 8)
        nt_off, nt_size = struct.unpack("<II", f.read(8))
    names = [""] * n
    if nt_off and nt_size >= NAME_ROW * n and nt_off + NAME_ROW * n <= size:
        f.seek(nt_off)
        nt = f.read(NAME_ROW * n)
        for i in range(n):
            raw = nt[NAME_ROW * i : NAME_ROW * i + 32].split(b"\x00")[0]
            names[i] = raw.decode("latin-1")
    seen = set()
    out = []
    for i, (o, s) in enumerate(rows):
        name = names[i]
        key = name.lower()
        if not name or "/" in name or "\\" in name or key in seen:
            name = "#%d" % i
        seen.add(name.lower())
        out.append((name, o, s))
    return out


class AfsSource(Source):
    """The entries of every archive the globs name, decoded and split as the
    game's [enhance.textures] says."""

    def __init__(self, game_files, patterns, codec="", split=""):
        self.name = "afs"
        self.label = game_files
        if codec and codec not in packed.CODECS:
            raise SourceError("codec %r: one of %s" % (codec, ", ".join(packed.CODECS)))
        if split and split not in packed.SPLITS:
            raise SourceError("split %r: one of %s" % (split, ", ".join(packed.SPLITS)))
        self._codec = packed.CODECS.get(codec)
        self._split = packed.SPLITS.get(split)
        root = os.path.realpath(game_files)
        if not os.path.isdir(root):
            raise SourceError("%s: no such folder" % game_files)
        pats = [p.lower().replace("\\", "/") for p in patterns]
        self.archives = []
        self._rows = []
        for top, dirs, files in os.walk(root):
            dirs.sort()
            for f in sorted(files):
                full = os.path.join(top, f)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if not any(fnmatch.fnmatchcase(rel.lower(), p) for p in pats):
                    continue
                real = os.path.realpath(full)
                if os.path.commonpath([root, real]) != root:
                    continue
                with open(real, "rb") as fh:
                    try:
                        rows = read_index(fh, os.path.getsize(real))
                    except SourceError as e:
                        raise SourceError("%s: %s" % (full, e)) from e
                self.archives.append((rel, real))
                self._rows += [(Entry(rel + "/" + name, o, s), real) for name, o, s in rows]
        self.entries = [e for e, _ in self._rows]
        if not self.archives:
            raise SourceError("%s: no AFS archive matches %s" % (game_files, ", ".join(patterns)))

    def _raw(self, real, entry):
        with open(real, "rb") as f:
            f.seek(entry.offset)
            data = f.read(entry.size)
        if len(data) != entry.size:
            raise SourceError("%s: %d of %d bytes" % (entry.name, len(data), entry.size))
        return data

    def unpack(self, data):
        """[(suffix, bytes)]: the entry as the readers see it. "" is the
        entry itself; a split gives "/<slot>" per subfile. A stored table
        splits as it is; otherwise the codec's output, when it decodes (and,
        with a split, splits); otherwise the bytes as stored."""
        if self._split:
            try:
                return [("/%d" % k, sub) for k, sub in self._split(data)]
            except packed.PackedError:
                pass
        if self._codec:
            try:
                out = self._codec(data)
            except packed.PackedError:
                return [("", data)]
            if not self._split:
                return [("", out)]
            try:
                return [("/%d" % k, sub) for k, sub in self._split(out)]
            except packed.PackedError:
                pass
        return [("", data)]

    def read(self, entry):
        """An entry's bytes as stored (before the codec): `entry` is one of
        `entries`'s first items."""
        for e, real in self._rows:
            if e is entry:
                return self._raw(real, e)
        raise SourceError("%s: not an entry of this source" % entry.name)

    def items(self):
        for e, real in self._rows:
            for suffix, data in self.unpack(self._raw(real, e)):
                yield e.path + suffix, data
