"""xbr: the command line. A game's wrapper runs

  uv run --project <this checkout> --locked xbr --game <root> --prog <slug> ARGS

so every message and the help read `<slug> ...` (blinx2 for BLiNX 2), as
the game's single-file CLI did. The commands and their help are below; the
top-level help is helptext.py's.

Developer tools outside the help's command list (the game's former
scripts): `golden`, `pacing-stats`, `bench-matrix`,
`audio-check` (each passes the game's paths from game.toml and takes the
script's own arguments), and `wrapper --check` (the game's bootstrap against this CLI's
template).
"""

import argparse
import os
import sys

from . import build as build_mod
from . import (
    disk,
    fingerprint,
    helptext,
    host,
    manifest,
    pins,
    pipeline,
    resources,
    scaffold,
    setup,
)
from . import doctor as doctor_mod
from .host import CliError

COMMANDS = []  # (name, help, configure(parser), func(args)), in --help order


def command(name, help, configure=None):
    def wrap(func):
        COMMANDS.append((name, help, configure, func))
        return func

    return wrap


def _build_target_help():
    targets = host.g().m["build"]["targets"]
    if "windows" in targets and "macos" in targets:
        return "default: macos on a macOS host, windows elsewhere"
    return "default: %s (game.toml's build.targets)" % (targets[0] if targets else "windows")


def _cfg_build(p):
    p.add_argument(
        "target",
        nargs="?",
        choices=("windows", "macos", "linux", "android"),
        help=_build_target_help(),
    )
    p.add_argument(
        "--system-tools",
        action="store_true",
        help="use the host's cmake and ninja instead of the venv's",
    )
    p.add_argument(
        "--stale-gen-ok",
        action="store_true",
        help="build even when gen/ is stale against its key (analyze and recomp to fix)",
    )
    p.add_argument(
        "--allow-traced-gen",
        action="store_true",
        help="build even when gen/ is a store-traced debug lift (recomp --trace-stores)",
    )
    p.add_argument(
        "--debuggable",
        action="store_true",
        help="android: a debuggable APK (run-as, simpleperf, android run --env); "
        "default: a release APK",
    )
    resources.add_jobs(p)
    build_mod.add_ccache_flag(p)
    resources.add_flag(p)
    disk.add_flag(p)
    _mods_flags(p)
    p.set_defaults(passthrough="extra CMake arguments")


def _help_build():
    b = host.g().m["build"]
    return "compile the executable: %s/ (windows), %s/ (macos), %s/ (linux) or %s/ (android)" % (
        b["windows_dir"],
        b["macos_dir"],
        b["linux_dir"],
        b["android_dir"],
    )


def cmd_build(a):
    target = a.target or build_mod.default_build_target()
    if a.debuggable and target != "android":
        raise CliError("--debuggable goes with build android")
    args = [x for x in a.extra if x != "--"]
    resources.check_disk([resources.build_need(build_mod.build_dir(target))], a.ignore_disk_space)
    host.step("build %s" % target)
    fingerprint.warn(fingerprint.ensure())
    host.say(
        "built %s"
        % build_mod.build(
            target,
            args,
            a.system_tools,
            stale_ok=a.stale_gen_ok,
            jobs=a.jobs,
            traced_ok=a.allow_traced_gen,
            ccache=getattr(a, "ccache", None),
            debuggable=a.debuggable,
        )
    )


def _stage_cmd(fn):
    def cmd(a):
        if fn is pipeline.stage_recomp:
            # The standalone recomp is a build in the db (benchdb, D13).
            from .benchdb import live

            extra = list(a.extra)
            if getattr(a, "trace_stores", None) is not None:
                # Recorded in the stage extras like any passthrough, so the
                # generation key says gen/ is instrumented.
                extra = pipeline.trace_stores_args(a.trace_stores) + extra
            live.gen_verb(
                host.g(), "recomp", [("recomp", lambda: fn(extra))], _toolkit_dir_or_none()
            )
        else:
            fn(a.extra)

    return cmd


def _toolkit_dir_or_none():
    from . import toolkit

    try:
        return toolkit.toolkit_dir()
    except Exception:  # noqa: BLE001 (the record just lacks the toolkit tree)
        return None


def _cfg_stage(p):
    _mods_flags(p)
    p.set_defaults(passthrough="extra arguments for the stage's tool")


def _mods_flags(p):
    from .mods import cli as mods_cli

    mods_cli.add_build_flags(p)
    p.set_defaults(mods_build_set=True)


