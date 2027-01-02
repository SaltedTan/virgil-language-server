# Releases

A version tag publishes a GitHub release of the server and the VS Code extension through the [release workflow](../.github/workflows/release.yml). This page describes what a release contains, how to make one, what to do when it fails, and how to verify and install it.

## What a release contains

A version tag with a SemVer prerelease identifier (such as `v0.1.0-alpha.9` or `v1.0.0-rc.1`) publishes a GitHub **prerelease**; a stable version tag (such as `v1.0.0`) publishes a regular GitHub release. Release assets are:

| Asset | Contents |
| --- | --- |
| `virgil-lsp-<version>-x86-64-linux.tar.gz` | Linux x86-64; WSL 2 on x86-64 Windows on a best-effort basis |
| `virgil-lsp-<version>-x86-64-darwin.tar.gz` | macOS. This is the Intel (`x86-64-darwin`) build, which Apple Silicon runs under Rosetta 2; it is not a native arm64 build ([ADR-0003](decisions/0003-supported-platforms.md)). |
| `virgil-lsp-<version>-<target>.manifest.json` | A copy of each archive's build manifest |
| `virgil-lsp-vscode-<extension version>-<target>.vsix` | Bundled server, worker, and library for `linux-x64`, `darwin-arm64` (Rosetta 2), or `darwin-x64` |
| `virgil-lsp-vscode-<extension version>.vsix` | The VS Code extension for every platform. It holds no server. |
| `SHA256SUMS` | The SHA-256 of every other asset, in `sha256sum` format |

