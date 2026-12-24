# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Child processes that each lead a process group, stopped as whole groups.

test/unit/run.py and test/fixtures/projects/prepare.py share this. A group's ID
is its leader's process ID, which the system can reuse once the leader is
reaped, so a group is only signalled while its leader is unreaped. Only
Children.reap reaps a leader, after signalling its group.
"""
import os
import select
import signal
import threading


def kill(process):
    """Stops the process group that {process} leads, falling back to {process}
    itself when macOS refuses the group while it exits."""
    if process.returncode is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        # macOS can report EPERM while a process group exits, before its
        # leader is waitable. Popen.kill would reap a leader that has exited.
        try:
            os.kill(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def await_exit(process):
    """Waits until {process} exits, and leaves it unreaped."""
    if hasattr(os, "waitid"):
        os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT)
        return
    # Python has os.waitid on macOS only since 3.13. A child that is already
    # exiting is reported at once, as an exit or as an error event.
    queue = select.kqueue()
    try:
        queue.control([select.kevent(process.pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                     select.KQ_NOTE_EXIT)], 1)
    finally:
        queue.close()


class Children:
    """The running child processes, each the leader of a process group. A
    signal is recorded and stops every group, and any started later, rather
    than raising in the middle of a launch or a cleanup. The lock keeps the
    handler, which runs on the main thread, from signalling a group while
    another thread reaps its leader; it is reentrant because the handler can
    interrupt the main thread holding it."""

    def __init__(self):
        self.signum = 0
        self.processes = []
        self.killing = False
        self.lock = threading.RLock()

    def record_signals(self):
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(signum, self.stop)

    def stop(self, signum, _frame):
        if not self.signum:
            self.signum = signum
        if self.killing:
            return
        self.killing = True
        try:
            self.kill()
        finally:
            self.killing = False

    def kill(self):
        with self.lock:
            for process in list(self.processes):
                kill(process)

    def add(self, process):
        self.processes.append(process)
        if self.signum:
            kill(process)

    def reap(self, process):
        """Stops what is left of {process}'s group, whether or not its leader
        has exited, then reaps the leader and returns its status. Once off the
        list, the leader is out of the handler's reach."""
        with self.lock:
            self.processes.remove(process)
            kill(process)
            return process.wait()

    def finish(self, process):
        """Waits for {process} to exit, then reaps it. Its group ends with it,
        so a signal at any point finds no descendant that it can't reach."""
        await_exit(process)
        return self.reap(process)

    def close(self):
        """Stops and reaps the children that are left."""
        for process in list(self.processes):
            self.reap(process)
