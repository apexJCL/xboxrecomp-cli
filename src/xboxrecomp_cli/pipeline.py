"""The pipeline stages and the generation key.

Every intermediate lives in the game, not in the toolkit clone, whose tools
otherwise default to paths under xboxrecomp/tools/*/output (two games could
not share one toolkit). The stages and their order follow the toolkit's
docs/GETTING_STARTED.md, Steps 2-7, and the upstream README's Quick Start.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys

from . import adx, doctor, hooks, host, names, resources, symbols, toolkit
from . import middleware as third_party
from .host import CliError


def g():
    return host.g()


def split_size():
    """Functions per generated file: SPLIT in the environment, else the
    manifest's pipeline.split."""
    return os.environ.get("SPLIT", str(g().m["pipeline"]["split"]))


def tool_cmd(name, *args):
    """One toolkit tool run, as data: ("tool", module, args). The stage
    functions below return lists of these so the generation key can hash
    exactly what a stage would run (gen_key) and run_cmds can run it."""
    return ("tool", name, [str(x) for x in args])


def py_cmd(script, *args):
    """A script run with the tools' Python: ("py", script, args)."""
    return ("py", script, [str(x) for x in args])


def run_cmds(cmds):
    tk = toolkit.toolkit_dir()
    if not os.path.isdir(os.path.join(tk, "tools")):
        raise CliError("no toolkit at %s: run '%s setup' or set XBOXRECOMP_DIR" % (tk, host.prog()))
    for kind, what, args in cmds:
        if kind == "tool":
            host.run([toolkit.tool_python(), "-m", "tools." + what] + args, cwd=tk)
            # The largest single tool process (disasm) is warned about
            # before the next generate when it no longer fits.
            resources.record("tool:" + what, host.LAST_PEAK)
        else:
            host.run([toolkit.tool_python(), what] + args)


def icall_db():
    """The toolkit's icall_feedback database (gitignored there), or ICALL_DB;
    '' when the game turns icall seeds off."""
    if not g().m["pipeline"]["icall_seeds"]:
        return ""
    return os.environ.get("ICALL_DB") or os.path.join(
        toolkit.toolkit_dir(), "tools", "recomp", "output", "icall_targets.json"
    )


def has_icall_db():
    db = icall_db()
    return bool(db) and os.path.isfile(db)


def parse_cmds(extra=()):
    return [tool_cmd("xbe_parser", g().xbe, "--json", g().analysis_json, *extra)]


def disasm_cmds(extra=()):
    """Indirect-call targets measured at runtime: the game's seed lists, plus
    the toolkit's icall_feedback database once one exists. The database is
    never seeded directly: it holds targets that are not function starts,
    and seeding those split real functions (toolkit
    docs/technical/indirect-calls.md). The filtered seed file is
    regenerated from it on every disasm, decoding each target against the
    XBE."""
    G, d = g(), g().m["pipeline"]["disasm"]
    cmds = []
    seeds = []
    # A seed file with rows by name is read from its resolved copy
    # (names.write_seeds); one by address is passed as it is.
    for s in G.seeds:
        seeds += ["--seed-functions", names.seed_path(G, s)]
    if has_icall_db():
        cmds.append(
            tool_cmd(
                "recomp.icall_feedback",
                "--db",
                icall_db(),
                "seeds",
                "--out",
                G.icall_seeds,
                "--xbe",
                G.xbe,
            )
        )
        seeds += ["--seed-functions", G.icall_seeds]
    # Every executable section by default, so the XDK library sections are
    # swept. A title whose XBE flags data sections executable sets
    # --text-only, to keep them from yielding phantom functions, and names
    # its code outside .text in extra_sections.
    opts = (["--text-only"] if d["text_only"] else []) + (
        ["--extra-sections", ",".join(d["extra_sections"])] if d["extra_sections"] else []
    )
    cmds.append(
        tool_cmd(
            "disasm",
            G.xbe,
            "--analysis-json",
            G.analysis_json,
            "-o",
            os.path.join(G.out, "disasm"),
            *opts,
            *(seeds + ["-v"] + list(extra)),
        )
    )
    return cmds


def funcid_cmds(extra=()):
    d = os.path.join(g().out, "disasm")
    return [
        tool_cmd(
            "func_id",
            g().xbe,
            "--functions",
            os.path.join(d, "functions.json"),
            "--strings",
            os.path.join(d, "strings.json"),
            "--xrefs",
            os.path.join(d, "xrefs.json"),
            "-o",
            os.path.join(g().out, "func_id"),
            "-v",
            *extra,
        )
    ]


def abi_cmds(extra=()):
    out = g().out
    return [
        tool_cmd(
            "abi_analysis",
            g().xbe,
            "--disasm-dir",
            os.path.join(out, "disasm"),
            "--func-id-dir",
            os.path.join(out, "func_id"),
            "--output-dir",
            os.path.join(out, "abi"),
            "-v",
            *extra,
        )
    ]


def names_cmds(extra=()):
    """Ghidra's names into functions.json, then the game's names_hooks;
    [] without a Ghidra export (the symbol map, symbols_cmds, applies
    either way)."""
    G = g()
    if not os.path.isfile(G.ghidra_export):
        return []
    funcs = os.path.join(G.out, "disasm", "functions.json")
    # merge_names only reserves ISO C names; a game's names_hooks reserve
    # what else it needs (a recovered "read" or "write" would replace libc's
    # for the whole executable off Windows).
    return [
        py_cmd(
            os.path.join(toolkit.toolkit_dir(), "tools", "ghidra_naming", "merge_names.py"),
            "--export-dir",
            os.path.dirname(G.ghidra_export),
            "--out",
            os.path.join(G.out, "ghidra", "ghidra_names.json"),
            "--functions-json",
            funcs,
            "--apply",
            *extra,
        )
    ] + [py_cmd(hook, funcs) for hook in G.names_hooks]


