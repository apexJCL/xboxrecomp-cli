"""doctor: what this host has, and which targets it can package."""

import os
import platform
import re
import shutil
import subprocess
from types import SimpleNamespace

from . import cli_dir, config_defaults, env, fetch, fingerprint, host, resources, toolkit
from .host import CliError


def makensis_hints():
    slug = host.prog()
    return {
        "macos": "brew install makensis",
        "debian": "sudo apt install nsis",
        "fedora": "sudo dnf install mingw32-nsis",
        "arch": "sudo pacman -S nsis   (or the AUR package)",
        "immutable": (
            f"in a toolbox or distrobox: distrobox create -n {slug}-build -i fedora:42, "
            f"then distrobox enter {slug}-build -- sudo dnf install -y mingw32-nsis; "
            f"build on the host ('{slug} package steamos' or '{slug} build'), then run "
            f"'{slug} package windows --no-build' inside the box (the build needs the "
            "host's .venv and llvm-mingw; packaging in the box needs only makensis)"
        ),
    }


def makensis_path():
    if host.host_os() == "windows":
        try:
            ver = fetch.load_pins()["nsis"]["version"]
        except (CliError, KeyError, ValueError):
            ver = None
        if ver:
            p = os.path.join(host.g().third_party, "nsis-%s" % ver, "makensis.exe")
            if os.path.isfile(p):
                return p
    return shutil.which("makensis")


def linux_flavour():
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            info = dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
    except OSError:
        return "debian"
    ids = (info.get("ID", "") + " " + info.get("ID_LIKE", "")).replace('"', "").lower()
    if os.path.exists("/run/ostree-booted") or "steamos" in ids:
        return "immutable"
    for k in ("fedora", "arch", "debian", "ubuntu"):
        if k in ids:
            return "debian" if k == "ubuntu" else k
    return "debian"


def makensis_hint():
    return makensis_hints()["macos" if host.host_os() == "macos" else linux_flavour()]


def brew_formulae():
    """The Homebrew formulae the macos target links (package.brew)."""
    return list(host.g().m.get("package", {}).get("brew", []))


def sdl3_installed():
    """The installed SDL3's version, or "" when none is found:
    `pkg-config --modversion sdl3`, else the Homebrew keg that holds
    libSDL3.0.dylib (Cellar/sdl3/<version>[_<revision>])."""
    for tool, args in (
        (shutil.which("pkg-config"), ["--modversion", "sdl3"]),
        (host.brew(), ["--prefix", "sdl3"]),
    ):
        if not tool:
            continue
        r = subprocess.run([tool, *args], capture_output=True, text=True)
        out = r.stdout.strip()
        if r.returncode or not out:
            continue
        if args[0] == "--prefix":
            if not os.path.isfile(os.path.join(out, "lib", "libSDL3.0.dylib")):
                continue
            out = os.path.basename(os.path.realpath(out)).split("_")[0]
        if re.match(r"^\d+\.\d+", out):
            return out
    return ""


def _major_minor(version):
    """(major, minor), or None when the string is not "X.Y...": game.toml
    takes any string, and doctor never crashes on one."""
    m = re.match(r"^(\d+)\.(\d+)", version)
    return tuple(int(x) for x in m.groups()) if m else None


def sdl3_report(installed, pin):
    """The doctor line for SDL3 and a warning, or None, for the installed
    version against game.toml's [toolchain] sdl3. Only an older major.minor
    warns: a patch release behind changes no API, and an old SDL3 never
    blocks the macos target (the toolkit's CMake floor decides that)."""
    have = installed or "not found"
    line = "sdl3:       %s" % have + (" (pin %s)" % pin if pin else "")
    have_mm, pin_mm = _major_minor(installed or ""), _major_minor(pin or "")
    if have_mm and pin_mm and have_mm < pin_mm:
        return line, "SDL3 %s is older than the pinned %s: brew upgrade sdl3" % (installed, pin)
    return line, None