# The commands whose inputs are the game plus its mod packages (the build
# set, drop-in mods D4) take _mods_flags, which marks them: they merge it in
# before they run.
def apply_mods(a):
    if not getattr(a, "mods_build_set", False):
        return
    from .mods import effective

    effective.apply(
        host.g(),
        getattr(a, "mods_dir", None),
        getattr(a, "mods_dir_move", False),
        user=not getattr(a, "no_user_mods", False),
    )


def _cfg_recomp(p):
    _cfg_stage(p)
    p.add_argument(
        "--trace-stores",
        nargs="?",
        const=True,
        default=None,
        metavar="RANGES",
        help="debug lift: log every guest store into RANGES (LO+LEN or LO-HI, "
        "comma-separated; default [pipeline] trace_stores) to a file at run "
        "time; RECOMP_TRACE=stores=... overrides the ranges",
    )


def _cfg_all(p):
    p.add_argument(
        "--system-tools",
        action="store_true",
        help="all: use the host's cmake and ninja instead of the venv's",
    )
    resources.add_jobs(p)
    build_mod.add_ccache_flag(p)
    resources.add_flag(p)
    disk.add_flag(p)
    _mods_flags(p)


def _cfg_analyze(p):
    resources.add_flag(p)
    _mods_flags(p)


def cmd_analyze(a, more=()):
    fingerprint.warn(fingerprint.ensure())
    resources.check_disk([resources.generate_need()] + list(more), a.ignore_disk_space)
    resources.warn_tools()
    from .benchdb import live

    live.gen_verb(host.g(), "analyze", pipeline.analyze_stages(), _toolkit_dir_or_none())


def cmd_all(a):
    target = build_mod.default_build_target()
    cmd_analyze(a, [resources.build_need(build_mod.build_dir(target))])
    from .benchdb import live

    # Timed as the standalone verb is: `all` was the one recomp with no row.
    live.gen_verb(host.g(), "recomp", [("recomp", pipeline.stage_recomp)], _toolkit_dir_or_none())
    host.step("build")
    build_mod.build(target, (), a.system_tools, jobs=a.jobs, ccache=getattr(a, "ccache", None))


def _cfg_setup(p):
    p.add_argument(
        "--dev",
        action="store_true",
        help="also the dev group: pytest, ruff and the toolkit's test dependencies",
    )
    p.add_argument("--no-toolkit", action="store_true", help="do not clone the toolkit")
    p.add_argument("--force", action="store_true", help="fetch the toolchain again")
    p.add_argument(
        "--ios",
        action="store_true",
        help="also build the pinned SDL3 static for iPadOS (device and Simulator; needs Xcode)",
    )
    p.add_argument(
        "--android",
        action="store_true",
        help="also the Android SDK and NDK (ANDROID_SDK_ROOT, else the host's standard place), "
        "a JDK and rustup when the host has none, SDL3, the dsp56300 JIT, the launcher icon "
        "and the debug keystore for build android",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="with --android: say what it would fetch or build for Android, and change nothing",
    )
    p.add_argument(
        "--accept-android-sdk-license",
        action="store_true",
        help="with --android: accept Google's Android SDK licence for the pinned packages "
        "(without it setup stops and names the licence to read)",
    )


def cmd_setup(a):
    if a.dry_run:
        if not a.android:
            raise CliError("--dry-run goes with --android")
        from .android import setup as android_setup

        android_setup.setup_android(dry=True)
        return 0
    setup.run_setup(a.dev, a.force, a.no_toolkit, ios=a.ios)
    if a.android:
        from .android import setup as android_setup

        android_setup.setup_android(a.accept_android_sdk_license, a.force)
    return cmd_doctor(a)


def _cfg_android(p):
    from .android import adb

    adb.configure(p)


def cmd_android(a):
    from .android import adb

    return adb.run_command(a)


def _cfg_doctor(p):
    p.add_argument(
        "--json",
        action="store_true",
        help="the report as JSON (the build wizard reads it); no other output",
    )


def _cfg_features(p):
    pass


def cmd_features(a):
    from . import shared_features

    lines, ok = shared_features.text_lines(host.g())
    for line in lines:
        host.say(line)
    return 0 if ok else 1


def cmd_doctor(a):
    lines, targets, blocked = doctor_mod.doctor_report()
    if getattr(a, "json", False):
        # The report is data and `blockers` carries the verdict: a fresh
        # clone has packaged nothing yet, and the wizard must still read it.
        print(doctor_mod.report_json(lines, targets, blocked))
        return 0
    host.step("doctor")
    for line in lines:
        host.say(line)
    host.say()
    host.say("can package: %s" % (", ".join(targets) or "nothing yet"))
    for t, why in blocked.items():
        host.say("  %s: %s" % (t, why))
    # The layout block reports; it never changes the status (a player's
    # clone of a game with layout drift still packages).
    from . import layout

    host.say()
    for line in layout.text_lines(layout.report(host.g())):
        host.say(line)
    return doctor_status(targets)


