# Virgil Language Server

[![CI](https://github.com/SaltedTan/virgil-language-server/actions/workflows/ci.yml/badge.svg)](https://github.com/SaltedTan/virgil-language-server/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

Language Server Protocol (`virgil-lsp`) support for the [Virgil](https://github.com/titzer/virgil) programming language in **VS Code**, **LazyVim**, **Neovim**, **Emacs**, and **Helix**. Powered by the Aeneas compiler's own parser and type checker — including for unsaved edits — with zero telemetry ([privacy](PRIVACY.md)).

**[VS Code Marketplace](https://marketplace.visualstudio.com/items?itemName=virgil-language-server.virgil-lsp-vscode)** · **[Download latest release](https://github.com/SaltedTan/virgil-language-server/releases/latest)** · [Quick start](#quick-start) · [First project (2 min)](docs/first-project.md) · [Docs](docs/README.md) · [Troubleshooting](docs/troubleshooting.md) · [Changelog](CHANGELOG.md)

> Unofficial community project, independent of the Virgil maintainers.

## Features

- **Any open `.v3` file (no config needed):** live syntax errors, document outline, code folding, selection expansion, missing-semicolon quick fix, and whole-document formatting (`virgil-lsp format` and format on save).
- **Configured projects (`.virgil-lsp.json`):** live Aeneas type checking on unsaved buffers, hover signatures and doc comments, scope and `.` member completion, signature help, inlay hints (inferred local types and parameter names), and semantic highlighting.
- **Navigation & refactoring:** go to definition, type definition, and implementations; find references; document highlights; call and type hierarchies; workspace symbol search; and safe cross-file rename.

## Quick start

### 1. Install for your editor

| Editor | Setup |
| --- | --- |
| **VS Code 1.91+** | Install [**Virgil Language Server**](https://marketplace.visualstudio.com/items?itemName=virgil-language-server.virgil-lsp-vscode) from the Visual Studio Marketplace (`code --install-extension virgil-language-server.virgil-lsp-vscode`), or [install a VSIX](clients/vscode/README.md#installing-from-a-vsix) — bundles the server, worker, and Virgil standard library. |
| **LazyVim** | Install the standalone server ([Linux x86-64](#linux-x86-64) or [macOS](#macos)), then add the [LazyVim spec](editors/nvim/README.md#lazyvim). |
| **Neovim 0.11+** | Install the standalone server ([Linux x86-64](#linux-x86-64) or [macOS](#macos)), then add the [plain Neovim plugin](editors/nvim/README.md#plain-neovim). |
| **Emacs / Helix** | Install the standalone server, then see [Emacs (Eglot)](editors/emacs/README.md) or [Helix](editors/helix/README.md) (best-effort). |

New to Virgil? Follow the [2-minute two-file walkthrough](docs/first-project.md) — no compiler checkout required.

### Use your own project

Syntax checks and formatting work as soon as you open any `.v3` file. **Type checking, hover, completion, and navigation need a `.virgil-lsp.json` file** telling the server which `.v3` files compile together as one program.

Run `virgil-lsp init` in your project root (or **Virgil: Create Project File** in VS Code), or save this as `.virgil-lsp.json`:

```json
{
  "version": 1,
  "projects": [
    { "name": "app", "sources": ["*.v3", "src/**/*.v3"] }
  ]
}
```

Edit `sources` to match what you pass to `v3c`, or add multiple entries if your repository builds more than one program — see the [configuration guide](docs/configuration.md#start-with-one-program) for libraries (`virgilDependencies`), `-lang:` flags, and native targets.

Open a `.v3` file and hover over a function call (or press `K` in Neovim/LazyVim) to verify it's working. If hover is empty, see [troubleshooting](docs/troubleshooting.md#no-diagnostics-or-navigation-in-a-file).

## Editor setup

Install on the machine that holds your source files (on the remote host for VS Code Remote-SSH or Remote-WSL). Supported hosts are Linux x86-64, macOS (Intel, Apple Silicon via Rosetta 2, or the [JVM preview build](docs/releasing.md#the-jvm-build-for-apple-silicon) without Rosetta 2), and best-effort WSL 2 on x86-64 ([compatibility](docs/compatibility.md#host-platforms)).

**VS Code users** can install directly from the [Visual Studio Marketplace](https://marketplace.visualstudio.com/items?itemName=virgil-language-server.virgil-lsp-vscode) (or use the [VSIX instructions](clients/vscode/README.md#installing-from-a-vsix) for offline installs, Open VSX editors, or the Apple Silicon JVM preview). The steps below install the standalone `virgil-lsp` server for Neovim, LazyVim, Emacs, Helix, or an explicit `virgil.server.path` override.

### Linux x86-64

<details>
<summary>Show Linux x86-64 install commands (<code>curl</code>, <code>tar</code>, and SHA-256 verification)</summary>

<!-- clean-install: server -->
```sh
server_version=1.3.1
download_url=https://github.com/SaltedTan/virgil-language-server/releases/download/v$server_version
archive=virgil-lsp-$server_version-x86-64-linux.tar.gz
mkdir -p "$HOME/Downloads/virgil-lsp" &&
cd "$HOME/Downloads/virgil-lsp" &&
curl --fail --location "$download_url/$archive" -o "$archive" &&
curl --fail --location "$download_url/SHA256SUMS" -o SHA256SUMS &&
awk -v file="$archive" '$2 == file' SHA256SUMS | sha256sum --check --strict &&
mkdir -p "$HOME/.local/opt" "$HOME/.local/bin" &&
tar -xzf "$archive" -C "$HOME/.local/opt" &&
ln -sf "$HOME/.local/opt/virgil-lsp-$server_version-x86-64-linux/virgil-lsp" "$HOME/.local/bin/virgil-lsp" &&
export PATH="$HOME/.local/bin:$PATH" &&
virgil-lsp --version
```

</details>

### macOS

For an Intel Mac or Apple Silicon with Rosetta 2, run the commands below as written. **On Apple Silicon without Rosetta 2**, set `target=jvm-arm64-darwin` (bundles Java). Because the macOS executables are unsigned, the commands remove the [quarantine attribute](docs/troubleshooting.md#macos-quarantine-on-an-archive-install) after verifying `SHA256SUMS`.

<details>
<summary>Show macOS install commands (<code>curl</code>, <code>tar</code>, SHA-256 check, and quarantine removal)</summary>

```sh
server_version=1.3.1
target=x86-64-darwin
download_url=https://github.com/SaltedTan/virgil-language-server/releases/download/v$server_version
archive=virgil-lsp-$server_version-$target.tar.gz
mkdir -p "$HOME/Downloads/virgil-lsp" &&
cd "$HOME/Downloads/virgil-lsp" &&
curl --fail --location "$download_url/$archive" -o "$archive" &&
curl --fail --location "$download_url/SHA256SUMS" -o SHA256SUMS &&
awk -v file="$archive" '$2 == file' SHA256SUMS | shasum -a 256 --check &&
mkdir -p "$HOME/.local/opt" "$HOME/.local/bin" &&
tar -xzf "$archive" -C "$HOME/.local/opt" &&
xattr -dr com.apple.quarantine "$HOME/.local/opt/virgil-lsp-$server_version-$target" &&
ln -sf "$HOME/.local/opt/virgil-lsp-$server_version-$target/virgil-lsp" "$HOME/.local/bin/virgil-lsp" &&
export PATH="$HOME/.local/bin:$PATH" &&
virgil-lsp --version
```

</details>

### After installing the server

1. Confirm `virgil-lsp --version` prints the release version, and add `export PATH="$HOME/.local/bin:$PATH"` to your shell profile. Keep `virgil-lsp-worker` and `virgil/` in the same directory as `virgil-lsp`.
2. Finish editor setup for [LazyVim](editors/nvim/README.md#lazyvim), [plain Neovim](editors/nvim/README.md#plain-neovim), [Emacs](editors/emacs/README.md), or [Helix](editors/helix/README.md). If your editor can't find `virgil-lsp`, [check its `PATH`](docs/troubleshooting.md#neovim-doesnt-find-virgil-lsp).

## Documentation

| Using Virgil LSP | Internals & Contributing |
| --- | --- |
| [First project walkthrough](docs/first-project.md) | [Full documentation index](docs/README.md) |
| [Configuration (`.virgil-lsp.json`)](docs/configuration.md) | [Development & testing guide](docs/development.md) |
| [VS Code extension](clients/vscode/README.md) · [Neovim & LazyVim](editors/nvim/README.md) | [Architecture](docs/architecture.md) · [ADRs](docs/decisions/README.md) |
| [Troubleshooting](docs/troubleshooting.md) · [Compatibility](docs/compatibility.md) | [Benchmarks](docs/benchmarks.md) · [Roadmap](ROADMAP.md) |
| [Known limitations](docs/known-limitations.md) · [Privacy](PRIVACY.md) | [Releasing](docs/releasing.md) · [Contributing](CONTRIBUTING.md) |

## Building

Requires Linux x86-64 or Apple Silicon macOS with Rosetta 2 ([prerequisites](docs/development.md#prerequisites)). The pinned `vendor/virgil` submodule supplies the compiler.

```sh
git clone --recurse-submodules https://github.com/SaltedTan/virgil-language-server.git
cd virgil-language-server
make
build/virgil-lsp --version
```

Keep `virgil-lsp-worker` next to `virgil-lsp` when moving the executables. Run `make test` for the server test suite, or see the [development guide](docs/development.md#running) for CLI usage including `virgil-lsp format --check`.

## Contributing

Bug reports, documentation, tests, and code are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues via [SECURITY.md](SECURITY.md).

## License

Licensed under the [Apache License, Version 2.0](LICENSE). Third-party material retains its upstream licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
