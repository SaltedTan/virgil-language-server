#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Check the memory soak's schedule and classifiers with injected state.

Opt-in like the soak itself: run by hand, not by `make test`.
"""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.dont_write_bytecode = True
from worker_cpu_fixture import START, fake_mover, worker_capture

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("soak", ROOT / "scripts/bench-memory-soak.py")
soak = importlib.util.module_from_spec(spec)
spec.loader.exec_module(soak)

HEAP = 402653184
# The worker's count limit, as the server sets it.
LIMIT = soak.MAX_ANALYSES


def started(pid, heap=HEAP):
    return f"BENCH server 1 worker_heap_bytes {heap}\nBENCH server 1 worker_pid {pid}\n"


def analysis(analyses, uid=20000, live=177088, limit=HEAP // 8):
    prefix = f"BENCH server {analyses}"
    return (f"{prefix} roundtrip_us 123\n"
            f"{prefix} worker_analyses {analyses}\n{prefix} worker_uid_next {uid}\n"
            f"{prefix} worker_live_bytes {live}\n{prefix} worker_live_limit_bytes {limit}\n")


def analyses(first, last, **state):
    """A worker's completions numbered {first} to {last}, its reported counter in step."""
    return "".join(analysis(n, **state) for n in range(first, last + 1))


def admission(retained, incoming, latest, pinned=0, protected=None, outcome=1, bases=(), evicted=(), own=None, after=None):
    lines = [f"BENCH server 0 admit_replaces 1", f"BENCH server 0 admit_incoming_bytes {incoming}",
             f"BENCH server 0 admit_retained_bytes {retained}", f"BENCH server 0 admit_latest_bytes {latest}",
             f"BENCH server 0 admit_pinned_bytes {pinned}",
             f"BENCH server 0 admit_protected_bytes {latest + pinned if protected is None else protected}"]
    lines += [f"BENCH server 0 admit_base_freed_bytes {b}" for b in bases]
    if own is not None:
        lines.append(f"BENCH server 0 admit_own_freed_bytes {own}")
    lines += [f"BENCH server 0 admit_evicted_bytes {e}" for e in evicted]
    lines.append(f"BENCH server 0 admit_outcome {outcome}")
    if after is not None:
        lines.append(f"BENCH server 0 admit_after_bytes {after}")
    return "\n".join(lines) + "\n"


class ScheduleTest(unittest.TestCase):
    def test_soak_rejects_changed_compiler_input_before_start(self):
        original = Path.read_bytes
        program = ROOT / "vendor/virgil/aeneas/src/core/Program.v3"

        def changed(path):
            return original(path) + (b"\n// changed\n" if path == program else b"")

        with tempfile.TemporaryDirectory() as temp, patch.object(Path, "read_bytes", changed), \
                patch.object(sys, "argv", ["bench-memory-soak.py", "--smoke", "--work-dir", temp, "--cpu", "none"]), \
                patch.object(soak, "default_max_analyses", return_value=100), \
                patch.object(soak.bench, "binary_info", return_value={}), \
                patch.object(soak, "Soak", side_effect=AssertionError("started with changed input")):
            with self.assertRaisesRegex(soak.Finding, "Program.v3"):
                soak.main()

    def test_full_plan_counts(self):
        counts = soak.expected_counts(soak.plan(False))
        self.assertEqual(counts, {"measured.analyze": 240, "measured.temporary": 80, "measured.reopen": 8,
                                  "measured.break": 4, "measured.descriptors": 2,
                                  "warmup.analyze": 6, "warmup.temporary": 2})

    def test_cycle_order_and_rotation(self):
        self.assertEqual(soak.schedule(-1), [("analyze", "first"), ("analyze", "second"),
                                             ("analyze", "third"), ("temporary", "third")])
        self.assertEqual(soak.schedule(40)[4:], [("reopen", "first"), ("break", "second"),
                                                 ("descriptors", "first")])
        self.assertEqual([soak.schedule(n)[4] for n in (10, 20, 30)],
                         [("reopen", "first"), ("reopen", "second"), ("reopen", "third")])
        self.assertEqual(soak.schedule(80)[-1], ("descriptors", "second"))

    def test_smoke_exercises_every_action_without_warmups(self):
        cycles = soak.plan(True)
        self.assertEqual(len(cycles), 2)
        self.assertFalse(any(warmup for _, warmup in cycles))
        kinds = {kind for n, _ in cycles for kind, _ in soak.schedule(n)}
        self.assertEqual(kinds, {"analyze", "temporary", "reopen", "break", "descriptors"})