def doctor_status(targets):
    if "steamos" in host.g().m.get("package", {}).get("targets", []):
        return 0 if "steamos" in targets else 1
    return 0 if not doctor_mod.PROBLEMS else 1


def _cfg_pins(p):
    p.add_argument("action", choices=("refresh",))
    p.add_argument(
        "--wizard",
        action="store_true",
        help="rewrite the uv and MinGit pins in the CLI's wizard/pins.json instead",
    )


def cmd_pins(a):
    if a.wizard:
        pins.wizard_pins_refresh()
        return
    pins.pins_refresh()


def _cfg_package(p):
    from .package import lib as pkg_lib

    b = host.g().m["build"]
    nonstock = pkg_lib.nonstock_help(b["nonstock_vars"], b["stock_cmake"])
    p.add_argument("target", choices=("windows", "steamos", "macos", "linux", "android"))
    _mods_flags(p)
    p.add_argument(
        "--accept-android-sdk-license",
        action="store_true",
        help="android: accept Google's Android SDK licence for the pinned packages "
        "(setup --android's flag)",
    )
    p.add_argument(
        "--dump",
        metavar="PATH",
        help="import your disc image or dump folder first (as '%s import PATH')" % host.g().slug,
    )
    p.add_argument(
        "--replace",
        action="store_true",
        help="with --dump: replace a %s/ that holds another dump" % _gf(),
    )
    p.add_argument("--no-build", action="store_true", help="package the existing build as it is")
    p.add_argument("--allow-debug", action="store_true", help="package a non-Release build")
    p.add_argument(
        "--allow-nonstock",
        action="store_true",
        help="package with %s (recorded)" % " or ".join(nonstock),
    )
    p.add_argument(
        "--archive", action="store_true", help="windows: also a stored .zip of the folder"
    )
    # One of the three when the base carries a pack (D3): a patch without
    # any would drop the pack the device has.
    hud = p.add_mutually_exclusive_group()
    hud.add_argument(
        "--hud-pack",
        nargs="?",
        const="",
        default=None,
        metavar="DIR",
        help="put your HUD texture pack (enhance hud; default dist/enhance/hud/) in the "
        "bundle and enable it in its config.default.toml (first installs and upgrades)",
    )
    hud.add_argument(
        "--keep-hud-pack",
        action="store_true",
        help="put the base's HUD pack in the patch again, the same bytes (from this "
        "folder's pack store, dist/enhance/hud/, or made again the same); needs a base",
    )
    hud.add_argument(
        "--clear-hud-pack",
        action="store_true",
        help="no HUD pack: a patch from a base with one removes it",
    )
    hud.add_argument(
        "--texture-pack",
        nargs="?",
        const="",
        default=None,
        metavar="DIR",
        help="put your texture pack (enhance textures build; default dist/enhance/textures/) "
        "in the bundle instead of a HUD pack, and enable it in its config.default.toml",
    )
    hud.add_argument(
        "--texture-preset",
        metavar="NAME",
        help="make the texture pack of this preset first (enhance textures build), then as "
        "--texture-pack. It is made from your own game files",
    )
    hud.add_argument(
        "--keep-texture-pack",
        action="store_true",
        help="put the base's texture pack in the patch again, the same bytes (from this "
        "folder's pack store or dist/enhance/textures/); needs a base",
    )
    hud.add_argument(
        "--clear-texture-pack",
        action="store_true",
        help="no texture pack: a patch from a base with one removes it",
    )
    p.add_argument(
        "--seed-config",
        metavar="FILE",
        help="a config.toml with your options: each installer copies it to the data "
        "folder's config/config.toml when that file does not exist yet",
    )
    p.add_argument("--out", default=host.g().dist, help="output directory (default dist/)")
    p.add_argument(
        "--keep-stage",
        action="store_true",
        help="keep the staging tree (OUT/.stage-<target>/) after a successful run, so the "
        "next run reuses it in place; by default it is removed (a failed run always keeps it)",
    )
    p.add_argument(
        "--verify",
        action="store_true",
        help="hash every recorded output and game file instead of trusting size and "
        "mtime (slower; for a folder copied or restored from elsewhere)",
    )
    p.add_argument(
        "--plan",
        action="store_true",
        help="only say which stages would be reused and which would run, and why, "
        "with estimates from build-logs/timings.json; runs and records nothing",
    )
    p.add_argument("--json", action="store_true", help="with --plan: the plan as JSON")
    p.add_argument(
        "--clean",
        nargs="?",
        const="build",
        choices=("build", "all"),
        default=None,
        metavar="all",
        help="rebuild everything: drop the build state, build-pkg-*/ and the staging "
        "trees first (gen/ stays when its key is current); --clean=all also drops "
        "gen/ and the analysis, which then rerun",
    )
    out = p.add_mutually_exclusive_group()
    out.add_argument(
        "--patch-from",
        metavar="BASE",
        help="make a patch against BASE: a manifest.json, an installed version folder or "
        "app, a bundle tar, or a bundle record's sha256 (package --plan --json lists them)",
    )
    out.add_argument(
        "--full",
        action="store_true",
        help="the full bundle, even when this host has an install a patch could update",
    )
    p.add_argument(
        "--allow-game-file-deletes",
        action="store_true",
        help="let a patch remove game files the base has (a rollback does not bring "
        "them back); refused by default",
    )
    p.add_argument(
        "--keep-bundles",
        type=_keep_count,
        default=None,
        metavar="N",
        help="bundles of the target kept in the output folder (default 2; older ones "
        "are deleted, their manifest records stay); 'all' deletes none",
    )
    p.add_argument(
        "--plain",
        action="store_true",
        help="plain line output, no live progress (also when not a terminal, or CI=1)",
    )
    p.add_argument(
        "--verbose",
        action="store_true",
        help="show every tool's output as it runs (implies --plain); "
        "it always goes to build-logs/ too",
    )
    p.add_argument(
        "--no-setup",
        action="store_true",
        help="never run setup, even when something is missing (own toolchain)",
    )
    p.add_argument(
        "--stale-gen-ok",
        action="store_true",
        help="package gen/ as it is, never regenerating it (a build host: gen/ came from "
        "the machine that has the analysis)",
    )
    p.add_argument(
        "--reconfigure", action="store_true", help="configure the packaging build tree afresh"
    )
    p.add_argument(
        "--system-tools",
        action="store_true",
        help="use the host's cmake and ninja instead of the venv's",
    )
    resources.add_jobs(p)
    build_mod.add_ccache_flag(p)
    resources.add_flag(p)
    disk.add_flag(p)


