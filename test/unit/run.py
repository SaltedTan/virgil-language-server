#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Run the unit tests, each group in a process of its own, several at once.

Usage: test/unit/run.py [--jobs=N] [--shuffle | --seed=N] BUILD UNIT_TEST ... [-- PATTERN ...]

The UNIT_TEST executables are the unit-test shards, in order, and BUILD the
directory whose project-fixtures they use. One program holding every test
outgrew the pinned compiler's fixed heap, so the Makefile compiles them as
UNIT_SHARDS programs. Each holds the groups of tests (a group is the part of a
name before the colon, such as LspRename) whose shard() is its position, as
test/unit/UnitShards.v3 computes it at compile time; one executable holds
every group.

With patterns, the shards that the scan below finds matching tests in run
with them, under `prepare.py BUILD --run` when that is one shard. Several
run one after another, each after a line naming it, with the fixtures
restricted around them all. Patterns with no scanned match run in the first
shard.
Without patterns, each group runs in a process of its own, in its shard.
Analyses in one process leave compiler state behind that makes every later one
slower, so in a single process the late groups ran several times slower than
on their own.

--shuffle picks a random non-negative 32-bit integer seed and shuffles the
group order with it; --seed=N uses the given seed instead. Both print the
seed before starting and in the summary line, so a failing log says how to
reproduce the order with --seed=N. The two refuse to combine. Patterns
refuse --shuffle and --seed, because a pattern run is one filtered process
rather than per-group slots.

Up to N groups (default: one for each CPU this process may use, at most
DEFAULT_JOBS) run at once,
each in a slot directory of its own, because tests edit and remove files in
the fixtures next to the executable. The first slot is BUILD itself; each
other is BUILD/unit-slots/<n>, with copies of the executables and both worker
builds and fixtures of its own from prepare.py, and is removed afterwards. With
more than one slot, each group's output is printed whole once the group
finishes.

The executables have no option to list their tests, so the tests come from the
names that the .v3 files next to this script register with UnitShards.register
or its T alias. The run fails unless each shard's own count of all
its tests is that of its groups in the scan, each group's count in its shard
is the scan's, and the shards together hold the scan's tests: a test the scan
misses, a group in the wrong shard, a test that every shard drops, and a test
registered around the filter with UnitTests.register, which every shard would
hold, all fail it. The runner also reports references to UnitTests.register
outside the filter. The two fixture directories that must be unreadable are
restricted in every slot for the whole run and restored however it ends, as
`prepare.py BUILD --run` does. Afterwards it lists the slowest tests.
"""
from contextlib import nullcontext
import os
from pathlib import Path
import random
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

DIR = Path(__file__).resolve().parent
PREPARE = DIR.parent / "fixtures" / "projects" / "prepare.py"
REGISTRATION = re.compile(
    r"""
      (?P<alias>\bdef[ \t]+T[ \t]*=[ \t]*UnitShards[ \t]*\.[ \t]*register[ \t]*;)
    | (?:(?P<alias_call>(?<![\w.])T)|\bUnitShards[ \t]*\.[ \t]*register)
      [ \t]*\(\s*"(?P<group>[A-Za-z0-9_]+):(?P<test>[^"\\\n]*)"
    | (?P<bypass>\bUnitTests[ \t]*\.[ \t]*register\b)
    | //[^\n]* | /\*[\s\S]*?\*/
    | "(?:[^"\\\n]|\\.)*" | '(?:[^'\\\n]|\\.)*'
    """,
    re.VERBOSE,
)
FILTER = "UnitShards.v3"
SCANNED = f"{DIR.parent.name}/{DIR.name}"
HEADER = re.compile(rb"##>(\d+) unit tests")
SLOTS = "unit-slots"
WORKER = "virgil-lsp-worker"
SLOWEST = 25
# Each slot's fixtures hold about 23,000 files, and the groups' work is short.
DEFAULT_JOBS = 8


class Children:
    """The running child processes. A signal is recorded and stops them all,
    and any started later, rather than raising in the middle of a launch or
    a cleanup. Signal handlers run on the main thread, between the slots'
    threads' list operations, so the handler kills a copy of the list."""

    def __init__(self):
        self.signum = 0
        self.processes = []

    def stop(self, signum, _frame):
        if not self.signum:
            self.signum = signum
        for process in list(self.processes):
            process.kill()

    def add(self, process):
        self.processes.append(process)
        if self.signum:
            process.kill()