def symbols_cmds():
    """The symbol map's step, as data for the generation key only (the CLI
    runs it in process: apply_symbols, then symbols.annotate_gen after
    recomp). [] for a game without a map, so its key does not move."""
    G = g()
    if not G.symbols and not G.imported_files and not G.middleware:
        return []
    files = [f for f in (G.symbols, *G.imported_files) if f]
    rule = third_party.Rule(G.middleware)
    # The middleware prefixes rename functions too; a game without them
    # keeps the key it had.
    extra = ["middleware=" + rule.key()] if rule else []
    return [("cli", "symbols", [*files, str(symbols.ANNOTATION_VERSION), *extra])]


def symbol_entries(imported=True):
    """The map's checked entries, or None for a game without one. With
    imported, the names tools wrote ([pipeline] xdk_symbols, then
    imported_symbols, then derived_symbols) follow the hand names, each minus every address or
    name those above it hold."""
    G = g()
    if not G.symbols and not (imported and G.imported_files):
        return None
    entries = []
    if G.symbols:
        if not os.path.isfile(G.symbols):
            raise CliError("[pipeline] symbols names %s, which is not there" % G.rel(G.symbols))
        entries = symbols.load(G.symbols)
    if G.names and os.path.isfile(G.names) and not _same_file(G.names, G.symbols or ""):
        entries = entries + symbols.from_names(names.load(G.names), entries)
        # Port names skip load's checks: run them over the merged entries,
        # so a names.toml name that cannot be a gen identifier stops here.
        symbols.check(
            entries,
            "symbol map %s with %s" % (G.rel(G.symbols) if G.symbols else "-", G.rel(G.names)),
            lambda i, e: (
                G.rel(G.names)
                if e.get(symbols.FROM_NAMES)
                else "%s [[symbol]] #%d" % (G.rel(G.symbols), i + 1)
            ),
        )
    if imported:
        entries = entries + imported_entries(entries)
    return entries


def imported_entries(entries):
    """The imported files' rows the hand names leave (symbols.below), each
    file under the hand names and the files before it."""
    G = g()
    out = []
    for path in G.imported_files:
        if not os.path.isfile(path):
            key, tool = {
                G.xdk_symbols: ("xdk_symbols", "xdklib"),
                G.derived_symbols: ("derived_symbols", "derive"),
            }.get(path, ("imported_symbols", "xbsdb"))
            raise CliError(
                "[pipeline] %s names %s, which is not there (%s %s writes it)"
                % (key, G.rel(path), host.prog(), tool)
            )
        kept, _dropped = symbols.below(symbols.load_imported(path), entries + out)
        out += kept
    return out


def _same_file(a, b):
    return os.path.realpath(a) == os.path.realpath(b)


def apply_symbols():
    """The map's function names into functions.json (docs/symbols.md)."""
    entries = symbol_entries()
    G = g()
    fj = os.path.join(G.out, "disasm", "functions.json")
    if entries is None and not G.middleware:
        # Nothing names functions now, but an earlier run may have: a
        # dropped [[pipeline.middleware]] would otherwise leave its
        # placeholders in functions.json. Untouched when nothing is marked.
        if symbols.marked(fj):
            symbols.apply_names(fj, [])
        return
    rule = third_party.Rule(G.middleware)
    renamed, kept, absent, placeholders = symbols.apply_names(fj, entries or [], rule)
    maps = ", ".join(G.rel(f) for f in (G.symbols, *G.imported_files) if f) or "no names file"
    host.say(
        "%d function name(s) from %s; %d keep the name they have; %d not a function start"
        % (len(renamed), maps, len(kept), len(absent))
    )
    if rule:
        host.say(
            "%d middleware function(s) still unnamed called <prefix>_XXXXXXXX (%s)"
            % (len(placeholders), ", ".join(sorted(p + "_" for p in rule.prefixes())))
        )
    # A disasm or Ghidra name wins over the map's (docs/symbols.md); say
    # which, so a map name that never reaches gen is not a surprise.
    for what, vas in (("keeps its name", kept), ("is no function start", absent)):
        if vas:
            host.say("  %s: %s" % (what, " ".join("0x%08X" % va for va in vas)))


_flag_probe = {}


def _recomp_has(flag, missing_note):
    """Whether the toolkit's recomp takes flag (toolkit.recomp_has_flag).
    Cached per process; prints missing_note once when it is missing and
    the note is not empty."""
    tk = toolkit.toolkit_dir()
    if not os.path.isdir(os.path.join(tk, "tools", "recomp")):
        # No toolkit yet (before setup): nothing to say, and nothing to
        # cache, so the answer comes from the checkout once it exists.
        return False
    if (tk, flag) not in _flag_probe:
        hit = toolkit.recomp_has_flag(tk, flag)
        _flag_probe[(tk, flag)] = hit
        if not hit and missing_note:
            print("recomp: " + missing_note, file=sys.stderr)
    return _flag_probe[(tk, flag)]


def toolkit_has_seeds():
    """--seeds came with toolkit b0eb653."""
    return _recomp_has(
        "--seeds",
        "the toolkit has no --seeds (before b0eb653); the observed-seed report stays empty"
        if g().seeds
        else "",
    )


def toolkit_has_names():
    """--names (the port's names in the manual file) came with port names."""
    return _recomp_has("--names", "")


def toolkit_has_spin_waits():
    """--spin-waits is the fork's (upstream xboxrecomp has none): there the
    loops stay as the XBE has them, and gen/ is what the toolkit's own
    commands give."""
    return _recomp_has(
        "--spin-waits",
        "the toolkit has no --spin-waits (upstream xboxrecomp); %s is not applied, the "
        "busy-wait loops stay as on the Xbox" % g().rel(g().spin_waits)
        if g().spin_waits
        else "",
    )


