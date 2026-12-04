"""package android (android-build-anywhere D6): the one command the wizard
runs for the Android target, as `package <target>` is for every other. It
is no bundle: nothing installs on this computer and the game files travel
over adb, so the output is the signed APK alone, copied into the output
folder. The shared stages are the other targets' own: the import, setup
(with setup --android), generate, then build android."""

import glob
import os
import shutil

from .. import build as build_mod
from .. import clean, cli_dir, dump, host, pipeline, resources, setup, toolkit
from ..android import adb as android_adb
from ..android import sdk
from ..android import setup as android_setup
from ..host import CliError

# The package flags that make or keep something the APK has no place for
# yet (a patch, a texture or HUD pack, the wizard's seed config): refused
# in plain words rather than ignored.
REFUSED = (
    ("patch_from", "--patch-from: an Android build is always the whole app (adb install -r)"),
    ("hud_pack", "--hud-pack: the Android app carries no texture pack yet"),
    ("keep_hud_pack", "--keep-hud-pack: the Android app carries no texture pack yet"),
    ("clear_hud_pack", "--clear-hud-pack: the Android app carries no texture pack yet"),
    ("texture_pack", "--texture-pack: the Android app carries no texture pack yet"),
    ("texture_preset", "--texture-preset: the Android app carries no texture pack yet"),
    ("keep_texture_pack", "--keep-texture-pack: the Android app carries no texture pack yet"),
    ("clear_texture_pack", "--clear-texture-pack: the Android app carries no texture pack yet"),
    ("seed_config", "--seed-config: the Android app takes its settings from files/config/"),
    ("no_build", "--no-build: package android always builds (build android)"),
    ("archive", "--archive: windows only"),
)

# What setup --android writes the first time, by piece (D9's figures,
# rounded up): the disk check and the wizard's estimate.
MiB = resources.MiB
SETUP_BYTES = {
    "no JDK": 400 * MiB,
    "no Android command-line tools": 200 * MiB,
    "no SDK packages": 3500 * MiB,
    "no SDL3 for Android": 100 * MiB,
    "no dsp56300 for Android": 1500 * MiB,
}
APK_BYTES = 150 * MiB


def refusals(a):
    out = []
    for attr, why in REFUSED:
        v = getattr(a, attr, None)
        if v not in (None, False):
            out.append(why)
    return out


def apk_name(app, version):
    return "%s-%s-android.apk" % (app, version)


def apk_pattern(app):
    return glob.escape(app) + "-*-android.apk"


def setup_needs(a):
    """The setup row's reasons: the shared tools, then Android's own."""
    if getattr(a, "no_setup", False):
        return []
    return setup.setup_needs("android", a.system_tools) + android_setup.needs()


def setup_bytes(needs):
    return sum(SETUP_BYTES.get(k, 0) for k in needs)


def disk_needs(a, stages, imp, needs):
    """D9's needs for android: the import, setup's downloads into the SDK
    root, gen/, build-android/ and the APK in the output folder."""
    G = host.g()
    out = []
    if "import" in stages and imp is not None and imp.writes:
        out.append(resources.Need("import", G.game_files, imp.total, "game files from the dump"))
    if "setup" in stages:
        out += resources.setup_need(needs, G.root, toolkit.toolkit_dir())
        n = setup_bytes(needs)
        if n:
            out.append(resources.Need("setup", sdk.sdk_root(), n, "the Android SDK, NDK and JDK"))
    if "generate" in stages:
        out.append(resources.generate_need())
    if "build" in stages:
        out.append(resources.build_need(G.build_dir("android")))
    out.append(resources.Need("package", a.out, APK_BYTES, "the APK"))
    return out


def plan_rows(a, imp):
    """[(stage, [why])] in run order; an empty why is a reuse."""
    from .plan import import_needed

    G = host.g()
    rows = []
    importing = imp is not None and imp.writes
    if importing:
        rows.append(("import", [imp.plan_why()]))
    else:
        from .. import buildstate
        from . import plib

        need = import_needed(buildstate.State(G.root), plib())
        rows.append(("import", ["needs the disc", need] if need else []))
    needs = setup_needs(a)
    rows.append(("setup", needs))
    if setup.TOOLKIT_NEEDS & set(needs):
        rows.append(("generate", ["checked after setup"]))
    elif importing:
        rows.append(("generate", ["checked after import"]))
    else:
        rows.append(("generate", list(pipeline.gen_stale_reasons())))
    # build android is Ninja's to judge: always run, quick when current.
    rows.append(("build", [os.path.basename(G.build_dir("android"))]))
    rows.append(("package", ["the APK"]))
    return rows


