"""benchdb plan --slim, plan --pressure, root budgets and benchdb status,
against the temp workspace of test_benchdb_clean: slim takes only the
bulk of a pinned topic and names the pin it overrides, pressure plans
again with short ages and the releasable pins let go, but only until a
budgeted root is under its budget, and status reports sizes only."""

import json
import os
import time

import pytest
from test_benchdb_clean import DAY, NOW, WS, NoHost, age, write
from test_benchdb_pending import BACKLOG, DONE, OPEN, runs, states

from xboxrecomp_cli.benchdb import clean, cli, config, pending, refs
from xboxrecomp_cli.benchdb.store import DbError

MIB = 1024 * 1024
# Open work not started yet: its citation of a topic is what slim overrides.
TODO = ("Todo", "unstarted")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    d = os.path.realpath(str(tmp_path / "ws"))
    os.makedirs(d)
    monkeypatch.setenv("BENCHDB_AGENT", "lead")
    monkeypatch.setattr(clean, "run_host", NoHost())
    monkeypatch.setattr(clean, "processes", lambda: [])
    monkeypatch.setattr(config, "DEFAULT_PREFIXES", ("TRK",))
    w = WS(d, monkeypatch)
    w.cfg.orchestrator = "lead"
    return w


def blob(path, n=2 * MIB):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"\x5a" * n)
    return path


def topic(ws, name="game-reset", t=None):
    """A runs topic with save images, a dump dir, frames and write-ups."""
    top = ws.p("runs/" + name)
    blob(os.path.join(top, "probe/saves/Partition1.img"))
    blob(os.path.join(top, "probe/saves/Partition2.img"))
    blob(os.path.join(top, "dump-a/f0001.raw"))
    blob(os.path.join(top, "frames/f0001.png"))
    blob(os.path.join(top, "frames/f0002.bmp"))
    blob(os.path.join(top, "probe/hdd.img"), 16 * 1024)
    write(os.path.join(top, "verdict.json"), "{}\n")
    write(os.path.join(top, "notes.md"), "the write-up\n")
    age(top, t if t is not None else NOW - 30 * DAY)
    return top


def cite_open(ws, text, state=TODO):
    write(ws.p("notes/refs/work.md"), "## TRK-11 the reset\n" + text + "\n")
    return states(ws, TRK_11=state)


def bulk(name="game-reset"):
    return sorted(
        "runs/%s/%s" % (name, x)
        for x in (
            "probe/saves/Partition1.img",
            "probe/saves/Partition2.img",
            "dump-a",
            "frames/f0002.bmp",
        )
    )


# ---- --slim -------------------------------------------------------------------


def test_slim_takes_the_bulk_and_names_the_kept_pin(ws):
    topic(ws)
    st = cite_open(ws, "keep runs/game-reset for the A/B")
    # The normal plan keeps the topic whole for the open work.
    assert "(pending: TRK-11 Todo)" in ws.why(ws.plan(states=st), "runs/game-reset")
    plan = ws.plan("runs", states=st, slim=True)
    assert ws.planned(plan) == bulk()
    rule = next(i["rule"] for i in plan["items"] if i["path"].endswith("Partition1.img"))
    assert rule.startswith("slim: a .img file of runs/game-reset, older than 7 days")
    assert "pins kept for the rest: notes/refs/work.md:2 names runs/game-reset" in rule
    assert {i["kind"] for i in plan["items"]} == {"slim"}
    assert plan["slim"] == dict(
        by="lead", topics=1, candidates=4, small=1, bytes=sum(i["bytes"] for i in plan["items"])
    )
    assert plan["args"]["slim"] is True
    # The write-ups, the png and the small hdd image are never named.
    assert not any(p.endswith((".png", ".json", ".md", "hdd.img")) for p in ws.planned(plan))


def test_slim_needs_the_orchestrator_and_the_tracker(ws, monkeypatch):
    topic(ws)
    st = states(ws, TRK_1=DONE)
    with pytest.raises(DbError, match="--slim needs the tracker states"):
        ws.plan("runs", slim=True)
    monkeypatch.setenv("BENCHDB_AGENT", "tester")
    with pytest.raises(DbError, match="--slim is for the orchestrator \\(lead\\) only"):
        ws.plan("runs", states=st, slim=True)
    ws.cfg.orchestrator = None
    with pytest.raises(DbError, match="--slim needs \\[clean\\] orchestrator"):
        ws.plan("runs", states=st, slim=True)
    with pytest.raises(DbError, match="one at a time"):
        ws.plan("runs", states=st, slim=True, frames=True)