def toolkit_has_back_edge_yield():
    """--back-edge-yield came with upstream v0.16.0 (default off). Before it
    the fork's recomp yielded at every loop back edge with no flag, and
    upstream's had no yield at all, so a toolkit without the flag needs no
    note: the commands are what that toolkit always ran."""
    return _recomp_has("--back-edge-yield", "")


def trace_stores_args(value):
    """recomp's --trace-stores for `recomp --trace-stores [RANGES]`: the
    ranges given, else [pipeline] trace_stores. A debug lift: every store
    that can leave the stack gets a range check, and the run writes the
    hits to a file (the toolkit's tools/recomp/store_trace.py reads it).
    Always the = form, so recomp never takes the XBE path for the ranges."""
    if not _recomp_has("--trace-stores", ""):
        raise CliError(
            "--trace-stores needs a toolkit whose recomp takes it; this one "
            "does not: update it, or set XBOXRECOMP_DIR"
        )
    ranges = value if isinstance(value, str) else g().trace_stores
    return ["--trace-stores=" + ranges]


def recomp_cmds(extra=()):
    G = g()
    out = G.out
    # --exclude-manual: functions the game defines by hand are declared in
    # gen/, not emitted. --game-name is fixed by the manifest, not the
    # checkout folder's name: recomp writes it into every gen/ file, so a
    # clone in another folder would generate different bytes from the same
    # inputs. --spin-waits: the busy-wait loops recomp lowers, when the
    # toolkit's recomp has the flag. --back-edge-yield: every loop back edge
    # checks the guest scheduler's preempt flag, so a guest thread that
    # spins on another's store hands the one guest CPU on. It is how the
    # fork's toolkit lifted before the flag existed, so gen/ stays the same.
    args = ["--all", "--split", split_size(), "--gen-dir", G.gen]
    # With [mods] hook slots recomp scans the manual file plus the slots'
    # wrap declarations (hooks.write_scan), so it emits each hooked body as
    # sub_X_gen; without any the argv is what it always was.
    if hooks.entries(G.m):
        args += ["--exclude-manual", hooks.scan_path(G)]
    elif G.recomp_manual:
        args += ["--exclude-manual", G.recomp_manual]
    args += [
        "--game-name",
        G.m["pipeline"]["game_name"],
        "--disasm-dir",
        os.path.join(out, "disasm"),
        "--func-id-dir",
        os.path.join(out, "func_id"),
        "--abi-dir",
        os.path.join(out, "abi"),
    ]
    if G.spin_waits and toolkit_has_spin_waits():
        args += ["--spin-waits", G.spin_waits]
    if toolkit_has_back_edge_yield():
        args.append("--back-edge-yield")
    # --seeds: the flag-fallback report lists the sites inside seeds marked
    # "observed" (seen at runtime); without it that list is empty. Only the
    # game's own seed files: icall_seeds.json carries no "observed" field.
    if G.seeds and toolkit_has_seeds():
        for s in G.seeds:
            args += ["--seeds", names.seed_path(G, s)]
    # --names: the port's names for this dump's release, which the manual
    # file's XBR_FN/XBR_GEN/XBR_VA forms resolve through (docs/names.md).
    # Only with [pipeline] names, so another game's argv is unchanged.
    if G.names:
        args += ["--names", names.names_json(G)]
    args += ["-o", os.path.join(out, "recomp")]
    return [tool_cmd("recomp", G.xbe, *args, *extra)]


def dump_hint():
    return "(%s)" % doctor.dump_fix()


def require_dump():
    """The first thing a new game's pipeline needs, said plainly: there is
    no stage that makes a dump."""
    G = g()
    if not os.path.isfile(G.xbe):
        raise CliError("no %s: %s" % (G.rel(G.xbe), doctor.dump_fix()))
    # A [[xbe.variant]] becomes its listed dump before any stage reads it.
    from . import fingerprint

    fingerprint.ensure()


def stage_parse(extra=()):
    host.step("parse")
    begin_stage("parse", extra)
    require_dump()
    # xbe_parser makes no directory; pipeline.analysis_json may name one
    # under pipeline.out that does not exist yet.
    os.makedirs(os.path.dirname(g().analysis_json), exist_ok=True)
    run_cmds(parse_cmds(extra))
    middleware()


def middleware():
    """CRI ADX in the XBE: recorded in <out>/middleware.json, and the notice
    for a game whose defaults have neither the guest lock nor the scheduler
    row (one with either has made its own choice). Not a
    tool run, so not in the generation key; a failure here is a line, never
    the end of analyze."""
    G = g()
    try:
        f = adx.scan_file(G.xbe)
    except (OSError, ValueError) as e:
        host.say("CRI ADX: not looked for (%s)" % e)
        return
    _write_json(os.path.join(G.out, adx.OUTPUT), adx.record(f))
    if not adx.found(f):
        return
    header = G.m["game"]["env_header"]
    have = set()
    if header:
        try:
            with open(G.path(header), encoding="utf-8") as fh:
                have = adx.defaults_rows(fh.read())
        except OSError:
            pass
    lines = adx.notice(f, header) if G.m["pipeline"]["adx_notice"] and not have else adx.finding(f)
    for line in lines:
        host.say(line)


def stage_disasm(extra=()):
    host.step("disasm")
    begin_stage("disasm", extra)
    host.require(g().analysis_json, "parse")
    if has_icall_db():
        os.makedirs(g().out, exist_ok=True)
    sel = names.select(g())
    if sel is not None:
        names.prepare(g(), sel)
    run_cmds(disasm_cmds(extra))


def stage_funcid(extra=()):
    host.step("funcid")
    begin_stage("funcid", extra)
    host.require(os.path.join(g().out, "disasm", "functions.json"), "disasm")
    run_cmds(funcid_cmds(extra))


def stage_abi(extra=()):
    host.step("abi")
    begin_stage("abi", extra)
    host.require(os.path.join(g().out, "func_id"), "funcid")
    run_cmds(abi_cmds(extra))


