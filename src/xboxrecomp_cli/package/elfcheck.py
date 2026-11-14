"""The linux bundle's dependency and licence check, with no readelf or ldd
on the build host (a Mac or Windows PC cross-builds it): a stdlib reader of
an x86-64 ELF's dynamic section, and the table of every library the game
may load with the licence it comes under.

Each DT_NEEDED name is either a host library (the system gives it: glibc,
libgcc, the window system and sound) or one the bundle ships in lib/
(package/linux.py BUNDLED). A name in neither table stops the package, as
does a GPL licence with no linking exception: a new dependency is looked at,
and licensed, before it ships. A library at the payload's top (librashader.so,
which the game dlopens beside the exe) is checked as the exe's libraries are.

Every ELF's symbol versions (DT_VERNEED) stay within the Steam Linux Runtime
sniper's glibc (GLIBC_MAX), and none needs libstdc++'s: the bundle ships no
libstdc++, so its C++ code links that runtime statically."""

import os
import struct

PT_LOAD, PT_DYNAMIC = 1, 2
DT_NULL, DT_NEEDED, DT_STRTAB, DT_SONAME, DT_RPATH, DT_RUNPATH = 0, 1, 5, 14, 15, 29
DT_VERNEED, DT_VERNEEDNUM = 0x6FFFFFFE, 0x6FFFFFFF
EM_X86_64 = 62
# sniper's glibc: the oldest the game supports (linux_sdk.py builds there).
GLIBC_MAX = (2, 31)


class ElfError(ValueError):
    pass


def read_dynamic(path):
    """{"needed": [...], "soname", "rpath", "runpath", "versions"} of a
    64-bit little-endian x86-64 ELF (absent strings are None; versions is
    {library: [version names]} from DT_VERNEED). A truncated or
    corrupt file raises ElfError, never struct.error or ValueError."""
    with open(path, "rb") as f:
        data = f.read()
    try:
        return _read_dynamic(path, data)
    except (struct.error, ValueError, IndexError) as err:
        raise ElfError("%s: truncated or corrupt ELF (%s)" % (path, err)) from None


