"""bench golden: run each scenario of the game's golden.json (game.toml
golden.json) with frame dumps on, pull the frames it names, and compare
them (the compare engine, xboxrecomp_cli.golden, as a subprocess, as
bench.sh ran scripts/golden.py). Exit 1 on a regression, a missing frame,
a present mismatch, a crash or a test failure; 3 when a run was slow on a
busy host (the compare is printed but proves nothing)."""

import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

from .. import frames as frame_files
from .checks import check_present_mismatch, check_run_end, report_icall, report_mem
from .remote import BenchError, host_path, quote_words
from .sync import rsync


def engine_argv(game, module):
    """`python -m xboxrecomp_cli.<module>` with the game's golden paths."""
    return [sys.executable, "-m", "xboxrecomp_cli." + module] + golden_args(game)


def golden_args(game):
    if not game.golden_json:
        raise BenchError("game.toml sets no golden.json: no golden scenarios for this game")
    from ..golden import enhance_args

    return [
        "--golden-json",
        game.golden_json,
        "--golden-frames",
        game.golden_frames,
        "--game-root",
        game.root,
    ] + enhance_args(game.m["golden"]["enhance_stock"])


SEEDS = "golden-seeds"
# The bench host's runs are D3D11 ones (the scenario env pins it), so its
# dump plan and pulls leave out the frames a scenario skips there.
BENCH_BACKEND = "d3d11"


def ship_seeds(b, rows):
    """Each hdd seed the selected scenarios name (RECOMP_HDD_DIR=@seed:PATH,
    PATH under the game root) rsynced to the host's base, under
    golden-seeds/PATH, and the rows' env rewritten to that host path:
    run_game.sh copies it into the run's log dir, so each run boots on the
    same disk and save and none writes to the seed or to the host's own
    saves. A pad script file (RECOMP_DEBUG's pad_script=@PATH or
    RECOMP_PAD_SCRIPT=@PATH, PATH under the game root) goes the same way, to
    golden-seeds/PATH, and the row names it @seed:<host path>, which
    run_game.sh hands Wine as a Z: path. A Windows host (cmd.exe, no rsync
    or bash) gets both by scp instead (WindowsHost.send_seed), and its
    run_game.ps1 makes the run's copy.
    The sends go under the host's bench lock, the one every run takes: two
    controllers shipping to one golden-seeds/ never interleave their
    deletes and copies, and no locked run copies a seed while it is being
    replaced. Returns the rows."""
    from ..golden import HDD_SEED, SeedError, pad_file, pad_seed, seed_dir

    c = b.cfg
    out, sends = [], {}
    for row in rows:
        f = (row.split("\t", 3) + ["", "", "", ""])[:4]
        words = f[3].split()
        for i, w in enumerate(words):
            k, _, v = w.partition("=")
            pad = pad_seed({k: v}) if k in ("RECOMP_PAD_SCRIPT", "RECOMP_DEBUG") else None
            if pad is not None:
                try:
                    src = pad_file(pad, c.game.root, c.game.game_files)
                except SeedError as e:
                    raise BenchError(
                        "golden: %s (golden.json's notes say where from)" % e
                    ) from None
                dst = "%s/%s/%s" % (c.base, SEEDS, pad.rstrip("/"))
                sends.setdefault(dst, ("pad script", pad, src))
                if k == "RECOMP_PAD_SCRIPT":
                    words[i] = "RECOMP_PAD_SCRIPT=%s%s" % (HDD_SEED, dst)
                else:
                    words[i] = w.replace(
                        "pad_script=@" + pad, "pad_script=%s%s" % (HDD_SEED, dst), 1
                    )
                continue
            if not w.startswith("RECOMP_HDD_DIR=" + HDD_SEED):
                continue
            seed = w.split("=", 1)[1][len(HDD_SEED) :].rstrip("/")
            try:
                src = seed_dir(seed, c.game.root, c.game.game_files)
            except SeedError as e:
                raise BenchError("golden: %s (golden.json's notes say where from)" % e) from None
            dst = "%s/%s/%s" % (c.base, SEEDS, seed)
            sends.setdefault(dst, ("hdd seed", seed, src))
            words[i] = "RECOMP_HDD_DIR=%s%s" % (HDD_SEED, dst)
        f[3] = " ".join(words)
        out.append("\t".join(f))
    if sends:
        with seed_lock(b):
            for dst, (what, name, src) in sends.items():
                send_seed(b, what, name, src, dst)
    return out


