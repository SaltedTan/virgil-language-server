#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Check test/unit/run.py with a stand-in for the unit-test executable.

Each test copies run.py, process_groups.py, and the project fixtures,
prepare.py among them, into a temporary tree whose test/unit registers two groups, Alpha (two tests) and
Beta (one), so the runner scans those instead of the real sources. Tests run
one group at a time unless they say otherwise.
"""
from contextlib import ExitStack
import errno
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

DIR = Path(__file__).resolve().parent
PROJECTS = DIR.parent / "fixtures" / "projects"
RESTRICTED = ["unreadable-directories/blocked", "ignored-entries/build"]
SOURCES = {
    "AlphaTest.v3": 'def T = UnitShards.register;\ndef x = [\n\tT("Alpha:one", one),\n\tT("Alpha:two", two)\n];\n',
    "BetaTest.v3": 'def y = UnitShards.register("Beta:one", one);\n',
}
# Stands in for a unit-test executable. Asked for every test ("*"), it prints
# the count and then waits, as the real one runs its first test. Asked for a
# group, it logs, in one line, the modes of the restricted directories next to
# it, the group, its process, and its directory, then runs what ALPHA or BETA
# says.
STAND_IN = """\
#!/bin/sh
if [ "$1" = '*' ]; then
    printf '##>%s unit tests\\n' {total}
    exec sleep 60
fi
group=${{1%:*}}
here=$(cd "$(dirname "$0")" && pwd)
line=
for directory in {restricted}; do
    line="$line$(ls -ld "$here/project-fixtures/$directory" | cut -c1-10) "
done
echo "$line$group $$ $here" >> {log}
case "$group" in
Alpha) {alpha} ;;
Beta) {beta} ;;
esac
"""
ALPHA_PASSES = "printf '##>2 unit tests\\n##+Alpha:one\\n##-ok\\n##+Alpha:two\\n##-ok\\n'"
BETA_PASSES = "printf '##>1 unit tests\\n##+Beta:one\\n##-ok\\n'"

# Runs a script, sending it signals at exact points around the first group it
# launches, once that group's grandchild has started. MOMENT is "launch", as
# Popen returns; "exited", the same once the leader has exited unreaped;
# "reaped", as soon as the leader has been reaped; or "none". A nonzero REPEAT
# also arrives around each killpg and before each fixture directory's
# restoration.
SIGNALLER = """\
import os, runpy, subprocess, sys, time
from pathlib import Path

moment, signum, repeat, grandchildren = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4])
sys.argv = sys.argv[5:]
popen, killpg, chmod = subprocess.Popen, os.killpg, Path.chmod


def until(condition):
    deadline = time.monotonic() + 30
    while not condition():
        if time.monotonic() >= deadline:
            sys.exit("the group did not reach its state")
        time.sleep(0.01)


def state(pid):
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def launch(command, **kwargs):
    child = popen(command, **kwargs)
    if moment == "none" or not str(command[-1]).endswith(":*"):
        return child
    until(lambda: grandchildren.exists() and grandchildren.read_text().endswith("\\n"))
    if moment == "reaped":
        wait = child.wait

        def reap(*args, **kwargs):
            status = wait(*args, **kwargs)
            os.kill(os.getpid(), signum)
            return status

        child.wait = reap
        return child
    if moment == "exited":
        until(lambda: state(child.pid).startswith("Z"))
    os.kill(os.getpid(), signum)
    return child


def kill_group(pid, sig):
    os.kill(os.getpid(), repeat)
    killpg(pid, sig)
    os.kill(os.getpid(), repeat)


def change_mode(path, mode, **kwargs):
    if mode == 0o700:
        os.kill(os.getpid(), repeat)
    chmod(path, mode, **kwargs)


subprocess.Popen = launch
if repeat:
    os.killpg, Path.chmod = kill_group, change_mode
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def meeting(group, other, header, tests):
    """Waits up to ten seconds for the other group to start, so that the
    group's tests pass only if both groups run at once."""
    return (f"touch {{log}}.{group}; i=0; "
            f"while [ ! -e {{log}}.{other} ] && [ $i -lt 100 ]; do sleep 0.1; i=$((i + 1)); done; "
            f"printf '{header}'; for t in {tests}; do printf '##+{group}:%s\\n' $t; "
            f"if [ -e {{log}}.{other} ]; then echo '##-ok'; else echo '##-fail (alone)'; fi; done")


