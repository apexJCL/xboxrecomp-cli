"""The build's one pool (Lanes): made once, never inside another, the same
batches and the same pack bytes at any job count and in any order the pool
finishes in, bounded, and shut down on a failure."""

import concurrent.futures
import hashlib
import json
import os
import random
import sys
import threading
import time

import pytest

from xboxrecomp_cli.enhance import build, pack, scaler
from xboxrecomp_cli.enhance.upscalers import Upscaler, UpscalerError, command
from xboxrecomp_cli.host import CliError

T = {"alpha": "split", "edges": "clamp", "mips": "full", "encode": "raw"}


class Batcher(Upscaler):
    """A batch backend in the parent, as a command is: it records each call."""

    name = "batcher"
    kind = "command"
    alpha = "rgb"
    scales = (2,)
    batch = 3

    def __init__(self, fail_at=None, batch=3, pause=0.0):
        self.calls = []
        self.seen = []  # each call's images, by digest
        self.tries = 0
        self.fail_at = fail_at
        self.batch = batch
        self.pause = pause

    def upscale(self, images, scale, params=None):
        self.tries += 1
        time.sleep(self.pause)
        if len(self.calls) == self.fail_at:
            raise UpscalerError("batcher: exit 3")
        self.calls.append(len(images))
        self.seen.append([hashlib.sha256(px).hexdigest()[:8] for _, _, px in images])
        return [
            (w * scale, h * scale, scaler.scale_nearest(w, h, px, scale)) for w, h, px in images
        ]


class Counted:
    """A pool factory that records every pool it made and says if one was
    made while another was open."""

    def __init__(self, kind=concurrent.futures.ProcessPoolExecutor):
        self.kind = kind
        self.made = []
        self.open = 0
        self.nested = False
        self.shut = []

    def __call__(self, max_workers):
        outer = self

        class Pool(self.kind):
            def shutdown(self, wait=True, *, cancel_futures=False):
                outer.shut.append(cancel_futures)
                outer.open -= 1
                super().shutdown(wait=wait, cancel_futures=cancel_futures)

        self.nested |= self.open > 0
        self.open += 1
        p = Pool(max_workers=max_workers)
        self.made.append(p)
        return p


class Lifo(concurrent.futures.Executor):
    """An in-process pool that runs the newest task first, one at a time: the
    order the pool finishes in is not the sources'. `order` is the
    submission index of each task as it ran."""

    def __init__(self, max_workers):
        self.cv = threading.Condition()
        self.q = []
        self.n = 0
        self.order = []
        self.closed = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def submit(self, fn, arg):
        f = concurrent.futures.Future()
        with self.cv:
            self.q.append((self.n, fn, arg, f))
            self.n += 1
            self.cv.notify()
        return f

    def _run(self):
        while True:
            with self.cv:
                while not self.q and not self.closed:
                    self.cv.wait()
                if not self.q:
                    return
            time.sleep(0.002)  # the parent fills its window
            with self.cv:
                if not self.q:
                    continue  # cancelled while it waited
                i, fn, arg, f = self.q.pop()
            if not f.set_running_or_notify_cancel():
                continue
            self.order.append(i)
            try:
                f.set_result(fn(arg))
            except Exception as ex:  # noqa: BLE001
                f.set_exception(ex)

    def shutdown(self, wait=True, *, cancel_futures=False):
        with self.cv:
            self.closed = True
            if cancel_futures:
                for _, _, _, f in self.q:
                    f.cancel()
                self.q.clear()
            self.cv.notify_all()
        if wait:
            self.thread.join()


def entries(n=13, world_only=False, extra=None):
    """(picked, sources): seven world entries through the batcher, six ui
    through lanczos, interleaved as a game's archives are."""
    r = random.Random(3)
    picked, rows = [], []
    for i in range(n):
        world = world_only or i % 2 == 0
        cls = "world" if world else "ui"
        w, h = (8, 4) if i % 3 else (4, 4)
        e = {"hash": "%016X" % (0x1000 + i), "class": cls, "levels": 1}
        t = dict(T, scale=2, upscaler="batcher" if world else "lanczos", **(extra or {}))
        rgba = bytes(r.randbytes(w * h * 4))
        picked.append((e, t))
        rows.append((e, t, ("bgra", w, h, pack.rgba_to_argb(rgba))))
    return picked, rows


