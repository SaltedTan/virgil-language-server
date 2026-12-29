// Copyright 2026 The Virgil Language Server Authors.
// SPDX-License-Identifier: Apache-2.0

const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');

test('CI emits a node_modules key only after hashing both client manifests', (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'virgil-cache-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const script = path.join(root, 'scripts/ci-cache-keys.sh');
  const client = path.join(root, 'clients/vscode');
  fs.mkdirSync(path.dirname(script));
  fs.mkdirSync(client, { recursive: true });
  fs.copyFileSync(path.resolve(__dirname, '../../../scripts/ci-cache-keys.sh'), script);
  const key = () => spawnSync('bash', [script, 'node-modules'], { encoding: 'utf8' });
  fs.writeFileSync(path.join(client, 'package.json'), '{}');
  const lock = path.join(client, 'package-lock.json');
  fs.writeFileSync(lock, '{}');
  const valid = key();
  assert.equal(valid.status, 0, valid.stderr);
  assert.match(valid.stdout, /^node-modules=node-modules-.*-[a-f0-9]{64}\n$/);

  fs.unlinkSync(lock);
  const missing = key();
  assert.notEqual(missing.status, 0);
  assert.match(missing.stderr, /package-lock\.json/);
  assert.equal(missing.stdout, '');
});