def inventory():
    """Test names by group in registration order, and references that bypass
    the filter."""
    groups = {}
    bypasses = []
    for source in sorted(DIR.glob("*.v3")):
        if source.name == FILTER:
            continue
        text = source.read_text(encoding="utf-8")
        tokens = [match for match in REGISTRATION.finditer(text) if match.lastgroup]
        has_alias = any(match["alias"] for match in tokens)
        for match in tokens:
            if match["bypass"]:
                line = text.count("\n", 0, match.start()) + 1
                bypasses.append(f"{SCANNED}/{source.name}:{line}")
            elif (group := match["group"]) and (has_alias or not match["alias_call"]):
                groups.setdefault(group, []).append(f"{group}:{match['test']}")
    return groups, bypasses


def shard(name, count):
    """The shard of {name}'s group, as UnitShards.shard computes it: the sum
    of the bytes before the first colon, modulo {count}."""
    return sum(name.encode().split(b":", 1)[0]) % count


def matches(pattern, name):
    """Whether {name} matches {pattern} as the executable's GlobMatcher
    matches it: * matches any sequence and ? any one byte."""
    glob = re.sub(rb"\*{2,}", b"*", os.fsencode(pattern))
    expression = re.escape(glob).replace(rb"\*", b".*").replace(rb"\?", b".")
    return re.fullmatch(expression, name.encode(), re.DOTALL) is not None