def plan_doc(a, rows, imp, needs):
    """The schema-1 plan the wizard reads (plan.finish's keys): no bases,
    the output always the whole app."""
    from .plan import load_timings, plan_xbe

    G = host.g()
    timings = load_timings(G.logs)
    stages = []
    for name, why in rows:
        est = None
        if why:
            vals = [
                v for k, v in timings.items() if k.startswith(name) and isinstance(v, (int, float))
            ]
            est = round(sum(vals), 1) if vals else None
        stages.append(
            {"stage": name, "action": "run" if why else "reuse", "why": why, "estimate_s": est}
        )
    run = [r for r in stages if r["action"] == "run"]
    known = [r["estimate_s"] for r in run if r["estimate_s"] is not None]
    names = [r["stage"] for r in run]
    vols = resources.by_volume(disk_needs(a, names, imp, needs))
    importing = imp is not None and imp.writes
    imp_row = stages[0]
    return {
        "schema": 1,
        "target": "android",
        "version": None,
        "stages": stages,
        "estimate_s": round(sum(known), 1) if known else 0,
        "unknown": [r["stage"] for r in run if r["estimate_s"] is None],
        "bases": [],
        "full_size": None,
        "output": {"kind": "full", "why": "", "base": None, "patch_size": None},
        "import": {
            "needed": importing or bool(imp_row["why"]),
            "why": imp_row["why"][-1] if imp_row["why"] else "",
        },
        "config_overrides": [],
        "xbe": plan_xbe(imp.src.path if importing else G.xbe),
        "disk": resources.disk_json(vols),
        "textures": None,
    }


def package(a):
    """package android: the plan, then each stage; the APK into a.out."""
    from . import app, plan_line

    G = host.g()
    bad = refusals(a)
    if bad:
        raise CliError("package android:\n  " + "\n  ".join(bad))
    a.out = os.path.abspath(a.out)
    dump_path = getattr(a, "dump", None)
    blockers = setup.host_blockers("android", importing=bool(dump_path))
    if blockers:
        raise CliError("cannot package android on this host:\n  %s" % "\n  ".join(blockers))
    imp = dump.prepare(dump_path, a.replace) if dump_path else None
    try:
        rows = plan_rows(a, imp)
        needs = dict(rows)["setup"]
        if getattr(a, "plan", False):
            from .plan import show

            show(plan_doc(a, rows, imp, needs), getattr(a, "json", False))
            return
        if getattr(a, "clean", None):
            clean.package_clean(a.clean, a.out)
            shutil.rmtree(G.build_dir("android"), ignore_errors=True)
        plan = [(n, ", ".join(w)) for n, w in rows if w]
        host.VIEW.plan = [n for n, _ in plan]
        host.say(plan_line(plan))
        names = [n for n, _ in plan]
        resources.check_disk(
            disk_needs(a, names, imp, needs), getattr(a, "ignore_disk_space", False)
        )
    except BaseException:
        if imp is not None:
            imp.src.close()
        raise
    if imp is not None and "import" in names:
        host.mark("import")
        imp.run(warn_unknown=False)
    elif imp is not None:
        imp.src.close()
    if "setup" in names:
        host.mark("setup")
        setup.run_setup(need_uv=False, mingw=False)
        android_setup.setup_android(getattr(a, "accept_android_sdk_license", False))
    if "generate" in names:
        host.mark("generate")
        why = pipeline.gen_stale_reasons()
        if why:
            host.say("generate: %s" % ", ".join(why))
            resources.warn_tools()
            pipeline.reset_stage_extras()
            pipeline.analyze()
            pipeline.stage_recomp()
        else:
            host.say("gen/ is current")
    host.mark("build")
    host.step("build android (%s)" % os.path.basename(G.build_dir("android")))
    apk = build_mod.build(
        "android",
        [],
        a.system_tools,
        stock=True,
        reconfigure=a.reconfigure,
        stale_ok=True,
        jobs=getattr(a, "jobs", 0),
    )
    host.mark("package")
    host.step("copy the APK")
    from . import plib

    try:
        version = plib().compute_version(
            G.root, toolkit.toolkit_dir(), G.gen, apk, cli_dir.source_dir(), ""
        )
    except ValueError as e:
        raise CliError(str(e)) from e
    os.makedirs(a.out, exist_ok=True)
    dest = os.path.join(a.out, apk_name(app(), version))
    shutil.copyfile(apk, dest + ".part")
    os.replace(dest + ".part", dest)
    prune(a, app(), dest)
    host.VIEW.end(True)
    host.say("version: %s" % version)
    host.say("APK: %.1f MB, sha256 %s" % (os.path.getsize(dest) / 1e6, host.sha256_path(dest)))
    host.say()
    host.say("bundle: %s" % dest)
    host.say()
    host.say(
        "install it over USB: '%s android install --apk %s', then '%s android push-files' "
        "(the game files, %s)"
        % (host.cli_name(), dest, host.cli_name(), android_adb.files_dir(G.m["android"]["package"]))
    )
    from . import NOTICE_TEXT

    host.say(NOTICE_TEXT % plib().PRODUCT_NAME)


def prune(a, app_name, current):
    """Keep the newest --keep-bundles APKs (default 2) in the output folder."""
    keep = getattr(a, "keep_bundles", None)
    if keep == "all":
        return
    keep = 2 if keep is None else keep
    found = sorted(
        glob.glob(os.path.join(glob.escape(a.out), apk_pattern(app_name))),
        key=os.path.getmtime,
        reverse=True,
    )
    for p in [x for x in found if x != current][max(0, keep - 1) :]:
        os.remove(p)
