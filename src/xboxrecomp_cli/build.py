"""build: configure once, then compile incrementally, for the windows target
(llvm-mingw), the macos one (Apple clang) or the linux one (llvm-mingw's
clang against the sniper sysroot, linux_sdk)."""

import glob
import os
import re
import shutil
import subprocess
import sys

from . import fetch, host, linux_sdk, names, pad_setups, pipeline, resources, toolkit
from .host import CliError
from .saves import signing_file


def build_tools(system_tools, os_name=None):
    """(cmake, ninja or None): the venv's locked wheels, or with --system-tools
    the host's. Ninja is required on Windows (no make there, and CMake's
    default generator would be Visual Studio)."""
    os_name = os_name or host.host_os()
    if system_tools:
        cmake, ninja = shutil.which("cmake"), shutil.which("ninja")
        if not cmake:
            raise CliError("--system-tools: no cmake on PATH")
    else:
        b = host.venv_bin(os_name=os_name)
        cmake = os.path.join(b, "cmake" + host.exe_suffix(os_name))
        ninja = os.path.join(b, "ninja" + host.exe_suffix(os_name))
        if not os.path.isfile(cmake):
            raise CliError(
                "no CMake in .venv: run '%s setup' (or pass --system-tools)" % host.prog()
            )
        ninja = ninja if os.path.isfile(ninja) else None
    if not ninja and os_name == "windows":
        raise CliError("Ninja is required on Windows: run '%s setup'" % host.prog())
    return cmake, ninja


def default_build_target(os_name=None):
    """This host's own target when the game builds it, else the first one
    game.toml lists (a windows-only game cross-builds on a Mac)."""
    native = "macos" if (os_name or host.host_os()) == "macos" else "windows"
    targets = host.g().m["build"]["targets"]
    return native if native in targets or not targets else targets[0]


def check_build_target(target, os_name=None):
    os_name = os_name or host.host_os()
    if target not in host.g().m["build"]["targets"]:
        raise CliError("game.toml's build.targets has no %s" % target)
    if target == "macos" and os_name != "macos":
        raise CliError(
            "the macos target needs a macOS host (Apple clang, codesign, "
            "hdiutil); this host can build: windows (and package windows, steamos)"
        )
    if target == "linux" and os_name == "windows":
        raise CliError(
            "the linux target builds on a macOS or Linux host (its sysroot and "
            "vkd3d-shader come from docker); this host can build: windows"
        )
    if target == "android":
        # Every desktop host with pinned tools (android-build-anywhere D1).
        from .android import sdk as android_sdk

        android_sdk.host_key(os_name)


def build_dir(target):
    return host.g().build_dir(target)


def android_args(g):
    """build android's configure arguments: the NDK toolchain and what
    setup --android left (android/build.py)."""
    from .android import build as android_build
    from .android import setup as android_setup

    return android_build.cmake_args(android_setup.build_inputs(), g.m["android"])


def pkg_build_dir(target):
    """package's own build tree: a developer's build/ and build-win/ (with
    whatever options they keep there) are never read or changed by it."""
    return host.g().path(
        {"windows": "build-pkg-win", "linux": "build-pkg-linux"}.get(target, "build-pkg-macos")
    )


def stock_cmake_args():
    """The stock options, passed on every packaging configure so a cache can
    not keep a non-stock value from an earlier run (build.stock_cmake)."""
    return ("-DCMAKE_BUILD_TYPE=Release",) + tuple(host.g().m["build"]["stock_cmake"])


def dsp56300_cache():
    """Where every tree of this game keeps the toolkit's dsp56300 download
    (XBOXRECOMP_DSP56300_CACHE): the JIT is on by default, so without it a
    fresh tree and every start_afresh would fetch the archive again. The
    toolkit extracts into it race-free, so trees configuring at once can
    share it. Named on stock and first configures only (the cache keeps it
    after that); a tree configured before keeps its own _deps copy until
    its next one (docs/manifest.md, stock_cmake)."""
    return os.path.join(host.g().third_party, "dsp56300")


def toolchain_file():
    return host.g().toolchain_file


TOOLCHAIN_INCLUDE = re.compile(r'^include\("([^"]+)"\)', re.M)