def build_once(
    d, name, jobs, monkeypatch, up=None, pool=None, lanes=None, n=13, world_only=False, extra=None
):
    picked, rows = entries(n, world_only, extra)
    monkeypatch.setattr(build, "sources_of", lambda by_hash, feeders, dumps: iter(rows))
    up = up or Batcher()
    spill = pack.Spill(os.path.join(d, name + ".tmp"))
    b = build.Build(picked, {}, {}, [], [], spill, jobs, ups={"batcher": up})
    try:
        b.run(lanes or build.Lanes(jobs, pool=pool))
        spill.close()
        path = os.path.join(d, name + ".pack")
        pack.write(path, b.entries, 2, 0, spill=spill.path, version=pack.VERSION_CHAINS)
    finally:
        spill.discard()
    return b, up, open(path, "rb").read()


def test_one_pool_for_the_whole_build_and_the_same_bytes(d, monkeypatch):
    one, up1, ref = build_once(d, "one", 1, monkeypatch)
    pools = Counted()
    three, up3, got = build_once(d, "three", 3, monkeypatch, pool=pools)
    # Seven world textures, split (two images each), batch 3: a call once
    # a batch holds three images or more, the rest at the end.
    assert up1.calls == up3.calls == [4, 4, 4, 2]
    assert len(pools.made) == 1 and not pools.nested
    assert pools.shut == [False] and pools.open == 0
    assert got == ref
    assert len(three.entries) == len(one.entries) == 13
    assert three.upscale_seconds["batcher"] > 0


def test_a_failed_batch_shuts_the_pool_and_says_why(d, monkeypatch):
    pools = Counted()
    with pytest.raises(CliError, match="exit 3"):
        build_once(d, "bad", 3, monkeypatch, up=Batcher(fail_at=1), pool=pools)
    assert len(pools.made) == 1 and pools.shut == [True] and pools.open == 0


def test_jobs_1_makes_no_pool(d, monkeypatch):
    pools = Counted()
    _, up, _ = build_once(d, "inline", 1, monkeypatch, pool=pools)
    assert pools.made == [] and up.calls == [4, 4, 4, 2]


def test_a_pool_that_finishes_out_of_order_makes_the_same_batches_and_bytes(d, monkeypatch):
    _, up1, ref = build_once(d, "one", 1, monkeypatch)
    pools = Counted(Lifo)
    _, up3, got = build_once(d, "lifo", 3, monkeypatch, pool=pools)
    order = pools.made[0].order
    assert order != sorted(order)
    # Each batch holds the images it held in the sources' order.
    assert up3.seen == up1.seen and up3.calls == [4, 4, 4, 2]
    assert got == ref and pools.shut == [False]


def test_a_slow_head_holds_the_parent_to_its_window(d, monkeypatch):
    """The first prepared texture runs last (newest first): the ones done
    behind it wait in order, and count against the window with the pool's."""
    pools = Counted(Lifo)
    first_done = []
    peak = [0]

    class Watched(build.Lanes):
        def submit(self, fn, arg):
            f = super().submit(fn, arg)
            if fn is build._prep_task:
                if not first_done:
                    first_done.append(f)
                elif not first_done[0].done():
                    peak[0] += 1
            return f

    build_once(d, "slow", 3, monkeypatch, lanes=Watched(3, pool=pools), n=40, world_only=True)
    # The window is two a job; the head is one of them.
    assert 0 < peak[0] <= 2 * 3 - 1


def test_batches_in_flight_stay_within_the_backlog(d, monkeypatch):
    live, peak = [0], [0]
    lock = threading.Lock()

    class Watched(build.Lanes):
        def upscale(self, fn, arg):
            f = super().upscale(fn, arg)
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])

            def gone(_):
                with lock:
                    live[0] -= 1

            f.add_done_callback(gone)
            return f

    up = Batcher(batch=1, pause=0.01)
    build_once(d, "backlog", 3, monkeypatch, up=up, lanes=Watched(3), n=30, world_only=True)
    assert len(up.calls) == 30 * 1 and 1 < peak[0] <= build.BACKLOG


def test_a_failed_batch_stops_the_batches_queued_behind_it(d, monkeypatch):
    up = Batcher(fail_at=0, pause=0.2)
    with pytest.raises(CliError, match="exit 3"):
        build_once(d, "stop", 3, monkeypatch, up=up, pool=Counted(Lifo))
    assert up.tries == 1


