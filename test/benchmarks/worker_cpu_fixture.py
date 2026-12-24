# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Worker placement tests inject kernel observations and the helper's wire report."""
import collections
import contextlib
import sys
from unittest import mock

# Every worker's start time in clock ticks, unless a test says otherwise.
START = 4321


def fake_mover(bench, *outputs):
    mover = bench.WorkerCpu.__new__(bench.WorkerCpu)
    mover.cpu, mover.moves, mover.late, mover.end_cpu = 14, collections.defaultdict(list), {}, {}
    mover.info = {"requested": 14, "sessions": 0, "workers_moved": 0, "moved_at_end": 0, "problems": []}
    lines = iter(outputs)
    mover.lines = lambda: next(lines, [])
    mover.close = lambda: None
    return mover


@contextlib.contextmanager
def worker_capture(bench, script, output, final_cpu, cpu_before_move_ns, *args):
    mover = fake_mover(bench, [], [f"moved 5 7 {START} 1 {cpu_before_move_ns} {cpu_before_move_ns}"])
    affinity = {"effective": [12]}
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(sys, "argv", [script, "--smoke", "--cpu", "12",
                                                            "--worker-cpu", "14", "--output", str(output), *args]))
        for obj, name, value in (
                (bench, "worker_cpu_problem", None), (bench, "pin_cpu", affinity),
                (bench, "WorkerCpu", mover), (bench, "binary_info", {}), (bench.corpus, "git_revision", "revision"),
                (bench, "process_tree", {5: ("server", 1, 1), 7: ("worker", 1, 1)}),
                (bench.worker_affinity, "start_ticks", START),
                (bench.worker_affinity, "cpu_time_ns", cpu_before_move_ns),
                (bench, "logs", "BENCH server 1 worker_pid 7\n")):
            stack.enter_context(mock.patch.object(obj, name, return_value=value))
        stack.enter_context(mock.patch.object(bench, "allowed_cpus", side_effect={5: [12], 7: [final_cpu]}.get))
        yield
