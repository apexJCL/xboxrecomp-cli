"""`mods check --compile` and the build's start-code check (drop-in mods
D4, D10): each package's sources compiled on their own, against the
toolkit's headers and the game's gen/recomp_names.h, then read with nm and
objdump.

- a third-party package's exported functions and globals must start with
  <id>_, and no exported symbol may be defined by two packages (or by a
  package and the built game, when there is one to read);
- a third-party object with a constructor or destructor section would run
  at program start whether the mod is on or off, which would make "off, it
  is not started" false: refused;
- an undefined symbol the built game defines (the toolkit's or the game's
  internals, outside the mod API) is a warning.
"""

import os
import re
import shutil
import subprocess
import tempfile

from .. import host, toolkit
from ..host import CliError
from . import manifest as mm

# Sections whose code runs at start or exit: ELF (.init_array.NNNNN for a
# constructor with a priority), Mach-O and COFF (.CRT$XC*, $XD*, $XI*,
# $XP*, $XT*, $XL*: the CRT's initialiser and terminator tables, TLS
# callbacks). By name: it catches a package that starts code by accident,
# not one built to hide it (a Mach-O section of another name with the
# init type, say), which is why a third-party mod is trusted code (D10).
CTOR_SECTIONS = re.compile(
    r"\A(?:\.(?:init_array|fini_array|ctors|dtors)(?:\..*)?|\.preinit_array|\.init|\.fini|"
    r"\.CRT\$X[CDIPTL].*|__mod_init_func|__mod_term_func|__init_offsets)\Z"
)
# The toolkit's include dirs a mod's headers reach (mod.h, enhance_menu.h,
# recomp_hook_mod.h and what they include).
TK_INCLUDES = (
    "src/enhance",
    "src/usb",
    "src/platform",
    "src/input",
    "src/kernel",
    "src/d3d",
    "src",
    "third_party/librashader",
)


def _first(names):
    for n in names:
        if n and shutil.which(n):
            return shutil.which(n)
    return None


def compiler():
    return _first([os.environ.get("CC"), "cc", "clang", "gcc"])


def tool(name):
    return _first(["llvm-" + name, name])


class Objects:
    """One package's objects: {source: object path}."""

    def __init__(self, pkg, objs, errors):
        self.pkg = pkg
        self.objs = objs
        self.errors = errors


def compile_package(G, p, out_dir, extra_defines=()):
    """Compile p's sources into out_dir; Objects (errors: the compiler's
    message per source that failed)."""
    cc = compiler()
    if not cc:
        raise CliError("no C compiler on PATH (cc, clang or gcc; or set CC)")
    tk = toolkit.toolkit_dir()
    incs = [os.path.join(p.path, *d.split("/")) for d in p.doc["build"]["include_dirs"]]
    incs += [G.gen, G.path("src")]
    incs += [os.path.join(tk, *d.split("/")) for d in TK_INCLUDES]
    defs = ["RECOMP_ENV_HAVE_ENHANCE_KEYS", "XBOXRECOMP_ENHANCE"]
    if G.m["game"].get("env_header"):
        incs.append(os.path.dirname(G.path(G.m["game"]["env_header"])))
        defs.append("RECOMP_ENV_HAVE_GAME_KEYS")
    defs += list(extra_defines) + list(p.doc["build"]["defines"])
    objs, errors = {}, {}
    for s in p.doc["build"]["sources"]:
        src = os.path.join(p.path, *s.split("/"))
        obj = os.path.join(out_dir, p.id, re.sub(r"[^A-Za-z0-9_.-]", "_", s) + ".o")
        os.makedirs(os.path.dirname(obj), exist_ok=True)
        cmd = [cc, "-std=c11", "-c", src, "-o", obj]
        cmd += ["-I" + i for i in incs] + ["-D" + d for d in defs]
        r = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if r.returncode:
            errors[s] = (r.stderr or r.stdout).strip()
        else:
            objs[s] = obj
    return Objects(p, objs, errors)


def _nm(path):
    """(defined, undefined) external symbols of an object or exe, without
    the Mach-O leading underscore."""
    nm = tool("nm")
    if not nm:
        raise CliError("no nm on PATH (binutils or llvm)")
    r = subprocess.run([nm, "-g", "-P", path], capture_output=True, text=True, check=False)
    if r.returncode:
        raise CliError("nm %s: %s" % (path, r.stderr.strip()))
    mach = host.host_os() == "macos"
    defined, undef = set(), set()
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name, kind = parts[0], parts[1]
        if mach and name.startswith("_"):
            name = name[1:]
        if kind in ("U", "w", "v"):
            undef.add(name)
        else:
            defined.add(name)
    return defined, undef


def sections(path, objdump=None):
    """The section names of an object (objdump -h; a Mach-O name without
    its segment)."""
    od = objdump or tool("objdump")
    if not od:
        raise CliError("no objdump on PATH (binutils or llvm)")
    r = subprocess.run([od, "-h", path], capture_output=True, text=True, check=False)
    if r.returncode:
        raise CliError("objdump %s: %s" % (path, r.stderr.strip()))
    out = []
    for line in r.stdout.splitlines():
        m = re.match(r"^\s*\d+\s+(\S+)\s", line)
        if m:
            out.append(m.group(1).rsplit(",", 1)[-1])
    return out


def ctor_sections(path, objdump=None):
    return [s for s in sections(path, objdump) if CTOR_SECTIONS.match(s)]


