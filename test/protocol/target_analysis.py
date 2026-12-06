#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""A version 2 project analyzed for x86-64-linux over stdio (ADR-0018).

test/fixtures/projects/native-target is copied to a temporary directory, with
vendor/virgil as the Virgil root. Its "native" project names the target and
"portable" doesn't; both select shared/Words.v3, and portable/Main.v3 calls
the synthetic System itself, so a target leaking into "portable" shows there.
The clean target files get no diagnostics, and neither do the clean pinned
runtime's files. Hover, definition into
rt/native and rt/x86-64-linux, and references answer in the target project,
and the shared file answers from its active project, "native". An unsaved
type error is published and cleared. Rename refuses a runtime declaration and
renames one of the project's own. Signature help and completion in text that
doesn't parse, which run query analyses, see the target's types, and so does
an analysis that substitutes a body that doesn't parse. Completion offers the
target's builtin types, Pointer, AnyRef, CiRuntime, and Linux, with the
runtime's System and not the synthetic one, and the members of a pointer, the
Pointer type, Linux, and CiRuntime. Hover covers Linux.syscall and a pointer's
load. Signature help covers Linux.syscall and calls within and around
Pointer.atField. Implementation on Pointer returns an empty list. A portable
project omits the target's builtins and offers the synthetic System and its
calls. The development request for a document analyzes for the target, and
explicit URIs don't. Setting the target to null in an unsaved project file
brings back UnresolvedType, and restoring it clears it. Without a Virgil root,
a target project with virgilDependencies gets MissingVirgilRoot at its target value.
"""
import json
from pathlib import Path
import shutil
import sys
import tempfile

from worker import Session

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / 'test/fixtures/projects/native-target'
VIRGIL = REPO / 'vendor/virgil'


def position(text, needle, skip=0, start=0):
    offset = text.index(needle, start) + skip
    prefix = text[:offset]
    return {'line': prefix.count('\n'),
            'character': len(prefix.rsplit('\n', 1)[-1].encode('utf-16-le')) // 2}


def location(path, text, name, start=0):
    begin = position(text, name, start=start)
    return {'uri': path.as_uri(), 'range': {'start': begin, 'end': {
        'line': begin['line'], 'character': begin['character'] + len(name)}}}


class Client:
    def __init__(self, s):
        self.s = s
        self.versions = {}

    def open(self, path, text, language='virgil'):
        self.versions[path] = 1
        self.s.send('textDocument/didOpen', {'textDocument': {
            'uri': path.as_uri(), 'languageId': language, 'version': 1, 'text': text}}, request=False)

    def change(self, path, text):
        self.versions[path] += 1
        self.s.send('textDocument/didChange', {'textDocument': {'uri': path.as_uri(), 'version': self.versions[path]},
                                              'contentChanges': [{'text': text}]}, request=False)

    def at(self, method, path, text, needle, skip=0, start=0, **extra):
        params = {'textDocument': {'uri': path.as_uri()}, 'position': position(text, needle, skip, start)}
        params.update(extra)
        return self.s.reply(self.s.send(method, params))

    def result(self, method, path, text, needle, skip=0, start=0, **extra):
        reply = self.at(method, path, text, needle, skip, start, **extra)
        assert 'result' in reply, reply
        return reply['result']

    def published(self):
        """The last list published for each URI so far."""
        lists = {}
        for direction, m in self.s.transcript:
            if direction == 'recv' and m.get('method') == 'textDocument/publishDiagnostics':
                lists[m['params']['uri']] = m['params']['diagnostics']
        return lists


CLASS, MODULE = 7, 9


def members(c, path, text, needle, skip):
    """The labels that member completion offers at {needle} + {skip}, in order."""
    return [i['label'] for i in c.result('textDocument/completion', path, text, needle, skip)['items']]


def codes(diagnostics):
    return sorted({d['code'] for d in diagnostics})


def run(exe, root):
    native, words, portable = root / 'native/Native.v3', root / 'shared/Words.v3', root / 'portable/Main.v3'
    config = root / '.virgil-lsp.json'
    native_text, words_text, config_text = native.read_text(), words.read_text(), config.read_text()
    ri_runtime = VIRGIL / 'rt/native/RiRuntime.v3'
    linux_const = VIRGIL / 'rt/x86-64-linux/LinuxConst.v3'
    system = VIRGIL / 'rt/x86-64-linux/System.v3'
    # Idle completion off: the closed runtime files leave the snapshots
    # partial, and the development requests below are refused while an idle
    # completion runs.
    s = Session(exe, '--idle-completion-ms=0')
    c = Client(s)
    try:
        s.result(s.send('initialize', {
            'rootUri': root.as_uri(), 'initializationOptions': {'virgilRoot': str(VIRGIL)},
            'capabilities': {'workspace': {'workspaceEdit': {'documentChanges': True}}}}))
        s.send('initialized', {}, request=False)
        c.open(native, native_text)
        c.open(words, words_text)
        # Hover waits for the first analysis. nextFrame's types come from
        # the target's Pointer.
        hover = c.result('textDocument/hover', native, native_text, 'nextFrame')
        assert hover['contents']['value'] == \
            '```virgil\ndef nextFrame(ip: Pointer, sp: Pointer) -> (Pointer, Pointer)\n```', hover
        lists = c.published()
        assert lists.get(native.as_uri(), []) == [], lists
        assert lists.get(words.as_uri(), []) == [], lists
        # The pinned runtime is clean, so nothing is published for its files.
        # A runtime file's own errors would be published by its owner, the
        # active project that contains it, as for any dependency.
        rt = [uri for uri in lists if uri.startswith(VIRGIL.as_uri() + '/')]
        assert rt == [], rt
        # Definition goes into the runtime sources.
        ri_text, const_text = ri_runtime.read_text(), linux_const.read_text()
        assert c.result('textDocument/definition', native, native_text, 'extends RiUserCode', 8) == \
            location(ri_runtime, ri_text, 'RiUserCode', ri_text.index('class RiUserCode')), 'RiUserCode'
        assert c.result('textDocument/definition', native, native_text, 'SYS_write') == \
            location(linux_const, const_text, 'SYS_write', const_text.index('def SYS_write')), 'SYS_write'
        # References of RiUserCode include the runtime's own uses.
        refs = c.result('textDocument/references', native, native_text, 'extends RiUserCode', 8,
                        context={'includeDeclaration': True})
        files = {r['uri'] for r in refs}
        assert {native.as_uri(), ri_runtime.as_uri()} <= files, files
        assert all(uri == native.as_uri() or uri.startswith((VIRGIL / 'rt').as_uri() + '/') for uri in files), files
        assert location(native, native_text, 'RiUserCode', native_text.index('extends')) in refs, refs
        # The shared file answers from its active project, the target one:
        # its System is the runtime's source component.
        system_text = system.read_text()
        assert c.result('textDocument/definition', words, words_text, 'System.puts') == \
            location(system, system_text, 'System', system_text.index('component System')), 'System'
        refs = c.result('textDocument/references', words, words_text, 'greeting',
                        context={'includeDeclaration': True})
        assert {r['uri'] for r in refs} == {words.as_uri(), native.as_uri()}, refs
        # Rename refuses a runtime declaration, as for any dependency...
        reply = c.at('textDocument/rename', native, native_text, 'extends RiUserCode', 8, newName='Code')
        assert reply.get('error', {}).get('code') == -32803, reply
        assert 'declared in a dependency' in reply['error']['message'], reply
        # ...and renames the project's own.
        edit = c.result('textDocument/rename', native, native_text, 'StubCode', newName='Stub')
        changes = edit['documentChanges']
        assert [d['textDocument']['uri'] for d in changes] == [native.as_uri()], changes
        assert len(changes[0]['edits']) == 2 and {e['newText'] for e in changes[0]['edits']} == {'Stub'}, changes
        # Signature help and completion in text that doesn't parse run their
        # own query analyses, for the target too: without it, Pointer would
        # be '?'.
        call = 'var code = StubCode.new(CiRuntime.CODE_START, '
        partial = native_text.replace('var code = StubCode.new(CiRuntime.CODE_START, CiRuntime.CODE_END);', call)
        assert partial != native_text
        c.change(native, partial)
        help = c.result('textDocument/signatureHelp', native, partial, call, len(call))
        assert [g['label'] for g in help['signatures']] == ['new(start: Pointer, end: Pointer)'], help
        assert help['activeParameter'] == 1, help
        member = 'Words.say(if(code.'
        partial = native_text.replace('Words.say(if(code.start', member)
        c.change(native, partial)
        items = c.result('textDocument/completion', native, partial, member, len(member))
        details = {i['label']: i.get('detail') for i in items['items']}
        assert details.get('nextFrame') == 'def nextFrame(ip: Pointer, sp: Pointer) -> (Pointer, Pointer)', details
        assert details.get('start') == 'var start: Pointer', details
        c.change(native, native_text)
        # Completion offers the target's builtin types among the names, and
        # its runtime's System, not the synthetic one; the members of a
        # pointer value, the Pointer type, Linux, and CiRuntime.
        names = c.result('textDocument/completion', native, native_text, 'Pointer.atContents')['items']
        system_item, = (i for i in names if i['label'] == 'System')
        assert system_item.get('detail') == 'component System', system_item
        kinds = {i['label']: i.get('kind') for i in names}
        expected_kinds = {'AnyRef': CLASS, 'CiRuntime': MODULE, 'Linux': MODULE, 'Pointer': CLASS, 'System': MODULE}
        assert {name: kinds.get(name) for name in expected_kinds} == expected_kinds, kinds
        assert members(c, native, native_text, 'sp.load', 3) == ['cmpswp', 'load', 'store']
        on_type = members(c, native, native_text, 'Pointer.SIZE', 8)
        assert {'NULL', 'SIZE', 'atContents', 'atField', 'load'} <= set(on_type), on_type
        assert members(c, native, native_text, 'Linux.syscall', 6) == ['syscall']
        runtime = members(c, native, native_text, 'CiRuntime.CODE_START', 10)
        assert {'CODE_START', 'CODE_END', 'STACK_SIZE', 'callerIp'} <= set(runtime), runtime
        # Hover shows the instantiated type of syscall and load. Signature
        # help checks the Linux.syscall call.
        hover = c.result('textDocument/hover', native, native_text, 'syscall')
        assert hover['contents']['value'] == '```virgil\n(int, (int, Pointer, int)) -> (long, long)\n```', hover
        hover = c.result('textDocument/hover', native, native_text, 'load<')
        assert hover['contents']['value'] == '```virgil\nvoid -> Pointer\n```', hover
        help = c.result('textDocument/signatureHelp', native, native_text, 'Linux.syscall(', len('Linux.syscall('))
        assert [g['label'] for g in help['signatures']] == ['(int, (int, Pointer, int)) -> (long, long)'], help
        # Implementation on Pointer where a type goes is an empty list, as
        # for any builtin type.
        assert c.result('textDocument/implementation', native, native_text, 'ip: Pointer', 4) == []
        # Method-body fallback still analyzes for the target. Only the syntax
        # error is published, and nextFrame keeps its Pointer types.
        inserted = 'var bad = ;\n\t\t'
        partial = native_text.replace('var p = ', inserted + 'var p = ', 1)
        assert partial != native_text
        c.change(native, partial)
        hover = c.result('textDocument/hover', native, partial, 'nextFrame')
        assert 'Pointer, sp: Pointer' in hover['contents']['value'], hover
        assert codes(c.published()[native.as_uri()]) == ['ParseError'], c.published()[native.as_uri()]
        snapshot = s.result(s.send('virgil-lsp/snapshot'))
        version, = (v for v in snapshot['documentVersions'] if v['uri'] == native.as_uri())
        assert version['current'] and version['version'] == c.versions[native], version
        substitution = version.get('substitution')
        assert substitution is not None and substitution['currentEnd'] - substitution['effectiveEnd'] == \
            len(inserted.encode('utf-8')), version
        c.change(native, native_text)
        # An unsaved type error is published, and fixing it clears it.
        broken = native_text.replace('return if(r.0 >= 0, 0, 1);', 'return Pointer.SIZE + "";')
        assert broken != native_text
        c.change(native, broken)
        c.result('textDocument/hover', native, broken, 'nextFrame')
        assert codes(c.published()[native.as_uri()]) == ['TypeError'], c.published()[native.as_uri()]
        c.change(native, native_text)
        c.result('textDocument/hover', native, native_text, 'nextFrame')
        assert c.published()[native.as_uri()] == [], c.published()
        # The development request for a document analyzes its project for
        # the target; the same files as explicit URIs form no project and
        # have no target, so the runtime's System redefines the synthetic one.
        result = s.result(s.send('virgil-lsp/analyze', {'uri': native.as_uri()}))
        assert result['diagnostics'] == [] and len(result['documentVersions']) == 14, result
        uris = [v['uri'] for v in result['documentVersions']]
        result = s.result(s.analyze(uris))
        kinds = {d['kind'] for d in result['diagnostics']}
        assert 'TypeRedefined' in kinds, result['diagnostics']
        # Without the target, RiUserCode and Pointer can't be found.
        untargeted = config_text.replace('"target": "x86-64-linux"', '"target": null')
        assert untargeted != config_text
        c.open(config, untargeted, 'json')
        hover = c.result('textDocument/hover', native, native_text, 'nextFrame')
        assert hover['contents']['value'] == '```virgil\ndef nextFrame(ip: ?, sp: ?) -> (?, ?)\n```', hover
        assert 'UnresolvedType' in codes(c.published()[native.as_uri()]), c.published()[native.as_uri()]
        assert c.published().get(config.as_uri(), []) == [], c.published()
        # The runtime files are no longer in the project.
        assert c.result('textDocument/definition', native, native_text, 'extends RiUserCode', 8) is None
        c.change(config, config_text)
        hover = c.result('textDocument/hover', native, native_text, 'nextFrame')
        assert 'Pointer, sp: Pointer' in hover['contents']['value'], hover
        assert c.published()[native.as_uri()] == [], c.published()
        # The portable program still verifies, with the synthetic System.
        portable_text = portable.read_text()
        c.open(portable, portable_text)
        assert c.result('textDocument/hover', portable, portable_text, 'say')['contents']['value'] == \
            '```virgil\ndef say(s: Array<byte>)\n```'
        assert c.published().get(portable.as_uri(), []) == [], c.published()
        rt = [uri for uri, d in c.published().items() if uri.startswith(VIRGIL.as_uri() + '/') and d]
        assert rt == [], rt
        # A portable project offers none of the target's names, and System
        # is the synthetic one, with its calls; Pointer is no builtin type.
        portable_text2 = portable_text.replace('Words.say(Words.greeting);', 'Words.say(Words.greeting);\n\t\tSystem.puts("");')
        assert portable_text2 != portable_text
        c.change(portable, portable_text2)
        names = c.result('textDocument/completion', portable, portable_text2, 'Words.say')['items']
        labels = [i['label'] for i in names]
        assert not {'AnyRef', 'CiRuntime', 'Linux', 'Pointer'} & set(labels), labels
        system_item, = (i for i in names if i['label'] == 'System')
        assert system_item.get('kind') == MODULE and 'detail' not in system_item, system_item
        calls = members(c, portable, portable_text2, 'System.puts', 7)
        assert {'puts', 'ticksUs', 'fileLoad'} <= set(calls), calls
        field_text = native_text + """