def brew_missing(pkgs=None):
    pkgs = brew_formulae() if pkgs is None else pkgs
    brew = host.brew()
    if not brew:
        return list(pkgs)
    missing = []
    for p in pkgs:
        r = subprocess.run(
            [brew, "--prefix", "--installed", p],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if r.returncode != 0:
            missing.append(p)
    return missing


def quarantined(path):
    if host.host_os() != "macos" or not os.path.exists(path):
        return False
    r = subprocess.run(
        ["xattr", "-p", "com.apple.quarantine", path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return r.returncode == 0


def windows_long_paths_enabled():
    try:
        import winreg

        k = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem"
        )
        return winreg.QueryValueEx(k, "LongPathsEnabled")[0] == 1
    except (ImportError, OSError):
        return None


def windows_path_warnings(root=None, long_paths=None):
    root = host.g().root if root is None else root
    w = []
    if len(root) > 60:
        w.append(
            "the checkout path is %d characters; the build nests deep, so use a short "
            "path such as C:\\b2" % len(root)
        )
    if long_paths is False:
        w.append("LongPathsEnabled is off; enable it, and run 'git config core.longpaths true'")
    return w


def dump_state():
    """(sha256 or None, known): the dump against xbe.sha256, or with the
    same sections (fingerprint.py: a header-only difference is known). An
    empty list means every dump is known (the check is off)."""
    v = fingerprint.current()
    if v is None:
        return None, False
    return v.sha, v.verdict in (fingerprint.KNOWN, fingerprint.HEADER)


def dump_fix(game_files=None):
    """The two ways to a dump, for every message that finds none."""
    g = host.g()
    return "run '%s import PATH' with your disc image or folder, or put the files in %s/" % (
        host.cli_name(),
        game_files or g.rel(g.game_files),
    )


def assets_line():
    """The dump's file count against [data] reference_files, '' when the
    game sets none. Information only: a mod may add or drop files."""
    from . import dump

    g = host.g()
    want = g.m["data"]["reference_files"]
    if not want or not os.path.isdir(g.game_files):
        return ""
    n = dump.dump_file_count(g.game_files)
    if n == want:
        return "%d files (as the reference dump)" % n
    return "%d files (the reference dump has %d, %d %s)" % (
        n,
        want,
        abs(n - want),
        "fewer" if n < want else "more",
    )


# What the last doctor_report found missing for any build (setup can fix
# most of it): doctor's exit status when the game packages no steamos.
PROBLEMS = []
# toolkit.features() of the last report, or None before setup: report_json
# reads it rather than probing the checkout again.
FEATURES = [None]
# The last report's resources object (D5), for report_json.
RESOURCES = [None]


def enhance_off_warnings(g, slug):
    """A build tree of this checkout configured with the enhancements layer
    off while game.toml's stock build turns it on. CMake keeps a cached
    value and `build` configures a tree only once, so a tree made before
    the game set ON (or by a CMakeLists without an ON default) stays off:
    no render scale, no menu options of the layer, no HUD pack loader."""
    from . import manifest
    from .package import lib as pkg_lib

    if not manifest.builds_enhance(g.m):
        return []
    out, seen = [], set()
    for t in g.m["build"]["targets"]:
        bdir = g.build_dir(t)
        if bdir in seen:
            continue
        seen.add(bdir)
        cache = os.path.join(bdir, "CMakeCache.txt")
        if not os.path.isfile(cache):
            continue
        v = pkg_lib.read_cache(cache).get("XBOXRECOMP_ENHANCE")
        if v is not None and not pkg_lib.enhance_on({"XBOXRECOMP_ENHANCE": v}):
            out.append(
                "%s caches XBOXRECOMP_ENHANCE=%s, so its build has no enhancements layer "
                "(nor HUD pack): %s build %s -- -DXBOXRECOMP_ENHANCE=ON"
                % (g.rel(bdir), v or '""', slug, t)
            )
    return out


def doctor_report():
    """(lines, packageable targets, blocked {target: reason})."""
    from . import dump

    g = host.g()
    slug = host.prog()
    os_name, arch = host.host_os(), host.host_arch()
    lines = ["host:       %s %s, Python %s" % (os_name, arch, platform.python_version())]
    blocked = {}
    problems = []
    try:
        uv, ver = env.find_uv()
        lines.append("uv:         %s %s" % (uv, ".".join(map(str, ver))))
        ok, why = env.lock_in_step(uv)
        lines.append(
            "lock:       "
            + (
                "uv.lock in step with pyproject.toml"
                if ok
                else "uv lock --check failed (stale uv.lock? maintainers: %s pins refresh): " % slug
                + (why or "no message")
            )
        )
    except CliError as e:
        lines.append("uv:         %s" % e)
        # A working .venv still builds and packages; only setup needs uv.
        if not env.venv_ready():
            problems.append("no uv (%s)" % env.UV_HINT[os_name])
    # venv tools
    b = host.venv_bin()
    for t in ("cmake", "ninja"):
        p = os.path.join(b, t + host.exe_suffix())
        lines.append(
            "%-11s %s"
            % (
                t + ":",
                p
                if os.path.isfile(p)
                else "missing in .venv (run '%s setup'); system: %s"
                % (slug, shutil.which(t) or "none"),
            )
        )
        if not os.path.isfile(p):
            problems.append("no %s in .venv (%s setup; or --system-tools)" % (t, slug))
    try:
        lines.append("tools py:   %s" % toolkit.tool_python())
    except CliError as e:
        lines.append("tools py:   %s" % e)
        problems.append("no tools Python (%s setup)" % slug)
    lines.append(cli_dir.doctor_line())
    w = cli_dir.drift_warning()
    if w:
        lines.append("warning:    " + w)
    tk = toolkit.toolkit_dir()
    if os.path.isdir(os.path.join(tk, "tools")):
        head = host.git_head(tk) or "?"
        note = toolkit.pin_note(tk, g.m["toolkit"])
        lines.append("toolkit:    %s @ %s%s" % (tk, head[:12], note))
        w = toolkit.drift_warning("toolkit", tk, g.m["toolkit"])
        if w:
            lines.append("warning:    " + w)
        w = toolkit.dirty_warning(tk)
        if w:
            lines.append("warning:    " + w)
        off = toolkit.off_pin(tk, g.m["toolkit"])
        if toolkit.overridden():
            # The builds' own rule (toolkit.pin_mismatch): a toolkit named
            # on purpose is not judged against the pin.
            lines.append("            XBOXRECOMP_DIR: not checked against the [toolkit] pin")
        elif off:
            problems.append(
                "toolkit not at the pin %s: HEAD is %s, so build, analyze, recomp and bench "
                "refuse it (%s setup)" % (off, head[:12], slug)
            )
        FEATURES[0] = toolkit.features(tk)
        lines.append("features:   " + features_line(FEATURES[0]))
    else:
        lines.append("toolkit:    missing at %s (run '%s setup')" % (tk, slug))
        problems.append("no toolkit (%s setup)" % slug)
    try:
        root = fetch.mingw_root()
        cc = (
            os.path.join(root, "bin", "x86_64-w64-mingw32-clang" + host.exe_suffix())
            if root
            else shutil.which("x86_64-w64-mingw32-clang")
        )
        lines.append("llvm-mingw: %s" % (root or cc))
        if quarantined(cc or ""):
            lines.append(
                "            quarantined: macOS will refuse it; clear with "
                "xattr -dr com.apple.quarantine '%s'" % root
            )
            problems.append("llvm-mingw quarantined")
    except CliError as e:
        lines.append("llvm-mingw: %s" % e)
        problems.append("no llvm-mingw (%s setup)" % slug)
    rl, RESOURCES[0] = resources_report(os_name)
    lines += rl
    gen_ok = os.path.isfile(os.path.join(g.gen, "recomp_funcs.h"))
    verdict = fingerprint.current()
    sha = verdict and verdict.sha
    xbe_rel, gf_rel = g.rel(g.xbe), g.rel(g.game_files)
    lines.append(
        "game files: %s"
        % ((xbe_rel + fingerprint.doctor_text(verdict)) if sha else "MISSING: " + dump_fix())
        + (dump.origin_note() if sha else "")
    )
    left = dump.leftover_note()
    if left:
        lines.append("            " + left)
    # After the leftover note, which continues the game files line.
    assets = assets_line() if sha else ""
    if assets:
        lines.append("assets:     " + assets)
    lines.append(
        "gen/:       %s"
        % ("present" if gen_ok else "not generated yet (%s analyze, %s recomp)" % (slug, slug))
    )
    for w in enhance_off_warnings(g, slug):
        lines.append("warning:    " + w)
    envs = [g.m["game"][k] for k in ("env_header", "env_doc") if g.m["game"][k]]
    if envs:
        lines.append(
            "game env:   %s"
            % ", ".join(e + ("" if os.path.isfile(g.path(e)) else " (missing)") for e in envs)
        )
    cfg = os.path.join(g.content or os.path.join(g.root, "packaging"), config_defaults.NAME)
    dl = config_defaults.doctor_line(cfg)
    if dl:
        lines.append("defaults:   " + dl)
    ml = config_defaults.missing_line(cfg)
    if ml:
        lines.append("            " + ml)
    from . import manifest

    if manifest.builds_enhance(g.m):
        for w in config_defaults.menu_warnings(cfg, toolkit.toolkit_dir()):
            lines.append("warning:    menu: " + w)
    if os_name == "macos":
        lines.append("DEVELOPER_DIR: %s" % host.build_env().get("DEVELOPER_DIR", "(Xcode default)"))
        pin = g.m["toolchain"]["sdl3"]
        installed = sdl3_installed()
        if pin or installed:
            line, w = sdl3_report(installed, pin)
            lines.append(line)
            if w:
                lines.append("warning:    " + w)
    if os_name == "windows":
        for w in windows_path_warnings(g.root, windows_long_paths_enabled()):
            lines.append("warning:    " + w)
    if not sha:
        problems.append("no %s" % xbe_rel)
    PROBLEMS[:] = problems
    ok = not problems
    why = problems_why = "; ".join(problems)
    if not ok:
        blocked["steamos"] = why
    mk = makensis_path()
    lines.append("makensis:   %s" % (mk or "missing (windows target only): " + makensis_hint()))
    if not ok:
        blocked["windows"] = why
    elif not mk:
        blocked["windows"] = "makensis: " + makensis_hint()
    if os_name != "macos":
        blocked["macos"] = "needs a macOS host (Apple clang, codesign, hdiutil)"
    else:
        missing = brew_missing()
        clt = os.path.isdir(host.CLT)
        if not clt:
            blocked["macos"] = "Command Line Tools: xcode-select --install"
        elif missing:
            blocked["macos"] = "Homebrew: brew install %s" % " ".join(missing)
        elif not ok:
            blocked["macos"] = why
    wanted = g.m["package"]["targets"] if "package" in g.m else []
    if "linux" in wanted or "linux" in g.m["build"]["targets"]:
        if os_name == "windows":
            blocked["linux"] = "needs a macOS or Linux host (docker builds its sysroot)"
        else:
            from . import linux_sdk

            ll, why = linux_sdk.doctor_lines(toolkit.toolkit_dir())
            lines.extend(ll)
            if why or not ok:
                blocked["linux"] = why or problems_why
    if "android" in g.m["build"]["targets"] or "android" in wanted:
        # The SDK, NDK, JDK and rustup setup --android found; every piece
        # missing is setup's to fetch, so only an unpinned host blocks.
        from .android import sdk as android_sdk

        try:
            android_sdk.host_key(os_name)
            for k, v in android_sdk.doctor_lines():
                lines.append("%-11s %s" % (k + ":", v))
        except CliError as e:
            blocked["android"] = str(e)
        if not ok:
            blocked.setdefault("android", problems_why)
    blocked = {t: w for t, w in blocked.items() if t in wanted}
    targets = [
        t
        for t in ("windows", "steamos", "macos", "linux", "android")
        if t in wanted and t not in blocked
    ]
    if "package" not in g.m:
        lines.append("package:    game.toml has no [package]: nothing to package")
    lines.append("next:       " + next_step(problems, gen_ok, gf_rel))
    return lines, targets, blocked


SOURCES = {"game.toml": "game", "estimated from gen/": "estimate"}


def resources_report(os_name):
    """(lines, json) for memory, cores, disk and the job count of a package
    of this computer's target (D5). Low memory or disk is a warning, never
    one of the problems: doctor builds nothing, and package sizes itself
    (or refuses, D9) when it runs."""
    from . import package

    g = host.g()
    target = "macos" if os_name == "macos" else "windows"
    total, avail, ncores = resources.mem_total(), resources.mem_available(), resources.cores()
    s = resources.plan(target)
    root = resources.existing(g.root)
    free = resources.disk_free(root)
    need = None
    try:
        stages = {"build", "package"}
        if not os.path.isfile(os.path.join(g.gen, "recomp_funcs.h")):
            stages.add("generate")
        if not os.path.isdir(g.game_files):
            # A first run imports the dump: game.toml's game_files_mib.
            stages.add("import")
        a = SimpleNamespace(target=target if os_name == "macos" else "steamos", out=g.dist)
        need = sum(n.n for n in package.disk_needs(a, stages)) + resources.SLACK
    except Exception:
        need = None
    warnings = list(s.warnings)
    w = resources.tool_warning(avail, total)
    if w:
        warnings.append(w)
    if need is not None and free is not None and free < need:
        warnings.append(
            "disk: %s free, a build needs about %s: package will refuse to start"
            % (resources.gb(free), resources.gb(need))
        )
    gb = resources.gb
    lines = [
        "memory:     "
        + (
            "%s, %s available now" % (gb(total), gb(avail))
            if total and avail is not None
            else "unknown"
        ),
        "cores:      %s" % (ncores or "unknown"),
        "disk:       "
        + (
            "%s free in %s%s"
            % (gb(free), root, " (a build needs about %s)" % gb(need) if need else "")
            if free is not None
            else "unknown"
        ),
        "build jobs: %d (%s)"
        % (
            s.jobs,
            "generated code %d at a time, about %s each: %s"
            % (s.gen_jobs, gb(s.gen_job), s.gen_source)
            if avail is not None
            else "available memory unknown",
        ),
    ]
    lines += ["warning:    " + w for w in warnings]
    src = s.gen_source or ""
    return lines, {
        "cores": ncores,
        "mem_total": total,
        "mem_available": avail,
        "disk_free": free,
        "disk_need": need,
        "jobs": s.jobs,
        "gen_jobs": s.gen_jobs,
        "gen_job_bytes": s.gen_job,
        "gen_job_source": "measured" if src.startswith("measured") else SOURCES.get(src),
        "warnings": warnings,
    }


def features_line(feats):
    """What the toolkit has of the fork's parts, and what it lacks: on
    upstream xboxrecomp a build still works, with the CPU rasteriser, no
    config.toml and the busy-wait loops as on the Xbox."""
    labels = toolkit.feature_labels()
    has = [labels[k] for k in labels if feats.get(k)]
    lacks = [labels[k] for k in labels if not feats.get(k)]
    if not lacks:
        return ", ".join(has)
    return "%s; no %s" % (", ".join(has) or "the base toolkit only", ", ".join(lacks))


def next_step(problems, gen_ok, game_files):
    """One line for a fresh tree, where everything is missing at once: the
    first fix in setup order (uv, then setup, then the dump, then the
    pipeline), so the eight 'missing' lines above it end in one thing to
    do."""
    cmd = host.cli_name()
    if any(p.startswith("no uv") for p in problems):
        return "install uv: " + env.uv_hint()
    fixes = [p for p in problems if "setup" in p or "quarantined" in p]
    if fixes:
        return "'%s setup' (%s)" % (cmd, "; ".join(p.split(" (")[0] for p in fixes))
    if any(p.startswith("no ") and p.endswith(".xbe") for p in problems):
        return dump_fix(game_files)
    if not gen_ok:
        return "'%s analyze', then '%s recomp' ('%s all' builds too)" % (cmd, cmd, cmd)
    if "package" not in host.g().m:
        return "'%s build'" % cmd
    return "'%s build', or '%s package <target>'" % (cmd, cmd)


def report_json(lines, targets, blocked):
    """doctor_report()'s result as data for the build wizard: nothing is
    recomputed but `blockers`, setup.host_blockers per package target for a
    run that imports a dump (what setup cannot fetch, each with its fix;
    the wizard enables a target when it has none)."""
    import json

    from . import layout, setup

    g = host.g()
    wanted = g.m["package"]["targets"] if "package" in g.m else []
    nxt = [x for x in lines if x.startswith("next:")]
    return json.dumps(
        {
            "host": {
                "os": host.host_os(),
                "arch": host.host_arch(),
                "python": platform.python_version(),
            },
            "lines": lines,
            "targets": targets,
            "blocked": blocked,
            "blockers": {t: setup.host_blockers(t, importing=True) for t in wanted},
            "problems": list(PROBLEMS),
            "next": nxt[-1].split(":", 1)[1].strip() if nxt else "",
            # {feature: bool} of the toolkit checkout; null before setup.
            "toolkit_features": FEATURES[0],
            # D5: memory, cores, disk and the job count; null when unknown.
            "resources": RESOURCES[0],
            # The layout block (docs/layout.md): problems and notes. A
            # maintainer's matter, so it never blocks a target.
            "layout": layout.report(g),
        },
        indent=2,
    )
