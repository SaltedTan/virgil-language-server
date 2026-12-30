#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Failures must never become successful low-latency samples."""
import argparse
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
from worker_cpu_fixture import START, fake_mover, worker_capture

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("bench", ROOT / "scripts/bench-lsp.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


# An appended semantic edit that repeats each project's body-edit anchor.
PARSE_WORK_DUPLICATE = {name: "\n// " + edits["body_edit"][0] + "\n" for name, edits in bench.PARSE_WORK_EDITS.items()}


class ValidationTest(unittest.TestCase):
    def setUp(self):
        self.project = json.loads(bench.corpus.MANIFEST.read_text())["projects"]["small"]
        self.block = bench.Block(ROOT / "build/virgil-lsp", self.project,
                                 argparse.Namespace(warmups=0, operations=1), {})
        self.snapshot = {"generation": 1, "diagnostics": [], "documentVersions": [
            {"uri": uri, "version": 1 if uri == self.block.uri else None, "current": True}
            for uri in self.block.uris]}

    def test_snapshot_rejects_empty_stale_and_wrong_version(self):
        self.block.snapshot(self.snapshot)
        for result in (None, {**self.snapshot, "documentVersions": []}):
            # None normally asks for inspection; use a fake reply to avoid a process.
            self.block.request = lambda *args: None
            with self.assertRaises(AssertionError):
                self.block.snapshot(result)
        for field, value in (("version", 0), ("version", True), ("version", 1.0), ("current", False), ("current", 1)):
            stale = copy.deepcopy(self.snapshot)
            current = next(d for d in stale["documentVersions"] if d["uri"] == self.block.uri)
            current[field] = value
            with self.assertRaises(AssertionError):
                self.block.snapshot(stale)

    def test_complete_snapshot_precondition_needs_the_member_unless_the_build_predates_selections(self):
        complete, partial = {**self.snapshot, "complete": True}, {**self.snapshot, "complete": False}
        self.assertIs(self.block.snapshot(complete, complete=True), complete)
        self.block.snapshot(partial)  # Only the navigation precondition asks for a complete snapshot.
        for result in (partial, {**self.snapshot, "complete": 1}):
            with self.subTest(result=result), self.assertRaises(AssertionError):
                self.block.snapshot(result, complete=True)
        for revision, protocol, accepted in (("unknown", None, False), ("01226b9b^", 18, True),
                                             ("01226b9b", 19, False), ("later", 20, False)):
            block = bench.Block(self.block.exe, self.project, self.block.args, {}, protocol=protocol)
            with self.subTest(revision=revision, protocol=protocol):
                block.snapshot(complete, complete=True)
                if accepted:
                    self.assertTrue(block.snapshot_complete(self.snapshot))
                    block.snapshot(self.snapshot, complete=True)
                else:
                    with self.assertRaisesRegex(AssertionError, "not known to predate"):
                        block.snapshot(self.snapshot, complete=True)
                self.assertFalse(block.snapshot_complete(partial))

    def test_protocol_version_comes_from_metadata_or_the_builds_own_matching_source(self):
        directory = Path(tempfile.mkdtemp(dir=ROOT))
        self.addCleanup(shutil.rmtree, directory)
        source = directory / bench.PROTOCOL_SOURCE
        source.parent.mkdir(parents=True)
        source.write_text("component AnalysisWire {\n\tdef PROTOCOL_VERSION = 18;\n}\n")
        exe = directory / "build/bench/virgil-lsp"
        older = {"commands": {"virgil-lsp": ["scripts/v3c.sh", "-output=build/bench", "src/main.v3"]},
                 "source_sha256": {bench.PROTOCOL_SOURCE: bench.corpus.sha256(source.read_bytes())}}
        absolute = {**older, "commands": {"virgil-lsp": ["-output=" + str(exe.parent)]}}
        self.assertEqual(bench.analysis_protocol(exe, {**older, "analysis_protocol_version": 19}), (19, "metadata"))
        self.assertEqual(bench.analysis_protocol(exe, older), (18, "source"))
        self.assertEqual(bench.analysis_protocol(exe, absolute), (18, "source"))
        unknown = (None, None)
        self.assertEqual(bench.analysis_protocol(exe, None), unknown)  # A smoke run without metadata.
        self.assertEqual(bench.analysis_protocol(directory / "elsewhere/virgil-lsp", older), unknown)
        self.assertEqual(bench.analysis_protocol(exe, {**older, "commands": {}}), unknown)
        self.assertEqual(bench.analysis_protocol(exe, {**older, "source_sha256": {}}), unknown)
        source.write_text("component AnalysisWire {\n\tdef PROTOCOL_VERSION = 19;\n}\n")  # Not the built source.
        self.assertEqual(bench.analysis_protocol(exe, older), unknown)
        self.assertEqual(bench.analysis_protocol(exe, absolute), unknown)

    def test_definition_rejects_empty_and_wrong_target(self):
        good = bench.location(self.project["definition"])
        self.block.definition(good)
        for result in (None, [], {**good, "uri": self.block.uris[1]}):
            with self.assertRaises(AssertionError):
                self.block.definition(result)

    def test_references_after_edit_repeats_late_restores_and_rejects_late_requests(self):
        args, (exe,) = bench.parse_args(["--smoke", "--cpu", "none"])
        # Each case: the references phase's restore durations, one for each
        # attempt; the second snapshot's and the send's durations; and the
        # rejected delay in milliseconds, or the sample's late_restores.
        for restores, snapshot_seconds, send_seconds, rejected_ms, late in (
                ([0.625], 0, 0, None, 0),
                ([0.85], 0, 0.049, None, 0),
                ([0.95, 0.625], 0, 0, None, 1),
                ([0.95, 1.5, 0.5], 0, 0, None, 2),
                ([0.95] * 3 + [0.5], 0, 0, 950.0, None),
                ([0.775] * 3 + [0.5], 0.0625, 0, 900.0, None),
                ([0.89], 0, 0.03, 920.0, None)):
            row = {"build": 0, "project": "small", "samples": [], "processes": []}
            block = bench.Block(exe, self.project, args, row)
            now = 0.0
            phase = False
            pending = list(restores)
            edits = []
            references_sent = []
            references_awaited = []

            def send(method, params=None, request=True):
                nonlocal now
                if method == "textDocument/didChange" and phase:
                    edits.append(params["contentChanges"][0]["text"])
                if request and method == "textDocument/references" and phase:
                    now += send_seconds
                    references_sent.append(params)
                return method

            def result(method, timeout):
                nonlocal now
                if method == "textDocument/definition" and phase and pending:
                    now += pending.pop(0)
                if method == "textDocument/references":
                    if phase:
                        references_awaited.append(method)
                        now += 2.25
                    return list(map(bench.location, self.project["references"]))
                if method == "textDocument/hover":
                    return {"contents": {"kind": "plaintext", "value": self.project["hover_prefix"]},
                            "range": self.project["query"]["range"]}
                if method == "textDocument/prepareRename":
                    return {"placeholder": self.project["query"]["token"], "range": self.project["query"]["range"]}

            def snapshot(**kwargs):
                nonlocal now
                if phase:
                    now += snapshot_seconds
                return {"complete": True}

            def diagnostic(kind, extra=""):
                # The references phase follows the one semantic diagnostic.
                nonlocal phase
                phase = phase or kind == "semantic"

            with self.subTest(restores=restores, snapshot_seconds=snapshot_seconds, send_seconds=send_seconds), \
                    tempfile.TemporaryFile(dir=ROOT) as log, \
                    mock.patch.object(bench, "Session", return_value=mock.Mock(
                        err=log, proc=mock.Mock(pid=25), send=send, result=result)), \
                    mock.patch.object(bench, "resources", return_value={}), \
                    mock.patch.object(bench.time, "monotonic", side_effect=lambda: now), \
                    mock.patch.multiple(block, initialize=mock.DEFAULT, analysis=mock.DEFAULT, definition=mock.DEFAULT,
                                        validate_rename=mock.DEFAULT, validate_completion=mock.DEFAULT,
                                        validate_diagnostic=mock.DEFAULT, diagnostic=diagnostic, snapshot=snapshot):
                if rejected_ms is None:
                    block.run()
                    self.assertEqual(references_awaited, ["textDocument/references"])
                    self.assertEqual([(sample["complete_before"], sample["late_restores"]) for sample in row["samples"]
                                      if sample["scenario"] == "references_after_edit"], [(True, late)])
                    self.assertEqual(pending, [])
                else:
                    with self.assertRaisesRegex(AssertionError, "restore-to-flush delay") as raised:
                        block.run()
                    scenario, iteration, _, delay, rejected_limit = raised.exception.args[0]
                    self.assertEqual((scenario, iteration, delay, rejected_limit),
                                     ("references_after_edit", 0, rejected_ms, 900))
                    self.assertEqual(pending, [] if send_seconds else [0.5])
                    self.assertEqual(references_awaited, [])
                    self.assertFalse(any(sample["scenario"] == "references_after_edit" for sample in row["samples"]))
                if rejected_ms is None:
                    self.assertEqual(edits.pop(), block.text)
                self.assertEqual(len(edits), len(restores) - len(pending))
                self.assertEqual(len(set(edits)), len(edits))
                # A request is sent only after a restore within the limit.
                self.assertEqual(len(references_sent), 1 if send_seconds or rejected_ms is None else 0)

    def test_completion_rejects_fast_keyword_fallback_and_wrong_detail(self):
        item = {"label": self.project["completion_label"], "kind": 6,
                "detail": self.project["hover_prefix"]}
        self.block.validate_completion({"items": [item]})
        for result in (None, {"items": []}, {"items": [{**item, "kind": 14}]},
                       {"items": [{**item, "detail": "wrong"}]}):
            with self.assertRaises(AssertionError):
                self.block.validate_completion(result)

    def test_rename_requires_all_edits_and_current_version(self):
        good = {"documentChanges": [{"textDocument": {"uri": self.block.uri, "version": 1},
                                    "edits": [{"newText": self.project["rename_to"], "range": s["range"]}
                                              for s in self.project["references"]]}]}
        self.block.validate_rename(good)
        missing = copy.deepcopy(good)
        missing["documentChanges"][0]["edits"].pop()
        for version in (0, True, 1.0):
            stale = copy.deepcopy(good)
            stale["documentChanges"][0]["textDocument"]["version"] = version
            with self.subTest(version=version), self.assertRaises(AssertionError):
                self.block.validate_rename(stale)
        for result in (None, {"documentChanges": []}, missing):
            with self.assertRaises(AssertionError):
                self.block.validate_rename(result)

    def test_diagnostics_reject_clear_wrong_error_and_stale_version(self):
        good = {"uri": self.block.uri, "version": 1,
                "diagnostics": [self.project["edits"]["semantic"]["expected"]]}
        self.block.validate_diagnostic("semantic", good)
        for result in ({**good, "version": 0}, {**good, "version": True}, {**good, "version": 1.0},
                       {**good, "diagnostics": []},
                       {**good, "diagnostics": [self.project["edits"]["syntax"]["expected"]]}):
            with self.assertRaises(AssertionError):
                self.block.validate_diagnostic("semantic", result)

    def test_error_analysis_requires_expected_diagnostic_and_current_sources(self):
        diagnostics = [{"path": "main.v3", "kind": "UnresolvedIdentifier", "message": "missing name"}]
        good = {**self.snapshot, "diagnostics": diagnostics}
        self.block.analysis(good, diagnostics)
        for result in ({**good, "generation": 2, "diagnostics": []},
                       {**good, "generation": 2, "documentVersions": []},
                       {**good, "generation": 2, "diagnostics": [{**diagnostics[0], "kind": "ParseError"}]}):
            with self.assertRaises(AssertionError):
                self.block.analysis(result, diagnostics)
        with self.assertRaises(AssertionError):
            self.block.analysis(good, diagnostics)  # Repeated generation.

    def test_generated_corpus_matches_the_pin(self):
        pinned, projects = bench.corpus.validate(strict=False)
        current = bench.corpus.generate(projects, pinned["virgil_source_revision"])
        self.assertEqual(current, {**pinned, "projects": {name: pinned["projects"][name] for name in projects}})

    def test_raw_probe_records_do_not_merge_server_and_worker(self):
        parsed = bench.probes("BENCH server 7 gc_count 1\nBENCH worker 7 gc_count 0\n")
        self.assertEqual([(p["process"], p["value"]) for p in parsed], [("server", 1), ("worker", 0)])

    def publications(self, *params):
        # A fake session: receive() replays publications, then times out as Session does.
        queue = [{"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics", "params": p} for p in params]
        def receive(deadline):
            assert queue, "timed out waiting for a protocol reply"
            return queue.pop(0)
        self.block.s = mock.Mock(receive=receive)
        return self.block.first_publication(0, 0)

    def test_first_semantic_publication_ignores_parser_clear_wrong_version_and_uri(self):
        expected = self.project["edits"]["semantic"]["expected"]
        good = {"uri": self.block.uri, "version": 1, "diagnostics": [expected]}
        earlier = ({**good, "diagnostics": []}, {**good, "version": 2}, {**good, "version": None},
                   {**good, "version": True}, {**good, "version": 1.0}, {**good, "uri": self.block.uris[1]},
                   {**good, "diagnostics": [self.project["edits"]["syntax"]["expected"]]},
                   {**good, "diagnostics": [{**expected, "range": self.project["query"]["range"]}]},
                   {**good, "diagnostics": [expected, expected]})
        _, seen = self.publications(*earlier, good)
        self.assertEqual([(p["uri"], p["version"], p["codes"]) for p in seen],
                         [(p["uri"], p["version"], [d["code"] for d in p["diagnostics"]]) for p in earlier])
        for bad in earlier:
            with self.subTest(bad=bad), self.assertRaisesRegex(AssertionError, "timed out"):
                self.publications(bad)

    def test_first_semantic_publication_rejects_server_requests(self):
        self.block.s = mock.Mock(receive=lambda deadline: {"jsonrpc": "2.0", "id": 1, "method": "workspace/configuration"})
        with self.assertRaisesRegex(AssertionError, "unexpected pending request"):
            self.block.first_publication(0, 0)

    def test_parse_work_publication_needs_the_current_versions_nonempty_list(self):
        expected = self.project["edits"]["semantic"]["expected"]
        self.block.version = 3
        good = {"uri": self.block.uri, "version": 3, "diagnostics": [expected]}
        # The parser's empty list and a configuration change's clearing come first.
        earlier = ({**good, "diagnostics": []}, {**good, "version": 2}, {**good, "version": 3.0},
                   {**good, "uri": self.block.uris[1]})
        queue = [{"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics", "params": p} for p in (*earlier, good)]
        self.block.s = mock.Mock(receive=lambda deadline: queue.pop(0))
        self.assertIs(self.block.publication(), good)
        self.block.s = mock.Mock(receive=lambda deadline: {"jsonrpc": "2.0", "id": 1, "method": "workspace/configuration"})
        with self.assertRaisesRegex(AssertionError, "unexpected pending request"):
            self.block.publication()

    def test_parse_work_edits_change_the_text_and_keep_every_line(self):
        projects = json.loads(bench.corpus.MANIFEST.read_text())["projects"]
        self.assertEqual(set(bench.PARSE_WORK_EDITS), set(projects))
        for name, project in projects.items():
            with self.subTest(project=name):
                if not (ROOT / project["query"]["path"]).exists() or not (ROOT / "vendor/virgil" / bench.PARSE_WORK_MEMBER).exists():
                    self.skipTest("vendor/virgil is not initialized")
                inputs = bench.parse_work_inputs(name, project)
                self.assertEqual(set(inputs["edits"]), {"body_edit", "signature_edit"})
                oracle = inputs["oracle"]
                self.assertEqual(inputs["oracle_sha256"], hashlib.sha256(oracle.encode()).hexdigest())
                for scenario, edit in inputs["edits"].items():
                    with self.subTest(scenario=scenario):
                        first, second = edit["texts"]
                        self.assertNotEqual(first, oracle)
                        self.assertNotEqual(second, first)
                        for text in edit["texts"]:
                            self.assertEqual(oracle.count("\n"), text.count("\n"))
                        self.assertEqual(edit["sha256"], [hashlib.sha256(t.encode()).hexdigest() for t in edit["texts"]])
                with self.assertRaisesRegex(AssertionError, "must occur once"):
                    bench.parse_work_inputs(name, {**project, "edits": {"semantic": {"append": PARSE_WORK_DUPLICATE[name]}}})

    def test_editor_session_input_inserts_corpus_text_before_the_anchor(self):
        projects = json.loads(bench.corpus.MANIFEST.read_text())["projects"]
        for name, project in projects.items():
            with self.subTest(project=name):
                path = ROOT / project["query"]["path"]
                if not path.exists():
                    self.skipTest("vendor/virgil is not initialized")
                text = path.read_text()
                inputs = bench.editor_session_input(name, project, text)
                data = text.encode()
                token = project["query"]["token"].encode()
                self.assertEqual(inputs["prefix"] + inputs["suffix"], data)
                self.assertEqual(inputs["line"], project["query"]["range"]["start"]["line"])
                self.assertEqual(inputs["prefix"].count(b"\n"), project["query"]["range"]["start"]["line"])
                self.assertTrue(inputs["prefix"].endswith(b"\n"))
                rest = data.splitlines(keepends=True)[inputs["line"]]
                indent = rest[:len(rest) - len(rest.lstrip(b"\t "))]
                self.assertEqual(inputs["typed"],
                                 indent + b"var benchA = " + token + b";\n" +
                                 indent + b"var benchB = benchA;\n")
                semantic = project["edits"]["semantic"]
                self.assertEqual(inputs["append"], semantic["append"].encode())
                expected = copy.deepcopy(semantic["expected"])
                for end in ("start", "end"):
                    expected["range"][end]["line"] += 2
                self.assertEqual(inputs["expected"], expected)
        with self.assertRaisesRegex(AssertionError, "ASCII"):
            bench.editor_session_input("bad", {**self.project, "query": {**self.project["query"], "token": "é"}},
                                       "é")

    def test_editor_session_body_oracle_puts_the_unresolved_name_inside_the_edited_body(self):
        projects = json.loads(bench.corpus.MANIFEST.read_text())["projects"]
        for name, project in projects.items():
            with self.subTest(project=name):
                path = ROOT / project["query"]["path"]
                if not path.exists():
                    self.skipTest("vendor/virgil is not initialized")
                text = path.read_text()
                end = bench.editor_session_input(name, project, text)
                inputs = bench.editor_session_input(name, project, text, "body")
                data, line = text.encode(), project["query"]["range"]["start"]["line"]
                rest = data.splitlines(keepends=True)[line]
                indent = rest[:len(rest) - len(rest.lstrip(b"\t "))]
                self.assertEqual((inputs["prefix"], inputs["typed"], inputs["line"]),
                                 (end["prefix"], end["typed"], end["line"]))
                self.assertEqual(inputs["append"], b"")
                oracle = indent + b"var benchMissing = benchUnresolved;\n"
                self.assertEqual(inputs["suffix"], oracle + end["suffix"])
                # The diagnostic's range covers the unresolved name in the final text.
                final = (inputs["prefix"] + inputs["typed"] + inputs["suffix"]).decode().split("\n")
                expected, semantic = inputs["expected"], project["edits"]["semantic"]["expected"]
                span = expected["range"]
                self.assertEqual(span["start"]["line"], line + 2)
                self.assertEqual(span["end"]["line"], line + 2)
                self.assertEqual(final[line + 2][span["start"]["character"]:span["end"]["character"]],
                                 "benchUnresolved")
                self.assertEqual({k: v for k, v in expected.items() if k != "range"},
                                 {k: v for k, v in semantic.items() if k != "range"})
        with self.assertRaisesRegex(AssertionError, "unknown editor oracle"):
            bench.editor_session_input("small", self.project, (ROOT / self.project["query"]["path"]).read_text(),
                                       "middle")
        other = copy.deepcopy(self.project)
        other["edits"]["semantic"]["append"] = "\ndef benchMissing = benchElsewhere;\n"
        with self.assertRaisesRegex(AssertionError, "not its unresolved name"):
            bench.editor_session_input("small", other, (ROOT / self.project["query"]["path"]).read_text(), "body")

    def replay_editor_session(self, mode, invalid=None, query_reply=None, *, key_ms=100, events=None,
                              hint_retry=None, completion_stall=False, contexts=None, write_ms=None,
                              oracle=None, texts=None):
        block = self.block
        argv = ["--editor-session", "--editor-hints", mode, "--key-ms", str(key_ms)]
        block.args, _ = bench.parse_args(argv + (["--editor-oracle", oracle] if oracle else []))
        block.row = {"project": "small", "samples": []}
        now = 0
        messages, requested, cancelled = [], [], []
        stalled_notification = None
        final_text_sent = False
        empty_final_hint = hint_retry is not None
        if oracle == "body":
            final_marker = "\t\tvar benchB = benchA;\n\t\tvar benchMissing = benchUnresolved;\n\t\treturn"
            expected = {**copy.deepcopy(self.project["edits"]["semantic"]["expected"]), "range": {
                "start": {"line": 7, "character": 21}, "end": {"line": 7, "character": 36}}}
        else:
            final_marker = "\t\tvar benchB = benchA;\n\t\treturn"
            expected = copy.deepcopy(self.project["edits"]["semantic"]["expected"])
            for end in ("start", "end"):
                expected["range"][end]["line"] += 2

        def receive(_session, deadline):
            nonlocal now
            limit = now if deadline is None else round(deadline * 1e9)
            messages.sort(key=lambda entry: entry[0])
            if messages and messages[0][0] <= limit:
                received, msg = messages.pop(0)
                now = max(now, received)
                if msg is stalled_notification:
                    now += 70_000_000
                return msg
            now = max(now, limit)
            raise AssertionError("server did not answer before the deadline")

        def send(method, params, request=True):
            nonlocal now, stalled_notification, final_text_sent, empty_final_hint
            if write_ms is not None:
                now += write_ms.get(method, 0) * 1_000_000
            if events is not None:
                events.append((method, now))
            if method == "textDocument/didChange":
                if texts is not None:
                    texts.append(params["contentChanges"][0]["text"])
                if final_marker in params["contentChanges"][0]["text"]:
                    final_text_sent = True
                    messages.append((now + 25_000_000, {"method": "textDocument/publishDiagnostics", "params": {
                        **params["textDocument"], "diagnostics": [expected]}}))
                    log.write(b"virgil-lsp: discarded analysis 1 of project small: its input changed\n")
                    log.flush()
                return
            if method == "$/cancelRequest":
                id = params["id"]
                cancelled.append(id)
                if not any(msg.get("id") == id for _, msg in messages):
                    messages.append((now + 10_000_000, {"id": id, "error": {"code": -32800, "message": "cancelled"}}))
                return
            id = len(requested) + 1
            requested.append(method)
            delay = 10_000_000
            if method == "textDocument/completion":
                if contexts is not None:
                    contexts.append(params["context"])
                position = params["position"]
                site = (position["line"], position["character"])
                result = {"isIncomplete": False, "items": []}
                if site == (5, 16):
                    if query_reply is None:
                        return id
                    result = query_reply
                    if completion_stall:
                        stalled_notification = {"method": "textDocument/publishDiagnostics", "params": {
                            "uri": block.uri, "version": block.version, "diagnostics": []}}
                        messages.append((now + 1_000_000, stalled_notification))
                        delay = 1_000_000
                elif completion_stall and site == (5, 17):
                    delay = 0
                elif site == (6, 3):
                    result = [{"label": "total", "kind": 6, "detail": "var total: int"}]
                elif site == (6, 16):
                    delay = 3_000_000_000
                    result = [{"label": "benchA", "kind": 6}]
            elif method == "textDocument/inlayHint":
                result = [{"position": {"line": 5, "character": 11}, "label": ": int", "kind": 1}]
                if final_text_sent and empty_final_hint:
                    empty_final_hint = False
                    result = []
                    if hint_retry == "refresh":
                        messages.append((now + 30_000_000, {"id": "refresh-1", "method": "workspace/inlayHint/refresh"}))
            else:
                self.assertEqual(method, "textDocument/semanticTokens/full")
                result = {"data": [5, 6, 6, 1, 0]}
            msg = {"id": id, "result": result}
            if invalid and method == invalid[0]:
                msg = invalid[1](msg)
            messages.append((now + delay, msg))
            return id

        def acknowledge(frame):
            reply = json.loads(frame.split(b"\r\n\r\n", 1)[1])
            self.assertEqual(reply, {"jsonrpc": "2.0", "id": "refresh-1", "result": None})
            events.append(("refresh acknowledgement", now))

        with tempfile.TemporaryFile(dir=ROOT) as log, mock.patch.object(block, "restore"), \
                mock.patch.object(bench.Session, "receive", receive), \
                mock.patch.object(bench, "time", monotonic_ns=lambda: now):
            block.s = bench.HintsSession.__new__(bench.HintsSession)
            block.s.err, block.s.proc, block.s.refreshes = log, mock.Mock(pid=127), []
            block.s.send, block.s.raw = send, acknowledge
            block.editor_session(0)
            block.row.update(build=0, processes=[{"_session_id": block.session_id, "pid": 127,
                                                 "stderr": bench.logs(block.s)}])
            bench.record_complete_analyses([block.row])
        return block.row["samples"][0], requested, cancelled

    def test_editor_session_emits_documented_sample_for_each_hint_mode(self):
        for mode in ("every-change", "after-typing"):
            with self.subTest(mode=mode):
                sample, requested, cancelled = self.replay_editor_session(mode)
                self.assertEqual(set(sample), {"scenario", "iteration", "warmup", "version", "server_pid", "keys",
                    "changes", "completion_requests", "completion_names", "completion_keywords_only",
                    "completion_empty_incomplete", "completion_empty", "completion_cancelled", "names_latency_ms",
                    "word_first_names_ms", "hints_ms", "tokens_ms", "diagnostic_latency_ms", "discarded_analyses",
                    "worker_replacements", "request_ids", "probes", "complete_analyses"})
                self.assertEqual(sample["scenario"], "editor_session")
                self.assertEqual(sample["keys"], len("\t\tvar benchA = total;\n\t\tvar benchB = benchA;\n"))
                self.assertEqual((sample["completion_requests"], sample["completion_names"],
                                  sample["completion_empty"], sample["completion_cancelled"]), (6, 2, 3, 2))
                self.assertEqual(len(cancelled), 2)
                self.assertEqual(sample["discarded_analyses"], 1)
                self.assertEqual(sample["request_ids"], list(range(1, len(requested) + 1)))
                self.assertEqual(requested.count("textDocument/inlayHint"), sample["changes"] if mode == "every-change" else 1)
                self.assertEqual(sample["word_first_names_ms"], {"total": None, "benchA": 3000.0})
                self.assertAlmostEqual(sample["tokens_ms"] - sample["hints_ms"], 200.0)
                self.assertAlmostEqual(sample["diagnostic_latency_ms"] - sample["hints_ms"], 15.0)

    def test_editor_session_body_oracle_types_beside_the_unresolved_name(self):
        texts = []
        sample, requested, _ = self.replay_editor_session("every-change", oracle="body", texts=texts)
        self.assertEqual(sample["keys"], len("\t\tvar benchA = total;\n\t\tvar benchB = benchA;\n"))
        self.assertEqual(requested.count("textDocument/inlayHint"), sample["changes"])
        self.assertIsNotNone(sample["diagnostic_latency_ms"])
        self.assertEqual(len(texts), sample["changes"])
        for text in texts:
            self.assertIn("\t\tvar benchMissing = benchUnresolved;\n\t\treturn", text)
            self.assertNotIn("def benchMissing", text)
        # The default oracle's publication doesn't end a session with the body oracle.
        with self.assertRaises(AssertionError):
            self.block.validate_diagnostic("semantic", {"uri": self.block.uri, "version": self.block.version,
                                                        "diagnostics": [self.project["edits"]["semantic"]["expected"]]},
                                           bench.editor_session_input("small", self.project, self.block.text,
                                                                      "body")["expected"])

    def test_editor_session_coalesces_final_change_unless_the_final_hint_needs_it(self):
        for mode in ("every-change", "after-typing"):
            with self.subTest(mode=mode):
                events = []
                self.replay_editor_session(mode, key_ms=10, events=events)
                changes = [at for method, at in events if method == "textDocument/didChange"]
                hints = [at for method, at in events if method == "textDocument/inlayHint"]
                tokens = [at for method, at in events if method == "textDocument/semanticTokens/full"]
                if mode == "every-change":
                    self.assertEqual(changes[-1] - changes[-2], 150_000_000)
                else:
                    self.assertLess(changes[-1] - changes[-2], 150_000_000)
                self.assertEqual(hints[-1], changes[-1])
                self.assertEqual(tokens, [changes[-1] + 200_000_000])

    def test_editor_deadlines_start_after_delayed_writes(self):
        events = []
        self.replay_editor_session("every-change", key_ms=10, events=events,
                                   write_ms={"textDocument/didChange": 40})
        changes = [at for method, at in events if method == "textDocument/didChange"]
        self.assertEqual(changes[-1] - changes[-2], 190_000_000)

        events = []
        sample, _, _ = self.replay_editor_session("after-typing", key_ms=400, events=events, hint_retry="timer",
            write_ms={"textDocument/didChange": 40, "textDocument/inlayHint": 40, "textDocument/completion": 40})
        change = None
        for method, at in events:
            if method == "textDocument/didChange":
                change = at
            elif method == "textDocument/semanticTokens/full":
                self.assertEqual(at - change, 200_000_000)
        hints = [at for method, at in events if method == "textDocument/inlayHint"]
        self.assertEqual(hints[1] - hints[0], 90_000_000)
        self.assertEqual(sample["names_latency_ms"][0], 10.0)

    def test_empty_final_hint_retries_before_the_token_timer(self):
        for mode in ("every-change", "after-typing"):
            for wake, retry_ms in (("timer", 50), ("refresh", 30)):
                with self.subTest(mode=mode, wake=wake):
                    events = []
                    self.replay_editor_session(mode, key_ms=10, events=events, hint_retry=wake)
                    hints = [at for method, at in events if method == "textDocument/inlayHint"]
                    tokens = next(at for method, at in events if method == "textDocument/semanticTokens/full")
                    self.assertEqual(hints[-1] - hints[-2], retry_ms * 1_000_000)
                    self.assertLess(hints[-1], tokens)
                    acks = [at for method, at in events if method == "refresh acknowledgement"]
                    self.assertEqual(acks, [hints[-1]] if wake == "refresh" else [])

    def test_overdue_keys_process_ready_completion_before_retry_or_cancel(self):
        for incomplete in (False, True):
            with self.subTest(incomplete=incomplete):
                reply = {"isIncomplete": incomplete, "items": []}
                contexts = []
                sample, _, cancelled = self.replay_editor_session("after-typing", query_reply=reply,
                    key_ms=10, completion_stall=True, contexts=contexts)
                self.assertEqual(sample["completion_requests"], 7 if incomplete else 6)
                expected = [1, 1, 1, 3, 1, 1, 1] if incomplete else [1] * 6
                self.assertEqual(contexts, [{"triggerKind": kind} for kind in expected])
                self.assertEqual(len(cancelled), 1)

    def test_editor_poll_reads_ready_frames_without_waiting_for_missing_bytes(self):
        session = bench.HintsSession.__new__(bench.HintsSession)
        session.buffer, session.transcript, session.answered = b"", [], set()
        self.block.s = session
        message = {"jsonrpc": "2.0", "id": 1, "result": []}
        payload = json.dumps(message).encode()
        header = f"Content-Length: {len(payload)}\r\n\r\n".encode()
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd, "rb") as stdout, os.fdopen(write_fd, "wb", buffering=0) as server:
            session.proc = mock.Mock(stdout=stdout)
            server.write(header + payload[:4])
            self.assertIsNone(self.block.editor_message(None))
            server.write(payload[4:])
            self.assertEqual(self.block.editor_message(None), message)

    def test_editor_process_reserves_worker_analyses_and_only_editor_capabilities(self):
        args, _ = bench.parse_args(["--editor-session", "--error-result", "--key-ms", "400"])
        block = bench.Block(self.block.exe, self.project, args, {"project": "small"})
        with mock.patch.object(bench, "HintsSession") as editor, mock.patch.object(bench, "Session") as legacy, \
                mock.patch.object(bench, "ResourceSampler") as sampler:
            for factory in (editor, legacy):
                factory.return_value.result.return_value = {"capabilities": {}}
            block.session(editor=True)
            editor_option = editor.call_args.args[1]
            self.assertTrue(editor_option.startswith("--worker-max-analyses="))
            automatic_changes, restore, startup = 45, 1, 2
            identifier_keys = sum(map(len, ("var", "benchA", "total", "var", "benchB", "benchA")))
            completion_jobs_with_reruns = 2 * identifier_keys
            worked_bound = startup + 7 * (automatic_changes + restore + completion_jobs_with_reruns)
            self.assertGreater(int(editor_option.split("=")[1]), worked_bound)
            params = editor.return_value.send.call_args_list[0].args[1]["capabilities"]
            self.assertEqual(params["textDocument"]["completion"], {"contextSupport": True})
            self.assertEqual(params["workspace"]["inlayHint"], {"refreshSupport": True})
            sampler.assert_not_called()

            block.session()
            self.assertEqual(legacy.call_args.args[1:], ("--worker-max-analyses=190",))
            params = legacy.return_value.send.call_args_list[0].args[1]["capabilities"]
            self.assertNotIn("completion", params["textDocument"])
            self.assertEqual(params["workspace"]["inlayHint"], {"refreshSupport": False})
            sampler.assert_called_once()

    def test_editor_query_completion_accepts_array_with_expected_label_and_detail(self):
        item = {"label": "total", "kind": 6, "detail": "var total: int"}
        sample, _, _ = self.replay_editor_session("after-typing", query_reply=[item])
        self.assertEqual(sample["word_first_names_ms"]["total"], 10.0)
        with self.assertRaisesRegex(AssertionError, "editor query completion"):
            self.replay_editor_session("after-typing", query_reply=[{**item, "detail": "var total: byte"}])

    def test_editor_session_rejects_invalid_replies_before_emitting_a_sample(self):
        for invalid, problem in (
                (("textDocument/completion", lambda msg: {"id": msg["id"]}), "reply envelope"),
                (("textDocument/completion", lambda msg: {**msg, "id": float(msg["id"])}), "reply envelope"),
                (("textDocument/completion", lambda msg: {**msg, "result": {"items": [], "isIncomplete": 1}}), "isIncomplete"),
                (("textDocument/inlayHint", lambda msg: {**msg, "result": [True]}), "hint reply"),
                (("textDocument/semanticTokens/full", lambda msg: {**msg, "result": {"data": [1]}}), "tokens reply")):
            with self.subTest(problem=problem), self.assertRaisesRegex(AssertionError, problem):
                self.replay_editor_session("after-typing", invalid)
            self.assertEqual(self.block.row["samples"], [])

    def test_capture_split_probes_match_every_capture(self):
        split = list(bench.CAPTURE_SPLIT_METRICS)
        # A sample with no capture, one, or several (a typing burst) is consistent
        # when each split metric appears once per capture.
        for captures in (0, 1, 3):
            metrics = ["roundtrip_us"] + (["capture_us"] + split) * captures
            self.assertIsNone(bench.capture_split_problem(True, metrics), captures)
        # An older control build has no split at all.
        self.assertIsNone(bench.capture_split_problem(False, ["capture_us", "capture_us"]))
        for metrics in (["capture_us"] + split + ["capture_us", "capture_read_us"],
                        ["capture_us", "capture_us"] + split + split + ["capture_hash_us"],
                        ["capture_us"]):
            self.assertIsNotNone(bench.capture_split_problem(True, metrics), metrics)
        self.assertIsNotNone(bench.capture_split_problem(False, ["capture_us", "capture_read_us"]))