def ghidra_home():
    if os.environ.get("GHIDRA_HOME"):
        return os.environ["GHIDRA_HOME"]
    brew = host.brew() if host.host_os() == "macos" else None
    if brew:
        r = subprocess.run(
            [brew, "--prefix", "ghidra"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        if r.returncode == 0:
            return os.path.join(r.stdout.decode().strip(), "libexec")
    return ""


def stage_ghidra(extra=()):
    """Optional: better function names. Ghidra 12 ships no Jython, so the
    toolkit's export script runs under PyGhidra, from a Python 3.13 venv at
    .venv-ghidra (JPype has no 3.14 wheels yet)."""
    G = g()
    if not G.m["pipeline"]["ghidra"]:
        raise CliError("game.toml turns the ghidra stage off (pipeline.ghidra = false)")
    host.step("ghidra")
    # Its extras are not recorded: the export they shape is hashed into the
    # key as an input, so recording them too would keep the key stale forever.
    begin_stage("ghidra")
    host.require(G.xbe, dump_hint())
    from . import fingerprint

    fingerprint.ensure()
    home = ghidra_home()
    headless = os.path.join(home, "support", "analyzeHeadless")
    if not home or not os.path.exists(headless):
        raise CliError("no Ghidra at %r: set GHIDRA_HOME (the ghidra stage is optional)" % home)
    gpy = host.venv_python(G.venv_ghidra)
    if not os.path.isfile(gpy):
        raise CliError("no %s: see README (PyGhidra venv)" % gpy)
    gd = os.path.join(G.out, "ghidra")
    src = os.path.join(toolkit.toolkit_dir(), "tools", "ghidra_naming")
    for d in ("work", "project", "export", "scripts"):
        os.makedirs(os.path.join(gd, d), exist_ok=True)
    # Same scripts as upstream; only the runtime tag changes.
    shutil.copy2(
        os.path.join(src, "ghidra_scripts", "SetAnalysisOptions.java"), os.path.join(gd, "scripts")
    )
    with open(os.path.join(src, "ghidra_scripts", "ExportXbeNames.py"), encoding="utf-8") as f:
        text = f.read()
    text = "\n".join(
        "# @runtime PyGhidra" if line == "# @runtime Jython" else line for line in text.split("\n")
    )
    with open(
        os.path.join(gd, "scripts", "ExportXbeNames.py"), "w", encoding="utf-8", newline="\n"
    ) as f:
        f.write(text)
    host.run(
        [
            toolkit.tool_python(),
            os.path.join(src, "extract_for_ghidra.py"),
            G.xbe,
            "--out-dir",
            os.path.join(gd, "work"),
        ]
    )
    # Flags mirror tools/ghidra_naming/run_ghidra.sh, which only drives the
    # Windows .bat. No -analysisTimeoutPerFile: 0 there means zero seconds.
    host.run(
        [
            gpy,
            os.path.join(home, "Ghidra", "Features", "PyGhidra", "support", "pyghidra_launcher.py"),
            home,
            "-H",
            os.path.join(gd, "project"),
            G.m["pipeline"]["game_name"],
            "-import",
            os.path.join(gd, "work", "xbe_flat.bin"),
            "-overwrite",
            "-loader",
            "BinaryLoader",
            "-loader-baseAddr",
            "0x10000",
            "-processor",
            "x86:LE:32:default",
            "-cspec",
            "windows",
            "-scriptPath",
            os.path.join(gd, "scripts"),
            "-preScript",
            "SetAnalysisOptions.java",
            "-postScript",
            "ExportXbeNames.py",
            os.path.join(gd, "export"),
            "nodecompile",
        ]
        + list(extra)
    )
    stage_names()


def stage_names(extra=()):
    host.step("names")
    begin_stage("names", extra)
    if not has_map():
        host.require(g().ghidra_export, "ghidra")
    elif [x for x in extra if x != "--"] and not os.path.isfile(g().ghidra_export):
        raise CliError("names passes extra arguments to merge_names, which needs a Ghidra export")
    host.require(os.path.join(g().out, "disasm", "functions.json"), "disasm")
    run_cmds(names_cmds(extra))
    apply_symbols()


def has_map():
    """A symbol map or an imported one: names runs without Ghidra."""
    return bool(g().symbols or g().imported_files)


def maybe_names():
    if os.path.isfile(g().ghidra_export) or has_map():
        stage_names()


def stage_hooks(extra=()):
    """[mods] hook_functions -> config/hook_functions.json (or, with name:
    entries, the analysis dir's: hooks.json_path): each entry's VA, ret_pop
    and x87 return, checked against the disassembly and the manual file.
    Runs in analyze only when the list is not empty."""
    host.step("hooks")
    if [x for x in extra if x != "--"]:
        raise CliError("hooks runs no tool, so it takes no extra arguments")
    begin_stage("hooks")
    G = g()
    host.require(os.path.join(G.out, "disasm", "functions.json"), "disasm")
    slots, unplaced, deduped = _resolve_hooks(G)
    if not hooks.entries(G.m):
        # Every package that brought a slot was left out, and the game has
        # none: no slot file, and none written into its tracked config/.
        merged = os.path.join(G.out, "hooks", "hook_functions.json")
        if os.path.exists(merged):
            os.remove(merged)
        host.say("0 hook slots")
        return
    path = hooks.json_path(G)
    rel = hooks.release_id(G) if hooks.uses_names(G.m) else None
    hooks.write_json(path, slots, G.m, unplaced, rel, deduped)
    host.say("%d hook slot(s) -> %s" % (len(slots), G.rel(path)))
    # With mod packages that add hooks, the list is the merged one beside
    # the analysis (D4.3): the game's own file is neither read nor warned of.
    merged = getattr(G, "mods", None) is not None and G.mods.adds_hooks
    if merged:
        return
    if hooks.uses_names(G.m):
        if os.path.exists(G.hook_functions):
            host.say(
                "warning: %s is not read with name: entries (they resolve per release "
                "into %s); delete it" % (G.rel(G.hook_functions), G.rel(path))
            )
    # Like the seeds, the file is the game's: a fresh clone recomps from
    # it, so it belongs in the repo.
    elif hooks.untracked(G.root, G.hook_functions):
        host.say(
            "warning: %s is not tracked by git; commit it with game.toml" % G.rel(G.hook_functions)
        )


def _resolve_hooks(G):
    """hooks.resolve over the build set: a third-party mod package whose
    entries cannot be slots is left out, and the rest resolved again, so
    gen/ never holds half a package (mods/effective.py, the second pass).
    Returns (slots, unplaced, deduped)."""
    from .mods import effective

    while True:
        unplaced, deduped = [], []
        try:
            slots = hooks.resolve(G, unplaced=unplaced, deduped=deduped)
        except hooks.PackagesRefused as e:
            ran = group_inputs()["analysis"]
            effective.refuse_after_resolve(G, e.refused)
            if group_inputs()["analysis"] != ran:
                # The analysis ran with the refused packages' seeds (or
                # names they seed by): run it again without them, so the
                # key says what gen/ is made from and a later build
                # without those packages finds nothing of them there.
                host.say("mods: analysis again without %s" % ", ".join(sorted(e.refused)))
                # With the extras a developer recorded for each stage, so the
                # rerun lifts what the first run did.
                extras = _load_json(G.stage_extras, {})
                for name, fn in analyze_stages():
                    if name == "hooks":
                        continue
                    if name == "names":
                        if extras.get("names"):
                            stage_names(extras["names"])
                        else:
                            fn()
                    else:
                        fn(extras.get(name, ()))
            continue
        bs = getattr(G, "mods", None)
        if bs is not None:
            effective.forget_refusals(G, [p.id for p in bs.third])
        return slots, unplaced, deduped


def write_hook_slots():
    """Before recomp: the scan file its --exclude-manual reads. Returns the
    slots for after_recomp_hooks. Without slots, a stale slot file goes."""
    G = g()
    if not hooks.entries(G.m):
        stale = os.path.join(G.gen, hooks.SLOTS_C)
        if os.path.exists(stale):
            os.remove(stale)
        return []
    slots = hooks.load_json(G)
    header = os.path.join(toolkit.toolkit_dir(), *hooks.RUNTIME_HEADER_PATH)
    if not os.path.isfile(header):
        raise CliError(
            "game.toml lists [mods] hook_functions, but the toolkit at %s has no %s "
            "(the hook slot runtime): move the toolkit pin to one that has it, or "
            "empty the list" % (toolkit.toolkit_dir(), "/".join(hooks.RUNTIME_HEADER_PATH))
        )
    hooks.write_scan(G, slots)
    return slots


def _dump_hint():
    """After a failed recomp: what the fingerprint says of this game's
    dump, when it is not the one the port was made from (the toolkit's
    error says only that it may be), and the command that shows it."""
    from . import fingerprint

    try:
        v = fingerprint.current()
    except (CliError, OSError):
        return ""
    n = fingerprint.note(v) if v is not None else ""
    if not n:
        return ""
    return "\nYour game's main file: %s.\n'%s fingerprint %s' says more." % (
        n,
        host.cli_name(),
        g().rel(g().xbe),
    )


def stage_recomp(extra=()):
    """gen/ is half-written while this runs; bench sync and the build
    refuse while the marker exists. It is removed only on success, so a
    failed run stays locked. The generation key is written last."""
    host.step("recomp")
    begin_stage("recomp", extra)
    # recomp only warns when this is missing, then guesses cdecl for everything.
    host.require(os.path.join(g().out, "abi", "abi_functions.json"), "abi")
    marker = g().regen_marker
    os.makedirs(os.path.dirname(marker), exist_ok=True)
    open(marker, "a", encoding="utf-8").close()
    # The names again, from the map as it is now: an edit followed by recomp
    # alone must not pair new comments with the old identifiers.
    apply_symbols()
    sel = names.select(g())
    if sel is not None:
        if not toolkit_has_names():
            raise CliError(
                "[pipeline] names needs a toolkit whose recomp takes --names; "
                "this one does not: update it, or set XBOXRECOMP_DIR"
            )
        names.write_recomp_inputs(g(), sel)
    slots = write_hook_slots()
    entries = symbol_entries()
    before = symbols.snapshot(g().gen) if entries is not None else {}
    digests = gen_digests(g().gen)
    # -v makes the translator print "[i/n] Translating" every 500 functions,
    # the progress view's only signal in a 10-20 minute step. It changes no
    # output, so it is left out of the argv the generation key hashes.
    try:
        run_cmds(recomp_cmds(("-v",) + tuple(extra)))
    except CliError as e:
        raise CliError("%s%s" % (e, _dump_hint())) from e
    if slots:
        # Only when its bytes change: a new mtime would recompile it and
        # relink on every regenerate, slots unchanged.
        src = g().rel(hooks.json_path(g())).replace(os.sep, "/")
        write_if_changed(os.path.join(g().gen, hooks.SLOTS_C), hooks.slots_c(slots, src))
    if entries is not None:
        symbols.annotate_gen(g().gen, entries, before)
    # The translator calls every annotated chunk changed (it compares with
    # its own text), so the count that says what will recompile is taken
    # here, from the final bytes.
    host.say("%s/: %s" % (g().rel(g().gen), changed_line(digests, gen_digests(g().gen))))
    os.remove(marker)
    write_gen_key()


def write_if_changed(path, text):
    """Write text unless the file holds those bytes already; True when it
    wrote."""
    data = text.encode("utf-8")
    try:
        with open(path, "rb") as f:
            if f.read() == data:
                return False
    except OSError:
        pass
    with open(path, "wb") as f:
        f.write(data)
    return True


def gen_digests(gen_dir):
    """{name: sha256} of gen/'s files."""
    out = {}
    try:
        names_ = os.listdir(gen_dir)
    except OSError:
        return out
    for n in names_:
        p = os.path.join(gen_dir, n)
        if os.path.isfile(p):
            out[n] = host.sha256_path(p)
    return out


def changed_line(before, after):
    """What recomp changed in gen/, file by file: what will recompile."""
    changed = sorted(n for n in after if before.get(n) != after[n])
    gone = sorted(set(before) - set(after))
    line = "%d of %d file(s) changed" % (len(changed), len(after))
    if changed and len(changed) <= 4:
        line += " (%s)" % ", ".join(changed)
    if gone:
        line += ", %d removed" % len(gone)
    return line


def analyze_stages():
    """analyze's stages in order, as (name, fn): the verb times each one."""
    return [
        ("parse", stage_parse),
        ("disasm", stage_disasm),
        ("funcid", stage_funcid),
        ("abi", stage_abi),
        ("names", maybe_names),
    ] + ([("hooks", stage_hooks)] if hooks.entries(g().m) else [])


def analyze():
    for _name, fn in analyze_stages():
        fn()


# ── generation key ───────────────────────────────────────────────────────
#
# What gen/ was generated from, so `package` regenerates only when needed:
# the XBE, the toolkit's tools, every game file a stage reads, and the
# exact commands the stages run (with the game root and the toolkit as
# placeholders, so a stage change stales gen/ without a constant to bump).
# Every stage deletes the key before it runs and records its extra
# arguments; recomp writes the key on success. A developer who reruns a
# stage with other arguments has therefore always invalidated it.
#
# The inputs, commands and extras are kept in groups, one per set of
# stages that reads them, so a change reruns only those stages (gen_plan):
#   analysis  parse, disasm, funcid, abi and Ghidra's names: everything
#   names     the symbol map: recomp, which applies it again (dropped: all)
#   hooks     [mods] and what the slots resolve through: hooks, then recomp
#   recomp    recomp alone
# The XBE and the toolkit stand above the groups and rerun everything.

# 2: the toolkit field holds the tree ids of tools/ and templates/runtime/,
# not the toolkit's HEAD. 3: the inputs, commands and extras in groups.
GEN_KEY_VERSION = 3

GROUPS = ("analysis", "names", "hooks", "recomp")

# The group a stage's extra arguments belong to. names' extras go to
# merge_names, whose output only a fresh disasm takes back.
STAGE_GROUP = {"hooks": "hooks", "recomp": "recomp"}

# What recomp's --exclude-manual names, in the key: the manual file or the
# scan file with the slots' wraps. Which of the two it is follows from the
# hooks group, and what they hold is in the inputs, so the path itself must
# not move the recomp group (a game's first slot would rerun recomp's
# group for a path).
EXCLUDE_MANUAL = "$EXCLUDE_MANUAL"


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def begin_stage(name, extra=()):
    """Invalidate the key and record this stage's extra arguments. A
    toolkit clone off its pin is refused first, before the key or gen/ is
    touched."""
    toolkit.require_pin()
    G = g()
    if os.path.exists(G.gen_key):
        os.remove(G.gen_key)
    extras = _load_json(G.stage_extras, {})
    if list(extra):
        extras[name] = [str(x) for x in extra]
    else:
        extras.pop(name, None)
    if extras or os.path.exists(G.stage_extras):
        _write_json(G.stage_extras, extras)


def reset_stage_extras():
    """Forget the extras of earlier hand-run stages. The package regenerate
    runs every stage plain, so what they recorded no longer describes gen/."""
    if os.path.exists(g().stage_extras):
        os.remove(g().stage_extras)


def _placeholders(text):
    for path, tag in ((toolkit.toolkit_dir(), "$TK"), (g().root, "$ROOT")):
        text = text.replace(path, tag)
    return text.replace("\\", "/")


def _digests(files):
    return {
        _placeholders(p): (host.sha256_path(p) if os.path.isfile(p) else "absent")
        for p in files
        if p
    }


def _names_inputs(G):
    """The port's names and the release map this dump selects, and the
    release's id ("unmapped" when none matches); ([], None) without
    [pipeline] names."""
    if not G.names:
        return [], None
    # derive's names are not port names (names.game_rows).
    files = [G.names] + [f for f in G.imported_files if f != G.derived_symbols]
    try:
        sel = names.select(G)
    except CliError:
        return files, "unmapped"
    if sel.path:
        files.append(sel.path)
    return files, sel.id


def group_inputs():
    """{group: {path with placeholders: sha256 | 'absent', or a value}}:
    every file outside gen/ the group's stages read that the pipeline does
    not produce itself. A file two groups read is in both."""
    G = g()
    named, rel = _names_inputs(G)
    analysis = list(G.seeds) + [icall_db(), G.ghidra_export] + list(G.names_hooks)
    if names.seeds_by_name(G):
        analysis += named
    out = {"analysis": _digests(analysis)}
    if names.seeds_by_name(G) and rel is not None:
        out["analysis"]["release"] = rel
    # Only with a map, so a game without one keeps its key.
    out["names"] = _digests([f for f in (G.symbols, *G.imported_files) if f])
    if G.symbols and G.names and not _same_file(G.names, G.symbols):
        # The port names reach gen through the map (symbols.from_names).
        out["names"].update(_digests([G.names]))
    # Only with slots, so a game without [mods] keeps its key. The table is
    # an input too: an edited list stales gen/ before analyze rewrites the
    # json. The slots are checked against the manual file, and name:
    # entries resolve through the names.
    out["hooks"] = {}
    if hooks.entries(G.m):
        files = [hooks.json_path(G), G.recomp_manual]
        if hooks.uses_names(G.m):
            files += named
        out["hooks"] = _digests(files)
        out["hooks"]["game.toml [mods]"] = hooks.mods_digest(G.m)
        if hooks.uses_names(G.m) and rel is not None:
            out["hooks"]["release"] = rel
    # recomp reads the map too: it applies the names again and writes the
    # comments.
    recomp = [G.recomp_manual, G.spin_waits] + named
    recomp += [f for f in (G.symbols, *G.imported_files) if f and f not in named]
    out["recomp"] = _digests(recomp)
    if rel is not None:
        out["recomp"]["release"] = rel
    return out


def _keyed_recomp_cmds():
    """recomp's commands as the key holds them: --exclude-manual's value
    as EXCLUDE_MANUAL."""
    out = []
    for kind, what, args in recomp_cmds():
        args = list(args)
        if "--exclude-manual" in args:
            args[args.index("--exclude-manual") + 1] = EXCLUDE_MANUAL
        out.append((kind, what, args))
    return out


# The CLI's own modules that write what hooks and recomp leave: the slot
# table, the slot and scan files, recomp_names.h, names.json, the seeds and
# the comments. A change in them (the toolkit unchanged) must stale gen/.
CLI_GEN_SOURCES = [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), n)
    for n in ("hooks.py", "hooks_x87.py", "names.py", "symbols.py")
]