def lock_held(b):
    """BENCH_LOCK_HELD=1: the caller holds the host's lock for this series."""
    return (b.cfg.get("BENCH_LOCK_HELD") or "0") == "1"


def seed_lock(b):
    """The host's bench lock around the seed sends. A Windows host's sends
    are several ssh and scp calls, so a holder script keeps the lock across
    them (WindowsHost.held_lock); a POSIX host's are one rsync each, whose
    server end takes the lock itself (locked_rsync_path)."""
    if b.cfg.windows and not lock_held(b):
        return b.host.held_lock("golden-seeds")
    return contextlib.nullcontext()


# run_game.sh's lock, taken by the rsync server on the host for the length
# of one seed's transfer (an fd the shell opens, then rsync inherits); the
# wait is said on stderr, which rsync passes through, and bounded like a
# run's.
LOCKED_RSYNC = (
    'exec 9>>"$HOME/.recomp-run.lock" && { flock -n 9 || '
    "{ echo 'golden: waiting for the run lock to ship the seeds' >&2; flock -w 3600 9; } || "
    "{ echo 'golden: FAIL the run lock was held for an hour' >&2; exit 75; }; } && "
)


def locked_rsync_path(b, parent):
    """--rsync-path for a seed: the seed's parent made (rsync makes only the
    last directory), and the run lock taken unless the caller holds it."""
    return "--rsync-path=mkdir -p %s && %srsync" % (parent, "" if lock_held(b) else LOCKED_RSYNC)


def send_seed(b, what, name, src, dst):
    c = b.cfg
    b.step("golden: %s %s -> %s:%s" % (what, name, c.host, dst))
    if c.windows:
        rc = b.host.send_seed(src, dst)
    elif what == "pad script":
        rc = rsync(
            "-a",
            "--chmod=Fu+w",
            locked_rsync_path(b, host_path(dst.rsplit("/", 1)[0])),
            src,
            "%s:%s" % (c.host, dst),
        )
    else:
        # --chmod: the fixture is kept read-only here, and -a would carry
        # that to the host, where the next --delete of a changed seed, or a
        # cleanup, then fails on its read-only directories.
        rc = rsync(
            "-aS",
            "--delete",
            "--chmod=Du+w,Fu+w",
            locked_rsync_path(b, host_path(dst.rsplit("/", 1)[0])),
            src + "/",
            "%s:%s/" % (c.host, dst),
        )
    if rc != 0:
        raise BenchError("golden: shipping the %s %s failed" % (what, name))


def check_dump(game):
    """The goldens were recorded on the dumps xbe.sha256 lists: another
    dump's frames mean nothing against them, so golden refuses it before
    any run (an empty list turns the check off). The dump checked is this
    tree's, the one `sync --game-files` copies to the host; a controller
    with no dump of its own (the host's BENCH_GAME_FILES came from
    elsewhere) only warns, as the host's copy is not checked."""
    from .. import host

    known = game.m["xbe"]["sha256"]
    if not known:
        return
    if not os.path.isfile(game.xbe):
        print(
            "golden: warning: no %s here, so the host's dump (BENCH_GAME_FILES) is not "
            "checked against the known dumps (game.toml xbe.sha256)" % game.rel(game.xbe),
            file=sys.stderr,
        )
        return
    sha = host.sha256_path(game.xbe)
    from .. import fingerprint

    if sha not in known and fingerprint.variant_of(sha, game.m):
        raise BenchError(
            "golden: %s is a known variant (game.toml [[xbe.variant]]) not yet patched: "
            "'%s build' or '%s import' writes its patch, then the golden runs"
            % (game.rel(game.xbe), host.cli_name(), host.cli_name())
        )
    if sha not in known:
        raise BenchError(
            "golden: unknown dump %s (sha256 %s); the references were recorded on %s"
            % (game.rel(game.xbe), sha, ", ".join(known))
        )