def game_symbols(G):
    """The built game's defined symbols, from this host's own build, or
    an empty set when there is none."""
    from .. import build as build_mod

    try:
        t = build_mod.default_build_target()
        exe = G.exe(G.build_dir(t), t)
    except Exception:  # noqa: BLE001
        return set()
    if not os.path.isfile(exe):
        return set()
    try:
        return _nm(exe)[0]
    except CliError:
        return set()


def check(G, packages, all_packages=None):
    """{package id: ([problems], [warnings])} for --compile. all_packages:
    the packages whose symbols the checked ones must not clash with (the
    build set; default: packages)."""
    all_packages = list(all_packages or packages)
    tmp = tempfile.mkdtemp(prefix="xbr-mods-")
    try:
        built = {p.id: compile_package(G, p, tmp) for p in all_packages}
        defs = {}
        for mid, o in built.items():
            d = set()
            for obj in o.objs.values():
                d |= _nm(obj)[0]
            defs[mid] = d
        game = game_symbols(G)
        own = set().union(*defs.values()) if defs else set()
        out = {}
        for p in packages:
            probs, warns = [], []
            o = built[p.id]
            for s, err in o.errors.items():
                probs.append("%s does not compile: %s" % (s, err.splitlines()[0] if err else "?"))
            mine = defs.get(p.id, set())
            if p.origin == mm.THIRD:
                for sym in sorted(mine):
                    if not sym.startswith(p.id + "_"):
                        probs.append(
                            "exports %s, which does not start with %s_ (make it static, or "
                            "prefix it)" % (sym, p.id)
                        )
            for q, theirs in defs.items():
                if q != p.id:
                    for sym in sorted(mine & theirs):
                        probs.append("%s is also defined by package %s" % (sym, q))
            # The built game holds every package already in it: only a
            # symbol no package of the build set defines is the game's.
            for sym in sorted(mine & (game - own)):
                probs.append("%s is also defined by the game" % sym)
            for s, obj in o.objs.items():
                if p.origin == mm.THIRD:
                    for sec in ctor_sections(obj):
                        probs.append(
                            "%s has a %s section: code that runs at program start whether "
                            "the mod is on or off" % (s, sec)
                        )
                undef = _nm(obj)[1]
                for sym in sorted(undef & (game - own)):
                    warns.append(
                        "%s uses %s, outside the mod API: it may break on a toolkit update"
                        % (s, sym)
                    )
            out[p.id] = (probs, warns)
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── the build's start-code check, on the target's own objects ──────────

_NINJA_BUILD = re.compile(r"^build (.+?(?<!\$)): C_COMPILER__\S+ (.+?)(?: \|\|? .*)?$")


def _ninja_unescape(text):
    return re.sub(r"\$(.)", r"\1", text)


def _ninja_paths(text):
    """The space-separated paths of a ninja line, '$ ' and '$:' kept."""
    return [_ninja_unescape(p) for p in re.split(r"(?<!\$) ", text) if p]


def _norm(p, pathmod=os.path):
    """A path to compare: real, case-folded where the host folds case, '/'."""
    return pathmod.normcase(pathmod.realpath(p)).replace("\\", "/").rstrip("/")


def package_objects(bdir, packages, pathmod=os.path):
    """{package id: [object paths relative to bdir]} of the packages'
    sources in the build tree's build.ninja (the toolkit compiles them
    into the exe target in place, or staged under
    xbr_mods/t/<target>/pkg/<id>/ when they sit outside the game's tree);
    None without a build.ninja. pathmod: the build host's path rules
    (ntpath for a Windows tree's C$:/ paths)."""
    path = os.path.join(bdir, "build.ninja")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    dirs = {p.id: _norm(p.path, pathmod) for p in packages}
    out = {p.id: [] for p in packages}
    for line in text.splitlines():
        m = _NINJA_BUILD.match(line)
        if not m:
            continue
        srcs = _ninja_paths(m.group(2))
        if not srcs:
            continue
        src = srcs[0]
        obj = _ninja_paths(m.group(1))[0]
        flat = src.replace("\\", "/")
        real = _norm(src, pathmod) if pathmod.isabs(src) else flat
        for mid, d in dirs.items():
            staged = "/xbr_mods/t/" in flat and ("/pkg/%s/" % mid) in flat
            if staged or real.startswith(d + "/"):
                out[mid].append(obj)
                break
    return out


def target_objdump(target, bin_dirs=()):
    """An objdump that reads the target's objects: llvm-objdump reads ELF,
    Mach-O and COFF alike (the target toolchain's own first: llvm-mingw's
    for windows and linux, the NDK's for android), Apple's objdump is
    it; GNU objdump reads the host's own format only."""
    names = [os.path.join(d, "llvm-objdump" + host.exe_suffix()) for d in bin_dirs if d]
    names += ["llvm-objdump", "objdump"]
    for n in names:
        w = shutil.which(n) if not os.path.isabs(n) else (n if os.path.isfile(n) else None)
        if not w:
            continue
        if os.path.basename(n) == "objdump" and target != host.host_os() and not _is_llvm(w):
            continue
        return w
    return None


def _is_llvm(tool_path):
    try:
        r = subprocess.run([tool_path, "--version"], capture_output=True, text=True, check=False)
    except OSError:
        return False
    return "LLVM" in (r.stdout + r.stderr)


def start_code(bdir, objs, objdump):
    """{id: [lines]} for each package whose built objects have a
    constructor or destructor section."""
    out = {}
    for mid, paths in sorted(objs.items()):
        for o in paths:
            secs = ctor_sections(os.path.join(bdir, o), objdump)
            if secs:
                out.setdefault(mid, []).append("%s: %s" % (o, ", ".join(sorted(set(secs)))))
    return out