def cli_gen_digest():
    """sha256 of CLI_GEN_SOURCES, line endings as LF (a Windows checkout
    of the CLI hashes as any other)."""
    h = hashlib.sha256()
    for p in CLI_GEN_SOURCES:
        with open(p, "rb") as f:
            h.update(f.read().replace(b"\r\n", b"\n"))
        h.update(b"\0")
    return h.hexdigest()


def group_argv():
    """{group: the commands its stages run, with placeholders}. hooks and
    recomp also hold the digest of the CLI code that writes their part
    (cli_gen_digest); hooks runs no tool."""
    cli = [("cli", "generator", [cli_gen_digest()])]
    cmds = {
        "analysis": parse_cmds() + disasm_cmds() + funcid_cmds() + abi_cmds() + names_cmds(),
        "names": symbols_cmds(),
        "hooks": [("cli", "hooks", [str(hooks.JSON_VERSION)])] + cli
        if hooks.entries(g().m)
        else [],
        "recomp": _keyed_recomp_cmds() + cli,
    }
    return {k: _placeholders(json.dumps(v)) for k, v in cmds.items()}


def gen_key(extra=None):
    G = g()
    extras = _load_json(G.stage_extras, {}) if extra is None else extra
    inputs, argv = group_inputs(), group_argv()
    groups = {
        k: {
            "inputs": inputs[k],
            "argv": hashlib.sha256(argv[k].encode()).hexdigest(),
            "extra": {
                s: v for s, v in sorted(extras.items()) if STAGE_GROUP.get(s, "analysis") == k
            },
        }
        for k in GROUPS
    }
    groups["analysis"]["ghidra"] = os.path.isfile(G.ghidra_export)
    return {
        "version": GEN_KEY_VERSION,
        "xbe_sha256": host.sha256_path(G.xbe) if os.path.isfile(G.xbe) else "absent",
        "toolkit": toolkit.toolkit_state(),
        "groups": groups,
    }