def check_presets(game):
    """A scenario's input script must be a preset the game compiles in
    (input.presets): one that names another would run with no input and
    fail its frames for the wrong reason. An empty list: no check."""
    presets, key = game.m["input"]["presets"], game.m["input"]["script_env"]
    if not presets or not game.golden_json:
        return
    with open(game.golden_json, encoding="utf-8") as f:
        scenarios = json.load(f).get("scenarios", {})
    bad = [
        "%s (%s)" % (name, sc["env"][key])
        for name, sc in scenarios.items()
        if sc.get("env", {}).get(key, "").startswith("@") and sc["env"][key] not in presets
    ]
    if bad:
        raise BenchError(
            "golden: %s name no preset in game.toml input.presets (%s)"
            % (", ".join(bad), ", ".join(presets))
        )


def golden_py(b, *args, stdout=None, capture=False):
    sys.stdout.flush()
    argv = engine_argv(b.cfg.game, "golden") + list(args)
    if capture:
        r = subprocess.run(argv, stdout=subprocess.PIPE)
        return r.returncode, r.stdout.decode(errors="replace")
    return subprocess.run(argv, stdout=stdout).returncode, ""


STAMP_RE = re.compile(r"^\d{8}-\d{6}$")


def keep_frames(cfg):
    return (cfg.get("BENCH_KEEP_FRAMES") or "0") == "1"


def prune(b, runs, res, words=None):
    """After a check: a scenario whose verdict is pass, whose run ended
    cleanly and presented only the walker's surfaces, drops every frame
    dump (its verdict is in golden.txt and the db). One that
    passed apart from known divergences keeps only the images the check
    read (every frame's plain dump, the verdict images, the window's
    best). Both have the run's frames/ on the host removed. Anything short
    of a pass keeps every frame, here and there: a NEWVIEW's are what
    `golden reference` records the new view from. res: read_used()'s
    {scen: (rc, paths)}; words: {scen: verdict word}."""
    from ..golden import drop_frames, prune_frames

    if keep_frames(b.cfg):
        b.say("golden: frames kept (BENCH_KEEP_FRAMES=1 or --keep-frames)")
        return
    words = words or {}
    stamps = []
    for scen, (stamp, frames, clean) in runs.items():
        rc, paths = res.get(scen, (None, []))
        if rc != 0 or not clean:
            continue
        if words.get(scen) == "pass":
            n, size = drop_frames(frames)
            b.say("golden: %s: dropped %d frame dumps (%.1f MB)" % (scen, n, size / 1e6))
        else:
            n, size, kept = prune_frames(frames, paths)
            b.say(
                "golden: %s: pruned %d flip dumps (%.1f MB), kept %d" % (scen, n, size / 1e6, kept)
            )
        if STAMP_RE.match(stamp):
            stamps.append(stamp)
    if stamps and getattr(b, "host", None):
        rc = b.host.prune(stamps)
        if rc != 0:
            b.say("golden: the host's frames/ were not all removed (exit %d)" % rc)
    elif stamps:
        with b.no_errexit():
            rc = b.r.remote(b.r.ship("prune_frames.sh", "STAMPS=(%s)\n" % quote_words(stamps)))[0]
        if rc != 0:
            b.say("golden: the host's frames/ were not all removed (exit %d)" % rc)


def pull_filters(names):
    """rsync filter arguments that take exactly NAMES (in both spellings)
    from a run's frames/ and nothing else."""
    return ["--include=%s" % n for n in frame_files.spellings(names)] + ["--exclude=*"]