Starting with `0.1.0-alpha.7`, each release also attaches the [JVM build for Apple Silicon](#the-jvm-build-for-apple-silicon): its archive and manifest, its VSIX, and the source archive of its Java runtime.

Each archive holds one directory, `virgil-lsp-<version>-<target>/`, with:

- `virgil-lsp` and `virgil-lsp-worker`, executable. The server starts the worker from the directory that holds its own resolved path, so the two must stay together.
- `LICENSE` and `THIRD_PARTY_NOTICES.md`, which cover the server and the Virgil compiler and libraries compiled into it.
- `virgil/lib/`, the entire unchanged pinned Virgil library; `virgil/rt/`, the unchanged runtime sources of the [supported targets](configuration.md#target), exactly the `.v3` files that their runtime patterns select, which for `x86-64-linux` are the 12 files of `rt/x86-64-linux`, `rt/native`, and `rt/gc`; `virgil/LICENSE` (from upstream `rt/LICENSE`); and `virgil/REVISION` (the full pinned SHA plus LF). No other file of `rt/`, such as `DEPS`, C sources, or other targets' directories, and no compiler or Aeneas sources are bundled. Keep this directory beside the executables.
- `README.md`, short installation instructions.
- `manifest.json`, the build manifest:

| Field | Value |
| --- | --- |
| `manifestVersion` | `1`, the format of this file |
| `name`, `version`, `target` | `virgil-lsp`, the contents of `VERSION`, and the Virgil target, such as `x86-64-linux` |
| `tag` | The tag passed with `--tag`, or `null` when omitted, as in a branch [dry run](#dry-runs) |
| `sourceRevision` | The full commit SHA of the server source |
| `dirty` | `true` only for local builds with `--allow-dirty`. Releases are always `false`. If Git cannot determine the checkout status, packaging fails even with `--allow-dirty` |
| `virgilRevision` | The full commit SHA of the Virgil checkout compiled into the server |
| `library` | `revision`, `files` (SHA-256s keyed by path relative to `virgil/`, of the library and runtime sources, `LICENSE`, and `REVISION`), and `treeSha256` |
| `workerHeap` | The analysis worker's heap size, `WORKER_HEAP` in the `Makefile`: `384m` by default, and `256m` for a JVM archive |
| `compiler` | `path`, the compiler file reported by `scripts/v3c.sh -print-compiler-input`, relative to the Virgil checkout when inside it and otherwise absolute, and its `sha256`. For the pinned JAR compiler these identify `bin/stable/jar/Aeneas.jar`. For a native compiler they identify the executable. |
| `sha256` | The SHA-256 of `virgil-lsp` and `virgil-lsp-worker`, and in a JVM archive also of `virgil-lsp.jar` and `virgil-lsp-worker.jar` |
| `platform` | JVM archives only: where the archive runs, `arm64-darwin` |
| `runtime` | JVM archives only: the bundled Java runtime. `backend` (`jvm`), `vendor` (`Eclipse Adoptium`), `distribution` (`Temurin`), `version` (such as `21.0.13+9`), `javaVersion`, `os` and `arch` (`Darwin`, `aarch64`), `modules` (`["java.base"]`), `jdk` (the `name` and `sha256` of the JDK archive whose modules were linked), `source` (the `name` and `sha256` of the runtime's source archive), `jlink` (the `name` and `sha256` of the JDK that ran `jlink`, and its `options`), `files` (SHA-256s keyed by path relative to `runtime/`), and `treeSha256`, computed as for the library |

Packaging stops before writing the manifest or archive if it cannot hash the compiler, server or worker.

The bundle tree digest is SHA-256 of LF-terminated `<sha256>  <path>` lines sorted by path relative to `virgil/`, matching the [result-event tree digest](../test/e2e/RESULTS.md#result-events) for regular files. Packaging rejects symlinks and nonregular entries in `lib/`, symlinked runtime directories, and nonregular runtime sources present in the checkout. The runtime patterns come from the supported-target table, [`AnalysisTargets.v3`](../src/analysis/AnalysisTargets.v3), which `scripts/release-library.py` reads, ignoring comments and refusing any declaration of another shape. Each runtime pattern has the form `rt/<directory>/*.v3` and must select at least one regular file in the Virgil commit. As in the `bin/v3c-<target>` wrappers' shell globs, the wildcard skips names that start with `.`. Packaging stages the runtime sources from the Virgil commit's original Git blobs, ignoring Git replacement objects, so a sparse checkout can omit the runtime directories if it still provides `lib/`, `rt/LICENSE`, and the build inputs. Archives sort members and normalize ownership, mtimes to the server commit time, and the gzip header. `scripts/check-release.sh --archive <archive>` verifies the layout, entry types, bundle files and license hashes, tree digest, and pinned revision before extraction. It also requires the bundle's `rt/` files to match the paths and SHA-256s selected in the pinned Virgil commit, whatever the archive's manifest lists, and to have mode `0644` exactly, with no setuid, setgid, or sticky bit. `scripts/package-vsix.py` and `scripts/check-vsix.py` apply the same checks to the archive that a platform VSIX bundles, and `scripts/check-vsix.py` requires the VSIX's runtime sources to have that mode too. These checks take the revision from the `vendor/virgil` gitlink in the server repository's `HEAD` and read its Git objects from the checkout selected by `VIRGIL`, which defaults to `vendor/virgil` and must contain the pinned commit and its runtime objects. Relative paths are resolved from the server repository root.

The executables are unsigned and not notarized. Nothing is published to the VS Code Marketplace or a package manager.

The VSIX files are packaged by `scripts/package-vsix.py`, using `npm run package` in `clients/vscode` ([Packaging](../clients/vscode/README.md#packaging)). Its version is the extension's own, from `clients/vscode/package.json`, which is independent of the server's `VERSION` ([versions](../clients/vscode/README.md#versions)); the release notes give both. The VSIX isn't signed: `@vscode/vsce-sign`, which vsce can use to sign packages, is a build tool that packaging never runs and that the project doesn't redistribute ([third-party notices](../THIRD_PARTY_NOTICES.md#vs-code-client-npm)).

### The JVM build for Apple Silicon

The JVM build runs on Apple Silicon without Rosetta 2 and without an installed Java. It has an archive and a VSIX of its own, beside the default darwin assets, which stay the Intel build. `V3C_TARGET=jvm scripts/package-release.sh <output-directory>` packages it, on a Linux x86-64 host, and `scripts/package-vsix.py darwin-arm64-jvm --archive <archive> --out <directory>` packages its VSIX. The [release workflow](#how-the-workflow-works) builds, tests, and attaches them in every release from `0.1.0-alpha.7` on, with the runtime's source archive, below, which the notices in both say is attached to the same release; the workflow fails rather than publish them without it. The decision and its runtime tradeoffs are recorded in [ADR-0020](decisions/0020-jvm-fallback-for-apple-silicon.md).

| Asset | Contents |
| --- | --- |
| `virgil-lsp-<version>-jvm-arm64-darwin.tar.gz` and `.manifest.json` | The JVM build and its bundled Java runtime, for Apple Silicon |
| `virgil-lsp-vscode-<extension version>-darwin-arm64-jvm.vsix` | The same files as the archive, in a VSIX for the `darwin-arm64` platform. Install it with **Extensions: Install from VSIX...** or `code --install-extension <file>`; VS Code doesn't choose it for you. |
| `OpenJDK21U-jdk-sources_21.0.13_9.tar.gz` | The corresponding source of the bundled Java runtime: Eclipse Adoptium's own source archive for the pinned Temurin build, unchanged and under its upstream name, so that it can be checked against Adoptium's published SHA-256. `V3C_TARGET=jvm scripts/package-release.sh` writes it beside the archive, and `scripts/check-release.sh --runtime-source <file>` checks its name and SHA-256 against the pin. |

The archive holds one directory, `virgil-lsp-<version>-jvm-arm64-darwin/`, with the files of a native archive, except that `virgil-lsp` and `virgil-lsp-worker` are launcher scripts, and with:

- `virgil-lsp.jar` and `virgil-lsp-worker.jar`, the server and worker that the launchers run. Each launcher finds its jar and the runtime from its own resolved path, so the directory can move and its path can contain spaces. The launchers pass the same Java options as the development launchers that `make jvm` writes, from `scripts/v3c.sh`: `-Xmx128m -XX:+UseSerialGC` for the server, and for the worker `-Xmx` from `WORKER_HEAP`, `256m` by default for this target, with the default collector. Neither sets the thread stack size. The documented limit for the two processes together is 1 GiB of resident memory, 384 MiB for the server and 640 MiB for the worker ([JVM memory note](testing-notes/jvm-memory.md#proposal-adopted-on-2026-11-21)).
- `runtime/`, an [Eclipse Temurin](../THIRD_PARTY_NOTICES.md#eclipse-temurin-java-runtime-jvm-assets-only) 21 runtime with only the `java.base` module, which `scripts/jvm-runtime.py` links with `jlink` from the macOS arm64 JDK's modules. `scripts/jvm-runtime.json` pins the Temurin release, each JDK archive's SHA-256, and the source archive's, and packaging downloads them (into `JVM_JDK_CACHE`, default `build/jdk-cache`) and fails unless each matches. `jlink` on a Linux host links the same runtime, byte for byte, as on an Apple Silicon Mac, so the pin file also pins the linked runtime of each platform: every file's SHA-256, the file count, and the tree digest. A change to the pinned Temurin release, or to the `jlink` options, must update those pinned runtimes in the same change; `scripts/jvm-runtime.py pin-runtime <platform> <work-directory>` links a runtime without the comparison and prints its entry. `runtime/legal/java.base/` holds the runtime's license notices, and `runtime/release` its vendor, version, and platform. The runtime has no class-data sharing (CDS) archive, because `jlink` can make one only by running the target's `java`; the [JVM memory note](testing-notes/jvm-memory.md#startup) measured one as saving about 20 ms per JVM start.

The JVM build analyzes several times more slowly than the native builds, so its default analysis time limit is 30 seconds instead of 10 ([Supported program size](known-limitations.md#supported-program-size)).

`scripts/check-release.sh --archive` also checks a JVM archive's runtime: that it holds exactly the pinned runtime's files, each with its pinned SHA-256, whatever the manifest says, so a missing, extra, or changed file is named; its modes; the `release` file's vendor, version, modules, and platform; that every native path (`bin/`, `lib/jspawnhelper`, and the platform's libraries) holds an arm64 Mach-O binary; that `legal/java.base/` holds `LICENSE`, `ASSEMBLY_EXCEPTION`, and `ADDITIONAL_LICENSE_INFO`; and that the files match the manifest. It also requires launchers that find the runtime and jars beside them, the jars' checksums, and mode 755 for the launchers and directories and 644 for every other file outside `runtime/`. `scripts/check-vsix.py --target darwin-arm64-jvm` requires the VSIX to hold exactly the archive's files, with their bytes and modes. These checks include setuid, setgid and sticky bits. The runtime, archive and VSIX must all have those bits clear. `JVM_PLATFORM=x86-64-linux` packages the same layout with a Linux runtime, so that `scripts/smoke-test-release.sh` can test the launchers and layout on Linux; it isn't a release asset.

The launchers and jars are unsigned, like the other assets, and nothing is notarized by this project. The runtime's native files keep the code signatures that Eclipse Adoptium gave them, under the Eclipse Foundation's Developer ID; jlink copies them unchanged.

## How the workflow works

The workflow runs for every pushed tag that starts with `v`. See [Dry runs](#dry-runs) for manual runs, pull-request triggers, and dry runs after a merge to `main`.

1. **Check version.** For a tag, [`scripts/check-release.sh`](../scripts/check-release.sh) requires the tag to be `v` followed by `VERSION`, `VERSION` to be a semantic version, and `CHANGELOG.md` to have a `## [<version>]` section.
2. **Build, test, and package**, on `ubuntu-24.04` (Linux x86-64) and on `macos-15` (Apple Silicon, under Rosetta 2), from the selected commit with submodules. Each runs `make test` as CI does, except in a pull request's [dry run](#dry-runs) or one after a merge, then [`scripts/package-release.sh`](../scripts/package-release.sh), which refuses a modified checkout or a Virgil checkout other than the pinned one, builds in a new directory, and writes the archive and its manifest. [`test/release/run.sh --archive <archive>`](../test/release/run.sh) then checks the release scripts and bundle integrity and invokes [`scripts/smoke-test-release.sh`](../scripts/smoke-test-release.sh), which extracts the archive in a new temporary directory and runs it there with an empty environment: it checks the files against the manifest, runs `--version`, runs `analyze` on a two-file program both directly and through a symlink, and checks semantic-error reporting directly. It also moves the install to a path with spaces, makes the library read-only, and drives diagnostics, hover, and a definition into bundled `lib/util` through the symlink with no client root or `VIRGIL_LOC`, then opens an `x86-64-linux` target project the same way: no diagnostics, a hover with the target's `Pointer` type, and a definition into the bundled `rt/native/RiRuntime.v3`. Because the build is deterministic, the job also compares the packaged executables byte for byte with this job's build; [Dry runs](#dry-runs) explains why those dry runs rely on CI for `make test` coverage.

   Beside them, **JVM package**, in the reusable [`package-jvm.yml`](../.github/workflows/package-jvm.yml) workflow, packages the [JVM build](#the-jvm-build-for-apple-silicon) on `ubuntu-24.04` with `V3C_TARGET=jvm scripts/package-release.sh`, and checks the archive with `scripts/check-release.sh --archive` and the runtime's source archive with `--runtime-source`. Then **Test the JVM archive** runs on `macos-15` with Rosetta 2 installed; [`test/jvm/native.py`](../test/jvm/native.py) `host` requires an arm64 machine and an untranslated runner process, and reports Rosetta's presence and the status of `arch -x86_64 /usr/bin/true`. The job builds the [JVM target](development.md#the-jvm-target) with `VIRGIL_V3C` forcing the pinned `jar` Aeneas on the pinned Temurin JDK. It fails if `-print-compiler` selects another compiler, runs `make V3C_TARGET=jvm test` and `make V3C_TARGET=jvm test-jvm` except in a pull request's dry run or one after a merge, and compares its jars byte for byte with the archive's. It then runs `test/release/run.sh --archive` on the archive, and the JVM smoke test, `test/jvm/smoke.py`, on the extracted archive with only `/usr/bin:/bin` on `PATH`. During the build and each of these test steps, `native.py run` rejects translation in every observed descendant and checks that every Java process runs the expected arm64 `java`: the pinned JDK's for the build and tests and the bundled runtime's for the archive. Sampling can miss processes that end between samples. The checksum job needs this job too.
3. **Package and check** (`<target>`), the `package` matrix job in the reusable [`package-vsix.yml`](../.github/workflows/package-vsix.yml) workflow after the native build jobs and JVM package job. `scripts/package-vsix.py` stages each archive's runtime files, with no rebuild, then runs `npm run package -- --target linux-x64|darwin-arm64|darwin-x64` (which passes `--pre-release` to `vsce` if and only if `clients/vscode/package.json` has `"preview": true`). The darwin-arm64 and darwin-x64 targets use the same Intel archive, and darwin-arm64-jvm uses the JVM archive, packaged with VS Code's `darwin-arm64` target. The universal package has no server. [`scripts/check-vsix.py`](../scripts/check-vsix.py) verifies canonical ZIP paths (`extension/` may be a directory entry, but a file named `extension` would block unpacking), extension identity, the same `main` entry point as the source `package.json`, runtime dependencies and exclusions, target and preview/prerelease metadata, notices, permissions, and exact byte equality of every bundled file with the archive, including its library and manifest. Each job records a SHA-256 before testing. The Linux package runs the installed [Extension Host test](../clients/vscode/README.md#extension-host-test) without an external server or root; the universal package runs with the Linux archive's external server. The job verifies the digest again before uploading `vsix-<target>`, containing the VSIX and producer digest.
4. **Editor tests**, the jobs of [`editor-test-suites.yml`](../.github/workflows/editor-test-suites.yml), which the weekly [editor tests workflow](../.github/workflows/editor-tests.yml) also runs, after the extension job. They test this run's archives and VSIX, without building the server or packaging the VSIX again: the [LazyVim test](../test/e2e/lazyvim/README.md#ci) on the Linux archive on `ubuntu-24.04`, with Neovim 0.11.6 and 0.12.6, each checked against its pinned SHA-256, and on the darwin archive on `macos-15`, with Neovim 0.12.6, also checked against its pinned SHA-256; the [Extension Host test](../clients/vscode/README.md#extension-host-test) on `macos-15`, with the `darwin-arm64` VSIX and its bundled server; the LazyVim test on the JVM archive, with the same Neovim, and the Extension Host test on the `darwin-arm64-jvm` VSIX, on `macos-15` with Rosetta 2 installed, each requiring an untranslated arm64 runner, rejecting translation in every observed descendant, and checking that every Java process runs the bundled runtime's arm64 `java`, as the JVM test job does; and the [Remote-SSH test](../clients/vscode/README.md#remote-ssh-test) on `ubuntu-24.04`, three times, with the `linux-x64` VSIX installed on the host and no external server uploaded or configured. A [clean install test](#clean-install-test) also follows the README commands in a fresh Ubuntu container as a non-root user, without a repository or Virgil checkout. Each VS Code job first checks the VSIX against the SHA-256 that the extension job recorded. The LazyVim test's one expected failure, the warning that noice.nvim drops, must still fail ([expected results](../test/e2e/lazyvim/README.md#expected-results)).

   While the JVM build is a preview, the release workflow runs the two advisory JVM editor jobs in a separate **Editor tests, JVM preview** call. A third call, **Editor tests, minimum VS Code**, runs one more advisory job, `vscode-vsix-linux-minimum`: the Extension Host test on `ubuntu-24.04` with the `linux-x64` VSIX and its bundled server, in the oldest VS Code that the extension's `engines.vscode` accepts, 1.91.0 ([`--minimum-vscode`](../clients/vscode/README.md#extension-host-test)). The checksum and publish jobs depend on the required **Editor tests** call. GitHub reports a failure of a JVM editor job or of the minimum VS Code job on the job, and the release run can still succeed when the required jobs pass. Check the minimum VS Code job in the `main` dry run before tagging, since the tag's run publishes without waiting for it: a failure there means that the extension, or its test, doesn't work in the VS Code that the [compatibility table](compatibility.md#editors) gives as the minimum. Checksum verification and publication can proceed as soon as their requirements pass. The weekly workflow runs every editor job in one call, where any failure fails the run.

   The LazyVim, Extension Host, and Remote-SSH jobs also write each run's [result stream](../test/e2e/RESULTS.md), `lazyvim.jsonl`, `vscode.jsonl`, or `remote-ssh.jsonl`, into the artifact with their logs, and a following step prints the [validator](../test/e2e/RESULTS.md#validating-a-stream)'s verdict on it. That step fails the job when the stream is missing or invalid, even if the test passed, because a run without valid evidence isn't a pass; for a valid stream of a run that didn't pass, it only repeats the test's failure. A pushed tag's run records the purpose `release` and the tag's version; every other run, a dry run or the weekly run, records `development` and no release. With a stream, the test passes only when its run passes, so a run whose checks passed still fails the job if the stream has `issues`, such as a malformed or missing observation, if provenance or a fact couldn't be obtained, or if its cleanup wasn't verified.

   The [upgrade and rollback rehearsal job](#in-the-release-workflow) also runs after packaging, alongside the editor tests.
5. **Write and verify SHA256SUMS** over every file the build and extension jobs produced and the JVM runtime's source archive, after checking that the VSIX still has the SHA-256 recorded when it was packaged, so the attached VSIX is byte for byte the tested one, and that the source archive is the pinned one, with `scripts/check-release.sh --runtime-source`. It then writes the release notes with [`scripts/release-notes.py`](../scripts/release-notes.py): the version's `CHANGELOG.md` section, the archives, the JVM runtime's source archive, the VSIX with the extension version recorded in its `extension/package.json`, and the server and Virgil revisions. GitHub doesn't resolve relative links in a release, so the script rewrites the section's repository links, such as `[Hover](docs/architecture.md#hover)`, to `<server>/<repository>/blob/<ref>/<path>`, using exactly the repository URL and ref of the Downloads links: the manifests' tag when present, otherwise the source revision. Fragments are preserved but aren't checked; a fragment alone links to `CHANGELOG.md`. It doesn't parse Markdown: it treats every `](` as the start of a link target, even in a code span or after a backslash escape, rewrites a plain repository target, and keeps a target with a URI scheme. It fails on any other text after `](`, such as a title, angle brackets, whitespace, or parentheses; on any `]:`, which every reference link definition holds; on any HTML tag with an attribute, whatever the attribute, since a URL reaches an HTML element only through one, even in a code span, so write `a < b` rather than `a<b c`; on a target outside the repository or a root-relative or protocol-relative one; and on a missing file, so a dry run catches broken `CHANGELOG.md` links before the tag. The notes script reports unreadable, non-UTF-8, malformed, or incomplete build manifests as errors naming the file and problem; missing and invalid fields are reported together for each manifest. It validates the types of the fields it reads, and requires their strings and the VSIX's name, publisher, and version to be non-empty and encodable as UTF-8. It also fails if the manifests disagree about the version, tag, or revisions, if a JVM manifest's platform or runtime source archive is missing or that archive isn't among the assets, or if the assets do not contain exactly the four platform VSIX files, `darwin-arm64-jvm` among them, and the universal VSIX with a shared extension identity and version. Before the notes, [`scripts/release-assets.sh`](../scripts/release-assets.sh) checks that the assets directory holds exactly the files a release attaches: the three archives and their manifests, the five VSIX files, the JVM runtime's source archive under the name that `scripts/jvm-runtime.json` pins, and `SHA256SUMS`. A dry run therefore fails when a target is added or removed without updating the script.
6. **Publish release**, only for a pushed tag. It verifies `SHA256SUMS` again, checks the JVM runtime's source archive again with `scripts/check-release.sh --runtime-source`, refuses to continue if the tag already has a release, checks the asset set again with `scripts/release-assets.sh`, and attests exactly those files with [`actions/attest`](https://github.com/actions/attest), pinned by commit. Only then does it create the release with all assets and the notes (passing `--prerelease` when `scripts/check-release.sh --is-prerelease` reports `true`), so a failed check or attestation stops the release before anything is published.

Only the publish job can write to the repository (`contents: write`) or mint attestations (`id-token: write`, `attestations: write`); the others can only read. It uses the job's `GITHUB_TOKEN`, with no protected environment configured. Publishing requires the build, JVM package, JVM archive test (`test-jvm`), extension packaging and checks, required editor tests, upgrade and rollback rehearsal, and checksum jobs to pass. CI's JVM jobs are advisory checks ([CI policy](compatibility.md#host-platforms)).

Unlike the server's executables, a VSIX isn't reproducible: its zip entries record when it was packaged, so two packages of the same commit differ. The release workflow therefore tests and attaches each original file, rather than comparing a fresh package with a tested one.

## Clean install test

The reusable editor workflow runs `clean-install-linux` on release dry runs, tags, and the weekly editor run. A separate runner job builds a small [standalone bundle](../test/e2e/clean-install/run.py) containing the three install READMEs, the two public Neovim configs, the existing LazyVim plugin lock, and the drivers. The test job uses `container: ubuntu:24.04`, installs prerequisites explicitly, creates a non-root user with an empty home, and never checks out this repository or Virgil. Each editor gets its own fresh home and profile. The fixture is written by the driver inside that home, rather than copied from this repository.

The test extracts the shell fences immediately after `<!-- clean-install: NAME -->` comments and executes them in README order for each installation path. Missing, duplicated, reordered, or malformed marked steps fail before installation; a failed command names the README step in `run.log`. Neovim and LazyVim install the archive; VS Code initially installs only the Linux platform VSIX, with no server on `PATH` and no path setting. For its later explicit-root check, VS Code also installs the archive to supply an alternative library. All installations follow the marked commands. Plain Neovim downloads `virgil_lsp.lua` into `${XDG_CONFIG_HOME:-$HOME/.config}/nvim/plugin/`, which Neovim loads at startup after the init file without creating or changing `init.lua` or `init.vim`. `noloadplugins`, `--noplugin`, and `--clean` skip that automatic loading. The download uses a neighboring `.part` file and moves it into place only on success; Neovim does not source `.part` files. Drivers only observe the installed clients: each checks a string-to-int diagnostic, a definition into `lib/util/StringBuilder.v3`, and a hover naming its class, first with no client root or `VIRGIL_LOC`, then after the README's explicit-root command and an editor restart. The explicit root selects the installed library; no separate Virgil checkout is needed.

Only these README-documented substitutions are made:

| README example | Test value |
| --- | --- |
| `server_version` and the version in both root paths | The caller's `version` input |
| `extension_version` | The version in the Linux VSIX filename |
| `download_url`, the release asset location | An ephemeral localhost HTTP directory containing the caller's archive and VSIX |
| `config_url`, the raw source download location | The same HTTP server's `editors/nvim` directory from the source bundle |

The driver reads these example values from the marked blocks, checks their expected assignment and path shapes, and requires the server version to agree across the install command, both root paths, and both `config_url` tags. `make test` also requires the server examples and config tags to match `VERSION`, and the extension examples to match `clients/vscode/package.json`, including this page's Installing and Verifying a download sections. It runs the README blocks in plain Bash without `errexit` to check that failed or missing checksums prevent installation, and checks Neovim init-file preservation and repeat installs in temporary homes. The standalone editor run keeps `errexit` enabled to catch failing README commands. A release preparation must update the examples together, so the test can use the bundled configs before the new tag exists.

The final release `SHA256SUMS` is written after the editor tests, so it is not available yet. Each caller records its archive's SHA-256 immediately after packaging in `checksum-<target>`. The test builds a two-file `SHA256SUMS` from that recorded Linux digest and the Linux VSIX producer digest in `vsix-linux-x64/linux-x64.sha256`, before serving the files. The README's download and checksum commands then verify the received bytes against those producer expectations. This tests the user's verification procedure without pretending to download a published release or deriving the expectation from the downloaded copy.

Named prerequisites are `curl`, `tar`, checksum tools, VS Code with `code` on PATH, Neovim 0.11+, and an existing LazyVim starter with its prerequisites. The [prerequisite script](../test/e2e/clean-install/prerequisites.sh) installs Neovim 0.11.6, VS Code 1.142.0, system libraries, Xvfb, Git, a C compiler, Python, and Node explicitly. It installs the LazyVim starter and plugin versions pinned by the full editor suite before running the LazyVim README step. Xvfb and the small Extension Host test extension are test infrastructure; they do not configure the Virgil extension. The test disables Chromium's sandbox for the container. It requires a JSON receipt from every editor session before reporting success, and keeps those receipts, command logs, generated shell scripts, editor logs, and checksum expectations in the `clean-install-linux` artifact for 30 days, including on failure.

This is an installation check, not the full editor behavior suite or a manual UI check. It covers Linux x86-64 only. For the README's unmarked macOS install block, `make test` checks only that its version matches `VERSION`. Hosted macOS runners do not provide a fresh Linux-style container, and creating and driving a clean macOS user would require separate login/session machinery; the existing macOS archive and editor tests still run, but do not provide this clean-install guarantee. Remote installs, upgrades, shell startup files, and a root outside the shipped library are not checked here; the [upgrade and rollback rehearsal](#upgrade-and-rollback-rehearsal) checks an upgrade and a rollback on Linux. This job has no result-event IDs yet, so its evidence stays in its workflow logs and artifact rather than the historical manual results or the result-stream contract.

To reproduce without a container, package an archive and VSIX as above, record their digests when produced, and create the standalone bundle with `run.py bundle <directory>`. Use the bundled `run.py run --help` to see the required arguments, then execute `run.py run` from a directory outside the checkout with an empty HOME and a minimal PATH containing the named prerequisites. Use a new `--out` directory each time. `bundle` is the only operation that reads the checkout; `run` reads only that bundle and the supplied release assets.

## Upgrade and rollback rehearsal

[`test/e2e/upgrade/run.py`](../test/e2e/upgrade/run.py) rehearses the [documented upgrade and rollback](#installing) on Linux x86-64. In one temporary installation, it installs a published release, upgrades to a newer release or untagged build, and rolls back to the published release. See [In the release workflow](#in-the-release-workflow) or [Running it by hand](#running-it-by-hand).

Each phase has two parts, run in order, and the rehearsal stops at the first failure:

- **Archive.** In a temporary home, the first phase extracts the older archive into `~/.local/opt` and links `~/.local/bin/virgil-lsp` to it with `ln -sf`, as [Installing](#installing) does. The upgrade extracts the newer archive beside it and retargets the same symlink; the rollback retargets it to the older directory again, without extracting anything. Rollback fails if the original directory is missing or has been replaced by a symlink. Each phase runs `virgil-lsp --version` through the symlink on `PATH` and requires its exact output: the version, the release tag as the source revision (for an untagged build, its `git describe` name), and the manifest's Virgil revision. It starts the server through the symlink over stdio, with no `VIRGIL_LOC` and no client root, and checks a string-to-int diagnostic, a definition in the bundled `lib/util/StringBuilder.v3`, and hover on `StringBuilder`. It requires the server's worker process and its logged Virgil root to be the ones beside the symlink's target, then shuts the server down and requires it to exit with status 0 and leave nothing running in its process group. Last, it checks the selected installation against its `manifest.json`, and that every installation it extracted, the previous one included, is unchanged since it was extracted.
- **VS Code.** One isolated VS Code profile, a user data directory and an extensions directory, serves all three phases. Each phase installs its linux-x64 VSIX with `code --install-extension`, the rollback with `--force`, then starts a new VS Code, and so a new Extension Host, on the project. An Extension Host test only observes; it registers no server and changes no setting. It requires exactly one Virgil extension, of the phase's version and from that version's directory; no `virgil.server.path`, `virgil.virgilRoot`, `VIRGIL_LOC`, or `virgil-lsp` on `PATH`; the bundled server's exact `--version`; the same diagnostic, a definition in the bundled library, and hover; and the output channel's bundled server selection, start, running server version, and bundled Virgil root. The driver then requires that no bundled server or worker outlives VS Code. Without `--force`, VS Code 1.142.0 refuses the older VSIX but exits with status 0 and leaves the newer extension active, so only the version checks show that the rollback didn't happen.

The checks use features supported by both releases in the [recorded rehearsal](manual-testing.md#upgrade-and-rollback-rehearsals); they do not assert features introduced afterward, such as hover documentation.

### In the release workflow

The **Upgrade and rollback rehearsal** job, `upgrade-rehearsal`, runs on `ubuntu-24.04` for releases and [dry runs](#dry-runs) whose selected workflow includes the job. It upgrades from the previous release to the run's Linux archive and `linux-x64` VSIX and rolls back to the previous release. The previous release is the most recently published release, prerelease or not, whose tag isn't `v` followed by the run's version: the job fetches all pages of the repository's releases with `gh api`, leaves out drafts, picks the latest `published_at`, and logs the tag it chose. A dry run on `main` after a release, whose `VERSION` is still that release's, therefore rehearses from the release before it. If there is no such release, the job fails. The job downloads that release's Linux archive, `linux-x64` VSIX, and `SHA256SUMS` with `gh release download`. It takes this run's archive from `archive-x86-64-linux` and VSIX from `vsix-linux-x64`, checks both against the SHA-256s that their jobs recorded, and writes a `SHA256SUMS` for the two, since the checksum job comes later. It installs the client dependencies with `npm ci` and the Extension Host test's VS Code, then runs the driver under `xvfb-run -a`. The Linux build job records the source revision that its archive's `virgil-lsp --version` reports, and the job passes it to the driver with `--to-revision`, so a tag pushed while the run is in progress can't change the revision that the rehearsal expects.

Once the rehearsal command runs, the `upgrade-rehearsal-attempt-<n>` artifact holds its output in `run.log`, where `<n>` is the run's attempt. The artifact also includes any files the driver writes to `logs/`, including [its receipt](#running-it-by-hand) at `logs/receipt.json` if setup succeeds. A failure before the rehearsal command starts leaves its output in the job log. Available artifact evidence is kept for 30 days, including when the job fails. The checksum and publish jobs require this job to pass.

### Running it by hand

It needs Linux x86-64, the [development guide's Python prerequisite](development.md#prerequisites), the [client setup's Node.js and npm prerequisites](../clients/vscode/README.md#setup), `tar`, the `clients/vscode` dependencies from `npm ci`, and the pinned VS Code in `clients/vscode/.vscode-test`, where the [Extension Host test](../clients/vscode/README.md#extension-host-test) downloads it on its first run, or another VS Code given with `--vscode <executable>`. Without a display, run it under `xvfb-run -a`. Keep `TMPDIR` short: VS Code listens on a socket under it, and Linux refuses a socket path longer than 107 bytes, so VS Code exits with status 1 and the VS Code part fails. The driver downloads and builds nothing. Download each release's Linux archive, linux-x64 VSIX, and `SHA256SUMS` into a directory of its own, and verify them:

```sh
for tag in v0.1.0-alpha.4 v0.1.0-alpha.5; do
  gh release download "$tag" --repo SaltedTan/virgil-language-server --dir "assets/$tag" \
    --pattern 'virgil-lsp-*-x86-64-linux.tar.gz' --pattern 'virgil-lsp-vscode-*-linux-x64.vsix' --pattern SHA256SUMS
  (cd "assets/$tag" && sha256sum --check --ignore-missing SHA256SUMS)
done
```

Each package prints `OK`. Then, from the repository root, run:

```sh
xvfb-run -a python3 test/e2e/upgrade/run.py --from-assets assets/v0.1.0-alpha.4 \
  --to-assets assets/v0.1.0-alpha.5 --logs upgrade-logs
```

Before it runs anything, the driver checks both directories. Each must hold exactly those three files, and `SHA256SUMS` must have a line for each package with its SHA-256. The archive's manifest must give the version in its file name, the `x86-64-linux` target, and a clean build. The version may be any that `scripts/check-release.sh` accepts, including SemVer build metadata such as `0.1.0-alpha.9+linux.5`. The manifest's `tag` must match that version's release tag. Only `--to-assets` also accepts `tag: null` for an untagged build. The archive's `virgil-lsp` and `virgil-lsp-worker` must have the manifest's SHA-256s. The VSIX's identity and server target must be those of the extension's linux-x64 package, of the version in its file name, and it must bundle the archive's own manifest, and executables with the same contents as the archive's. The driver reads these from the packages without extracting or running anything; whether the server finds its worker and library in their places is for the rehearsal itself to show. For an untagged build, the driver expects `--version` to report the source revision given by `git --no-replace-objects describe --always --abbrev=12` on the manifest's commit. The checkout must have that commit and the tags visible to Git when the archive was built. `--to-revision <revision>` gives instead the source revision that the `--to-assets` build reported, and the driver then describes nothing; for a tagged build it must be the manifest's tag. `--to-assets` must have a newer server and a newer extension than `--from-assets`; versions that differ only in build metadata are refused, as neither is newer. The driver then creates its temporary installation and profile under `TMPDIR`, and removes them at the end, whether the rehearsal passed or failed. It runs each server and VS Code in a process group of its own, and stops only those.

`--logs` takes a new or empty directory. After setup succeeds, the driver writes `receipt.json` before the first phase and updates it as the rehearsal proceeds. The directory also holds each phase's server log, `--version` output, VS Code helper output, and VS Code logs as they become available. The receipt identifies the driver's commit and the editor's version and commit. For each asset set it gives the directory, package names and SHA-256s, server and extension versions, tag (which may be `null` for the destination), and source and Virgil revisions. It records each phase's archive and VS Code results, with their checks or the first error. A missing or invalid definition line in the server's reply fails the archive check and leaves later checks marked `not run`. If Ctrl-C, SIGTERM, or SIGHUP interrupts a running check, that check cleans up, the receipt marks it and the result as `interrupted`, and the driver exits with 128 plus the signal's number. The rehearsal records automated observations in its own format outside the [editor evidence contract](../test/e2e/RESULTS.md#result-events). `--rollback-without-force` installs the rollback VSIX without `--force`, to show that the rehearsal then fails.

The rehearsal covers only Linux x86-64, the archive's symlink layout, and VSIX files installed from disk into one local VS Code profile. It doesn't cover macOS, Remote-SSH, WSL, the Neovim and LazyVim configurations, or updates through the Visual Studio Marketplace. [Results](manual-testing.md#upgrade-and-rollback-rehearsals) records its runs.

## Making a release

The [v1.0 readiness ledger](v1-readiness.md) is the v1.0 release gate. It lists evidence for each clause, such as the candidate's tolerance scorecard, release workflow run, and upgrade and rollback rehearsal. Before tagging v1.0, confirm that the candidate meets the ledger's requirements. Releases before v1.0 follow the steps below without needing the ledger.

1. Choose the version. Before v1.0 it is a prerelease such as `0.1.0-alpha.1`; raise `N` for each further alpha of the same version.
2. On a branch, prepare the release in one pull request:
   - Set `VERSION` to the version.
   - In `CHANGELOG.md`, move the entries under `## [Unreleased]` into a new section, `## [0.1.0-alpha.1] - YYYY-MM-DD`, and leave an empty `## [Unreleased]` above it. The new section becomes the release notes.
   - Set the VS Code extension's version above the previous release's so the [rehearsal](#in-the-release-workflow) can upgrade the VSIX. To bump it, run `npm version --no-git-tag-version <x.y.z>` in `clients/vscode`. This updates both `package.json` and `package-lock.json` ([versions](../clients/vscode/README.md#versions)), and move any entries under `## [Unreleased]` in [clients/vscode/CHANGELOG.md](../clients/vscode/CHANGELOG.md) into the new version's section.
   - Update the install examples in [README.md](../README.md#editor-setup), including its unmarked macOS block, [clients/vscode/README.md](../clients/vscode/README.md#installing-from-a-vsix), and [editors/nvim/README.md](../editors/nvim/README.md), and this page's [Installing](#installing) and [Verifying a download](#verifying-a-download) examples. Keep the procedures in sync: server versions, both explicit root paths, and both `config_url` tags must use `VERSION`; extension versions must use the extension's version. `make test` checks these values.
   - In [docs/compatibility.md](compatibility.md), add a row for the version to the Virgil revision table, and update the extension compatibility table if needed.
   - Review compatibility as the [support policy](compatibility.md#support-policy) says. The new row's revision must agree with `virgil-lsp --version`, the `vendor/virgil` gitlink, `THIRD_PARTY_NOTICES.md`, and the reviewed corpus's `virgil_source_revision` in `test/benchmarks/corpus.json`; the dry run's manifests (`virgilRevision` and `library.revision`), bundled `virgil/REVISION`, and release notes must give the same revision. `CHANGELOG.md` must announce a new pin, a changed language option, a higher editor minimum, which may come in a minor release, and any change to the public command line, initialization options, client settings, or advertised capabilities. If the pin moved since the last release, check that its pull request ran `make clean test`, the corpus regeneration, and the short benchmark ([updating the pin](../CONTRIBUTING.md#updating-the-pinned-virgil-revision)).
   - A preparation pull request that also changes a dependency, including the `vendor/virgil` pin or npm dependencies, a workflow, or a suite-wide test setting needs the maintainer's own merge ([pull requests](../CONTRIBUTING.md#pull-requests)).
   - Update [docs/known-limitations.md](known-limitations.md). [Dry-run](#dry-runs) the workflow on the branch. Check that the required jobs passed, including checksum verification and the Remote-SSH test that each release needs ([VS Code](manual-testing.md#vs-code)). A release needs automated evidence only ([release gate](../test/e2e/RESULTS.md#the-release-gate)). Manual checks with its archives and VSIX are optional; follow the [manual procedure](manual-testing.md#procedure) and add any to the [results](manual-testing.md#results).
3. Merge the pull request, then [dry-run](#dry-runs) `release.yml` on `main` by hand. A dry run after a merge, whose event is `push`, only builds, so it isn't this run. Confirm the completed run's head SHA matches the intended candidate's full commit SHA and check the individual required job results, including **Write and verify SHA256SUMS**. All required jobs must pass. Read that run's release notes and manifests and check the VSIX's version.
4. Set `candidate_sha` to the full SHA verified in step 3. Tag that commit with an annotated tag, so that `--version` reports the tag as the source revision, and push the tag:

   ```sh
   git fetch origin main &&
   git tag -a v0.1.0-alpha.1 -m "virgil-lsp 0.1.0-alpha.1" "${candidate_sha:?Set candidate_sha to the verified full SHA}" &&
   git push origin v0.1.0-alpha.1
   ```

5. Follow the run under **Actions**, then open the release and check its assets, notes, and checksums as described in [Verifying a download](#verifying-a-download).

`VERSION` keeps the released version until the next release's preparation pull request. Builds from later commits report the same version, and `--version` tells them apart by their source revision (`v0.1.0-alpha.1-3-g…`).

## When a job fails

Build and checksum failures leave at most a pushed tag behind. A publication failure may also leave a draft release, as described below.

- **Check version** failed: the tag doesn't match `VERSION`, or `CHANGELOG.md` lacks the section. Delete the tag (`git push origin --delete <tag>` and `git tag -d <tag>`), fix `main` through a pull request, and repeat the `main` dry run and tagging steps.
- A code, script, or workflow failure caused a required job to fail or skip: delete the tag the same way, fix `main`, and repeat the `main` dry run and tagging steps. For the Extension Host test's failure output and log artifacts, see the [Extension Host test](../clients/vscode/README.md#extension-host-test). Each editor test job keeps its results and logs as an artifact ([Dry runs](#dry-runs)); the Remote-SSH test ends with `RESULT: INFRA` when it failed for a reason outside the repository, such as a download or its SSH server. See [where the rehearsal records its evidence](#in-the-release-workflow). If a phase failed, its receipt names the phase and part that failed and the first error.
- A job failed for a reason outside the repository, such as a runner or network failure: use **Re-run failed jobs** on the run. The re-run uses the same commit.
- **Publish release** failed while uploading: `gh release create` uploads assets to a draft release and publishes it only after every upload succeeds. Delete the leftover draft under **Releases**, then re-run the failed job.
- **Publish release** reports that the tag already has a release: the workflow never replaces one. Once a release is published, people may have downloaded it, so publish a fix as a new version rather than replacing it. If a release must be withdrawn, delete it on GitHub and say why in the next release's notes.

## Publishing to the VS Code Marketplace

[`.github/workflows/publish-marketplace.yml`](../.github/workflows/publish-marketplace.yml) publishes the four Marketplace-compatible VSIX files (`linux-x64`, `darwin-arm64`, `darwin-x64`, and `universal`) from an already-published, attested GitHub release to the Visual Studio Marketplace using OIDC trusted publishing (`vsce publish --oidc` from the pinned `@vscode/vsce` 4.1.1). It never builds or repackages VSIXs, never runs on pull requests or branch pushes, and never uses a permanent PAT. The `darwin-arm64-jvm` VSIX has no separate Marketplace target platform and stays on GitHub Releases only.

### One-time maintainer setup

Complete these steps outside the repository before the first live publish:

1. **Create the publisher:** Sign in at `https://marketplace.visualstudio.com/manage`, create publisher `virgil-language-server` (keeping an explicit unofficial description with no implied affiliation with the Virgil compiler authors), and configure account recovery access on the owning Microsoft account. Reserve the same namespace on Open VSX when setting up [#352](https://github.com/SaltedTan/virgil-language-server/issues/352).
2. **Create the protected GitHub environment:** In repository **Settings → Environments**, create `vscode-marketplace`, require maintainer approval before deployment, and restrict deployments to the `main` branch. Store no Marketplace PAT secrets in the repository or environment.
3. **Register the Trusted Publishing policy:** Under publisher `virgil-language-server`'s **Trusted Publishing** settings on `marketplace.visualstudio.com/manage`, add a policy for:
   - **Repository Owner:** `SaltedTan`
   - **Repository:** `virgil-language-server`
   - **Workflow:** `publish-marketplace.yml`
   - **Environment:** `vscode-marketplace`

A Marketplace verified-publisher badge is optional future work once the publisher meets Microsoft's domain-verification and six-month history prerequisites.

### Running a publish or dry run

After `release.yml` publishes a GitHub release (for example, `v1.3.1`), verify the release assets and publish plan first with a dry run:

```sh
gh workflow run publish-marketplace.yml --ref main -f tag=v1.3.1 -f dry_run=true
```

Dry runs execute in a separate job without the `vscode-marketplace` environment or `id-token: write`, so they never mint OIDC credentials or contact Marketplace publish endpoints. Both dry-run and live jobs download `SHA256SUMS` and the four Marketplace VSIXs from the published GitHub release, verify every file's `release.yml` attestation with `gh attestation verify`, and run [`scripts/publish-marketplace.py`](../scripts/publish-marketplace.py) to check `SHA256SUMS`, manifest fields, bundled server markers (refusing `backend: "jvm"`), and bundled documentation (`readme.md`, `changelog.md`, `LICENSE.txt`, `THIRD_PARTY_NOTICES.md`, `PRIVACY.md`).

To publish for real:

```sh
gh workflow run publish-marketplace.yml --ref main -f tag=v1.3.1
```

Approve the `vscode-marketplace` environment deployment in GitHub Actions. The script refuses to run if `VSCE_PAT` is set in the environment, publishes each missing target via `vsce publish --oidc --packagePath <vsix>` (adding `--pre-release` when the VSIX carries `Microsoft.VisualStudio.Code.PreRelease`), and polls `vsce show --json` to confirm all four target listings (`linux-x64`, `darwin-arm64`, `darwin-x64`, and universal) appear at the expected version and pre-release state. Because Marketplace may sign or transform served VSIX archives, post-publish verification checks published version, target platform, and pre-release metadata rather than comparing served bytes against uploaded bytes.

### Recovering from a partial publication

If Marketplace rejects or drops one target partway through a run, the script exits non-zero and prints which targets were already present, which were published in that run, and which were not yet attempted. Fix any transient external failure and re-run `publish-marketplace.yml` for the same tag: `scripts/publish-marketplace.py` queries the Marketplace listing first, skips every target already published with matching version and pre-release metadata, and publishes only the missing targets without overwriting or repackaging.

If a target already exists on Marketplace with conflicting metadata (such as a mismatched pre-release flag), the script refuses without overwriting. Never replace a published version's contents; bump the extension version and publish a new release instead.

## Publishing to Open VSX

[`.github/workflows/publish-openvsx.yml`](../.github/workflows/publish-openvsx.yml) publishes the same four tested VSIX files (`linux-x64`, `darwin-arm64`, `darwin-x64`, and `universal`) from an already-published, attested GitHub release to the Open VSX Registry using OIDC trusted publishing (`ovsx publish --trusted-publishing` from the pinned `ovsx` 1.5.1 in `clients/vscode/package-lock.json`). Like the Marketplace workflow, it never repackages VSIXs, never runs on pull requests or branch pushes, refuses `OVSX_PAT` in the environment (which would override OIDC), and leaves `darwin-arm64-jvm` on GitHub Releases only.

### One-time maintainer setup and bootstrap

Open VSX requires an existing extension and verified namespace ownership before a Trusted Publisher can be registered:

1. **Create account and sign Publisher Agreement:** Sign in at `https://open-vsx.org` with an Eclipse Foundation account linked to GitHub (confirm recovery access), and sign the Eclipse Publisher Agreement under **User Settings**.
2. **Create namespace and claim ownership:** Generate a short-lived Access Token on `https://open-vsx.org/user-settings/tokens`, run `(cd clients/vscode && npx ovsx create-namespace virgil-language-server -p "<token>")`, and claim verified namespace ownership for `virgil-language-server` (retaining the explicit unofficial identity).
3. **Bootstrap the initial version once:** Download the verified `SHA256SUMS` and four standard VSIXs of the initial release from GitHub Releases, verify their `release.yml` attestations and checksums, and publish those four VSIX files once locally with the short-lived bootstrap token (`npx ovsx publish -p "<token>" <vsix>` for `linux-x64`, `darwin-arm64`, `darwin-x64`, and `universal`).
4. **Create the protected GitHub environment:** In repository **Settings → Environments**, create `open-vsx`, enable **Required reviewers** (maintainer), restrict deployments to `main`, and store **no** `OVSX_PAT` secrets.
5. **Register the Trusted Publisher and revoke the bootstrap token:** On `open-vsx.org`, once namespace ownership is active and the initial version exists, register a GitHub Actions Trusted Publisher for namespace `virgil-language-server`, extension `virgil-lsp-vscode`, repository `SaltedTan/virgil-language-server`, workflow `publish-openvsx.yml`, and environment `open-vsx`. Then revoke and delete the temporary bootstrap token.

### Running an Open VSX publish or dry run

After `release.yml` publishes a GitHub release (for example, `v1.3.2`), verify assets and plan first with a dry run (which runs without the `open-vsx` environment or `id-token: write`):

```sh
gh workflow run publish-openvsx.yml --ref main -f tag=v1.3.2 -f dry_run=true
```

To publish via OIDC trusted publishing:

```sh
gh workflow run publish-openvsx.yml --ref main -f tag=v1.3.2
```

Approve the `open-vsx` environment deployment in GitHub Actions. [`scripts/publish-openvsx.py`](../scripts/publish-openvsx.py) checks `SHA256SUMS`, VSIX manifests, bundled server markers, and bundled docs, queries `https://open-vsx.org/api/virgil-language-server/virgil-lsp-vscode/<target>/<version>` for each target, skips targets already published with matching `preRelease` metadata, refuses conflicts without overwriting, publishes only missing targets via `ovsx publish --trusted-publishing <vsix>` (leaving target and pre-release detection to the VSIX manifest), and verifies all four target listings afterward.

### Recovering from a partial Open VSX publication

If Open VSX fails partway through publishing the four targets, fix any transient external error and re-run `publish-openvsx.yml` for the same tag. The script skips already-published matching targets and publishes only the missing ones without overwriting. If a target already exists with conflicting metadata, bump the extension version and cut a new release instead.

## Dry runs

To try the whole release path without publishing, run the workflow by hand on a branch:

```sh
gh workflow run release.yml --ref main
gh run watch    # choose the new Release run
```

A dry run uses the workflow at the selected ref. It packages and smoke-tests the three archives, packages and tests the VSIX, runs the editor tests, and writes and verifies `SHA256SUMS` without publishing. If that workflow includes the [upgrade and rollback rehearsal](#in-the-release-workflow), it also rehearses the upgrade and rollback on the Linux archive and VSIX. In a pull request's dry run and one after a merge to `main`, the build jobs and JVM test job only build, and skip their Neovim installs, because CI runs `make test` on the same tree with the same runner images. The [JVM lanes workflow](../.github/workflows/jvm.yml) runs `make V3C_TARGET=jvm test` on a pull request only when the pull request changes the JVM build's paths, and otherwise after the merge or by hand on its branch ([CI policy](compatibility.md#host-platforms)). Tag pushes and manual runs, on branches or tags, keep `make test` and the Neovim installs. On a branch or pull request, the release notes use the `## [Unreleased]` section, and the manifests' `tag` is `null`. Download the result, the same files that a release would attach, the VSIX included, plus `notes.md`, with `gh run download <run-id> --name release`. Each build job also keeps its archive and manifest as `archive-<target>`, the JVM package job as `archive-jvm-arm64-darwin`, with the runtime's source archive as `jvm-runtime-source`, the JVM test job the descendant processes that it observed as `test-jvm-processes`, and the matrix keeps each VSIX and its producer digest as `vsix-<target>`. The extension job's [Extension Host log artifact](../clients/vscode/README.md#extension-host-test) is named `vsix-<target>-logs-attempt-<n>` and retained for 30 days, where `<n>` is the run's attempt. The editor test jobs keep their results and logs for 30 days, also when they fail, as `lazyvim-linux-nvim-<version>`, `lazyvim-macos`, `lazyvim-macos-jvm`, `vscode-vsix-macos`, `vscode-vsix-macos-jvm`, `vscode-remote-ssh-linux`, and `clean-install-linux`. See [rehearsal evidence](#in-the-release-workflow) for its separate artifact. These artifacts hold neither keys nor Microsoft's software, such as VS Code, Remote-SSH, or the VS Code Server. Every editor job now writes a result stream; generating the release's results in [docs/manual-testing.md](manual-testing.md#results) from those of its dry run, between markers under the release's heading, by `scripts/editor-results.py render` ([Rendering a release](../test/e2e/RESULTS.md#rendering-a-release)) still awaits release-stream selection and the release gate. Until then, the results stay hand-written.

A dry run from a tag (`--ref v0.1.0-alpha.1`) checks and records the tag and uses that version's changelog section, but still doesn't publish. If the tagged workflow includes the rehearsal job and its [selected baseline](#in-the-release-workflow) is newer than the run's version, the driver refuses the pair and the rehearsal job fails. To rehearse an older tag, choose an older baseline and follow [Running it by hand](#running-it-by-hand).

A pull request dry-runs the workflow when it changes a file whose release use pull request CI doesn't fully test: `release.yml`, the reusable workflows it calls, `package-vsix.yml`, `package-jvm.yml`, and `editor-test-suites.yml`, `scripts/release-assets.sh`, `scripts/smoke-test-release.sh`, and the clean install and upgrade rehearsal drivers in `test/e2e/clean-install/` and `test/e2e/upgrade/` (the [`pull_request.paths` filter](../.github/workflows/release.yml)). A new push to the pull request cancels its dry run in progress; a tag push or a run by hand is never cancelled. The other files that the release path uses, which pull request CI also tests, such as the VS Code client's sources, package files, and Extension Host test, the LazyVim test, the JVM tests, and the other release scripts, dry-run after the pull request is merged, on the push to `main` (the `push.paths` filter). That run only builds, as a pull request's does, and never publishes. A newer one replaces one that is still waiting, and it neither waits for nor replaces a run by hand on `main`. A failure shows on the `main` commit. To dry-run such a change before it is merged, run the workflow by hand on the pull request's branch with `gh workflow run release.yml --ref <branch>`; that run tests the branch's head rather than its merge with `main`, and runs `make test`. README changes alone do not trigger a full release dry run. The weekly editor run and the release's required dry run before the tag execute the marked install commands. The unmarked macOS block receives only a version check in `make test`. Other changes that could break packaging or the editor tests, such as to the `Makefile` or `scripts/v3c.sh`, don't trigger it; CI still packages the VSIX and runs the Extension Host test and the LazyVim test on Linux on every pull request, and packages the JVM archive and VSIX. The [JVM lanes workflow](../.github/workflows/jvm.yml) tests them on Apple Silicon on a pull request that changes the `Makefile` or `scripts/v3c.sh`, and again after the merge. You can also dry-run `main` after merging them.

To package locally, run the same scripts as the workflow:

```sh
scripts/package-release.sh build/release
scripts/smoke-test-release.sh build/release/virgil-lsp-<version>-<target>.tar.gz
```

To check a Linux platform VSIX locally after building and smoke-testing the archive:

```sh
(cd clients/vscode && npm ci)
scripts/package-vsix.py linux-x64 --archive build/release/virgil-lsp-1.3.1-x86-64-linux.tar.gz --out build/vsix
(cd clients/vscode && xvfb-run -a npm run test:e2e -- --vsix ../../build/vsix/virgil-lsp-vscode-1.3.1-linux-x64.vsix)
```

For the universal fallback, package with `scripts/package-vsix.py universal --out build/vsix`, then pass its VSIX and an extracted archive's `virgil-lsp` as the test's positional argument. Platform checks can also be rerun with `scripts/check-vsix.py <vsix> --target <target> --archive <tested-archive>`; universal checks omit the last two options.

## Verifying a download

Download the archive for your platform and `SHA256SUMS` from the release page, or with the GitHub CLI:

```sh
gh release download v1.3.1 --repo SaltedTan/virgil-language-server \
  --pattern 'virgil-lsp-*-x86-64-linux.tar.gz' --pattern SHA256SUMS   # x86-64-darwin on macOS
```

Then check the archive's line of `SHA256SUMS`:

```sh
awk -v file=virgil-lsp-1.3.1-x86-64-linux.tar.gz '$2 == file' SHA256SUMS | sha256sum --check        # Linux
awk -v file=virgil-lsp-1.3.1-x86-64-darwin.tar.gz '$2 == file' SHA256SUMS | shasum -a 256 --check   # macOS
```

Both print `OK` for a good download. Check the VSIX the same way, with its own line: `awk -v file=virgil-lsp-vscode-1.3.1-linux-x64.vsix '$2 == file' SHA256SUMS | sha256sum --check`. Matching the whole file name, rather than a pattern in which `.` matches any character, keeps another file's line from checking the download. After installing, `virgil-lsp --version` prints the version and the Virgil revision, which match the archive's `manifest.json` and the release notes.

Releases published before the attestation step was added (through v0.1.0-alpha.5) have no attestations, and `SHA256SUMS` is the only check for them. Later releases are attested: the publish job attests each asset with the release workflow's identity before creating the release. Verify a download against its attestation with the GitHub CLI:

```sh
gh attestation verify virgil-lsp-<version>-x86-64-linux.tar.gz \
  --repo SaltedTan/virgil-language-server \
  --signer-workflow github.com/SaltedTan/virgil-language-server/.github/workflows/release.yml
```

`--signer-workflow` pins the signer to this repository's release workflow, so an attestation signed by any other workflow fails. In a terminal, the command prints the file's SHA-256 digest and, for each matching attestation, the repository and the workflow with the tag it ran for. The exit status is 0 only when verification succeeds. The source commit is in the JSON output:

```sh
gh attestation verify virgil-lsp-<version>-x86-64-linux.tar.gz \
  --repo SaltedTan/virgil-language-server \
  --signer-workflow github.com/SaltedTan/virgil-language-server/.github/workflows/release.yml \
  --format json --jq '.[].verificationResult.signature.certificate | {sourceRepositoryDigest, sourceRepositoryRef}'
```

The provenance ties the asset's digest to that workflow run and source commit: it shows that this repository's release workflow, running at that commit for that tag, attested exactly this file. It does not prove the build is reproducible, an SLSA level, macOS notarization, the absence of malware, or that every compiled dependency is enumerated; the archive's `manifest.json` records the compiler and library digests separately.

## Installing

For VS Code, install the [platform VSIX](#vs-code-extension); it includes the server and library, so no separate archive installation is needed. The archive instructions below apply to Neovim, LazyVim, and external-server installations. Install the server where it runs, which is the machine that holds the files ([Where the server runs](compatibility.md#where-the-server-runs)):

| Setup | Archive | Install on |
| --- | --- | --- |
| Editor on a Linux machine | `x86-64-linux` | That machine |
| VS Code Remote-SSH, or Neovim over SSH | `x86-64-linux` | The remote Linux machine, not the one showing the editor |
| VS Code Remote-WSL, or Neovim inside WSL 2 | `x86-64-linux` | The WSL distribution, not Windows |
| Editor on an Intel Mac or on Apple Silicon with Rosetta 2, local files | `x86-64-darwin` | The Mac |
| Editor on Apple Silicon without Rosetta 2, local files | [`jvm-arm64-darwin`](#the-jvm-build-for-apple-silicon) | The Mac |

Extract the archive and put a symlink to `virgil-lsp` on your `PATH`. The worker stays beside the real file:

```sh
mkdir -p ~/.local/opt ~/.local/bin
tar -xzf virgil-lsp-1.3.1-x86-64-linux.tar.gz -C ~/.local/opt
ln -sf ~/.local/opt/virgil-lsp-1.3.1-x86-64-linux/virgil-lsp ~/.local/bin/virgil-lsp
virgil-lsp --version
```

Make sure `~/.local/bin` is on the `PATH` that the editor sees. If you copy `virgil-lsp` elsewhere, copy `virgil-lsp-worker` and `virgil/` beside it too; a wrapper that starts the original server can leave them in the original directory. The JVM archive's launchers also need their jars and `runtime/` beside them, so keep its extracted directory whole and symlink to its `virgil-lsp` launcher.

To upgrade, extract the new archive next to the old one and point the symlink at it. To roll back, point the symlink at the old directory again. To uninstall, remove the symlink and the directory. The [upgrade and rollback rehearsal](#upgrade-and-rollback-rehearsal) checks these steps, and the VSIX upgrade and rollback below, on Linux.

### macOS

The [editor setup](../README.md#editor-setup) has a copy-paste macOS sequence that downloads, verifies, extracts, and links the archive.

On Apple Silicon, install Rosetta 2 first, unless you install the [JVM archive](#the-jvm-build-for-apple-silicon):

```sh
softwareupdate --install-rosetta --agree-to-license
```

The executables are unsigned and not notarized. A web browser marks what it downloads as quarantined. Download with `curl` or `gh`, which don't set the quarantine attribute, or remove it after extracting and before you run anything from the archive:

```sh
xattr -dr com.apple.quarantine ~/.local/opt/virgil-lsp-1.3.1-x86-64-darwin
```

A quarantined server isn't refused with an error. On macOS 27.0.1, `virgil-lsp --version` printed nothing and didn't exit while macOS showed a dialog, "“virgil-lsp” Not Opened", and an editor that starts the server would wait the same way. Removing the attribute while that dialog was open didn't let the same file run. If the dialog appears, click **Done**, which changes no settings, remove the attribute, and run `virgil-lsp --version` again. This was tested on an archive given the attribute with `xattr -w`, not on a browser download.

The same applies to the [JVM archive](#the-jvm-build-for-apple-silicon), which needs no Rosetta 2. On macOS 27.0.1, with network access, `tar -xzf` of a quarantined JVM archive marked every extracted file as quarantined, and the server and worker still ran: Gatekeeper accepted the runtime's signed `java`, while it killed a quarantined unsigned program in the same test. This was tested with network access; offline Gatekeeper behavior was not tested. The runtime's binaries had no stapled notarization ticket. Remove the attribute as above if macOS refuses to run the JVM archive. The JVM VSIX, installed from a quarantined download with `code --install-extension` in VS Code 1.144.1, had no quarantined files.

### Editors

The editors start `virgil-lsp --stdio`:

- **VS Code:** install the [extension](#vs-code-extension) from the release's VSIX. It uses an explicit `virgil.server.path`, otherwise the bundled server if the VSIX target matches the workspace host's platform and architecture, otherwise `virgil-lsp` on the extension host's `PATH` when the VSIX has no bundle ([server selection](../clients/vscode/README.md#settings)). A mismatched bundle fails startup. With Remote-SSH or Remote-WSL, the extension runs on the remote side, so install the VSIX for that host, and set any `virgil.server.path` in the remote settings.
- **Neovim and LazyVim:** the configurations run `virgil-lsp` from `PATH`, or the absolute path you give in `cmd` ([Neovim setup](../editors/nvim/README.md)). Plain Neovim loads the downloaded configuration from its `plugin/` directory at startup; its init files are untouched.

### VS Code extension

Install [**Virgil Language Server**](https://marketplace.visualstudio.com/items?itemName=virgil-language-server.virgil-lsp-vscode) (`virgil-language-server.virgil-lsp-vscode`) from the Visual Studio Marketplace, or install `virgil-lsp-vscode-<extension version>-<target>.vsix` manually for the workspace host: `linux-x64`, `darwin-arm64`, or `darwin-x64`. The platform VSIX includes the tested archive's server, worker, and pinned library. Both Darwin packages contain an Intel server, with Rosetta 2 required on Apple Silicon. On Apple Silicon without Rosetta 2, install `virgil-lsp-vscode-<extension version>-darwin-arm64-jvm.vsix`, the [JVM build](#the-jvm-build-for-apple-silicon), from GitHub Releases instead. Intel macOS remains best effort. The universal `virgil-lsp-vscode-<extension version>.vsix` contains no server and needs a compatible external server. Native Windows remains unsupported; use WSL 2.

With Remote-SSH or WSL, install the package for the remote host in the remote window. VS Code or the extension's output channel rejects a mismatched bundle. Download and verify it against `SHA256SUMS`, then install it:

```sh
gh release download v1.3.1 --repo SaltedTan/virgil-language-server \
  --pattern 'virgil-lsp-vscode-*.vsix' --pattern SHA256SUMS
code --install-extension virgil-lsp-vscode-1.3.1-linux-x64.vsix
```

or use **Extensions: Install from VSIX...** in VS Code. VS Code doesn't update an extension installed from a VSIX; install the next release's matching VSIX to upgrade. To roll back, install the older matching VSIX with `--force` and reload. An explicit `virgil.server.path` switches to an external server; clear it to use the bundle again. Bump the independent numeric extension version for any client or bundled-server change, and never reuse a version/target pair for different contents. [Installing from a VSIX](../clients/vscode/README.md#installing-from-a-vsix) covers remote windows, upgrading, and removal, and [compatibility](compatibility.md#editors) records which server versions each extension version works with.

### The Virgil root

New archives include the complete pinned `lib/` and the supported targets' runtime sources under executable-adjacent `virgil/`. With no client root, projects selecting `lib/util/*.v3` and projects with the `x86-64-linux` [target](configuration.md#target) work without a checkout. See [The Virgil root](configuration.md#the-virgil-root) for root selection and errors.

Projects selecting other sources outside `lib/`, such as `aeneas/` or files of `rt/` that the bundle lacks, and development builds without a bundle still need a checkout. Use the Virgil revision that `virgil-lsp --version` prints. When you work in a Virgil checkout of your own, set the root to it, so that its `lib/` is analyzed instead of the bundle's ([The Virgil root](configuration.md#the-virgil-root)):

```sh
git clone https://github.com/titzer/virgil.git ~/src/virgil
git -C ~/src/virgil checkout <virgil revision>
export VIRGIL_LOC=~/src/virgil    # or set virgil.virgilRoot in VS Code
```

With Remote-SSH or WSL, the server's `virgil/` library must be on the same machine as the server: install the whole archive on the remote machine or in the WSL distribution, or the platform VSIX for that host. Any optional checkout and client root must also be on that machine.