def cmd_package(a):
    from . import package

    if a.json and not a.plan:
        raise host.CliError("--json goes with --plan")
    if a.keep_hud_pack and a.full:
        raise host.CliError(
            "--keep-hud-pack keeps the base's pack, and --full has no base: "
            "pass --hud-pack for a pack in the full bundle"
        )
    if a.keep_texture_pack and a.full:
        raise host.CliError(
            "--keep-texture-pack keeps the base's pack, and --full has no base: "
            "pass --texture-pack for a pack in the full bundle"
        )
    package.cmd_package(a)


def _positive(v):
    try:
        n = int(v)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError("%s: want a whole number of 1 or more" % v)
    return n


def _keep_count(v):
    """--keep-bundles: a count of 1 or more, or "all" (0: nothing pruned)."""
    if v == "all":
        return 0
    try:
        return _positive(v)
    except argparse.ArgumentTypeError:
        raise argparse.ArgumentTypeError(
            "%s: want a whole number of 1 or more, or all" % v
        ) from None


def _cfg_clean(p):
    p.add_argument(
        "--bundles", action="store_true", help="the bundles in dist/ (their records stay)"
    )
    p.add_argument(
        "--build",
        action="store_true",
        help="build-pkg-*/, the staging trees and the build state (the program is "
        "rebuilt next time, in minutes)",
    )
    p.add_argument(
        "--all",
        action="store_true",
        help="both, gen/ and the analysis, and the state directory except the "
        "wizard's mark (your imported game files and the venv stay)",
    )
    p.add_argument("--yes", action="store_true", help="delete; without it, only list")
    p.add_argument("--json", action="store_true", help="the sizes as JSON")


def cmd_clean(a):
    from . import clean

    clean.cmd_clean(a)


def _gf():
    return host.g().rel(host.g().game_files)


def _cfg_import(p):
    p.add_argument("path", metavar="PATH", help="your disc image (.iso), or the dump's folder")
    p.add_argument(
        "--replace",
        action="store_true",
        help="replace a %s/ that holds another dump (removed once the new one is in)" % _gf(),
    )
    p.add_argument(
        "--link",
        action="store_true",
        help="developers: link %s/ to the folder instead of copying it (not on Windows)" % _gf(),
    )
    p.add_argument(
        "--check",
        action="store_true",
        help="compare the source with %s/ by name, size and sha256; write nothing" % _gf(),
    )


def cmd_import(a):
    from . import dump

    if a.check and (a.replace or a.link):
        raise CliError("--check writes nothing: it takes no --replace or --link")
    return dump.run_import(a.path, a.replace, a.link, a.check)


