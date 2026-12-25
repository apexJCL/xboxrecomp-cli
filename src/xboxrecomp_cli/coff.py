"""COFF archives (.lib) and objects, read with the standard library: what
`xdklib` needs to match a library's functions against a game (xdklib.py).

An archive is `!<arch>\\n` then members, each a 60-byte header and its data
(even-padded): the linker members (`/`), the long-name table (`//`), then
the objects. An object holds sections (raw data, relocations), a symbol
table with auxiliary records, and a string table after it. Short import
objects and anonymous (LTCG) objects start 00 00 FF FF and are skipped.
"""

import struct
from collections import namedtuple

from .host import CliError

MACHINE_I386 = 0x14C
SCN_CNT_CODE = 0x20
SCN_LNK_COMDAT = 0x1000
CLASS_EXTERNAL = 2
CLASS_STATIC = 3
TYPE_FUNCTION = 0x20
# i386 relocation types and how many bytes each patches.
REL_SIZES = {0x06: 4, 0x07: 4, 0x0A: 2, 0x0B: 4, 0x14: 4, 0x0C: 4, 0x0D: 4}
REL32 = 0x14
DIR32 = 0x06

Section = namedtuple("Section", "name data relocs flags")
Reloc = namedtuple("Reloc", "offset symbol type")
Symbol = namedtuple("Symbol", "name value section type cls")
# One function of an object: its symbol name, its code bytes, the mask
# (1 = a byte the linker patches), and the relocations in its range
# (offsets relative to the function).
Function = namedtuple("Function", "name code mask relocs member")


class CoffError(CliError):
    pass


def members(data):
    """[(member name, bytes)] of an archive's objects."""
    if data[:8] != b"!<arch>\n":
        raise CoffError("not a COFF archive")
    out, i, longnames = [], 8, b""
    while i + 60 <= len(data):
        head = data[i : i + 60]
        name = head[:16].rstrip(b" ")
        try:
            size = int(head[48:58].strip())
        except ValueError as e:
            raise CoffError("bad member header at %d" % i) from e
        body = data[i + 60 : i + 60 + size]
        if name == b"//":
            longnames = body
        elif name != b"/":
            if name.startswith(b"/") and name[1:].isdigit():
                # Names end in NUL (Microsoft's lib) or "/\n" (GNU ar).
                off = int(name[1:])
                end = min(
                    (e for e in (longnames.find(b"\0", off), longnames.find(b"\n", off)) if e >= 0),
                    default=len(longnames),
                )
                name = longnames[off:end].rstrip(b"/")
            out.append((name.rstrip(b"/").decode("latin-1"), body))
        i += 60 + size + (size & 1)
    return out


def parse_object(obj):
    """(sections, symbols) of one i386 object, or None for anything else.
    symbols is indexed like the symbol table (aux records are None)."""
    if len(obj) < 20:
        return None
    machine, nsec, _ts, symoff, nsym, opt, _chars = struct.unpack_from("<HHIIIHH", obj, 0)
    if machine != MACHINE_I386:
        return None
    strtab = symoff + nsym * 18

    def string(off):
        end = obj.find(b"\0", strtab + off)
        return obj[strtab + off : end].decode("latin-1")

    sections = []
    base = 20 + opt
    for s in range(nsec):
        o = base + s * 40
        raw_name = obj[o : o + 8].rstrip(b"\0")
        name = raw_name.decode("latin-1")
        if name.startswith("/") and name[1:].isdigit():
            name = string(int(name[1:]))
        _vs, _va, size, ptr, rptr, _lptr, nrel, _nl, flags = struct.unpack_from(
            "<6I2HI", obj, o + 8
        )
        data = obj[ptr : ptr + size] if ptr else b""
        relocs = []
        for r in range(nrel):
            off, sym, typ = struct.unpack_from("<IIH", obj, rptr + r * 10)
            relocs.append(Reloc(off, sym, typ))
        sections.append(Section(name, data, relocs, flags))
    symbols, k = [], 0
    while k < nsym:
        rec = obj[symoff + k * 18 : symoff + k * 18 + 18]
        if rec[:4] == b"\0\0\0\0":
            name = string(struct.unpack_from("<I", rec, 4)[0])
        else:
            name = rec[:8].rstrip(b"\0").decode("latin-1")
        value, secnum, typ, cls, naux = struct.unpack_from("<IhHBB", rec, 8)
        symbols.append(Symbol(name, value, secnum, typ, cls))
        symbols += [None] * naux
        k += 1 + naux
    return sections, symbols


def _trim(code, mask):
    """Without the trailing padding (int3, nop) that follows a function."""
    n = len(code)
    while n and code[n - 1] in (0xCC, 0x90) and not mask[n - 1]:
        n -= 1
    return n


def functions(name, obj):
    """[Function] of one object: each function symbol (external or static)
    in a code section, from its offset to the next function symbol of the section
    (a COMDAT section, /Gy, holds one), relocated bytes masked."""
    parsed = parse_object(obj)
    if parsed is None:
        return []
    sections, symbols = parsed
    by_sec = {}
    for s in symbols:
        if s is None or s.section <= 0 or s.section > len(sections):
            continue
        sec = sections[s.section - 1]
        if not sec.flags & SCN_CNT_CODE:
            continue
        if s.cls in (CLASS_EXTERNAL, CLASS_STATIC) and s.type & 0xF0 == TYPE_FUNCTION:
            by_sec.setdefault(s.section, []).append(s)
    out = []
    for secnum, syms in by_sec.items():
        sec = sections[secnum - 1]
        mask = bytearray(len(sec.data))
        for r in sec.relocs:
            for j in range(REL_SIZES.get(r.type, 4)):
                if r.offset + j < len(mask):
                    mask[r.offset + j] = 1
        starts = sorted({s.value for s in syms})
        for s in syms:
            # A static function has its name too (XapiFoo in xapi's
            # objects); a section symbol (.text) has no function type.
            k = starts.index(s.value)
            end = starts[k + 1] if k + 1 < len(starts) else len(sec.data)
            code, m = sec.data[s.value : end], mask[s.value : end]
            n = _trim(code, m)
            if not n:
                continue
            rel = []
            for r in sec.relocs:
                if s.value <= r.offset < s.value + n:
                    target = symbols[r.symbol] if r.symbol < len(symbols) else None
                    rel.append((r.offset - s.value, target, r.type))
            out.append(Function(s.name, bytes(code[:n]), bytes(m[:n]), rel, name))
    return out


def library(data):
    """[Function] of every object in an archive."""
    out = []
    for name, obj in members(data):
        if obj[:4] == b"\0\0\xff\xff":
            continue
        out += functions(name, obj)
    return out


def definitions(data):
    """The external symbols an archive's objects define (functions and
    data), for naming what a relocation points at."""
    out = []
    for _name, obj in members(data):
        if obj[:4] == b"\0\0\xff\xff":
            continue
        parsed = parse_object(obj)
        if parsed is None:
            continue
        # A section number, or a common symbol (section 0, its size as the
        # value): both are defined here, unlike an undefined reference.
        out += [
            s.name
            for s in parsed[1]
            if s and s.cls == CLASS_EXTERNAL and (s.section > 0 or s.value > 0)
        ]
    return out