def test_slim_covers_runs_roots_only(ws):
    topic(ws)
    st = states(ws, TRK_1=DONE)
    write(ws.p("bench-logs/20261001-100001/a.img"), "x")
    plan = ws.plan("store", ws.p("bench-logs/20261001-100001"), states=st, slim=True)
    assert ws.planned(plan) == []
    assert ws.why(plan, "bench-logs") == "--slim covers runs roots only"
    assert ws.why(plan, "bench-logs/20261001-100001") == "--slim covers runs roots only"
    # A path inside a topic bounds the candidates; no target is the runs roots.
    plan = ws.plan(ws.p("runs/game-reset/probe"), states=st, slim=True)
    assert ws.planned(plan) == [x for x in bulk() if "/probe/" in x]
    assert ws.planned(ws.plan(states=st, slim=True)) == bulk()


def test_a_golden_citation_keeps_the_whole_topic(ws):
    """Slim never overrides a golden reference: one that names the topic or
    any path in it keeps the topic whole."""
    topic(ws)
    topic(ws, "other")
    topic(ws, "free")
    write(
        ws.p("demo/analysis/golden/golden.json"),
        json.dumps({"a": "runs/game-reset/probe/saves/Partition1.img", "b": "runs/other"}),
    )
    plan = ws.plan(states=states(ws, TRK_1=DONE), slim=True)
    assert ws.why(plan, "runs/game-reset") == (
        "slim: pinned: demo/analysis/golden/golden.json names runs/game-reset (golden reference)"
    )
    assert "golden reference" in ws.why(plan, "runs/other")
    assert ws.planned(plan) == bulk("free")
    # Spelled from the runs root, without runs/: the topic still stays whole.
    write(ws.p("demo/analysis/golden/golden.json"), '{"a": "free/frames/f0002.bmp"}')
    plan = ws.plan(states=states(ws, TRK_1=DONE), slim=True)
    assert ws.why(plan, "runs/free") == (
        "slim: pinned: demo/analysis/golden/golden.json names a path in free (golden reference)"
    )
    assert ws.planned(plan) == sorted(bulk() + bulk("other"))
    # A bare free/ names it too; free-x/ does not.
    for text, held in (('"free/"', True), ('"free/."', True), ('"free-x/a"', False)):
        write(ws.p("demo/analysis/golden/golden.json"), '{"a": %s}' % text)
        plan = ws.plan(states=states(ws, TRK_1=DONE), slim=True)
        assert ("runs/free/dump-a" not in ws.planned(plan)) is held, text


def test_a_live_path_below_the_topic_keeps_that_path_only(ws):
    topic(ws)
    st = cite_open(ws, "see runs/game-reset/probe/saves and runs/game-reset/frames/f0001.png")
    plan = ws.plan(states=st, slim=True)
    why = ws.why(plan, "runs/game-reset/probe/saves")
    assert why.startswith("slim: pinned: notes/refs/work.md:2 names game-reset/probe/saves")
    assert why.endswith("(a path below the topic)")
    # One frame cited keeps that frame, not the bulk beside it.
    assert ws.planned(plan) == ["runs/game-reset/dump-a", "runs/game-reset/frames/f0002.bmp"]
    # Closed work's citation of a sub-path holds nothing.
    plan = ws.plan(states=states(ws, TRK_11=DONE), slim=True)
    assert ws.planned(plan) == bulk()


def test_a_live_citation_inside_a_dump_dir_keeps_the_dir(ws):
    """A dump dir is taken whole, so a citation of one file in it keeps it."""
    topic(ws)
    st = cite_open(ws, "frame runs/game-reset/dump-a/f0001.raw is the bad one")
    plan = ws.plan(states=st, slim=True)
    why = ws.why(plan, "runs/game-reset/dump-a")
    assert why.startswith("slim: pinned: notes/refs/work.md:2 names game-reset/dump-a/f0001.raw")
    assert ws.planned(plan) == [x for x in bulk() if not x.endswith("dump-a")]
    # Closed work's citation keeps nothing.
    assert ws.planned(ws.plan(states=states(ws, TRK_11=DONE), slim=True)) == bulk()


