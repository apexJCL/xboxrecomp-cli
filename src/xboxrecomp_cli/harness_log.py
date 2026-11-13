"""The log keys every harness run gives the game (logging-switch D6, D8).

The toolkit's info level prints every line the checks read; xbox_kernel.log
is what run_game.sh pulls and benchdb ingests (kept with no end date); and
the session log gets no size cap, since the player default would cut a flip
or pacing trace after 7-15 minutes. A player's default level becomes quiet;
a toolkit older than these keys ignores them, so its runs are unchanged.
Shared by the bench, golden run and play, hud-map, report replay and
bench-matrix.
"""

HARNESS_LOG = (
    ("RECOMP_LOG", "info"),
    ("RECOMP_LOG_KERNEL_FILE", "1"),
    ("RECOMP_LOG_MAX_MB", "0"),
)


def harness_log(env):
    """env with HARNESS_LOG's keys where the scenario, BENCH_ENV or the
    VAR=val arguments set none."""
    for k, v in HARNESS_LOG:
        env.setdefault(k, v)
    return env
