#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Semicolon quick fixes over stdio, without a project or semantic worker."""
import copy
from pathlib import Path
import sys

from worker import Session, error

CAPS = {'workspace': {'workspaceEdit': {'documentChanges': True}},
        'textDocument': {'codeAction': {'codeActionLiteralSupport': {
            'codeActionKind': {'valueSet': ['quickfix']}}}}}
URI = 'untitled:semicolon.v3'
TEXT = 'component C {\n\tdef f() {\n\t\treturn 1 // trailing\n\t}\n}\n'
POINT = {'line': 2, 'character': 10}
ERROR = {'line': 3, 'character': 1}
DIAGNOSTIC = {'range': {'start': ERROR, 'end': ERROR}, 'severity': 1,
              'source': 'aeneas', 'code': 'ParseError', 'message': '";" expected'}


# The parser reads `return if (false)` as a conditional expression. A ";" after
# `if (false)` parses but ends the wrong statement; the one after `return`
# starts on another line, so no action is offered.
SWALLOWED = 'component C {\n    def f() {\n        if (true) return\n        if (false) {}\n    }\n}\n'
SWALLOWED_URI = 'untitled:swallowed.v3'
SWALLOWED_ERROR = {'line': 3, 'character': 19}
NESTED = 'component C {\n    def f() {\n        if (true) return\n        if (p(fun() {})) {}\n    }\n}\n'
NESTED_URI = 'untitled:nested.v3'
NESTED_ERROR = {'line': 3, 'character': 25}
# A lambda body that spans lines: the parser reads `return g = fun() {...} + 1`.
# A ";" after `+ 1` parses, but the statement starts at `return`, on an earlier
# line, so no action is offered.
LAMBDA = ('component C {\n    var g: int;\n    def f() {\n        if (true) return\n'
          '        g = fun() {\n            a();\n        } + 1\n        h();\n    }\n}\n')
LAMBDA_URI = 'untitled:lambda.v3'
LAMBDA_ERROR = {'line': 7, 'character': 8}


def params(diagnostics=None):
    result = {'textDocument': {'uri': URI}, 'range': {'start': ERROR, 'end': ERROR}}
    if diagnostics is not None:
        result['context'] = {'diagnostics': diagnostics}
    return result


def expected(diagnostic=DIAGNOSTIC, version=1):
    return [{'title': 'Insert missing ";"', 'kind': 'quickfix',
             'diagnostics': [diagnostic], 'isPreferred': True,
             'edit': {'documentChanges': [{'textDocument': {'uri': URI, 'version': version},
                                          'edits': [{'range': {'start': POINT, 'end': POINT}, 'newText': ';'}]}]}}]


def diagnostics_of(session, uri):
    return [m['params'] for direction, m in session.transcript
            if direction == 'recv' and m.get('method') == 'textDocument/publishDiagnostics'
            and m['params']['uri'] == uri][-1]['diagnostics']