def test_started_work_counts_whatever_follows_its_state(ws):
    """A fail-safe citation (no item of its own; the file's only item is
    started) says (anywhere in the file) after the state: still started."""
    topic(ws)
    write(
        ws.p("notes/refs/work.md"),
        "## TRK-11 the reset\nsome text\n\n## other\nkeep runs/game-reset\n",
    )
    plan = ws.plan(states=states(ws, TRK_11=OPEN), slim=True)
    assert ws.planned(plan) == []
    why = ws.why(plan, "runs/game-reset")
    assert why.startswith("slim: pinned by started work: ") and "(anywhere in the file)" in why
    # Decided from the tracker, whatever the why says after the state.
    st = states(ws, TRK_11=("Blocked", "started"), TRK_12=TODO)
    items, _src, _warn = pending.load_states(ws.cfg, st, time.time())
    j = pending.Pending(ws.cfg, refs.collect(ws.cfg), items, ["TRK"])
    assert j.started("pending: TRK-11 Blocked (agent)")
    assert j.started("pending: TRK-11 Blocked (anywhere in the file)")
    assert not j.started("pending: TRK-12 Todo")
    assert not j.started("closed: TRK-11 Blocked")


def test_started_work_listed_after_three_todo_items_keeps(ws):
    """weigh lists three open items: the started one comes first."""
    topic(ws)
    write(
        ws.p("notes/refs/work.md"), "## TRK-1 TRK-2 TRK-3 TRK-4 the reset\nkeep runs/game-reset\n"
    )
    st = states(ws, TRK_1=TODO, TRK_2=TODO, TRK_3=TODO, TRK_4=OPEN)
    plan = ws.plan(states=st, slim=True)
    assert ws.planned(plan) == []
    why = ws.why(plan, "runs/game-reset")
    assert why.startswith("slim: pinned by started work: ") and "TRK-4 In Progress" in why


def test_started_work_keeps_what_it_cites(ws):
    """Slim overrides a pin only for work not started: started work
    (Ready, In Progress, Blocked, In Review) may still read the bulk."""
    topic(ws)
    for state in (OPEN, ("Ready", "unstarted"), ("Blocked", "started"), ("In Review", "started")):
        plan = ws.plan(states=cite_open(ws, "keep runs/game-reset", state), slim=True)
        assert ws.planned(plan) == [], state
        why = ws.why(plan, "runs/game-reset")
        assert why.startswith("slim: pinned by started work: notes/refs/work.md:2 names "), why
        assert "(pending: TRK-11 %s)" % state[0] in why
    # A run inside the topic cited by its stamp from started work keeps that run.
    top = topic(ws, "stamped")
    run = os.path.join(top, "20261001-200001-metal")
    blob(os.path.join(run, "frames/f0001.bmp"))
    age(top, NOW - 30 * DAY)
    st = cite_open(ws, "rerun 20261001-200001 against the fix", OPEN)
    plan = ws.plan(states=st, slim=True)
    assert ws.why(plan, os.path.join(run, "frames/f0001.bmp")).startswith(
        "slim: pinned by started work: notes/refs/work.md:2 cites 20261001-200001"
    )
    assert ws.planned(plan) == sorted(bulk() + bulk("stamped"))


def test_slim_leaves_live_open_never_and_written_topics(ws, monkeypatch):
    topic(ws)
    topic(ws, "keep-me")
    run = topic(ws, "probe-run")
    write(os.path.join(run, "run-info.txt"), "host: x\n")
    age(run, NOW - 30 * DAY)
    st = states(ws, TRK_11=OPEN + (["agent:game-reset"],))
    plan = ws.plan(states=st, slim=True)
    assert ws.why(plan, "runs/game-reset") == "slim: live: TRK-11 In Progress is agent:game-reset"
    assert ws.why(plan, "runs/keep-me").startswith("slim: under or over the never-path")
    assert ws.why(plan, "runs/probe-run") == "slim: a run with no exit-code (being written)"
    assert ws.planned(plan) == []
    monkeypatch.setattr(clean, "processes", lambda: None)
    plan = ws.plan(states=states(ws, TRK_1=DONE), slim=True)
    assert "processes could not be listed" in ws.why(plan, "runs/game-reset")
    held = ws.p("runs/game-reset/notes.md")
    monkeypatch.setattr(clean, "processes", lambda: [("7", "tail", held)])
    plan = ws.plan(states=states(ws, TRK_1=DONE), slim=True)
    assert ws.why(plan, "runs/game-reset") == "slim: live: pid 7 (tail) has notes.md open"