def test_a_failed_prep_shuts_the_pool(d, monkeypatch):
    _, rows = entries()
    bad = rows[2][2]
    real = build.decode_source

    def decode(src):
        if src == bad:
            raise RuntimeError("prep broke")
        return real(src)

    monkeypatch.setattr(build, "decode_source", decode)
    pools = Counted(Lifo)
    with pytest.raises(RuntimeError, match="prep broke"):
        build_once(d, "prep", 3, monkeypatch, pool=pools)
    assert pools.shut == [True] and pools.open == 0


def test_a_failed_finish_shuts_the_pool(d, monkeypatch):
    def finish(task):
        raise RuntimeError("finish broke")

    monkeypatch.setattr(build, "_finish_task", finish)
    pools = Counted(Lifo)
    with pytest.raises(RuntimeError, match="finish broke"):
        build_once(d, "finish", 3, monkeypatch, pool=pools)
    assert pools.shut == [True] and pools.open == 0


# The torch plugin's two modes, nearest 2x for a model: a folder per call
# and a worker over stdin and stdout. It is run as `python upscale ...` and
# `python worker`, a folder of that name with a __main__.py, so the same
# test runs on Windows, where a script cannot be a program. Each start
# appends its mode to a log.
FAKE_PLUGIN = r"""import json, os, struct, sys, time
sys.path.insert(0, %r)
from xboxrecomp_cli.enhance import png, scaler
mode, args = os.path.basename(os.path.abspath(sys.argv[0])), sys.argv[1:]
with open(%r, "a") as f:
    f.write(mode + "\n")
REPORT = {"arch": "Compact", "native_scale": 2, "model_sha256": "ab" * 32,
          "device": "cpu", "dtype": "fp32", "tile": 0, "reproducible_scope": "host",
          "versions": {"torch": "2", "spandrel": "1"}}
if mode == "upscale":
    ind, outd = args[args.index("--in-dir") + 1], args[args.index("--out-dir") + 1]
    for n in sorted(os.listdir(ind)):
        w, h, rgba = png.read(os.path.join(ind, n))
        png.write(os.path.join(outd, n), w * 2, h * 2, scaler.scale_nearest(w, h, rgba, 2),
                  alpha=False)
    print(json.dumps(dict(REPORT, images=1), sort_keys=True))
    sys.exit(0)
i, o = sys.stdin.buffer, sys.stdout.buffer
def frame(head, body=b""):
    raw = json.dumps(dict(head, size=len(body))).encode()
    o.write(struct.pack("<I", len(raw)) + raw + body)
    o.flush()
while True:
    n = i.read(4)
    if len(n) < 4:
        break
    head = json.loads(i.read(struct.unpack("<I", n)[0]))
    body = i.read(head["size"]) if head.get("size") else b""
    if head["op"] == "quit":
        frame({"ok": True})
        break
    if head["op"] == "load":
        if "hangload" in head["model"]:
            time.sleep(60)
        hang = "hang" in head["model"]
        blend = {}
        if head.get("blend"):
            with open(%r, "a") as f:
                f.write(json.dumps({k: v for k, v in head.items() if k.startswith("blend")}))
            blend = {"blend_sha256": "cd" * 32, "blend_weight": head["blend_weight"]}
        frame(dict(REPORT, ok=True, id=0, **blend))
    elif hang:
        time.sleep(60)
    else:
        w, h, rgba = png.decode(body)
        out = scaler.scale_nearest(w, h, rgba, 2)
        frame({"ok": True}, png.encode(w * 2, h * 2, out, alpha=False))
"""


def plugin(d, monkeypatch, model="2x-Compact.pth", denoise=None):
    """The fake plugin, and a Command over it: the interpreter for its
    program, run where its two folders are."""
    src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(pack.__file__))))
    for mode in ("upscale", "worker"):
        os.makedirs(os.path.join(d, mode), exist_ok=True)
        with open(os.path.join(d, mode, "__main__.py"), "w", encoding="utf-8") as f:
            f.write(FAKE_PLUGIN % (src, os.path.join(d, "starts.log"), os.path.join(d, "load.log")))
    monkeypatch.chdir(d)
    table = {
        "path": sys.executable,
        "model": os.path.join(d, model),
        "scales": [2],
        "batch": 3,
    }
    local = {}
    if denoise is not None:
        twin = os.path.join(d, "2x-Compact-wdn.pth")
        with open(twin, "wb") as f:
            f.write(b"wdn")
        table["denoise"] = denoise
        local = {"torch": {"denoise_model": twin}}
    up = command.from_config("torch", {"torch": table}, local)
    up.name = "batcher"
    # The interpreter's --version is not a plugin's contract line.
    up._identity = {"backend": "command", "name": "batcher", "tool_version": "0.1.0"}
    return up