class RetirementTest(unittest.TestCase):
    def classify(self, text, limit=LIMIT):
        workers = soak.Workers(limit)
        # Feeding in arbitrary whole-line pieces must not change the result.
        lines = text.splitlines(keepends=True)
        for i in range(0, len(lines), 3):
            workers.feed("".join(lines[i:i + 3]))
        return workers

    def test_classifies_retirement_using_the_selected_servers_help(self):
        cases = (
            (b"    Replace the analysis worker after n analyses (default 100).\n", 100),
            (b"    Replace the analysis worker after n analyses (default 1000).\n", 1000),
        )
        for help_text, count in cases:
            with self.subTest(count=count), patch("worker.subprocess.run", return_value=Mock(stdout=help_text)) as run:
                limit = soak.default_max_analyses("selected-virgil-lsp")
                self.assertEqual(run.call_args.args[0], ["selected-virgil-lsp", "--help"])
                self.assertEqual(limit, count)
                text = started(10) + analyses(1, count)
                text += f"virgil-lsp: replacing analysis worker 10 after {count} analyses (limit {count})\n"
                workers = self.classify(text, limit)
                self.assertEqual(workers.findings, [])
                self.assertEqual(workers.summary()["reasons"], {"count": 1})

    def test_help_without_a_count_limit_is_an_error(self):
        help_text = b"    Kill an analysis worker after n ms (default 10000).\n"
        with patch("worker.subprocess.run", return_value=Mock(stdout=help_text)):
            with self.assertRaisesRegex(ValueError, r"--worker-max-analyses default in selected-virgil-lsp --help"):
                soak.default_max_analyses("selected-virgil-lsp")

    def test_count_retirement(self):
        text = started(10) + "".join(analysis(n) for n in range(1, LIMIT + 1))
        text += f"virgil-lsp: replacing analysis worker 10 after {LIMIT} analyses (limit {LIMIT})\n"
        text += started(11) + analysis(1)
        workers = self.classify(text)
        self.assertEqual(workers.findings, [])
        self.assertEqual(workers.summary()["reasons"], {"count": 1, "live at end": 1})
        self.assertEqual(workers.workers[0]["analyses"], LIMIT)

    def test_uid_and_heap_eighth_retirements(self):
        text = started(10) + analyses(1, 2) + analysis(3, uid=1 << 28)
        text += f"virgil-lsp: replacing analysis worker 10 because its UID counter reached {1 << 28} (limit {1 << 28})\n"
        text += started(11) + analysis(1, live=HEAP // 8)
        text += f"virgil-lsp: replacing analysis worker 11 because its live heap reached {HEAP // 8} bytes (limit {HEAP // 8})\n"
        workers = self.classify(text)
        self.assertEqual(workers.findings, [])
        self.assertEqual([w["ended"]["reason"] for w in workers.workers], ["uid", "live"])

    def test_count_takes_precedence_over_live(self):
        text = started(10) + analyses(1, LIMIT - 1) + analysis(LIMIT, live=HEAP)
        text += f"virgil-lsp: replacing analysis worker 10 because its live heap reached {HEAP} bytes (limit {HEAP // 8})\n"
        workers = self.classify(text)
        self.assertEqual([f["detail"] for f in workers.findings], ["misclassified retirement"])
        self.assertEqual(workers.findings[0]["predicted"], "count")

    def test_missed_retirement_and_wrong_live_limit(self):
        workers = self.classify(started(10) + analyses(1, LIMIT) + analysis(LIMIT + 1, limit=HEAP // 4))
        self.assertEqual([f["detail"] for f in workers.findings],
                         ["a limit was reached without retirement", "live limit is not an eighth of the heap"])
        # The last one may yet retire in the next piece of the trace, until it ends.
        workers.end()
        self.assertEqual(len(workers.findings), 3)
        workers = self.classify(started(10) + analyses(1, LIMIT) + started(11))
        self.assertIn("a limit was reached without retirement", [f["detail"] for f in workers.findings])

    def test_each_round_trip_requires_its_own_state(self):
        first = analysis(1).splitlines(keepends=True)
        for i, field in enumerate(soak.STATE, 1):
            with self.subTest(missing=field):
                workers = self.classify(started(10) + "".join(first[:i] + first[i + 1:]) + analysis(2))
                workers.end()
                self.assertEqual(workers.workers[0]["analyses"], 1)
                self.assertEqual(workers.workers[0]["last_state"]["worker_analyses"], 2)
                self.assertEqual([(f["bound"], f.get("transaction"), f.get("missing")) for f in workers.findings],
                                 [("retirement", 1, [field])])
        workers = self.classify(started(10) + first[0])
        self.assertEqual(workers.findings, [])
        workers.end()
        self.assertEqual(len(workers.findings), 1)
        self.assertEqual(workers.findings[0]["missing"], list(soak.STATE))

    def test_state_fields_must_match_the_transaction(self):
        lines = analysis(1).splitlines(keepends=True)
        workers = self.classify(started(10) + "".join(lines[:-1]) + lines[-1].replace("server 1", "server 2"))
        workers.end()
        self.assertEqual(workers.workers[0]["analyses"], 0)
        self.assertEqual(workers.findings[-1]["missing"], ["worker_live_limit_bytes"])
        # Even the last field can arrive in a separate read of the same trace.
        workers = self.classify(started(10) + "".join(lines[:-1]))
        workers.feed(lines[-1])
        workers.end()
        self.assertEqual(workers.findings, [])
        self.assertEqual(workers.workers[0]["analyses"], 1)

    def test_counter_must_match_observed_completions(self):
        # 101 completions whose reported counter stays at 1 never reach the count limit.
        workers = self.classify(started(10) + analysis(1) * 101)
        self.assertEqual(workers.workers[0]["analyses"], 101)
        details = [f["detail"] for f in workers.findings]
        self.assertEqual(details, ["the worker's analysis count didn't advance"] * 100)
        self.assertEqual(workers.findings[-1]["observed"], 101)
        workers = self.classify(started(10) + analyses(1, 3) + analyses(1, 2))
        self.assertEqual([f["detail"] for f in workers.findings], ["the worker's analysis count went back"])
        # A skip is reported once; the counter then advances in step again.
        workers = self.classify(started(10) + analyses(1, 2) + analyses(4, 6))
        self.assertEqual([(f["detail"], f["reported"], f["observed"]) for f in workers.findings],
                         [("the worker counted analyses that the trace doesn't show", 4, 3)])
        # A first report other than 1 is a skip from the new worker's zero.
        workers = self.classify(started(10) + analysis(2))
        self.assertEqual([f["detail"] for f in workers.findings],
                         ["the worker counted analyses that the trace doesn't show"])
        # A replacement worker counts from zero again.
        crashed = "virgil-lsp: analysis worker 10 crashed during an analysis; it ended with signal 9\n"
        workers = self.classify(started(10) + analyses(1, 5) + crashed + started(11) + analyses(1, 2))
        self.assertEqual([f["detail"] for f in workers.findings], ["worker failed"])
        self.assertEqual(workers.workers[1]["analyses"], 2)

    def test_failure_and_unknown_worker(self):
        text = started(10) + "virgil-lsp: analysis worker 10 crashed during an analysis; it ended with signal 9\n"
        text += f"virgil-lsp: replacing analysis worker 99 after {LIMIT} analyses (limit {LIMIT})\n"
        workers = self.classify(text)
        self.assertEqual(workers.workers[0]["ended"]["reason"], "failed")
        self.assertEqual([f["detail"] for f in workers.findings],
                         ["worker failed", "retirement of an unknown worker"])

    def test_every_failure_preserves_classification_and_reports_a_finding(self):
        for detail, status in (("crashed during an analysis", "signal 9"),
                               ("exceeded the analysis time limit of 10000 ms and was killed", "signal 9"),
                               ("sent a malformed result and was killed", "exit 1"),
                               ("sent a result exceeding the allocation budget and was replaced", "exit 0"),
                               ("sent no handshake before the startup deadline", "signal 9")):
            with self.subTest(detail=detail):
                line = f"virgil-lsp: warning: analysis worker 10 {detail}; it ended with {status}"
                workers = self.classify(started(10) + line + "\n")
                workers.end()
                self.assertEqual(workers.workers[0]["ended"],
                                 {"reason": "failed", "detail": detail, "status": status})
                self.assertEqual(workers.findings,
                                 [{"bound": "retirement", "detail": "worker failed", "pid": 10, "line": line}])
                unknown = self.classify(line + "\n")
                self.assertEqual([f["detail"] for f in unknown.findings], ["failure of an unknown worker"])

    def test_failure_after_cancelled_query_reaches_retirement_violations(self):
        run = soak.Soak.__new__(soak.Soak)
        run.base = ROOT
        run.queries = {"third": [{"path": "third/Observer.v3", "position": {"line": 1, "character": 2}}]}
        run.s = Mock()
        run.s.send.side_effect = [7, None]
        run.s.reply.return_value = {"id": 7, "error": {"code": soak.REQUEST_CANCELLED}}
        run.s.transcript = []
        run.deadline = time.monotonic() + 10
        run.cursor = 0
        run.workers = self.classify(started(10) + analysis(1))
        run.findings = []
        run.result = {"findings": run.findings, "transitions": [], "expected_counts": {}}
        run.where = {"cycle": 1, "action": "temporary", "context": "third"}
        run.step_start = run.cycle_findings = 0
        extra = run.temporary("third")
        self.assertEqual(extra, {"cancel_preceded_completion": True})
        run.s.send.assert_any_call("$/cancelRequest", {"id": 7}, request=False)
        run.trace = Mock(return_value=(
            "virgil-lsp: warning: analysis worker 10 crashed during an analysis; it ended with signal 9; snapshot 6 is kept\n"
            + started(11) + analysis(1)))
        run.resources = Mock(return_value={})
        record = run.transition(1, False, "temporary", "third", time.perf_counter_ns(), **extra)
        run.workers.end()
        run.result["workers"] = run.workers.summary()
        self.assertEqual(record["findings"], 1)
        self.assertEqual(run.cycle_findings, 1)
        self.assertEqual(run.findings[0]["bound"], "retirement")
        self.assertEqual(run.findings[0]["at"], run.where)
        self.assertEqual(run.result["workers"]["reasons"], {"failed": 1, "live at end": 1})
        self.assertEqual(soak.bounds(run.result, True)["retirement_classified"],
                         {"retirements": 0, "violations": 1})

    def test_server_warning_failure_with_kept_snapshot(self):
        line = ("virgil-lsp: warning: analysis worker 10 crashed during an analysis; "
                "it ended with signal 9; snapshot 6 is kept")
        workers = self.classify(started(10) + analysis(1) + line + "\n")
        workers.end()
        self.assertEqual(workers.workers[0]["ended"],
                         {"reason": "failed", "detail": "crashed during an analysis", "status": "signal 9"})
        self.assertEqual(workers.findings,
                         [{"bound": "retirement", "detail": "worker failed", "pid": 10, "line": line}])


class AdmissionTest(unittest.TestCase):
    MIB = 1024 * 1024

    def test_freed_bases_balance_separately_from_snapshot_evictions(self):
        first = admission(27, 16, 13, outcome=2, bases=[4, 8], after=15)
        second = admission(29, 16, 12, outcome=2, bases=[3], own=4, evicted=[10], after=12)
        bases, mixed = soak.admissions(first + second)
        self.assertEqual(soak.admission_findings(bases, budget=32), [])
        self.assertEqual(bases["evicted_bytes"], [])
        self.assertEqual(soak.admission_findings(mixed, budget=32), [])
        self.assertEqual(mixed["evicted_bytes"], [10])
        self.assertEqual(soak.admission_findings({**bases, "after_bytes": 14}, budget=32),
                         ["eviction accounting does not balance"])

    def test_eviction_within_budget(self):
        record, = soak.admissions(admission(26 * self.MIB, 16 * self.MIB, 13 * self.MIB, outcome=2,
                                            evicted=[13 * self.MIB], after=13 * self.MIB))
        self.assertEqual(soak.admission_findings(record), [])
        self.assertIsNone(soak.refusal_cause(record))

    def test_pinned_refusal_is_classified_separately(self):
        # The latest and a rename's pinned original leave no room; without the pin it would fit.
        record, = soak.admissions(admission(26 * self.MIB, 16 * self.MIB, 13 * self.MIB, pinned=13 * self.MIB,
                                            outcome=0))
        self.assertEqual(soak.admission_findings(record), [])
        self.assertEqual(soak.refusal_cause(record), "pinned")
        record, = soak.admissions(admission(20 * self.MIB, 17 * self.MIB, 17 * self.MIB, outcome=0))
        self.assertEqual(soak.refusal_cause(record), "protected")

    def test_contract_violations(self):
        over, = soak.admissions(admission(20 * self.MIB, 16 * self.MIB, 13 * self.MIB))
        self.assertEqual(soak.admission_findings(over), ["admitted without room"])
        freed_protected, = soak.admissions(admission(26 * self.MIB, 16 * self.MIB, 13 * self.MIB, outcome=2,
                                                     evicted=[14 * self.MIB], after=12 * self.MIB))
        self.assertIn("a protected snapshot was freed", soak.admission_findings(freed_protected))
        refused, = soak.admissions(admission(26 * self.MIB, 16 * self.MIB, 13 * self.MIB, outcome=0))
        self.assertEqual(soak.admission_findings(refused), ["refused although freeing snapshots would make room"])
        retained, = soak.admissions(admission(33 * self.MIB, 1, 13 * self.MIB, outcome=2,
                                              evicted=[20 * self.MIB], after=13 * self.MIB))
        self.assertEqual(soak.admission_findings(retained), ["retained snapshot charge exceeds the budget"])

    def test_text_cache(self):
        text = ("BENCH server 0 text_cache_offered_bytes 3200000\nBENCH server 0 text_cache_evicted_bytes 3100000\n"
                "BENCH server 0 text_cache_bytes 4150000\nBENCH worker 7 live_after_gc_bytes 1\n")
        record, = soak.text_cache(text)
        self.assertEqual(record, {"offered_bytes": 3200000, "evicted_bytes": 3100000, "bytes": 4150000})
        self.assertEqual(soak.text_cache_findings(record), [])
        self.assertEqual(soak.text_cache_findings({**record, "bytes": soak.TEXT_CACHE_BYTES + 1}),
                         ["parseable-text charge exceeds its cap"])

    def test_incomplete_cache_charges_are_not_measured_zeroes(self):
        fields = ["offered_bytes", "evicted_bytes", "bytes"]
        for missing in [*fields, None]:
            with self.subTest(missing=missing):
                trace = "".join(f"BENCH server 0 text_cache_{k} 0\n" for k in fields if k != missing)
                run = soak.Soak.__new__(soak.Soak)
                run.trace, run.resources = Mock(return_value=trace), Mock(return_value={})
                run.workers, run.findings, run.where = soak.Workers(LIMIT), [], {}
                run.step_start = run.cycle_findings = 0
                run.result = {"transitions": [], "workers": run.workers.summary(), "expected_counts": {},
                              "findings": run.findings}
                run.transition(1, False, "analyze", "first", time.perf_counter_ns())
                cap = soak.bounds(run.result, True)["text_cache_cap"]
                self.assertEqual((cap["checked"], cap["max_bytes"], cap["violations"]),
                                 (0, None, 1) if missing else (1, 0, 0))
                if missing:
                    self.assertIn(missing, run.findings[0]["detail"])


class ObservationTest(unittest.TestCase):
    def test_stale_and_future_versions(self):
        uri = "file:///a"
        old = {"uri": uri, "version": 1, "diagnostics": [{"code": "X"}]}
        for source in ("confirmation", "publication"):
            with self.subTest(source=source):
                p = soak.Publications()
                p.opened(uri, 1)
                p.changed(uri, 2)
                p.receive(old)
                self.assertEqual(p.findings, [], "sending a change alone does not make version 1 stale")
                if source == "confirmation":
                    p.confirm(uri, 2)
                else:
                    p.receive(dict(old, version=2))
                p.receive(old)
                p.receive(dict(old, version=3))
                p.receive(dict(old, diagnostics=[]))
                p.receive({"uri": uri, "diagnostics": old["diagnostics"]})
                p.closed(uri)
                p.receive(dict(old, version=9))
                self.assertEqual([(f["version"], f["floor"], f["sent"]) for f in p.findings],
                                 [(1, 2, 2), (3, 2, 2)])
                p.opened(uri, 1)
                p.receive(old)
                self.assertEqual(len(p.findings), 2, "a reopened document starts a new lifetime")

    def test_binding_detection(self):
        oracle = {"stable": {"uri": "file:///w/first/Observer.v3", "range": 1}}
        self.assertEqual(soak.binding_findings(dict(oracle), oracle), [])
        foreign = {"stable": {"uri": "file:///w/second/Observer.v3", "range": 1}}
        self.assertEqual(soak.binding_findings(foreign, oracle)[0]["answer"], foreign["stable"])
        self.assertEqual(soak.binding_findings({}, oracle)[0]["answer"], None)

    def test_missing_worker_peaks_are_unknown(self):
        reads = iter([{1: ("server", 10, 20), 2: ("worker", 30, 40)}, {1: ("server", 11, 21)},
                      {1: ("server", 12, 22), 3: ("worker", 31, 41)}])
        sampler = soak.bench.ResourceSampler(1, read=lambda: next(reads), clock=lambda: 0)
        for _ in range(3):
            sampler.sample()
        # Three workers started; the second was never sampled.
        peaks = soak.peaks(sampler.stop(worker_starts=3))
        self.assertEqual(peaks["unobserved_workers"], 1)
        self.assertEqual([(r["pid"], r["hwm_bytes"]) for r in peaks["processes"]], [(1, 22), (2, 40), (3, 41)])
        self.assertEqual(peaks["max_sampled_worker_hwm_bytes"], 41)
        self.assertIsNone(soak.peaks(sampler.stop())["unobserved_workers"], "unknown starts are not zero")

    def test_trend(self):
        result = soak.trend([(n, 100 + 2 * n) for n in range(1, 21)] + [(21, None)])
        self.assertEqual(result["n"], 20)
        self.assertAlmostEqual(result["slope_per_cycle"], 2)
        self.assertEqual((result["first10_median"], result["last10_median"]), (111, 131))

    def test_worker_cpu_needs_a_distinct_client_cpu(self):
        for argv in (["--cpu", "none", "--worker-cpu", "3"], ["--cpu", "3", "--worker-cpu", "3"]):
            with patch.object(sys, "argv", ["bench-memory-soak.py", "--smoke", *argv]), \
                    patch.object(soak.bench, "pin_cpu") as pin, \
                    contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as raised:
                soak.main()
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("--worker-cpu", err.getvalue())
            pin.assert_not_called()

    def test_observer_cost_covers_the_counted_sampler_passes(self):
        run = soak.Soak.__new__(soak.Soak)
        run.s, run.result, run.findings = Mock(proc=Mock(pid=5)), {}, []
        run.owned, run.cleanup = {7: 1}, Mock()
        run.mover = fake_mover(soak.bench, ["moved 5 7 4321 1 1000000 1000000"])
        now_us = 0
        rows = {5: ("server", 1, 1), 7: ("worker", 1, 1)}
        trees = iter([rows, None, rows, rows, rows])
        masks = iter([[12], [12], [12], [14]])

        def process_tree(pid):
            nonlocal now_us
            now_us += 3
            return next(trees)

        def allowed_cpus(pid):
            nonlocal now_us
            now_us += 4
            return next(masks)

        def cpu_time(pid):
            nonlocal now_us
            now_us += 5
            return 1_000_000

        with patch.object(soak.bench.time, "perf_counter", side_effect=lambda: now_us / 1e6), \
                patch.object(soak.bench, "process_tree", side_effect=process_tree), \
                patch.object(soak.bench, "allowed_cpus", side_effect=allowed_cpus), \
                patch.object(soak.bench.worker_affinity, "cpu_time_ns", side_effect=cpu_time), \
                patch.object(soak.bench.worker_affinity, "start_ticks", return_value=START), \
                patch.object(soak.bench, "logs", return_value=""):
            run.sampler = soak.bench.ResourceSampler(5, read=run.read, worker_cpu=14, cpus=allowed_cpus)
            run.sampler.sample()
            run.sampler.sample()
            run.resources()
            run.finish()
        cost = run.result["observer_cost"]
        self.assertEqual(cost["passes"], 2)
        self.assertAlmostEqual(cost["seconds"], 0.000019)
        self.assertAlmostEqual(cost["mean_us"], 9.5)

    def test_observer_cost_without_worker_cpu_includes_step_snapshots(self):
        run = soak.Soak.__new__(soak.Soak)
        run.s, run.result, run.mover = Mock(proc=Mock(pid=5)), {}, None
        run.observer_s, run.owned, run.cleanup = 0.0, {}, Mock()
        run.sampler = soak.bench.ResourceSampler(5, read=run.read)
        rows = {5: ("server", 1, 1)}
        with patch.object(soak.bench.time, "perf_counter", side_effect=[0, 3e-6, 3e-6, 6e-6, 6e-6, 9e-6]), \
                patch.object(soak.bench, "process_tree", side_effect=[rows, None, rows]), \
                patch.object(soak.bench, "logs", return_value=""):
            run.sampler.sample()
            run.sampler.sample()
            run.resources()
            run.finish()
        cost = run.result["observer_cost"]
        self.assertEqual(cost["passes"], 2)
        self.assertAlmostEqual(cost["seconds"], 0.000009)
        self.assertAlmostEqual(cost["mean_us"], 9.0)

    def test_capture_records_final_masks_and_rejects_bad_placement(self):
        summary = {"processes": [], "passes": 1, "failed_passes": 0, "unobserved_workers": 0}

        def init(run, exe, project, queries, result, deadline, mover, max_analyses):
            self.assertEqual(max_analyses, 100)
            run.s = Mock(proc=Mock(pid=5), transcript=[], err=Mock(closed=True))
            run.s.shutdown.side_effect = shutdown_error
            run.result, run.findings = result, result["findings"]
            run.mover, run.publications = mover, Mock(count=0)
            run.sampler, run.cleanup = Mock(stop=Mock(return_value=summary), sample_seconds=0.0), Mock()
            run.workers = Mock(findings=[], summary=Mock(return_value={"started": 1, "reasons": {}}))
            run.trace, run.record = Mock(return_value=""), Mock()
            run.where = {"action": "shutdown"}

        bounds = {"text_cache_pressure": {"ok": True}, "inactive_eviction_required": {"ok": True},
                  "main_completions": {"measured": 0, "expected": 0}}
        wrong_cpu = [["worker on another CPU at the end of the session", 7, [12]]]
        for mask, used, problems, output_name, shutdown_fails in (
                (14, 5_000_000, [], "soak.json", False),
                (12, 1_000_000, wrong_cpu, "soak.json", False),
                (14, 5_000_001, [["worker CPU time before its move exceeds the limit", 7, 5_000_001]], "soak.json", False),
                (12, 1_000_000, wrong_cpu, "soak.json", True),
                (12, 1_000_000, wrong_cpu, "-", True),
                (14, 1_000_000, [], "-", True)):
            with self.subTest(mask=mask, used=used, output=output_name, shutdown_fails=shutdown_fails), \
                    tempfile.TemporaryDirectory(dir=ROOT) as temp:
                output = "-" if output_name == "-" else Path(temp) / output_name
                shutdown_error = soak.Deadline("the whole-run deadline passed") if shutdown_fails else None
                project = {"base": Path(temp), "config": {}}
                exe = stand_in(temp, """import sys
assert sys.argv[1:] == ["--help"]
print("    Replace the analysis worker after n analyses (default 100).")
""")
                with worker_capture(soak.bench, "bench-memory-soak.py", output, mask, used,
                                    "--exe", str(exe), "--work-dir", temp), \
                        patch.object(soak.states, "Corpus", return_value=Mock(inputs={})), \
                        patch.object(soak.sessions, "pressure_project", return_value=(project, None, [], 0)), \
                        patch.object(soak, "verify_compiler_inputs"), \
                        patch.object(soak, "input_bounds", return_value={}), patch.object(soak, "bounds", return_value=bounds), \
                        patch.object(soak.Soak, "__init__", init), patch.object(soak.Soak, "start"), \
                        patch.object(soak.Soak, "cycle"), contextlib.redirect_stderr(io.StringIO()), \
                        contextlib.redirect_stdout(io.StringIO()) as stdout:
                    if shutdown_fails:
                        with self.assertRaisesRegex(soak.Deadline, "the whole-run deadline passed"):
                            soak.main()
                    elif problems:
                        with self.assertRaises(SystemExit) as raised:
                            soak.main()
                        self.assertEqual(raised.exception.code, 1)
                    else:
                        soak.main()
                if output == "-":
                    if not problems:
                        self.assertEqual(stdout.getvalue(), "")
                        continue
                    capture = json.loads(stdout.getvalue())
                else:
                    path = output.with_suffix(".json.failure.json") if shutdown_fails else output
                    capture = json.loads(path.read_text())
                self.assertEqual(capture["configuration"]["server_options"], [])
                self.assertEqual(capture["configuration"]["limits"]["max_analyses"], 100)
                self.assertEqual(capture["final_resources"][1]["cpus_allowed"], [mask])
                self.assertEqual(capture["worker_cpu"]["moved_at_end"], 1)
                self.assertEqual(capture["worker_cpu"]["moves"][0]["cpu_before_move_ns"], used)
                self.assertEqual(capture["worker_cpu"]["moves"][0]["cpu_at_move_ns"], used)
                findings = [{"bound": "worker_cpu", "detail": p} for p in problems]
                if shutdown_fails:
                    self.assertIn("the whole-run deadline passed", capture["error"])
                    findings.append({"bound": "deadline", "detail": ["the whole-run deadline passed"],
                                     "at": {"action": "shutdown"}})
                self.assertEqual(capture["findings"], findings)


def stand_in(directory, body):
    """An executable Python script that stands in for the server."""
    path = Path(directory) / "stand-in"
    path.write_text("#!" + sys.executable + "\n" + body)
    path.chmod(0o755)
    return path


def running(pid):
    """Whether {pid} exists and hasn't exited."""
    stat = soak.bench.optional_file(f"/proc/{pid}/stat")
    return bool(stat) and stat.rsplit(")", 1)[1].split()[0] not in ("Z", "X")


@unittest.skipUnless(sys.platform.startswith("linux"), "process groups are checked through /proc")
class ProcessTest(unittest.TestCase):
    def test_worker_started_while_closing_is_ended(self):
        # The stand-in ignores its closed input for longer than the grace
        # period and starts a child in it, as a server could start a worker.
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "child"
            exe = stand_in(temp, f"""import os, signal, subprocess, sys
sys.stdin.buffer.read()
child = subprocess.Popen([sys.executable, "-c", "import signal; signal.pause()"])
open({str(marker)!r} + ".tmp", "w").write(str(child.pid))
os.rename({str(marker)!r} + ".tmp", {str(marker)!r})
signal.pause()
""")
            session = soak.DeadlineSession(exe, lambda: 5)
            try:
                group = soak.stop_group(session.proc, grace_s=1)
            finally:
                session.close()
            child = int(marker.read_text())
            self.assertIn(child, group["members"], "the child started in the grace period")
            self.assertEqual(group["survivors"], [])
            self.assertFalse(running(child))
            self.assertFalse(running(session.proc.pid))
            self.assertEqual(soak.group_members(session.proc.pid), [])

    def test_soak_cleanup_ends_a_worker_started_while_closing(self):
        # Soak.cleanup's own path, with the server's five-second grace period.
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "child"
            exe = stand_in(temp, f"""import os, signal, subprocess, sys
sys.stdin.buffer.read()
child = subprocess.Popen([sys.executable, "-c", "import signal; signal.pause()"])
open({str(marker)!r}, "w").write(str(child.pid))
signal.pause()
""")
            run = soak.Soak.__new__(soak.Soak)
            run.exe, run.owned, run.result, run.findings = exe, {}, {}, []
            run.s = soak.DeadlineSession(exe, lambda: 5)
            run.sampler = soak.bench.ResourceSampler(run.s.proc.pid, read=lambda: {})
            run.cleanup()
            child = int(marker.read_text())
            self.assertFalse(running(child))
            self.assertEqual((run.result["cleanup"]["group"]["survivors"], run.findings), ([], []))

    def test_group_of_an_exited_server_is_still_ended(self):
        # The server exits at once, leaving its child in the group.
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "child"
            exe = stand_in(temp, f"""import subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import signal; signal.pause()"])
open({str(marker)!r}, "w").write(str(child.pid))
""")
            session = soak.DeadlineSession(exe, lambda: 5)
            session.proc.wait(5)
            try:
                group = soak.stop_group(session.proc, grace_s=0)
            finally:
                session.close()
            child = int(marker.read_text())
            self.assertEqual((group["members"], group["survivors"]), ([child], []))
            self.assertFalse(running(child))

    def test_write_to_a_server_that_never_reads_ends_at_its_deadline(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = stand_in(temp, "import signal\nsignal.pause()\n")
            session = soak.DeadlineSession(exe, lambda: 0.5)
            try:
                start = time.monotonic()
                # Larger than the pipe, like the descriptor step's configuration.
                with self.assertRaises(soak.WriteDeadline) as raised:
                    session.send("textDocument/didOpen", {"padding": "x" * (256 * 1024)}, request=False)
                self.assertLess(time.monotonic() - start, 3)
                self.assertEqual(raised.exception.bound, "deadline")
                written, total = raised.exception.args[0][1:]
                self.assertLess(written, total)
            finally:
                self.assertEqual(soak.stop_group(session.proc, grace_s=0)["survivors"], [])
                session.close()


if __name__ == "__main__":
    unittest.main()