def test_slim_skips_links_and_refuses_young_bulk(ws):
    top = topic(ws)
    os.symlink(ws.p("outside"), os.path.join(top, "dump-link"))
    os.symlink(os.path.join(top, "probe/saves/Partition1.img"), os.path.join(top, "alias.img"))
    fresh = blob(os.path.join(top, "fresh.img"))
    plan = ws.plan(states=states(ws, TRK_1=DONE), slim=True)
    assert ws.planned(plan) == bulk()
    assert ws.why(plan, fresh) == "slim: written within 7 days"
    ws.cfg.slim = dict(ws.cfg.slim, days=1.0)
    os.utime(fresh, (NOW - 2 * DAY, NOW - 2 * DAY))
    assert "runs/game-reset/fresh.img" in ws.planned(
        ws.plan(states=states(ws, TRK_1=DONE), slim=True)
    )


def test_clean_replans_slim_and_keeps_the_rest(ws):
    top = topic(ws)
    st = cite_open(ws, "keep runs/game-reset")
    pid, plan = ws.saved(states=st, slim=True)
    out, _lines = ws.clean(pid)
    assert out["deleted"] == 4 and out["failed"] == 0
    left = sorted(
        os.path.relpath(os.path.join(dp, f), top) for dp, _d, fs in os.walk(top) for f in fs
    )
    assert left == ["frames/f0001.png", "notes.md", "probe/hdd.img", "verdict.json"]
    rows = ws.db.sql("SELECT relpath FROM deletions")
    assert len(rows) == 4


def test_slim_config_keys(ws, tmp_path):
    got, errs = config.parse_slim({"suffixes": [".IMG", ".raw"], "days": 3, "min_mb": 0})
    assert not errs and got["suffixes"] == [".img", ".raw"] and got["days"] == 3.0
    assert got["dirs"] == config.SLIM_DEFAULTS["dirs"]
    for bad in (
        {"suffixes": ["img"]},
        {"dirs": ["*"]},
        {"dirs": ["a/b*"]},
        {"days": 0.5},
        {"min_mb": -1},
        {"keep": []},
    ):
        assert config.parse_slim(bad)[1], bad


def test_slim_and_budget_tables_stay_listings(ws):
    topic(ws)
    ws.cfg.roots["runs"].budget = 1
    plan = ws.plan(states=states(ws, TRK_1=DONE), slim=True)
    lines = []
    clean.table(plan, lines.append)
    assert any(x.startswith("SLIM: by lead, 1 topics, 4 candidates") for x in lines)
    assert any(x.startswith("BUDGET: runs uses ") and x.endswith("(over)") for x in lines)
    assert refs.is_listing("\n".join(lines))


# ---- --pressure ---------------------------------------------------------------


def test_pressure_needs_the_orchestrator(ws, monkeypatch):
    monkeypatch.setenv("BENCHDB_AGENT", "tester")
    with pytest.raises(DbError, match="--pressure is for the orchestrator"):
        ws.plan(states=states(ws, TRK_1=DONE), pressure=True)


def tight(ws, *roots):
    """A budget every plan is over, so --pressure takes what it may."""
    for r in roots or ("runs",):
        ws.cfg.roots[r].budget = 1


def test_pressure_caps_ages_and_says_what_it_overrides(ws):
    write(ws.p("runs/young/a.png"), "x")
    age(ws.p("runs/young"), NOW - 1.5 * DAY)
    st = states(ws, TRK_1=DONE)
    tight(ws)
    assert ws.planned(ws.plan(states=st)) == []
    plan = ws.plan(states=st, pressure=True)
    assert ws.planned(plan) == ["runs/young"]
    rule = plan["items"][0]["rule"]
    assert rule.startswith("pressure (normally refused: written within 2 days); ")
    assert plan["pressure"]["extra"] == 1 and plan["args"]["pressure"] is True
    # A day old still stays.
    write(ws.p("runs/today/a.png"), "x")
    assert "runs/today" not in ws.planned(ws.plan(states=st, pressure=True))


