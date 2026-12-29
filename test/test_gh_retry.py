#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Check GitHub scripts with a stand-in gh first on PATH.

The stand-in gh counts its calls and answers the Nth one from files in a state
directory: status-N, stdout-N, and stderr-N. It records the arguments of each
call as JSON in args-N.json. GH_RETRY_DELAYS is "0 0", and TMPDIR points at an
empty directory so a temporary file left behind is visible.
"""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "gh-retry.sh"

FAKE_GH = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json
    import os
    from pathlib import Path
    import sys

    state = Path(os.environ["FAKE_GH_STATE"])
    counter = state / "counter"
    try:
        attempt = int(counter.read_text()) + 1
    except FileNotFoundError:
        attempt = 1
    counter.write_text(str(attempt))
    (state / f"args-{attempt}.json").write_text(json.dumps(sys.argv[1:]))

    status = state / f"status-{attempt}"
    if not status.exists():
        print(f"fake gh: no scripted response for attempt {attempt}", file=sys.stderr)
        sys.exit(99)

    sys.stdout.buffer.write((state / f"stdout-{attempt}").read_bytes())
    sys.stderr.buffer.write((state / f"stderr-{attempt}").read_bytes())
    sys.exit(int(status.read_text()))
""")


class GhRetryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gh-retry-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / "bin"
        self.state = self.root / "state"
        self.tmpdir = self.root / "tmp"
        for directory in (self.bin, self.state, self.tmpdir):
            directory.mkdir()
        gh = self.bin / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    def reset(self):
        for path in self.state.iterdir():
            path.unlink()

    def respond(self, attempt, status=0, stdout=b"", stderr=b""):
        (self.state / f"status-{attempt}").write_text(str(status))
        (self.state / f"stdout-{attempt}").write_bytes(stdout)
        (self.state / f"stderr-{attempt}").write_bytes(stderr)

    def calls(self):
        counter = self.state / "counter"
        return int(counter.read_text()) if counter.exists() else 0

    def arguments(self, attempt):
        return json.loads((self.state / f"args-{attempt}.json").read_text())

    def environment(self):
        environment = os.environ.copy()
        environment["PATH"] = f"{self.bin}{os.pathsep}{environment.get('PATH', '')}"
        environment["FAKE_GH_STATE"] = str(self.state)
        environment["GH_RETRY_DELAYS"] = "0 0"
        environment["TMPDIR"] = str(self.tmpdir)
        return environment

    def run_script(self, *args, stdout=subprocess.PIPE):
        return subprocess.run([str(SCRIPT), *args], env=self.environment(),
                              stdout=stdout, stderr=subprocess.PIPE)

    def retry_lines(self, stderr):
        return [line for line in stderr.splitlines() if line.startswith(b"gh-retry:")]

    def test_success_on_first_attempt_passes_output_through_byte_for_byte(self):
        for output in (b"one\ntwo\n", b"no final line end", b"\x00\xff\r\nbytes"):
            with self.subTest(output=output):
                self.reset()
                self.respond(1, stdout=output)
                result = self.run_script("run", "list")
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual(output, result.stdout)
                self.assertEqual(b"", result.stderr)
                self.assertEqual(1, self.calls())

    def test_empty_output_is_passed_through(self):
        self.respond(1, stdout=b"")
        result = self.run_script("run", "list")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(b"", result.stdout)
        self.assertEqual(1, self.calls())

    def test_nightly_budget_failure_still_checks_relaunches_and_alerts_main(self):
        workflow = (ROOT / ".github/workflows/nightly.yml").read_text()
        report = workflow.split("\n  report:\n", 1)[1]
        steps = report.split("\n      - name: ")
        budget = next(step for step in steps if "check-ci-budgets.py summarize" in step)
        relaunch = next(step for step in steps if "id: relaunch" in step)
        alert = next(step for step in steps if "gh issue create" in step)
        command = textwrap.dedent(budget.split("        run: |\n", 1)[1].split("\n      #", 1)[0])
        for attempt in range(1, 4):
            self.respond(attempt, status=7)
        env = dict(self.environment(), RUNNER_TEMP=str(self.root), REPO="o/r",
                   GITHUB_STEP_SUMMARY=str(self.root / "summary"))
        result = subprocess.run(["bash", "-e", "-c", command], cwd=ROOT,
                                env=env, capture_output=True)
        self.assertEqual(7, result.returncode, result.stderr)
        self.assertEqual(3, self.calls())

        # Actions applies success() implicitly unless the condition has a status function.
        self.assertIn("id: checkout", steps[0])
        self.assertIn("id: budgets", budget)
        self.assertNotIn("continue-on-error", budget)
        self.assertIn("if: ${{ !cancelled() && steps.checkout.outcome == 'success' }}", relaunch)
        guard, body = alert.split("        env:", 1)
        self.assertIn("!cancelled() && github.ref == 'refs/heads/main'", guard)
        self.assertIn("steps.budgets.outcome == 'failure' ||", " ".join(guard.split()))
        self.assertIn("${{ steps.budgets.outcome }}", body)

    def test_stdout_write_failure_returns_nonzero(self):
        self.respond(1, stdout=b"whole page\n")
        output = self.root / "output"
        output.touch()
        with output.open("rb") as stdout:
            result = self.run_script("api", "x", stdout=stdout)
        self.assertGreater(result.returncode, 0, result.stderr)
        self.assertEqual(1, self.calls())
        self.assertEqual([], list(self.tmpdir.iterdir()))

    def test_failure_then_success_keeps_only_the_successful_output(self):
        self.respond(1, 1, b"partial page\n", b"gh: Server Error (HTTP 502)\n")
        self.respond(2, 0, b"whole page\n")
        result = self.run_script("api", "repos/o/r/actions/runs/1/jobs")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(b"whole page\n", result.stdout)
        self.assertEqual(2, self.calls())
        self.assertIn(b"gh: Server Error (HTTP 502)\n", result.stderr)
        lines = self.retry_lines(result.stderr)
        self.assertEqual(1, len(lines))
        self.assertIn(b"attempt 1", lines[0])
        self.assertIn(b"exit status 1", lines[0])

    def test_success_on_third_attempt_returns_the_third_output(self):
        self.respond(1, 1, b"first\n")
        self.respond(2, 1, b"second\n")
        self.respond(3, 0, b"third\n")
        result = self.run_script("api", "x")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(b"third\n", result.stdout)
        self.assertEqual(3, self.calls())
        self.assertEqual(2, len(self.retry_lines(result.stderr)))

    def test_three_failures_return_the_last_status_and_no_output(self):
        for attempt, status, output in ((1, 7, b"first\n"), (2, 23, b"second\n"),
                                        (3, 42, b"third\n")):
            self.respond(attempt, status, output)
        result = self.run_script("api", "x")
        self.assertEqual(42, result.returncode)
        self.assertEqual(b"", result.stdout)
        self.assertEqual(3, self.calls())
        lines = self.retry_lines(result.stderr)
        self.assertEqual(2, len(lines))
        self.assertIn(b"attempt 1", lines[0])
        self.assertIn(b"7", lines[0])
        self.assertIn(b"attempt 2", lines[1])
        self.assertIn(b"23", lines[1])
        self.assertEqual([], list(self.tmpdir.iterdir()))

    def test_arguments_reach_gh_unchanged(self):
        arguments = ["api", "repos/o/r/issues?state=open&per_page=100",
                     "with space", 'double"quote', "single'quote", "a >= b",
                     "wild*card", "--jq", '.items[] | select(.name >= "x")']
        self.respond(1, stdout=b"[]\n")
        result = self.run_script(*arguments)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(1, self.calls())
        self.assertEqual(arguments, self.arguments(1))

    def test_gh_standard_error_reaches_the_caller(self):
        self.respond(1, stdout=b"json\n", stderr=b"gh: a warning\nsecond line\n")
        result = self.run_script("run", "list")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(b"json\n", result.stdout)
        self.assertEqual(b"gh: a warning\nsecond line\n", result.stderr)

    def test_no_arguments_exits_2_with_a_usage_line(self):
        result = self.run_script()
        self.assertEqual(2, result.returncode)
        self.assertIn(b"usage:", result.stderr)
        self.assertEqual(0, self.calls())
        self.assertEqual([], list(self.tmpdir.iterdir()))

    def test_no_temporary_file_is_left_behind(self):
        self.respond(1, 1, b"partial\n")
        self.respond(2, 0, b"ok\n")
        result = self.run_script("api", "x")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual([], list(self.tmpdir.iterdir()))


