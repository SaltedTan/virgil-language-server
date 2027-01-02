# Changelog

This changelog summarizes changes to the VS Code extension (`virgil-lsp-vscode`). For the complete language server, compiler adapter, and repository history, see the [full changelog](../../CHANGELOG.md).

## [Unreleased]

### Changed

- Replaced the long contributor README in the packaged VSIX / Visual Studio Marketplace Overview with a concise, user-focused overview (`MARKETPLACE.md`).

## [1.3.1] - 2027-01-02

### Added

- Bundled this changelog, [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md), and [PRIVACY.md](../../PRIVACY.md) in the packaged VSIX, and added Marketplace manifest metadata (`homepage`, `bugs`, `qna`, `keywords`).

### Changed

- Platform VSIX packages bundle `virgil-lsp` `1.3.1`.

## [1.3.0] - 2027-01-02

### Added

- **Virgil: Create Project File** (`virgil.project.init`) command to create a starter `.virgil-lsp.json` without overwriting an existing file, plus a one-time per-folder prompt when opening a saved `.v3` file with no project file (with a persisted **Don't Ask Again** option).

### Changed

- Platform VSIX packages bundle `virgil-lsp` `1.3.0` (including burst-aware debounce for background inlay-hint and semantic-token requests, and `virgil-lsp init`).

## [1.2.0] - 2026-12-30

### Changed

- Platform VSIX packages bundle `virgil-lsp` `1.2.0`.
- `virgil.semanticTokens` in `auto` mode now watches changes to the `titzer.virgil` extension and restarts the language server when its enabled state changes.

## [1.1.0] - 2026-12-24

### Changed

- Platform VSIX packages bundle `virgil-lsp` `1.1.0` (faster incremental body-edit analysis and query-only verification for completion and signature help).

## [1.0.0] - 2026-12-19

### Changed

- First stable release (no longer marked as a preview). Platform VSIX packages bundle `virgil-lsp` `1.0.0`.
- See [compatibility](../../docs/compatibility.md#editors) for supported VS Code and external server versions.

## [0.1.0] - [0.1.9]

- Alpha preview releases introducing the TextMate grammar, bundled server VSIXs (`linux-x64`, `darwin-arm64`, `darwin-x64`, `darwin-arm64-jvm`, and `universal`), inlay hints, semantic tokens, formatting on save, and workspace settings. See the [full changelog](../../CHANGELOG.md) for per-alpha details.
