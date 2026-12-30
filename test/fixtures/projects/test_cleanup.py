#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Check that the fixture permissions never keep the build directory from
being removed, after passing and failing test runs."""
from contextlib import contextmanager
import json
import os
import runpy
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PREPARE = Path(__file__).resolve().with_name("prepare.py")
ROOT = Path(__file__).resolve().parents[3]
RESTRICTED = [
    "unreadable-directories/blocked",
    "ignored-entries/build",
]
# Stands in for a unit-test executable in the test recipe. It checks that both
# directories are unreadable while it runs, then exits with the status in its
# last argument.
CONSUMER = """\
import os
import stat
import sys

status = int(sys.argv[-1])
for path in sys.argv[1:-1]:
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode != 0:
        sys.exit(f"{path} has mode {oct(mode)}")
    # Root ignores the mode, as it does for the unit tests that use these
    # directories. The mode check above still proves the restriction.
    if os.geteuid() != 0 and os.access(path, os.R_OK | os.X_OK):
        sys.exit(f"{path} is accessible")
sys.exit(status)
"""
# The command that make's run-unit-tests recipe wraps in the test below, given
# a pattern, so that it runs once; test/unit/test_run.py covers the run without
# one, a process for each group. It records the modes it sees so the assertion
# does not depend on output parsing.
STAND_IN = """\
import json
import os
import stat
import sys

paths = {paths!r}
modes = {{}}
for path in paths:
    modes[path] = stat.S_IMODE(os.stat(path).st_mode)
with open({report!r}, "w", encoding="utf-8") as output:
    json.dump(modes, output)
bad = {{path: mode for path, mode in modes.items() if mode != 0}}
if bad:
    sys.exit(f"accessible while running: {{bad}}")