def _read_dynamic(path, data):
    if data[:4] != b"\x7fELF":
        raise ElfError("%s: not an ELF file" % path)
    if data[4] != 2 or data[5] != 1:
        raise ElfError("%s: not a 64-bit little-endian ELF" % path)
    (machine,) = struct.unpack_from("<H", data, 0x12)
    if machine != EM_X86_64:
        raise ElfError("%s: machine %d, not x86-64" % (path, machine))
    phoff, phentsize, phnum = (
        struct.unpack_from("<Q", data, 0x20)[0],
        *struct.unpack_from("<HH", data, 0x36),
    )
    loads, dyn = [], None
    for i in range(phnum):
        p_type, _flags, off, vaddr, _paddr, filesz, _memsz, _align = struct.unpack_from(
            "<IIQQQQQQ", data, phoff + i * phentsize
        )
        if p_type == PT_LOAD:
            loads.append((vaddr, off, filesz))
        elif p_type == PT_DYNAMIC:
            dyn = (off, filesz)
    out = {"needed": [], "soname": None, "rpath": None, "runpath": None, "versions": {}}
    if dyn is None:
        return out  # a static binary
    tags = []
    for i in range(dyn[1] // 16):
        tag, val = struct.unpack_from("<qQ", data, dyn[0] + i * 16)
        if tag == DT_NULL:
            break
        tags.append((tag, val))
    strtab = next((v for t, v in tags if t == DT_STRTAB), None)
    if strtab is None:
        raise ElfError("%s: dynamic section without a string table" % path)

    def offset(addr):
        return next((off + addr - va for va, off, sz in loads if va <= addr < va + sz), None)

    base = offset(strtab)
    if base is None:
        raise ElfError("%s: the string table is outside every PT_LOAD" % path)

    def string(o):
        end = data.index(b"\0", base + o)
        return data[base + o : end].decode("utf-8", "replace")

    for tag, val in tags:
        if tag == DT_NEEDED:
            out["needed"].append(string(val))
        elif tag == DT_SONAME:
            out["soname"] = string(val)
        elif tag == DT_RPATH:
            out["rpath"] = string(val)
        elif tag == DT_RUNPATH:
            out["runpath"] = string(val)
    verneed = next((v for t, v in tags if t == DT_VERNEED), None)
    if verneed is not None:
        at = offset(verneed)
        if at is None:
            raise ElfError("%s: DT_VERNEED is outside every PT_LOAD" % path)
        for _ in range(next((v for t, v in tags if t == DT_VERNEEDNUM), 0)):
            _ver, cnt, file, aux, nxt = struct.unpack_from("<HHIII", data, at)
            names, a = out["versions"].setdefault(string(file), []), at + aux
            for _ in range(cnt):
                _hash, _flags, _other, name, anext = struct.unpack_from("<IHHII", data, a)
                names.append(string(name))
                a += anext
            if not nxt:
                break
            at += nxt
    return out


def version_problems(who, versions):
    """who's symbol versions past GLIBC_MAX or from libstdc++ (GLIBCXX_,
    CXXABI_): the loader refuses a library that needs a newer glibc than
    the host has, and the bundle ships no libstdc++."""
    out = []
    for lib, names in sorted(versions.items()):
        for v in names:
            if v.startswith(("GLIBCXX_", "CXXABI_")):
                out.append("%s needs %s from %s: libstdc++ is not shipped" % (who, v, lib))
            elif v.startswith("GLIBC_") and v[6:7].isdigit():
                try:
                    n = tuple(int(x) for x in v[6:].split("."))
                except ValueError:
                    continue
                if n > GLIBC_MAX:
                    out.append(
                        "%s needs %s from %s, newer than sniper's GLIBC_%d.%d"
                        % ((who, v, lib) + GLIBC_MAX)
                    )
    return out


_GLIBC = "LGPL-2.1-or-later"
_X11 = "MIT"
# Libraries the host gives, by soname: never shipped, so their licences
# put no duty on the bundle, but a GPL-only one would still bind the game.
HOST = {
    "ld-linux-x86-64.so.2": _GLIBC,
    "libc.so.6": _GLIBC,
    "libm.so.6": _GLIBC,
    "libdl.so.2": _GLIBC,
    "libpthread.so.0": _GLIBC,
    "librt.so.1": _GLIBC,
    "libutil.so.1": _GLIBC,
    "libgcc_s.so.1": "GPL-3.0-or-later WITH GCC-exception-3.1",
    # libSDL3's (the sniper build links these, where SDL's own build
    # would load them at run time).
    "libasound.so.2": "LGPL-2.1-or-later",
    "libpulse.so.0": "LGPL-2.1-or-later",
    "libfribidi.so.0": "LGPL-2.1-or-later",
    "libX11.so.6": _X11,
    "libXext.so.6": _X11,
    "libXcursor.so.1": _X11,
    "libXi.so.6": _X11,
    "libXfixes.so.3": _X11,
    "libXrandr.so.2": _X11,
    "libXss.so.1": _X11,
    "libXtst.so.6": _X11,
    "libwayland-client.so.0": "MIT",
    "libwayland-cursor.so.0": "MIT",
    "libwayland-egl.so.1": "MIT",
    "libxkbcommon.so.0": "MIT",
    "libdecor-0.so.0": "MIT",
}


def gpl_only(licence):
    """A GPL licence the game cannot link against: GPL with no exception
    and no permissive alternative. LGPL and AGPL names are not GPL here;
    AGPL is refused as GPL is."""
    for alt in licence.split(" OR "):
        words = alt.replace("(", " ").replace(")", " ").split()
        if not any(w.startswith(("GPL-", "AGPL-")) for w in words) or "WITH" in words:
            return False
    return True


def origin_only(path):
    """Every ':'-separated entry of an RPATH or RUNPATH is relative to the
    library ($ORIGIN or ${ORIGIN}): one absolute entry would make the
    loader search the build host's tree first on a player's machine."""
    return all(p.startswith(("$ORIGIN", "${ORIGIN}")) for p in path.split(":"))


def check(root, exe, bundled, host=None):
    """Problems (strings) with the payload at root: exe's and every
    bundled library's DT_NEEDED must each be a host library or a file in
    lib/ listed in bundled (soname -> {"license": SPDX, "file": licence
    file under LICENSES/}), the exe's RUNPATH must be $ORIGIN/lib and no
    library may name a build host's path, every bundled licence must be
    staged, and no licence may be GPL-only. A *.so at root is a plugin
    the exe dlopens (librashader.so) and gets the same checks; every ELF's
    symbol versions must pass version_problems."""
    host = HOST if host is None else host
    out = []
    lib = os.path.join(root, "lib")
    shipped = sorted(os.listdir(lib)) if os.path.isdir(lib) else []
    try:
        e = read_dynamic(os.path.join(root, exe))
    except (OSError, ElfError) as err:
        return [str(err)]
    if e["runpath"] != "$ORIGIN/lib":
        out.append("%s: RUNPATH is %r, not '$ORIGIN/lib'" % (exe, e["runpath"]))
    if e["rpath"]:
        out.append("%s: has an RPATH (%s)" % (exe, e["rpath"]))
    out += version_problems(exe, e["versions"])
    seen = {}
    todo = [(exe, n) for n in e["needed"]]
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name)
        if not name.endswith(".so") or not os.path.isfile(p):
            continue
        try:
            d = read_dynamic(p)
        except ElfError as err:
            out.append(str(err))
            continue
        out += version_problems(name, d["versions"])
        for k in ("rpath", "runpath"):
            if d[k] and not origin_only(d[k]):
                out.append("%s: %s %s names a build host's path" % (name, k.upper(), d[k]))
        # dlopen'd after the exe started, so a bundled library is found by
        # soname when the exe already loaded it, else only through the
        # plugin's own $ORIGIN/lib RUNPATH.
        own = any(
            p2.startswith(("$ORIGIN/lib", "${ORIGIN}/lib"))
            for k in ("runpath", "rpath")
            if d[k]
            for p2 in d[k].split(":")
        )
        for n in d["needed"]:
            if n in bundled and n not in e["needed"] and not own:
                out.append(
                    "%s needs %s, which the loader cannot find in lib/ (the exe does not "
                    "need it and %s has no $ORIGIN/lib RUNPATH)" % (name, n, name)
                )
        todo += [(name, n) for n in d["needed"]]
    while todo:
        who, name = todo.pop(0)
        if name in seen:
            continue
        seen[name] = who
        if name in host:
            if gpl_only(host[name]):
                out.append("%s needs %s, %s: GPL-only" % (who, name, host[name]))
            continue
        if name not in bundled:
            out.append(
                "%s needs %s, which is neither a host library (elfcheck.HOST) nor "
                "bundled (linux.BUNDLED)" % (who, name)
            )
            continue
        p = os.path.join(lib, name)
        if not os.path.isfile(p):
            out.append("%s needs %s, missing from lib/" % (who, name))
            continue
        try:
            d = read_dynamic(p)
        except ElfError as err:
            out.append(str(err))
            continue
        if d["soname"] != name:
            out.append("lib/%s: its SONAME is %r" % (name, d["soname"]))
        out += version_problems("lib/" + name, d["versions"])
        for k in ("rpath", "runpath"):
            if d[k] and not origin_only(d[k]):
                out.append("lib/%s: %s %s names a build host's path" % (name, k.upper(), d[k]))
        # The exe's RUNPATH serves only its own DT_NEEDED: a library's
        # bundled dependency is found in lib/ only when the exe needs it
        # too (the loader takes it by soname, loaded first, breadth-first)
        # or the library's own RUNPATH names $ORIGIN.
        own = any(origin_only(d[k]) for k in ("runpath", "rpath") if d[k])
        for n in d["needed"]:
            if n in bundled and n not in e["needed"] and not own:
                out.append(
                    "lib/%s needs %s, which the loader cannot find in lib/ (the exe does "
                    "not need it and lib/%s has no $ORIGIN RUNPATH)" % (name, n, name)
                )
        todo += [("lib/" + name, n) for n in d["needed"]]
    for name in shipped:
        info = bundled.get(name)
        if info is None:
            out.append("lib/%s: not in linux.BUNDLED (no licence on record)" % name)
            continue
        if name not in seen:
            out.append("lib/%s: shipped but nothing needs it" % name)
        if gpl_only(info["license"]):
            out.append("lib/%s: %s is GPL-only" % (name, info["license"]))
        if not os.path.isfile(os.path.join(root, "LICENSES", info["file"])):
            out.append("lib/%s: its licence LICENSES/%s is not staged" % (name, info["file"]))
    return out
