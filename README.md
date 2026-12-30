# Virgil Language Server

[![CI](https://github.com/SaltedTan/virgil-language-server/actions/workflows/ci.yml/badge.svg)](https://github.com/SaltedTan/virgil-language-server/actions/workflows/ci.yml)

Catch type errors, complete names and jump to definitions as you edit [Virgil](https://github.com/titzer/virgil) files in VS Code, Neovim or LazyVim. The server uses the Aeneas compiler's own parser and type checker, including for unsaved changes.

**[Download the stable release](https://github.com/SaltedTan/virgil-language-server/releases/latest)** · [Compatibility](docs/compatibility.md) · [Troubleshooting](docs/troubleshooting.md) · [What's new](CHANGELOG.md)

This is an unofficial community project, independent of the Virgil maintainers.

## Quick start

| Editor | Install |
| --- | --- |
| VS Code 1.91+ | [Install the VSIX for your platform](clients/vscode/README.md#installing-from-a-vsix). It includes the server and Virgil library. |
| LazyVim | Install the server for [Linux x86-64](#linux-x86-64) or [macOS](#macos), then add the [LazyVim configuration](editors/nvim/README.md#lazyvim). |
| Neovim 0.11+ | Install the server for [Linux x86-64](#linux-x86-64) or [macOS](#macos), then add the [plain Neovim configuration](editors/nvim/README.md#plain-neovim). |

**New to Virgil?** [Try a two-file project](docs/first-project.md). Fix a deliberate type error, hover over the call and jump to the other file. You can do this without cloning the repository or installing a compiler.

### Use your own project

Open the folder containing your program. Syntax checks work as soon as you open a `.v3` file. **Hover, type checking and navigation need a `.virgil-lsp.json` that includes the file.**

If you're using a standalone server built from `main`, run `virgil-lsp init` in that folder. It creates the file below and leaves any existing file alone.

**Using release 1.2.0 or just the VS Code extension?** Save this as `.virgil-lsp.json` yourself.

```json
{
  "version": 1,
  "projects": [
    { "name": "app", "sources": ["*.v3", "src/**/*.v3"] }
  ]
}
```

This treats the `.v3` files beside the project file and under `src/` as one program. [Edit `sources`](docs/configuration.md#start-with-one-program) to match your build. If you build several programs, [give each its own entry](docs/configuration.md#example).

Open a saved source file and hover over a call to one of your functions. In Neovim or LazyVim, put the cursor on its name and press `K`. You should see the function signature. If the signature is missing, [check which files the project selects](docs/troubleshooting.md#no-diagnostics-or-navigation-in-a-file).

## Editor setup

Install on the machine that holds your files. With VS Code Remote-SSH or Remote-WSL, choose the **remote** platform and install in the remote window. Windows users can run the Linux build inside WSL 2 on x86-64, on a best-effort basis. See [supported platforms](docs/compatibility.md#host-platforms).

For VS Code, follow the [VSIX instructions](clients/vscode/README.md#installing-from-a-vsix). The commands below install the standalone server for other editors or for an explicit `virgil.server.path` override. [Emacs with Eglot](editors/emacs/README.md) and [Helix](editors/helix/README.md) have best-effort configurations.

### Linux x86-64

Run this in a terminal with `curl`, `tar` and `sha256sum`. The commands verify the archive against the release's `SHA256SUMS` before extracting it.

<!-- clean-install: server -->
```sh
server_version=1.2.0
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

After the version prints, [finish editor setup](#after-installing-the-server).

### macOS

For an Intel Mac or Apple Silicon with Rosetta 2, run the block as written. **On Apple Silicon without Rosetta 2**, change the second line to `target=jvm-arm64-darwin`. That [preview build](docs/releasing.md#the-jvm-build-for-apple-silicon) includes Java.

The commands verify the download, then remove [macOS quarantine](docs/troubleshooting.md#macos-quarantine-on-an-archive-install) from the extracted directory. The executables are unsigned.

```sh
server_version=1.2.0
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

### After installing the server

Check that `virgil-lsp --version` printed the release version. Keep the worker and `virgil/` beside the server. Add the `export PATH` line to your shell's startup file for future terminals.

Choose [LazyVim](editors/nvim/README.md#lazyvim) or [plain Neovim](editors/nvim/README.md#plain-neovim), then start the editor from this terminal. If it can't find the server, [check the editor's PATH](docs/troubleshooting.md#neovim-doesnt-find-virgil-lsp).

## Features

- **In any open `.v3` file**, get syntax diagnostics, an outline, folding, selection expansion, keyword completion, the [missing-semicolon fix](docs/architecture.md#code-actions) and [formatting](docs/architecture.md#the-formatting-request).
- **In a configured project**, get type errors, [hover](docs/architecture.md#hover), [completion](docs/architecture.md#completion) for names and members, signature help, inlay hints and semantic highlighting.
- **Across the project**, jump to definitions, types and implementations, find references, browse call and type hierarchies, search symbols and [rename](docs/architecture.md#rename).

See the [configuration guide](docs/configuration.md) for libraries, compiler flags and targets, and [known limitations](docs/known-limitations.md) for what the server can handle. The server and editor integrations [collect no telemetry](PRIVACY.md).

## Building

To build from source on Linux x86-64 or Apple Silicon with Rosetta 2, install the [development prerequisites](docs/development.md#prerequisites). The submodule supplies the compiler.

```sh
git clone --recurse-submodules https://github.com/SaltedTan/virgil-language-server.git
cd virgil-language-server
make
build/virgil-lsp --version
```

Keep `virgil-lsp-worker` next to `virgil-lsp` when moving the executables. For projects that use Virgil libraries, see [how the server finds the Virgil root](docs/configuration.md#the-virgil-root).

Run `make test` for the server tests. The [development guide](docs/development.md#running) covers the command line, including `virgil-lsp format --check`. See the [architecture guide](docs/architecture.md) for how the server implements the [Language Server Protocol](https://microsoft.github.io/language-server-protocol/) in Virgil, and the [roadmap](ROADMAP.md) for project scope.

## Contributing

Bug reports, documentation, tests, and code are all welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues as described in [SECURITY.md](SECURITY.md).

## License

The project's code is licensed under the [Apache License, Version 2.0](LICENSE). Third-party material retains its upstream licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