def total(build, unit_tests, children):
    """The executable's count of all its tests, which it prints before running
    the first one. A copy of it runs in an empty directory and is stopped once
    the count arrives, so a test that has started finds neither the fixtures
    nor the worker, which the tests look for next to the executable."""
    scratch = Path(tempfile.mkdtemp(prefix="unit-count-", dir=build)).absolute()
    try:
        copy = scratch / Path(unit_tests).name
        shutil.copy2(unit_tests, copy)
        process = subprocess.Popen(
            [copy, "*"], cwd=scratch, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        children.add(process)
        try:
            line = process.stdout.readline()
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                # macOS can report EPERM while a process group exits, before
                # its child is waitable. Stop the child directly, then reap it.
                process.kill()
            process.wait()
            children.processes.remove(process)
            process.stdout.close()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if children.signum:
        return None
    match = HEADER.fullmatch(line.rstrip(b"\n"))
    if match is None:
        sys.exit(f"error: {unit_tests} printed {line!r} instead of its test count")
    return int(match.group(1))


def prepare(directory, *mode):
    """Runs prepare.py on {directory} in a session of its own, so that a
    terminal's Ctrl-C can't stop it midway."""
    return subprocess.run([sys.executable, str(PREPARE), str(directory), *mode], check=False,
                          start_new_session=True, stdout=subprocess.DEVNULL if not mode else None).returncode


def slots(build, unit_tests, jobs):
    """The shards' executables in each of {jobs} slots: BUILD's own, and
    copies in new BUILD/unit-slots/<n> directories that get fixtures of
    their own."""
    executables = [list(unit_tests)]
    if jobs > 1:
        here = Path(unit_tests[0]).parent
        parent = Path(build) / SLOTS
        parent.mkdir()
        directories = []
        for n in range(1, jobs):
            slot = parent / str(n)
            slot.mkdir()
            for name in [*(Path(executable).name for executable in unit_tests), WORKER, "stall/" + WORKER]:
                if (here / name).exists():
                    (slot / name).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(here / name, slot / name)
            directories.append(slot)
            executables.append([str(slot / Path(executable).name) for executable in unit_tests])
        preparing = []
        launch_failed = False
        try:
            for slot in directories:
                preparing.append(subprocess.Popen([sys.executable, str(PREPARE), str(slot)],
                                                  start_new_session=True, stdout=subprocess.DEVNULL))
        except OSError:
            launch_failed = True
        finally:
            statuses = [process.wait() for process in preparing]
        if launch_failed or any(statuses):
            sys.exit("error: preparing the slots' fixtures failed")
    return executables


def remove_slots(build):
    """Restores and removes BUILD/unit-slots, and nothing outside it."""
    parent = Path(build) / SLOTS
    if parent.is_symlink() or not parent.is_dir():
        return
    for slot in parent.iterdir():
        fixtures = slot / "project-fixtures"
        if slot.is_dir() and not slot.is_symlink() and fixtures.is_dir() and not fixtures.is_symlink():
            prepare(slot, "--cleanup")
    shutil.rmtree(parent)


class Group:
    def __init__(self, name, shard):
        self.name = name
        self.shard = shard
        self.count = None
        self.durations = []  # (seconds, test name)
        self.failed = []
        self.status = None


class Slots:
    """Hands the groups to the slots' threads in turn, one at a time."""

    def __init__(self, names, shards, children, live):
        self.waiting = [Group(name, shard(name, shards)) for name in names]
        self.ran = []
        self.children = children
        self.live = live  # print each line at once, with only one slot
        self.lock = threading.Lock()

    def next(self):
        with self.lock:
            if self.children.signum or not self.waiting:
                return None
            group = self.waiting.pop(0)
            self.ran.append(group)
            return group

    def slot(self, executables):
        while (group := self.next()) is not None:
            self.run(executables[group.shard], group)

    def run(self, executable, group):
        """Runs {group}, copying its output, and times each test."""
        with (nullcontext() if self.live else tempfile.TemporaryFile()) as error:
            process = subprocess.Popen([executable, f"{group.name}:*"], stdout=subprocess.PIPE, stderr=error)
            self.children.add(process)
            output, test, started = bytearray(), None, 0.0
            for line in process.stdout:
                if self.live:
                    self.write(line)
                else:
                    output += line
                now = time.monotonic()
                header = HEADER.fullmatch(line.rstrip(b"\n"))
                if header is not None:
                    group.count = int(header.group(1))
                elif line.startswith(b"##+"):
                    test, started = line[3:].decode(errors="replace").rstrip("\n"), now
                elif line.startswith(b"##-") and test is not None:
                    group.durations.append((now - started, test))
                    if line.startswith(b"##-fail"):
                        group.failed.append(test)
                    test = None
            process.stdout.close()
            group.status = process.wait()
            with self.lock:
                self.children.processes.remove(process)
            self.write(output, error)

    def write(self, output, error=None):
        with self.lock:
            sys.stdout.buffer.write(output)
            if error is not None:
                error.seek(0)
                shutil.copyfileobj(error, sys.stdout.buffer)
            sys.stdout.buffer.flush()


def cpus():
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


def selected(unit_tests, patterns):
    """The shards that hold tests matching {patterns}, or the first shard
    when the scan finds no matches."""
    globs = [pattern for pattern in patterns if not pattern.startswith("-")]
    groups, _ = inventory()
    found = sorted({shard(name, len(unit_tests)) for tests in groups.values() for name in tests
                    if not globs or any(matches(pattern, name) for pattern in globs)})
    return [unit_tests[index] for index in found] or unit_tests[:1]


def main(jobs, build, unit_tests, patterns, shuffle=False, seed=None):
    if patterns:
        if shuffle or seed is not None:
            sys.exit("error: --shuffle and --seed cannot be used with patterns")
        unit_tests = selected(unit_tests, patterns)
        if len(unit_tests) == 1:
            os.execv(sys.executable, [sys.executable, str(PREPARE), build, "--run", unit_tests[0], *patterns])
    children = Children()
    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(signum, children.stop)
    try:
        if patterns:
            status = run_patterns(build, unit_tests, patterns, children)
        else:
            status = run(jobs, build, unit_tests, children, shuffle=shuffle, seed=seed)
    except BaseException:
        if not children.signum:
            raise
        status = 1
    return 128 + children.signum if children.signum else status


def run_patterns(build, unit_tests, patterns, children):
    """Runs {patterns} in each of the shards {unit_tests} in turn, with the
    fixtures restricted around them all, and returns the first failing
    status."""
    status = 0
    try:
        if prepare(build, "--restrict") != 0:
            sys.exit("error: restricting the fixtures failed")
        for executable in unit_tests:
            if children.signum:
                break
            print(f"unit tests: {executable} {' '.join(patterns)}", flush=True)
            process = subprocess.Popen([executable, *patterns])
            children.add(process)
            code = process.wait()
            children.processes.remove(process)
            if not status:
                status = 128 - code if code < 0 else code
    finally:
        for process in list(children.processes):
            process.kill()
            process.wait()
        prepare(build, "--cleanup")
    return status


def run(jobs, build, unit_tests, children, shuffle=False, seed=None):
    remove_slots(build)
    shown = list(unit_tests)
    unit_tests = [os.path.abspath(executable) for executable in unit_tests]
    expected = []
    for executable in unit_tests:
        expected.append(total(build, executable, children))
        if children.signum:
            return 0
    tests, bypasses = inventory()
    names = list(tests)
    active_seed = secrets.randbits(32) if shuffle else seed
    if active_seed is not None:
        random.Random(active_seed).shuffle(names)
        print(f"unit tests: shuffling {len(names)} groups with seed {active_seed}", flush=True)
    jobs = max(1, min(jobs or min(cpus(), DEFAULT_JOBS), len(names)))
    runner = Slots(names, len(unit_tests), children, jobs == 1)
    threads = []
    started = time.monotonic()
    try:
        executables = slots(build, unit_tests, jobs)
        for executable in executables:
            if prepare(Path(executable[0]).parent, "--restrict") != 0:
                sys.exit("error: restricting the fixtures failed")
        for executable in executables:
            if children.signum:
                break
            thread = threading.Thread(target=runner.slot, args=(executable,))
            thread.start()
            threads.append(thread)
        # A timed join lets the main thread run signal handlers.
        for thread in threads:
            while thread.is_alive():
                thread.join(0.1)
    finally:
        for process in list(children.processes):
            process.kill()
        for thread in threads:
            thread.join()
        prepare(build, "--cleanup")
        remove_slots(build)
    if children.signum:
        return 0
    elapsed = time.monotonic() - started

    errors = []
    for group in runner.ran:
        finished = len(group.durations)
        if group.count is None:
            errors.append(f"{group.name}: no test count (exit status {group.status})")
        elif finished != group.count:
            errors.append(f"{group.name}: {group.count - finished} of {group.count} tests did not finish "
                          f"(exit status {group.status})")
        elif group.status != 0 and not group.failed:
            errors.append(f"{group.name}: exit status {group.status}")
        if group.count is not None and group.count != len(tests[group.name]):
            errors.append(f"{group.name}: {shown[group.shard]} has {group.count} tests in the group, "
                          f"but the scan of {SCANNED} finds {len(tests[group.name])}. The group may be in "
                          f"another shard because UnitShards.shard and {SCANNED}/run.py's shard() disagree")
    misplaced = False
    for index, executable in enumerate(shown):
        scanned = sum(len(tests[name]) for name in tests if shard(name, len(shown)) == index)
        misplaced = misplaced or expected[index] != scanned
        if expected[index] > scanned:
            errors.append(f"{executable} has {expected[index]} tests, but the scan of {SCANNED} finds {scanned} "
                          f"in its groups: a test registered around the shard filter is in every shard, the "
                          f"filter puts another shard's tests here, or the scan misses one; register each test "
                          f"with T(\"Group:name\", ...), through UnitShards.register")
        elif expected[index] < scanned:
            errors.append(f"{executable} has {expected[index]} tests, but the scan of {SCANNED} finds {scanned} "
                          f"in its groups: the shard filter puts some in another shard or drops them")
    held, registered = sum(expected), sum(len(names) for names in tests.values())
    if held == registered and misplaced:
        errors.append(f"the shards hold {held} tests together, as many as the scan finds, but not in the shards "
                      f"that {SCANNED}/run.py computes: UnitShards.shard and its shard() must agree")
    elif held > registered:
        errors.append(f"the shards hold {held} tests together, but the scan of {SCANNED} finds {registered}: "
                      f"some are in more than one shard, or the scan misses them")
    elif held < registered:
        errors.append(f"the shards hold {held} tests together, but the scan of {SCANNED} finds {registered}: "
                      f"every shard drops some")
    for place in bypasses:
        errors.append(f"{place}: names UnitTests.register. Tests must register through UnitShards.register")

    durations = sorted((d for group in runner.ran for d in group.durations), reverse=True)
    print(f"\nslowest {min(SLOWEST, len(durations))} unit tests:")
    for seconds, test in durations[:SLOWEST]:
        print(f"{seconds:8.2f} s  {test}")
    failed = [test for group in runner.ran for test in group.failed]
    passed = sum(len(group.durations) for group in runner.ran) - len(failed)
    seed_note = f", seed {active_seed}" if active_seed is not None else ""
    print(f"unit tests: {passed} passed, {len(failed)} failed, in {len(runner.ran)} groups, "
          f"{jobs} at once, {elapsed:.1f} s{seed_note}")
    for test in failed:
        print(f"FAIL: {test}")
    for error in errors:
        print(f"error: {error}")
    return int(bool(failed or errors))


def parse_seed(text):
    if not text or not text.isdigit():
        sys.exit(f"error: --seed expects a non-negative decimal integer, not {text!r}")
    return int(text)


if __name__ == "__main__":
    arguments = sys.argv[1:]
    jobs = 0
    shuffle = False
    seed = None
    while arguments:
        argument = arguments[0]
        if argument.startswith("--jobs="):
            jobs = int(argument[len("--jobs="):])
        elif argument == "--shuffle":
            shuffle = True
        elif argument.startswith("--seed="):
            seed = parse_seed(argument[len("--seed="):])
        elif argument.startswith("--"):
            sys.exit(f"error: unknown option {argument!r}")
        else:
            break
        arguments.pop(0)
    if shuffle and seed is not None:
        sys.exit("error: --shuffle and --seed cannot be used together")
    if "--" in arguments:
        executables, patterns = arguments[1:arguments.index("--")], arguments[arguments.index("--") + 1:]
    else:
        executables, patterns = arguments[1:], []
    if not arguments or not executables:
        sys.exit(__doc__.split("\n\n")[1])
    for executable in executables:
        if not os.path.isfile(executable):
            sys.exit(f"error: {executable!r} is not a unit-test executable; put patterns after --")
    if len({Path(executable).parent.resolve() for executable in executables}) != 1 or \
            len({Path(executable).name for executable in executables}) != len(executables):
        sys.exit("error: the unit-test executables must have distinct names in one directory")
    sys.exit(main(jobs, arguments[0], executables, patterns, shuffle=shuffle, seed=seed))