class _Fixture(unittest.TestCase):
    """Shared setup and helpers; holds no tests of its own."""

    SOURCES = SOURCES

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="unit-run-")
        root = Path(self.temporary.name)
        unit = root / "test" / "unit"
        unit.mkdir(parents=True)
        shutil.copy(DIR / "run.py", unit / "run.py")
        shutil.copy(DIR.parent / "process_groups.py", root / "test" / "process_groups.py")
        for name, text in self.SOURCES.items():
            (unit / name).write_text(text, encoding="utf-8")
        shutil.copytree(PROJECTS, root / "test" / "fixtures" / "projects")
        self.run_py = unit / "run.py"
        self.prepare_py = root / "test" / "fixtures" / "projects" / "prepare.py"
        # The runner's slots need only the restricted directories, not the
        # thousands of files that the real tests read, which take most of the
        # time on macOS.
        modes, fixtures, _ = self.prepare_py.read_text(encoding="utf-8").partition("# The fixtures, about")
        self.assertTrue(fixtures, "prepare.py has no comment to cut it at")
        self.prepare_py.write_text(modes + "for relative in restricted:\n"
                                   "    (root / relative).mkdir(parents=True, exist_ok=True)\n", encoding="utf-8")
        self.build = root / "build"
        self.restricted = [self.build / "project-fixtures" / relative for relative in RESTRICTED]
        for directory in self.restricted:
            directory.mkdir(parents=True)
        self.log = root / "log"
        self.log.touch()
        self.grandchildren = root / "grandchildren"
        self.leaders = root / "leaders"
        self.executable = self.build / "unit-tests"

    def tearDown(self):
        for directory in self.build.rglob("*"):
            if directory.is_dir() and not directory.is_symlink():
                directory.chmod(0o700)
        self.temporary.cleanup()

    def stand_in(self, total=3, alpha=ALPHA_PASSES, beta=BETA_PASSES):
        log = f"'{self.log}'"
        self.executable.write_text(STAND_IN.format(
            total=total,
            restricted=" ".join(RESTRICTED),
            log=log,
            alpha=alpha.replace("{log}", log),
            beta=beta.replace("{log}", log),
        ), encoding="utf-8")
        self.executable.chmod(0o755)

    def command(self, *patterns, jobs=1, options=()):
        return [sys.executable, str(self.run_py), f"--jobs={jobs}", *options,
                str(self.build), str(self.executable), "--", *patterns]

    def run_unit_tests(self, *patterns, jobs=1, options=()):
        return subprocess.run(self.command(*patterns, jobs=jobs, options=options),
                              capture_output=True, text=True, timeout=60, check=False)

    def logged(self):
        return [line.split() for line in self.log.read_text(encoding="utf-8").splitlines()]

    def assert_restored(self):
        for directory in self.restricted:
            self.assertEqual(0o700, stat.S_IMODE(directory.stat().st_mode), directory)
        self.assertEqual(["project-fixtures", "unit-tests"], sorted(path.name for path in self.build.iterdir()))

    def leads_grandchild(self, exits=False):
        """Shell commands for a group's leader that start a grandchild and
        wait for it, or that exit at once and leave it running, detached from
        the runner's pipe so that the runner sees the group's output end."""
        return (f"echo $$ >> '{self.leaders}'; sleep 60 {'>/dev/null 2>&1 ' if exits else ''}& "
                f"echo $! >> '{self.grandchildren}'{'' if exits else '; wait'}")

    def signaller(self, command, moment, signum=0, repeat=0):
        """{command}, a Python script's, run through SIGNALLER."""
        return [sys.executable, "-c", SIGNALLER, moment, str(int(signum)), str(int(repeat)),
                str(self.grandchildren), *command[1:]]

    def read_pids(self, path):
        if not path.exists():
            return []
        return [int(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def read_grandchildren(self):
        return self.read_pids(self.grandchildren)

    def wait_for_grandchildren(self, count, process, timeout=30):
        deadline = time.monotonic() + timeout
        while True:
            pids = self.read_grandchildren()
            if len(pids) >= count:
                return pids
            if process.poll() is not None:
                self.fail(f"the runner exited with {process.returncode} after starting "
                          f"{len(pids)} of {count} grandchildren")
            if time.monotonic() >= deadline:
                self.fail(f"only {len(pids)} of {count} grandchildren started")
            time.sleep(0.05)

    def process_running(self, pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return False  # another user's process has taken the ID
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                               capture_output=True, text=True, check=False).stdout.strip()
        return bool(state) and not state.startswith("Z")

    def assert_stopped(self, pids, stopped, timeout=5):
        """Waits for {pids} to stop, adding each to {stopped} once it has."""
        deadline = time.monotonic() + timeout
        while True:
            stopped.update(pid for pid in pids if pid not in stopped and not self.process_running(pid))
            remaining = [pid for pid in pids if pid not in stopped]
            if not remaining:
                return
            if time.monotonic() >= deadline:
                self.fail(f"processes outlived the runner: {remaining}")
            time.sleep(0.05)

    def check_grandchildren(self, command, expected, status, signum=None):
        """Runs {command}, sending it {signum}, if any, once {expected}
        grandchildren have started, and checks its exit status and that it
        left no leader or grandchild running."""
        self.grandchildren.unlink(missing_ok=True)
        self.leaders.unlink(missing_ok=True)
        # Another process can take a stopped one's ID, so the cleanup only
        # signals those not seen to stop.
        stopped = set()
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            if signum is not None:
                self.wait_for_grandchildren(expected, process)
                process.send_signal(signum)
            self.assertEqual(status, process.wait(timeout=10 if signum is not None else 40))
            pids = self.read_grandchildren()
            self.assertEqual(expected, len(pids))
            self.assert_stopped(pids + self.read_pids(self.leaders), stopped)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            for pid in self.read_pids(self.leaders) + self.read_grandchildren():
                if pid not in stopped and self.process_running(pid):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    def cancel_with_grandchildren(self, command, expected, signum):
        self.check_grandchildren(command, expected, 128 + signum, signum)

    def check_signals_around_a_group(self, command, install):
        """Checks {command} with signals at each point of SIGNALLER.
        {install} writes the stand-ins, given their leaders' commands."""
        for moment in ("launch", "exited", "reaped"):
            for signum in (signal.SIGTERM, signal.SIGINT):
                with self.subTest(moment=moment, signal=signum):
                    install(self.leads_grandchild(exits=moment != "launch"))
                    self.check_grandchildren(self.signaller(command, moment, signum), 1, 128 + signum)
                    self.assert_restored()


class RunTest(_Fixture):
    def test_each_group_runs_restricted_in_its_own_process(self):
        self.stand_in()
        result = self.run_unit_tests()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        runs = self.logged()
        self.assertEqual(["Alpha", "Beta"], [run[2] for run in runs])
        self.assertNotEqual(runs[0][3], runs[1][3], "one process for each group")
        for run in runs:
            self.assertEqual(["d---------", "d---------"], run[:2])
            self.assertEqual(str(self.build), run[4])
        self.assertIn("slowest 3 unit tests:", result.stdout)
        self.assertIn("unit tests: 3 passed, 0 failed, in 2 groups, 1 at once", result.stdout)
        self.assert_restored()

    def test_groups_run_at_once_in_slots_of_their_own(self):
        self.stand_in(alpha=meeting("Alpha", "Beta", "##>2 unit tests\\n", "one two"),
                      beta=meeting("Beta", "Alpha", "##>1 unit tests\\n", "one"))
        result = self.run_unit_tests(jobs=2)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        runs = {run[2]: run for run in self.logged()}
        self.assertEqual({"Alpha", "Beta"}, set(runs))
        self.assertEqual({str(self.build), str(self.build / "unit-slots" / "1")}, {run[4] for run in runs.values()})
        for run in runs.values():
            self.assertEqual(["d---------", "d---------"], run[:2])
        self.assertIn("unit tests: 3 passed, 0 failed, in 2 groups, 2 at once", result.stdout)
        # A group's output is printed whole, not interleaved with the other's.
        lines = [line for line in result.stdout.splitlines() if line.startswith("##")]
        alpha = lines.index("##>2 unit tests")
        self.assertEqual(["##+Alpha:one", "##-ok", "##+Alpha:two", "##-ok"], lines[alpha + 1:alpha + 5])
        self.assert_restored()

    def test_slots_an_interrupted_run_left_are_removed(self):
        stale = self.build / "unit-slots" / "1" / "project-fixtures" / RESTRICTED[0]
        stale.mkdir(parents=True)
        stale.chmod(0)
        self.stand_in()
        result = self.run_unit_tests(jobs=2)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assert_restored()

    def test_slot_executables_and_workers_have_distinct_inodes(self):
        self.stand_in()
        worker = self.build / "virgil-lsp-worker"
        worker.write_text("worker", encoding="utf-8")
        worker.chmod(0o755)
        stall = self.build / "stall" / worker.name
        stall.parent.mkdir()
        stall.write_text("stall worker", encoding="utf-8")
        stall.chmod(0o755)
        runner = runpy.run_path(str(self.run_py))
        try:
            executables = runner["slots"](str(self.build), [str(self.executable)], 3)
            for name in (self.executable.name, worker.name, "stall/" + worker.name):
                files = [Path(executable[0]).parent / name for executable in executables]
                for index, copy in enumerate(files[1:], 1):
                    self.assertEqual(files[0].read_bytes(), copy.read_bytes())
                    self.assertEqual(stat.S_IMODE(files[0].stat().st_mode), stat.S_IMODE(copy.stat().st_mode))
                    for other in files[:index]:
                        self.assertFalse(os.path.samefile(copy, other), (copy, other))
        finally:
            runner["remove_slots"](str(self.build))
            worker.unlink()
            shutil.rmtree(stall.parent)
        self.assertFalse((self.build / "unit-slots").exists())

    def test_count_probe_uses_a_distinct_executable_inode(self):
        self.stand_in()
        runner = runpy.run_path(str(self.run_py))
        children = runner["Children"]()
        popen = subprocess.Popen
        probes = []

        def launch(command, **kwargs):
            probes.append(Path(command[0]))
            self.assertFalse(os.path.samefile(self.executable, command[0]))
            return popen(command, **kwargs)

        with patch.object(subprocess, "Popen", side_effect=launch):
            self.assertEqual(3, runner["total"](str(self.build), str(self.executable), children))
        self.assertEqual(1, len(probes))
        self.assertFalse(probes[0].parent.exists())
        self.assertEqual([], children.processes)

    def test_parallel_groups_keep_stdout_and_stderr_together(self):
        self.stand_in(
            alpha="echo '##stderr Alpha' >&2; " + meeting("Alpha", "Beta", "##>2 unit tests\\n", "one two"),
            beta="echo '##stderr Beta' >&2; " + meeting("Beta", "Alpha", "##>1 unit tests\\n", "one"),
        )
        result = subprocess.run(self.command(jobs=2), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, timeout=60, check=False)
        self.assertEqual(0, result.returncode, result.stdout)
        lines = [line for line in result.stdout.splitlines() if line.startswith("##")]
        alpha = ["##>2 unit tests", "##+Alpha:one", "##-ok", "##+Alpha:two", "##-ok", "##stderr Alpha"]
        beta = ["##>1 unit tests", "##+Beta:one", "##-ok", "##stderr Beta"]
        self.assertIn(lines, [alpha + beta, beta + alpha])
        self.assert_restored()

    def test_stale_fixture_symlink_does_not_restore_outside_slots(self):
        outside = self.build.parent / "outside-fixtures"
        restricted = [outside / relative for relative in RESTRICTED]
        for directory in restricted:
            directory.mkdir(parents=True)
            directory.chmod(0)
        stale = self.build / "unit-slots" / "stale"
        stale.mkdir(parents=True)
        (stale / "project-fixtures").symlink_to(outside, target_is_directory=True)
        # Also cover a real fixture root with a link below it. The other
        # restricted directory in each slot still needs restoring.
        for linked, real in (RESTRICTED, reversed(RESTRICTED)):
            fixtures = stale.parent / Path(linked).name / "project-fixtures"
            (fixtures / real).mkdir(parents=True)
            (fixtures / real).chmod(0)
            (fixtures / linked).parent.symlink_to((outside / linked).parent, target_is_directory=True)
        self.stand_in()
        try:
            result = self.run_unit_tests(jobs=2)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            for directory in restricted:
                self.assertEqual(0, stat.S_IMODE(directory.stat().st_mode), directory)
            self.assert_restored()
        finally:
            for directory in restricted:
                directory.chmod(0o700)

    def test_restrict_refuses_a_link_in_the_fixture_path(self):
        directory = self.restricted[0]
        outside = self.build.parent / "outside"
        directory.parent.rename(outside)
        directory.parent.symlink_to(outside, target_is_directory=True)
        target = outside / directory.name
        target.chmod(0o755)
        result = subprocess.run([sys.executable, self.prepare_py, self.build, "--restrict"],
                                capture_output=True, text=True, timeout=10)
        self.assertNotEqual(0, result.returncode, result.stderr)
        self.assertEqual(0o755, stat.S_IMODE(target.stat().st_mode))

    def test_preparation_failures_reap_every_launched_child(self):
        runner = runpy.run_path(str(self.run_py))
        popen = subprocess.Popen
        for failure in ("exit", "launch"):
            with self.subTest(failure=failure):
                children = []

                def launch(command, **kwargs):
                    if failure == "launch" and len(children) == 2:
                        raise OSError(errno.EAGAIN, "cannot launch preparer")
                    code = ("raise SystemExit(1)" if failure == "exit" and not children else
                            "from pathlib import Path; import sys; Path(sys.argv[1], 'ready').touch()")
                    child = popen([sys.executable, "-c", code, command[-1]], **kwargs)
                    children.append(child)
                    return child

                try:
                    with patch.object(subprocess, "Popen", side_effect=launch):
                        with self.assertRaisesRegex(SystemExit, "preparing the slots' fixtures failed"):
                            runner["slots"](str(self.build), [str(self.executable)], 4)
                    self.assertEqual(3 if failure == "exit" else 2, len(children))
                    for index, child in enumerate(children, 1):
                        self.assertIsNotNone(child.returncode)
                        with self.assertRaises(ChildProcessError):
                            os.waitpid(child.pid, os.WNOHANG)
                        if failure != "exit" or index != 1:
                            self.assertTrue((self.build / "unit-slots" / str(index) / "ready").exists())
                finally:
                    for child in children:
                        child.kill()
                        child.wait()
                    shutil.rmtree(self.build / "unit-slots")

    def test_failing_test_fails_the_run(self):
        self.stand_in(beta="printf '##>1 unit tests\\n##+Beta:one\\n##-fail (boom)\\n'; exit 1")
        result = self.run_unit_tests()
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn("unit tests: 2 passed, 1 failed", result.stdout)
        self.assertIn("FAIL: Beta:one", result.stdout)
        self.assert_restored()

    def test_relative_build_runs_groups(self):
        self.stand_in()
        result = subprocess.run([sys.executable, str(self.run_py), "--jobs=2", "build", "build/unit-tests"],
                                cwd=self.build.parent, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(["Alpha", "Beta"], sorted(run[2] for run in self.logged()))
        self.assert_restored()

    def test_crash_before_the_last_test_fails_the_run(self):
        self.stand_in(total=4, beta="printf '##>2 unit tests\\n##+Beta:one\\n##-ok\\n##+Beta:two\\n'; kill -KILL $$")
        result = self.run_unit_tests()
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn("error: Beta: 1 of 2 tests did not finish (exit status -9)", result.stdout)
        self.assert_restored()

    def test_tests_outside_the_scanned_groups_fail_the_run(self):
        self.stand_in(total=4)
        result = self.run_unit_tests()
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn("unit-tests has 4 tests, but the scan of test/unit finds 3 in its groups", result.stdout)
        self.assertIn("the shards hold 4 tests together, but the scan of test/unit finds 3", result.stdout)
        self.assert_restored()

    def test_patterns_run_once_restricted_with_the_status(self):
        self.stand_in(beta="printf '##>1 unit tests\\n##+Beta:one\\n##-fail (boom)\\n'; exit 3")
        result = self.run_unit_tests("Beta:*")
        self.assertEqual(3, result.returncode, result.stdout + result.stderr)
        runs = self.logged()
        self.assertEqual([["d---------", "d---------", "Beta"]], [run[:3] for run in runs])
        self.assertNotIn("slowest", result.stdout)
        self.assert_restored()

    def test_termination_stops_grandchildren_in_grouped_runs(self):
        hanging = self.leads_grandchild()
        for jobs in (1, 2):
            for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                with self.subTest(jobs=jobs, signal=signum):
                    self.stand_in(alpha=hanging, beta=hanging)
                    self.cancel_with_grandchildren(self.command(jobs=jobs), jobs, signum)
                    self.assert_restored()

    def test_termination_stops_grandchildren_in_a_single_shard_run(self):
        hanging = self.leads_grandchild()
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(signal=signum):
                self.stand_in(alpha=hanging)
                self.cancel_with_grandchildren(self.command("Alpha:*"), 1, signum)
                self.assert_restored()

    def prepare_command(self):
        return [sys.executable, str(self.prepare_py), str(self.build), "--run", str(self.executable), "Alpha:*"]

    def test_signals_around_a_group_stop_its_grandchildren(self):
        self.check_signals_around_a_group(self.command(), lambda leader: self.stand_in(alpha=leader))

    def test_signals_around_a_single_shard_run_stop_its_grandchildren(self):
        self.check_signals_around_a_group(self.prepare_command(), lambda leader: self.stand_in(alpha=leader))

    def test_repeated_signals_do_not_interrupt_a_single_shard_cleanup(self):
        self.stand_in(alpha=self.leads_grandchild())
        signals = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
        for signum, repeat in zip(signals, signals[1:] + signals[:1]):
            with self.subTest(signal=signum, repeat=repeat):
                command = self.signaller(self.prepare_command(), "none", repeat=repeat)
                self.cancel_with_grandchildren(command, 1, signum)
                self.assert_restored()

    def test_a_single_shard_run_ends_its_group_with_its_leader(self):
        for status in (0, 3):
            with self.subTest(status=status):
                self.stand_in(alpha=f"{self.leads_grandchild(exits=True)}; exit {status}")
                self.check_grandchildren(self.prepare_command(), 1, status)
                self.assert_restored()

    def test_a_signal_during_the_handshake_capture_stops_the_worker(self):
        # The worker sends no handshake, so the capture would wait 30 seconds.
        self.stand_in()
        worker = self.build / "virgil-lsp-worker"
        worker.write_text(f"#!/bin/sh\necho $$ >> '{self.grandchildren}'\nexec sleep 60\n", encoding="utf-8")
        worker.chmod(0o755)
        try:
            for signum in (signal.SIGTERM, signal.SIGINT):
                with self.subTest(signal=signum):
                    self.cancel_with_grandchildren(self.prepare_command(), 1, signum)
                    self.assertEqual([], self.logged())
        finally:
            worker.unlink()
        self.assert_restored()

    def test_signals_during_cleanup_wait_for_restoration(self):
        prepare = self.run_py.parent.parent / "fixtures" / "projects" / "prepare.py"
        prepare.rename(prepare.with_name("real_prepare.py"))
        prepare.write_text(
            "import runpy, sys\n"
            "from pathlib import Path\n"
            "if sys.argv[2] == '--cleanup':\n"
            "    print('cleanup-ready', flush=True)\n"
            "    sys.stdin.readline()\n"
            "runpy.run_path(str(Path(__file__).with_name('real_prepare.py')), run_name='__main__')\n",
            encoding="utf-8",
        )
        for stopping_group in (False, True):
            for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                with self.subTest(stopping_group=stopping_group, signal=signum):
                    self.log.write_text("", encoding="utf-8")
                    self.stand_in(beta="printf '##>1 unit tests\\n##+Beta:one\\n'; exec sleep 60"
                                  if stopping_group else BETA_PASSES)
                    process = subprocess.Popen(
                        self.command(),
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                        start_new_session=True,
                    )
                    try:
                        for line in process.stdout:
                            if stopping_group and line.startswith("##+Beta:one"):
                                process.send_signal(signal.SIGTERM)
                            if line.strip() == "cleanup-ready":
                                break
                        else:
                            self.fail("runner exited before cleanup")
                        for directory in self.restricted:
                            self.assertEqual(0, stat.S_IMODE(directory.stat().st_mode))
                        if stopping_group:
                            with self.assertRaises(ProcessLookupError):
                                os.kill(int(self.logged()[-1][3]), 0)
                        os.killpg(process.pid, signum)
                        with self.assertRaises(subprocess.TimeoutExpired):
                            process.wait(timeout=0.1)
                        output, error = process.communicate(input="\n", timeout=10)
                        first_signal = signal.SIGTERM if stopping_group else signum
                        self.assertEqual(128 + first_signal, process.returncode, output + error)
                        self.assert_restored()
                    finally:
                        if process.poll() is None:
                            process.kill()
                        process.communicate(timeout=10)

    def test_signals_at_launch_and_probe_reaping_leave_no_children(self):
        runner = runpy.run_path(str(self.run_py))
        popen, killpg = subprocess.Popen, os.killpg
        handlers = {signum: signal.getsignal(signum)
                    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
        try:
            for boundary in ("group-launch", "probe-launch", "probe-reap", "probe-exiting", "probe-exited",
                             "restrict-launch"):
                for signum in handlers:
                    with self.subTest(boundary=boundary, signal=signum):
                        for relative in RESTRICTED:
                            stale = self.build / "unit-slots" / "1" / "project-fixtures" / relative
                            stale.mkdir(parents=True)
                            stale.chmod(0)
                        self.stand_in()
                        children = []

                        def launch(command, **kwargs):
                            child = popen(command, **kwargs)
                            target = {"group-launch": "Alpha:*", "restrict-launch": "--restrict"}.get(boundary, "*")
                            if command[-1] == target:
                                children.append(child)
                                if boundary == "probe-exiting":
                                    # The group can disappear before waitpid reports the child's exit.
                                    patches.enter_context(patch.object(child, "poll", return_value=None))
                                if boundary != "probe-reap":
                                    os.kill(os.getpid(), signum)
                            return child

                        def kill_group(pid, sig):
                            if boundary in ("probe-exiting", "probe-exited"):
                                if boundary == "probe-exited":
                                    os.kill(children[0].pid, signal.SIGKILL)
                                    sys.modules[runner["Children"].__module__].await_exit(children[0])
                                # macOS can report EPERM for an exited process group.
                                raise PermissionError(errno.EPERM, os.strerror(errno.EPERM))
                            killpg(pid, sig)
                            if boundary == "probe-reap":
                                os.kill(os.getpid(), signum)

                        try:
                            with ExitStack() as patches, \
                                    patch.object(subprocess, "Popen", side_effect=launch), \
                                    patch.object(os, "killpg", side_effect=kill_group):
                                status = runner["main"](1, str(self.build), [str(self.executable)], [])
                            self.assertEqual(128 + signum, status)
                            self.assertEqual(1, len(children))
                            with self.assertRaises(ChildProcessError):
                                os.waitpid(children[0].pid, os.WNOHANG)
                            self.assert_restored()
                        finally:
                            for child in children:
                                child.kill()
                                child.wait()
                                if child.stdout is not None:
                                    child.stdout.close()
        finally:
            for signum, handler in handlers.items():
                signal.signal(signum, handler)

    def test_probe_cleanup_stops_the_probe_directly_when_killpg_is_refused(self):
        # macOS can report EPERM for the count probe's group while the probe
        # itself runs: 40169702035 saw the runner raise that permission error
        # instead of stopping the probe. The runner stops the probe directly,
        # then reaps it, so no child outlives the count.
        runner = runpy.run_path(str(self.run_py))
        self.stand_in()
        children = runner["Children"]()
        popen = subprocess.Popen
        probes = []

        def launch(command, **kwargs):
            child = popen(command, **kwargs)
            probes.append(child)
            return child

        def refuse(pid, sig):
            raise PermissionError(errno.EPERM, os.strerror(errno.EPERM))

        try:
            with patch.object(subprocess, "Popen", side_effect=launch), \
                    patch.object(os, "killpg", side_effect=refuse):
                self.assertEqual(3, runner["total"](str(self.build), str(self.executable), children))
            self.assertEqual(1, len(probes))
            # The probe was waiting for its 60 seconds when the group's signal
            # was refused, so its SIGKILL came from the runner, not the group.
            self.assertEqual(-signal.SIGKILL, probes[0].returncode)
            with self.assertRaises(ChildProcessError):
                os.waitpid(probes[0].pid, os.WNOHANG)
            self.assertEqual([], children.processes)
            # The count's own tree went with the probe.
            self.assertEqual(["project-fixtures", "unit-tests"],
                             sorted(path.name for path in self.build.iterdir()))
        finally:
            for probe in probes:
                probe.kill()
                if probe.stdout is not None:
                    probe.stdout.close()
                probe.wait()

    def test_a_recorded_signal_does_not_hide_a_probe_cleanup_failure(self):
        # 40261185342 saw SIGHUP as the count probe started and a probe left
        # unreaped; main discards an exception once a signal is recorded, so
        # its log doesn't say which one. This injects the likely one: the
        # probe's killpg refused with EPERM while the probe was not yet
        # waitable. The runner must still stop and reap the probe.
        runner = runpy.run_path(str(self.run_py))
        popen = subprocess.Popen
        signum = signal.SIGHUP
        handlers = {stopped: signal.getsignal(stopped)
                    for stopped in (signal.SIGTERM, signum, signal.SIGINT)}
        self.stand_in()
        modes = [stat.S_IMODE(directory.stat().st_mode) for directory in self.restricted]
        probes = []
        try:
            def launch(command, **kwargs):
                child = popen(command, **kwargs)
                probes.append(child)
                # The probe's group can exit before waitpid reports the probe.
                patches.enter_context(patch.object(child, "poll", return_value=None))
                os.kill(os.getpid(), signum)
                return child

            def refuse(pid, sig):
                raise PermissionError(errno.EPERM, os.strerror(errno.EPERM))

            try:
                with ExitStack() as patches, \
                        patch.object(subprocess, "Popen", side_effect=launch), \
                        patch.object(os, "killpg", side_effect=refuse):
                    status = runner["main"](1, str(self.build), [str(self.executable)], [])
                self.assertEqual(128 + signum, status)
                self.assertEqual(1, len(probes))
                with self.assertRaises(ChildProcessError):
                    os.waitpid(probes[0].pid, os.WNOHANG)
                self.assertEqual(-signal.SIGKILL, probes[0].returncode)
                # The count stopped before the fixtures were restricted, and
                # left them as it found them.
                self.assertEqual(modes, [stat.S_IMODE(directory.stat().st_mode) for directory in self.restricted])
                self.assertEqual(["project-fixtures", "unit-tests"],
                                 sorted(path.name for path in self.build.iterdir()))
            finally:
                for probe in probes:
                    probe.kill()
                    if probe.stdout is not None:
                        probe.stdout.close()
                    probe.wait()
        finally:
            for stopped, handler in handlers.items():
                signal.signal(stopped, handler)

    def test_signal_status_survives_preparation_and_restriction_failures(self):
        prepare = self.run_py.parent.parent / "fixtures" / "projects" / "prepare.py"
        prepare.rename(prepare.with_name("real_prepare.py"))
        self.stand_in()
        for boundary in ("preparation", "restriction"):
            for signum in (0, signal.SIGTERM):
                with self.subTest(boundary=boundary, signal=signum):
                    condition = ("len(sys.argv) == 2 and Path(sys.argv[1]).parent.name == 'unit-slots'"
                                 if boundary == "preparation" else
                                 "len(sys.argv) > 2 and sys.argv[2] == '--restrict'")
                    prepare.write_text(
                        "import os, runpy, sys\n"
                        "from pathlib import Path\n"
                        f"if {condition}:\n"
                        f"    if {int(signum)}: os.kill(os.getppid(), {int(signum)})\n"
                        "    sys.exit(1)\n"
                        "runpy.run_path(str(Path(__file__).with_name('real_prepare.py')), run_name='__main__')\n",
                        encoding="utf-8",
                    )
                    result = self.run_unit_tests(jobs=2)
                    self.assertEqual(128 + signum if signum else 1, result.returncode,
                                     result.stdout + result.stderr)
                    if not signum:
                        message = ("preparing the slots' fixtures failed" if boundary == "preparation" else
                                   "restricting the fixtures failed")
                        self.assertIn(message, result.stderr)
                    self.assertEqual([], self.logged())
                    self.assert_restored()

    def test_signals_during_reporting_override_the_result(self):
        runner = runpy.run_path(str(self.run_py))
        handlers = {signum: signal.getsignal(signum)
                    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
        self.stand_in()
        try:
            for boundary in ("\nslowest", "unit tests:"):
                for signum in handlers:
                    with self.subTest(boundary=boundary, signal=signum):
                        printed = []

                        def report(*args, **kwargs):
                            printed.append(args[0])
                            if args[0].startswith(boundary):
                                os.kill(os.getpid(), signum)

                        with patch("builtins.print", side_effect=report):
                            status = runner["main"](1, str(self.build), [str(self.executable)], [])
                        self.assertEqual(128 + signum, status)
                        self.assertTrue(any(line.startswith("unit tests: 3 passed") for line in printed))
                        self.assert_restored()
        finally:
            for signum, handler in handlers.items():
                signal.signal(signum, handler)


# Stands in for one shard's executable. Asked for every test ("*") alone, it
# prints its count and waits. Otherwise it logs its name and arguments, and
# passes those of its tests that match an argument.
SHARD_STAND_IN = """\
#!/bin/sh
export LC_ALL=C
if [ "$#" = 1 ] && [ "$1" = '*' ]; then
    printf '##>%s unit tests\\n' {total}
    exec sleep 60
fi
echo "$(basename "$0") $*" >> {log}
matched=
for t in {tests}; do
    for p in "$@"; do
        case "$t" in $p) matched="$matched $t"; break ;; esac
    done
done
n=0
for t in $matched; do n=$((n + 1)); done
printf '##>%s unit tests\\n' $n
for t in $matched; do printf '##+%s\\n##-ok\\n' "$t"; done
"""


class ShardTest(_Fixture):
    """Two shards: Alpha's bytes sum to an even number, so it is in the first,
    and Gamma's to an odd one, so it is in the second."""

    SOURCES = {
        "AlphaTest.v3": (
            'def T = UnitShards.register;\ndef x = [\n'
            '\tT(\n\t\t"Alpha:one", one),\n\tT(\n\t\t"Alpha:two", two)\n];\n'
        ),
        "GammaTest.v3": 'def y = UnitShards.register(\n\t"Gamma:one", one);\n',
    }

    def setUp(self):
        super().setUp()
        self.shards = [self.build / "unit-tests-0", self.build / "unit-tests-1"]
        self.shard_stand_ins()

    def shard_stand_ins(self, tests=("Alpha:one Alpha:two", "Gamma:one"), totals=(2, 1)):
        for executable, names, total in zip(self.shards, tests, totals):
            executable.write_text(SHARD_STAND_IN.format(total=total, tests=names, log=f"'{self.log}'"),
                                  encoding="utf-8")
            executable.chmod(0o755)

    def leading_shards(self, leader):
        for executable in self.shards:
            executable.write_text(
                "#!/bin/sh\n"
                'if [ "$#" = 1 ] && [ "$1" = "*" ]; then\n'
                "    printf '##>1 unit tests\\n'\n"
                "    exec sleep 60\n"
                "fi\n"
                f"{leader}\n",
                encoding="utf-8",
            )
            executable.chmod(0o755)

    def test_termination_stops_grandchildren_in_focused_runs(self):
        cases = [
            (("Alpha:*",), 1),
            (("Alpha:*", "Gamma:*"), 1),
        ]
        for patterns, expected in cases:
            for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                with self.subTest(patterns=patterns, signal=signum):
                    self.leading_shards(self.leads_grandchild())
                    command = [sys.executable, str(self.run_py), "--jobs=2", str(self.build),
                               *map(str, self.shards), "--", *patterns]
                    self.cancel_with_grandchildren(command, expected, signum)
                    self.assert_restored()

    def test_signals_around_a_focused_run_stop_its_grandchildren(self):
        command = [sys.executable, str(self.run_py), str(self.build), *map(str, self.shards),
                   "--", "Alpha:*", "Gamma:*"]
        self.check_signals_around_a_group(command, self.leading_shards)

    def run_shards(self, *patterns, jobs=1):
        return subprocess.run([sys.executable, str(self.run_py), f"--jobs={jobs}", str(self.build),
                               *map(str, self.shards), "--", *patterns],
                              capture_output=True, text=True, timeout=60, check=False)

    def assert_restored(self):
        for directory in self.restricted:
            self.assertEqual(0o700, stat.S_IMODE(directory.stat().st_mode), directory)
        self.assertEqual(["project-fixtures", "unit-tests-0", "unit-tests-1"],
                         sorted(path.name for path in self.build.iterdir()))

    def test_each_group_runs_in_its_shard(self):
        for jobs in (1, 2):
            with self.subTest(jobs=jobs):
                self.log.write_text("", encoding="utf-8")
                result = self.run_shards(jobs=jobs)
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertEqual([["unit-tests-0", "Alpha:*"], ["unit-tests-1", "Gamma:*"]], sorted(self.logged()))
                self.assertIn("unit tests: 3 passed, 0 failed, in 2 groups", result.stdout)
                self.assert_restored()

    def test_cleanup_failure_fails_the_run_and_preserves_earlier_errors(self):
        self.prepare_py.rename(self.prepare_py.with_name("real_prepare.py"))
        for slot, patterns, prior in (("build", (), 0), ("1", (), 0), ("build", ("Alpha:*", "Gamma:*"), 0),
                                      ("build", ("Alpha:*", "Gamma:*"), 7)):
            with self.subTest(slot=slot, patterns=patterns, prior=prior):
                # Fail after restoring permissions so removal of the slot can still succeed.
                self.prepare_py.write_text(
                    "import runpy, sys\n"
                    "from pathlib import Path\n"
                    "try:\n"
                    "    runpy.run_path(str(Path(__file__).with_name('real_prepare.py')), run_name='__main__')\n"
                    "except SystemExit as error:\n"
                    "    if sys.argv[2:] == ['--cleanup'] and error.code == 0:\n"
                    "        print('restored', Path(sys.argv[1]).name)\n"
                    f"        if Path(sys.argv[1]).name == {slot!r}: sys.exit(23)\n"
                    "    raise\n", encoding="utf-8")
                self.shard_stand_ins()
                if prior:
                    with self.shards[0].open("a") as script:
                        script.write(f"exit {prior}\n")
                result = self.run_shards(*patterns, jobs=2)
                self.assertEqual(prior or 1, result.returncode, result.stdout + result.stderr)
                self.assertIn("fixture cleanup failed", result.stderr)
                self.assertIn(f"{slot} (exit status 23)", result.stderr)
                self.assertIn("restored build", result.stdout)
                if not patterns:
                    self.assertIn("restored 1", result.stdout)
                self.assert_restored()

    def test_patterns_in_one_shard_run_once(self):
        result = self.run_shards("Alpha:one", "Al?ha:t*")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual([["unit-tests-0", "Alpha:one", "Al?ha:t*"]], self.logged())
        self.assertNotIn("unit tests:", result.stdout)
        self.assert_restored()

    def test_patterns_in_several_shards_run_in_each(self):
        result = self.run_shards("Alpha:*", "Gamma:*")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual([["unit-tests-0", "Alpha:*", "Gamma:*"], ["unit-tests-1", "Alpha:*", "Gamma:*"]],
                         self.logged())
        lines = result.stdout.splitlines()
        self.assertEqual([f"unit tests: {self.shards[0]} Alpha:* Gamma:*", "##>2 unit tests"], lines[:2])
        self.assertEqual([f"unit tests: {self.shards[1]} Alpha:* Gamma:*", "##>1 unit tests"], lines[6:8])
        self.assert_restored()

    def test_question_mark_matches_one_byte_in_a_test_name(self):
        (self.run_py.parent / "AlphaTest.v3").write_text(
            'def T = UnitShards.register;\ndef x = T("Alpha:café", one);\n', encoding="utf-8",
        )
        self.shard_stand_ins(tests=("Alpha:café", "Gamma:one"), totals=(1, 1))
        result = self.run_shards("Alpha:caf??", "Gamma:*")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual([["unit-tests-0", "Alpha:caf??", "Gamma:*"], ["unit-tests-1", "Alpha:caf??", "Gamma:*"]],
                         self.logged())
        self.assertIn("##+Alpha:café\n##-ok", result.stdout)
        self.assert_restored()

    def test_patterns_that_match_nothing_run_once(self):
        result = self.run_shards("Delta:*")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual([["unit-tests-0", "Delta:*"]], self.logged())
        self.assertEqual("##>0 unit tests\n", result.stdout)
        self.assert_restored()

    def test_consecutive_stars_match_like_one_star(self):
        stars = "*" * 64
        patterns = (f"{stars}x", f"G{stars}a:{stars}")
        result = self.run_shards(*patterns)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual([["unit-tests-1", *patterns]], self.logged())
        self.assertEqual("##>1 unit tests\n##+Gamma:one\n##-ok\n", result.stdout)
        self.assert_restored()

    def test_patterns_need_the_separator(self):
        result = subprocess.run([sys.executable, str(self.run_py), str(self.build), str(self.shards[0]), "Alpha:*"],
                                capture_output=True, text=True, timeout=60, check=False)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("'Alpha:*' is not a unit-test executable; put patterns after --", result.stderr)
        self.assertEqual([], self.logged())

    def test_a_test_registered_around_the_filter_fails_the_run(self):
        # Gamma:one, registered with UnitTests.register, is in both shards.
        self.shard_stand_ins(totals=(3, 1))
        result = self.run_shards()
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn(f"error: {self.shards[0]} has 3 tests, but the scan of test/unit finds 2 in its groups: "
                      "a test registered around the shard filter is in every shard", result.stdout)
        self.assertIn("error: the shards hold 4 tests together, but the scan of test/unit finds 3", result.stdout)
        self.assert_restored()

    def test_a_source_registering_around_the_filter_fails_the_run(self):
        (self.run_py.parent / "DeltaTest.v3").write_text(
            'def T = UnitTests.register;\ndef x = T("Delta:one", one);\n'
            'def one(t: Tester) {}\n', encoding="utf-8",
        )
        self.shard_stand_ins(tests=("Alpha:one Alpha:two Delta:one", "Gamma:one Delta:one"), totals=(3, 2))
        result = self.run_shards()
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn("error: the shards hold 5 tests together, but the scan of test/unit finds 3", result.stdout)
        self.assertIn("error: test/unit/DeltaTest.v3:1: names UnitTests.register. "
                      "Tests must register through UnitShards.register", result.stdout)
        self.assert_restored()

    def test_unrelated_calls_and_comments_do_not_count_as_registrations(self):
        (self.run_py.parent / "OtherTest.v3").write_text(
            'component Other { def register(name: string, func: Tester -> ()) {} }\n'
            'def T = Other.register; // def T = UnitShards.register;\n'
            'def x = Other.register("Gamma:extra", one);\n'
            'def y = T("Alpha:extra", one);\n'
            '// UnitTests.register("Gamma:commented", one);\n'
            '/* UnitTests.register("Gamma:commented", one); */\n'
            'def text = "UnitTests.register";\n'
            'def one(t: Tester) {}\n', encoding="utf-8",
        )
        result = self.run_shards()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("unit tests: 3 passed, 0 failed, in 2 groups", result.stdout)
        self.assert_restored()

    def test_a_test_every_shard_drops_fails_the_run(self):
        self.shard_stand_ins(tests=("Alpha:one Alpha:two", ""), totals=(2, 0))
        result = self.run_shards()
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn(f"error: Gamma: {self.shards[1]} has 0 tests in the group, but the scan of test/unit finds 1",
                      result.stdout)
        self.assertIn(f"error: {self.shards[1]} has 0 tests, but the scan of test/unit finds 1 in its groups: "
                      "the shard filter puts some in another shard or drops them", result.stdout)
        self.assertIn("error: the shards hold 2 tests together, but the scan of test/unit finds 3: "
                      "every shard drops some", result.stdout)
        self.assert_restored()

    def test_a_group_in_another_shard_fails_the_run(self):
        self.shard_stand_ins(tests=("Alpha:one Alpha:two Gamma:one", ""), totals=(3, 0))
        result = self.run_shards()
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn(f"error: Gamma: {self.shards[1]} has 0 tests in the group", result.stdout)
        self.assertIn(f"error: {self.shards[0]} has 3 tests, but the scan of test/unit finds 2", result.stdout)
        self.assertIn("error: the shards hold 3 tests together, as many as the scan finds, but not in the shards "
                      "that test/unit/run.py computes: UnitShards.shard and its shard() must agree", result.stdout)
        self.assert_restored()

    def test_swapped_groups_report_a_hash_disagreement_with_equal_shard_totals(self):
        (self.run_py.parent / "AlphaTest.v3").write_text(
            'def x = UnitShards.register("Alpha:one", one);\n', encoding="utf-8",
        )
        self.shard_stand_ins(tests=("Gamma:one", "Alpha:one"), totals=(1, 1))
        result = self.run_shards()
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        for group, executable in zip(("Alpha", "Gamma"), self.shards):
            self.assertIn(f"error: {group}: {executable} has 0 tests in the group, "
                          "but the scan of test/unit finds 1. The group may be in another shard because "
                          "UnitShards.shard and test/unit/run.py's shard() disagree", result.stdout)
        self.assert_restored()


# Stands in for a unit-test executable with one test per group. Asked for a
# group, it logs the group name (one line per group) and prints the standard
# pass pair.
SHUFFLE_STAND_IN = """\
#!/bin/sh
if [ "$1" = '*' ]; then
    printf '##>%s unit tests\\n' {total}
    exec sleep 60
fi
group=${{1%:*}}
echo "$group" >> {log}
printf '##>1 unit tests\\n##+%s:one\\n##-ok\\n' "$group"
"""


class ShuffleTest(_Fixture):
    """Replaces the Alpha/Beta fixture with eight single-test groups so that a
    shuffled order can both differ from the sorted one and match itself under
    the same seed."""

    GROUPS = ("Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel")
    SOURCES = {
        f"{name}Test.v3": f'def y = UnitShards.register("{name}:one", one);\n' for name in GROUPS
    }

    def setUp(self):
        super().setUp()
        self.install_stand_in()

    def install_stand_in(self):
        log = f"'{self.log}'"
        self.executable.write_text(SHUFFLE_STAND_IN.format(total=len(self.GROUPS), log=log),
                                   encoding="utf-8")
        self.executable.chmod(0o755)

    def order(self):
        return self.log.read_text(encoding="utf-8").splitlines()

    def test_default_run_preserves_sorted_order_and_prints_no_seed(self):
        result = self.run_unit_tests()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(sorted(self.GROUPS), self.order())
        self.assertNotIn("seed", result.stdout)
        self.assertNotIn("shuffling", result.stdout)

    def test_seed_shuffles_deterministically(self):
        first = self.run_unit_tests(options=["--seed=42"])
        self.assertEqual(0, first.returncode, first.stdout + first.stderr)
        first_order = self.order()
        self.assertNotEqual(sorted(self.GROUPS), first_order, "seed 42 must not yield sorted order")
        self.assertEqual(sorted(self.GROUPS), sorted(first_order), "every group ran once")
        self.assertIn("shuffling 8 groups with seed 42", first.stdout)
        self.assertRegex(first.stdout, r"unit tests: .+ seed 42\n")

        # Clear the log; repeat with the same seed and confirm identical order.
        self.log.write_text("", encoding="utf-8")
        second = self.run_unit_tests(options=["--seed=42"])
        self.assertEqual(0, second.returncode, second.stdout + second.stderr)
        self.assertEqual(first_order, self.order(), "seed 42 is deterministic")

        # A different seed yields a different order.
        self.log.write_text("", encoding="utf-8")
        third = self.run_unit_tests(options=["--seed=99"])
        self.assertEqual(0, third.returncode, third.stdout + third.stderr)
        self.assertNotEqual(first_order, self.order(), "seed 99 orders differently from seed 42")

    def test_shuffle_prints_seed_in_header_and_summary(self):
        result = self.run_unit_tests(options=["--shuffle"])
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(sorted(self.GROUPS), sorted(self.order()))
        header = re.search(r"unit tests: shuffling 8 groups with seed (\d+)", result.stdout)
        self.assertIsNotNone(header, result.stdout)
        seed = header.group(1)
        self.assertTrue(0 <= int(seed) < 2**32)
        summary = re.search(r"unit tests: 8 passed, 0 failed, in 8 groups, 1 at once, [\d.]+ s, seed (\d+)",
                            result.stdout)
        self.assertIsNotNone(summary, result.stdout)
        self.assertEqual(seed, summary.group(1))

    def test_shuffle_and_seed_together_fail_cleanly(self):
        for options in (["--shuffle", "--seed=42"], ["--seed=42", "--shuffle"]):
            with self.subTest(options=options):
                result = self.run_unit_tests(options=options)
                self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertIn("--shuffle and --seed cannot be used together", result.stderr)
                self.assertEqual([], self.order())

    def test_invalid_seed_fails_cleanly(self):
        for value in ("-1", "abc", ""):
            with self.subTest(value=value):
                result = self.run_unit_tests(options=[f"--seed={value}"])
                self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertIn("non-negative decimal integer", result.stderr)
                self.assertEqual([], self.order())

    def test_seed_zero_shuffles_and_prints_seed(self):
        result = self.run_unit_tests(options=["--seed=0"])
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(sorted(self.GROUPS), sorted(self.order()))
        self.assertNotEqual(sorted(self.GROUPS), self.order())
        self.assertIn("shuffling 8 groups with seed 0", result.stdout)
        self.assertRegex(result.stdout, r"unit tests: .+ seed 0\n")

    def test_unknown_option_fails_cleanly(self):
        result = self.run_unit_tests(options=["--typo"])
        self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("unknown option '--typo'", result.stderr)
        self.assertEqual([], self.order())

    def test_shuffle_or_seed_with_patterns_fails_cleanly(self):
        for option in ("--shuffle", "--seed=42"):
            with self.subTest(option=option):
                self.log.write_text("", encoding="utf-8")
                result = self.run_unit_tests("Alpha:*", options=[option])
                self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertIn("--shuffle and --seed cannot be used with patterns", result.stderr)

    def test_jobs_and_seed_accept_either_option_order(self):
        for options in (["--jobs=2", "--seed=42"], ["--seed=42", "--jobs=2"]):
            with self.subTest(options=options):
                self.log.write_text("", encoding="utf-8")
                result = subprocess.run(
                    [sys.executable, str(self.run_py), *options, str(self.build), str(self.executable)],
                    capture_output=True, text=True, timeout=60, check=False,
                )
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertEqual(sorted(self.GROUPS), sorted(self.order()))
                self.assertIn("shuffling 8 groups with seed 42", result.stdout)
                self.assertIn("2 at once", result.stdout)


if __name__ == "__main__":
    unittest.main()