class GitHubSetupTests(unittest.TestCase):
    def setup_repo(self, fail="", branches="main", existing="", issues=True):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            # Keep the real gh off PATH even if the stand-in breaks.
            for tool in ("bash", "grep"):
                (root / tool).symlink_to(shutil.which(tool))
            gh = root / "gh"
            gh.write_text(textwrap.dedent("""\
                #!/bin/bash
                case "$1 $2" in
                    'api repos/o/r/milestones?'*) read_kind=milestones ;;
                    'issue list'|'api repos/o/r/issues?'*) read_kind=issues ;;
                    'api repos/o/r/branches'*) read_kind=branches ;;
                    'api repos/o/r/milestones'|'issue create'|'api -X')
                        echo "$1 $2 $3 $4" >> "$WRITES"
                        exit 0 ;;
                    *) exit 0 ;;
                esac
                if [ "$read_kind" = branches ]; then
                    echo "$BRANCHES"
                else
                    echo "$EXISTING"
                fi
                if [ "$read_kind" = "$FAIL" ]; then exit 55; fi
                """))
            gh.chmod(0o755)
            writes = root / "writes"
            writes.touch()
            result = subprocess.run(
                [str(ROOT / "scripts/github-setup.sh"), "o/r"] + (["--issues"] if issues else []),
                env=dict(PATH=temp, FAIL=fail, BRANCHES=branches, EXISTING=existing,
                         WRITES=str(writes)), text=True, capture_output=True)
            return result, writes.read_text()

    def test_failed_reads_stop_setup_even_after_partial_output(self):
        for kind in ("milestones", "issues", "branches"):
            with self.subTest(kind=kind):
                result, writes = self.setup_repo(fail=kind, existing="protocol-foundation")
                self.assertEqual(55, result.returncode, result.stderr)
                self.assertNotIn("milestones -f", writes)
                self.assertNotIn("issue create", writes)
                self.assertNotIn("branches/main/protection", writes)
                self.assertNotIn("main does not exist", result.stderr)

    def test_successful_lookups_create_only_missing_items(self):
        result, writes = self.setup_repo(existing="protocol-foundation\nVersioned full-text document synchronization")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(5, writes.count("milestones -f"))
        self.assertEqual(7, writes.count("issue create"))
        self.assertIn("branches/main/protection", writes)

    def test_issues_are_only_queried_when_requested(self):
        result, writes = self.setup_repo(fail="issues", issues=False)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertNotIn("issue create", writes)
        self.assertIn("branches/main/protection", writes)

    def test_absent_main_skips_only_protection(self):
        result, writes = self.setup_repo(branches="")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(6, writes.count("milestones -f"))
        self.assertEqual(8, writes.count("issue create"))
        self.assertNotIn("branches/main/protection", writes)
        self.assertIn("main does not exist", result.stderr)


if __name__ == "__main__":
    unittest.main()