class SummaryTest(unittest.TestCase):
    def test_quantiles_interpolate_raw_samples_without_trimming(self):
        row = bench.summarize([10, 1, 4, 3, 2, 9, 5, 8, 7, 6])
        self.assertEqual((row["n"], row["min"], row["max"]), (10, 1, 10))
        self.assertAlmostEqual(row["p10"], 1.9)
        self.assertAlmostEqual(row["p50"], 5.5)
        self.assertEqual(row["p50"], row["median"])
        self.assertAlmostEqual(row["p90"], 9.1)
        self.assertAlmostEqual(row["p95"], 9.55)
        self.assertEqual(row["mad"], 2.5)
        single = bench.summarize([7])
        self.assertEqual([single[k] for k in ("p10", "p50", "p90", "p95", "mad")], [7, 7, 7, 7, 0])
        self.assertAlmostEqual(bench.summarize([0, 100])["p95"], 95)

    def test_first_semantic_metrics_exclude_warmups_and_unknown_hwm(self):
        def sample(warmup, latency):
            return {"scenario": "first_semantic_source_first", "warmup": warmup, "latency_ms": latency,
                    "open_latency_ms": latency - 1, "config_open_latency_ms": latency - 2,
                    "initialize_ms": 0.1, "discarded_analyses": 0, "probes": []}
        def process(phase, worker_hwm):
            return {"resource_summary": {"processes": [
                {"role": "server", "phases": {phase: {"max_rss_bytes": 10, "hwm_bytes": 11}}},
                {"role": "worker", "phases": {phase: {"max_rss_bytes": 20, "hwm_bytes": worker_hwm}}}]}}
        blocks = [{"build": 0, "project": "small", "samples": [sample(True, 99), sample(False, 5), sample(False, 7)],
                   "processes": [process("warmup", 99), process("first_semantic_source_first", 21),
                                 process("first_semantic_source_first", None), {"resources": None}]}]
        rows = {row["metric"]: row for row in bench.summaries(blocks)}
        self.assertEqual(rows["latency_ms"]["n"], 2)
        self.assertEqual(rows["latency_ms"]["p50"], 6)
        self.assertEqual(rows["open_latency_ms"]["max"], 6)
        self.assertEqual((rows["server.max_rss_bytes"]["n"], rows["worker.max_rss_bytes"]["n"]), (2, 2))
        # Only the known HWM is summarized; the unknown one is neither zero nor invented.
        self.assertEqual((rows["worker.hwm_bytes"]["n"], rows["worker.hwm_bytes"]["min"]), (1, 21))
        self.assertFalse(any("total" in metric for metric in rows))

    def test_default_samples_keep_their_summary_metrics(self):
        blocks = [{"build": 0, "project": "small", "processes": [{"resources": []}], "samples": [
            {"scenario": "definition", "warmup": False, "latency_ms": 1.5, "probes": []}]}]
        self.assertEqual([row["metric"] for row in bench.summaries(blocks)], ["latency_ms"])
        del blocks[0]["samples"][0]["latency_ms"]
        with self.assertRaisesRegex(KeyError, "latency_ms"):
            bench.summaries(blocks)

    def test_first_semantic_cannot_be_combined_with_other_workloads(self):
        for flag in ("--error-result", "--typing-burst", "--inlay-refresh", "--parse-work", "--editor-session"):
            result = subprocess.run([sys.executable, ROOT / "scripts/bench-lsp.py", "--first-semantic", flag,
                                     "--output", "/dev/null"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("--first-semantic runs alone", result.stderr)

    def test_parse_work_cannot_be_combined_with_other_workloads(self):
        for flag in ("--error-result", "--typing-burst", "--inlay-refresh", "--editor-session"):
            result = subprocess.run([sys.executable, ROOT / "scripts/bench-lsp.py", "--parse-work", flag,
                                     "--output", "/dev/null"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("--parse-work runs alone", result.stderr)

    def test_editor_session_cannot_be_combined_with_smoke(self):
        result = subprocess.run([sys.executable, ROOT / "scripts/bench-lsp.py", "--smoke", "--editor-session",
                                 "--output", "/dev/null"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("--editor-session cannot be combined with --smoke", result.stderr)

    def test_editor_session_key_ms_must_be_positive_and_finite(self):
        for value in ("0", "-1", "nan", "inf", "1e309"):
            result = subprocess.run([sys.executable, ROOT / "scripts/bench-lsp.py", "--editor-session",
                                     "--key-ms", value, "--output", "/dev/null"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("--key-ms must be positive and finite", result.stderr)

    def test_editor_session_parses_defaults_and_both_hint_modes(self):
        args, _ = bench.parse_args(["--editor-session"])
        self.assertEqual((args.editor_session, args.editor_hints, args.key_ms), (True, "every-change", 100))
        self.assertEqual(args.editor_oracle, "end")
        for oracle in ("end", "body"):
            args, _ = bench.parse_args(["--editor-session", "--editor-oracle", oracle])
            self.assertEqual(args.editor_oracle, oracle)
        for mode in ("every-change", "after-typing"):
            args, _ = bench.parse_args(["--editor-session", "--editor-hints", mode, "--key-ms", "75.5"])
            self.assertEqual((args.editor_session, args.editor_hints, args.key_ms), (True, mode, 75.5))

    def test_editor_session_configuration_records_the_editor_options(self):
        for argv, expected in ((["--editor-session"], ("every-change", "end", 100)),
                               (["--editor-session", "--editor-oracle", "end"], ("every-change", "end", 100)),
                               (["--editor-session", "--editor-oracle", "body", "--editor-hints", "after-typing",
                                 "--key-ms", "75.5"], ("after-typing", "body", 75.5))):
            with self.subTest(argv=argv):
                args, _ = bench.parse_args(argv)
                recorded = json.loads(json.dumps(bench.configuration(args)))
                self.assertTrue(recorded["editor_session"])
                self.assertEqual((recorded["editor_hints"], recorded["editor_oracle"], recorded["key_ms"]), expected)

    def test_explicit_editor_options_require_editor_session(self):
        for argv in (["--editor-hints", "after-typing"], ["--key-ms", "75.5"],
                     ["--editor-hints=every-change"], ["--key-ms=100"], ["--editor-oracle", "body"],
                     ["--editor-oracle=end"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()) as stderr:
                with self.assertRaises(SystemExit) as error:
                    bench.parse_args(argv)
                self.assertEqual(error.exception.code, 2)
                self.assertIn("require --editor-session", stderr.getvalue())

    def test_editor_session_samples_summarize_their_own_metrics(self):
        sample = {"scenario": "editor_session", "warmup": False, "keys": 45, "changes": 34,
                  "completion_requests": 6, "completion_names": 2, "completion_keywords_only": 1,
                  "completion_empty_incomplete": 1, "completion_empty": 1, "completion_cancelled": 0,
                  "names_latency_ms": [2.0, 4.0], "word_first_names_ms": {"total": 3.0, "benchA": None},
                  "hints_ms": 1.0, "tokens_ms": 2.0, "diagnostic_latency_ms": 3.0,
                  "discarded_analyses": 7, "worker_replacements": 1, "probes": []}
        rows = {row["metric"]: row for row in
                bench.summaries([{"build": 0, "project": "aeneas", "samples": [sample]}])}
        self.assertNotIn("latency_ms", rows)
        self.assertEqual(rows["keys"]["median"], 45)
        self.assertEqual(rows["names_latency_ms"]["n"], 2)
        self.assertEqual(rows["names_latency_ms"]["median"], 3)
        # A null first-reply time is omitted, not summarized as zero.
        self.assertEqual(rows["word_first_names_ms.total"]["median"], 3)
        self.assertNotIn("word_first_names_ms.benchA", rows)
        self.assertEqual(rows["discarded_analyses"]["median"], 7)
        self.assertEqual(rows["worker_replacements"]["median"], 1)

    def test_complete_analyses_are_summarized_only_when_known(self):
        def sample(count):
            return {"scenario": "semantic_diagnostic", "warmup": False, "latency_ms": 1.0,
                    "complete_analyses": count, "probes": []}
        rows = {row["metric"]: row for row in bench.summaries([{"build": 0, "project": "small",
                                                                "samples": [sample(0), sample(1), sample(None)]}])}
        self.assertEqual((rows["complete_analyses"]["n"], rows["complete_analyses"]["max"]), (2, 1))
        self.assertEqual(rows["latency_ms"]["n"], 3)

    def test_snapshot_probes_are_paired_across_blocks_of_one_build(self):
        installed = "BENCH server 2 snapshot_bytes 100\n"
        flagged = installed + "BENCH server 2 snapshot_complete 1\n"
        warmup = {"scenario": "semantic_diagnostic", "warmup": True, "server_pid": 25,
                  "probes": bench.probes(flagged), "_session_id": 1, "_snapshot_generations": [2]}
        first_semantic = {"scenario": "first_semantic_source_first", "warmup": False, "latency_ms": 1.0,
                          "probes": bench.probes(flagged)}
        parser = "BENCH server 0 parser_diagnostics_us 10\n"
        syntax = {"scenario": "syntax_diagnostic", "warmup": False, "latency_ms": 1.0,
                  "server_pid": 26, "probes": bench.probes(parser), "_session_id": 1, "_snapshot_generations": []}
        unprobed = {**syntax, "probes": [], "server_pid": 27}
        blocks = [{"build": 0, "project": "small", "samples": [warmup],
                   "processes": [{"_session_id": 1, "pid": 25, "stderr": flagged}]},
                  {"build": 0, "project": "util", "samples": [syntax],
                   "processes": [{"_session_id": 1, "pid": 26, "stderr": parser}]},
                  {"build": 1, "project": "small", "samples": [unprobed],
                   "processes": [{"_session_id": 1, "pid": 27, "stderr": ""}]}]

        for trace in (installed, installed + "BENCH server 3 snapshot_complete 1\n"):
            with self.subTest(trace=trace):
                invalid = copy.deepcopy(blocks)
                invalid[1]["processes"][0]["stderr"] = parser + trace
                self.assertEqual(bench.record_complete_analyses(invalid),
                                 (0, "util", 26, "inconsistent snapshot_complete probes"))

        first_semantic_blocks = [copy.deepcopy({**blocks[0], "samples": [first_semantic]})]
        self.assertIsNone(bench.record_complete_analyses(blocks))
        self.assertEqual(warmup["complete_analyses"], 1)
        self.assertEqual(syntax["complete_analyses"], 0)
        self.assertIsNone(unprobed["complete_analyses"])

        self.assertIsNone(bench.record_complete_analyses(first_semantic_blocks))
        self.assertNotIn("complete_analyses", first_semantic_blocks[0]["samples"][0])
        metrics = {row["metric"] for row in bench.summaries(first_semantic_blocks)}
        self.assertIn("server.snapshot_bytes", metrics)
        self.assertNotIn("server.snapshot_complete", metrics)

    def test_snapshot_counts_are_isolated_when_sessions_reuse_a_pid(self):
        project = json.loads(bench.corpus.MANIFEST.read_text())["projects"]["small"]
        args, (exe,) = bench.parse_args(["--cpu", "none", "--warmups", "0"])
        row = {"build": 0, "project": "small", "samples": [], "processes": []}
        block = bench.Block(exe, project, args, row)
        for complete in (1, 0):
            with tempfile.TemporaryFile(dir=ROOT) as log, mock.patch.object(block, "initialize"), \
                    mock.patch.object(bench, "Session", return_value=mock.Mock(err=log, proc=mock.Mock(pid=25))):
                block.session()

                def analyze():
                    log.write(f"BENCH server 2 snapshot_bytes 100\nBENCH server 2 snapshot_complete {complete}\n".encode())
                    log.flush()

                block.measure("semantic_diagnostic", 0, analyze, lambda _: None)
                block.finish_session()

        self.assertIsNone(bench.record_complete_analyses([row]))
        self.assertEqual([sample["complete_analyses"] for sample in row["samples"]], [1, 0])

    def test_editor_sample_without_completion_requests_cannot_be_summarized(self):
        valid = {"scenario": "editor_session", "warmup": False, "completion_requests": 6, "probes": []}
        for warmup in (False, True):
            invalid = {**valid, "completion_requests": 0, "warmup": warmup}
            with self.subTest(warmup=warmup), self.assertRaisesRegex(AssertionError, "no completion requests"):
                bench.summaries([{"build": 0, "project": "small", "samples": [valid, invalid]}])

    def test_typing_burst_requires_both_transactions_after_the_last_edit(self):
        pinned = json.loads(bench.corpus.MANIFEST.read_text())
        argv = ["bench-lsp.py", "--smoke", "--typing-burst", "--require-probes", "--cpu", "none"]

        def capture(trace):
            sample = {"scenario": "typing_burst", "warmup": False, "latency_ms": 5, "probes": bench.probes(trace)}
            with mock.patch.object(sys, "argv", argv), mock.patch.object(bench, "binary_info", return_value={}), \
                    mock.patch.object(bench.corpus, "validate", return_value=(pinned, pinned["projects"])), \
                    mock.patch.object(bench.corpus, "generate", return_value=pinned), \
                    mock.patch.object(bench.Block, "run", lambda block: block.row["samples"].append(sample)), \
                    contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()):
                bench.main()
            return json.loads(stdout.getvalue())["blocks"][0]["samples"][0]["probes"]

        edit = "BENCH server 0 parser_diagnostics_us 1\n"

        def transaction(n, during=""):
            return (f"BENCH server {n} request_encode_us 2\n"
                    f"{during}"
                    f"BENCH worker {n - 30} result_encode_us 3\n"
                    f"BENCH server {n} roundtrip_us 4\n")

        # The third completion finishes after the fourth edit, before the final request starts.
        early = edit + transaction(31) + edit + transaction(32) + edit + transaction(33, during=edit)
        final = transaction(34) + transaction(35) + "BENCH server 28 snapshot_bytes 100\n"
        self.assertEqual(capture(early + final), bench.probes(early + final))
        self.assertEqual(capture(edit * 4 + final), bench.probes(edit * 4 + final))
        for bad in (early, early + final.replace("server 34 roundtrip", "server 33 roundtrip"),
                    early + final.replace("server 34", "server 35"), edit * 3 + final,
                    *(early + final.replace(line, "") for line in final.splitlines(keepends=True))):
            with self.subTest(trace=bad), self.assertRaisesRegex(AssertionError, "missing useful transactions"):
                capture(bad)

    def test_editor_capture_requires_final_analysis_and_keeps_probes_in_json(self):
        pinned = json.loads(bench.corpus.MANIFEST.read_text())
        earlier = ("BENCH server 0 parser_diagnostics_us 100\n"
                   "BENCH server 41 request_encode_us 110\n"
                   "BENCH worker 9 result_encode_us 120\n"
                   "BENCH server 41 roundtrip_us 130\n")
        earlier_end = "BENCH server 41 snapshot_bytes 100\nBENCH server 0 complete_us 140\n"
        final_edit = "BENCH server 0 parser_diagnostics_us 150\n"
        final = ["BENCH server 42 request_encode_us 160\n", "BENCH worker 10 result_encode_us 170\n",
                 "BENCH server 42 roundtrip_us 180\n", "BENCH server 0 complete_us 190\n"]
        argv = ["bench-lsp.py", "--editor-session", "--require-probes", "--cpu", "none", "--project", "small",
                "--blocks", "1", "--operations", "1", "--warmups", "0", "--key-ms", "400"]

        def capture(*traces):
            def run(block):
                trace = traces[block.row["build"]]
                block.row["samples"].append({
                    "scenario": "editor_session", "warmup": False, "changes": 2, "hints_ms": 200,
                    "discarded_analyses": 0, "completion_names": 1, "completion_requests": 2,
                    "server_pid": 25, "probes": bench.probes(trace), "_session_id": 1, "_snapshot_generations": [41, 42]})
                block.row["processes"].append({"_session_id": 1, "pid": 25, "stderr": trace})

            executables = [arg for i in range(len(traces)) for arg in ("--exe", f"build/bench-{i}/virgil-lsp")]
            with mock.patch.object(sys, "argv", argv + executables), \
                    mock.patch.object(bench, "binary_info", return_value={"analysis_protocol": {"version": 19}}), \
                    mock.patch.object(bench.corpus, "validate", return_value=(pinned, pinned["projects"])), \
                    mock.patch.object(bench.corpus, "generate", return_value=pinned), \
                    mock.patch.object(bench.Block, "run", run), \
                    contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()) as stderr:
                bench.main()
            return json.loads(stdout.getvalue()), stderr.getvalue()

        for bad in ("", final_edit, *(final_edit + "".join(final[:index] + final[index + 1:])
                                     for index in range(len(final)))):
            with self.subTest(trace=bad), self.assertRaisesRegex(AssertionError, "missing completed automatic analysis"):
                capture(earlier + earlier_end + bad)

        control = earlier + earlier_end + final_edit + "".join(final[:-1]) + "BENCH server 42 snapshot_bytes 100\n" + final[-1]
        partial = control.replace("BENCH server 41 snapshot_bytes 100\n",
                                  "BENCH server 41 snapshot_bytes 100\nBENCH server 41 snapshot_complete 0\n")
        with self.assertRaisesRegex(AssertionError, "inconsistent snapshot_complete probes"):
            capture(partial)
        head = partial.replace("BENCH server 42 snapshot_bytes 100\n",
                               "BENCH server 42 snapshot_bytes 100\nBENCH server 42 snapshot_complete 1\n")
        result, stderr = capture(control, head)
        self.assertIsNone(result["blocks"][0]["samples"][0]["complete_analyses"])
        sample = result["blocks"][1]["samples"][0]
        self.assertEqual(sample["complete_analyses"], 1)
        self.assertIn({"process": "server", "analysis_id": 42, "metric": "snapshot_complete", "value": 1}, sample["probes"])
        self.assertIn("editor_session complete_analyses: median 1.000", stderr)
        self.assertEqual(result["blocks"][0]["samples"][0]["probes"][-1],
                         {"process": "server", "analysis_id": 0, "metric": "complete_us", "value": 190})
        self.assertIn("worker.result_encode_us", {row["metric"] for row in result["summary"]})
        self.assertIn("editor_session hints_ms: median 200.000", stderr)
        self.assertIn("editor_session completion names/requests: 1/2 (50.0%)", stderr)
        self.assertNotIn("server.", stderr)
        self.assertNotIn("worker.", stderr)

    def test_diagnostic_capture_pairs_session_probes_and_preserves_counts_on_failure(self):
        pinned = json.loads(bench.corpus.MANIFEST.read_text())

        for mode in ("success", "timeout", "require-probes"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(dir=ROOT) as temp:
                output = Path(temp) / "bench.json"
                argv = ["bench-lsp.py", "--smoke", "--cpu", "none", "--output", str(output)]
                if mode == "require-probes":
                    argv.append("--require-probes")

                def run(block):
                    with tempfile.TemporaryFile(dir=temp) as log:
                        def emit(trace):
                            log.write(trace.encode())
                            log.flush()

                        block.s = mock.Mock(err=log, proc=mock.Mock(pid=25), transcript=[])
                        block.command = ["server"]
                        block.measure("syntax_diagnostic", 0,
                                      lambda: emit("BENCH server 0 parser_diagnostics_us 10\n"
                                                   "BENCH server 2 snapshot_bytes 100\n"
                                                   "BENCH server 2 snapshot_complete 1\n"),
                                      lambda _: emit("BENCH server 3 snapshot_bytes 200\n"
                                                     "BENCH server 3 snapshot_complete 1\n"))
                        block.measure("semantic_diagnostic", 0,
                                      lambda: emit("BENCH server 4 snapshot_bytes 100\n"),
                                      lambda _: emit("BENCH server 5 snapshot_bytes 100\n"))
                        if mode == "timeout":
                            emit("BENCH server 4 snapshot_complete 1\n")
                            block.row["failure"] = {"_session_id": block.session_id, "pid": 25,
                                                    "stderr": bench.logs(block.s)}
                            raise ValueError("later operation timed out")
                        block.s.shutdown.side_effect = lambda: emit("BENCH server 4 snapshot_complete 1\n"
                                                                   "BENCH server 5 snapshot_complete 1\n")
                        block.finish_session()

                with mock.patch.object(sys, "argv", argv), mock.patch.object(bench, "binary_info", return_value={}), \
                        mock.patch.object(bench.corpus, "validate", return_value=(pinned, pinned["projects"])), \
                        mock.patch.object(bench.corpus, "generate", return_value=pinned), \
                        mock.patch.object(bench.Block, "run", run), contextlib.redirect_stderr(io.StringIO()):
                    if mode == "timeout":
                        with self.assertRaisesRegex(ValueError, "later operation timed out"):
                            bench.main()
                    elif mode == "require-probes":
                        with self.assertRaisesRegex(AssertionError, "unexpected analysis on cached/syntax path"):
                            bench.main()
                    else:
                        bench.main()
                if mode != "success":
                    output = output.with_suffix(".json.failure.json")
                result = json.loads(output.read_text())
                if mode == "timeout":
                    self.assertEqual(result["error"], "ValueError('later operation timed out')")
                else:
                    charges = next(row for row in result["summary"] if row["scenario"] == "syntax_diagnostic" and
                                   row["metric"] == "server.snapshot_bytes")
                    self.assertEqual((charges["n"], charges["max"]), (2, 200))
                syntax, semantic = result["blocks"][0]["samples"]
                self.assertEqual([(p["analysis_id"], p["metric"]) for p in syntax["probes"]], [
                    (0, "parser_diagnostics_us"), (2, "snapshot_bytes"), (2, "snapshot_complete"),
                    (3, "snapshot_bytes"), (3, "snapshot_complete")])
                self.assertEqual([p["metric"] for p in semantic["probes"]], ["snapshot_bytes", "snapshot_bytes"])
                self.assertEqual([syntax["complete_analyses"], semantic["complete_analyses"]], [1, 1])
                self.assertNotIn("_snapshot_generations", semantic)

    def test_references_after_edit_needs_one_complete_analysis_only_after_a_partial_snapshot(self):
        pinned = json.loads(bench.corpus.MANIFEST.read_text())
        argv = ["bench-lsp.py", "--require-probes", "--cpu", "none", "--project", "small",
                "--blocks", "1", "--operations", "1", "--warmups", "0"]
        worker = ("parse_us", "verify_us", "collect_us", "query_us", "request_decode_us", "result_encode_us",
                  "gc_count", "allocated_bytes", "heap_after_handle_bytes", "live_after_gc_bytes", "force_gc_us",
                  "result_bytes")
        server = ("capture_us", "prepare_us", "request_encode_us", "result_decode_us", "roundtrip_us", "gc_count",
                  "allocated_bytes", "snapshot_bytes", "complete_us")

        def analysis(complete=1, omit=None):
            return ("".join(f"BENCH worker 3 {metric} 1\n" for metric in worker if metric != omit) +
                    "".join(f"BENCH server 7 {metric} 1\n" for metric in server if metric != omit) +
                    ("" if omit == "snapshot_complete" else f"BENCH server 7 snapshot_complete {complete}\n"))

        def capture(complete_before, trace):
            sample = {"scenario": "references_after_edit", "iteration": 0, "warmup": False, "latency_ms": 5.0,
                      "complete_before": complete_before, "probes": bench.probes(trace)}
            with mock.patch.object(sys, "argv", argv), mock.patch.object(bench, "binary_info", return_value={}), \
                    mock.patch.object(bench.corpus, "validate", return_value=(pinned, pinned["projects"])), \
                    mock.patch.object(bench.corpus, "generate", return_value=pinned), \
                    mock.patch.object(bench.Block, "run", lambda block: block.row["samples"].append(sample)), \
                    contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()) as stderr:
                bench.main()
            return json.loads(stdout.getvalue()), stderr.getvalue()

        result, stderr = capture(False, analysis())
        self.assertIn("references_after_edit: median 5.000 ms", stderr)
        # The flag is a raw probe: it has no summary row of its own.
        metrics = {row["metric"] for row in result["summary"]}
        self.assertIn("server.snapshot_bytes", metrics)
        self.assertNotIn("server.snapshot_complete", metrics)
        # After a complete snapshot, which a build before selections always has: no transaction.
        result, _ = capture(True, "")
        self.assertEqual([row["metric"] for row in result["summary"]], ["latency_ms"])
        # A build that merges (ADR-0022): one merge for the request, and no transaction.
        merge = "BENCH server 7 merge_us 4000\nBENCH server 7 merged 2\nBENCH server 7 merged_bytes 1\n"
        result, stderr = capture(False, merge)
        self.assertIn("references_after_edit: median 5.000 ms", stderr)
        for complete_before, trace, problem in (
                (False, merge + analysis(), "unexpected worker transaction beside a merge"),
                (False, merge.replace("merged 2", "merged 1"), "not one merge for the request"),
                (False, merge + merge, "not one merge for the request"),
                (False, merge + "BENCH server 7 snapshot_bytes 1\nBENCH server 7 snapshot_complete 1\n",
                 "unexpected analysis beside a merge"),
                (True, analysis(), "unexpected analysis"),
                (False, "", "missing/duplicate transaction probes"),
                (False, analysis() + analysis(), "missing/duplicate transaction probes"),
                (False, analysis(omit="roundtrip_us"), "missing/duplicate transaction probes"),
                (False, analysis(omit="snapshot_complete"), "missing/duplicate transaction probes"),
                (False, analysis(complete=0), "wasn't complete"),
                (False, analysis() + "BENCH server 7 worker_start_us 1\n", "worker replacement")):
            with self.subTest(complete_before=complete_before, problem=problem), \
                    self.assertRaisesRegex(AssertionError, problem):
                capture(complete_before, trace)


class ResourceTest(unittest.TestCase):
    def sampler(self, *passes):
        reads = list(passes)
        clock = iter(range(100))
        return bench.ResourceSampler(1, read=lambda: reads.pop(0), clock=lambda: next(clock))

    def test_diagnostic_and_references_memory_between_polls(self):
        project = json.loads(bench.corpus.MANIFEST.read_text())["projects"]["small"]
        args, (exe,) = bench.parse_args(["--error-result", "--project", "aeneas", "--cpu", "none",
                                       "--warmups", "1", "--operations", "2"])
        row = {"build": 0, "project": "aeneas", "samples": [], "processes": []}
        block = bench.Block(exe, project, args, row)
        diagnostic_restores = 2 * (args.warmups + args.operations)
        restores = 0
        rss = hwm = 10

        def observe(value):
            nonlocal rss, hwm
            rss, hwm = value, max(hwm, value)
            block.sampler.sample()
            rss = 10

        reference_edits = []

        def send(method, params=None, **kwargs):
            nonlocal restores
            if method == "textDocument/didChange":
                restores += 1
                if restores > diagnostic_restores:
                    reference_edits.append(params["contentChanges"][0]["text"])
                    observe(200)
            return method

        def snapshot(**kwargs):
            if restores > diagnostic_restores:
                observe(250)
            return {"complete": restores <= diagnostic_restores, "generation": 1}

        def result(method, timeout):
            nonlocal rss, hwm
            if method == "textDocument/references":
                iteration = restores - diagnostic_restores - 1
                if iteration >= 0:
                    rss = (50, 100, 300)[iteration]
                    hwm = max(hwm, rss)
                return list(map(bench.location, project["references"]))
            if method == "textDocument/hover":
                return {"contents": {"kind": "plaintext", "value": project["hover_prefix"]},
                        "range": project["query"]["range"]}
            if method == "textDocument/prepareRename":
                return {"placeholder": project["query"]["token"], "range": project["query"]["range"]}

        def diagnostic(kind, extra=""):
            nonlocal rss, hwm
            if extra:
                observe(400)
            elif kind == "semantic" and restores == diagnostic_restores:
                rss = 150
                hwm = max(hwm, rss)

        with tempfile.TemporaryFile(dir=ROOT) as log, \
                mock.patch.object(bench, "Session", return_value=mock.Mock(
                    err=log, proc=mock.Mock(pid=25), send=send, result=result)), \
                mock.patch.object(bench, "process_tree", side_effect=lambda pid: {26: ("worker", rss, hwm)}), \
                mock.patch.object(bench.ResourceSampler, "start", autospec=True, side_effect=lambda sampler: sampler), \
                mock.patch.multiple(block, initialize=mock.DEFAULT, analysis=mock.DEFAULT, definition=mock.DEFAULT,
                                    validate_rename=mock.DEFAULT, validate_completion=mock.DEFAULT,
                                    validate_diagnostic=mock.DEFAULT, diagnostic=diagnostic,
                                    snapshot=snapshot):
            block.run()

        summary = {(entry["scenario"], entry["metric"]): entry["max"] for entry in bench.summaries([row])}
        self.assertEqual(reference_edits.pop(), block.text)
        self.assertEqual(len(set(reference_edits)), args.warmups + args.operations)
        anchor = project["query"]["anchor"]
        before, after = block.text.split(anchor)
        for text in reference_edits:
            self.assertTrue(text.startswith(before + anchor) and text.endswith(after))
        self.assertEqual(summary["semantic_diagnostic", "worker.hwm_bytes"], 150)
        self.assertEqual(summary["references_after_edit", "worker.max_rss_bytes"], 300)
        self.assertEqual(summary["references_after_edit", "worker.hwm_bytes"], 300)
        worker, = row["processes"][-1]["resource_summary"]["processes"]
        peaks = {phase: values["max_rss_bytes"] for phase, values in worker["phases"].items()}
        self.assertEqual(peaks["session"], 400)
        self.assertEqual(peaks["semantic_diagnostic"], 150)
        self.assertEqual(peaks["warmup"], 50)
        self.assertEqual(worker["phases"]["references_after_edit"]["samples"], 2 * args.operations)
        self.assertEqual(peaks["error_analysis"], 10)

    def test_replacement_keeps_each_pid_and_never_sums_separate_maxima(self):
        sampler = self.sampler({1: ("server", 30, 31), 2: ("worker", 200, 210)},
                               {1: ("server", 40, 41), 2: ("worker", 100, 210)},
                               {1: ("server", 35, 41), 3: ("worker", 150, 160)},
                               {1: ("server", 35, 41), 3: ("worker", 120, 160)})
        self.assertTrue(sampler.sample())  # Both PIDs are new.
        self.assertFalse(sampler.sample())
        sampler.mark("error_analysis")
        self.assertFalse(sampler.sample())
        summary = sampler.stop(worker_starts=2)
        server, old, new = summary["processes"]
        self.assertEqual([(p["pid"], p["role"]) for p in summary["processes"]], [(1, "server"), (2, "worker"), (3, "worker")])
        self.assertEqual((server["max_rss_bytes"], server["hwm_bytes"], server["samples"]), (40, 41, 4))
        self.assertEqual((old["max_rss_bytes"], old["hwm_bytes"], old["seen_at_stop"]), (200, 210, False))
        self.assertEqual((new["max_rss_bytes"], new["hwm_bytes"], new["seen_at_stop"]), (150, 160, True))
        self.assertEqual(old["phases"], {"session": {"samples": 2, "max_rss_bytes": 200, "hwm_bytes": 210}})
        self.assertEqual(new["phases"], {"error_analysis": {"samples": 2, "max_rss_bytes": 150, "hwm_bytes": 160}})
        # Simultaneous total comes from one pass only, not 40 + 200 + 150.
        self.assertEqual(summary["max_sampled_total_rss_bytes"], 230)
        self.assertEqual(summary["unobserved_workers"], 0)

    def test_pid_transition_is_reported(self):
        sampler = self.sampler({1: ("server", 1, 1)}, {1: ("server", 2, 2)},
                               {1: ("server", 1, 2), 2: ("worker", 1, 1)}, {1: ("server", 1, 2)})
        self.assertEqual([sampler.sample() for _ in range(4)], [True, False, True, True])

    def test_unobserved_and_unknown_resources_stay_unknown(self):
        sampler = self.sampler(None, {1: ("server", 30, None), 2: ("worker", 200, None)})
        sampler.sample()
        sampler.sample()
        summary = sampler.stop(worker_starts=3)
        self.assertEqual((summary["passes"], summary["failed_passes"]), (1, 1))
        self.assertFalse(summary["hwm_available"])
        self.assertEqual([p["hwm_bytes"] for p in summary["processes"]], [None, None])
        self.assertEqual(summary["unobserved_workers"], 2)
        self.assertIsNone(self.sampler().stop()["unobserved_workers"])
        empty = self.sampler(None).stop(worker_starts=1)
        self.assertEqual((empty["processes"], empty["max_sampled_total_rss_bytes"], empty["hwm_available"]),
                         ([], None, False))
        self.assertEqual(empty["unobserved_workers"], 1)

    def test_missing_process_listing_is_none(self):
        with mock.patch.object(bench.Path, "is_dir", return_value=False), \
                mock.patch.object(bench, "command", side_effect=OSError("no ps")):
            self.assertIsNone(bench.process_tree(1))
            self.assertIsNone(bench.resources(1))
        with mock.patch.object(bench.Path, "is_dir", return_value=False), \
                mock.patch.object(bench, "command", return_value=" 5 1 64 S\n 6 5 32 S+\n 7 1 128 R\n 8 1 0 Z\n"), \
                mock.patch.object(bench, "optional_file", return_value=None):
            # macOS shape: RSS from ps, and no HWM rather than a zero. The
            # exited, unreaped worker 8 is left out rather than given a peak of 0.
            self.assertEqual(bench.process_tree(1), {5: ("worker", 64 * 1024, None), 7: ("worker", 128 * 1024, None)})
            self.assertEqual(bench.resources(5), [{"role": "server", "pid": 5, "rss_bytes": 65536, "peak_rss_bytes": None},
                                                  {"role": "worker", "pid": 6, "rss_bytes": 32768, "peak_rss_bytes": None}])

    def test_ps_listing_omits_an_exited_unreaped_worker(self):
        # A worker that exits before the first sample, and that its server
        # hasn't reaped yet, stays unobserved: its peak is unknown, not 0.
        server = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time\n"
                                   "worker = subprocess.Popen([sys.executable, '-c', 'pass'])\n"
                                   "print(worker.pid, flush=True)\n"
                                   "time.sleep(30)\n"], stdout=subprocess.PIPE, text=True)
        try:
            worker = int(server.stdout.readline())
            deadline = time.monotonic() + 10
            while not bench.command("ps", "-o", "stat=", "-p", str(worker)).startswith("Z"):
                self.assertLess(time.monotonic(), deadline, "the worker did not exit")
                time.sleep(0.01)
            with mock.patch.object(bench.Path, "is_dir", return_value=False):
                sampler = bench.ResourceSampler(server.pid)
                sampler.sample()
                summary = sampler.stop(worker_starts=1)
            self.assertEqual([(p["pid"], p["role"]) for p in summary["processes"]], [(server.pid, "server")])
            self.assertEqual(summary["unobserved_workers"], 1)
        finally:
            server.kill()
            server.wait()
            server.stdout.close()

    @unittest.skipUnless(Path("/proc/self/status").exists(), "Linux /proc is required")
    def test_live_sampler_reads_children_and_stops_with_the_session(self):
        # Sample a separate single-threaded server, as a session does, not this
        # process. The sampler's own thread is one of this process's tasks, and
        # on Python 3.12 join() can return before that thread leaves
        # /proc/<pid>/task. If it leaves while stop()'s final pass reads its
        # children, process_tree falls back to ps, and ps, a child of this
        # process, has no HWM (#579).
        server = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import subprocess, sys\n"
                "worker = subprocess.Popen([sys.executable, '-c', "
                "'import time; time.sleep(30)'])\n"
                "try:\n"
                "    print(worker.pid, flush=True)\n"
                "    sys.stdin.read(1)\n"
                "finally:\n"
                "    worker.kill()\n"
                "    worker.wait()\n",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(server.communicate)
        child = int(server.stdout.readline())
        tree = bench.process_tree(server.pid)
        self.assertEqual(tree[server.pid][0], "server")
        self.assertEqual(tree[child][0], "worker")
        self.assertTrue(all(rss > 0 and hwm >= rss for _, rss, hwm in tree.values()))
        sampler = bench.ResourceSampler(server.pid).start()
        self.addCleanup(sampler.stop)
        # start() samples before its thread runs, so the worker's HWM is
        # recorded before the kill below.
        with sampler.lock:
            self.assertIsNotNone(sampler.processes[child]["hwm_bytes"])
        os.kill(child, signal.SIGKILL)
        # An exited, unreaped worker is left out.
        deadline = time.monotonic() + 10
        while not bench.command("ps", "-o", "stat=", "-p", str(child)).startswith("Z"):
            self.assertLess(time.monotonic(), deadline, "the worker did not exit")
            time.sleep(0.01)
        summary = sampler.stop()
        self.assertIsNone(sampler.thread)
        self.assertFalse(any(t.name == "resource-sampler" for t in threading.enumerate()))
        worker = next(p for p in summary["processes"] if p["pid"] == child)
        self.assertFalse(worker["seen_at_stop"])
        self.assertTrue(summary["hwm_available"])


class GcCpuProbeTest(unittest.TestCase):
    # The worker's forced-collection CPU time and context-switch probes (#441),
    # reported beside force_gc_us and force_gc_after_send_us in benchmark
    # builds. `make bench` checks the emitted fields through --require-probes,
    # as it checks force_gc_us. test/protocol/worker.py checks that a release
    # build writes no BENCH line. Here the all-or-none rule is tested on
    # synthetic samples.

    def test_gc_cpu_probes_are_all_or_none_per_build(self):
        # A probed build emits each of the three fields once per matching wall
        # probe, however many collections a sample holds; an older control
        # build, and a darwin build, emits none.
        # One collection, both triplets.
        one = ["force_gc_us", "force_gc_cpu_us", "force_gc_nvcsw", "force_gc_nivcsw",
               "force_gc_after_send_us", "force_gc_after_send_cpu_us",
               "force_gc_after_send_nvcsw", "force_gc_after_send_nivcsw"]
        self.assertIsNone(bench.gc_cpu_problem(True, one))
        # Several collections, as a typing burst or first-semantic open holds.
        many = (["force_gc_us", "force_gc_cpu_us", "force_gc_nvcsw", "force_gc_nivcsw"] * 3
                + ["force_gc_after_send_us", "force_gc_after_send_cpu_us",
                   "force_gc_after_send_nvcsw", "force_gc_after_send_nivcsw"] * 3)
        self.assertIsNone(bench.gc_cpu_problem(True, many))
        # A sample with no worker collection, and a control build.
        self.assertIsNone(bench.gc_cpu_problem(True, []))
        self.assertIsNone(bench.gc_cpu_problem(False, ["force_gc_us", "force_gc_after_send_us"]))
        self.assertIsNone(bench.gc_cpu_problem(False, []))
        # A probed build missing a field, or with a duplicate, is inconsistent.
        for bad in (
            ["force_gc_us", "force_gc_cpu_us", "force_gc_nvcsw"],  # missing nivcsw
            ["force_gc_us", "force_gc_cpu_us", "force_gc_cpu_us", "force_gc_nvcsw", "force_gc_nivcsw"],  # duplicate
            ["force_gc_us", "force_gc_cpu_us", "force_gc_nvcsw", "force_gc_nivcsw",
             "force_gc_after_send_us", "force_gc_after_send_cpu_us"],  # after-send missing two
            ["force_gc_us", "force_gc_cpu_us", "force_gc_nvcsw", "force_gc_nivcsw",
             "force_gc_after_send_us", "force_gc_after_send_cpu_us", "force_gc_after_send_cpu_us",
             "force_gc_after_send_nvcsw", "force_gc_after_send_nivcsw"],  # after-send duplicate
        ):
            self.assertIsNotNone(bench.gc_cpu_problem(True, bad), bad)
        # A control build with any of the fields is inconsistent.
        for bad in (["force_gc_us", "force_gc_cpu_us"],
                    ["force_gc_after_send_us", "force_gc_after_send_nivcsw"],
                    ["force_gc_nvcsw"]):
            self.assertIsNotNone(bench.gc_cpu_problem(False, bad), bad)


class JvmScratchTest(unittest.TestCase):
    def setUp(self):
        from worker import JVM_LAUNCHER_MARKER

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "work"
        self.work.mkdir()
        # --prepare only needs a successful flag probe, so this needs no JDK.
        for name in ("virgil-lsp", "virgil-lsp-worker"):
            (self.root / name).write_text(f"#!/bin/sh\n{JVM_LAUNCHER_MARKER.decode()}\n"
                                          f"exec '{shutil.which('true')}' -Dvirgil.lsp.executable=$0\n")
            (self.root / (name + ".jar")).touch()

    def test_cleanup_never_revisits_a_previous_session(self):
        spec = importlib.util.spec_from_file_location("memory", ROOT / "scripts/jvm-memory.py")
        memory = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(memory)
        first, second = mock.Mock(), mock.Mock()
        first.proc.pid, second.proc.pid = 41, 42
        second.initialize.side_effect = RuntimeError("startup failed")
        # Once the second session starts, 41 belongs to an unrelated group.
        signals = []

        def killpg(pid, sig):
            if (pid == 41 and not second.initialize.called) or (pid, signal.SIGCONT) in signals:
                raise ProcessLookupError
            if sig:
                signals.append((pid, sig))

        argv = ["jvm-memory.py", "--exe", str(self.root / "virgil-lsp"),
                "--smoke", "--startup-only", "--config", "test||"]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(memory, "Session", side_effect=[first, second]), \
                mock.patch.object(memory, "reap"), mock.patch.object(os, "killpg", killpg):
            with self.assertRaisesRegex(RuntimeError, "startup failed"):
                memory.main()
        self.assertEqual(signals, [(42, signal.SIGTERM), (42, signal.SIGCONT)])

    def prepare(self, name):
        return subprocess.run([sys.executable, ROOT / "scripts/jvm-memory.py", "--smoke", "--prepare",
                               "--exe", self.root / "virgil-lsp", "--work", self.work, "--config", name + "||"],
                              capture_output=True, text=True, timeout=30)

    def test_dot_components_cannot_place_launchers_in_work_or_its_parent(self):
        for name in (".", ".."):
            with self.subTest(name=name):
                result = self.prepare(name)
                self.assertFalse((self.work / name / "plain").exists())
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("bad --config", result.stderr)

    def test_only_a_fresh_configuration_directory_can_receive_launchers(self):
        directory = self.work / "test.1"
        result = self.prepare(directory.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        launcher = directory / "plain/virgil-lsp"
        self.assertTrue(launcher.is_file())
        (self.work / "link").symlink_to(directory, target_is_directory=True)
        for name in (directory.name, "link"):
            with self.subTest(name=name):
                launcher.write_text("keep")
                result = self.prepare(name)
                self.assertEqual("keep", launcher.read_text())
                self.assertEqual(result.returncode, 2, result.stderr)


class CorpusPinTest(unittest.TestCase):
    def setUp(self):
        self.pinned = json.loads(bench.corpus.MANIFEST.read_text())
        self.revision = self.pinned["virgil_source_revision"]

    def validate(self, gitlink, checkout, strict=False):
        notice = io.StringIO()
        with mock.patch.object(bench.corpus, "revisions", return_value=(gitlink, checkout)), \
                contextlib.redirect_stderr(notice):
            result = bench.corpus.validate(strict=strict)
        return result[1], notice.getvalue()

    def test_pinned_checkout_checks_every_project(self):
        # Keep policy cases independent of the real vendor checkout (advisory CI).
        with mock.patch.object(bench.corpus, "generate", return_value=self.pinned) as generated:
            projects, notice = self.validate(self.revision, self.revision)
            self.assertEqual(projects, list(bench.corpus.PROJECTS))
            self.assertEqual(notice, "")
            generated.assert_called_once_with(projects, self.revision)
            self.validate(self.revision, self.revision, strict=True)

    def test_manifest_must_list_exactly_the_reviewed_projects(self):
        for change, expected in (("missing", "missing util"), ("extra", "unexpected extra")):
            changed = copy.deepcopy(self.pinned)
            if change == "missing":
                changed["projects"].pop("util")
            else:
                changed["projects"]["extra"] = changed["projects"]["small"]
            with mock.patch.object(bench.corpus, "MANIFEST") as manifest:
                manifest.read_text.return_value = json.dumps(changed)
                for gitlink, checkout, strict in ((self.revision, self.revision, False),
                                                  (self.revision, self.revision, True),
                                                  (self.revision, "a" * 40, False),
                                                  ("unknown", "unknown", False)):
                    with self.subTest(change=change, gitlink=gitlink, checkout=checkout, strict=strict):
                        with mock.patch.object(bench.corpus, "revisions", return_value=(gitlink, checkout)):
                            with self.assertRaises(AssertionError) as error:
                                bench.corpus.validate(strict=strict)
                        message = str(error.exception)
                        for detail in ("small, util, aeneas", expected,
                                       "python3 scripts/bench-corpus.py --write"):
                            self.assertIn(detail, message)

    def test_gitlink_is_read_from_the_index(self):
        with mock.patch.object(bench.corpus, "git_revision",
                               side_effect=[f"160000 {self.revision} 0\tvendor/virgil", self.revision]) as git:
            self.assertEqual(bench.corpus.revisions(), (self.revision, self.revision))
        self.assertEqual(git.call_args_list[0].args[1:], ("ls-files", "-s", "vendor/virgil"))

    @unittest.skipUnless(shutil.which("git"), "git is required")
    def test_unborn_head_with_staged_gitlink(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(["git", "init", "-q", "--initial-branch=main", directory], check=True)
            subprocess.run(["git", "-C", directory, "update-index", "--add", "--cacheinfo",
                            f"160000,{self.revision},vendor/virgil"], check=True)
            with mock.patch.object(bench.corpus, "ROOT", Path(directory)):
                self.assertEqual(bench.corpus.revisions()[0], self.revision)

    def test_advisory_and_export_check_small_without_reading_vendor(self):
        generate = bench.corpus.generate
        for gitlink, checkout in ((self.revision, "a" * 40), ("unknown", "unknown")):
            with mock.patch.object(bench.corpus, "generate", wraps=generate) as generated, \
                    mock.patch.object(bench.corpus, "site", wraps=bench.corpus.site) as sites:
                projects, notice = self.validate(gitlink, checkout)
                generated.assert_called_once_with(["small"], self.revision)
                self.assertTrue(all(call.args[0].startswith("test/") for call in sites.call_args_list))
            self.assertEqual(projects, ["small"])
            self.assertEqual(len(notice.splitlines()), 1)
            self.assertIn("skipping vendor projects (util, aeneas)", notice)
            with self.assertRaisesRegex(AssertionError, "requires pinned Virgil"):
                self.validate(gitlink, checkout, strict=True)

    def test_gitlink_bump_requires_regeneration_even_if_checkout_is_old(self):
        for checkout in (self.revision, "a" * 40):
            with self.assertRaises(AssertionError) as error:
                self.validate("a" * 40, checkout)
            message = str(error.exception)
            for detail in (self.revision, "a" * 40, "python3 scripts/bench-corpus.py --write",
                           "CONTRIBUTING.md#updating-the-pinned-virgil-revision"):
                self.assertIn(detail, message)

    def test_small_hash_and_anchor_changes_still_fail_when_vendor_is_skipped(self):
        changed = copy.deepcopy(self.pinned)
        changed["projects"]["small"]["files"][0]["sha256"] = "0" * 64
        with mock.patch.object(bench.corpus, "MANIFEST") as manifest:
            manifest.read_text.return_value = json.dumps(changed)
            with self.assertRaisesRegex(AssertionError, "corpus sources or anchors changed"):
                self.validate(self.revision, "a" * 40)



spec = importlib.util.spec_from_file_location("mover", ROOT / "scripts/bench-worker-cpu.py")
mover = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mover)


class FakeProc:
    """Process and thread listings that a test changes between polls."""

    def __init__(self, children, tasks, executables=None):
        self.children, self.tasks, self.moved, self.lines = children, tasks, [], []
        self.executables = executables if executables is not None else {pid: "/server" for pid in children[100]}

    def listdir(self, path):
        pid = int(path.split("/")[2])
        tasks = self.tasks.get(pid)
        if tasks is None:
            raise FileNotFoundError(path)
        return [str(t) for t in (tasks.pop(0) if tasks and isinstance(tasks[0], list) else tasks)]

    def setaffinity(self, tid, cpus):
        self.moved.append((tid, cpus))

    def readlink(self, path):
        pid = int(path.split("/")[2])
        if pid not in self.executables:
            raise FileNotFoundError(path)
        return self.executables[pid]

    def mover(self, *executables, cpu_time=lambda pid: 1_000_000, preemptions=lambda: 0, clock=lambda: 0,
              start=lambda pid, parent: START):
        return mover.Mover(100, 14, executables or ["/server"], own=101,
                           children=lambda pid: self.children.get(pid, []), listdir=self.listdir,
                           setaffinity=self.setaffinity, write=self.lines.append, readlink=self.readlink,
                           cpu_time=cpu_time, start=start, preemptions=preemptions, clock=clock)


class WorkerCpuTest(unittest.TestCase):
    # --worker-cpu (#643): the helper's mover, the client's checks, and the
    # recorded JSON. The real-process test is at the end.

    @mock.patch.object(bench.os, "sched_setaffinity", create=True)
    @mock.patch.object(bench.shutil, "which", return_value="/usr/bin/taskset")
    def test_worker_cpu_needs_linux_and_a_distinct_allowed_cpu(self, which, _setaffinity):
        problem = lambda cpu, worker, platform="linux": bench.worker_cpu_problem(
            cpu, worker, [], platform=platform, allowed={2, 12, 14})
        self.assertIsNone(problem("auto", None))
        self.assertIsNone(problem("12", 14))
        self.assertIsNone(problem("auto", 14))
        self.assertIn("Linux", problem("12", 14, "darwin"))
        self.assertIn("needs --cpu auto or a numeric --cpu", problem("none", 14))
        self.assertIn("needs --cpu auto or a numeric --cpu", problem("-1", 14))
        self.assertIn("different CPU", problem("12", 12))
        self.assertIn("different CPU", problem("auto", 2))
        self.assertIn("allowed CPUs [2, 12, 14]", problem("12", 15))
        self.assertIn("allowed CPUs", problem("12", -1))
        which.return_value = None
        self.assertIn("needs taskset", problem("auto", 14))

    def test_cli_refuses_worker_cpu_before_pinning(self):
        for argv in (["--cpu", "3", "--worker-cpu", "3"], ["--cpu", "none", "--worker-cpu", "3"]):
            with mock.patch.object(sys, "argv", ["bench-lsp.py", *argv]), \
                    mock.patch.object(bench, "pin_cpu") as pin, contextlib.redirect_stderr(io.StringIO()) as err, \
                    self.assertRaises(SystemExit) as raised:
                bench.main()
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("--worker-cpu", err.getvalue())
            pin.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "needs a native Linux executable")
    def test_cli_rejects_a_launcher_in_an_interleaved_run_before_pinning(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            launcher = Path(temp) / "jvm-launcher"
            launcher.write_text("#!/bin/sh\nexec java -jar virgil-lsp.jar\n")
            launcher.chmod(0o755)
            argv = ["bench-lsp.py", "--cpu", "12", "--worker-cpu", "14",
                    "--exe", sys.executable, "--exe", str(launcher)]
            with mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(bench.os, "sched_setaffinity", create=True), \
                    mock.patch.object(bench.os, "sched_getaffinity", return_value={12, 14}, create=True), \
                    mock.patch.object(bench.shutil, "which", return_value="/usr/bin/taskset"), \
                    mock.patch.object(bench, "pin_cpu") as pin, contextlib.redirect_stderr(io.StringIO()) as err, \
                    self.assertRaises(SystemExit) as raised:
                bench.main()
            self.assertEqual(raised.exception.code, 2)
            self.assertIn(f"native Linux ELF server executable: {launcher}", err.getvalue())
            pin.assert_not_called()

    def test_cpu_lists_use_the_kernel_format(self):
        self.assertEqual(bench.cpu_list("14"), [14])
        self.assertEqual(bench.cpu_list("0-2,5,7-8"), [0, 1, 2, 5, 7, 8])
        with mock.patch.object(bench, "optional_file", return_value="Name:\tw\nCpus_allowed_list:\t12-13\n"):
            self.assertEqual(bench.allowed_cpus(7), [12, 13])
        with mock.patch.object(bench, "optional_file", return_value=None):
            self.assertIsNone(bench.allowed_cpus(7))

    def test_cpu_time_uses_first_schedstat_field(self):
        files = {"/proc/7/schedstat": "1234000 9999999 23\n"}
        self.assertEqual(mover.cpu_time_ns(7, read=files.__getitem__), 1_234_000)
        self.assertIsNone(mover.cpu_time_ns(8, read=mock.Mock(side_effect=FileNotFoundError)))

    def test_mover_moves_every_thread_of_each_new_worker_once(self):
        proc = FakeProc({100: [101, 200, 201, 202, 203], 101: [999], 200: [300], 201: [310], 202: [320], 203: [330]},
                        {999: [999], 300: [300, 301], 310: [310], 320: [320], 330: [330]},
                        {101: "/server", 200: "/server", 201: "/git", 202: "/alternate"})
        move = proc.mover("/server", "/alternate")
        move.poll()
        self.assertEqual(proc.moved, [(300, {14}), (301, {14}), (320, {14})])
        self.assertEqual(proc.lines, ["moved 200 300 4321 2 1000000 1000000",
                                      "moved 202 320 4321 1 1000000 1000000"])
        move.poll()
        self.assertEqual(len(proc.lines), 2)

    def test_mover_moves_replacements_and_a_reused_pid(self):
        proc = FakeProc({100: [200], 200: [300]}, {300: [300], 310: [310]})
        move = proc.mover()
        move.poll()
        proc.children[200] = [310]  # A replacement after a crash, restart, or retirement.
        move.poll()
        proc.children[200] = []
        move.poll()
        proc.children[200] = [300]  # A later worker with an old worker's PID.
        move.poll()
        self.assertEqual(proc.lines, ["moved 200 300 4321 1 1000000 1000000",
                                      "moved 200 310 4321 1 1000000 1000000",
                                      "moved 200 300 4321 1 1000000 1000000"])

    def test_mover_moves_a_reused_pid_that_no_poll_saw_free(self):
        # Worker 300 exits and a replacement gets PID 300 between two polls
        # (#647): its start time differs, so it is another worker.
        proc = FakeProc({100: [200], 200: [300, 301]}, {300: [300], 301: [301]})
        starts = {300: 1000, 301: None}  # 301 exited before its start time was read.
        move = proc.mover(start=lambda pid, parent: starts[pid] if parent == 200 else None)
        move.poll()
        move.poll()
        starts[300] = 2000
        move.poll()
        self.assertEqual(proc.lines, ["moved 200 300 1000 1 1000000 1000000", "gone 200 301 -",
                                      "moved 200 300 2000 1 1000000 1000000"])
        self.assertEqual(proc.moved, [(300, {14}), (300, {14})])

    def test_mover_keeps_the_report_for_a_retiring_worker(self):
        proc = FakeProc({100: [200], 200: [300]}, {300: [300]})
        start = 1000
        move = proc.mover(start=lambda pid, parent: start)
        move.poll()
        start = None
        move.poll()
        move.poll()
        self.assertEqual(proc.lines, ["moved 200 300 1000 1 1000000 1000000"])

        proc.children[200] = []
        move.poll()
        proc.children[200] = [300]
        start = 2000
        move.poll()
        self.assertEqual(proc.lines, ["moved 200 300 1000 1 1000000 1000000",
                                      "moved 200 300 2000 1 1000000 1000000"])
        self.assertEqual(proc.moved, [(300, {14}), (300, {14})])

    def test_mover_keeps_worker_reports_separate_by_server(self):
        proc = FakeProc({100: [200], 200: [300]}, {300: [300]}, {200: "/server", 201: "/server"})
        starts = {(300, 200): 1000, (300, 201): None}
        move = proc.mover(start=lambda pid, parent: starts[pid, parent])
        move.poll()

        proc.children[100].append(201)
        proc.children[201] = [300]
        move.poll()
        self.assertEqual(proc.lines, ["moved 200 300 1000 1 1000000 1000000", "gone 201 300 -"])
        self.assertEqual(proc.moved, [(300, {14})])

    def test_mover_checks_worker_identity_after_moving_all_threads(self):
        moved = "moved 200 300 1000 2 1000000 1000000"
        for final_start, report in ((1000, moved), (None, moved),
                                    (2000, "failed 200 300 1000 worker PID reused during the move")):
            with self.subTest(final_start=final_start):
                proc = FakeProc({100: [200], 200: [300]}, {300: [300, 301]})

                def start(pid, parent):
                    self.assertEqual((pid, parent), (300, 200))
                    return final_start if len(proc.moved) == 2 else 1000

                proc.mover(start=start).poll()
                self.assertEqual(proc.moved, [(300, {14}), (301, {14})])
                self.assertEqual(proc.lines, [report])

    def test_start_time_comes_after_the_last_parenthesis_of_stat(self):
        fields = " ".join(str(n) for n in range(5, 53))  # Fields 5 to 52; the start time is field 22.
        files = {"/proc/7/stat": f"7 (a) b (c d)) S 5 {fields}\n", "/proc/8/stat": "8 (w) S 5 6\n"}

        def read(path):
            if path not in files:
                raise FileNotFoundError(path)
            return files[path]
        self.assertEqual(mover.start_ticks(7, 5, read=read), 22)
        self.assertIsNone(mover.start_ticks(7, 6, read=read))  # The PID now names another process's child.
        self.assertIsNone(mover.start_ticks(8, 5, read=read))  # Truncated.
        self.assertIsNone(mover.start_ticks(9, 5, read=read))  # Exited.

    def test_mover_follows_threads_started_while_moving(self):
        proc = FakeProc({100: [200], 200: [300]}, {300: [[300], [300, 302], [300, 302]]})
        proc.mover().poll()
        self.assertEqual(proc.moved, [(300, {14}), (302, {14})])
        self.assertEqual(proc.lines, ["moved 200 300 4321 2 1000000 1000000"])

    def test_mover_reads_cpu_time_just_before_the_main_thread_moves(self):
        # A moved worker can run on the helper's CPU for a whole scheduler slice
        # before the nice-19 helper runs again (#643), so the CPU time is read
        # before the main thread moves, not after any thread has moved.
        proc = FakeProc({100: [200], 200: [300]}, {300: [301, 300]})
        events = []
        now_ns, switches = 10_000_000, 0

        def clock():
            nonlocal switches
            timestamp = now_ns
            switches += 1
            return timestamp

        def setaffinity(tid, cpus):
            nonlocal now_ns
            events.append(("move", tid))
            proc.moved.append((tid, cpus))
            if tid == 300:
                now_ns += 3_800_000

        def cpu_time(pid):
            events.append(("cpu", pid))
            return 5_200_000 if proc.moved else 1_400_000
        proc.setaffinity = setaffinity
        proc.mover(cpu_time=cpu_time, preemptions=lambda: switches, clock=clock).poll()
        self.assertEqual(events, [("cpu", 300), ("move", 300), ("move", 301)])
        self.assertEqual(proc.lines, ["moved 200 300 4321 2 1400000 1400000"])

    def test_mover_bounds_cpu_time_when_preempted_before_migration(self):
        proc = FakeProc({100: [200], 200: [300]}, {300: [300, 301]})
        now_ns, switches = 10_000_000, 7

        def cpu_time(pid):
            nonlocal now_ns, switches
            now_ns += 4_600_000
            switches += 1
            return 400_000

        def setaffinity(tid, cpus):
            nonlocal now_ns
            now_ns += {300: 1_000_000, 301: 3_000_000}[tid]
            proc.moved.append((tid, cpus))

        proc.setaffinity = setaffinity
        proc.mover(cpu_time=cpu_time, preemptions=lambda: switches, clock=lambda: now_ns).poll()
        self.assertEqual(proc.lines, ["moved 200 300 4321 2 6000000 400000"])
        session = fake_mover(bench, proc.lines).session(200, [{"role": "worker", "pid": 300, "cpus_allowed": [14]}])
        self.assertEqual(session["problems"], [("worker CPU time before its move exceeds the limit", 300, 6_000_000)])
        self.assertEqual((session["moves"][0]["cpu_before_move_ns"], session["moves"][0]["cpu_at_move_ns"]),
                         (6_000_000, 400_000))

    def test_moved_at_end_uses_raw_cpu_time_even_when_preemption_adjusts_it(self):
        # The raw reading at the move still shows all the worker's CPU time
        # was before the move; the adjusted value remains for the 5 ms check.
        move = fake_mover(bench, ["moved 200 300 4321 2 6000000 400000"])
        with mock.patch.object(bench, "process_tree",
                               return_value={200: ("server", 1, 1), 300: ("worker", 1, 1)}), \
                mock.patch.object(bench.worker_affinity, "start_ticks", return_value=START), \
                mock.patch.object(bench.worker_affinity, "cpu_time_ns", return_value=400_000):
            move.settle(200)
        session = move.session(200, [{"role": "worker", "pid": 300, "cpus_allowed": [14]}])
        self.assertEqual((session["moved_at_end"], session["problems"]),
                         (1, [("worker CPU time before its move exceeds the limit", 300, 6_000_000)]))

    def test_mover_reports_gone_and_failed_workers(self):
        proc = FakeProc({100: [200, 201], 200: [300, 304], 201: [301, 302]},
                        {301: [301, 303], 302: [302], 304: [304]})

        def setaffinity(tid, cpus):
            if tid == 302:
                raise PermissionError(1, "Operation not permitted")
            if tid in (303, 304):
                raise ProcessLookupError(3, "No such process")  # A thread that exited.
            proc.moved.append((tid, cpus))
        proc.setaffinity = setaffinity
        proc.mover().poll()
        self.assertEqual(proc.lines, ["gone 200 300 4321", "gone 200 304 4321",
                                      "moved 201 301 4321 1 1000000 1000000",
                                      "failed 201 302 4321 Operation not permitted"])

    def test_mover_cannot_report_success_without_cpu_time(self):
        proc = FakeProc({100: [200], 200: [300]}, {300: [300]})
        proc.mover(cpu_time=lambda pid: None).poll()
        self.assertEqual(proc.lines, ["failed 200 300 4321 could not read worker CPU time before moving its main thread"])

    def test_children_come_from_every_thread(self):
        files = {"/proc/5/task/5/children": "7 8 ", "/proc/5/task/6/children": "9"}

        def read(path):
            if path not in files:
                raise FileNotFoundError(path)
            return files[path]
        self.assertEqual(mover.read_children(5, listdir=lambda path: ["5", "6", "10"], read=read), [7, 8, 9])
        self.assertEqual(mover.read_children(5, listdir=mock.Mock(side_effect=FileNotFoundError)), [])

    def test_problems_name_every_worker_not_moved_or_off_its_cpu(self):
        moved = [{"status": "moved", "worker": 7, "threads": 1, "cpu_before_move_ns": 5_000_000}]
        self.assertEqual(bench.worker_cpu_problems(14, moved, [{"role": "worker", "pid": 7, "cpus_allowed": [14]}],
                                                   logged=[7]), [])
        self.assertEqual(bench.worker_cpu_problems(14, []), [])
        self.assertEqual(bench.worker_cpu_problems(14, [], logged=[7]), [("workers that weren't moved", [7])])
        summary = {"processes": [{"role": "server", "pid": 5}, {"role": "worker", "pid": 8}],
                   "cpu_violations": [{"pid": 7, "samples": 2, "first_at_s": 0.2, "cpus_allowed": [12]}]}
        self.assertEqual(bench.worker_cpu_problems(14, moved + [{"status": "failed", "worker": 9, "error": "denied"}],
                                                   [{"role": "worker", "pid": 7, "cpus_allowed": [12]},
                                                    {"role": "server", "pid": 5, "cpus_allowed": [12]}], summary),
                         [("worker move failed", {"status": "failed", "worker": 9, "error": "denied"}),
                          ("workers that weren't moved", [8, 9]),
                          ("worker on another CPU at the end of the session", 7, [12]),
                          ("worker on another CPU while sampled", summary["cpu_violations"][0])])
        self.assertEqual(bench.worker_cpu_problems(14, moved + [{"status": "gone", "worker": 7}]),
                         [("workers that weren't moved", [7])])
        self.assertEqual(bench.worker_cpu_problems(14, [{"status": "gone", "worker": 8}]),
                         [("workers that weren't moved", [8])])

    def test_worker_inventory_from_probes_and_server_lifecycle_logs(self):
        self.assertEqual(bench.worker_pids("virgil-lsp: started\n"), set())
        self.assertEqual(bench.worker_pids("BENCH server 1 worker_pid 7\nBENCH worker 1 worker_pid 8\n"
                                           "BENCH server 2 worker_pid 9\n"), {7, 9})
        log = ("virgil-lsp: replacing analysis worker 6 after 1 analyses (limit 1)\n"
               "virgil-lsp: warning: analysis worker 8 crashed during an analysis; it ended with signal 9\n"
               "virgil-lsp: analysis worker 9 crashed during an analysis; it ended with signal 9\n"
               "virgil-lsp: replacing analysis worker 10 because its live heap reached 9 bytes (limit 8)\n")
        move = fake_mover(bench, ["moved 5 6 4321 1 1000000 1000000", "moved 5 7 4321 1 1000000 1000000"])
        record = move.session(5, [{"role": "worker", "pid": 7, "cpus_allowed": [14]}], logged=bench.worker_pids(log))
        self.assertEqual(record["problems"], [("workers that weren't moved", [8, 9, 10])])

    def sampler(self, passes, cpus, worker_cpu=14):
        clock = iter([0, 0, .01, .06, .2, .3])
        return bench.ResourceSampler(1, read=lambda: passes.pop(0), clock=lambda: next(clock),
                                     worker_cpu=worker_cpu, cpus=lambda pid: cpus.pop(0))

    def test_sampler_checks_each_worker_by_cpu_time(self):
        rows = {1: ("server", 1, 1), 2: ("worker", 1, 1)}
        sampler = self.sampler([rows] * 5, [[12]] * 6 + [[14], None])
        with mock.patch.object(bench.worker_affinity, "cpu_time_ns",
                               side_effect=[0, 1_000_000, 5_000_000]):
            for _ in range(5):
                sampler.sample()
        summary = sampler.stop()
        worker = summary["processes"][1]
        self.assertEqual((summary["worker_cpu"], summary["cpu_violations"]), (14, []))
        self.assertEqual(worker["cpus_allowed"], [[12], [14]])
        cpu_time = 5_000_000

        def affinity(pid):
            nonlocal cpu_time
            cpu_time += 1
            return [12, 13]

        sampler = bench.ResourceSampler(1, read=lambda: rows, cpus=affinity, worker_cpu=14, clock=lambda: 0)
        with mock.patch.object(bench.worker_affinity, "cpu_time_ns", side_effect=lambda pid: cpu_time):
            sampler.sample()
        self.assertEqual(sampler.stop()["cpu_violations"], [{"pid": 2, "samples": 1, "first_at_s": 0,
                                                            "cpus_allowed": [12, 13], "cpu_used_ns": 5_000_001}])

    def test_sampler_does_not_report_cpu_time_across_migration(self):
        rows = {1: ("server", 1, 1), 2: ("worker", 1, 1)}
        for confirmed, history in (([14], [[12], [14]]), (None, [[12]])):
            with self.subTest(confirmed=confirmed):
                sampler = self.sampler([rows], [[12], confirmed])
                with mock.patch.object(bench.worker_affinity, "cpu_time_ns", return_value=6_800_000):
                    sampler.sample()
                summary = sampler.stop()
                self.assertEqual(summary["cpu_violations"], [])
                self.assertEqual(summary["processes"][1]["cpus_allowed"], history)

    def test_sampler_without_worker_cpu_reads_and_records_no_cpus(self):
        sampler = self.sampler([{1: ("server", 1, 1), 2: ("worker", 1, 1)}], [], worker_cpu=None)
        sampler.sample()
        summary = sampler.stop()
        self.assertNotIn("worker_cpu", summary)
        self.assertNotIn("cpu_violations", summary)
        self.assertNotIn("cpus_allowed", summary["processes"][1])

    def test_host_records_the_worker_cpu_next_to_the_client_affinity(self):
        affinity = {"requested": "12", "method": "taskset", "before": [12, 14], "effective": [12]}
        worker = {"requested": 14, "method": bench.WorkerCpu.METHOD, "sessions": 0}
        host = json.loads(json.dumps(bench.host_info(affinity, worker)))
        self.assertEqual(host["affinity"]["effective"], [12])
        self.assertEqual(host["worker_affinity"], worker)
        self.assertEqual(set(host["governors"]), {"12", "14"})
        self.assertNotIn("worker_affinity", bench.host_info(affinity))

    def test_session_records_moves_and_final_cpus(self):
        pinned = json.loads(bench.corpus.MANIFEST.read_text())

        def run(block):
            block.s, block.command = mock.Mock(proc=mock.Mock(pid=5)), ["server"]
            block.finish_session()

        for mask, used, output_name, problems in (
                (14, 5_000_000, "bench.json", []),
                (12, 1_000_000, "-", [["worker on another CPU at the end of the session", 7, [12]]]),
                (14, 5_000_001, "bench.json", [["worker CPU time before its move exceeds the limit", 7, 5_000_001]])):
            with self.subTest(mask=mask, cpu_before_move_ns=used), tempfile.TemporaryDirectory(dir=ROOT) as temp:
                output = "-" if output_name == "-" else Path(temp) / output_name
                with worker_capture(bench, "bench-lsp.py", output, mask, used), \
                        mock.patch.object(bench.corpus, "validate", return_value=(pinned, pinned["projects"])), \
                        mock.patch.object(bench.corpus, "generate", return_value=pinned), \
                        mock.patch.object(bench.Block, "run", run), contextlib.redirect_stderr(io.StringIO()), \
                        contextlib.redirect_stdout(io.StringIO()) as stdout:
                    if problems:
                        with self.assertRaisesRegex(AssertionError, "workers not kept on --worker-cpu"):
                            bench.main()
                    else:
                        bench.main()
                if output == "-":
                    capture = stdout.getvalue()
                else:
                    capture = (output if not problems else output.with_suffix(".json.failure.json")).read_text()
                process = json.loads(capture)["blocks"][0]["processes"][0]
                self.assertEqual(process["resources"][1]["cpus_allowed"], [mask])
                self.assertEqual(process["worker_cpu"], {
                    "cpu": 14, "moved": 1, "moved_at_end": 1, "problems": problems,
                    "moves": [{"status": "moved", "worker": 7, "start_ticks": START, "threads": 1,
                               "cpu_before_move_ns": used, "cpu_at_move_ns": used}]})

    @mock.patch.object(bench.worker_affinity, "cpu_time_ns", return_value=None)
    @mock.patch.object(bench.worker_affinity, "start_ticks", return_value=START)
    def test_settle_gives_up_on_a_worker_the_helper_never_reports(self, _start_ticks, _cpu_time_ns):
        move = fake_mover(bench, ["moved 5 7 4321 1 1000000 1000000"])
        with mock.patch.object(bench, "process_tree", return_value={5: ("server", 1, 1), 7: ("worker", 1, 1)}):
            move.settle(5)  # Already reported: no wait.
        self.assertEqual(move.session(5, logged=[7])["moved_at_end"], 0)
        with mock.patch.object(bench, "process_tree", return_value={5: ("server", 1, 1), 8: ("worker", 1, 1)}):
            start = time.monotonic()
            move.settle(5, timeout=0.05)
            self.assertGreaterEqual(time.monotonic() - start, 0.05)
        record = move.session(5)
        self.assertEqual((record["moved_at_end"], record["problems"]), (0, [("workers that weren't moved", [8])]))
        self.assertEqual(move.info["problems"], [{"server": 5, "problem": ("workers that weren't moved", [8])}])

    @mock.patch.object(bench.worker_affinity, "cpu_time_ns", return_value=None)
    @mock.patch.object(bench.worker_affinity, "start_ticks", return_value=2000)
    def test_session_keeps_each_lifetime_of_a_reused_pid(self, _start_ticks, _cpu_time_ns):
        # Two workers with PID 7 and different start times (#647) are two
        # moves, and a move of the first doesn't satisfy the second.
        move = fake_mover(bench, ["moved 5 7 1000 1 1000000 1000000", "moved 5 7 2000 1 1000000 1000000"])
        with mock.patch.object(bench, "process_tree", return_value={5: ("server", 1, 1), 7: ("worker", 1, 1)}):
            move.settle(5)
        record = move.session(5, logged=[7])
        self.assertEqual((record["moved"], record["problems"]), (2, []))
        self.assertEqual([m["start_ticks"] for m in record["moves"]], [1000, 2000])
        self.assertEqual(move.info["workers_moved"], 2)
        move = fake_mover(bench, ["moved 5 7 1000 1 1000000 1000000"])
        with mock.patch.object(bench, "process_tree", return_value={5: ("server", 1, 1), 7: ("worker", 1, 1)}):
            move.settle(5, timeout=0.01)
        record = move.session(5, [{"role": "worker", "pid": 7, "cpus_allowed": [14]}], logged=[7])
        self.assertEqual((record["moved"], record["problems"]), (1, [("workers that weren't moved", [7])]))
        self.assertEqual(bench.worker_cpu_problems(14, [{"status": "gone", "worker": 8, "start_ticks": None}]),
                         [("workers that weren't moved", [8])])

    def test_moved_at_end_counts_a_worker_that_finished_before_its_move(self):
        for end_cpu, expected in ((1_000_000, 1), (1_000_001, 0), (None, 0)):
            with self.subTest(end_cpu=end_cpu):
                move = fake_mover(bench, ["moved 5 7 4321 1 1000000 1000000"])
                with mock.patch.object(bench, "process_tree",
                                       return_value={5: ("server", 1, 1), 7: ("worker", 1, 1)}), \
                        mock.patch.object(bench.worker_affinity, "start_ticks", return_value=START), \
                        mock.patch.object(bench.worker_affinity, "cpu_time_ns", return_value=end_cpu):
                    move.settle(5)
                record = move.session(5, logged=[7])
                self.assertEqual(record["moved_at_end"], expected)

    def test_moved_at_end_does_not_count_zero_cpu_unchanged(self):
        # A worker moved before it ran and that never ran did no work before
        # its move, so 0 == 0 must not count as a late move.
        move = fake_mover(bench, ["moved 5 7 4321 1 0 0"])
        with mock.patch.object(bench, "process_tree",
                               return_value={5: ("server", 1, 1), 7: ("worker", 1, 1)}), \
                mock.patch.object(bench.worker_affinity, "start_ticks", return_value=START), \
                mock.patch.object(bench.worker_affinity, "cpu_time_ns", return_value=0):
            move.settle(5)
        record = move.session(5, logged=[7])
        self.assertEqual(record["moved_at_end"], 0)

    def test_pending_move_with_unchanged_end_cpu_counts_once(self):
        move = fake_mover(bench, [], ["moved 5 7 4321 1 1000000 1000000"])
        with mock.patch.object(bench, "process_tree",
                               return_value={5: ("server", 1, 1), 7: ("worker", 1, 1)}), \
                mock.patch.object(bench.worker_affinity, "start_ticks", return_value=START), \
                mock.patch.object(bench.worker_affinity, "cpu_time_ns", return_value=1_000_000):
            move.settle(5)
        self.assertIn((7, START), move.late[5])
        self.assertEqual(move.end_cpu[5], {(7, START): 1_000_000})
        self.assertEqual(move.session(5, logged=[7])["moved_at_end"], 1)

    def test_settle_discards_end_cpu_when_the_worker_pid_is_reused(self):
        move = fake_mover(bench, ["moved 5 7 4321 1 1000000 1000000"])
        with mock.patch.object(bench, "process_tree",
                               return_value={5: ("server", 1, 1), 7: ("worker", 1, 1)}), \
                mock.patch.object(bench.worker_affinity, "start_ticks",
                                  side_effect=[START, START, START + 1]), \
                mock.patch.object(bench.worker_affinity, "cpu_time_ns", return_value=1_000_000) as cpu:
            move.settle(5)
        self.assertEqual(move.end_cpu[5], {})
        cpu.assert_called_once_with(7)
        self.assertEqual(move.session(5, logged=[7])["moved_at_end"], 0)

    def test_settle_skips_end_cpu_when_the_worker_exits_or_schedstat_is_unreadable(self):
        for label, starts, cpu in (("exited", [START, None], mock.Mock()),
                                   ("unreadable", [START, START], mock.Mock(return_value=None))):
            with self.subTest(label=label):
                move = fake_mover(bench, ["moved 5 7 4321 1 1000000 1000000"])
                with mock.patch.object(bench, "process_tree",
                                       return_value={5: ("server", 1, 1), 7: ("worker", 1, 1)}), \
                        mock.patch.object(bench.worker_affinity, "start_ticks", side_effect=starts), \
                        mock.patch.object(bench.worker_affinity, "cpu_time_ns", cpu):
                    move.settle(5)
                self.assertEqual(move.end_cpu[5], {})
                if label == "exited":
                    cpu.assert_not_called()
                else:
                    cpu.assert_called_once_with(7)
                self.assertEqual(move.session(5, logged=[7])["moved_at_end"], 0)

    def test_settle_keeps_earlier_end_cpu_across_repeated_settles(self):
        move = fake_mover(bench, ["moved 5 7 1000 1 1000000 1000000"],
                          ["moved 5 8 2000 1 1000000 1000000"])
        with mock.patch.object(bench, "process_tree",
                               return_value={5: ("server", 1, 1), 7: ("worker", 1, 1)}), \
                mock.patch.object(bench.worker_affinity, "start_ticks", return_value=1000), \
                mock.patch.object(bench.worker_affinity, "cpu_time_ns", return_value=1_000_000):
            move.settle(5)
        with mock.patch.object(bench, "process_tree",
                               return_value={5: ("server", 1, 1), 8: ("worker", 1, 1)}), \
                mock.patch.object(bench.worker_affinity, "start_ticks", return_value=2000), \
                mock.patch.object(bench.worker_affinity, "cpu_time_ns", return_value=2_000_000):
            move.settle(5)
        record = move.session(5, logged=[7, 8])
        self.assertEqual((record["moved"], record["moved_at_end"]), (2, 1))

    @unittest.skipUnless(hasattr(os, "sched_setaffinity") and Path("/proc/self/task").is_dir()
                         and len(os.sched_getaffinity(0)) > 1, "needs Linux and two allowed CPUs")
    def test_real_helper_moves_each_worker_and_its_replacement(self):
        # A stand-in server whose child, and then that child's replacement,
        # has two threads; both threads of each must end up on the CPU.
        client_cpu, *_, cpu = sorted(os.sched_getaffinity(0))
        move = bench.WorkerCpu(cpu, [Path(sys.executable).resolve()])
        self.addCleanup(move.close)
        self.assertEqual(move.info["helper_affinity"], [cpu])
        server = subprocess.Popen([sys.executable, "-c", f"""import os, signal, sys, threading, time
os.sched_setaffinity(0, {{{client_cpu}}})
for _ in range(2):
    ready, child_ready = os.pipe()
    worker = os.fork()
    if worker == 0:
        threading.Thread(target=time.sleep, args=(30,), daemon=True).start()
        os.write(child_ready, b"1")
        time.sleep(30)
        os._exit(0)
    os.close(child_ready)
    assert os.read(ready, 1) == b"1"
    os.close(ready)
    print(worker, flush=True)
    try:
        sys.stdin.readline()
    finally:
        os.kill(worker, signal.SIGKILL)
        os.waitpid(worker, 0)
"""], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(server.communicate)
        workers = []
        for _ in range(2):
            workers.append(int(server.stdout.readline()))
            move.settle(server.pid, timeout=10)
            self.assertIn(workers[-1], {m["worker"] for m in move.moves[server.pid] if m["status"] == "moved"})
            tasks = Path(f"/proc/{workers[-1]}/task")
            self.assertEqual(len(list(tasks.iterdir())), 2)
            self.assertTrue(all(os.sched_getaffinity(int(t.name)) == {cpu} for t in tasks.iterdir()))
            self.assertEqual(bench.allowed_cpus(workers[-1]), [cpu])
            server.stdin.write("\n")
            server.stdin.flush()
        server.wait(10)
        record = move.session(server.pid, logged=workers)
        # The helper usually moves a worker before its second thread starts,
        # and that thread inherits the CPU, so either count is right.
        self.assertEqual([(m["status"], m["worker"]) for m in record["moves"]], [("moved", w) for w in workers])
        self.assertTrue(all(m["threads"] in (1, 2) for m in record["moves"]), record)
        # How much CPU time a worker used before its move depends on how busy the
        # host is; the tests above check that limit with exact times.
        problems = [p for p in record["problems"] if p[0] != "worker CPU time before its move exceeds the limit"]
        self.assertEqual((record["moved"], problems), (2, []))

if __name__ == "__main__":
    unittest.main()