def test_pressure_takes_nothing_where_no_budget_is_set(ws):
    """Fail closed: pressure frees space toward a budget, so a root with
    none keeps the normal plan's refusals."""
    write(ws.p("runs/young/a.png"), "x")
    age(ws.p("runs/young"), NOW - 1.5 * DAY)
    plan = ws.plan(states=states(ws, TRK_1=DONE), pressure=True)
    assert ws.planned(plan) == []
    assert ws.why(plan, "runs/young") == (
        "pressure: no budget_gb on the runs root; normally refused: written within 2 days"
    )
    assert plan["pressure"]["extra"] == 0 and plan["pressure"]["trimmed"] == 1
    assert any("no budget_gb on runs" in w for w in plan["warnings"])


def test_pressure_releases_backlog_and_fail_safe_pins_only_by_name(ws):
    write(ws.p("demo/TASKS.md"), "# tasks\n- TRK-12 keep 20261001-200001 (later)\n")
    write(ws.p("notes/refs/bare.md"), "kept 20261001-200002 for nobody\n")
    write(ws.p("notes/refs/open.md"), "- TRK-11 kept 20261001-200004\n")
    write(ws.p("notes/refs/lost.md"), "- TRK-99 kept 20261001-200005\n")
    write(ws.p("demo/analysis/golden/golden.json"), '{"ref": "20261001-200006"}\n')
    names = runs(ws, *("20261001-20000%d" % i for i in (1, 2, 4, 5, 6)))
    st = states(ws, TRK_11=OPEN, TRK_12=BACKLOG)
    tight(ws, "store")
    assert ws.planned(ws.plan(states=st)) == []
    # Unnamed, the task list's Backlog pin and the fail safe both hold.
    plan = ws.plan(states=st, pressure=True)
    assert ws.planned(plan) == []
    assert ws.why(plan, names[0]).endswith(
        "(pending: TRK-12 Backlog; --pressure releases it only by name)"
    )
    assert "(fail-safe: no item)" in ws.why(plan, names[1])
    assert plan["pressure"]["released"] == []
    # Named, both go; open work, unknown items and golden references stay.
    every = names[:4] + [names[4]]
    plan = ws.plan(states=st, pressure=True, release_failsafe=every)
    assert ws.planned(plan) == names[:2]
    # The fail safe goes in the normal plan too; the Backlog pin only under pressure.
    assert plan["pressure"]["released"] == ["20261001-200001"]
    rel = plan["pins"]["released"]["20261001-200001"]
    assert rel == ["demo/TASKS.md:2 (closed: TRK-12 Backlog (released by --pressure))"]
    assert "(pending: TRK-11 In Progress)" in ws.why(plan, names[2])
    assert "TRK-99 (not in the tracker)" in ws.why(plan, names[3])
    assert "golden reference" in ws.why(plan, names[4])
    # The fail safe's log names its own; the Backlog release is pressure's.
    assert plan["release_failsafe"]["names"] == ["20261001-200002"]
    lines = []
    clean.table(plan, lines.append)
    assert any(x.startswith("PRESSURE: by lead, 1 items the normal plan refused") for x in lines)
    # Without --pressure the Backlog pin holds even when named.
    plan = ws.plan(states=st, release_failsafe=every)
    assert ws.planned(plan) == [names[1]]


def test_pressure_holds_a_backlog_pin_listed_after_four_closed_items(ws):
    """The why names four items; the released Backlog one comes first, so
    a long line of closed items cannot hide it."""
    write(ws.p("demo/TASKS.md"), "# tasks\n- TRK-1 TRK-2 TRK-3 TRK-4 TRK-5 TRK-12 see runs/t1\n")
    blob(ws.p("runs/t1/a.png"), MIB)
    age(ws.p("runs/t1"), NOW - 30 * DAY)
    tight(ws)
    done = {"TRK_%d" % i: DONE for i in range(1, 6)}
    plan = ws.plan(states=states(ws, TRK_12=BACKLOG, **done), pressure=True)
    assert ws.planned(plan) == []
    assert "--pressure releases it only by name" in ws.why(plan, "runs/t1")


def test_pressure_keeps_failing_runs_a_day_under_the_guard(ws):
    """guard_hours shortens a pass's age; a failing run's evidence keeps at
    least pressure's day, not the guard's hours."""
    for name, word in (("20261028-100001", "pass"), ("20261028-100002", "REGRESSION")):
        ws.store_run(name)
        rid = ws.run_row(name, started="2026-10-28T10:00:00Z")
        with ws.db.write() as w:
            s = w.session("s-" + name, "demo", "golden", "2026-10-28T10:00:00Z")
            w.verdict(s, "sc", word, run=rid)
        age(ws.p("bench-logs/" + name), NOW - 0.5 * DAY)
    tight(ws, "store")
    plan = ws.plan(states=states(ws, TRK_1=DONE), guard_hours=6, pressure=True)
    assert ws.planned(plan) == ["bench-logs/20261028-100001"]
    assert "written within 1 day" in ws.why(plan, "bench-logs/20261028-100002")