def _cfg_fingerprint(p):
    p.add_argument(
        "path",
        nargs="?",
        help="an XBE, a folder or a disc image (default: %s/)" % _gf(),
    )
    out = p.add_mutually_exclusive_group()
    out.add_argument(
        "--toml",
        action="store_true",
        help="maintainers: print game.toml's [xbe.sections] table for it",
    )
    out.add_argument("--json", action="store_true", help="the verdict as JSON")


def cmd_fingerprint(a):
    import json

    path = a.path or host.g().game_files
    try:
        v = fingerprint.of_path(path)
    except OSError as e:
        raise CliError("%s: %s" % (path, e.strerror or e)) from e
    if v is None:
        raise CliError("%s: not found" % path)
    if a.toml:
        print(fingerprint.toml_table(fingerprint.read_xbe(path)), end="")
        return
    if a.json:
        print(json.dumps(fingerprint.plan_record(v), indent=2))
        return
    rel = fingerprint.words_of(v.title_id, v.region, v.version)
    host.say("%s: %s (sha256 %s%s)" % (path, v.verdict, v.sha, "; " + rel if rel else ""))
    n = fingerprint.note(v)
    if v.variant:
        host.say(
            "a known variant: %s; import, analyze, build and package write its patch into "
            "game_files/, making it a listed dump" % v.variant
        )
    if not n and v.other:
        # header: no warning, the code is the reference's; still say so.
        n = "another release than this port's (%s), with the same sections" % v.ref
    if n:
        host.say(n)


def _cfg_match(p):
    p.add_argument("path", help="the other release's XBE, or the folder that holds it")
    p.add_argument(
        "--release",
        metavar="ID",
        help="the release file's name (default: from its certificate, e.g. pal-v3)",
    )


def cmd_match(a):
    from . import release_map

    release_map.run(a.path, a.release)


def _cfg_xbsdb(p):
    from . import xbsdb

    xbsdb.configure(p)


def cmd_xbsdb(a):
    from . import xbsdb

    xbsdb.run(a)


def _cfg_xdklib(p):
    from . import xdklib

    xdklib.configure(p)


def cmd_xdklib(a):
    from . import xdklib

    xdklib.run(a)


def _cfg_derive(p):
    from . import derive_names

    derive_names.configure(p)


def cmd_derive(a):
    from . import derive_names

    derive_names.run(a)


def _cfg_enhance(p):
    from .enhance import hud, textures

    sub = p.add_subparsers(dest="asset", metavar="asset")
    sub.required = True
    h = sub.add_parser(
        "hud",
        description="the HUD texture pack from your own dump: dist/enhance/hud/hud.pack "
        "(game.toml [enhance.hud]); never share it",
    )
    hud.configure(h)
    t = sub.add_parser(
        "textures",
        description="every texture of the game, from its sources and your dumps, and what a "
        "pack would cost (game.toml [enhance.textures]); never share what it reads",
    )
    textures.configure(t)
    from .enhance import overlay

    overlay.configure(
        sub.add_parser(
            "overlay",
            description="the overlay's game colour theme from your own dump: the accent and "
            "tint of the menu textures game.toml's [overlay.theme] names, solved for contrast "
            "and printed for review; writes dist/enhance/overlay/theme.toml",
        )
    )
    from .enhance import serve

    serve.configure(
        sub.add_parser(
            "serve",
            description="the upscale service contract over an upscaler of this machine, for "
            "another machine's builds (docs/upscale-service.md)",
        )
    )
    from .enhance import glyphs

    glyphs.configure(
        sub.add_parser(
            "glyphs",
            description="the game's run-time text redrawn for the render scale from its own "
            "glyph files and an outline font (game.toml [enhance.glyphs]): "
            "dist/enhance/glyphs/glyphs.xrgl for textures.glyphs; never share it",
        )
    )
    from .enhance import preview

    preview.configure(
        sub.add_parser(
            "preview",
            description="a local page to choose the upscalers and coverage, compare crops "
            "and import a run's misses; writes config/enhance-textures.toml",
        )
    )


def cmd_enhance(a):
    from .enhance import hud, textures

    if a.asset == "textures":
        return textures.run(a)
    if a.asset == "serve":
        from .enhance import serve

        return serve.run(a)
    if a.asset == "preview":
        from .enhance import preview

        return preview.run(a)
    if a.asset == "glyphs":
        from .enhance import glyphs

        return glyphs.run(a)
    if a.asset == "overlay":
        from .enhance import overlay

        return overlay.run(a)
    assert a.asset == "hud", a.asset
    return hud.run(a)