def ensure_mods(G):
    """The build set merged into G before anything reads its inputs: the
    command's, else the game's own mods only (a bench or a build called
    from code), so a key written with the built-ins' hooks and seeds is
    judged with them."""
    from .mods import effective

    return effective.ensure(G, user=False)


def write_gen_key():
    key = gen_key()
    bs = getattr(g(), "mods", None)
    if bs is not None and bs.third:
        # Not compared: the stale hint names them (user_mods_hint).
        key["user_mods"] = sorted(p.id for p in bs.third)
    _write_json(g().gen_key, key)


def user_mods_hint():
    """When gen/ was generated with third-party mod packages this build
    set lacks: the words that say so, else ""."""
    G = g()
    rec = _load_json(G.gen_key, None)
    had = rec.get("user_mods") if isinstance(rec, dict) else None
    if not had:
        return ""
    bs = getattr(G, "mods", None)
    now = {p.id for p in bs.third} if bs is not None else set()
    gone = [m for m in had if m not in now]
    if not gone:
        return ""
    return (
        "; gen/ was generated with third-party mod packages (%s): build with them, or "
        "regenerate without them ('%s analyze --no-user-mods && %s recomp --no-user-mods')"
        % (", ".join(gone), host.prog(), host.prog())
    )


GEN_KEY_FIELD_NAMES = {
    "version": "key format changed",
    "xbe_sha256": "the XBE changed",
    "toolkit": "toolkit changed",
    "argv": "stage commands changed",
    "extra": "a stage ran with extra arguments",
    "ghidra": "Ghidra export appeared or went",
}


