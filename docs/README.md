# Documentation

This directory holds both user guides and internal engineering documentation.

## Using Virgil LSP

Start here if you want to install and use the language server in your editor:

| Guide | What it covers |
| --- | --- |
| [Your first Virgil project](first-project.md) | A 2-minute two-file walkthrough checking diagnostics, hover, and go-to-definition. |
| [Configuration](configuration.md) | Writing `.virgil-lsp.json` project files, globs, libraries (`virgilDependencies`), `-lang:` flags, and targets. |
| [VS Code extension](../clients/vscode/README.md) | Installing from a VSIX, commands, settings, formatting, and Remote-SSH / WSL setup. |
| [Neovim and LazyVim](../editors/nvim/README.md) | LazyVim and plain Neovim 0.11+ setup, keybindings, inlay hints, and formatting. |
| [Emacs](../editors/emacs/README.md) · [Helix](../editors/helix/README.md) | Best-effort configurations for Eglot and Helix. |
| [Compatibility](compatibility.md) | Supported platforms, editor versions, and Virgil library versions. |
| [Troubleshooting](troubleshooting.md) | Fixing startup errors, missing hover/diagnostics, macOS quarantine, and root settings. |
| [Known limitations](known-limitations.md) | Current boundaries of formatting, completion, error recovery, and semantic features. |

## Internals & Contributing

Reference documentation for building, testing, benchmarking, and modifying the server:

| Document | What it covers |
| --- | --- |
| [Development guide](development.md) | Prerequisites, build targets, CLI commands, unit/protocol tests, and Git hooks. |
| [Architecture](architecture.md) | Detailed design and contracts of the protocol layer, worker process, snapshots, and every LSP feature. |
| [Architecture decision records](decisions/README.md) | Durable technical decisions (`ADR-0001` onward). |
| [Benchmarks](benchmarks.md) · [Performance budgets](performance-budgets.md) | Benchmark harness, measurements, resource policy, and historical reference baselines. |
| [Releasing](releasing.md) | Release runbook, archive and VSIX packaging, JVM fallback builds, and verification. |
| [Manual testing](manual-testing.md) · [v1.0 readiness](v1-readiness.md) | Editor verification matrix and v1.0 release evidence. |
| [Aeneas crash paths](aeneas-crash-paths.md) | Known upstream compiler crash paths and how the adapter guards them. |