def _cfg_extract(p):
    from .extract import cli

    cli.configure(p)
    disk.add_flag(p)


def _cfg_mods(p):
    from .mods import cli

    cli.configure(p)


def cmd_mods(a):
    from .mods import cli

    return cli.run(a)


def cmd_extract(a):
    from .extract import cli

    return cli.run(a)


def register():
    """The command table, in --help order (the old blinx2.py's)."""
    COMMANDS.clear()
    command("build", _help_build(), _cfg_build)(cmd_build)
    for name, fn, help_ in pipeline.stages():
        command(name, help_, _cfg_recomp if name == "recomp" else _cfg_stage)(_stage_cmd(fn))
    command(
        "analyze",
        "parse, disasm, funcid, abi, names if a Ghidra export exists, then hooks if game.toml lists any",
        _cfg_analyze,
    )(cmd_analyze)
    command("all", "analyze, recomp, then build for this host's default target", _cfg_all)(cmd_all)
    command(
        "setup",
        "fetch the pinned toolchain for this host (venv, llvm-mingw, NSIS on Windows)",
        _cfg_setup,
    )(cmd_setup)
    command("doctor", "what this host has, and which targets it can package", _cfg_doctor)(
        cmd_doctor
    )
    command(
        "android",
        "the phone over adb: install the APK, push the game files, run, stop, logs, screenshot",
        _cfg_android,
    )(cmd_android)
    command(
        "features", "the toolkit features this game should have; fails on a gap", _cfg_features
    )(cmd_features)
    command("pins", "maintainers: rewrite config/setup-pins.json and uv.lock", _cfg_pins)(cmd_pins)
    command(
        "package",
        "a private bundle for windows, steamos, macos or linux in dist/; runs setup, "
        "generation and the build first when they are needed",
        _cfg_package,
    )(cmd_package)
    command(
        "mods",
        "mod packages: list, add (folder, zip or git URL), remove, enable, disable, check, "
        "generate, new, update (docs/mods.md)",
        _cfg_mods,
    )(cmd_mods)
    command(
        "clean",
        "free space in this folder: the bundles, the build trees, or all that "
        "package can make again (lists first; deletes with --yes)",
        _cfg_clean,
    )(cmd_clean)
    command(
        "import",
        "put your dump in %s/ from your disc image or a folder: checks the "
        "title first, never replaces a dump unasked" % _gf(),
        _cfg_import,
    )(cmd_import)
    command(
        "disc",
        "maintainers: your disc image from its backup into a temp dir for import "
        "--check/--replace or a command, then removed (disc list, disc run)",
        _cfg_disc,
    )(cmd_disc)
    command(
        "saves",
        "your own saves from a folder or zip into the game (saves list, saves import): "
        "backs up what is there first",
        _cfg_saves,
    )(cmd_saves)
    command(
        "report",
        "a bug report from the in-game menu (report inspect, report replay): what it "
        "holds, then its recordings played from boot on its saves",
        _cfg_report,
    )(cmd_report)
    command(
        "fingerprint",
        "the XBE's verdict against game.toml: known, header, modded data or modded code",
        _cfg_fingerprint,
    )(cmd_fingerprint)
    command(
        "match",
        "maintainers: map the port's names (docs/names.md) onto another release of "
        "the game: writes its config/releases/<id>.toml for review",
        _cfg_match,
    )(cmd_match)
    command(
        "xbsdb",
        "maintainers: the XDK library names XbSymbolDatabase finds in the XBE, into "
        "[pipeline] imported_symbols, below every hand name (docs/xbsdb.md)",
        _cfg_xbsdb,
    )(cmd_xbsdb)
    command(
        "xdklib",
        "maintainers: XDK library names by exact match of your XDK's .lib files "
        "(--lib or XBR_XDK_LIBS), into [pipeline] xdk_symbols (docs/xdklib.md)",
        _cfg_xdklib,
    )(cmd_xdklib)
    command(
        "derive",
        "maintainers: names for functions nothing else names (middleware strings, "
        "thunks, wrappers, another game of the engine), with a tier each, into "
        "[pipeline] derived_symbols (docs/derive.md)",
        _cfg_derive,
    )(cmd_derive)
    command(
        "enhance",
        "owner-made enhancement assets from your own dump (enhance hud: the HUD texture pack)",
        _cfg_enhance,
    )(cmd_enhance)
    command(
        "extract",
        "your dump's stages as a local Godot project (game.toml [extract]); never share it",
        _cfg_extract,
    )(cmd_extract)
    command(
        "wizard",
        "maintainers: the player's build wizard (config, build, check; docs/wizard.md)",
        _cfg_wizard,
    )(cmd_wizard)
    command(
        "public",
        "maintainers: the public repo (init, export, pr, audit; docs/layout.md)",
        _cfg_public,
    )(cmd_public)
    command(
        "hud-map",
        "developers: the game's HUD table for the HUD layer (capture, propose, review, "
        "emit, check; docs/commands.md)",
        _cfg_hudmap,
    )(cmd_hudmap)