def _input_name(p):
    return "%s changed" % p.replace("$ROOT/", "").replace("$TK/", "toolkit:")


def full_steps():
    """The stages a full regenerate runs, in order."""
    return [n for n, _ in analyze_stages()] + ["recomp"]


def gen_plan(extra=None):
    """(steps, why): the stages a regenerate runs, in order, and why, field
    by field; ([], []) when gen/ is fresh. extra is the stage extras gen/
    must have been made with ({} by default).

    A change in the analysis group, the XBE or the toolkit reruns every
    stage. Otherwise only the groups that moved rerun, each with the
    stages below it: [mods] and what the slots resolve through the hooks
    stage (with slots), and recomp after any of them (the symbol map
    included)."""
    G = g()
    ensure_mods(G)
    if os.path.exists(G.regen_marker):
        return full_steps(), ["the last recomp did not finish"]
    if not os.path.isfile(os.path.join(G.gen, "recomp_funcs.h")):
        return full_steps(), ["no gen/"]
    rec = _load_json(G.gen_key, None)
    if not isinstance(rec, dict):
        return full_steps(), ["no key"]
    # package's plan regenerates every stage plain, so any recorded extras
    # stale gen/ for it ({}); build and integrate pass the extras recorded
    # now, so only a change since the last recomp does.
    now = gen_key(extra={} if extra is None else extra)
    if rec.get("version") != now["version"]:
        return full_steps(), [GEN_KEY_FIELD_NAMES["version"]]
    head, why, moved = [], [], set()
    for k in ("xbe_sha256", "toolkit"):
        if rec.get(k) != now[k]:
            head.append(GEN_KEY_FIELD_NAMES[k])
            moved.add("analysis")
    old_groups = rec.get("groups") if isinstance(rec.get("groups"), dict) else {}
    # The files that changed are named once, across the groups: a file a
    # group starts or stops reading (the manual file with a first slot)
    # moves that group without having changed.
    was, now_in = {}, {}
    for name in GROUPS:
        new, old = now["groups"][name], old_groups.get(name)
        if not isinstance(old, dict):
            old = {}
        was.update(old.get("inputs") or {})
        now_in.update(new["inputs"])
        for field in new:
            if field == "inputs":
                a, b = new["inputs"], old.get("inputs") or {}
                if any(a.get(p) != b.get(p) for p in set(a) | set(b)):
                    moved.add(name)
            elif old.get(field) != new[field]:
                moved.add(name)
                if GEN_KEY_FIELD_NAMES[field] not in why:
                    why.append(GEN_KEY_FIELD_NAMES[field])
    if not moved:
        return [], []
    files = [_input_name(p) for p in sorted(set(was) | set(now_in)) if was.get(p) != now_in.get(p)]
    why = head + files + why
    if not why:
        why = ["the files the stages read moved between them"]
    analysis_out = [
        os.path.join(G.out, "disasm", "functions.json"),
        os.path.join(G.out, "abi", "abi_functions.json"),
    ]
    if "analysis" in moved or not all(os.path.isfile(p) for p in analysis_out):
        return full_steps(), why
    if "names" in moved and not has_map():
        # A map gone: its names stay in functions.json until a fresh disasm.
        return full_steps(), why
    # An edited map needs no names stage: recomp's apply_symbols resets
    # the names it gave and applies the map again, while merge_names and
    # the names hooks run over a functions.json that already holds the
    # map's names would not give what a fresh disasm does (a hook renames
    # a reserved name the map gave, and the map then keeps the hook's).
    steps = []
    if "hooks" in moved and hooks.entries(G.m):
        steps.append("hooks")
    return steps + ["recomp"], why