def pull_windows(b, scen, stamp, log, idxs):
    """A Windows run's checked frames and the flips the check reads, by sftp
    (as the rsync pulls below do on a POSIX host)."""
    frames = os.path.join(log, "frames")
    # Both spellings asked for: the run's toolkit decides PNG or BMP.
    checked = ["frame_%s.png" % i for i in idxs]
    b.host.pull_frames(stamp, frame_files.spellings(checked), frames)
    for name in frame_files.missing(frames, checked):
        b.say("golden: %s %s was not dumped" % (scen, os.path.splitext(name)[0]))
    pulls = os.path.join(frames, "pulls.txt")
    with open(pulls, "w", encoding="utf-8") as f:
        rc, _ = golden_py(b, "pulls", scen, os.path.join(log, "game-stdio.log"), stdout=f)
    names = []
    if rc == 0:
        with open(pulls, encoding="utf-8") as f:
            names = [x.strip() for x in f if x.strip()]
    b.host.pull_frames(stamp, frame_files.spellings(names), frames)
    if frame_files.missing(frames, names):
        b.say(
            "golden: %s: some flip dumps were not pulled (the check says INCOMPLETE if it "
            "needed them)" % scen
        )


def parse_args(args):
    """(mode, force, tests, only) from bench golden's arguments; only is
    None (every scenario) or a list of names."""
    mode, force, tests, only = "check", False, False, None
    it = iter(args)
    for a in it:
        if a == "--record":
            mode = "record"
        elif a == "--force":
            force = True
        elif a == "--tests":
            tests = True
        elif a == "--only" or a.startswith("--only="):
            v = a[len("--only=") :] if "=" in a else next(it, "")
            names = [x for x in v.split(",") if x]
            if not names:
                raise BenchError("golden: --only takes SCEN[,SCEN]")
            only = (only or []) + names
        else:
            raise BenchError("golden: unknown option %s" % a)
    return mode, force, tests, only


def select_rows(plan, only):
    """golden plan's rows, only the named scenarios (in plan order) when
    only is given; an unknown name is an error."""
    rows = [r for r in plan.rstrip("\n").split("\n") if r]
    if only is None:
        return rows
    names = [r.split("\t", 1)[0] for r in rows]
    bad = [x for x in only if x not in names]
    if bad:
        raise BenchError(
            "golden: --only: no scenario %s (golden.json has %s)"
            % (", ".join(bad), ", ".join(names))
        )
    return [r for r in rows if r.split("\t", 1)[0] in only]


def verdict_word(end_rc, present_rc, compare_rc, text=""):
    """One word for a scenario, the hardest failure first: FAIL-RUN (crash
    or early end), FAIL-PRESENT, REGRESSION, then for check's exit 2 the
    first of INCOMPLETE, MISSING and NEWVIEW its output (text) shows (a hub
    view nobody has recorded yet is not a flaky run), INCONCLUSIVE (slow on
    a busy host), pass-with-known (check passed apart from frames marked
    known_divergence for this host: never read as a clean pass), pass."""
    if end_rc not in (0, 3):
        return "FAIL-RUN"
    if present_rc:
        return "FAIL-PRESENT"
    if compare_rc == 1:
        return "REGRESSION"
    if compare_rc:
        tags = {line.split(" ", 1)[0] for line in text.splitlines()}
        return next((t for t in ("INCOMPLETE", "MISSING", "NEWVIEW") if t in tags), "INCOMPLETE")
    if end_rc == 3:
        return "INCONCLUSIVE"
    if "golden: PASS-with-known" in text:
        return "pass-with-known"
    return "pass"


SESSIONS = "golden-sessions.tsv"


