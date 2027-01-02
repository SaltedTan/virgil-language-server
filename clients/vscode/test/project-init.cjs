// Copyright 2026 The Virgil Language Server Authors.
// SPDX-License-Identifier: Apache-2.0

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

function makeUri(fsPath, scheme = 'file') {
  return { scheme, fsPath, toString: () => `${scheme}://${fsPath}` };
}

function makeDoc(fsPath, languageId = 'virgil', scheme = 'file') {
  return { languageId, uri: makeUri(fsPath, scheme) };
}

function createHost({
  workspaceFolders = [],
  activeDocument,
  openDocuments = [],
  pickFolder,
  infoChoice,
  dismissed = false,
} = {}) {
  const commands = new Map();
  const openListeners = new Set();
  const infoMessages = [];
  const warningMessages = [];
  const errorMessages = [];
  const openedDocs = [];
  const shownDocs = [];
  const state = new Map();
  if (dismissed) state.set('virgil.project.initPromptDismissed', true);

  class LanguageClient {
    isRunning() { return false; }
    start() { return Promise.resolve(); }
    stop() { return Promise.resolve(); }
    createDefaultErrorHandler() { return {}; }
    get visibleDocuments() { return { dispose() {} }; }
  }

  const vscode = {
    Uri: { file: (fsPath) => makeUri(fsPath, 'file') },
    window: {
      activeTextEditor: activeDocument ? { document: activeDocument } : undefined,
      createOutputChannel: () => ({ info() {}, warn() {}, error() {}, show() {}, dispose() {} }),
      showInformationMessage(message, ...items) {
        infoMessages.push({ message, items });
        const choice = typeof infoChoice === 'function' ? infoChoice(message, items) : infoChoice;
        return Promise.resolve(choice);
      },
      showWarningMessage(message, ...items) {
        warningMessages.push({ message, items });
        return Promise.resolve(undefined);
      },
      showErrorMessage(message, ...items) {
        errorMessages.push({ message, items });
        return Promise.resolve(undefined);
      },
      showWorkspaceFolderPick(options) {
        return Promise.resolve(typeof pickFolder === 'function' ? pickFolder(options) : pickFolder);
      },
      showTextDocument(doc) {
        shownDocs.push(doc);
        return Promise.resolve(doc);
      },
    },
    commands: {
      registerCommand(name, action) {
        commands.set(name, action);
        return { dispose() {} };
      },
    },
    workspace: {
      workspaceFolders,
      textDocuments: openDocuments,
      getWorkspaceFolder(uri) {
        if (uri.scheme !== 'file') return undefined;
        return (workspaceFolders ?? []).find((folder) => {
          if (folder.uri.scheme !== 'file') return false;
          const rel = path.relative(folder.uri.fsPath, uri.fsPath);
          return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
        });
      },
      onDidOpenTextDocument(callback) {
        openListeners.add(callback);
        return { dispose() { openListeners.delete(callback); } };
      },
      openTextDocument(uri) {
        const doc = { uri };
        openedDocs.push(doc);
        return Promise.resolve(doc);
      },
      getConfiguration: () => ({ get: (key, fallback) => (key === 'virgil.server.path' ? '/missing/virgil-lsp' : fallback) }),
      onDidChangeConfiguration: () => ({ dispose() {} }),
      createFileSystemWatcher: () => ({ dispose() {} }),
    },
    extensions: {
      getExtension: () => undefined,
      onDidChange: () => ({ dispose() {} }),
    },
  };

  const module = { exports: {} };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../out/extension.js'), 'utf8'), {
    module, exports: module.exports, process,
    require(name) {
      if (name === 'vscode') return vscode;
      if (name === 'vscode-languageclient/node') {
        return {
          ErrorAction: { Continue: 1, Shutdown: 2 },
          ErrorCodes: { ConnectionInactive: -32099, MessageReadError: -32097, MessageWriteError: -32098 },
          LanguageClient,
          ResponseError: Error,
          State: { Stopped: 1, Running: 2, Starting: 3 },
          TransportKind: { stdio: 0 },
        };
      }
      return require(name);
    },
  });

  const workspaceState = {
    get: (key, fallback) => (state.has(key) ? state.get(key) : fallback),
    update: (key, value) => { state.set(key, value); return Promise.resolve(); },
  };

  return {
    exports: module.exports,
    state,
    infoMessages,
    warningMessages,
    errorMessages,
    openedDocs,
    shownDocs,
    activate: () => module.exports.activate({ subscriptions: [], extensionPath: '/extension', workspaceState }),
    deactivate: () => module.exports.deactivate(),
    runInit: (folder) => commands.get('virgil.project.init')(folder),
    openDoc(doc) {
      for (const listener of openListeners) listener(doc);
    },
  };
}

