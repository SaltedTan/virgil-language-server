#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Implementation navigation over stdio: definition's snapshot rules, method-body
fallback, and the retained hierarchy after worker replacement."""
import json
from pathlib import Path
import sys
import tempfile
import time

import worker

A = ('/* é𝄞\t */ class Shape {\n'
     '\tdef area() -> int { return 0; }\n'
     '}\n'
     '/* é𝄞\t */ class Square extends Shape {\n'
     '\tdef area() -> int { return 1; }\n'
     '}\n')
B = ('component C {\n'
     '\tvar count: int;\n'
     '\tdef total(s: Shape, q: Square) -> int { /* é𝄞\t */ return s.area() + q.area() + "abc".length; }\n'
     '}\n'
     '/* é𝄞\t */ class Circle extends Shape {\n'
     '\tdef area() -> int { return 2; }\n'
     '}\n')
# Builtin types where a type starts, builtins used as values, and an
# inheritance cycle, which verification reports.
C = ('component D {\n'
     '\tvar a: Array<int>;\n'
     '\tvar u: u32;\n'
     '\tvar q: Missing;\n'
     '\tdef m() -> int {\n'
     '\t\tvar b = Array<bool>.new(1);\n'
     '\t\treturn int.max + a.length + b.length;\n'
     '\t}\n'
     '}\n'
     'class P extends Q { }\n'
     'class Q extends P { }\n'
     'class Tail extends P { }\n')
# Builtin types that only read-only arrays add, in a project that sets them,
# where the program verifies.
R = 'component R { var a: array<int>; var r: range<int>; }\n'


def at(text, offset):
    prefix = text[:offset]
    return {'line': prefix.count('\n'),
            'character': len(prefix.rsplit('\n', 1)[-1].encode('utf-16-le')) // 2}


def position(text, needle, skip=0):
    return at(text, text.index(needle) + skip)


# The Location of {name}, the first in {needle}, in {text} at {path}.
def location(path, text, needle, name):
    begin = text.index(needle) + needle.index(name)
    return {'uri': path.as_uri(), 'range': {'start': at(text, begin), 'end': at(text, begin + len(name))}}


def open_file(s, path, text):
    s.send('textDocument/didOpen', {'textDocument': {
        'uri': path.as_uri(), 'languageId': 'virgil', 'version': 1, 'text': text}}, request=False)


def change_params(path, text, version):
    return {'textDocument': {'uri': path.as_uri(), 'version': version},
            'contentChanges': [{'text': text}]}


def change(s, path, text, version):
    s.send('textDocument/didChange', change_params(path, text, version), request=False)


def implementation_params(path, text, needle, skip):
    return {'textDocument': {'uri': path.as_uri()}, 'position': position(text, needle, skip)}


def query(s, path, text, needle, skip=0):
    return s.result(s.send('textDocument/implementation', implementation_params(path, text, needle, skip)))


def expect_worker_crash(s, request_id):
    reply = s.reply(request_id)
    assert reply['error']['code'] == -32803, reply
    message = reply['error']['message']
    assert message.startswith('the analysis worker crashed'), reply
    return message


def substitutions(s):
    value = s.result(s.send('virgil-lsp/snapshot'))
    return [v for v in value['documentVersions'] if 'substitution' in v]


class Session(worker.Session):
    # A failed automatic analysis warns the client once.
    NOTIFICATIONS = ("textDocument/publishDiagnostics", "window/showMessage")

    def send_together(self, *messages):
        frames = []
        for fields in messages:
            msg = {'jsonrpc': '2.0', **fields}
            self.transcript.append(('send', msg))
            payload = json.dumps(msg, separators=(',', ':')).encode()
            frames.append(f'Content-Length: {len(payload)}\r\n\r\n'.encode() + payload)
        self.raw(b''.join(frames))


def run(exe, root):
    a, b, c, extra, loose = (root / name for name in ('A.v3', 'B.v3', 'C.v3', 'Extra.v3', 'Loose.v3'))
    for path, text in ((a, A), (b, B), (c, C), (extra, 'class Extra { }\n'), (loose, B)):
        path.write_text(text)
    (root / '.virgil-lsp.json').write_text(json.dumps({'version': 1, 'projects': [
        {'name': 'shapes', 'sources': ['A.v3', 'B.v3', 'C.v3']}]}))
    # Retire every completed worker. An unrelated analysis launches
    # and replaces another worker while the context keeps its first snapshot.
    # Idle completion after 2 seconds of quiet could complete the snapshot before the first request does.
    s = Session(exe, '--worker-max-analyses=1', '--idle-completion-ms=0')
    try:
        caps = s.result(s.send('initialize', {'rootUri': root.as_uri()}))['capabilities']
        assert caps['implementationProvider'] is True
        open_file(s, b, B)
        square = location(a, A, 'class Square', 'Square')
        circle = location(b, B, 'class Circle', 'Circle')
        # In byte order of path and then by offset, after non-ASCII text, in
        # an open file and a closed one.
        deadline = time.monotonic() + 15
        snapshot = s.result(s.send('virgil-lsp/snapshot'))
        while snapshot is None and time.monotonic() < deadline:
            time.sleep(0.01)
            snapshot = s.result(s.send('virgil-lsp/snapshot'))
        assert snapshot is not None and snapshot['complete'] is False, snapshot
        found = query(s, b, B, 's: Shape', 3)
        snapshot = s.result(s.send('virgil-lsp/snapshot'))
        assert snapshot is not None and snapshot['complete'] is True, snapshot
        assert found == [square, circle]
        retirement = 'after 1 analyses (limit 1)'
        retirements_before = s.logs().count(retirement)
        assert retirements_before >= 1, s.logs()
        s.result(s.analyze([extra.as_uri()]))
        assert s.logs().count(retirement) > retirements_before, s.logs()
        assert query(s, a, A, 'class Shape', 6) == [square, circle]
        areas = [location(a, A, 'def area() -> int { return 1', 'area'), location(b, B, 'def area() -> int { return 2', 'area')]
        assert query(s, b, B, 's.area()', 2) == areas
        assert query(s, a, A, 'def area() -> int { return 0', 4) == areas
        # Never the declaration itself; an overriding method that nothing
        # overrides, other names, and a builtin give an empty list.
        assert query(s, a, A, 'class Square', 6) == []
        assert query(s, b, B, 'q.area()', 2) == []
        for needle, skip in (('var count', 4), ('s: Shape', 0), ('component C', 10), ('.length', 1)):
            assert query(s, b, B, needle, skip) == [], needle
        # Builtin types in annotations, type arguments, and a result type,
        # including just past a name, and builtins used as values, in a
        # closed file; an unresolved type name selects nothing.
        assert query(s, b, B, 'count: int', 7) == []
        for needle, skip in (('Array<int>;', 0), ('Array<int>;', 6), ('Array<int>;', 9), ('u32', 1), ('-> int', 3),
                             ('Array<bool>', 0), ('Array<bool>', 6), ('int.max', 0), ('int.max', 4)):
            assert query(s, c, C, needle, skip) == [], needle
        assert query(s, c, C, 'Missing', 2) is None
        # Verification rejects P -> Q but retains Q -> P and Tail -> P.
        # The cycle's diagnostic and the surviving implementations arrive.
        published = [m['params'] for d, m in s.transcript if d == 'recv' and m.get('method') == 'textDocument/publishDiagnostics'
                     and m['params']['uri'] == c.as_uri()]
        assert published and any(d['code'] == 'InheritanceError' for d in published[-1]['diagnostics']), published
        assert query(s, c, C, 'class P', 6) == [location(c, C, 'class Q', 'Q'), location(c, C, 'class Tail', 'Tail')]
        assert query(s, c, C, 'class Q', 6) == []
        assert 'malformed' not in s.logs(), s.logs()
        # Nothing selected: a comment.
        assert query(s, b, B, 'é𝄞\t */ class Circle', 1) is None
        # A stale snapshot with an analysis pending waits for the new one.
        added = B + 'class Hexagon extends Square { }\n'
        change(s, b, added, 2)
        assert query(s, a, A, 'class Square', 6) == [location(b, added, 'class Hexagon', 'Hexagon')]
        # Method-body fallback: a query outside the excluded body maps every
        # location to the current text, and one inside the body gets null.
        broken = added.replace('/* é𝄞\t */ return s.area()', 'var bad = ;\n\t\t/* é𝄞\t */ return s.area()')
        change(s, b, broken, 3)
        moved = [square, location(b, broken, 'class Circle', 'Circle'), location(b, broken, 'class Hexagon', 'Hexagon')]
        moved.sort(key=lambda l: (l['uri'], l['range']['start']['line'], l['range']['start']['character']))
        assert query(s, a, A, 'class Shape', 6) == moved
        assert len(substitutions(s)) == 1
        assert query(s, b, broken, 'extends Shape', 8) == moved
        assert query(s, b, broken, 's.area()', 2) is None
        # A parse error outside any method body suppresses the answer.
        change(s, b, added + 'class Broken {\n', 4)
        assert query(s, a, A, 'class Shape', 6) is None
        assert not substitutions(s)
        change(s, b, added, 5)
        assert query(s, a, A, 'class Square', 6) == [location(b, added, 'class Hexagon', 'Hexagon')]
        # The edit's analysis would leave closed A.v3 and C.v3 out, so the
        # request waits for a complete analysis, which crashes: the request
        # fails with its reason. The failure is latched, so the next request
        # fails at once with the same reason, until a later edit analyzes
        # again.
        crash = added + 'def x: i32 = 0i;\n'
        crash_id = 'crashing-edit'
        crash_log = 'automatic analysis of project shapes failed: the analysis worker crashed'
        expected_crashes = s.logs().count(crash_log) + 2
        s.send_together(
            {'method': 'textDocument/didChange', 'params': change_params(b, crash, 6)},
            {'id': crash_id, 'method': 'textDocument/implementation',
             'params': implementation_params(a, A, 'class Shape', 6)},
        )
        first_reason = expect_worker_crash(s, crash_id)
        deadline = time.monotonic() + 15
        while s.logs().count(crash_log) < expected_crashes and time.monotonic() < deadline:
            time.sleep(0.01)
        assert s.logs().count(crash_log) == expected_crashes, s.logs()
        latched_id = s.send('textDocument/implementation', implementation_params(a, A, 'class Square', 6))
        latched_reason = expect_worker_crash(s, latched_id)
        assert latched_reason == first_reason, (first_reason, latched_reason)
        assert s.logs().count(crash_log) == expected_crashes, s.logs()
        change(s, b, added, 7)
        assert query(s, a, A, 'class Square', 6) == [location(b, added, 'class Hexagon', 'Hexagon')]
        # A document in no project.
        open_file(s, loose, B)
        assert query(s, loose, B, 's: Shape', 3) is None
        # Invalid params go through the same deferred method validation.
        reply = s.reply(s.send('textDocument/implementation', {'position': {'line': 0, 'character': 0}}))
        assert reply['error']['code'] == -32602, reply
        s.shutdown()
    except BaseException:
        print(json.dumps(s.transcript, indent=2), file=sys.stderr)
        print(s.logs(), file=sys.stderr)
        raise
    finally:
        s.close()


# The builtin types are those of the project's language options, as
# completion's are: read-only arrays add array and range.
def run_options(exe, root):
    r = root / 'R.v3'
    r.write_text(R)
    (root / '.virgil-lsp.json').write_text(json.dumps({'version': 1, 'projects': [
        {'name': 'read-only', 'sources': ['R.v3'], 'compilerArgs': ['-lang:read-only-arrays']}]}))
    s = Session(exe)
    try:
        s.result(s.send('initialize', {'rootUri': root.as_uri()}))
        open_file(s, r, R)
        for needle, skip in (('array<', 0), ('range<', 2), ('array<int>', 7), ('range<int>', 6)):
            assert query(s, r, R, needle, skip) == [], needle
        # Nothing selected: whitespace.
        assert query(s, r, R, '; }', 1) is None
        s.shutdown()
    except BaseException:
        print(json.dumps(s.transcript, indent=2), file=sys.stderr)
        print(s.logs(), file=sys.stderr)
        raise
    finally:
        s.close()


def main():
    exe = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix='implementation-', dir=exe.parent) as work:
        run(exe, Path(work))
    with tempfile.TemporaryDirectory(prefix='implementation-', dir=exe.parent) as work:
        run_options(exe, Path(work))
    print('protocol implementation: UTF-16, builtin types, language options, stale edits, fallback, parse errors, no project, worker replacement passed')


if __name__ == '__main__':
    main()