def session_line(kind, tests, words, rc, only=None, now=None, host="posix"):
    """A line of bench-logs/golden-sessions.tsv: time, kind (golden or
    integrate), tests (pass, skip, nobuild, FAIL, off), only=all or the --only list
    (a one-scenario rerun is not a full pass), scen=stamp:WORD per
    scenario, exit code, host=BENCH_HOST_OS (last, so older readers keep
    their columns; PC and Deck sessions share the one store). What a flake
    count reads."""
    t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
    return (
        "\t".join(
            [t, kind, "tests=" + tests, "only=" + (",".join(only) if only else "all")]
            + ["%s=%s:%s" % (scen, stamp, w) for scen, (stamp, w) in words.items()]
            + ["rc=%d" % rc, "host=" + host]
        )
        + "\n"
    )


def write_text(path, text):
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        print("golden: warning: %s not written (%s)" % (path, e), file=sys.stderr)


def cmd_golden(b, args, bench_env=None, kind="golden"):
    b.need_host()
    mode, force, force_tests, only = parse_args(args)
    from ..benchdb import live

    w = frame_files.logs_warning(b.cfg.game_dir)
    if w:
        b.say("golden: " + w)
    # It runs the exe the host has; a store-traced gen/ here most likely
    # built it, and its flips/s say nothing about the stock game.
    from .. import pipeline
    from . import ship as ship_mod

    with ship_mod.driving(b.cfg):
        why = pipeline.traced_gen()
    if why:
        b.say("golden: warning: gen/ is a store-traced debug lift (%s)" % why)

    started = live.now()
    b.pull_inbox()
    check_dump(b.cfg.game)
    check_presets(b.cfg.game)
    if bench_env is None:
        bench_env = b.cfg["BENCH_ENV"]
    rc, plan = golden_py(b, "plan", capture=True)
    if rc != 0:
        raise BenchError("golden: no plan")
    rows = select_rows(plan, only)
    # Missing reference PNGs (gitignored: they are game frames) are named
    # now, not after the runs: a check without them can only FAIL, so it
    # stops here; --record makes them, so there it only warns.
    if golden_py(b, "refs")[0] != 0 and mode != "record":
        raise BenchError("golden: reference PNGs missing (see above)")
    rows = ship_seeds(b, rows)
    with b.no_errexit():
        trc, tests = b.tests_or_skip(force_tests)
        trc = 1 if trc != 0 else 0
    prc = erc = inc = grc = 0
    dirs = []
    # Per scenario: (stamp, frames dir, whether its run ended cleanly and
    # presented only the walker's surfaces), for the prune after the check;
    # and its run checks' lines and rcs, for its golden.txt.
    runs, notes = {}, {}
    for row in rows:
        scen, secs, minf, env = (row.split("\t", 3) + ["", "", "", ""])[:4]
        b.step("golden: %s (%ss)" % (scen, secs))
        # The scenario's env goes last so it wins over BENCH_ENV: the
        # references are D3D11 ones whatever the caller exported. The flips
        # around each frame (golden.py dumpat) are dumped too, so an anchored
        # frame is checked at the same distance from its event as the reference.
        rc, dumpat = golden_py(b, "dumpat", scen, "--backend", BENCH_BACKEND, capture=True)
        if rc != 0:
            raise BenchError("golden: no dumpat list for %s" % scen)
        dumpat = dumpat.rstrip("\n")
        # --bmp-frames: the runtime writes BMP (an older toolkit always does).
        if (b.cfg.get(frame_files.OPT_OUT) or "0") == "1":
            dumpat += "," + frame_files.DUMP_BMP
        stamp = b.run_game(
            [],
            bench_env=(bench_env + " " if bench_env else "")
            + "%s RECOMP_DEBUG=fb_dump_at=%s" % (env, dumpat),
            timeout=secs,
            frames="1",
        )
        log = os.path.join(b.cfg.game_dir, "bench-logs", stamp)
        if minf == "0":
            minf = ""
        lines = []

        def out(msg, lines=lines):
            b.say(msg)
            lines.append(msg)

        e = check_run_end(log, minf, out=out, crash_tag=b.cfg.game.m["bench"]["crash_tag"])
        if e == 3:
            inc = 1
        elif e != 0:
            erc = 1
        # Said, not kept in lines: they go to golden.txt, whose reader
        # knows only the check words.
        report_mem(log, out=b.say)
        report_icall(log, out=b.say)
        pm = check_present_mismatch(os.path.join(log, "game-stdio.log"), out=out)
        if pm != 0:
            prc = 1
        os.makedirs(os.path.join(log, "frames"), exist_ok=True)
        _, idxs = golden_py(b, "frames", scen, "--backend", BENCH_BACKEND, capture=True)
        c = b.cfg
        if c.windows:
            pull_windows(b, scen, stamp, log, idxs.split())
            dirs.append("%s=%s" % (scen, os.path.join(log, "frames")))
            runs[scen] = (stamp, os.path.join(log, "frames"), e == 0 and pm == 0)
            notes[scen] = (log, lines, e, pm)
            continue
        fdir = os.path.join(log, "frames")
        checked = ["frame_%s.png" % i for i in idxs.split()]
        if checked:
            rsync(
                "-az",
                *pull_filters(checked),
                "%s:%s/bench-logs/%s/frames/" % (c.host, c.remote_game, stamp),
                fdir + "/",
            )
        for name in frame_files.missing(fdir, checked):
            b.say("golden: %s %s was not dumped" % (scen, os.path.splitext(name)[0]))
        # Only the flips the check reads (each target +-2, from the run's
        # anchors), not all of dumpat's window (150-230 MB a scenario).
        pulls = os.path.join(log, "frames", "pulls.txt")
        with open(pulls, "w", encoding="utf-8") as f:
            rc, _ = golden_py(
                b,
                "pulls",
                scen,
                os.path.join(log, "game-stdio.log"),
                "--backend",
                BENCH_BACKEND,
                stdout=f,
            )
        names = []
        if rc == 0:
            with open(pulls, encoding="utf-8") as f:
                names = [x.strip() for x in f if x.strip()]
        # Filters, not --files-from: each name in both spellings, and the
        # one the run did not write is no error. What is missing after it
        # is what was not dumped (or not pulled).
        if names:
            rsync(
                "-az",
                *pull_filters(names),
                "%s:%s/bench-logs/%s/frames/" % (c.host, c.remote_game, stamp),
                fdir + "/",
            )
        if frame_files.missing(fdir, names):
            b.say(
                "golden: %s: some flip dumps were not pulled (the check says INCOMPLETE if it "
                "needed them)" % scen
            )
        dirs.append("%s=%s" % (scen, os.path.join(log, "frames")))
        runs[scen] = (stamp, os.path.join(log, "frames"), e == 0 and pm == 0)
        notes[scen] = (log, lines, e, pm)
    b.step("golden: %s" % mode)
    if mode == "record" and not force and (prc or erc or inc or trc):
        b.say(
            "golden: not recording: a toolkit test failed, or a run crashed, ended early, ran "
            "slow or presented surfaces the walker did not draw (--force to record anyway)"
        )
        return 1
    if mode == "record":
        if golden_py(b, mode, *dirs)[0] != 0:
            grc = 1
    else:
        grc = check_each(b, runs, notes, prune_after=not trc)
        part = " (--only: not a full pass)" if only else ""
        b.say(
            "golden: verdicts: %s%s"
            % (", ".join("%s %s" % (scen, notes[scen][4]) for scen in runs), part)
        )
    # The frames the check (or record) kept, as PNG: after it read them
    # and prune dropped what a pass does not need, so only kept ones pay.
    if frame_files.after_run(
        [fr for _stamp, fr, _clean in runs.values()],
        say=b.say,
        bmp=(b.cfg.get(frame_files.OPT_OUT) or "0") == "1",
        env={},
    ):
        b.say("golden: warning: a frame failed its PNG check and stays BMP (see frames: above)")
    if erc:
        b.say("golden: FAIL: a run crashed or ended early (see end: above)")
    if prc:
        b.say("golden: FAIL: a run presented surfaces the walker did not draw (see present: above)")
    if trc:
        b.say("golden: FAIL: a toolkit test failed (see tests: above)")
    if mode == "record" and force and (prc or erc or inc or trc):
        b.say("golden: WARNING: recorded with --force from a bad run; re-record after a clean one")
    # A hard failure wins; then a slow run on a busy host; then the compare.
    if prc or erc or trc:
        rc = 1
    elif inc:
        b.say(
            "golden: INCONCLUSIVE: a run was slow on a busy host (see end: above); run again "
            "on a quiet host"
        )
        rc = 3
    else:
        rc = grc
    if mode == "check":
        words = {scen: (runs[scen][0], notes[scen][4]) for scen in runs}
        sessions = os.path.join(b.cfg.game_dir, "bench-logs", SESSIONS)
        try:
            with open(sessions, "a", encoding="utf-8") as f:
                host = "windows" if b.cfg.windows else "posix"
                f.write(session_line(kind, tests, words, rc, only, host=host))
        except OSError as e:
            print("golden: warning: %s not written (%s)" % (sessions, e), file=sys.stderr)
        record_session(b, kind, started, tests, only, rc, runs, notes)
    return rc