function makeTempDir(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'virgil-vscode-init-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 25));

test('STARTER_PROJECT_TEXT matches virgil-lsp init output', () => {
  const host = createHost();
  const expected = '{\n  "version": 1,\n  "projects": [\n    { "name": "app", "sources": ["*.v3", "src/**/*.v3"] }\n  ]\n}\n';
  assert.equal(host.exports.STARTER_PROJECT_TEXT, expected);
  assert.deepEqual(JSON.parse(host.exports.STARTER_PROJECT_TEXT), {
    version: 1,
    projects: [{ name: 'app', sources: ['*.v3', 'src/**/*.v3'] }],
  });
});

test('virgil.project.init creates and opens .virgil-lsp.json in a single workspace folder', async (t) => {
  const dir = makeTempDir(t);
  const host = createHost({ workspaceFolders: [{ uri: makeUri(dir), name: 'app', index: 0 }] });
  await host.activate();
  const created = await host.runInit();
  const configPath = path.join(dir, '.virgil-lsp.json');
  assert.equal(created?.fsPath, configPath);
  assert.equal(fs.readFileSync(configPath, 'utf8'), host.exports.STARTER_PROJECT_TEXT);
  assert.equal(host.shownDocs.length, 1);
  assert.equal(host.shownDocs[0].uri.fsPath, configPath);
  await host.deactivate();
});

test('virgil.project.init leaves an existing .virgil-lsp.json untouched and opens it', async (t) => {
  const dir = makeTempDir(t);
  const configPath = path.join(dir, '.virgil-lsp.json');
  const existing = '{"version":1,"projects":[{"name":"custom","sources":["Main.v3"]}]}\n';
  fs.writeFileSync(configPath, existing);
  const host = createHost({ workspaceFolders: [{ uri: makeUri(dir), name: 'app', index: 0 }] });
  await host.activate();
  const result = await host.runInit();
  assert.equal(result, undefined);
  assert.equal(fs.readFileSync(configPath, 'utf8'), existing);
  assert.equal(host.shownDocs.length, 1);
  assert.equal(host.shownDocs[0].uri.fsPath, configPath);
  assert.ok(host.infoMessages.some((m) => m.message.includes('already exists')));
  await host.deactivate();
});

test('virgil.project.init warns without modifying when .virgil-lsp.json is a directory', async (t) => {
  const dir = makeTempDir(t);
  const configPath = path.join(dir, '.virgil-lsp.json');
  fs.mkdirSync(configPath);
  const host = createHost({ workspaceFolders: [{ uri: makeUri(dir), name: 'app', index: 0 }] });
  await host.activate();
  const result = await host.runInit();
  assert.equal(result, undefined);
  assert.equal(fs.statSync(configPath).isDirectory(), true);
  assert.equal(host.shownDocs.length, 0);
  assert.equal(host.warningMessages.length, 1);
  await host.deactivate();
});

test('virgil.project.init uses workspace folder picker in multi-root workspaces', async (t) => {
  const dirA = makeTempDir(t);
  const dirB = makeTempDir(t);
  const folders = [
    { uri: makeUri(dirA), name: 'a', index: 0 },
    { uri: makeUri(dirB), name: 'b', index: 1 },
  ];
  let choice = folders[1];
  const host = createHost({ workspaceFolders: folders, pickFolder: () => choice });
  await host.activate();
  const created = await host.runInit();
  assert.equal(created?.fsPath, path.join(dirB, '.virgil-lsp.json'));
  assert.equal(fs.existsSync(path.join(dirA, '.virgil-lsp.json')), false);
  assert.equal(fs.existsSync(path.join(dirB, '.virgil-lsp.json')), true);
  // Cancelling the picker does nothing.
  choice = undefined;
  assert.equal(await host.runInit(), undefined);
  await host.deactivate();
});

test('virgil.project.init falls back to active file directory or informs when no folder is open', async (t) => {
  const dir = makeTempDir(t);
  const filePath = path.join(dir, 'Main.v3');
  fs.writeFileSync(filePath, 'def main() {}\n');
  const hostWithFile = createHost({ workspaceFolders: undefined, activeDocument: makeDoc(filePath) });
  await hostWithFile.activate();
  const created = await hostWithFile.runInit();
  assert.equal(created?.fsPath, path.join(dir, '.virgil-lsp.json'));
  await hostWithFile.deactivate();

  const emptyHost = createHost({ workspaceFolders: undefined, activeDocument: undefined });
  await emptyHost.activate();
  assert.equal(await emptyHost.runInit(), undefined);
  assert.ok(emptyHost.infoMessages.some((m) => m.message.includes('Open a folder')));
  await emptyHost.deactivate();
});

test('opening a .v3 file in a folder without .virgil-lsp.json prompts once and can create the file', async (t) => {
  const dir = makeTempDir(t);
  const srcDir = path.join(dir, 'src');
  fs.mkdirSync(srcDir);
  const file1 = path.join(srcDir, 'A.v3');
  const file2 = path.join(srcDir, 'B.v3');
  fs.writeFileSync(file1, 'def a() {}\n');
  fs.writeFileSync(file2, 'def b() {}\n');

  const host = createHost({
    workspaceFolders: [{ uri: makeUri(dir), name: 'app', index: 0 }],
    infoChoice: (msg) => (msg.includes('No .virgil-lsp.json found') ? 'Create .virgil-lsp.json' : undefined),
  });
  await host.activate();
  host.openDoc(makeDoc(file1));
  host.openDoc(makeDoc(file2));
  await flush();

  const prompts = host.infoMessages.filter((m) => m.message.includes('No .virgil-lsp.json found'));
  assert.equal(prompts.length, 1);
  assert.equal(fs.readFileSync(path.join(dir, '.virgil-lsp.json'), 'utf8'), host.exports.STARTER_PROJECT_TEXT);
  await host.deactivate();
});

test('prompt respects existing ancestor .virgil-lsp.json, dismissal, untitled files, and non-workspace files', async (t) => {
  // 1. Existing ancestor .virgil-lsp.json suppresses prompt.
  const parent = makeTempDir(t);
  const child = path.join(parent, 'sub');
  fs.mkdirSync(child);
  fs.writeFileSync(path.join(parent, '.virgil-lsp.json'), '{"version":1,"projects":[]}\n');
  const nestedFile = path.join(child, 'Main.v3');
  fs.writeFileSync(nestedFile, 'def main() {}\n');

  const hostWithConfig = createHost({
    workspaceFolders: [{ uri: makeUri(child), name: 'sub', index: 0 }],
  });
  await hostWithConfig.activate();
  hostWithConfig.openDoc(makeDoc(nestedFile));
  await flush();
  assert.equal(hostWithConfig.infoMessages.length, 0);
  await hostWithConfig.deactivate();

  // 2. "Don't Ask Again" persists dismissal in workspaceState.
  const dir = makeTempDir(t);
  const mainFile = path.join(dir, 'Main.v3');
  fs.writeFileSync(mainFile, 'def main() {}\n');
  const hostDismiss = createHost({
    workspaceFolders: [{ uri: makeUri(dir), name: 'app', index: 0 }],
    infoChoice: () => "Don't Ask Again",
  });
  await hostDismiss.activate();
  hostDismiss.openDoc(makeDoc(mainFile));
  await flush();
  assert.equal(hostDismiss.infoMessages.length, 1);
  assert.equal(hostDismiss.state.get('virgil.project.initPromptDismissed'), true);
  await hostDismiss.deactivate();

  // 3. Previously dismissed workspace does not prompt.
  const hostAlreadyDismissed = createHost({
    workspaceFolders: [{ uri: makeUri(dir), name: 'app', index: 0 }],
    dismissed: true,
  });
  await hostAlreadyDismissed.activate();
  hostAlreadyDismissed.openDoc(makeDoc(mainFile));
  await flush();
  assert.equal(hostAlreadyDismissed.infoMessages.length, 0);
  await hostAlreadyDismissed.deactivate();

  // 4. Untitled, non-Virgil, and outside-workspace files do not prompt.
  const outsideDir = makeTempDir(t);
  const outsideFile = path.join(outsideDir, 'Loose.v3');
  fs.writeFileSync(outsideFile, 'def loose() {}\n');
  const hostIgnored = createHost({
    workspaceFolders: [{ uri: makeUri(dir), name: 'app', index: 0 }],
  });
  await hostIgnored.activate();
  hostIgnored.openDoc(makeDoc('/untitled.v3', 'virgil', 'untitled'));
  hostIgnored.openDoc(makeDoc(path.join(dir, 'notes.txt'), 'plaintext', 'file'));
  hostIgnored.openDoc(makeDoc(outsideFile, 'virgil', 'file'));
  await flush();
  assert.equal(hostIgnored.infoMessages.length, 0);
  await hostIgnored.deactivate();
});