def test_pressure_keeps_a_live_topic_without_the_guard(ws):
    """Pressure's 1-day age is short enough to reach a topic being written,
    so it asks the tracker even with no guard_hours."""
    blob(ws.p("runs/t1/a.png"), MIB)
    age(ws.p("runs/t1"), NOW - 1.5 * DAY)
    tight(ws)
    st = states(ws, TRK_11=OPEN + (["agent:t1"],))
    plan = ws.plan(states=st, pressure=True)
    assert ws.planned(plan) == []
    assert "live: TRK-11 In Progress is agent:t1" in ws.why(plan, "runs/t1")


def test_pressure_never_takes_a_never_path(ws):
    blob(ws.p("runs/keep-me/a.png"), MIB)
    age(ws.p("runs/keep-me"), NOW - 30 * DAY)
    tight(ws)
    plan = ws.plan(states=states(ws, TRK_1=DONE), pressure=True, older_than=1)
    assert ws.planned(plan) == []
    assert "never" in ws.why(plan, "runs/keep-me")


def test_a_budget_takes_the_oldest_until_under(ws):
    for i, n in enumerate(("t1", "t2", "t3")):
        blob(ws.p("runs/%s/a.png" % n), MIB)
        age(ws.p("runs/" + n), NOW - (1.9 - 0.2 * i) * DAY)
    st = states(ws, TRK_1=DONE)
    ws.cfg.roots["runs"].budget = int(1.5 * MIB)
    # A budget alone changes nothing a plan selects.
    assert ws.planned(ws.plan(states=st)) == []
    plan = ws.plan(states=st, pressure=True)
    # 3 MiB used: t1 brings it to 2, t2 to 1, under 1.5; t3 is not needed.
    assert ws.planned(plan) == ["runs/t1", "runs/t2"]
    assert ws.why(plan, "runs/t3").startswith("pressure: not needed: runs would be at ")
    assert plan["pressure"]["trimmed"] == 1
    b = plan["budgets"]["runs"]
    assert b["budget"] == int(1.5 * MIB) and b["after"] == b["used"] - b["planned"]
    # No budget: none (fail closed).
    ws.cfg.roots["runs"].budget = None
    assert ws.planned(ws.plan(states=st, pressure=True)) == []
    # Under budget already: none.
    ws.cfg.roots["runs"].budget = 100 * MIB
    assert ws.planned(ws.plan(states=st, pressure=True)) == []


def test_a_pressure_item_replaces_the_items_it_covers():
    class P:
        pass

    base, pres = P(), P()
    it = lambda p, b, m=0: dict(root="runs", host="local", path=p, bytes=b, mtime=m, rule="r")  # noqa: E731
    base.items = [it("/w/runs/t/a", 1)]
    base.refused = [dict(root="runs", host="local", path="/w/runs/t", why="pinned: x")]
    pres.items = [it("/w/runs/t", 5)]
    pres.refused = []
    cfg, r = P(), P()
    r.name, r.budget = "runs", 1
    cfg.roots = {"runs": r}
    items, refused, extra, trimmed = clean.merge_pressure(cfg, base, pres, lambda r: 10)
    assert [i["path"] for i in items] == ["/w/runs/t"]
    assert items[0]["rule"] == "pressure (normally refused: pinned: x); r"
    assert extra == [pres.items[0]] and trimmed == [] and refused == []
    # A pressure refusal of a path the normal plan keeps as an item is
    # dropped: the row is planned, not refused.
    r.budget = None
    pres.refused = [dict(root="runs", host="local", path="/w/runs/t/a", why="live: x")]
    items, refused, extra, trimmed = clean.merge_pressure(cfg, base, pres, lambda r: 10)
    assert [i["path"] for i in items] == ["/w/runs/t/a"]
    assert "/w/runs/t/a" not in [x["path"] for x in refused]
    pres.refused, r.budget = [], 1
    # No budget on the root: the normal plan stands, refusal and item.
    r.budget = None
    items, refused, extra, trimmed = clean.merge_pressure(cfg, base, pres, lambda r: 10)
    assert [i["path"] for i in items] == ["/w/runs/t/a"] and extra == []
    assert [x["why"] for x in refused] == [
        "pressure: no budget_gb on the runs root; normally refused: pinned: x"
    ]