def starts(d):
    path = os.path.join(d, "starts.log")
    with open(path, encoding="utf-8") as f:
        got = f.read().split()
    os.remove(path)
    return got


def test_the_plugin_runs_as_one_worker_with_the_folder_modes_bytes(d, monkeypatch):
    folder = plugin(d, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(build.Lanes, "backend", lambda self, up: up)
        _, _, ref = build_once(d, "folder", 3, m, up=folder)
    assert starts(d) == ["upscale"] * 4
    resident = plugin(d, monkeypatch)
    _, _, got = build_once(d, "worker", 3, monkeypatch, up=resident)
    # One worker for every batch.
    assert starts(d) == ["worker"]
    assert got == ref
    assert resident.identity() == folder.identity()
    # The record writes a nested dict in the order it was read.
    assert list(resident.identity()["versions"]) == list(folder.identity()["versions"])
    assert resident.identity()["reproducible_scope"] == "host"


def test_the_resident_worker_loads_the_denoise_blend(d, monkeypatch):
    up = plugin(d, monkeypatch, denoise=0.25)
    build_once(d, "blend", 3, monkeypatch, up=up)
    assert starts(d) == ["worker"]
    with open(os.path.join(d, "load.log"), encoding="utf-8") as f:
        head = json.loads(f.read())
    assert head == {"blend": os.path.join(d, "2x-Compact-wdn.pth"), "blend_weight": 0.75}
    # The record pins the twin the worker blended.
    idn = up.identity()
    assert idn["blend_sha256"] == "cd" * 32 and idn["blend_weight"] == 0.75


def test_dering_through_the_pool_makes_the_same_bytes_at_any_job_count(d, monkeypatch):
    # A job crosses the pool twice (prep, then finish): what it sent goes with
    # it, or the clamp in the finish would have no reference.
    on = {"dering": True}
    _, _, ref = build_once(d, "dering1", 1, monkeypatch, extra=on)
    _, _, got = build_once(d, "dering3", 3, monkeypatch, extra=on)
    assert got == ref


def test_a_stuck_worker_is_killed_at_the_tools_timeout(d, monkeypatch):
    up = plugin(d, monkeypatch, "hang.pth")
    up.timeout = 1
    with pytest.raises(CliError, match="over its 1 s"):
        build_once(d, "stuck", 3, monkeypatch, up=up)
    # The batches behind it never started another.
    assert starts(d) == ["worker"]


def test_a_model_load_that_hangs_is_killed_at_the_tools_timeout(d, monkeypatch):
    up = plugin(d, monkeypatch, "hangload.pth")
    up.timeout = 1
    t0 = time.monotonic()
    with pytest.raises(CliError, match="over its 1 s"):
        build_once(d, "load", 3, monkeypatch, up=up)
    assert time.monotonic() - t0 < 20 and starts(d) == ["worker"]


def test_an_owners_own_template_keeps_the_folder_mode(d, monkeypatch):
    up = plugin(d, monkeypatch)
    lanes = build.Lanes(1)
    assert isinstance(lanes.backend(up), build.Resident)
    up.table = dict(up.table, template=up.template + " --extra")
    assert lanes.backend(up) is up
    lanes.close()


def test_the_denoise_twin_is_among_the_model_files(d, monkeypatch):
    up = plugin(d, monkeypatch, denoise=0.25)
    with open(os.path.join(d, "2x-Compact.pth"), "wb") as f:
        f.write(b"model")
    assert up.model_files() == {
        "2x-Compact-wdn.pth": hashlib.sha256(b"wdn").hexdigest(),
        "2x-Compact.pth": hashlib.sha256(b"model").hexdigest(),
    }


def test_a_plugins_reported_model_sha256_stands_for_its_files(d, monkeypatch):
    up = plugin(d, monkeypatch)
    with open(os.path.join(d, "2x-Compact.pth"), "wb") as f:
        f.write(b"model")
    assert up.model_files()
    ctx = {
        "tool": "t",
        "scale": 2,
        "text_scale": 0,
        "preset": "world",
        "xbe_sha256": "x",
        "pack_sha256": "p",
        "config_path": "c",
        "config_sha256": "c",
        "scope": "none",
        "languages": [],
        "only": [],
        "upscalers": {"batcher": up},
    }
    up.reported = {"model_sha256": "ab" * 32}
    assert "model_files" not in build.record_text([], ctx)
    up.reported = {}
    assert "model_files = {" in build.record_text([], ctx)