def run(exe):
    for literal, versioned in ((True, True), (False, True), (True, False)):
        s = Session(exe)
        try:
            caps = copy.deepcopy(CAPS)
            if not literal:
                del caps['textDocument']['codeAction']
            caps['workspace']['workspaceEdit']['documentChanges'] = versioned
            result = s.result(s.send('initialize', {'capabilities': caps}))['capabilities']
            if literal:
                assert result['codeActionProvider'] == {'codeActionKinds': ['quickfix']}, result
            else:
                assert 'codeActionProvider' not in result, result
            s.send('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'languageId': 'virgil', 'text': TEXT}}, request=False)
            action = lambda p: s.result(s.send('textDocument/codeAction', p))
            assert action(params()) == (expected() if literal and versioned else [])
            if literal and versioned:
                publication = [m['params'] for direction, m in s.transcript
                               if direction == 'recv' and m.get('method') == 'textDocument/publishDiagnostics'][-1]
                assert publication['diagnostics'] == [DIAGNOSTIC], publication
                client = dict(DIAGNOSTIC, data={'fromClient': True})
                assert action(params([client])) == expected(client)
                # A diagnostic without a source is valid, but cannot identify our error.
                unsourced = {'range': client['range'], 'message': client['message']}
                assert action(params([unsourced])) == []
                assert action(params([unsourced, client])) == expected(client)
                no_message = {'range': client['range'], 'source': client['source']}
                for diagnostics in ([no_message, client], [client, no_message]):
                    error(s, s.send('textDocument/codeAction', params(diagnostics)), -32602)
                stale = copy.deepcopy(client)
                stale['range']['start']['line'] += 1
                assert action(params([stale])) == []
                assert action(params([])) == []
                # A version-only update uses the current document version.
                s.send('textDocument/didChange', {'textDocument': {'uri': URI, 'version': 2},
                       'contentChanges': []}, request=False)
                assert action(params([client])) == expected(client, 2)
                s.send('textDocument/didChange', {'textDocument': {'uri': URI, 'version': 3},
                       'contentChanges': [{'text': TEXT.replace('1 //', '1; //')}]}, request=False)
                assert action(params([client])) == []
                assert action(params()) == []
                s.send('textDocument/didOpen', {'textDocument': {
                    'uri': SWALLOWED_URI, 'version': 1, 'languageId': 'virgil', 'text': SWALLOWED}}, request=False)
                swallowed = dict(params(), textDocument={'uri': SWALLOWED_URI},
                                 range={'start': SWALLOWED_ERROR, 'end': SWALLOWED_ERROR})
                assert action(swallowed) == []
                published = [m['params'] for direction, m in s.transcript
                             if direction == 'recv' and m.get('method') == 'textDocument/publishDiagnostics'
                             and m['params']['uri'] == SWALLOWED_URI][-1]['diagnostics']
                assert [(d['message'], d['range']['start']) for d in published] == [
                    ('";" expected', SWALLOWED_ERROR)], published
                assert action(dict(swallowed, context={'diagnostics': published})) == []
                s.send('textDocument/didOpen', {'textDocument': {
                    'uri': NESTED_URI, 'version': 1, 'languageId': 'virgil',
                    'text': NESTED.replace('if (p(fun() {})) {}', 'if (p(fun() {})); {}')}}, request=False)
                nested = dict(params(), textDocument={'uri': NESTED_URI},
                              range={'start': NESTED_ERROR, 'end': NESTED_ERROR})
                assert action(nested) == []
                published = [m['params'] for direction, m in s.transcript
                             if direction == 'recv' and m.get('method') == 'textDocument/publishDiagnostics'
                             and m['params']['uri'] == NESTED_URI][-1]['diagnostics']
                assert published == [], published
                s.send('textDocument/didChange', {'textDocument': {'uri': NESTED_URI, 'version': 2},
                       'contentChanges': [{'text': NESTED}]}, request=False)
                assert action(nested) == []
                published = [m['params'] for direction, m in s.transcript
                             if direction == 'recv' and m.get('method') == 'textDocument/publishDiagnostics'
                             and m['params']['uri'] == NESTED_URI][-1]['diagnostics']
                assert [(d['message'], d['range']['start']) for d in published] == [
                    ('";" expected', NESTED_ERROR)], published
                assert action(dict(nested, context={'diagnostics': published})) == []
                s.send('textDocument/didOpen', {'textDocument': {
                    'uri': LAMBDA_URI, 'version': 1, 'languageId': 'virgil',
                    'text': LAMBDA.replace('} + 1', '} + 1;')}}, request=False)
                lambda_params = dict(params(), textDocument={'uri': LAMBDA_URI},
                                     range={'start': LAMBDA_ERROR, 'end': LAMBDA_ERROR})
                assert action(lambda_params) == []
                assert diagnostics_of(s, LAMBDA_URI) == [], diagnostics_of(s, LAMBDA_URI)
                s.send('textDocument/didChange', {'textDocument': {'uri': LAMBDA_URI, 'version': 2},
                       'contentChanges': [{'text': LAMBDA}]}, request=False)
                assert action(lambda_params) == []
                diagnostics = diagnostics_of(s, LAMBDA_URI)
                assert [(d['message'], d['range']['start']) for d in diagnostics] == [
                    ('";" expected', LAMBDA_ERROR)], diagnostics
                assert action(dict(lambda_params, context={'diagnostics': diagnostics})) == []
            for bad in ({}, [], dict(params(), range={'start': ERROR}),
                        params([dict(DIAGNOSTIC, source=None)]), params([dict(DIAGNOSTIC, message=None)]),
                        dict(params(), context={'only': [1]}), dict(params(), context={'diagnostics': 1})):
                error(s, s.send('textDocument/codeAction', bad), -32602)
            s.shutdown()
            print(f'code actions: literal={literal}, documentChanges={versioned}: passed')
        finally:
            s.close()


if __name__ == '__main__':
    run(Path(sys.argv[1]).resolve())