def _cfg_disc(p):
    from . import disc

    disc.configure(p)


def cmd_disc(a):
    from . import disc

    return disc.run(a)


def _cfg_saves(p):
    from .saves import cli

    cli.configure(p)


def cmd_saves(a):
    from .saves import cli

    return cli.run(a)


def _cfg_report(p):
    from . import report

    report.configure(p)


def cmd_report(a):
    from . import report

    return report.run(a)


def _cfg_hudmap(p):
    from . import hudmap

    hudmap.configure(p)


def cmd_hudmap(a):
    from . import hudmap

    return hudmap.run(a)


def _cfg_public(p):
    from . import public

    public.configure(p)


def cmd_public(a):
    from . import public

    return public.run(a)


def _cfg_wizard(p):
    from . import wizard

    wizard.configure(p)


def cmd_wizard(a):
    from . import wizard

    return wizard.run(a)


class Parser(argparse.ArgumentParser):
    """The top level prints helptext's text: the same bytes whichever Python
    runs it (and the same as the bootstrap prints without uv)."""

    def format_help(self):
        G = host.g()
        b = G.m["build"]
        return helptext.top_help(self.prog, G.name, b["windows_dir"], b["macos_dir"])

    def error(self, message):
        # Not a command and not a path: it may be a mistyped dump path.
        if message.startswith("argument command: invalid choice"):
            message += "\nto import a disc image or a folder, pass a path that exists"
        super().error(message)


def make_parser(prog=None):
    G = host.g()
    prog = prog or G.slug
    doc = helptext.render(prog, G.name, G.m["build"]["windows_dir"], G.m["build"]["macos_dir"])
    ap = Parser(
        prog=prog,
        description=doc.split("\n\n", 1)[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=doc.split("\n\n", 1)[1],
    )
    # The sub-parsers are plain argparse: only the top level prints helptext.
    sub = ap.add_subparsers(dest="cmd", metavar="command", parser_class=argparse.ArgumentParser)
    sub.required = True
    register()
    for name, help_, configure, func in COMMANDS:
        # No help= on the sub-parsers: the epilog lists the commands, players'
        # first and the developers' apart.
        p = sub.add_parser(name, description=help_)
        if configure:
            configure(p)
        p.set_defaults(func=func)
    return ap, sub


def native_target(os_name=None):
    """What the wrapper with no arguments packages: the bundle for this host
    when the game makes it, else the first of package.targets this host can
    make (a game without macos bundles packages windows on a Mac)."""
    os_name = os_name or host.host_os()
    native = {"macos": "macos", "windows": "windows"}.get(os_name, "steamos")
    targets = host.g().m.get("package", {}).get("targets")
    if not targets or native in targets:
        return native
    for t in targets:
        if (t != "macos" or os_name == "macos") and (t != "linux" or os_name != "windows"):
            return t
    return native


def cmd_bench(argv, low_disk_ok=False):
    """The bench controller is loaded only here; its own help and argument
    handling are bench's."""
    from . import bench

    return bench.main(argv, host.g(), low_disk_ok=low_disk_ok)


def tool_argv(name, argv):
    """The developer tools, with the game's paths from game.toml."""
    G = host.g()
    golden = (
        ["--golden-json", G.golden_json, "--golden-frames", G.golden_frames, "--game-root", G.root]
        if G.golden_json
        else []
    )
    if golden:
        from .golden import enhance_args

        golden += enhance_args(G.m["golden"]["enhance_stock"])
    if name == "golden":
        from . import golden as mod
        from . import pipeline

        pipeline.warn_traced_gen()

        return mod.main(golden + argv)
    if name == "pacing-stats":
        from . import pacing_stats as mod

        return mod.main(golden + argv)
    if name == "bench-matrix":
        from . import bench_matrix as mod

        return mod.main(argv, prog="%s bench-matrix" % G.slug, exe_name=G.exe_name)
    if name == "audio-check":
        # numpy is the game's tools environment's, not this CLI's: the
        # script runs there, as it did from the game's scripts/.
        import subprocess

        from . import toolkit

        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "audio_check.py")
        return subprocess.run([toolkit.tool_python(), script] + argv).returncode
    if name == "wrapper":
        from . import wrapper

        return wrapper.main(argv, G)
    if name == "workflow":
        from . import workflow

        return workflow.main(argv, G)
    if name == "det":
        from . import det

        return det.main(argv)
    raise AssertionError(name)