sys.exit({status})
"""
# Runs the stand-in through a shell, not a shebang naming the interpreter, so an
# interpreter path with spaces or past the kernel's shebang limit still works.
TRAMPOLINE = """\
#!/bin/sh
exec {python} {script} "$@"
"""


class FixtureCleanupTest(unittest.TestCase):
    def restricted(self, build):
        return [build / "project-fixtures" / relative for relative in RESTRICTED]

    def restore(self, build):
        for directory in self.restricted(build):
            if directory.is_dir() and not directory.is_symlink():
                directory.chmod(0o700)

    def prepare(self, build):
        subprocess.run([sys.executable, str(PREPARE), str(build)], check=True)

    def run_consumer(self, build, status):
        paths = [str(path) for path in self.restricted(build)]
        return subprocess.run(
            [
                sys.executable, str(PREPARE), str(build), "--run",
                sys.executable, "-c", CONSUMER, *paths, str(status),
            ],
            check=False,
        )

    def stand_in(self, directory, build, status):
        report = directory / f"stand-in-{status}.json"
        source = directory / f"stand-in-{status}.py"
        source.write_text(
            STAND_IN.format(
                paths=[str(path) for path in self.restricted(build)],
                report=str(report),
                status=status,
            ),
            encoding="utf-8",
        )
        script = directory / f"stand-in-{status}"
        script.write_text(
            TRAMPOLINE.format(
                python=shlex.quote(sys.executable),
                script=shlex.quote(str(source)),
            ),
            encoding="utf-8",
        )
        script.chmod(0o755)
        return script, report

    def run_unit_tests(self, build, consumer, env=None):
        # A pattern run refuses --shuffle and --seed, so the empty UNIT_SHUFFLE
        # and UNIT_SEED keep a `make test UNIT_SHUFFLE=1` that runs this suite
        # from passing its own through MAKEFLAGS or the environment (#613).
        return subprocess.run(
            [
                "make", "--no-print-directory", "run-unit-tests",
                f"BUILD={build}", f"UNIT_TESTS={consumer}", "ARGS=*",
                "UNIT_SHUFFLE=", "UNIT_SEED=",
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )

    @contextmanager
    def build_directory(self, prefix):
        with tempfile.TemporaryDirectory(prefix=prefix, dir=Path.cwd()) as parent:
            build = Path(parent) / "output"
            try:
                yield build
            finally:
                self.restore(build)

    def assert_directories_are_removable(self, build):
        directories = [build]
        for parent, names, _ in os.walk(build):
            directories.extend(Path(parent) / name for name in names)
        for directory in directories:
            mode = stat.S_IMODE(directory.stat().st_mode)
            self.assertEqual(0o700, mode & 0o700, f"{directory} lacks owner rwx")

    def assert_build_is_removable(self, build):
        self.assert_directories_are_removable(build)
        shutil.rmtree(build)

    def test_aggregate_paths_use_filesystem_bytes(self):
        with self.build_directory("project-東京-") as build:
            self.prepare(build)
            paths = list((build / "project-fixtures/aggregate-paths").rglob("*.v3"))
            self.assertEqual(16, len(paths))
            self.assertEqual({682}, {len(os.fsencode(path)) for path in paths})

    def test_make_clean_removes_restricted_fixtures(self):
        with tempfile.TemporaryDirectory(prefix="project-clean-", dir=Path.cwd()) as parent:
            for build in [
                (Path(parent) / "nested/output").relative_to(Path.cwd()),
                Path(parent) / ("long-build-" + "x" * 120) / "output",
            ]:
                with self.subTest(build=build):
                    restricted = self.restricted(build)
                    try:
                        self.prepare(build)
                        socket = build / "project-fixtures/safe/socket.v3"
                        self.assertTrue(stat.S_ISSOCK(socket.stat().st_mode))
                        for directory in restricted:
                            self.assertEqual(0o700, stat.S_IMODE(directory.stat().st_mode))
                        subprocess.run(
                            [sys.executable, str(PREPARE), str(build), "--restrict"],
                            check=True,
                        )
                        for directory in restricted:
                            self.assertEqual(0, stat.S_IMODE(directory.stat().st_mode))
                        subprocess.run(["make", "clean", f"BUILD={build}"], check=True)
                        self.assertFalse(build.exists())
                    finally:
                        for directory in restricted:
                            if directory.exists():
                                directory.chmod(0o700)

    def test_fake_handshake_preserves_multibyte_identity(self):
        with self.build_directory("project-hello-") as build:
            self.prepare(build)
            # HELLO, protocol 19, version "vé", revision "releasé", heap 1.
            version, revision = b"\x03v\xc3\xa9", b"\x08releas\xc3\xa9"

            def hello(protocol, version, revision):
                body = b"\x01" + protocol + version + revision + b"\x01"
                return len(body).to_bytes(4, "little") + body

            frame = build / "hello"
            frame.write_bytes(hello(b"\x13", version, revision))
            worker = build / "virgil-lsp-worker"
            worker.write_text(f"#!/bin/sh\nexec cat {shlex.quote(str(frame))} >&4\n", encoding="utf-8")
            worker.chmod(0o755)

            self.assertEqual(0, self.run_consumer(build, 0).returncode)
            expected = {
                "protocol": hello(b"\x14", version, revision),
                "version": hello(b"\x13", b"\x0a0.0.0-test", revision),
                "revision": hello(b"\x13", version, b"\x0dtest-revision"),
            }
            for field, data in expected.items():
                with self.subTest(field=field):
                    fake = runpy.run_path(str(build / f"worker-fakes/handshake-{field}.py"))
                    self.assertEqual(data, fake["FRAME"])

    def test_run_leaves_build_removable(self):
        with self.build_directory("project-run-") as build:
            self.prepare(build)
            for status in [0, 3]:
                with self.subTest(status=status):
                    result = self.run_consumer(build, status)
                    self.assertEqual(status, result.returncode)
                    self.assert_directories_are_removable(build)
            self.assert_build_is_removable(build)

    def test_run_unit_tests_wrapper(self):
        # The wrapper restores the permissions after passing and failing runs.
        # `make test UNIT_SHUFFLE=1` runs this suite with the override in
        # MAKEFLAGS, and `UNIT_SHUFFLE=1 make test` with it in the environment.
        # Neither may turn the pattern run below into a refused shuffled one.
        cases = {
            "passing": (0, {}),
            "failing": (3, {}),
            "MAKEFLAGS UNIT_SHUFFLE=1": (0, {"MAKEFLAGS": makeflags("UNIT_SHUFFLE=1")}),
            "MAKEFLAGS UNIT_SEED=42": (0, {"MAKEFLAGS": makeflags("UNIT_SEED=42")}),
            "environment UNIT_SHUFFLE=1": (0, {"UNIT_SHUFFLE": "1"}),
            "environment UNIT_SEED=42": (0, {"UNIT_SEED": "42"}),
        }
        with self.build_directory("project-wrapper-") as build:
            self.prepare(build)
            for name, (status, ambient) in cases.items():
                with self.subTest(name):
                    env = {**clean_environment(), **ambient}
                    if ambient:
                        # The ambient setting reaches a make that doesn't
                        # override it, so the check below would fail without
                        # the overrides.
                        dry = subprocess.run(
                            ["make", "--no-print-directory", "-n", "run-unit-tests", "ARGS=*"],
                            cwd=ROOT, check=True, capture_output=True, text=True, env=env,
                        )
                        self.assertRegex(dry.stdout, r"--shuffle|--seed=42", dry.stdout)
                    script, report = self.stand_in(build.parent, build, status)
                    result = self.run_unit_tests(build, script, env=env)
                    output = result.stdout + result.stderr
                    (self.assertEqual if status == 0 else self.assertNotEqual)(0, result.returncode, output)
                    self.assertEqual(
                        {str(path): 0 for path in self.restricted(build)},
                        json.loads(report.read_text(encoding="utf-8")),
                        output,
                    )
                    report.unlink()
                    self.assert_directories_are_removable(build)
            self.assert_build_is_removable(build)


# The variables through which a make running this suite passes its options and
# command-line overrides to the makes this suite runs.
MAKE_VARIABLES = ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES")


def clean_environment():
    return {k: v for k, v in os.environ.items()
            if k not in MAKE_VARIABLES + ("UNIT_SHUFFLE", "UNIT_SEED")}


def makeflags(*overrides):
    """The MAKEFLAGS that this host's make gives a recipe when run with
    {overrides} on its command line, since its format differs between make
    versions."""
    return subprocess.run(
        ["make", "-s", "--no-print-directory", "-f", "-", *overrides],
        input="all:\n\t@printf '%s' \"$$MAKEFLAGS\"\n",
        check=True, capture_output=True, text=True, env=clean_environment(),
    ).stdout


if __name__ == "__main__":
    unittest.main()