CACHED_TOOLCHAIN = re.compile(r"^CMAKE_TOOLCHAIN_FILE:[A-Z]+=(.*)$", re.M)


def same_file(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def reset_stale_toolchain(bdir, toolchain=None):
    """A tree configured with a toolchain file that is gone (a game's own
    copy, deleted when the CLI's became the default) cannot reconfigure:
    CMakeSystem.cmake includes the old path on every run. Nor does a tree
    configured with another toolchain file take a new -DCMAKE_TOOLCHAIN_FILE:
    CMake keeps the first. Start its cache afresh; the next configure names
    the current file (toolchain, when given)."""
    stale = []
    for sysf in glob.glob(os.path.join(bdir, "CMakeFiles", "*", "CMakeSystem.cmake")):
        with open(sysf, encoding="utf-8", errors="replace") as f:
            stale += [p for p in TOOLCHAIN_INCLUDE.findall(f.read()) if not os.path.isfile(p)]
    cache = os.path.join(bdir, "CMakeCache.txt")
    if not stale and toolchain and os.path.isfile(cache):
        with open(cache, encoding="utf-8", errors="replace") as f:
            m = CACHED_TOOLCHAIN.search(f.read())
        if m and m.group(1).strip() and not same_file(m.group(1).strip(), toolchain):
            stale.append(m.group(1).strip())
    if not stale:
        return False
    print(
        "%s: configured with the toolchain file %s, not the current one; configuring afresh"
        % (bdir, stale[0]),
        file=sys.stderr,
    )
    start_afresh(bdir)
    return True


CACHED_TOOLKIT = re.compile(r"^XBOXRECOMP_DIR:[A-Z]+=(.*)$", re.M)


def reset_stale_toolkit(bdir, tk):
    """A tree configured against another toolkit (a game moved between the
    upstream and fork pins, or XBOXRECOMP_DIR changed) keeps the old one: a
    configure without -DXBOXRECOMP_DIR reads the cached path, so gen/ for
    one toolkit links against the other's libraries (undefined
    g_xbox_spin_sleep). Passing the new path is not enough either: the
    toolkit builds in the same add_subdirectory binary dir whichever source
    it comes from, so the old toolkit's cached options and find results
    would carry over. Start the cache afresh, as cmake --fresh does."""
    cache = os.path.join(bdir, "CMakeCache.txt")
    if not os.path.isfile(cache):
        return False
    with open(cache, encoding="utf-8", errors="replace") as f:
        m = CACHED_TOOLKIT.search(f.read())
    old = m.group(1).strip() if m else ""
    if not old or same_dir(old, tk):
        return False
    print(
        "%s: configured with the toolkit %s, not %s; configuring afresh" % (bdir, old, tk),
        file=sys.stderr,
    )
    start_afresh(bdir)
    return True


def same_dir(a, b, path=os.path):
    """One directory by both spellings. On Windows CMake caches a path with
    forward slashes and the drive letter as it saw it (d:/xbr/...), while
    toolkit_dir() may give D:\\xbr\\...: compare case-folded too, or every
    build would start afresh."""
    return path.normcase(path.realpath(a)) == path.normcase(path.realpath(b))


def start_afresh(bdir):
    """Drop a tree's CMakeCache.txt and CMakeFiles (what cmake --fresh
    drops), so the next configure starts from the arguments it is given."""
    cache = os.path.join(bdir, "CMakeCache.txt")
    if os.path.isfile(cache):
        os.remove(cache)
    shutil.rmtree(os.path.join(bdir, "CMakeFiles"), ignore_errors=True)


CACHE_LINE = r"^%s:[A-Z]+=(.*)$"
JOBS_INCLUDE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cmake", "xbr-jobs.cmake")
POOL_VARS = ("CMAKE_PROJECT_TOP_LEVEL_INCLUDES", "XBR_GEN_JOBS", "XBR_GEN_TARGETS")


def cached(bdir, var):
    """A CMakeCache.txt value, or None."""
    try:
        with open(os.path.join(bdir, "CMakeCache.txt"), encoding="utf-8", errors="replace") as f:
            m = re.search(CACHE_LINE % re.escape(var), f.read(), re.M)
    except OSError:
        return None
    return m.group(1).strip() if m else None


def cmake_version(cmake, run=None):
    """(major, minor) of a cmake, or None."""

    try:
        out = (run or subprocess.check_output)([cmake, "--version"], stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"version (\d+)\.(\d+)", out.decode() if isinstance(out, bytes) else out)
    return (int(m.group(1)), int(m.group(2))) if m else None


def pool_ok(bdir, cmake, ninja, version=None):
    """Whether this tree takes the gen/ pool: the Ninja generator (an
    existing tree keeps the one it was configured with) and CMake 3.24 or
    later (CMAKE_PROJECT_TOP_LEVEL_INCLUDES)."""
    gen = cached(bdir, "CMAKE_GENERATOR")
    if gen is None:
        gen = "Ninja" if ninja else ""
    if not gen.startswith("Ninja"):
        return False
    v = version if version is not None else cmake_version(cmake)
    return v is not None and v >= (3, 24)


def jobs_include(bdir):
    """The pool's include, copied into the tree: the cache keeps its path,
    and the CLI's own folder moves with each pin. Written only when it
    differs, since CMake reconfigures when an include changes."""
    dst = os.path.join(bdir, "xbr", "xbr-jobs.cmake")
    with open(JOBS_INCLUDE, "rb") as f:
        want = f.read()
    try:
        with open(dst, "rb") as f:
            same = f.read() == want
    except OSError:
        same = False
    if not same:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(want)
    return dst


def pool_args(bdir, gen_jobs):
    """The three -D values of the gen/ pool. They stay out of the compile
    key and the manifest: a pool orders Ninja's commands and changes none."""
    targets = host.g().m["build"]["resources"]["gen_targets"]
    return [
        "-DCMAKE_PROJECT_TOP_LEVEL_INCLUDES=" + jobs_include(bdir),
        "-DXBR_GEN_JOBS=%d" % gen_jobs,
        "-DXBR_GEN_TARGETS=" + ";".join(targets),
    ]


def overlay_preset(m):
    """game.toml's [overlay.theme] preset as the toolkit takes it,
    "#RRGGBB,#RRGGBB" (accent, tint), or "" for a game with none."""
    theme = m.get("overlay", {}).get("theme") or {}
    if theme.get("accent") and theme.get("tint"):
        return "%s,%s" % (theme["accent"].upper(), theme["tint"].upper())
    return ""


def game_args(bdir=None):
    """The -D values game.toml sets in the toolkit: [system] languages, the
    languages the title ships, and [overlay.theme]'s preset. Passed on
    every configure and compared with the cache like the pool's, so a new
    value reaches a configured tree; none for a game that sets none (the
    toolkit's default), unless bdir's cache still holds one from before:
    CMake keeps a cache value it is not given, so the empty one clears
    it."""
    m = host.g().m
    out = []
    for var, val in (
        ("XBOXRECOMP_LANGUAGES", ",".join(m["system"]["languages"])),
        ("XBOXRECOMP_OVERLAY_THEME", overlay_preset(m)),
    ):
        if val:
            out.append("-D%s=%s" % (var, val))
        elif bdir and cached(bdir, var):
            out.append("-D%s=" % var)
    return out


def check_game_args(tk):
    """Refuse a game.toml value the toolkit cannot take. An older toolkit
    has no XBOXRECOMP_LANGUAGES, and CMake only warns of an unused -D, so
    the game would build without its language setting and say nothing.
    The same for the overlay's theme preset."""
    if host.g().m["system"]["languages"] and not os.path.isfile(
        os.path.join(tk, "src", "kernel", "kernel_language.c")
    ):
        raise CliError(
            "[system] languages needs a toolkit with the language setting"
            " (src/kernel/kernel_language.c), not %s: update the toolkit"
            " (XBOXRECOMP_DIR or the [toolkit] pin) or drop [system] languages"
            " from game.toml" % tk
        )
    if overlay_preset(host.g().m) and not os.path.isfile(
        os.path.join(tk, "src", "enhance", "enhance_theme.c")
    ):
        raise CliError(
            "[overlay.theme] accent and tint need a toolkit with the game theme"
            " (src/enhance/enhance_theme.c), not %s: update the toolkit"
            " (XBOXRECOMP_DIR or the [toolkit] pin) or drop the preset from"
            " game.toml" % tk
        )


def pool_moved(bdir, args):
    """Whether a configured tree's cached values differ from args."""
    for a in args:
        var, _, val = a[2:].partition("=")
        if cached(bdir, var) != val:
            return True
    return False


def build(
    target,
    cmake_args=(),
    system_tools=False,
    bdir=None,
    stock=False,
    reconfigure=False,
    stale_ok=False,
    jobs=0,
    command="build",
    lineage=None,
    traced_ok=False,
    ccache=None,
    debuggable=False,
):
    """Configure once (the generator is fixed by the first configure; an
    existing tree keeps its own), then build incrementally. stock (package's
    own tree): configure on every run with the stock args; reconfigure
    starts that tree's cache afresh. A gen/ stale against its key is refused
    unless stale_ok: it compiles, then fails at link or misbehaves (a
    wrapped function's gen/ from before the wrap links twice). A
    store-traced gen/ is refused unless traced_ok. jobs: --jobs
    N, else 0 for as many as the free memory holds (resources.size).
    command and lineage go into its build-record.json (benchdb, D7).
    ccache: "on" (--ccache), "auto" or "off"; None for game.toml's
    [build] ccache (ccache_launcher). debuggable: android only, a
    debuggable APK (android_build.debuggable_args); else a release one."""
    g = host.g()
    check_build_target(target)
    # Before the gen/ checks: an old toolkit also stales gen/, and "gen/ is
    # stale" (or missing) would hide the cause and its fix (setup, not recomp).
    toolkit.require_pin()
    host.require(os.path.join(g.gen, "recomp_funcs.h"), "recomp")
    # The build set before any key or source check: gen/ and the game's
    # sources are judged with the mods' hooks, seeds and names in.
    pipeline.ensure_mods(g)
    if not stale_ok:
        pipeline.refuse_stale_gen("--stale-gen-ok")
    if not traced_ok:
        pipeline.refuse_traced_gen("--allow-traced-gen")
    # The game's sources are no gen/ input, so a name use added since
    # recomp is caught here, by name, not at link.
    if g.names:
        names.check_sources(g, names.select(g))
    host.refuse_while_regenerating()
    cmake, ninja = build_tools(system_tools)
    env = host.build_env()
    bdir = bdir or build_dir(target)
    mods = mods_prepare(g)
    tk = toolkit.toolkit_dir()
    if not os.path.isfile(os.path.join(tk, "CMakeLists.txt")):
        raise CliError("no toolkit at %s: run '%s setup' or set XBOXRECOMP_DIR" % (tk, host.prog()))
    check_game_args(tk)
    if target == "windows":
        reset_stale_toolchain(bdir, toolchain_file())
    elif target == "linux":
        reset_stale_toolchain(bdir, linux_sdk.toolchain_file(tk))
    reset_stale_toolkit(bdir, tk)
    if reconfigure:
        start_afresh(bdir)
    if stock:
        cmake_args = list(stock_cmake_args()) + list(cmake_args)
    pool = pool_ok(bdir, cmake, ninja)
    sizing = resources.plan(target, jobs, pool)
    host.say("build: " + sizing.line())
    for w in sizing.warnings:
        host.say("WARNING: " + w)
    extra = (pool_args(bdir, sizing.gen_jobs) if pool else []) + game_args(bdir)
    extra += mods_args(bdir, mods)
    if target == "android":
        from .android import build as android_build

        extra += android_build.debuggable_args(debuggable)
    launcher = ccache_launcher(ccache)
    cc_args = ccache_args(bdir, launcher, cmake_args)
    record_ccache_mark(bdir, cc_args)
    extra += cc_args
    if launcher:
        env = ccache_env(env, bdir, also=mods_dirs(mods))
        host.say("build: ccache %s (cache %s)" % (launcher, env["CCACHE_DIR"]))
    stats0 = ccache_stats(launcher, env)
    configured = os.path.isfile(os.path.join(bdir, "CMakeCache.txt"))
    timer = build_timer(g, target, bdir, tk, cmake, ninja, command, lineage, configured)
    timer.doc["jobs"] = sizing.jobs
    timer.doc["warm"] = (
        "cold" if not configured else "reconfigured" if (reconfigure or stock) else "warm"
    )
    if timer.doc["warm"] != "warm":
        timer.doc["kind"] = "full"
    edges0 = ninja_log_lines(bdir)
    try:
        exe = configure_and_compile(
            g,
            target,
            bdir,
            tk,
            cmake,
            ninja,
            env,
            cmake_args,
            extra,
            stock,
            configured,
            sizing,
            timer,
            pre_link=lambda: timer.timed(
                "mods start check",
                lambda: mods_start_check(
                    target,
                    bdir,
                    ninja,
                    env,
                    mods,
                    compiled=calls_mods(g),
                    jobs=sizing.jobs,
                ),
            ),
        )
    except BaseException:
        timer.doc["edges"] = edges_since(bdir, edges0)
        timer.finish(bdir, ok=False)
        raise
    timer.doc["edges"] = edges_since(bdir, edges0)
    timer.doc["ccache"] = ccache_state(bdir, ccache_counts(stats0, ccache_stats(launcher, env)))
    timer.finish(bdir, ok=True, exe=exe)
    if target != "android":
        from .mods import record

        record.write_record(exe, mods)
    return exe


# ---- mod packages (drop-in mods D4, D5) ------------------------------------------


def mods_prepare(g):
    """The build set (the command's, else the game's own mods only, as for
    a bench build) with its generated files written."""
    from .mods import effective, generate

    bs = effective.ensure(g, user=False)
    if not bs.packages:
        return bs
    bs.generated = generate.write(g, bs)
    from . import shared_features

    if not shared_features.calls_mods(g):
        host.say(
            "mods: WARNING: the game's CMake has no xboxrecomp_mods() call: the %d mod "
            "package(s) of the build set are not compiled in (%s)"
            % (len(bs.packages), ", ".join(p.id for p in bs.packages))
        )
    return bs


def calls_mods(g):
    from . import shared_features

    return shared_features.calls_mods(g)


def objdump_dirs(target):
    """The bin folders of the target's own toolchain, for its objdump:
    llvm-mingw (windows, and linux through linux_sdk's clang), the NDK
    (android)."""
    if target in ("windows", "linux"):
        root = fetch.mingw_root()
        return [os.path.join(root, "bin")] if root else []
    if target == "android":
        try:
            from .android import sdk as android_sdk
            from .android import setup as android_setup

            root = android_setup.build_inputs()["sdk"]
            return [android_sdk.ndk_bin(root, android_sdk.load_pins())]
        except Exception:  # noqa: BLE001 (no NDK here: PATH's llvm-objdump)
            return []
    return []


def mods_start_check(target, bdir, ninja, env, bs, compiled=True, jobs=None):
    """Before the link (D10): the third-party packages' objects, built for
    the target, must hold no constructor or destructor section, which
    would run at program start whether the mod is on or off. A check that
    cannot run refuses the build: it never passes by default. compiled:
    whether the game's CMake compiles the packages in (False only under
    XBR_MODS_UNCOMPILED_OK, where none is in the exe)."""
    if bs is None or not bs.third or not compiled:
        return
    from .mods import compile as mods_compile

    def refuse(why):
        raise host.Refusal(
            "mods: the start-code check of %s cannot run: %s. Leave the third-party "
            "packages out (--no-user-mods) to build without it"
            % (", ".join(p.id for p in bs.third), why),
            "mods_start_code",
        )

    objs = mods_compile.package_objects(bdir, bs.third)
    if objs is None:
        refuse("no build.ninja in %s (it needs the Ninja generator)" % bdir)
    missing = sorted(mid for mid, v in objs.items() if not v)
    if missing:
        refuse("no objects of %s in %s/build.ninja" % (", ".join(missing), bdir))
    flat = [o for v in objs.values() for o in v]
    nj = ninja or shutil.which("ninja")
    if not nj:
        refuse("no ninja to build their objects")
    cmd = [nj, "-C", bdir] + (["-j", str(jobs)] if jobs else []) + flat
    host.run(cmd, env=env)
    od = mods_compile.target_objdump(target, objdump_dirs(target))
    if not od:
        refuse("no llvm-objdump that reads %s objects" % target)
    bad = mods_compile.start_code(bdir, objs, od)
    if bad:
        raise host.Refusal(
            "mod packages with code that runs at program start whether the mod is on or "
            "off (constructor or destructor sections): %s. Leave them out "
            "(`%s mods exclude ID`) or ask their authors to start from init."
            % (
                "; ".join("%s (%s)" % (k, "; ".join(v)) for k, v in sorted(bad.items())),
                host.cli_name(),
            ),
            "mods_start_code",
        )


def mods_args(bdir, bs):
    """-DXBR_MODS_CMAKE for the generated list (compared with the cache
    like game_args); an empty one clears a list from an earlier build."""
    gen = getattr(bs, "generated", None) if bs is not None else None
    if gen:
        return ["-DXBR_MODS_CMAKE=" + gen["list"]]
    if bdir and cached(bdir, "XBR_MODS_CMAKE"):
        return ["-DXBR_MODS_CMAKE="]
    return []


def mods_dirs(bs):
    """The third-party mods folder, for ccache's base dir."""
    if bs is None or not bs.third or not bs.mods_dir:
        return ()
    return (bs.mods_dir,)


def configure_and_compile(
    g,
    target,
    bdir,
    tk,
    cmake,
    ninja,
    env,
    cmake_args,
    extra,
    stock,
    configured,
    sizing,
    timer,
    pre_link=None,
):
    if stock or not configured:
        cfg = [
            cmake,
            "-S",
            g.root,
            "-B",
            bdir,
            "-DCMAKE_BUILD_TYPE=Release",
            "-DXBOXRECOMP_DIR=" + tk,
            "-DXBOXRECOMP_DSP56300_CACHE=" + dsp56300_cache(),
        ]
        if ninja:
            cfg += ["-G", "Ninja", "-DCMAKE_MAKE_PROGRAM=" + ninja]
        if target == "windows":
            cfg += [
                "-DCMAKE_TOOLCHAIN_FILE=" + toolchain_file(),
                "-DLLVM_MINGW_ROOT=" + fetch.mingw_root(),
            ]
        elif target == "linux":
            cfg += linux_sdk.cmake_args(tk, fetch.mingw_root())
        tail = []
        if target == "android":
            # After the stock args: without a local dsp56300 build the
            # stock XBOXRECOMP_APU_DSP=ON becomes OFF (the stub mix).
            tail = android_args(g)
        timer.timed("configure", lambda: host.run(cfg + list(cmake_args) + tail + extra, env=env))
    elif cmake_args or (extra and pool_moved(bdir, extra)):
        # A new pool depth regenerates build.ninja only: no compile command
        # changes, so Ninja rebuilds nothing (a new language list recompiles
        # one toolkit file). -S even with a cache: given
        # -B alone, CMake takes the working directory as the source tree,
        # and a build host runs the CLI from its ssh home.
        timer.timed(
            "configure",
            lambda: host.run([cmake, "-S", g.root, "-B", bdir] + list(cmake_args) + extra, env=env),
            "reconfigure",
        )
    if pre_link is not None:
        pre_link()
    timer.timed(
        "cmake --build",
        lambda: host.run(
            [cmake, "--build", bdir, "--config", "Release", "-j", str(sizing.jobs)], env=env
        ),
    )
    if host.LAST_PEAK:
        resources.record("compile:" + target, host.LAST_PEAK, sizing.gen_jobs)
        host.say("build: largest compile job %s" % resources.gb(host.LAST_PEAK))
    if target == "android":
        from .android import build as android_build

        apk = android_build.apk_path(bdir, g.m["android"]["label"])
        if not os.path.isfile(apk):
            raise CliError("the build finished but %s is missing" % apk)
        # The saves' signing recipes and the pad setups sit beside a desktop
        # executable; the APK has no such place yet (its assets are the
        # title's launch.env and config defaults).
        return apk
    exe = g.exe(bdir, target)
    if not os.path.isfile(exe):
        raise CliError("the build finished but %s is missing" % exe)
    # The game re-signs imported saves by these recipes, read only from
    # beside its exe (a run from the build dir included).
    signing_file.write(g.m.get("saves"), os.path.dirname(exe))
    # The Recordings page's setups, read from beside the exe too.
    pad_setups.stage(g.root, os.path.dirname(exe))
    return exe


# ---- the build's record (benchdb, D7) -------------------------------------------


def ninja_log_lines(bdir):
    """The entries in .ninja_log (one per edge run), or None without one."""
    try:
        with open(os.path.join(bdir, ".ninja_log"), "rb") as f:
            return sum(1 for line in f if not line.startswith(b"#"))
    except OSError:
        return None


def edges_since(bdir, before):
    """Edges the build ran: the lines .ninja_log gained. Ninja rewrites
    the log when it recompacts it, so a shrink reads as unknown."""
    after = ninja_log_lines(bdir)
    if after is None:
        return None
    if before is None:
        return after
    return after - before if after >= before else None


def ccache_state(bdir, counts=None):
    """'off' when no compiler launcher is cached, 'on' when ccache is it
    ('on h/m' with this build's hits and misses), the launcher's name
    otherwise; None without a cache."""
    if not os.path.isfile(os.path.join(bdir, "CMakeCache.txt")):
        return None
    launch = cached(bdir, "CMAKE_C_COMPILER_LAUNCHER") or cached(
        bdir, "CMAKE_CXX_COMPILER_LAUNCHER"
    )
    if not launch:
        return "off"
    if "ccache" not in os.path.basename(launch):
        return os.path.basename(launch)
    return "on %d/%d" % counts if counts else "on"


# ---- ccache (off by default) ----------------------------------------------------
#
# Goldens run on builds without it until a ccache build is shown to give
# the same exe. It cannot replace the generator's own care: a changed
# header still misses the cache for every file that includes it.

CCACHE_MODES = ("off", "auto", "on")
CCACHE_MAX_SIZE = "3G"
LAUNCHER_VARS = ("CMAKE_C_COMPILER_LAUNCHER", "CMAKE_CXX_COMPILER_LAUNCHER")


def add_ccache_flag(p):
    p.add_argument(
        "--ccache",
        action="store_const",
        const="on",
        default=None,
        help="compile through ccache, its cache in the build folder (default: game.toml's "
        "[build] ccache, off)",
    )


def ccache_launcher(mode=None, which=shutil.which):
    """The ccache compiles go through, or None. mode: "on" (--ccache: one
    must be on PATH), "auto" (when one is), "off"; None reads game.toml's
    [build] ccache."""
    if mode is None:
        mode = host.g().m["build"]["ccache"]
    if mode not in CCACHE_MODES:
        raise CliError(
            "[build] ccache is %r; it takes %s" % (mode, ", ".join(repr(m) for m in CCACHE_MODES))
        )
    if mode == "off":
        return None
    path = which("ccache")
    if not path and mode == "on":
        raise CliError("--ccache: no ccache on PATH (install it, or build without --ccache)")
    return path


def ccache_wanted(mode=None, which=shutil.which):
    """Whether a build with mode (as ccache_launcher takes it) goes
    through ccache, without refusing: for the compile key, which must not
    stop a plan."""
    if mode is None:
        mode = host.g().m["build"]["ccache"]
    return mode == "on" or (mode == "auto" and bool(which("ccache")))


def ccache_mark(bdir):
    """The file that says this CLI set the tree's launcher, so a build
    without ccache clears only a launcher it set."""
    return os.path.join(bdir, "xbr", "ccache-launcher")


def names_launcher(cmake_args):
    return any(str(a).startswith("-D%s" % v) for a in cmake_args for v in LAUNCHER_VARS)


def ccache_args(bdir, launcher, cmake_args=()):
    """The launcher's -D values (forward slashes: CMake reads a list, and
    a backslash escapes). Without one, the launcher this CLI set before is
    cleared, as the cache would keep it; one set by hand stays, as does
    any launcher the build's own CMake arguments name."""
    if names_launcher(cmake_args):
        return []
    if launcher:
        return ["-D%s=%s" % (v, launcher.replace("\\", "/")) for v in LAUNCHER_VARS]
    if os.path.isfile(ccache_mark(bdir)):
        return ["-D%s=" % v for v in LAUNCHER_VARS]
    return []


def record_ccache_mark(bdir, args):
    """After ccache_args: the mark made when it set a launcher, removed
    when it cleared one."""
    mark = ccache_mark(bdir)
    if any(a.endswith("=") for a in args):
        if os.path.isfile(mark):
            os.remove(mark)
    elif args:
        os.makedirs(os.path.dirname(mark), exist_ok=True)
        with open(mark, "w", encoding="utf-8") as f:
            f.write(args[0].partition("=")[2] + "\n")


def ccache_base_dir(paths):
    """The deepest folder above every path, for ccache's base_dir (paths
    under it hash relative, so two clones share hits); None when that is
    the filesystem's root, or the paths are on different drives."""
    try:
        common = os.path.commonpath([os.path.abspath(p) for p in paths])
    except ValueError:
        return None
    return None if os.path.dirname(common) == common else common


def ccache_env(env, bdir, also=()):
    """The compile environment with the cache in the build folder (so a
    removed build folder takes its cache along), its size cap, and the
    base dir over the game and the toolkit (and also: the mods folder)."""
    e = dict(env)
    e["CCACHE_DIR"] = os.path.join(os.path.abspath(bdir), "ccache")
    e["CCACHE_MAXSIZE"] = CCACHE_MAX_SIZE
    base = ccache_base_dir([host.g().root, toolkit.toolkit_dir(), *also])
    if base:
        e["CCACHE_BASEDIR"] = base
    else:
        e.pop("CCACHE_BASEDIR", None)
    return e


CCACHE_HITS = ("direct_cache_hit", "preprocessed_cache_hit")
CCACHE_MISSES = ("cache_miss",)


def ccache_stats(launcher, env, run=None):
    """{counter: value} from `ccache --print-stats` (ccache 4), {} when
    there is no launcher or no such output."""

    if not launcher:
        return {}
    try:
        out = (run or subprocess.check_output)(
            [launcher, "--print-stats"], env=env, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    stats = {}
    for line in (out.decode() if isinstance(out, bytes) else out).splitlines():
        k, _, v = line.partition("\t")
        if v.strip().isdigit():
            stats[k.strip()] = int(v)
    return stats


def ccache_counts(before, after):
    """(hits, misses) between two ccache_stats, or None when unknown."""
    if not after:
        return None

    def total(stats, keys):
        return sum(stats.get(k, 0) for k in keys)

    return (
        total(after, CCACHE_HITS) - total(before, CCACHE_HITS),
        total(after, CCACHE_MISSES) - total(before, CCACHE_MISSES),
    )


def toolchain_line(target, cmake, ninja):
    """'llvm-mingw <tag>, cmake 3.31, ninja 1.12.1' or '<CLT|Xcode>, ...':
    builds compare only within one toolchain (D13)."""

    parts = []
    if target in ("windows", "linux"):
        try:
            parts.append("llvm-mingw %s" % fetch.mingw_tag())
        except Exception:  # noqa: BLE001 (a record field, never a failure)
            parts.append("llvm-mingw ?")
        if target == "linux":
            parts.append("sniper sysroot")
    elif target == "android":
        from .android import sdk as android_sdk

        parts.append("NDK %s" % android_sdk.load_pins()["ndk"]["revision"])
    elif sys.platform == "darwin":
        dev = os.environ.get("DEVELOPER_DIR", "")
        if not dev:
            try:
                dev = subprocess.run(
                    ["xcode-select", "-p"], capture_output=True, text=True, timeout=5
                ).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                dev = ""
        parts.append("CLT" if "CommandLineTools" in dev else "Xcode" if dev else "clang ?")
    v = cmake_version(cmake)
    parts.append("cmake %s" % ("%d.%d" % v if v else "?"))
    if ninja:
        try:
            nv = subprocess.run(
                [ninja, "--version"], capture_output=True, text=True, timeout=5
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            nv = "?"
        parts.append("ninja %s" % (nv or "?"))
    return ", ".join(parts)


def build_timer(g, target, bdir, tk, cmake, ninja, command, lineage, configured):
    from .benchdb import live
    from .cli_dir import cli_dir

    t = live.Timer(
        g.slug,
        target,
        command,
        # The host's own OS: a windows exe built on a Mac is a cross build.
        cwd=g.root,
        cross=int(target != {"macos": "macos", "linux": "linux"}.get(host.host_os(), "windows")),
        toolchain=toolchain_line(target, cmake, ninja),
        trees=live.trees(g.root, tk, cli_dir()),
    )
    if lineage:
        t.doc["lineage"] = lineage
    return t
