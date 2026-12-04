"""Packed entries: the codecs and splitters an archive source applies to an
entry before its bytes are read for textures. Each is named by its form, not
by a game, and a game's [enhance.textures] `codec` and `split` pick them.

  lz16w    an LZ over 16-bit words. Groups of a u16 LE flag word and 16
           items, the first item under bit 15. A clear bit is a literal
           word (2 bytes). A set bit is a token u16 LE t: copy t >> 11 words
           from t & 0x7FF words back; a length of 0 takes the next u16 as
           the length, in words; a distance of 0 ends the stream (whatever its
           length bits).
  offsets  a table of u32 LE offsets at the start of the entry. The first
           offset is the table's own length, 0xFFFFFFFF marks an unused
           slot, and each subfile runs to the next used offset (the last
           to the end). Subfiles are named by their slot.

A codec that fails, or a table that does not fit, raises PackedError and is
never guessed past: the afs source then reads the entry as stored, and the
readers take it by its own magic or list it as nothing they know.
"""

import struct

# The most one entry may decode to: a texture archive's packed file is a few
# MB, and a corrupt or foreign stream must not fill the memory.
MAX_OUT = 64 << 20
# The longest offset table read: 1024 slots.
MAX_TABLE = 0x1000


class PackedError(ValueError):
    pass


def lz16w(src, limit=MAX_OUT):
    """`src` decoded; PackedError when it is not such a stream."""
    out = bytearray()
    i, n = 0, len(src)
    while i + 2 <= n:
        flags = src[i] | src[i + 1] << 8
        i += 2
        for k in range(16):
            if i + 2 > n:
                break
            if flags & (0x8000 >> k):
                t = src[i] | src[i + 1] << 8
                i += 2
                back = (t & 0x7FF) * 2
                if back == 0:
                    return bytes(out)
                words = t >> 11
                if words == 0:
                    if i + 2 > n:
                        raise PackedError("lz16w: a long token past the end at %d" % (i - 2))
                    words = src[i] | src[i + 1] << 8
                    i += 2
                if back > len(out):
                    raise PackedError(
                        "lz16w: a copy from %d bytes back at output %d" % (back, len(out))
                    )
                size = words * 2
                if len(out) + size > limit:
                    raise PackedError("lz16w: more than %d MB" % (limit >> 20))
                start = len(out) - back
                if back >= size:
                    out += out[start : start + size]
                else:
                    # An overlapping copy repeats the last `back` bytes.
                    for j in range(size):
                        out.append(out[start + j])
            else:
                out += src[i : i + 2]
                i += 2
                if len(out) > limit:
                    raise PackedError("lz16w: more than %d MB" % (limit >> 20))
    raise PackedError("lz16w: no end mark")


def offsets(data):
    """[(slot, bytes)] of an offset table's subfiles; PackedError when `data`
    does not start with one."""
    if len(data) < 4:
        raise PackedError("offsets: %d bytes" % len(data))
    first = struct.unpack_from("<I", data)[0]
    if first < 4 or first % 4 or first > MAX_TABLE or first > len(data):
        raise PackedError("offsets: no table (first word %#x)" % first)
    slots = struct.unpack_from("<%dI" % (first // 4), data)
    used = [(k, o) for k, o in enumerate(slots) if o != 0xFFFFFFFF]
    if not used or used[0][1] != first:
        raise PackedError("offsets: the first used offset is not the table's end")
    for (_, a), (_, b) in zip(used, used[1:]):
        if b < a:
            raise PackedError("offsets: %#x after %#x" % (b, a))
    if used[-1][1] > len(data):
        raise PackedError("offsets: %#x past the entry's %d bytes" % (used[-1][1], len(data)))
    ends = [o for _, o in used[1:]] + [len(data)]
    return [(k, data[o:e]) for (k, o), e in zip(used, ends)]


CODECS = {"lz16w": lz16w}
SPLITS = {"offsets": offsets}
