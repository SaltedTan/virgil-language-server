# Configuration

A `.virgil-lsp.json` project file says which source files form each program in a repository. This page specifies versions 1 and 2 of its format. [ADR-0005](decisions/0005-project-file-format.md) records why the format looks like this, and [ADR-0018](decisions/0018-native-target-analysis.md) records what version 2 adds. [Stability and evolution](#stability-and-evolution) says what later servers keep the same.

## Start with one program

Open a terminal in your project folder and run:

```sh
virgil-lsp init
```

In VS Code, you can run **Virgil: Create Project File** from the Command Palette instead.

This creates `.virgil-lsp.json` with one project named `app`. Its `sources` are `["*.v3", "src/**/*.v3"]`, so you can start with an empty folder, save files there or under `src/`, and open them in your editor. The command writes the same starter file in every folder. It never scans your code or overwrites an existing file.

If your filesystem doesn't support hard links, or you prefer to write it yourself, [save the same JSON by hand](../README.md#use-your-own-project).

Adjust `sources` to match what you compile together. For example, if your program uses only `src/Main.v3` and `src/Greeter.v3`, you can list just those two files.

```json
{
  "version": 1,
  "projects": [
    { "name": "app", "sources": ["src/Greeter.v3", "src/Main.v3"] }
  ]
}
```

Choose the [pattern](#patterns) that matches the files you pass to the compiler. Paths are relative to the directory containing `.virgil-lsp.json`.

| Files in the program | Value of `sources` |
| --- | --- |
| Files beside the project file | `["*.v3"]` |
| Files directly inside `src/` | `["src/*.v3"]` |
| Files in `src/` and all its subdirectories | `["src/**/*.v3"]` |

Save new source files to disk so the server can find them. After that, analysis includes unsaved edits. A pattern that matches nothing is valid, so check the paths if you [get syntax checks but no hover](troubleshooting.md#the-file-is-in-no-project).

- If your program uses Virgil's utility library, add `"virgilDependencies": ["lib/util/*.v3"]` beside `sources`. [Release builds include the library](#the-virgil-root).
- If your build passes `-lang:` options, list them in [`compilerArgs`](#compiler-flags).
- If your program needs a native [`target`](#target), use version 2.
- To try a complete example, follow [Your first Virgil project](first-project.md).

## Why a project file

Virgil compiles whole programs: all participating `.v3` files are passed together. A repository can contain several programs, test files with duplicate declarations, and several targets, so analyzing every `.v3` file in a workspace would be wrong. A project file states which files form each program.

## Example

For separate application and test builds, add one entry per program to `projects`. Files can appear in both entries. This example follows two programs in [Wizard engine](https://github.com/titzer/wizard-engine) that `build.sh` builds for the `x86-linux` target. That target uses the portable engine in `src/engine/v3` (see [Target](#target)). The programs share most of their files and select one object model directory, `boxed`. Both use Virgil's `lib/util` library, which is outside the repository, and the test program also uses `lib/test`. The flags are the ones `build.sh` passes.

```json
{
  "version": 1,
  "projects": [
    {
      "name": "wizeng",
      "sources": [
        "src/engine/*.v3",
        "src/engine/compression/*.v3",
        "src/engine/objmodel/*.v3",
        "src/engine/objmodel/boxed/*.v3",
        "src/engine/v3/*.v3",
        "src/util/*.v3",
        "src/modules/*.v3",
        "src/modules/wave/*.v3",
        "src/modules/wasi/*.v3",
        "src/modules/wali/*.v3",
        "src/modules/wizeng/*.v3",
        "src/monitors/*.v3",
        "test/wasm-spec/*.v3",
        "src/SpectestMode.v3",
        "src/WasmMode.v3",
        "src/wizeng.main.v3"
      ],
      "virgilDependencies": ["lib/util/*.v3"],
      "compilerArgs": ["-lang:fun-exprs", "-lang:simple-bodies", "-lang:descriptors"]
    },
    {
      "name": "unittest",
      "sources": [
        "src/engine/*.v3",
        "src/engine/compression/*.v3",
        "src/engine/objmodel/*.v3",
        "src/engine/objmodel/boxed/*.v3",
        "src/engine/v3/*.v3",
        "src/util/*.v3",
        "test/unittest/*.v3",
        "test/wasm-spec/*.v3",
        "test/unittest.main.v3"
      ],
      "virgilDependencies": ["lib/util/*.v3", "lib/test/*.v3"],
      "compilerArgs": ["-lang:fun-exprs", "-lang:simple-bodies", "-lang:descriptors"]
    }
  ]
}
```

The [fixture projects](../test/fixtures/projects/) are smaller, complete examples.

## File format

The file is JSON as in [RFC 8259](https://www.rfc-editor.org/rfc/rfc8259), encoded in UTF-8. Comments, trailing commas, and a UTF-8 byte order mark aren't allowed. A file may be at most 262,144 bytes (256 KiB), and it has the server's other JSON limits: arrays and objects may nest at most 256 deep, and the file may hold at most 50,000 values, counting object keys. A file that lists patterns, not files, is far smaller.

### Top level

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `version` | integer | Yes | The format version. Must be the integer literal `1` or `2`; `1.0`, `2.0`, and `1e0` are unsupported. Version 2 has version 1's fields and rules, except that a project's [`target`](#target) may name a supported target. |
| `projects` | array of project objects | Yes | The programs, in order. It may be empty: documents under the file then stay in [single-file mode](#without-a-project-file). |

### Project

| Field | Type | Default | Meaning |
| --- | --- | --- | --- |
| `name` | string | Required | Names the project in messages. One or more ASCII letters, digits, `.`, `_`, or `-`. Names are case-sensitive and must be unique within the file. |
| `sources` | array of [patterns](#patterns) | Required | The files the project owns, relative to the directory that holds the project file. At least one pattern. |
| `dependencies` | array of patterns | `[]` | Files compiled with the project that it doesn't own, such as a vendored library, relative to the directory that holds the project file. |
| `virgilDependencies` | array of patterns | `[]` | Files from Virgil's own sources, relative to the [Virgil root](#the-virgil-root), such as `lib/util/*.v3`. |
| `exclude` | array of patterns | `[]` | Files removed from `sources` and `dependencies`, relative to the directory that holds the project file. |
| `compilerArgs` | array of strings | `[]` | [Language options](#compiler-flags) for parsing and type checking. |
| `target` | `null` or string | `null` | The [target](#target) to analyze the project for. Version 1 accepts only `null`; version 2 also accepts a supported target's name. |

All files selected by `sources`, `dependencies`, and `virgilDependencies` form one program, together with any [target runtime sources](#target). The files selected by `sources` are the project's *members*. When a file is a member of one project and only a dependency of another, the server uses the distinction to choose its active project. A file's [semantic diagnostics](architecture.md#semantic-diagnostics), open or closed, come from its active project.

### Patterns

A pattern is a relative path whose segments are separated by `/`. Its segments may contain wildcards:

| Wildcard | Matches |
| --- | --- |
| `*` | Zero or more characters within one segment |
| `?` | Exactly one character within one segment |
| `**` | Zero or more whole segments. It must be a whole segment by itself, as in `src/**/*.v3`. |

- A name that starts with `.` matches only a pattern segment that itself starts with `.`, as in `.*.v3` or `.github/*.v3`. `**` therefore doesn't enter directories such as `.git`, but `**/.hidden/*.v3` explicitly selects a hidden directory.
- Matching is case-sensitive. A character is one UTF-8 encoded code point.
- Patterns in `sources`, `dependencies`, and `virgilDependencies` must end in `.v3`. `exclude` patterns may match any file, so `build/**` excludes everything under `build/`.
- These are errors: an empty pattern, an absolute path (`/x.v3`), a backslash, an empty segment (`a//b.v3`, or a trailing `/`), a `.` or `..` segment, `**` inside a segment (`a**b`), and ASCII control characters (U+0000–U+001F and U+007F). `[`, `]`, `{`, and `}` are reserved for later syntax.

Expansion selects regular files on disk only (open overlays replace their contents at analysis submission):

- `exclude` is matched against paths relative to the project file's directory. It removes matching files and prunes matching directories before inspection or traversal for `sources` and `dependencies`, but not for `virgilDependencies`, which list exactly the library files a project uses.
- The server expands the project file's patterns in `sources`, `dependencies`, then `virgilDependencies` order. Each pattern adds its matches in byte order of their paths, in the order the patterns are listed. A file that an earlier pattern already selected keeps its first place, and a file in both `sources` and `dependencies` is a member.
- A pattern matching nothing contributes no files and is not an error. Empty expanded programs remain available as contexts but cannot be submitted for analysis.
- Each program may select at most **1,024 files**. Its source bytes, path bytes, and conservative wire metadata allowance must fit in **4 MiB**. File metadata and overlay lengths are checked for the *entire* selection before reading any source contents. Reads are bounded again, so files growing after enumeration cannot bypass admission. Rejected expansion returns no partial source list and reports a configuration diagnostic.
- Traversal is limited to 10,000 directory entries/walk states, depth 64, and 4 MiB of visited path bytes per program. These bounds also stop pathological glob patterns. Workspace discovery has a separate 10,000-entry/depth-64 bound; reaching its limit logs a warning. Opening a document still searches for its nearest configuration.
- A workspace retains at most 128 configuration files, 128 projects, 8,192 source references, 4 MiB of configuration text, and 4 MiB of source path bytes. Explicit preflight releases cached source lists before rebuilding them, so aggregate admission counts selections from the new pass and capacity transfers between configurations take effect together. Capacity failures disable the affected configuration rather than retaining a partial program. When configuration text exceeds the workspace's remaining capacity, a project file that exists on disk gets `SourceIO`; one that exists only as an unsaved buffer is dropped without a configuration diagnostic.

### Symbolic links

In native builds, project discovery, configuration reads, expansion, and project source reads **never follow symbolic links**, including links to regular files and links in ancestor directories. Traversal opens each path component relative to an already-open directory descriptor with `O_NOFOLLOW`; it does not rely on a prior `stat` check. The JVM build for Apple Silicon without Rosetta 2, available starting with `0.1.0-alpha.7`, has [directory-access race limitations](development.md#the-jvm-target). Links, FIFOs, sockets, and device files are not sources. A symlink cycle therefore cannot recurse or block in native builds. Hidden directories are entered only by explicit dot-prefixed pattern segments, not by `**`.

This deliberately favors bounded, reproducible traversal over support for symlink-based dependency layouts. Use physical paths for workspace folders and the Virgil root. An unreadable or symlinked configuration marker reports `SourceIO` rather than silently falling through to an ancestor configuration. There is no `realpath` canonicalization: the document store retains its lexical URI identity rules, and the explicit-URI development API retains its existing disk-read policy. Files reachable through hard links keep their distinct lexical paths.

### The Virgil root

`virgilDependencies` name files relative to a Virgil root: a directory holding `lib/`, or a full Virgil checkout or installation. The root also supplies [target runtime sources](#target). Patterns are relative to that directory, as in `aeneas/DEPS`, which lists `lib/util/*.v3` and `lib/asm/x86-64/*.v3`. Other paths to the library need rewriting: `$VIRGIL_LIB/util/*.v3` in a build script, or `../../lib/util/*.v3` in the `DEPS` file of one of Virgil's apps, becomes `lib/util/*.v3`.

A project file can't name the Virgil root, because its location differs from machine to machine. During `initialize`, the server selects the root once and logs its path and source:

1. A client-supplied `initializationOptions.virgilRoot` takes precedence. It must be an absolute physical path. An empty, relative, or non-string value leaves no root and blocks fallback; a project with `virgilDependencies` or a `target` gets `MissingVirgilRoot`. An absolute root whose required directories cannot be listed reports `SourceIO`.
2. When the key is absent or JSON `null`, the server tries `virgil/` beside its own resolved executable, including when launched through a symlink. The bundle's `REVISION` must match the full Virgil revision compiled into the server. The log includes that revision.
3. A missing, unreadable, or mismatched bundle leaves no root, with a log explaining why. A project requiring `virgilDependencies` or a `target` then gets `MissingVirgilRoot`; single-file parsing still works.

[Release archives](releasing.md#what-a-release-contains) include the complete pinned `lib/` under `virgil/`, and the runtime sources of the supported [targets](#target) under `virgil/rt/`, so the bundle serves target projects too. Keep it beside the executables when moving an install. Projects selecting other sources outside `lib/`, such as `aeneas/` or `rt/` files that no supported target's runtime selects, still need a client-supplied checkout. Discovery doesn't depend on `rt/`: `REVISION` and `lib/` decide whether the bundle is used, and a bundle without the runtime gives a target project `MissingTargetRuntime`. Development builds have no bundle by default. The root stays fixed for the session; changes take effect when the server restarts. The [bundle ADR](decisions/0007-bundled-virgil-library.md) records the decision and rationale.

When you work in a Virgil checkout, for example on Aeneas, set the root to that checkout. Without a client root, its projects' `virgilDependencies` come from the bundle, not from the checkout's own `lib/`. Go to definition on a library declaration then opens the bundle's copy inside the installation, a file you can edit by mistake. A second project whose own `sources` are the checkout's `lib/util/*.v3` can rename a declaration there without changing its uses in `aeneas/`, although Aeneas builds against those files. With the checkout as the root, definitions open the checkout's files, and that rename is refused, because the file also belongs to the Aeneas program ([What rename refuses](known-limitations.md#what-rename-refuses)).

The editor clients set the option:

- **VS Code:** the machine setting `virgil.virgilRoot`, or, when it is empty, `VIRGIL_LOC` from the extension host's environment. With Remote-SSH or Remote-WSL, that is the remote machine's environment. The client logs the root it sends, and changing the setting restarts the server ([client settings](../clients/vscode/README.md#settings)).
- **Neovim:** `init_options.virgilRoot`, which the shipped configurations take from `VIRGIL_LOC` ([Neovim setup](../editors/nvim/README.md#the-virgil-root)).
- **Helix:** see [The Virgil root](../editors/helix/README.md#the-virgil-root) in the best-effort setup guide.

The server never searches `PATH`, reads `VIRGIL_LOC`, runs `v3c`, or uses the network to find a root. Environment fallback belongs to the clients; executable-relative bundle discovery belongs to the server. Library traversal still rejects symlinks, including a symlinked `virgil/` directory.

A repository that includes Virgil, for example as a submodule, can list the library in `dependencies` instead: `"vendor/virgil/lib/util/*.v3"`.

### Inlay hints

Both hint kinds are on by default. Set `initializationOptions.inlayHints.types` or `initializationOptions.inlayHints.parameterNames` to `false` to turn one off independently:

```json
{"initializationOptions":{"inlayHints":{"types":true,"parameterNames":false}}}
```

VS Code passes the settings `virgil.inlayHints.types` and `virgil.inlayHints.parameterNames` and restarts the server when either changes. Neovim uses `init_options = { inlayHints = { types = true, parameterNames = false } }`; restart its language server after a change. The editor's own inlay-hint switch applies on top. Clients that advertise refresh support receive a refresh only when enabled labels, UTF-16 positions, or link targets change in documents the client has open; a text version or unrelated trailing comment alone does not trigger one. See the [hint rules](architecture.md#inlay-hints), [VS Code settings](../clients/vscode/README.md#settings), and [Neovim setup](../editors/nvim/README.md#inlay-hints).

### Semantic tokens

Semantic tokens are on by default. Set `initializationOptions.semanticTokens` to `false` to turn them off; the server then doesn't advertise them:

```json
{"initializationOptions":{"semanticTokens":false}}
```

VS Code passes its `virgil.semanticTokens` setting, whose default, `auto`, turns them off if the `titzer.virgil` extension is enabled. VS Code restarts the server when the setting changes, and under `auto` also when that extension is installed, enabled, disabled, or uninstalled in a way that changes the answer ([VS Code settings](../clients/vscode/README.md#settings)). Neovim uses `init_options = { semanticTokens = false }`; restart its language server after a change. Clients that advertise refresh support receive a refresh only when an analysis, or a change in which project includes a file, changes the tokens of an open document from those the client was last given for its current text: as when an edit to another file turns a class that it uses into a variant, when a project starts to include it, or when the project analyzes again after a failure that left an edited document without tokens ([refresh rules](architecture.md#semantic-tokens)). See the [token table](architecture.md#semantic-tokens), [VS Code settings](../clients/vscode/README.md#settings), and [Neovim setup](../editors/nvim/README.md#semantic-tokens).

### Compiler flags

In both project file versions, `compilerArgs` accepts only the pinned compiler's language options, which change how Aeneas parses and type-checks a program. The names and defaults below are generated from `CLOptions.langOpt` in the [pinned compiler](compatibility.md#virgil-revision), exposed by [`AeneasAdapter.languageOptions()`](../src/analysis/AeneasAdapter.v3):

| Flag | Default | Notes |
| --- | --- | --- |
| `-lang:read-only-arrays` | `false` | Unstable builds only |
| `-lang:covariant-arrays` | `false` | Unstable builds only |
| `-lang:open-types` | `false` | Unstable builds only |
| `-lang:legacy-infer` | `true` |  |
| `-lang:fun-exprs` | `true` | Setting it to true also sets `-lang:simple-bodies` to true. |
| `-lang:simple-bodies` | `true` |  |
| `-lang:descriptors` | `false` | Unstable builds only |

The server's pinned Aeneas is an unstable build (`Version.UNSTABLE`), so it accepts all of these. The parser takes the accepted options from the pinned compiler through `AeneasAdapter.languageOptions()`. A Virgil update that adds or removes one changes it. The unit test `ProjectConfig:compiler_flags_table` checks that this table lists exactly those options, in their order and with their defaults, so such an update must also update the table.

- Write a flag as `-lang:<name>`, which sets it to true, or as `-lang:<name>=true` or `-lang:<name>=false`. Any other value is an error, although `v3c` would read it as false.
- Each option may appear once per project. Flags apply in the order given, as in `v3c`.
- Every other flag is an error, including real `v3c` flags such as `-O2`, `-heap-size`, `-target`, `-redef-field`, `-rt.files`, and `-run`. They select compiler actions, targets, outputs, code generation, the runtime, or initial field values, which analysis doesn't use. Copy only the `-lang:` flags from a build script.

Aeneas keeps these options in process-wide state (`CLOptions`). Each analysis of a project sends its flags to the analysis worker, which applies them before parsing and verification and restores the defaults afterwards. Projects with different flags therefore share one worker, and a file in several projects is analyzed with each project's flags in turn. Its semantic diagnostics come from its [active project](#workspace-folders-and-active-projects).

The server parses an open document with the flags of its active project, so that syntax diagnostics and document symbols agree with whole-program analysis. It restores the defaults after each parse. A document in no project, or under a project file with errors, uses the defaults. When the flags for an open document change, the server parses it again and republishes its diagnostics. This also happens when a file watcher reports a creation or deletion that changes which project selects the document, even if the project file itself is unchanged. The development `analyze` command and explicit `uris` in the [development request](development.md#development-stdio-requests) always use the defaults.

### Target

`target` selects the target that a project is analyzed for. In version 1 it must be `null` or absent. Every version 1 project is analyzed without a target, as `v3c` does for its interpreter: Aeneas supplies a synthetic `System` component, and machine-level types such as `Pointer` don't exist. Code written for a native target, such as Wizard engine's `src/engine/x86-64` or Virgil's `rt/` directories, then reports unresolved types, so a version 1 project can describe only a target-independent build, like the [example](#example). Use version 2 for native code.

Version 2 also accepts a string that names a supported target. `null`, or no `target`, still means no target. The only supported target is `x86-64-linux`, which analysis treats as the pinned `bin/v3c-x86-64-linux` builds it: `Pointer`, `AnyRef`, `CiRuntime`, and `Linux` exist, and the target's runtime sources under the [Virgil root](#the-virgil-root), `rt/x86-64-linux/*.v3`, `rt/native/*.v3`, and `rt/gc/*.v3`, join the program as dependencies. They come after the project's `sources`, `dependencies`, and `virgilDependencies`, and the files that the target adds are dependencies, not members. A runtime file that the project's own patterns already select isn't added again and keeps the place and membership of that first selection: one that its `sources` select stays a member, which rename can edit, as for any source. They count against the [file, source-byte, and traversal limits](#patterns) like any other source. A missing Virgil root is `MissingVirgilRoot`, and a root where one of those patterns selects no file is `MissingTargetRuntime`; both are reported at the `target` value, and the second names the directory. Every analysis of the project is for its target: the automatic analyses that publish diagnostics, the analyses that completion, signature help, and rename's check run, and the [development request](development.md#development-stdio-requests) for one of its documents. Changing `target` is a configuration change, as changing `compilerArgs` is: the file gets a new revision, and its projects are analyzed again.

Any other name, including the empty string, is an `InvalidValue` at the value, and the message names the supported targets. That includes Aeneas's other registered targets and its `-test` variants, such as `jvm` and `x86-64-linux-test`, which the server doesn't support. In version 2, a value that is neither a string nor `null` is a `WrongType`; in version 1, any value other than `null` is an `InvalidValue`, whatever its type. [ADR-0018](decisions/0018-native-target-analysis.md) records the design, and each new supported target is a change of its own.

A project file for Wizard engine's x86-64-linux unit tests, at `titzer/wizard-engine` `958c6ad5`, lists `build.sh`'s files and libraries without the runtime:

```json
{
  "version": 2,
  "projects": [
    {
      "name": "unittest-x86-64-linux",
      "target": "x86-64-linux",
      "sources": ["src/engine/*.v3", "src/engine/continuation/UnboxedContinuation.v3", "src/util/*.v3",
        "src/engine/native/*.v3", "src/engine/compiler/*.v3", "src/engine/x86-64/*.v3",
        "src/engine/x86-64/continuation/X86_64UnboxedContinuation.v3",
        "src/modules/*.v3", "src/modules/wasi/*.v3", "src/modules/wasi/x86-64-linux/*.v3",
        "test/unittest/*.v3", "test/wasm-spec/*.v3", "test/unittest.main.v3", "test/unittest/x86-64-linux/*.v3"],
      "virgilDependencies": ["lib/util/*.v3", "lib/test/*.v3", "lib/asm/x86-64/*.v3", "lib/x86-64-linux/SyscallLayouts.v3"]
    }
  ]
}
```

The runtime comes from the Virgil root's `rt/`. [Release archives](releasing.md#what-a-release-contains) bundle the runtime sources of every supported target beside `lib/`, so a target project needs no checkout when the bundle is the root ([The Virgil root](#the-virgil-root)). A root without them, such as a copy of `lib/` alone, gives `MissingTargetRuntime`. A checkout at another revision supplies its own runtime, which can disagree with the pinned compiler as its `lib/` can ([Compatibility](compatibility.md)).

A file in both a portable project and a target project is analyzed in each, as any file shared by two projects is, and the [active project](#workspace-folders-and-active-projects) answers for it. An edit analyzes every project that contains the edited file, in the order that [scheduling](architecture.md#semantic-diagnostics) gives them. A target program is usually much larger than a portable one, since it includes the runtime and the native engine code, so several target projects that share most of their files, such as one for each of a repository's native test programs, multiply the background work of each edit and compete for the retained-snapshot budget. Define the target projects that you work in, rather than one for every build; [ADR-0018](decisions/0018-native-target-analysis.md#consequences) records what this costs for Wizard engine's programs.

## Configuration diagnostics

The server reports configuration diagnostics for problems in a project file. In a list of patterns or compiler flags, it checks each string even if another entry has the wrong JSON type. A file with any diagnostic defines no projects: the documents it governs stay in single-file mode until it is fixed.

| Code | Reported for |
| --- | --- |
| `InvalidJson` | Text that isn't JSON or exceeds the nesting or value limits, or an open configuration buffer over the file-size limit that fits within configuration retention capacity |
| `UnsupportedVersion` | A numeric `version` other than the literal `1` or `2`. Nothing else is checked, because a later version may define other fields. |
| `UnknownField` | A field this version doesn't define, such as `virgilRoot` or `$schema` |
| `DuplicateField` | A field that appears twice in one object, even if one spelling uses JSON escapes |
| `MissingField` | A required field that is absent |
| `WrongType` | A value of the wrong JSON type, including `null` for an optional array |
| `InvalidValue` | A `name` with other characters, an empty `name` or `sources`, a non-null `target` in a version 1 file, or a version 2 `target` name that no supported target has |
| `DuplicateProjectName` | A `name` used by an earlier project |
| `InvalidPattern` | A pattern that breaks the [pattern rules](#patterns) |
| `UnsupportedCompilerFlag` | A `compilerArgs` entry that isn't a language option, or that repeats one or gives it a value other than true or false |
| `ExpansionLimit` | Source count, traversal (including directory-entry overflow), project count, or retained source-list capacity exceeded |
| `SourceBudget` | Aggregate source bytes, paths, and metadata exceed the analysis budget |
| `SourceIO` | A selected, non-excluded source could not be opened or inspected, a selected file became nonregular, a directory required for traversal could not be listed, or configuration could not be read within its size/capacity limits |
| `MissingVirgilRoot` | Nonempty `virgilDependencies`, or a [target](#target), without a root selected by [the root-selection rules](#the-virgil-root). It is reported at the `target` value when the project names a target, whether or not it also has `virgilDependencies`, and otherwise at the first `virgilDependencies` pattern |
| `MissingTargetRuntime` | A [target](#target) whose runtime pattern selects no file under the Virgil root, as in a root without `rt/`. The diagnostic points at the `target` value and names the directory where the pattern found no files |

Each diagnostic has a range of bytes in the file. It covers the offending value, or a field's name for `UnknownField` and `DuplicateField`. `MissingField` points at the opening brace of the object that lacks the field. `InvalidJson` points where parsing stopped, or at the start of a file that is too large. The server reports the first 100 diagnostics in file order, including errors found while expanding the projects and checking workspace limits.

The server publishes them with `textDocument/publishDiagnostics` for the project file's URI, with `source: "virgil-lsp"`, the code, error severity, and UTF-16 LSP ranges converted from the byte ranges. It replaces them when it observes a change, and clears them when the file is fixed or deleted. The file needn't be open in the editor, so the server also sends one `window/showMessage` warning each time a project file becomes invalid, because its projects' semantic features stop working. Within one configuration revision, unchanged diagnostic lists are not republished; each new revision publishes its list, even if it is unchanged or empty.

## Workspace folders and active projects

`initialize.workspaceFolders` supplies the local workspace roots. A null or absent value falls back to `rootUri`; an empty array explicitly means no roots. Nonlocal/non-file URIs are ignored. Folder paths are normalized, deduplicated, and sorted; client folder order does not influence selection.

The server advertises `workspace.workspaceFolders` with `changeNotifications: true` and handles `workspace/didChangeWorkspaceFolders`. Removed folders are applied before added ones. Once discovery has run, an added folder is discovered at once, with a fresh discovery budget. A removed folder's configurations are forgotten unless a remaining folder contains them: their projects are retired, and their configuration and semantic diagnostics are cleared. An open document under a removed folder loads its nearest configuration again when it is next used.

The nearest `.virgil-lsp.json` in a document's ancestor directories is its governing file, using the same marker as `editors/nvim/virgil_lsp.lua`. Search stops at the deepest containing workspace folder, or at the filesystem root if no workspace folder contains the document. A nearer empty or invalid configuration does not fall through to a parent's project. Workspace configurations are discovered recursively on first use, excluding hidden directories and symlinks; configurations outside those discovered roots can also be loaded by opening a governed document.

A file selected by several discovered projects has a separate `ProjectContext` (and retained analysis snapshot) for each program. The active one is chosen by:

1. Membership in a project from the nearest configuration.
2. Membership in another discovered project.
3. Being a dependency of a discovered project.

Ties use canonical configuration URI byte order, then project declaration order within that file. No map iteration order or client folder ordering participates. A file with no selected context stays in single-file mode.

Known configuration bytes are refreshed on document updates, [file events](#changes-on-disk), project analysis submissions/completions (including automatic analyses), and development snapshot inspection. Expanded source lists and expansion diagnostics are cached until their configuration changes, a file event reports a created or deleted source, or an explicit project analysis request refreshes them. Ordinary source edits, automatic analyses, inspection, and completion reuse those lists; development project submissions repeat expansion and budget checks before reading sources. Accepted edits to open JSON configuration buffers take precedence over disk. The VS Code client and the shipped Neovim configurations send `.virgil-lsp.json` buffers to the server, so configuration diagnostics follow unsaved edits. A changed configuration gets a new revision token; all snapshots stamped with its old revision become stale, including analyses that were already pending. Restoring old bytes does not revive those results.

### Changes on disk

The server learns about changes made outside the editor, such as a checkout, from `workspace/didChangeWatchedFiles` file events for `**/.virgil-lsp.json` and `**/*.v3`:

- After `initialized`, if the client declares `workspace.didChangeWatchedFiles.dynamicRegistration`, the server asks it to watch both patterns with `client/registerCapability`. The client has 10 seconds to answer. A failure or a missing answer is logged as a warning, and the server falls back as below. A late answer completes nothing.
- The VS Code client also sends events for both patterns from its own watchers (`synchronize.fileEvents`), which needs no request. Events reach the server whichever way they were requested, and a repeated event counts once.
- A created or changed project file is loaded if discovery would find it: inside a workspace folder, not in a hidden directory, and within the depth bound. Then every loaded configuration is refreshed, so fixed, changed, and deleted project files republish their diagnostics, and their projects are analyzed again.
- A created or deleted source, or a deleted directory, expands every project's sources again. A source changed on disk keeps its project's source list. Either way, the project contexts that contained or now contain the file are analyzed after the 200 ms debounce interval, so a burst of events analyzes each project once. A change to a file that is open in the editor is ignored, because its overlay is what gets analyzed.
- Events about nonlocal URIs are ignored. A notification with a malformed event is ignored as a whole and logged.
- Each reported change to a source replaces its disk stamp, so snapshots that read the file from disk stop being current, and an analysis that was running when the event arrived is discarded rather than published (see [Analysis snapshots](architecture.md#analysis-snapshots-partly-present)).

Clients that send no file events keep refreshing on use: configuration bytes are read again on the occasions listed above, closed-source edits are read on the next scheduled analysis, and so are deleted sources if that analysis reads the files. Created sources are noticed only by an explicit project analysis request or a configuration change. Restart the server to discover unopened configurations added elsewhere in the workspace. Neovim 0.11.6 on Linux declares `didChangeWatchedFiles.dynamicRegistration = false`, so the shipped Neovim configurations are such clients ([Neovim setup](../editors/nvim/README.md#changes-on-disk)).

## Security

Nothing in a project file can make the server download or execute code:

- No field names a program, a command, a URL, or an environment variable, and unknown fields are errors.
- Patterns can't leave the project file's directory or the Virgil root: absolute paths and `..` are errors, and the file can't choose the Virgil root.
- `compilerArgs` accepts only language options. Compiler actions (`-run`, `-test`), targets, output paths, runtime files, and field redefinitions are rejected.
- Analysis only parses and type-checks ([ADR-0002](decisions/0002-pinned-virgil-adapter-boundary.md#decision)). It never initializes, compiles, or runs the program.

The file does decide which files the server reads. Open editor buffers override selected files on disk.

## Without a project file

The server falls back to single-file mode: parsing, syntax diagnostics, document symbols, [folding ranges](architecture.md#folding-ranges), [selection ranges](architecture.md#selection-ranges), and [keyword completion](architecture.md#completion). Once per session, when a document has no active project, it logs that semantic features are limited. Configuration discovery itself does not start an analysis worker.

## Stability and evolution

Three version numbers apply to a project file, and each changes on its own:

- The **project-file format version** is the file's `version` field. This page specifies versions 1 and 2. It changes only when what a file can say changes.
- The **server version**, such as `0.1.0-alpha.5`, is what `virgil-lsp --version` prints first. It follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html), and the [changelog](../CHANGELOG.md) section for each release is its release notes.
- The **pinned compiler revision** is the Virgil commit that the server is built with. `virgil-lsp --version` prints it as `virgil revision`, and the [Virgil revision table](compatibility.md#virgil-revision) lists it for each release. It decides which language options `compilerArgs` accepts and what they do.

[ADR-0012](decisions/0012-project-configuration-stability.md) records this boundary and why.

Which Virgil revision, library, and editors a release supports, how long it gets fixes, and how a new pin is announced are in the [support policy](compatibility.md#support-policy) ([ADR-0014](decisions/0014-compatibility-and-support-policy.md)). It adds nothing to this contract.

### What server 1.x keeps

From server 1.0 on, every 1.x release reads version 1 and version 2 files as this page specifies. The maintainer extended this promise to version 2 on 2026-11-20, when deciding the [v1.0 gate](v1-readiness.md#gate-decisions):

- the fields, their types and defaults, the reserved `target` value of version 1, the target names that version 2 accepts, and the exact version literals `1` and `2`;
- strict parsing: unknown and repeated fields are errors, and a file with any error defines no projects;
- the pattern syntax, and how patterns select, order, own, and exclude files, with no symbolic links followed;
- the Virgil root's precedence, the governing project file, and the choice of each file's active project.

So a version 1 or version 2 file that one 1.x release accepts, every later 1.x release accepts too, and it selects the same files with the same active projects, as long as each `compilerArgs` entry is still a language option of the later release's pinned compiler and each program stays within the documented limits. Before 1.0, a prerelease may still change these rules, and its release notes say so when it does.

This doesn't promise the configuration diagnostic codes, the wording of diagnostic messages and log lines, the capacity limits, when the server refreshes after a change, or anything about the analysis itself, including the analysis for a version 2 target. Type errors and the other semantic results follow the pinned compiler.

### Version 2

Version 2 is the first new format version. It is version 1 with one difference: a project's `target` may name a supported target ([Target](#target), [ADR-0018](decisions/0018-native-target-analysis.md)). Its other fields, types, defaults, and checks are version 1's, and version 1 itself doesn't change.

A server that reads version 2 reads version 1 alongside it. A version 1 file keeps its meaning, and a version 2 file that names no target selects the same files as version 1. Servers that predate version 2 report it as `UnsupportedVersion` and check nothing else, so their users keep a version 1 file, or a separate one, without targets. The [inventory](#inventory) records version 2's rules beside version 1's.

### Language options follow the compiler pin

`compilerArgs` accepts the language options of the pinned compiler, read from `CLOptions.langOpt` through [`AeneasAdapter.languageOptions()`](../src/analysis/AeneasAdapter.v3). Which names exist, their defaults, and what they change in parsing and type checking belong to that compiler, not to the format. For example, `-lang:read-only-arrays`, `-lang:covariant-arrays`, `-lang:open-types`, and `-lang:descriptors` exist only because the pinned Aeneas is an unstable build ([Compiler flags](#compiler-flags)).

When a new pin removes or renames a language option, the release's notes say so, and a file that still lists it gets an error on that entry, currently with the code `UnsupportedCompilerFlag`. The error's message names the flag and lists the options that remain, as in `unknown language option '-lang:x'; the language options are -lang:read-only-arrays, …`. To migrate, remove the entry or replace it with the option that took its place. Alternatively, keep using the last release whose pin had it ([Virgil revision table](compatibility.md#virgil-revision)). A pin change leaves the format version unchanged.

When a new pin changes an option's default or meaning but keeps its name, the server can't tell, so the file stays valid and gets no configuration diagnostic. This is a limitation: the release's notes are the only notice, and the change shows only in the analysis.

### What a change needs

| Change | What it needs |
| --- | --- |
| The server disagrees with this page | A fix in any release, with a changelog entry |
| A capacity limit changes | Any release, with a changelog entry |
| A field is added, a new value is accepted (such as a target name, which version 2 adds), reserved pattern characters get a meaning, or comments are allowed | A new format version, which a 1.x server may read alongside versions 1 and 2 |
| For version 1 or 2, a field is removed, renamed, or given another type or default, an accepted value is removed (including a version 2 target name), validation is tightened, or patterns, ownership, exclusion, symbolic links, root precedence, governing file, or active-project choice change | A new server major version |
| A server stops reading either version 1 or version 2 | A new server major version |
| A pin adds, removes, or changes a language option | A note in the release's changelog; no new format version |

A new field isn't forward-compatible. A server rejects a field that it doesn't know, currently as `UnknownField`, so an earlier server that reads the file's version would reject a file that used the new field, and that file would define no projects there. With a new format version, an earlier server reports the unsupported version, currently as `UnsupportedVersion`, and checks nothing else.

### What stays as it is

- Parsing stays strict. Making unknown fields warnings, or accepting a file with errors in part, needs its own approved issue.
- Version 1 accepts only `null` for `target`, and analyzes every project without a target ([Target](#target)). Programs that need a native target aren't promised to analyze cleanly in version 1.
- Reading `DEPS`, `TARGETS`, or other target-aware build manifests in place of a project file is outside this contract.

### Inventory

Each rule that the promise covers, the code that implements it, and the tests that cover it. *Format* rows are fixed for versions 1 and 2. *Selection* rows are kept by every 1.x server. *Pin* rows follow each release's pinned compiler. *Limit* rows may change in any release, with a changelog entry, and a file is kept working only within the current limits. *Behavior* rows describe when the server reads and refreshes, which may change in 1.x as long as the result for a saved file stays the same.

| Behavior | Production code | Existing tests | Scope |
| --- | --- | --- | --- |
| `version` must be the integer `1` or `2`: a missing one is `MissingField`, a value that isn't a number, such as a string or `null`, is `WrongType`, and any other number, including `1.0` and `3`, is `UnsupportedVersion`; after any of these, nothing else is checked | [`ProjectConfigValidator.version`](../src/workspace/ProjectConfig.v3), [`ProjectConfigValidator.file`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:version` | Format |
| The top level has `version` and `projects`; any other field is `UnknownField` | [`ProjectConfigValidator.file`](../src/workspace/ProjectConfig.v3), [`ProjectConfigValidator.unknown`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:unknown_fields`, `ProjectConfig:no_code_execution`, `ProjectConfig:no_projects` | Format |
| Project fields, their types, and their defaults (`[]`, and `null` for `target`); unknown project fields are `UnknownField` | [`ProjectConfigValidator.project`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:minimal`, `ProjectConfig:all_fields`, `ProjectConfig:unknown_fields`, `ProjectConfig:fixtures` | Format |
| A missing `version`, `projects`, `name`, or `sources` is `MissingField` at the object's opening brace | [`ProjectConfigValidator.missing`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:missing_fields`, `ProjectConfig:version` | Format |
| Wrong JSON types, including `null` for an optional array, are `WrongType` | [`ProjectConfigValidator.strings`](../src/workspace/ProjectConfig.v3), [`ProjectConfigValidator.projectList`](../src/workspace/ProjectConfig.v3), [`ProjectConfigValidator.projectName`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:wrong_types`, `ProjectConfig:root_not_object` | Format |
| A repeated field is `DuplicateField`, even when spelled with escapes | [`ProjectConfigValidator.firstMember`](../src/workspace/ProjectConfig.v3), [`ProjectJsonParser.parseFile`](../src/workspace/ProjectJson.v3) | `ProjectConfig:duplicate_fields`, `ProjectConfigMaps:project_keys`, `ProjectConfigMaps:file_keys` | Format |
| Project names: ASCII letters, digits, `.`, `_`, `-`; case-sensitive; unique in the file | [`ProjectConfigValidator.projectName`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:project_names`, `ProjectConfigMaps:project_names` | Format |
| `sources` lists at least one pattern | [`ProjectConfigValidator.project`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:empty_sources` | Format |
| In version 1, `target` must be `null` or absent | [`ProjectConfigValidator.targetValue`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:target` | Format |
| A version 2 `target` may be `null`, absent, or a supported target's name; both versions otherwise have the same fields, types, defaults, and checks | [`ProjectConfigValidator.targetValue`](../src/workspace/ProjectConfig.v3), [`AnalysisTargets.find`](../src/analysis/AnalysisTargets.v3) | `ProjectConfig:target_version_two` | Format |
| A version 2 `target` that names no supported target is `InvalidValue` at the value, and the message names the supported targets; a non-string, non-null value is `WrongType` | [`ProjectConfigValidator.targetValue`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:target_version_two` | Format |
| Strict JSON: no comments, trailing commas, or byte order mark | [`ProjectJsonParser.parseFile`](../src/workspace/ProjectJson.v3) | `ProjectConfig:invalid_json`, `ProjectConfig:byte_order_mark` | Format |
| A file with any diagnostic defines no projects; diagnostics come in file order, at most 100 | [`ProjectConfigValidator.result`](../src/workspace/ProjectConfig.v3), [`ProjectConfigValidator.error`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:diagnostic_order`, `ProjectConfig:diagnostic_limit`, `WorkspaceProjects:active_precedence` | Format; diagnostic cap: Limit |
| Configuration diagnostics are published on the project file with `source: "virgil-lsp"` and their code, plus one warning when it becomes invalid; an unchanged list isn't sent again while the configuration's revision is unchanged, but each new revision sends its list, even an unchanged empty one | [`LspProjectDiagnostics.update`](../src/protocol/LspProjectDiagnostics.v3), [`WorkspaceProjects.publish`](../src/workspace/WorkspaceProjects.v3) | `LspProjectAnalysis:configuration_diagnostics`, [`watched-project-file.jsonl`](../test/diagnostics/watched-project-file.jsonl), [`compiler-flags.jsonl`](../test/diagnostics/compiler-flags.jsonl), [`project-version-2.jsonl`](../test/diagnostics/project-version-2.jsonl) | Behavior |
| Pattern syntax: relative, `/`-separated, no `.` or `..`, `\`, empty segments, or control characters; `**` a whole segment; `[`, `]`, `{`, `}` reserved; source patterns end in `.v3` | [`ProjectPatterns.check`](../src/workspace/ProjectPatterns.v3) | `ProjectConfig:pattern_syntax`, `ProjectConfig:invalid_patterns` | Format |
| `*`, `?`, and `**` match by code point and case-sensitively. A name that starts with `.` matches only a pattern segment that itself starts with `.`, such as `.*.v3`, or an explicitly named hidden directory, as in `**/.hidden/*.v3` | [`ProjectGlobMatcher.segment`](../src/workspace/ProjectGlob.v3), [`ProjectGlobMatcher.matches`](../src/workspace/ProjectGlob.v3) | `ProjectExpansion:glob`, `ProjectExpansion:glob_selects`, `ProjectExpansion:glob_case` | Format |
| Patterns from the project file are expanded in `sources`, `dependencies`, then `virgilDependencies` order, with each pattern's matches in byte order; a repeated file keeps its first place; a file in `sources` is a member; a project file pattern matching nothing isn't an error | [`ProjectExpansion.expand`](../src/workspace/ProjectExpansion.v3), [`ProjectExpansion.add`](../src/workspace/ProjectExpansion.v3) | `ProjectExpansion:order_exclude_deduplicate`, `ProjectExpansion:fixtures` | Selection |
| A version 2 project's target adds its runtime patterns from the Virgil root after `virgilDependencies`, as dependencies, without repeating a file already selected, within the same limits | [`ProjectExpansion.runtime`](../src/workspace/ProjectExpansion.v3) | `ProjectExpansion:target_runtime`, `ProjectExpansion:target_runtime_selected_once`, `ProjectExpansion:target_runtime_limits`, `ProjectExpansion:target_runtime_traversal`, `WorkspaceProjects:target_contexts`, [`target_analysis.py`](../test/protocol/target_analysis.py) | Selection |
| A target without a Virgil root is `MissingVirgilRoot`, even with `virgilDependencies`, and one whose runtime pattern selects no file is `MissingTargetRuntime`, both at the `target` value | [`ProjectExpansion.expand` and `ProjectExpansion.runtime`](../src/workspace/ProjectExpansion.v3) | `ProjectExpansion:target_runtime_diagnostics`, `WorkspaceProjects:target_without_root` | Selection |
| `exclude` prunes `sources` and `dependencies` before inspecting them. `virgilDependencies` and target runtime patterns expand independently of it | [`ProjectExpansion.excluded`](../src/workspace/ProjectExpansion.v3), [`ProjectExpansion.walk`](../src/workspace/ProjectExpansion.v3) | `ProjectExpansion:fixtures`, `ProjectExpansion:unrelated_and_excluded_entries` | Selection |
| No symbolic link is followed; links and special files aren't sources; a symlinked project file is `SourceIO`. The JVM build has documented directory-access races ([Symbolic links](#symbolic-links)) | [`ProjectFiles.open`](../src/workspace/ProjectFiles.v3), [`ProjectFiles.configMarker`](../src/workspace/ProjectFiles.v3) | `ProjectExpansion:symlinks_and_special_files` | Selection |
| A selected source that can't be read is `SourceIO`, which disables the whole file | [`ProjectExpansion.walk`](../src/workspace/ProjectExpansion.v3), [`WorkspaceProjects.update`](../src/workspace/WorkspaceProjects.v3) | `ProjectExpansion:unreadable_matches` | Selection |
| `virgilDependencies` without a Virgil root is `MissingVirgilRoot` | [`ProjectExpansion.expand`](../src/workspace/ProjectExpansion.v3) | `ProjectExpansion:fixtures`, `LspProjectAnalysis:configuration_diagnostics`, [`lifecycle-initialize-without-virgil-root`](../test/protocol/lifecycle-initialize-without-virgil-root/) | Selection |
| Virgil root precedence: the client's `virgilRoot`, else the bundle with a matching `REVISION`; an invalid client value blocks the fallback | [`WorkspaceProjects.initialize`](../src/workspace/WorkspaceProjects.v3) | [`bundled_library.py`](../test/protocol/bundled_library.py), [`lifecycle-initialize-null-virgil-root`](../test/protocol/lifecycle-initialize-null-virgil-root/), [`lifecycle-initialize-relative-virgil-root`](../test/protocol/lifecycle-initialize-relative-virgil-root/), [`lifecycle-initialize-non-string-virgil-root`](../test/protocol/lifecycle-initialize-non-string-virgil-root/) | Selection |
| Workspace folders, or `rootUri` without them, are normalized, deduplicated, and sorted; an empty array means no folders | [`WorkspaceProjects.initialize`](../src/workspace/WorkspaceProjects.v3), [`WorkspaceProjects.addFolder`](../src/workspace/WorkspaceProjects.v3) | `LspProjectAnalysis:initialize_folders`, `WorkspaceProjects:workspace_roots`, `WorkspaceProjects:empty_workspace_folders` | Selection |
| Folder changes apply removals first, discover added folders, and forget configurations that only removed folders held | [`WorkspaceProjects.changeFolders`](../src/workspace/WorkspaceProjects.v3) | `WorkspaceProjects:folder_changes`, [`watched-new-project.jsonl`](../test/diagnostics/watched-new-project.jsonl) | Selection |
| The nearest project file governs, searching up to the deepest containing folder; an empty or invalid nearer file doesn't fall through to a parent's | [`WorkspaceProjects.nearest`](../src/workspace/WorkspaceProjects.v3), [`WorkspaceProjects.select`](../src/workspace/WorkspaceProjects.v3) | `WorkspaceProjects:workspace_roots`, `WorkspaceProjects:active_precedence` | Selection |
| Discovery skips hidden directories and symbolic links; a project file reported by a file event loads only where discovery would find it | [`WorkspaceProjects.discover`](../src/workspace/WorkspaceProjects.v3), [`WorkspaceProjects.watched`](../src/workspace/WorkspaceProjects.v3) | `WorkspaceProjects:watched_configurations`, `WorkspaceProjects:discovery_overflow` | Selection |
| Active project: membership in the nearest file's project, then membership in another, then dependency; ties by configuration URI, then declaration order | [`WorkspaceProjects.select`](../src/workspace/WorkspaceProjects.v3), [`WorkspaceProjects.rank`](../src/workspace/WorkspaceProjects.v3), [`WorkspaceProjects.contextBefore`](../src/workspace/WorkspaceProjects.v3) | `WorkspaceProjects:active_precedence`, `WorkspaceProjects:membership_over_dependency`, `WorkspaceProjects:configuration_uri_tie`, `WorkspaceProjects:shared_contexts`, `LspProjectAnalysis:compiler_args_per_project` | Selection |
| A file in several projects has a context for each; its semantic diagnostics come from its active project | [`WorkspaceProjects.owners`](../src/workspace/WorkspaceProjects.v3), [`WorkspaceProjects.select`](../src/workspace/WorkspaceProjects.v3) | `WorkspaceProjects:shared_contexts`, [`two-projects.jsonl`](../test/diagnostics/two-projects.jsonl) | Selection |
| An open project-file buffer takes precedence over disk; each change gets a new revision, and restoring old text doesn't revive old results | [`WorkspaceProjects.update`](../src/workspace/WorkspaceProjects.v3) | `WorkspaceProjects:configuration_revision`, `LspProjectAnalysis:configuration_diagnostics`, `LspProjectAnalysis:contexts_and_revisions` | Behavior |
| A change to a project's `target` is a new revision, and every analysis of a target project sends the target | [`WorkspaceProjects.update`](../src/workspace/WorkspaceProjects.v3), [`LspSemanticDiagnostics.start`](../src/protocol/LspSemanticDiagnostics.v3) | `WorkspaceProjects:target_contexts`, `LspProjectAnalysis:target_per_project`, [`target_analysis.py`](../test/protocol/target_analysis.py) | Behavior |
| A configuration edit or membership change that changes an open document's language options triggers a new parse | [`LspParserDiagnostics.reparse`](../src/protocol/LspParserDiagnostics.v3) | `LspProjectAnalysis:compiler_args_change_reparses`, `LspSemanticDiagnostics:watched_membership_reparses`, [`compiler-flags.jsonl`](../test/diagnostics/compiler-flags.jsonl) | Behavior |
| Source lists are reused until the configuration changes, a file event creates or deletes a source, or a project analysis request expands them again | [`WorkspaceProjects.update`](../src/workspace/WorkspaceProjects.v3), [`WorkspaceProjects.reexpand`](../src/workspace/WorkspaceProjects.v3) | `LspProjectAnalysis:routine_events_reuse_expansion`, `WorkspaceProjects:cached_expansion_preflight` | Behavior |
| File events for project files and sources refresh configurations and the projects they affect | [`LspWorkspaceEvents.didChangeWatchedFiles`](../src/protocol/LspWorkspaceEvents.v3), [`WorkspaceProjects.affected`](../src/workspace/WorkspaceProjects.v3) | `WorkspaceProjects:affected_contexts`, [`watched-project-file.jsonl`](../test/diagnostics/watched-project-file.jsonl), [`watched-sources.jsonl`](../test/diagnostics/watched-sources.jsonl) | Behavior |
| `compilerArgs` accepts exactly the pinned compiler's language options | [`ProjectCompilerFlags.isLanguageOption`](../src/workspace/ProjectCompilerFlags.v3), [`AeneasAdapter.languageOptions`](../src/analysis/AeneasAdapter.v3) | `ProjectConfig:compiler_flags`, `ProjectConfig:compiler_flags_table` | Pin |
| Flag syntax: `-lang:<name>`, `=true`, or `=false`, each option once, applied in order | [`ProjectCompilerFlags.check`](../src/workspace/ProjectCompilerFlags.v3) | `ProjectConfig:compiler_flags`, `ProjectConfig:invalid_compiler_flags` | Format |
| Other flags, such as `-O2`, `-run`, or `-target`, are `UnsupportedCompilerFlag` | [`ProjectCompilerFlags.check`](../src/workspace/ProjectCompilerFlags.v3) | `ProjectConfig:invalid_compiler_flags`, `ProjectConfig:no_code_execution` | Format |
| An unknown or removed language option is `UnsupportedCompilerFlag` on its entry, and the message names it | [`ProjectCompilerFlags.check`](../src/workspace/ProjectCompilerFlags.v3), [`ProjectConfigValidator.compilerArgs`](../src/workspace/ProjectConfig.v3) | `ProjectConfig:invalid_compiler_flags` | Format |
| Each analysis and parse applies its project's options, then restores the defaults | [`AeneasAdapter.setLanguageOptions`](../src/analysis/AeneasAdapter.v3), [`AeneasAdapter.resetLanguageOptions`](../src/analysis/AeneasAdapter.v3) | `LspProjectAnalysis:compiler_args_per_project`, [`compiler-flags.jsonl`](../test/diagnostics/compiler-flags.jsonl) | Pin |
| A project file holds at most 256 KiB, 256 levels of nesting, and 50,000 values | [`ProjectConfigParser.parse`](../src/workspace/ProjectConfig.v3), [`ProjectJsonParser.parseFile`](../src/workspace/ProjectJson.v3) | `ProjectConfig:size_limit`, `ProjectConfig:nesting_limit`, `ProjectConfig:value_limit`, `JsonRpcJson:parse_default_value_limit` | Limit |
| A program selects at most 1,024 files within 4 MiB, checked before any source is read | [`ProjectExpansion.add`](../src/workspace/ProjectExpansion.v3) | `ProjectExpansion:limits_before_reads` | Limit |
| Expansion stops at 10,000 entries, depth 64, or 4 MiB of path bytes, and discovery at 10,000 entries or depth 64 | [`ProjectExpansion.walk`](../src/workspace/ProjectExpansion.v3), [`WorkspaceProjects.discover`](../src/workspace/WorkspaceProjects.v3) | `ProjectExpansion:symlinks_and_special_files`, `ProjectExpansion:path_budget`, `ProjectExpansion:target_runtime_traversal`, `WorkspaceProjects:discovery_overflow`, `WorkspaceProjects:discovery_depth` | Limit |
| A workspace keeps at most 128 project files, 128 projects, 8,192 source references, 4 MiB of configuration text, and 4 MiB of source paths | [`WorkspaceProjects.load`](../src/workspace/WorkspaceProjects.v3), [`WorkspaceProjects.update`](../src/workspace/WorkspaceProjects.v3) | `WorkspaceProjects:configuration_capacity_recovery`, `WorkspaceProjects:project_capacity_recovery`, `WorkspaceProjects:aggregate_preflight_transfer`, `WorkspaceProjects:configuration_text_capacity` | Limit |

`make test` runs all of these. Names such as `ProjectConfig:version` are unit tests, run on their own with `make test-unit ARGS='ProjectConfig:*'`. Files under `test/diagnostics/` are transcripts that `test/diagnostics/run.py` replays, and those under `test/protocol/` run in `test/protocol/run.sh` and `test/protocol/bundled_library.py` ([Tests](development.md#tests)).
