// Copyright 2026 The Virgil Language Server Authors.
// SPDX-License-Identifier: Apache-2.0

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { PassThrough } = require('node:stream');
const { test } = require('node:test');
const vm = require('node:vm');

// The compiled extension, loaded with only the editor and language client API
// that it needs to define its exports. These tests call the stderr handling
// alone, without an editor.
function extensionExports() {
  const module = { exports: {} };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../out/extension.js'), 'utf8'), {
    module, exports: module.exports, process,
    require(name) {
      if (name === 'vscode') return {};
      if (name === 'vscode-languageclient/node') {
        return {
          ErrorAction: {}, ErrorCodes: {}, LanguageClient: class {}, ResponseError: class {},
          State: {}, TransportKind: { stdio: 0 },
        };
      }
      return require(name);
    },
  });
  return module.exports;
}

const { stderrLevel, stdioOptions } = extensionExports();

test('stderrLevel gives each server line the level that the server wrote', () => {
  const cases = [
    ['virgil-lsp: error: cannot start', 'error'],
    ['virgil-lsp-worker: error: worker exited', 'error'],
    ['virgil-lsp: warning: the root is relative', 'warn'],
    ['virgil-lsp-worker: warning: the result size differs', 'warn'],
    ['virgil-lsp: the client watches project files and sources', 'info'],
    ['virgil-lsp-worker: serving analysis requests', 'info'],
    // Near misses: not one of the server's own log lines.
    ['virgil-lsp:error: x', 'error'],
    ['xvirgil-lsp: error: x', 'error'],
    ['', 'error'],
    ['the server reported error: x later', 'error'],
  ];
  for (const [line, expected] of cases) {
    assert.equal(stderrLevel(line), expected, line);
  }
});

test('the stderr hook logs every line, in order, with its text unchanged', async () => {
  const calls = [];
  const channel = {
    info: (line) => calls.push(['info', line]),
    warn: (line) => calls.push(['warn', line]),
    error: (line) => calls.push(['error', line]),
  };
  const input = new PassThrough();
  const ended = new Promise((resolve) => input.once('end', resolve));
  stdioOptions.stderr(input, channel);
  // The last line has no line end.
  input.end([
    'virgil-lsp: error: the server failed',
    'virgil-lsp-worker: warning: the worker is slow',
    'virgil-lsp: the client watches project files and sources',
    'a runtime crashed',
    '!NullCheckException',
    '\tin Main.run() [Main.v3 @ 3:5]',
  ].join('\r\n'));
  await ended;
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(calls, [
    ['error', 'virgil-lsp: error: the server failed'],
    ['warn', 'virgil-lsp-worker: warning: the worker is slow'],
    ['info', 'virgil-lsp: the client watches project files and sources'],
    ['error', 'a runtime crashed'],
    ['error', '!NullCheckException'],
    ['error', '\tin Main.run() [Main.v3 @ 3:5]'],
  ]);
});