class FieldAddressBox { var f: int; }
def fieldAddressCalls(p: Pointer, box: FieldAddressBox) {
    var addr = Pointer.atField(p.load<FieldAddressBox>().f);
    var value = Pointer.load<int>(Pointer.atField(box.f /* é ) */));
}
class Box {
    var Box: int;
    var Alt: int;
    def addr() -> Pointer { return Pointer.atField(Box); }
    def explicitAddr() -> Pointer { return Pointer.atField(this.Box); }
}
"""
        c.change(native, field_text)
        hover = c.result('textDocument/hover', native, field_text, 'load<FieldAddressBox>')
        assert hover is not None and hover['contents']['value'] == '```virgil\nvoid -> FieldAddressBox\n```', hover
        assert c.published().get(native.as_uri(), []) == [], c.published()
        for call, label in [('p.load<FieldAddressBox>(', 'void -> FieldAddressBox'),
                            ('Pointer.load<int>(', 'Pointer -> int')]:
            help = c.result('textDocument/signatureHelp', native, field_text, call, len(call))
            assert help is not None and [g['label'] for g in help['signatures']] == [label], help
        at_field = 'Pointer.atField('
        assert c.result('textDocument/signatureHelp', native, field_text, at_field, len(at_field)) is None
        class_start = field_text.index('class Box')
        box_decl = location(native, field_text, 'Box', class_start)
        assert c.result('textDocument/definition', native, field_text, 'this.Box') == box_decl
        edit = c.result('textDocument/rename', native, field_text, 'class Box', len('class '), newName='Alt')
        change, = edit['documentChanges']
        assert change['textDocument']['uri'] == native.as_uri(), change
        assert change['edits'] == [{'range': box_decl['range'], 'newText': 'Alt'}], change
        refs = c.result('textDocument/references', native, field_text, 'class Box', len('class '),
                        context={'includeDeclaration': True})
        assert refs == [box_decl], refs
        s.shutdown()
    except BaseException:
        print(json.dumps(s.transcript, indent=2)[-20000:], file=sys.stderr)
        print(s.logs()[-5000:], file=sys.stderr)
        raise
    finally:
        s.close()


class WarnedSession(Session):
    # An invalid project file also gets a warning.
    NOTIFICATIONS = Session.NOTIFICATIONS + ('window/showMessage',)


def without_root(exe, root):
    """Without a Virgil root, a target project that also lists
    virgilDependencies gets one MissingVirgilRoot, at the target value."""
    config = root / '.virgil-lsp.json'
    text = json.dumps({'version': 2, 'projects': [{
        'name': 'native', 'sources': ['native/*.v3'], 'virgilDependencies': ['lib/util/*.v3'],
        'target': 'x86-64-linux'}]})
    s = WarnedSession(exe)
    c = Client(s)
    try:
        # A development build has no bundle, so no root is selected.
        s.result(s.send('initialize', {'rootUri': root.as_uri()}))
        c.open(config, text, 'json')
        s.ping()
        diagnostics = c.published()[config.as_uri()]
        assert [d['code'] for d in diagnostics] == ['MissingVirgilRoot'], diagnostics
        assert diagnostics[0]['range'] == location(config, text, '"x86-64-linux"')['range'], diagnostics
        s.shutdown()
    except BaseException:
        print(json.dumps(s.transcript, indent=2)[-20000:], file=sys.stderr)
        print(s.logs()[-5000:], file=sys.stderr)
        raise
    finally:
        s.close()


def main():
    exe = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix='target-analysis-', dir=exe.parent) as work:
        root = Path(work).resolve() / 'native-target'
        shutil.copytree(FIXTURE, root)
        run(exe, root)
        without_root(exe, root)
    print('protocol target analysis: diagnostics, hover, definition, references, rename, shared file, '
          'builtin names and members, target changes, and a missing root passed')


if __name__ == '__main__':
    main()
