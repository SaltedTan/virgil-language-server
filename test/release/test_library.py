#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Bundle integrity, entry types, and archive reproducibility without compiling."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('release_library', ROOT / 'scripts/release-library.py')
lib = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lib)
# One fixture runtime source for each of the supported targets' patterns, and
# a second one for the last pattern, so that a pattern still selects a file
# when one of its files is missing.
RUNTIME = ('rt/x86-64-linux/Fixture.v3', 'rt/native/Fixture.v3', 'rt/gc/Fixture.v3', 'rt/gc/Second.v3')


GIT_ENV = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}
COMMIT = ['-c', 'user.name=test', '-c', 'user.email=test@example.invalid', 'commit', '-q', '-m', 'fixture']


def git(directory, *args):
    return subprocess.check_output(['git', '--no-replace-objects', '-C', str(directory), *args])


def commit_virgil(virgil):
    for command in (['init', '-q'], ['-c', 'core.autocrlf=false', 'add', '-A'], COMMIT):
        subprocess.run(['git', '-C', str(virgil), *command], check=True, env=GIT_ENV)
    return subprocess.check_output(['git', '-C', str(virgil), 'rev-parse', 'HEAD'], text=True, env=GIT_ENV).strip()


def server_repository(server, object_format, committed, staged):
    """A server repository with the release scripts and the target table,
    whose HEAD and index pin different Virgil revisions."""
    for path in ('scripts/check-release.sh', 'scripts/release-library.py', 'src/analysis/AnalysisTargets.v3'):
        (server / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / path, server / path)
    for command in (['init', '-q', f'--object-format={object_format}'], ['add', '-A'],
                    ['update-index', '--add', '--cacheinfo', f'160000,{committed},vendor/virgil'], COMMIT,
                    ['update-index', '--cacheinfo', f'160000,{staged},vendor/virgil']):
        subprocess.run(['git', '-C', str(server), *command], check=True, env=GIT_ENV)
    return server


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        (self.source / 'lib/util').mkdir(parents=True)
        (self.source / 'rt').mkdir()
        (self.source / 'lib/util/B.v3').write_bytes(b'// upstream attribution\nclass B {}\n')
        (self.source / 'lib/util/A.v3').write_bytes(b'class A {}\n')
        (self.source / 'rt/LICENSE').write_bytes(b'Apache License, Version 2.0\n')
        for path in RUNTIME:
            (self.source / path).parent.mkdir(parents=True, exist_ok=True)
            (self.source / path).write_text(f'// {path}\ncomponent C {{}}\n')
        # Upstream rt/ files that no pattern selects.
        directory = self.source / RUNTIME[0].rsplit('/', 1)[0]
        for name in ('DEPS', 'Native.c', 'nested/Deep.v3', '.Hidden.v3'):
            (directory / name).parent.mkdir(parents=True, exist_ok=True)
            (directory / name).write_text(name)
        (self.source / 'rt/other-target').mkdir()
        (self.source / 'rt/other-target/Other.v3').write_text('component Other {}\n')
        self.revision = commit_virgil(self.source)
        self.stage = self.root / 'virgil-lsp-test'
        self.stage.mkdir()
        self.bundle = self.stage / 'virgil'
        lib.stage(self.source, self.bundle, self.revision)
        for name in ('virgil-lsp', 'virgil-lsp-worker', 'LICENSE', 'README.md', 'THIRD_PARTY_NOTICES.md'):
            (self.stage / name).write_text(name)
        self.manifest = {'virgilRevision': self.revision,
                         'library': lib.metadata(self.bundle, self.revision),
                         'sha256': {name: lib.sha((self.stage / name).read_bytes())
                                    for name in ('virgil-lsp', 'virgil-lsp-worker')}}
        self.archive = self.root / (self.stage.name + '.tar.gz')

    def pack(self):
        (self.stage / 'manifest.json').write_text(json.dumps(self.manifest))
        lib.archive(self.stage, self.archive, 1234)

    def check(self):
        self.pack()
        with mock.patch.dict(os.environ, VIRGIL=str(self.source)), contextlib.redirect_stdout(io.StringIO()):
            lib.check_archive(self.archive, self.revision)

    def test_package_requires_the_compiler_digest(self):
        # Stand in for compilation, but stage the library and write the real manifest.
        fmt = git(self.source, 'rev-parse', '--show-object-format').decode().strip()
        server = server_repository(self.root / 'server', fmt, self.revision, self.revision)
        for path in ('scripts/package-release.sh', 'VERSION', 'LICENSE', 'THIRD_PARTY_NOTICES.md'):
            shutil.copy2(ROOT / path, server / path)
        v3c = server / 'scripts/v3c.sh'
        v3c.write_text('#!/bin/sh\ncase "$1" in\n'
                       '  -print-target) echo x86-64-linux ;;\n'
                       '  -print-compiler) echo launcher ;;\n'
                       '  -print-compiler-input) echo compiler ;;\nesac\n')
        v3c.chmod(0o755)
        (server / 'launcher').write_bytes(b'launcher')
        (server / 'Makefile').write_text('all:\n\tmkdir -p "$(BUILD)"\n'
                                         '\ttouch "$(BUILD)/virgil-lsp" "$(BUILD)/virgil-lsp-worker"\n')
        compiler = server / 'compiler'
        compiler.write_bytes(b'compiler')
        env = dict(GIT_ENV, VIRGIL=str(self.source), WORKER_HEAP='384m')
        package = server / 'scripts/package-release.sh'
        good = self.root / 'good'
        subprocess.run([package, good], check=True, env=env, capture_output=True)
        manifest, = good.glob('*.manifest.json')
        self.assertEqual({'path': str(compiler), 'sha256': lib.sha(b'compiler')},
                         json.loads(manifest.read_text())['compiler'])

        compiler.unlink()
        bad = self.root / 'bad'
        result = subprocess.run([package, bad], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('compiler', result.stderr)
        self.assertEqual([], list(bad.iterdir()))

    def test_unchanged_sources_and_license(self):
        self.check()
        for path in self.source.joinpath('lib').rglob('*'):
            if path.is_file():
                copied = self.bundle / 'lib' / path.relative_to(self.source / 'lib')
                self.assertEqual(path.read_bytes(), copied.read_bytes())
                self.assertEqual(copied.stat().st_mode & 0o777, 0o644)
        self.assertEqual((self.source / 'rt/LICENSE').read_bytes(), (self.bundle / 'LICENSE').read_bytes())

    def test_runtime_sources(self):
        # Exactly the selected regular files, unchanged, at their rt/ paths.
        self.check()
        staged = sorted(p.relative_to(self.bundle).as_posix() for p in (self.bundle / 'rt').rglob('*')
                        if p.is_file())
        self.assertEqual(sorted(RUNTIME), staged)
        for path in RUNTIME:
            self.assertEqual((self.source / path).read_bytes(), (self.bundle / path).read_bytes())
            self.assertEqual((self.bundle / path).stat().st_mode & 0o777, 0o644)
            self.assertEqual(lib.sha((self.source / path).read_bytes()),
                             self.manifest['library']['files'][path])

    def stage_pinned(self, server, virgil):
        """Stage the Virgil revision of server's vendor/virgil gitlink in the
        index, which a pin update tests before committing it, and check its
        runtime against that revision's bin/v3c-x86-64-linux. Returns the
        revision and the staged bundle."""
        pin = git(server, 'rev-parse', ':vendor/virgil').decode().strip()
        wrapper = git(virgil, 'show', f'{pin}:bin/v3c-x86-64-linux').decode()
        selected, = re.findall(r'^RT_FILES=\$\(echo ([^\n]+)\)$', wrapper, re.MULTILINE)
        terms = selected.split()
        self.assertTrue(all(term.startswith('$RT/') for term in terms), selected)
        patterns = [PurePosixPath('rt/' + term.removeprefix('$RT/')) for term in terms]
        tree = git(virgil, 'ls-tree', '-r', '-z', '--name-only', pin, '--', 'rt').decode().split('\0')
        paths = {path for path in map(PurePosixPath, filter(None, tree)) if not path.name.startswith('.')
                 and any(path.parent == pattern.parent and path.match(pattern.name) for pattern in patterns)}
        expected = {path.as_posix(): git(virgil, 'show', f'{pin}:{path}') for path in paths}
        source = self.root / 'pinned Virgil checkout'
        source.mkdir()
        object_format = git(virgil, 'rev-parse', '--show-object-format').decode().strip()
        git(source, 'init', '--quiet', f'--object-format={object_format}')
        objects = virgil / git(virgil, 'rev-parse', '--git-path', 'objects').decode().strip()
        (source / '.git/objects/info/alternates').write_text(f'{objects}\n')
        tree = git(virgil, 'archive', '--format=tar', pin, '--', 'lib', 'rt/LICENSE')
        subprocess.run(['tar', '-x', '-f', '-', '-C', str(source)], input=tree, check=True)
        checkout = {path.relative_to(source).as_posix() for path in source.rglob('*')
                    if path.is_file() and '.git' not in path.relative_to(source).parts}
        self.assertEqual(set(), {p for p in checkout if not p.startswith('lib/') and p != 'rt/LICENSE'})
        bundle = self.root / 'pinned'
        lib.stage(source, bundle, pin)
        files = lib.metadata(bundle, pin)['files']
        self.assertEqual({path: hashlib.sha256(data).hexdigest() for path, data in expected.items()},
                         {path: digest for path, digest in files.items() if path.startswith('rt/')})
        self.assertEqual(['LICENSE', 'REVISION'],
                         sorted(p for p in files if not p.startswith(('lib/', 'rt/'))))
        return pin, bundle

    def test_pinned_runtime_sources(self):
        virgil = ROOT / (os.environ.get('VIRGIL') or 'vendor/virgil')
        pin, bundle = self.stage_pinned(ROOT, virgil)
        self.bundle.rename(self.root / 'fixture')
        bundle.rename(self.bundle)
        self.manifest.update(virgilRevision=pin, library=lib.metadata(self.bundle, pin))
        self.pack()
        # The archive check reads the gitlink in HEAD, so a server repository
        # that commits the staged gitlink runs it.
        object_format = git(virgil, 'rev-parse', '--show-object-format').decode().strip()
        staged = pin[:-1] + ('1' if pin.endswith('0') else '0')
        server = server_repository(self.root / 'server', object_format, pin, staged)
        command = [str(server / 'scripts/check-release.sh'), '--archive', str(self.archive)]
        env = {**os.environ, 'VIRGIL': os.path.relpath(virgil.resolve(), server.resolve())}
        subprocess.run(command, check=True, cwd=self.root, env=env, capture_output=True, text=True)
        # The internal check command looks the pin up itself.
        check = [sys.executable, str(server / 'scripts/release-library.py'), 'check', str(self.archive)]
        subprocess.run(check, check=True, cwd=self.root, env=env, capture_output=True, text=True)
        result = subprocess.run([*check, pin], cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('unrecognized arguments', result.stderr)
        (self.bundle / 'rt/native/RiRuntime.v3').write_bytes(b'changed')
        self.manifest['library'] = lib.metadata(self.bundle, pin)
        self.pack()
        result = subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('pinned Virgil runtime: changed rt/native/RiRuntime.v3', result.stderr)

    def test_pinned_runtime_sources_at_staged_gitlink(self):
        # During a pin update, the new gitlink is staged but not committed.
        # Here only the staged revision has rt/gc, which the target table
        # selects, so staging the committed one would fail. The staged
        # revision's other blobs are missing, as in a blobless partial clone.
        virgil = self.root / 'git-virgil'
        _, committed = self.git_virgil({
            'bin/v3c-x86-64-linux': '#!/bin/sh\nRT_FILES=$(echo $RT/x86-64-linux/*.v3 $RT/native/*.v3)\n',
            'lib/util/A.v3': 'class A {}\n', 'rt/LICENSE': 'license\n',
            'rt/x86-64-linux/Linux.v3': 'component Linux {}\n', 'rt/native/Native.v3': 'component Native {}\n'})
        (virgil / 'bin/v3c-x86-64-linux').write_text(
            '#!/bin/sh\nRT_FILES=$(echo $RT/x86-64-linux/*.v3 $RT/native/*.v3 $RT/gc/*.v3)\n')
        (virgil / 'rt/gc').mkdir()
        (virgil / 'rt/gc/Gc.v3').write_text('component Gc {}\n')
        (virgil / 'aeneas').mkdir()
        (virgil / 'aeneas/Unrelated.v3').write_text('component Unrelated {}\n')
        staged = commit_virgil(virgil)
        oid = git(virgil, 'rev-parse', f'{staged}:aeneas/Unrelated.v3').decode().strip()
        (virgil / '.git/objects' / oid[:2] / oid[2:]).unlink()
        object_format = git(virgil, 'rev-parse', '--show-object-format').decode().strip()
        server = server_repository(self.root / 'server', object_format, committed, staged)
        pin, bundle = self.stage_pinned(server, virgil)
        self.assertEqual(staged, pin)
        self.assertEqual(b'component Gc {}\n', (bundle / 'rt/gc/Gc.v3').read_bytes())

    def test_runtime_ignores_git_replacement_blob(self):
        path = RUNTIME[0]
        original = (self.source / path).read_bytes()
        replacement = b'replacement runtime source\n'
        git = ['git', '-C', str(self.source)]
        original_oid = subprocess.check_output([*git, 'rev-parse', f'{self.revision}:{path}']).strip()
        replacement_oid = subprocess.check_output([*git, 'hash-object', '-w', '--stdin'], input=replacement).strip()
        subprocess.run([*git, 'replace', original_oid.decode(), replacement_oid.decode()], check=True)

        bundle = self.root / 'second'
        lib.stage(self.source, bundle, self.revision)
        self.assertEqual((bundle / path).read_bytes(), original)
        self.check()
        self.runtime_rejected(lambda: (self.bundle / path).write_bytes(replacement))

    def test_stage_uses_commit_bytes_with_crlf_checkout(self):
        path = RUNTIME[0]
        original = (self.source / path).read_bytes()
        command = ['git', '-C', str(self.source), '-c', 'core.autocrlf=true']
        (self.source / path).unlink()
        subprocess.run([*command, 'checkout-index', '--', path], check=True)
        self.assertEqual((self.source / path).read_bytes(), original.replace(b'\n', b'\r\n'))
        bundle = self.root / 'second'
        lib.stage(self.source, bundle, self.revision)
        self.assertEqual((bundle / path).read_bytes(), original)

    def git_virgil(self, files, links=()):
        """A Virgil repository with one commit of files and symlinks; its SHA."""
        virgil = self.root / 'git-virgil'
        for name, data in files.items():
            (virgil / name).parent.mkdir(parents=True, exist_ok=True)
            (virgil / name).write_text(data)
        for name, target in links:
            (virgil / name).parent.mkdir(parents=True, exist_ok=True)
            (virgil / name).symlink_to(target)
        return virgil, commit_virgil(virgil)

    def test_pinned_runtime_from_objects(self):
        # Only the selected regular files of the commit, without hidden files,
        # whatever the working tree holds now.
        files = {'rt/a/A.v3': 'a', 'rt/a/B.v3': 'b', 'rt/a/DEPS': 'deps', 'rt/a/.Hidden.v3': 'hidden',
                 'rt/a/nested/C.v3': 'c', 'rt/b/D.v3': 'd', 'rt/other/E.v3': 'e'}
        virgil, revision = self.git_virgil(files)
        (virgil / 'rt/a/A.v3').write_text('changed in the working tree')
        (virgil / 'rt/b/D.v3').unlink()
        self.assertEqual({'rt/a/A.v3': b'a', 'rt/a/B.v3': b'b', 'rt/b/D.v3': b'd'},
                         lib.runtime_blobs(virgil, revision, ['rt/a/*.v3', 'rt/b/*.v3']))
        with self.assertRaisesRegex(ValueError, 'selects no files'):
            lib.runtime_blobs(virgil, revision, ['rt/a/*.v3', 'rt/c/*.v3'])

    def test_pinned_runtime_symlink(self):
        virgil, revision = self.git_virgil({'rt/a/A.v3': 'a'}, [('rt/a/Link.v3', 'A.v3')])
        with self.assertRaisesRegex(ValueError, 'not a regular file: rt/a/Link.v3'):
            lib.runtime_blobs(virgil, revision, ['rt/a/*.v3'])

    def test_stage_reports_missing_runtime_blob(self):
        path = RUNTIME[0]
        oid = subprocess.check_output(
            ['git', '-C', str(self.source), 'rev-parse', f'{self.revision}:{path}'], text=True).strip()
        (self.source / '.git/objects' / oid[:2] / oid[2:]).unlink()
        bundle = self.root / 'second'
        result = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/release-library.py'), 'stage', str(self.source),
             str(bundle), self.revision], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), f'error: missing pinned runtime blob for {path} in Virgil {self.revision}')
        self.assertFalse(bundle.exists())

    def test_pinned_runtime_unavailable(self):
        # A missing commit, a directory that isn't a repository, and an
        # uninitialized submodule directory inside the server's repository
        # are errors, never an empty runtime.
        virgil, _ = self.git_virgil({'rt/a/A.v3': 'a'})
        for directory, revision in ((virgil, '0' * 40), (self.root / 'source', '0' * 40),
                                    (ROOT / 'test/release', lib.pinned_revision())):
            with self.subTest(directory=directory):
                with self.assertRaisesRegex(ValueError, 'initialize the vendor/virgil submodule'):
                    lib.runtime_blobs(directory, revision, ['rt/a/*.v3'])

    def test_runtime_patterns(self):
        # Only the targets in AnalysisTargets.all count, each pattern once.
        table = self.root / 'AnalysisTargets.v3'
        table.write_text('component AnalysisTargets {\n'
                         '\tdef A = AnalysisTarget.new("a", "a",\n\t\t["rt/a/*.v3", "rt/native/*.v3"], "2m",\n'
                         '\t\t["Component", "Type"], ["Component"]);\n'
                         '\tdef B = AnalysisTarget.new("b", "b", ["rt/b/*.v3", "rt/native/*.v3"], "1m", [], []);\n'
                         '\tdef C = AnalysisTarget.new("c", "c", ["rt/c/*.v3"], "1m", [], []);\n'
                         '\tdef all: Array<AnalysisTarget> = [A, B];\n}\n')
        self.assertEqual(['rt/a/*.v3', 'rt/native/*.v3', 'rt/b/*.v3'], lib.runtime_patterns(table))
        for bad in ('lib/util/*.v3', 'rt/*/*.v3', 'rt/../lib/*.v3', 'rt/X.v3',
                    'rt/a/*', 'rt/a/*.c', 'rt/a/X.v3', 'rt/a/nested/*.v3'):
            with self.subTest(pattern=bad):
                table.write_text(f'def A = AnalysisTarget.new("a", "a", ["{bad}"], "2m", [], []);\n'
                                 'def all: Array<AnalysisTarget> = [A];\n')
                with self.assertRaisesRegex(ValueError, 'unsupported runtime pattern'):
                    lib.runtime_patterns(table)
        table.write_text('def all: Array<AnalysisTarget> = [A];\n')
        with self.assertRaisesRegex(ValueError, 'A has no AnalysisTarget.new entry'):
            lib.runtime_patterns(table)

    def test_runtime_pattern_comments(self):
        # Comments can't add a pattern or a target, nor replace the real
        # list of supported targets; strings may hold "/*" and "//".
        table = self.root / 'AnalysisTargets.v3'
        table.write_text('// def all: Array<AnalysisTarget> = [B];\n'
                         '/* def all: Array<AnalysisTarget> = [B]; */\n'
                         'def A = AnalysisTarget.new("a//b", "a", ["rt/a/*.v3" /*, "rt/x86-64-darwin/*.v3" */,\n'
                         '\t"rt/native/*.v3" // , "rt/gc/*.v3"\n\t], "2m", [], []);\n'
                         '// def B = AnalysisTarget.new("b", "b", ["rt/b/*.v3"], "1m", [], []);\n'
                         'def B = AnalysisTarget.new("b", "b", ["rt/b/*.v3"], "1m", [], []);\n'
                         'def all: Array<AnalysisTarget> = [A];\n')
        self.assertEqual(['rt/a/*.v3', 'rt/native/*.v3'], lib.runtime_patterns(table))

    def test_runtime_pattern_shapes(self):
        # Any other shape of a target or of the supported list is an error.
        good = 'def A = AnalysisTarget.new("a", "a", ["rt/a/*.v3"], "2m", [], []);\n'
        for text, error in (
                (good.replace('["rt/a/*.v3"]', 'PATTERNS'), 'is not `def NAME'),
                (good.replace(');', ')'), 'is not `def NAME'),
                (good + 'def C = AnalysisTarget.new("c", "c", ["rt/" + "c/*.v3"], "1m", [], []);\n',
                 'is not `def NAME'),
                (good, 'exactly one `def all'),
                (good + 'def all: Array<AnalysisTarget> = [A];\ndef all: Array<AnalysisTarget> = [A];\n',
                 'exactly one `def all'),
                (good + 'def all: Array<AnalysisTarget> = targets();\n', 'exactly one `def all'),
                (good + good + 'def all: Array<AnalysisTarget> = [A];\n', 'declared twice'),
                (good + 'def all: Array<AnalysisTarget> = [A]; /* unterminated\n', 'unterminated comment'),
                (good + 'def all: Array<AnalysisTarget> = [A];\ndef s = "unterminated\n', 'unterminated literal')):
            with self.subTest(text=text):
                table = self.root / 'AnalysisTargets.v3'
                table.write_text(text)
                with self.assertRaisesRegex(ValueError, error):
                    lib.runtime_patterns(table)

    def test_reproducible_archive(self):
        self.pack()
        original = self.archive.read_bytes()
        for path in self.stage.rglob('*'):
            os.utime(path, (99999, 99999))
        self.pack()
        self.assertEqual(original, self.archive.read_bytes())

    def test_digest_definition(self):
        files = self.manifest['library']['files']
        expected = lib.sha(''.join(f'{files[p]}  {p}\n' for p in sorted(files)).encode())
        self.assertEqual(expected, self.manifest['library']['treeSha256'])

    def test_changed_source(self):
        (self.bundle / 'lib/util/A.v3').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'files/checksums'):
            self.check()

    def test_missing_source(self):
        (self.bundle / 'lib/util/A.v3').unlink()
        with self.assertRaisesRegex(ValueError, 'files/checksums'):
            self.check()

    def test_extra_source(self):
        (self.bundle / 'lib/util/Extra.v3').write_text('extra')
        with self.assertRaisesRegex(ValueError, 'files/checksums'):
            self.check()

    def runtime_rejected(self, mutate):
        """A runtime mutation is refused both with the original manifest and
        with one regenerated from the mutated bundle."""
        mutate()
        with self.subTest(manifest='original'):
            with self.assertRaisesRegex(ValueError, 'files/checksums'):
                self.check()
        self.manifest['library'] = lib.metadata(self.bundle, self.revision)
        with self.subTest(manifest='regenerated'):
            with self.assertRaisesRegex(ValueError, 'differ from the pinned Virgil runtime'):
                self.check()

    def test_changed_runtime_source(self):
        self.runtime_rejected(lambda: (self.bundle / RUNTIME[0]).write_text('changed'))

    def test_missing_runtime_source(self):
        # The last pattern still selects its second file.
        self.runtime_rejected(lambda: (self.bundle / RUNTIME[-1]).unlink())

    def test_extra_runtime_source(self):
        # Refuse extra paths both within and outside the runtime patterns.
        directory = RUNTIME[0].rsplit('/', 1)[0]
        for path in (directory + '/Extra.v3', directory + '/DEPS', directory + '/nested/Deep.v3',
                     directory + '/.Hidden.v3', 'rt/other-target/Other.v3'):
            with self.subTest(path=path):
                self.setUp()
                def add():
                    extra = self.bundle / path
                    extra.parent.mkdir(parents=True, exist_ok=True)
                    extra.write_text('extra')
                    extra.chmod(0o644)
                self.runtime_rejected(add)

    def test_runtime_source_symlink(self):
        source = self.source / RUNTIME[0]
        source.unlink()
        source.symlink_to('DEPS')
        with self.assertRaisesRegex(ValueError, 'unexpected bundle entry'):
            lib.stage(self.source, self.root / 'second', self.revision)

    def test_runtime_directory_symlink(self):
        directory = self.source / RUNTIME[0].rsplit('/', 1)[0]
        directory.rename(self.source / 'moved')
        directory.symlink_to(self.source / 'moved', target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'not a physical directory'):
            lib.stage(self.source, self.root / 'second', self.revision)

    def test_runtime_source_fifo(self):
        os.mkfifo((self.source / RUNTIME[0]).with_name('Pipe.v3'))
        with self.assertRaisesRegex(ValueError, 'unexpected bundle entry'):
            lib.stage(self.source, self.root / 'second', self.revision)

    def test_stage_uses_commit_files_for_missing_checkout_paths(self):
        expected = {path: (self.source / path).read_bytes() for path in RUNTIME}
        shutil.rmtree(self.source / 'rt/gc')
        (self.source / 'rt/native/Fixture.v3').unlink()
        bundle = self.root / 'second'
        lib.stage(self.source, bundle, self.revision)
        self.assertEqual(expected, {path.relative_to(bundle).as_posix(): path.read_bytes()
                                    for path in (bundle / 'rt').rglob('*') if path.is_file()})

    def test_license_checksum(self):
        (self.bundle / 'LICENSE').write_text('wrong license')
        with self.assertRaisesRegex(ValueError, 'files/checksums'):
            self.check()

    def test_pinned_revision(self):
        self.pack()
        with self.assertRaisesRegex(ValueError, 'pinned Virgil revision'):
            lib.check_archive(self.archive, '0' * 40)

    def test_revision_file(self):
        (self.bundle / 'REVISION').write_text('0' * 40 + '\n')
        with self.assertRaisesRegex(ValueError, 'pinned Virgil revision'):
            self.check()

    def test_tree_digest(self):
        self.manifest['library']['treeSha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'tree digest'):
            self.check()

    def test_no_other_upstream_directories(self):
        (self.bundle / 'aeneas').mkdir()
        (self.bundle / 'aeneas/foo').write_text('extra')
        self.manifest['library'] = lib.metadata(self.bundle, self.revision)
        with self.assertRaisesRegex(ValueError, 'outside lib'):
            self.check()

    def test_source_symlink(self):
        (self.source / 'lib/link').symlink_to('util/A.v3')
        with self.assertRaisesRegex(ValueError, 'unexpected bundle entry'):
            lib.stage(self.source, self.root / 'second', self.revision)

    def test_directory_symlink(self):
        (self.source / 'lib/link').symlink_to('util', target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'unexpected bundle entry'):
            lib.stage(self.source, self.root / 'second', self.revision)

    def test_source_fifo(self):
        os.mkfifo(self.source / 'lib/pipe')
        with self.assertRaisesRegex(ValueError, 'unexpected bundle entry'):
            lib.stage(self.source, self.root / 'second', self.revision)

    def test_archive_symlink(self):
        (self.bundle / 'lib/util/A.v3').unlink()
        (self.bundle / 'lib/util/A.v3').symlink_to('B.v3')
        with self.assertRaisesRegex(ValueError, 'unexpected archive entry'):
            self.check()

    def test_archive_runtime_symlink(self):
        (self.bundle / RUNTIME[0]).unlink()
        (self.bundle / RUNTIME[0]).symlink_to('/etc/passwd')
        with self.assertRaisesRegex(ValueError, 'unexpected archive entry'):
            self.check()

    def test_archive_runtime_mode(self):
        # Special bits count, though they don't change the permissions.
        self.pack()
        original = self.archive.read_bytes()
        for mode in (0, 0o2644):
            with self.subTest(mode=f'{mode:o}'):
                with tarfile.open(fileobj=io.BytesIO(original), mode='r:gz') as before, \
                        tarfile.open(self.archive, 'w:gz') as after:
                    for member in before:
                        if member.name == f'{self.stage.name}/virgil/{RUNTIME[0]}':
                            member.mode = mode
                        after.addfile(member, before.extractfile(member) if member.isfile() else None)
                with mock.patch.dict(os.environ, VIRGIL=str(self.source)):
                    with self.assertRaisesRegex(ValueError, f'has mode {mode:o}, expected 644'):
                        lib.check_archive(self.archive, self.revision)

    def test_manifest_not_an_object(self):
        # A manifest or library field that isn't a JSON object, even with the
        # right revision, is a validation error.
        for case, manifest in (('null library', {**self.manifest, 'library': None}),
                               ('array library', {**self.manifest, 'library': []}), ('array', [self.manifest])):
            with self.subTest(manifest=case):
                self.manifest = manifest
                with self.assertRaisesRegex(ValueError, 'manifest and its library field must be JSON objects'):
                    self.check()

    def test_archive_extra_directory(self):
        (self.bundle / 'bin').mkdir()
        with self.assertRaisesRegex(ValueError, 'unexpected directories'):
            self.check()


if __name__ == '__main__':
    unittest.main()
