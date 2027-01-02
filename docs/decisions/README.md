# Architecture decision records

Short records of durable technical decisions. Each one states the context, the decision, and its consequences. A record isn't edited once it's accepted. A later ADR supersedes it instead.

| ADR | Title | Status |
| --- | --- | --- |
| [0001](0001-virgil-native-server.md) | Implement the server in Virgil | Accepted; in-process whole-program analysis superseded by [0004](0004-analysis-worker-process.md) |
| [0002](0002-pinned-virgil-adapter-boundary.md) | Pin Virgil and isolate it behind an adapter | Accepted |
| [0003](0003-supported-platforms.md) | Supported platforms | Accepted; amended by [0020](0020-jvm-fallback-for-apple-silicon.md) |
| [0004](0004-analysis-worker-process.md) | Run whole-program analysis in a replaceable worker process | Accepted; amended by [0021](0021-partial-analysis-snapshots.md) |
| [0005](0005-project-file-format.md) | Project file format, version 1 | Accepted |
| [0006](0006-incomplete-code-repair.md) | Semantic context for completion in incomplete code | Accepted; amended by [0009](0009-current-text-repair.md) and [0013](0013-recover-other-files-in-query-analyses.md) |
| [0007](0007-bundled-virgil-library.md) | Bundled Virgil library and root precedence | Accepted; amended by [0018](0018-native-target-analysis.md) |
| [0008](0008-method-body-fallback.md) | Reanalyze last-parseable text for contained method-body edits | Accepted; amended by [0009](0009-current-text-repair.md) and [0013](0013-recover-other-files-in-query-analyses.md) |
| [0009](0009-current-text-repair.md) | Analyze a broken open file from a bounded repair of its current text | Accepted; amended by [0010](0010-analyze-unrepairable-files.md) and [0013](0013-recover-other-files-in-query-analyses.md) |
| [0010](0010-analyze-unrepairable-files.md) | Analyze files that bounded repair can't fix | Accepted; amends [0009](0009-current-text-repair.md) |
| [0011](0011-declaration-comment-spans.md) | Record declaration comment spans in the analysis result | Accepted |
| [0012](0012-project-configuration-stability.md) | Version 1 project configuration stability | Accepted; builds on [0005](0005-project-file-format.md) |
| [0013](0013-recover-other-files-in-query-analyses.md) | Recover other open files in completion and signature-help analyses | Accepted; amends [0006](0006-incomplete-code-repair.md), [0008](0008-method-body-fallback.md), and [0009](0009-current-text-repair.md) |
| [0014](0014-compatibility-and-support-policy.md) | Supported Virgil, library, and editor combinations | Accepted; amended by [0018](0018-native-target-analysis.md) |
| [0015](0015-gc-global-register-allocation.md) | Compile the runtime's GC with the global register allocator | Accepted |
| [0016](0016-performance-budgets.md) | Adopt the performance budgets | Accepted |
| [0017](0017-jvm-parser-stack-guard.md) | Bound the parser's recursion on the JVM target by frame depth | Accepted |
| [0018](0018-native-target-analysis.md) | Analyze a project for a native target | Accepted; amends [0007](0007-bundled-virgil-library.md) and [0014](0014-compatibility-and-support-policy.md) |
| [0019](0019-formatter.md) | Format Virgil code in its author's style, keeping line breaks | Accepted; supersedes the roadmap's formatter non-goal |
| [0020](0020-jvm-fallback-for-apple-silicon.md) | Ship a JVM fallback for Apple Silicon without Rosetta 2 | Accepted; amends [0003](0003-supported-platforms.md) |
| [0021](0021-partial-analysis-snapshots.md) | Collect occurrences for open documents, and complete the snapshot on demand | Accepted; amends [0004](0004-analysis-worker-process.md); amended by [0022](0022-merge-partial-results.md) and [0023](0023-check-open-bodies-after-body-edits.md) |
| [0022](0022-merge-partial-results.md) | Merge a partial snapshot into the last complete one, lazily | Accepted; amends [0021](0021-partial-analysis-snapshots.md); amended by [0026](0026-release-merge-texts.md) |
| [0023](0023-check-open-bodies-after-body-edits.md) | Check only the open files' bodies after edits inside bodies | Accepted; amends [0021](0021-partial-analysis-snapshots.md) |
| [0024](0024-heap-policy.md) | Collect early and return free heap pages | Accepted; amends [0004](0004-analysis-worker-process.md) |
| [0025](0025-receiver-occurrences.md) | Distinguish receiver uses from references to a class name | Accepted |
| [0026](0026-release-merge-texts.md) | Release cached merge texts to admit a replacement analysis | Accepted; amends [0022](0022-merge-partial-results.md) |
| [0027](0027-init.md) | Create a starter project with `virgil-lsp init` | Accepted; extends [0014](0014-compatibility-and-support-policy.md) |

To add one, copy [0000-template.md](0000-template.md) to the next number and open a pull request.
