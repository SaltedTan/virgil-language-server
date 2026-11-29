#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Move every analysis worker that a benchmark client's servers start onto one CPU.

The benchmark scripts start this helper for --worker-cpu (#643); see
docs/benchmarks.md#run. Usage: bench-worker-cpu.py CLIENT_PID CPU SERVER_EXE [...]

The helper pins itself to CPU, lowers its priority to nice 19, and polls
about every millisecond. Each poll finds the client's children with the given
server executables in /proc, then reads each server's children (its
workers) from /proc/SERVER/task/*/children. It moves every thread of each new
worker onto CPU with sched_setaffinity, so that a replacement worker after a
crash, a restart, or a retirement moves too. It writes `ready CPUS` once
pinned, then one line per worker:

    moved SERVER WORKER THREADS CPU_BEFORE_MOVE_NS (see below)
    gone SERVER WORKER        (it exited before any thread could move)
    failed SERVER WORKER ERROR

It exits when its standard input closes, which happens when the client
closes it or exits. It runs on the worker's CPU, never the client's, and
outside the client process, so that it takes no time from the client and
the server and holds no lock in the client.

CPU_BEFORE_MOVE_NS starts with the main thread's accounted CPU time from
/proc/PID/schedstat, read just before the helper moves it. Normal scheduler
tick accounting can lag by up to one tick for a running thread. On the
reference host, CONFIG_HZ=1000 and no CPUs use nohz_full, so this lag can make
the 5 ms check miss a late move by up to 1 ms.

If the helper's involuntary context-switch count increases across the read
and move, the helper adds the elapsed wall time spanning the CPU read and
affinity call to cover possible pre-migration CPU time. An involuntary switch
just after sched_setaffinity returns and before the second count also
triggers this adjustment. It then includes the syscall's wait, during which
the worker can already be running on the destination CPU for about 3 ms. The
added time can only make the check stricter and can cause a timely move to
fail.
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
                 readlink=os.readlink, cpu_time=cpu_time_ns,
                 preemptions=involuntary_switches, clock=time.monotonic_ns):
        self.client, self.cpu, self.own = client, cpu, os.getpid() if own is None else own
        self.executables = set(executables)
        self.children, self.listdir, self.setaffinity = children, listdir, setaffinity
        self.readlink, self.cpu_time = readlink, cpu_time
        self.preemptions, self.clock = preemptions, clock
        self.write = write or (lambda line: (sys.stdout.write(line + "\n"), sys.stdout.flush()))
        # Workers already handled, among the servers' current children. A
        # worker leaves the set once it is no longer a child, so that a later
        # process that reuses its PID is moved too.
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
                live.add(worker)
                if worker not in self.done:
                    self.done.add(worker)
                    self.write(self.move(server, worker))
        self.done &= live

    def move(self, server, worker):
        """Move every thread of {worker}, including threads it starts meanwhile."""
        handled, moved, cpu_before_move = set(), 0, None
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
                try:
                    self.setaffinity(task, {self.cpu})
                except ProcessLookupError:
                    pass  # That thread exited.
                except OSError as error:
                    return f"failed {server} {worker} {error.strerror or error}".replace("\n", " ")
                else:
                    moved += 1
                if task == worker:
                    switches_after = self.preemptions()
                    elapsed_ns = self.clock() - started_ns
                    if switches_after != switches_before and cpu_before_move is not None:
                        cpu_before_move += elapsed_ns
                handled.add(task)
        if not moved:
            return f"gone {server} {worker}"
        if cpu_before_move is None:
            return f"failed {server} {worker} could not read worker CPU time before moving its main thread"
        return f"moved {server} {worker} {moved} {cpu_before_move}"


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