TOOLS = (
    "golden",
    "pacing-stats",
    "bench-matrix",
    "audio-check",
    "wrapper",
    "workflow",
    "det",
)


def clean_environ():
    """`uv run` puts this CLI's own venv first on PATH and in VIRTUAL_ENV;
    the game's tools, uv calls and builds must not see it (uv would warn
    that VIRTUAL_ENV is not the game's .venv)."""
    venv = os.environ.get("VIRTUAL_ENV")
    if not venv or os.path.realpath(venv) != os.path.realpath(sys.prefix):
        return
    del os.environ["VIRTUAL_ENV"]
    b = os.path.join(venv, "Scripts" if os.name == "nt" else "bin")
    parts = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(
        p for p in parts if os.path.realpath(p) != os.path.realpath(b)
    )


def split_global(argv):
    """(game root, prog, rest) from a leading --game DIR --prog NAME."""
    root, prog = None, None
    while argv[:1] and argv[0] in ("--game", "--prog"):
        if len(argv) < 2:
            raise SystemExit("xbr: %s needs a value" % argv[0])
        if argv[0] == "--game":
            root = argv[1]
        else:
            prog = argv[1]
        argv = argv[2:]
    return root or os.getcwd(), prog, argv


def refused(name, e):
    """An error's lines, and a refusal's code after them (a front end's
    cue); returns the exit code."""
    print("%s: %s" % (name, e), file=sys.stderr)
    if isinstance(e, host.Refusal):
        print("%s: refused: %s" % (name, e.code), file=sys.stderr)
    return 1


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    root, prog, argv = split_global(argv)
    clean_environ()
    if argv[:1] == ["new"]:
        # The one command without a game: it writes the game.toml the
        # others load.
        return scaffold.main(argv[1:], prog or "xbr")
    if argv[:1] == ["wt"]:
        # Worktree sets are the workspace's, not a game's (wt.py).
        from . import wt

        return wt.main(argv[1:], root, prog or "xbr")
    if argv[:1] == ["frames"]:
        # Needs no game, as frame dirs can sit anywhere; inside one, its
        # golden.json pins the dumps its references came from.
        from . import frames

        have = os.path.isfile(os.path.join(root, manifest.FILE))
        argv, low_ok = disk.take_flag(argv)
        try:
            disk.check(disk.tier(argv), root, low_ok)
        except CliError as e:
            return refused(prog or "xbr", e)
        return frames.main(argv[1:], root if have else None, prog or "xbr")
    if argv in ([], ["-h"], ["--help"]) and not os.path.isfile(os.path.join(root, manifest.FILE)):
        # A first `xbr --help` outside any game: say how to start one rather
        # than fail on the missing manifest. Bare `xbr` would package, so it
        # gets the same text as an error.
        out = sys.stdout if argv else sys.stderr
        out.write(helptext.outside_help(prog or "xbr"))
        return 0 if argv else 1
    try:
        G = manifest.use(manifest.load(root))
    except manifest.ManifestError as e:
        print("%s: %s" % (prog or "xbr", e), file=sys.stderr)
        return 1
    name = prog or G.slug
    if argv[:1] == ["bench"]:
        argv, low_ok = disk.take_flag(argv)
        return cmd_bench(argv[1:], low_ok)
    if argv[:1] and argv[0] in TOOLS:
        argv, low_ok = disk.take_flag(argv)
        try:
            disk.check(disk.tier(argv), G.root, low_ok)
            return tool_argv(argv[0], argv[1:]) or 0
        except CliError as e:
            return refused(name, e)
    ap, sub = make_parser(name)
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help")):
        argv = ["package", native_target()] + argv
    elif argv[0] not in sub.choices and os.path.exists(argv[0]):
        # `<game> PATH`: the one line the README shows. A command name
        # wins over a folder of that name (the table is checked first). A
        # game with no [package] (a new port) only imports it.
        if "package" in G.m:
            argv = ["package", native_target(), "--dump", argv[0]] + argv[1:]
        else:
            argv = ["import"] + argv
    a, extra = ap.parse_known_args(argv)
    if extra and not getattr(a, "passthrough", None):
        ap.error("unrecognized arguments: %s" % " ".join(extra))
    if getattr(a, "replace", False) and a.cmd == "package" and not a.dump:
        sub.choices["package"].error("--replace goes with --dump PATH")
    a.extra = extra
    try:
        disk.check(disk.tier(argv), G.root, getattr(a, "low_disk_ok", False))
        apply_mods(a)
        return a.func(a) or 0
    except (CliError, manifest.ManifestError) as e:
        return refused(name, e)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
