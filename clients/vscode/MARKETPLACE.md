# Virgil Language Server

Language support for the [Virgil](https://github.com/titzer/virgil) programming language (`.v3`) in VS Code, powered by the Aeneas compiler's parser and type checker — including for unsaved edits — with zero telemetry and no network connections ([privacy](../../PRIVACY.md)).

> Unofficial community project, independent of the Virgil maintainers.

## Quick start

1. **Install** this extension (bundled `virgil-lsp`, `virgil-lsp-worker`, and pinned Virgil standard library are included automatically on supported platforms).
2. **Open a trusted folder** and open any `.v3` file for syntax diagnostics, document outline, folding, selection expansion, missing-semicolon quick fixes, and formatting on save.
3. **Create a project file** for full type checking and semantic navigation: run **Virgil: Create Project File** from the Command Palette (or accept the one-time prompt when opening a `.v3` file) to generate a starter `.virgil-lsp.json`:

```json
{
  "version": 1,
  "projects": [
    { "name": "app", "sources": ["*.v3", "src/**/*.v3"] }
  ]
}
```

New to Virgil? Try the [2-minute two-file walkthrough](../../docs/first-project.md) — no compiler checkout required.

## Features

- **Any `.v3` file (no config needed):** live parser diagnostics, document symbols, code folding, selection ranges, missing-semicolon quick fix, and whole-document formatting (`editor.formatOnSave` enabled by default for `[virgil]`).
- **Configured projects (`.virgil-lsp.json`):** live Aeneas type checking on unsaved buffers, hover signatures and doc comments, scope and `.` member completion, signature help, inferred type and parameter-name inlay hints, and semantic highlighting.
- **Navigation & refactoring:** go to definition, type definition, and implementations; find references; document highlights; call and type hierarchies; workspace symbol search; and safe cross-file rename.

## Supported platforms

This extension runs on the workspace side (`extensionKind: ["workspace"]`), so with **Remote-SSH** or **Remote-WSL** the bundled server runs on the remote host next to your files. Requires VS Code **1.91 or later**.

| Workspace host | Support |
| --- | --- |
| **Linux x86-64** (local, Remote-SSH, or WSL 2) | Bundled automatically via Marketplace (`linux-x64`) |
| **macOS Apple Silicon (with Rosetta 2)** | Bundled automatically via Marketplace (`darwin-arm64`) |
| **macOS Apple Silicon (without Rosetta 2)** | Install `-darwin-arm64-jvm.vsix` from [GitHub Releases](https://github.com/SaltedTan/virgil-language-server/releases/latest) ([JVM build](../../docs/releasing.md#the-jvm-build-for-apple-silicon)) |
| **macOS Intel** | Bundled via Marketplace (`darwin-x64`, best-effort) |
| **Native Windows** | Not supported — use **WSL 2** |

*Note:* The macOS server executables are unsigned and unnotarized ([macOS notes](../../docs/releasing.md#macos)).

## Commands

| Command | Description |
| --- | --- |
| **Virgil: Create Project File** (`virgil.project.init`) | Create a starter `.virgil-lsp.json` without overwriting an existing file |
| **Virgil: Restart Language Server** (`virgil.server.restart`) | Stop and restart `virgil-lsp` |

## Settings

| Setting | Default | Description |
| --- | --- | --- |
| `virgil.server.path` | `""` | Override the bundled server with an external `virgil-lsp` command or absolute path (machine scope) |
| `virgil.virgilRoot` | `""` | Override the bundled Virgil standard library with a local Virgil checkout path holding `lib/` (machine scope; falls back to `VIRGIL_LOC`) |
| `virgil.inlayHints.types` | `true` | Show inferred local variable types |
| `virgil.inlayHints.parameterNames` | `true` | Show parameter names at direct calls |
| `virgil.semanticTokens` | `"auto"` | `"auto"` (off when `titzer.virgil` is enabled), `"on"`, or `"off"` |
| `virgil.trace.server` | `"messages"` | LSP trace detail in the *Virgil Language Server* output channel (`"messages"`, `"compact"`, `"verbose"`) |

Virgil files default to tab indentation (`editor.insertSpaces: false`), format on save (`editor.formatOnSave: true`), and a final newline (`files.insertFinalNewline: true`), all overridable under `[virgil]` in settings.

## Using alongside other Virgil extensions

- **`titzer.virgil`:** With `virgil.semanticTokens` set to `"auto"` (default), this extension defers semantic coloring to `titzer.virgil` while keeping its language server features active.
- **`ahuoguo.virgil`:** Disable `ahuoguo.virgil` for the workspace if it reports an activation error.

## Documentation & support

- [Configuration reference (`.virgil-lsp.json`)](../../docs/configuration.md)
- [Troubleshooting & output channel logs](../../docs/troubleshooting.md)
- [Manual VSIX install, Remote-SSH, and full extension guide](README.md)
- [Known limitations](../../docs/known-limitations.md) · [Privacy](../../PRIVACY.md) · [Report an issue](https://github.com/SaltedTan/virgil-language-server/issues)