def test_clean_replans_under_pressure(ws):
    write(ws.p("runs/young/a.png"), "x")
    age(ws.p("runs/young"), NOW - 1.5 * DAY)
    tight(ws)
    pid, plan = ws.saved(states=states(ws, TRK_1=DONE), pressure=True)
    out, _ = ws.clean(pid)
    assert out["deleted"] == 1 and not os.path.exists(ws.p("runs/young"))


def test_clean_under_pressure_follows_the_budget_at_clean_time(ws):
    """clean re-plans: when the root shrank since the plan, the re-plan
    needs fewer pressure rows and clean deletes only what both hold."""
    for i, n in enumerate(("t1", "t2", "t3")):
        blob(ws.p("runs/%s/a.png" % n), MIB)
        age(ws.p("runs/" + n), NOW - (1.9 - 0.2 * i) * DAY)
    blob(ws.p("runs/fresh/a.png"), 2 * MIB)
    ws.cfg.roots["runs"].budget = int(2.5 * MIB)
    pid, plan = ws.saved(states=states(ws, TRK_1=DONE), pressure=True)
    # 5 MiB used: t1, t2 and t3 bring it to 2, under 2.5.
    assert ws.planned(plan) == ["runs/t1", "runs/t2", "runs/t3"]
    # Gone before the clean (not by benchdb): 3 MiB now, t1 alone suffices.
    os.remove(ws.p("runs/fresh/a.png"))
    out, _ = ws.clean(pid)
    assert out["deleted"] == 1 and not os.path.exists(ws.p("runs/t1"))
    assert os.path.exists(ws.p("runs/t2")) and os.path.exists(ws.p("runs/t3"))


# ---- budgets and status -------------------------------------------------------


def test_budget_keys(tmp_path):
    def load(extra):
        p = write(
            str(tmp_path / config.NAME),
            '[roots.runs]\npath = "runs"\nkind = "runs"\npattern = ["[a-z]+"]\n' + extra,
        )
        return config.load(p)

    cfg = load('budget_gb = 40\nbudget_exclude = ["build-matrix"]\n')
    assert cfg.roots["runs"].budget == 40 * 1000**3
    assert cfg.roots["runs"].budget_exclude == ("build-matrix",)
    assert load("").roots["runs"].budget is None
    for bad in ("budget_gb = 0\n", 'budget_gb = "40"\n', 'budget_exclude = ["a/b"]\n'):
        with pytest.raises(config.ConfigError, match="budget"):
            load(bad)


def test_status_reports_sizes_and_next_steps(ws, capsys):
    blob(ws.p("runs/big/a.img"), 3 * MIB)
    blob(ws.p("runs/small/a.img"), MIB)
    blob(ws.p("wt/build-matrix/x.o"), 4 * MIB)
    blob(ws.p("wt/agent/x.o"), MIB)
    ws.cfg.roots["runs"].budget = 2 * MIB
    ws.cfg.roots["wt"].budget = 2 * MIB
    ws.cfg.roots["wt"].budget_exclude = ("build-matrix",)
    st = clean.status(ws.cfg)
    rows = {r["root"]: r for r in st["roots"]}
    assert set(rows) >= {"store", "runs", "wt", "scratch"} and "game" not in rows
    runs_ = rows["runs"]
    assert runs_["over"] and [e["name"] for e in runs_["top"]][:2] == ["big", "small"]
    assert runs_["next"] == [
        "benchdb plan runs",
        "benchdb plan --slim runs",
        "benchdb plan --pressure runs",
    ]
    wt = rows["wt"]
    assert not wt["over"] and [e["name"] for e in wt["top"]] == ["agent"]
    assert rows["store"]["budget"] is None and not rows["store"]["over"]
    lines = clean.status_lines(st)
    assert any(x.startswith("runs") and "OVER" in x for x in lines)
    assert any("build-matrix left out" in x for x in lines)
    rc = cli.main(["--config", ws.cfg.path, "status", "--json"])
    assert rc == 0
    got = json.loads(capsys.readouterr().out)
    assert {r["root"] for r in got["roots"]} == set(rows)