def gen_stale_reasons(extra=None):
    """[] when gen/ is fresh, else why not, field by field (gen_plan)."""
    return gen_plan(extra)[1]


def regenerate(steps):
    """Run the stages gen_plan named: every stage when parse is among them
    (a fresh analyze), else only those, recomp last."""
    if "parse" in steps:
        analyze()
        stage_recomp()
        return
    for s in steps:
        if s == "hooks":
            stage_hooks()
        elif s == "recomp":
            stage_recomp()


def refuse_stale_gen(override):
    """Raise when gen/ is stale against its key, naming why and the
    regenerate; `override` names the flag that builds anyway."""
    why = gen_stale_reasons(extra=_load_json(g().stage_extras, {}))
    if why:
        raise CliError(
            "%s/ is stale: %s; run '%s analyze && %s recomp' (%s to build anyway)%s"
            % (
                g().rel(g().gen),
                ", ".join(why),
                host.prog(),
                host.prog(),
                override,
                user_mods_hint(),
            )
        )


def traced_gen():
    """Why gen/ is a store-traced debug lift, or None. Either sign counts:
    recomp's recorded extras name --trace-stores, or the header that lift
    writes beside the C is there (a gen/ copied in without its extras)."""
    G = g()
    rec = _load_json(G.stage_extras, {}).get("recomp", [])
    # Not --trace-stores-functions: alone it lifts a stock gen/ (the
    # toolkit warns), so only the option itself counts.
    if any(str(x) == "--trace-stores" or str(x).startswith("--trace-stores=") for x in rec):
        return "recomp ran with --trace-stores"
    if os.path.exists(os.path.join(G.gen, "recomp_store_trace.h")):
        return "%s/recomp_store_trace.h is there" % G.rel(G.gen)
    return None


def refuse_traced_gen(override):
    """Raise when gen/ is store-traced: every store pays a range check (the
    flips/s of a golden or bench say nothing about the stock game) and the
    run may write the trace file. `override` names the flag that goes on."""
    why = traced_gen()
    if why:
        raise CliError(
            "%s/ is a store-traced debug lift (%s); run '%s recomp' to lift it "
            "stock (%s to build it anyway)" % (g().rel(g().gen), why, host.prog(), override)
        )


def warn_traced_gen():
    """One line when gen/ is store-traced, for the tools that run an exe
    already built rather than building one."""
    why = traced_gen()
    if why:
        host.say(
            "warning: %s/ is a store-traced debug lift (%s); an exe built "
            "from it is slower than stock and may write a trace file" % (g().rel(g().gen), why)
        )


def stages():
    """(name, function, help) of each stage, in order; the help names the
    game's own paths."""
    G = g()
    out = G.rel(G.out)
    return (
        (
            "parse",
            stage_parse,
            "XBE headers, sections, kernel imports -> %s" % G.rel(G.analysis_json),
        ),
        ("disasm", stage_disasm, "find functions, build xrefs -> %s/disasm/" % out),
        ("funcid", stage_funcid, "classify CRT / XDK / game functions -> %s/func_id/" % out),
        ("abi", stage_abi, "recover calling conventions -> %s/abi/" % out),
        (
            "ghidra",
            stage_ghidra,
            "optional: headless Ghidra names (slow, cached) -> %s/ghidra/" % out,
        ),
        (
            "names",
            stage_names,
            "write Ghidra's names and the symbol map's into functions.json",
        ),
        (
            "hooks",
            stage_hooks,
            "resolve [mods] hook_functions -> %s" % G.rel(hooks.json_path(G)),
        ),
        ("recomp", stage_recomp, "lift x86 to C -> %s/" % G.rel(G.gen)),
    )
