#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""A small project doesn't hold the server's whole heap (HeapPolicy, ADR-0024).

Edits and requests allocate more than a semispace of garbage, which the server
collects as it goes, and once the client is quiet the server and its worker
return their free pages. Without the policy the server ends at its heap's size,
about 200 MB. The answers after an idle release must equal those before it.
Linux only: it reads /proc, and other targets don't return pages.
"""

import json
from pathlib import Path
import sys
import tempfile
import time

from worker import Session

EDITS = 2000
TYPING_MB = 40
IDLE_MB = 5
A = 'class Box<T>(value: T) {\n\tdef get() -> T { return value; }\n}\n'
B = 'component Main {\n\tdef run(x: int) -> int {\n\t\tvar b = Box<int>.new(x);\n\t\treturn b.get();\n\t}\n}\n'


def resident_mb(pid):
    for line in Path(f'/proc/{pid}/smaps_rollup').read_text().splitlines():
        if line.startswith('Rss:'):
            return int(line.split()[1]) / 1024
    raise AssertionError(f'no Rss line for {pid}')


def children(pid):
    return [int(p) for p in Path(f'/proc/{pid}/task/{pid}/children').read_text().split()]


def wait_below(pids, limit, seconds):
    """The resident MB of each process once all are below {limit}, or at the end."""
    end = time.monotonic() + seconds
    while True:
        sizes = [resident_mb(p) for p in pids]
        if max(sizes) < limit or time.monotonic() > end:
            return sizes
        time.sleep(0.1)


def run(exe):
    with tempfile.TemporaryDirectory(prefix='virgil-lsp-idle-') as tmp:
        root = Path(tmp).resolve()
        (root / 'A.v3').write_text(A)
        (root / 'B.v3').write_text(B)
        (root / '.virgil-lsp.json').write_text(json.dumps(
            {'version': 1, 'projects': [{'name': 'idle', 'sources': ['*.v3']}]}))
        s = Session(exe)
        try:
            s.result(s.send('initialize', {'processId': None, 'rootUri': root.as_uri(), 'capabilities': {}}))
            s.send('initialized', {}, request=False)
            uri = (root / 'B.v3').as_uri()
            document = {'uri': uri}
            at = {'textDocument': document, 'position': {'line': 3, 'character': 12}}
            s.send('textDocument/didOpen', {'textDocument': {
                'uri': uri, 'languageId': 'virgil', 'version': 1, 'text': B}}, request=False)

            def answers():
                return [s.result(s.send(m, at)) for m in ('textDocument/hover', 'textDocument/definition')]

            before = answers()
            assert all(before), before
            server = s.proc.pid
            worker, = children(server)
            most = 0
            for version in range(2, EDITS + 2):
                text = B + '// ' + 'x' * (version % 50) + '\n' * 400
                s.send('textDocument/didChange', {'textDocument': {'uri': uri, 'version': version},
                                                  'contentChanges': [{'text': text}]}, request=False)
                s.result(s.send('textDocument/documentSymbol', {'textDocument': document}))
                if version % 50 == 0:
                    s.result(s.send('textDocument/hover', at))
                    most = max(most, resident_mb(server))
            assert most < TYPING_MB, f'the server held {most:.1f} MB while typing'
            for turn in range(2):
                assert answers() == before, f'answers changed (idle release {turn})'
                sizes = wait_below([server, worker], IDLE_MB, 15)
                assert max(sizes) < IDLE_MB, f'idle server and worker hold {sizes} MB'
            assert children(server) == [worker], 'the worker was replaced'
            assert answers() == before, 'answers changed after an idle release'
            s.shutdown()
            print(f'idle memory: at most {most:.1f} MB while typing, '
                  f'{sizes[0]:.1f} MB and the worker {sizes[1]:.1f} MB when idle: passed')
        finally:
            s.close()


if __name__ == '__main__':
    if sys.platform != 'linux':
        print('idle memory: skipped, Linux only')
        sys.exit(0)
    run(Path(sys.argv[1]).resolve())