def record_session(b, kind, started, tests, only, rc, runs, notes):
    """The session in the db beside its TSV line (benchdb, D7): each run
    re-recorded with its scenario, then one session row with the verdicts.
    Warn-only, as the TSV write is."""
    from ..benchdb import live

    logs = os.path.join(b.cfg.game_dir, "bench-logs")
    verdicts = {}
    host = None
    for scen, (stamp, _frames, _clean) in runs.items():
        b.record_run(stamp, scenario=scen, kind="golden")
        verdicts[scen] = (os.path.join(logs, stamp), notes[scen][4])
    try:
        from ..benchdb import config as db_config

        host = live.host_of(db_config.load(cwd=logs), b.cfg.host)
    except Exception as e:  # noqa: BLE001
        live.warn("the host of %s" % b.cfg.host, e)
    live.session(
        logs,
        b.cfg.game.slug,
        kind,
        host=host,
        backend=BENCH_BACKEND,
        started=started,
        tests=tests,
        # --only's scenario list, joined as golden_run's session joins its
        # own: the db column takes text, and a list failed the whole row.
        only=",".join(only) if only else None,
        rc=rc,
        verdicts=verdicts,
    )


def check_each(b, runs, notes, prune_after):
    """golden check per scenario (the same compare as one call over all of
    them), its output printed and written with the run's own checks to the
    run's golden.txt, ending in its verdict line. Returns 1 on any FAIL,
    else 2 on any INCOMPLETE, else 0; notes[scen] gains the verdict word."""
    from ..golden import read_used

    res, rcs = {}, []
    for scen, (_stamp, frames, _clean) in runs.items():
        fd, used = tempfile.mkstemp(prefix="golden-used-")
        os.close(fd)
        try:
            # A Windows host's frames marked known_divergence there read
            # KNOWN, never a pass; the Deck's check is unchanged.
            host_os = ["--host-os", "windows"] if b.cfg.windows else []
            rc, text = golden_py(
                b, "check", *host_os, "--used", used, "%s=%s" % (scen, frames), capture=True
            )
            try:
                res.update(read_used(used))
            except OSError:
                pass
        finally:
            os.remove(used)
        sys.stdout.write(text)
        sys.stdout.flush()
        log, lines, e, pm = notes[scen]
        word = verdict_word(e, pm, rc, text)
        notes[scen] = (log, lines, e, pm, word)
        write_text(
            os.path.join(log, "golden.txt"),
            "".join(x + "\n" for x in lines) + text + "verdict: %s %s\n" % (scen, word),
        )
        rcs.append(rc)
    if prune_after:
        prune(b, runs, res, {k: v[4] for k, v in notes.items() if len(v) > 4})
    return 1 if 1 in rcs else 2 if any(rcs) else 0
