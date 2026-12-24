#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Move every analysis worker that a benchmark client's servers start onto one CPU.

The benchmark scripts start this helper for --worker-cpu (#643).

    bench-worker-cpu.py CLIENT_PID CPU SERVER_EXE [...]

The helper pins itself to CPU, lowers its priority to nice 19, and polls
about every millisecond. Each poll finds the client's children with the given
server executables in /proc, then reads each server's children (its
workers) from /proc/SERVER/task/*/children. It moves every thread of each new
worker onto CPU with sched_setaffinity, so that a replacement worker after a
crash, a restart, or a retirement moves too. A worker is its PID and its
start time (START, /proc/WORKER/stat field 22, in clock ticks after boot),
so that a later worker that reuses an earlier one's PID is another worker.
It writes `ready CPUS` once pinned, then one line per worker:

    moved SERVER WORKER START THREADS CPU_BEFORE_MOVE_NS CPU_AT_MOVE_NS
    gone SERVER WORKER START  (it exited before any thread could move)
    failed SERVER WORKER START ERROR

START is `-` in a `gone` line when the worker exited before its start time
could be read and the helper has no retained report for that PID from the
same server. If the helper reads a different start time after moving the
threads, it reports failure for the original start time. CPU_AT_MOVE_NS is
the raw /proc/WORKER/schedstat accounted CPU time read just before moving
the main thread; CPU_BEFORE_MOVE_NS adds elapsed wall time for involuntary
switches (see cpu_before_move_ns and cpu_at_move_ns in docs/benchmarks.md).

It exits when its standard input closes, which happens when the client
closes it or exits. It runs on the worker's CPU, never the client's, and
outside the client process, so that it takes no time from the client and
the server and holds no lock in the client.

See cpu_before_move_ns in docs/benchmarks.md#run for the timing estimate.
"""
import os
import resource
import select
import sys
import time

INTERVAL_S = 0.001
NICE = 19


def read_text(path):
    with open(path) as file:
        return file.read()


def cpu_time_ns(pid, read=read_text):
    try:
        return int(read(f"/proc/{pid}/schedstat").split(maxsplit=1)[0])
    except (OSError, IndexError, ValueError):
        return None


def start_ticks(pid, parent, read=read_text):
    """{pid}'s start time in clock ticks after boot while it is {parent}'s child; else None.

    The command name, field 2, can hold spaces and parentheses, so the fields
    are counted after its last `)`: the parent is field 4 and the start time
    field 22. None means {pid} has exited, or its PID now names another
    process.
    """
    try:
        fields = read(f"/proc/{pid}/stat").rpartition(")")[2].split()
        return int(fields[19]) if int(fields[1]) == parent else None
    except (OSError, IndexError, ValueError):
        return None


def involuntary_switches():
    return resource.getrusage(resource.RUSAGE_THREAD).ru_nivcsw


def read_children(pid, listdir=os.listdir, read=read_text):
    """The direct children of {pid} from every thread's children file; none if it has gone."""
    try:
        tasks = listdir(f"/proc/{pid}/task")
    except OSError:
        return []
    children = []
    for task in tasks:
        try:
            children += [int(child) for child in read(f"/proc/{pid}/task/{task}/children").split()]
        except (OSError, ValueError):
            pass  # That thread exited.
    return children


class Mover:
    def __init__(self, client, cpu, executables, own=None, children=read_children, listdir=os.listdir,
                 setaffinity=getattr(os, "sched_setaffinity", None), write=None,
                 readlink=os.readlink, cpu_time=cpu_time_ns, start=start_ticks,
                 preemptions=involuntary_switches, clock=time.monotonic_ns):
        self.client, self.cpu, self.own = client, cpu, os.getpid() if own is None else own
        self.executables = set(executables)
        self.children, self.listdir, self.setaffinity = children, listdir, setaffinity
        self.readlink, self.cpu_time, self.start = readlink, cpu_time, start
        self.preemptions, self.clock = preemptions, clock
        self.write = write or (lambda line: (sys.stdout.write(line + "\n"), sys.stdout.flush()))
        # (Server PID, worker PID, start time) of each server's current workers
        # already handled. A later process that reuses a worker PID has another
        # start time, so it is moved too, even if no poll saw the PID free.
        self.done = set()

    def poll(self):
        live = set()
        for server in self.children(self.client):
            if server == self.own:
                continue
            try:
                if self.readlink(f"/proc/{server}/exe") not in self.executables:
                    continue
            except OSError:
                continue
            for worker in self.children(server):
                start = self.start(worker, server)
                if start is None:
                    # A stale listing and a replacement that already exited look
                    # the same without a start time, so credit the earlier report.
                    previous = {key for key in self.done if key[0] == server and key[1] == worker}
                    if previous:
                        live.update(previous)
                        continue
                key = (server, worker, start)
                live.add(key)
                if key not in self.done:
                    self.done.add(key)
                    self.write(self.move(server, worker, start) if start is not None else f"gone {server} {worker} -")
        self.done &= live

    def move(self, server, worker, start):
        """Move every thread of {worker}, including threads it starts meanwhile."""
        handled, moved, cpu_before_move, cpu_at_move = set(), 0, None, None
        while True:
            try:
                tasks = {int(task) for task in self.listdir(f"/proc/{worker}/task")} - handled
            except OSError:
                tasks = set()
            if not tasks:
                break
            for task in sorted(tasks):
                if task == worker:
                    started_ns = self.clock()
                    switches_before = self.preemptions()
                    cpu_before_move = self.cpu_time(worker)
                    cpu_at_move = cpu_before_move
                try:
                    self.setaffinity(task, {self.cpu})
                except ProcessLookupError:
                    pass  # That thread exited.
                except OSError as error:
                    return f"failed {server} {worker} {start} {error.strerror or error}".replace("\n", " ")
                else:
                    moved += 1
                if task == worker:
                    switches_after = self.preemptions()
                    elapsed_ns = self.clock() - started_ns
                    if switches_after != switches_before and cpu_before_move is not None:
                        cpu_before_move += elapsed_ns
                handled.add(task)
        current_start = self.start(worker, server)
        if current_start is not None and current_start != start:
            return f"failed {server} {worker} {start} worker PID reused during the move"
        if not moved:
            return f"gone {server} {worker} {start}"
        if cpu_before_move is None:
            return f"failed {server} {worker} {start} could not read worker CPU time before moving its main thread"
        return f"moved {server} {worker} {start} {moved} {cpu_before_move} {cpu_at_move}"


def main():
    client, cpu = int(sys.argv[1]), int(sys.argv[2])
    os.sched_setaffinity(0, {cpu})
    os.nice(NICE)
    mover = Mover(client, cpu, sys.argv[3:])
    mover.write("ready " + ",".join(map(str, sorted(os.sched_getaffinity(0)))))
    while True:
        mover.poll()
        ready, _, _ = select.select([sys.stdin], [], [], INTERVAL_S)
        if ready and not os.read(sys.stdin.fileno(), 4096):
            return


if __name__ == "__main__":
    main()
