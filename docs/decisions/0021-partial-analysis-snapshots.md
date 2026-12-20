# 0021. Collect occurrences for open documents, and complete the snapshot on demand

- Status: Accepted
- Date: 2026-12-05
- Discussion: [#668](https://github.com/SaltedTan/virgil-language-server/issues/668)

## Context

An automatic analysis collects, encodes, sends, and decodes the occurrences of every file of its project after every edit ([ADR-0004](0004-analysis-worker-process.md)). The requests an editor sends while the user types read only the open documents' occurrences. These are inlay hints, semantic tokens, document highlights, hover, definition, and signature help. On a large project, collecting the rest is most of the analysis.

A recorded LazyVim session measured this on a Wizard engine checkout, an `x86-64-linux` unit-test project of 225 files and 3.3 MB, with one session per build. It compared `main` with an ablation that collects occurrences for the edited file only. Medians per automatic analysis:

| Measure | `main` | Edited file only |
| --- | ---: | ---: |
| worker `adapter_us` (parse and verify) | 121.1 ms | 119.5 ms |
| worker `collect_us` | 134.6 ms | 5.4 ms |
| worker `result_encode_us` | 64.6 ms | 2.9 ms |
| server `result_decode_us` | 18.6 ms | 1.0 ms |
| server `roundtrip_us` | 363.2 ms | 141.8 ms |
| `result_bytes` | 4.24 MB | 0.15 MB |
| `textDocument/semanticTokens/full` reply, p50 | 449 ms | 144 ms |
| `textDocument/inlayHint` reply, p50 | 643 ms | 230 ms |

The open document's replies were the same in both builds.

Four properties of the server shape the decision:

- **Collection is per file and lazy.** `ProgramAnalysis` collects a file's occurrences, declaration sites, builtin uses, calls, hints, and parent links in one walk the first time anything asks for them (`AeneasAdapter.v3`, `declarationSites` and `parentLinks` call `file.occurrences()`). The encoder asks only for the files it is given (`AnalysisWire.encodeOccurrences`). Its declarations table holds those files' sites first, then the declarations their uses resolve to, the resolved-type declarations their sites and uses need, and any query answer's declarations. A site's parent is sent only when the parent is in that table. So a result that leaves a file out omits its occurrences, its sites, and the parents of its declarations, and the worker never walks it for those records.
- **Diagnostics come from verification**, which covers the whole program whatever is collected.
- **A running analysis cannot be interrupted.** Replacing an obsolete analysis's worker was measured and rejected ([#262](../benchmarks.md#reclaiming-obsolete-jobs), [ADR-0004](0004-analysis-worker-process.md#restart-policy)). Any analysis started in front of the next keystroke delays that keystroke's analysis by its whole length.
- **A request already waits for a missing analysis.** A request against a missing or stale snapshot joins the listener of its context's waiting or running analysis. After an eviction, it schedules an urgent demand analysis (`LspSnapshotRequests.submitAt`, `LspSemanticDiagnostics.whenAnalyzed`).

## Decision

### 1. The request names the files whose occurrences it wants

`AnalysisWire.PROTOCOL_VERSION` becomes 19.

- **`ANALYZE`** gets a flag, `SELECT_FILES` (8). The target and sources keep their version 18 order. When the flag is set, an index count follows the sources, then that many path indexes in strictly increasing order. A path index points into the request's distinct paths in order of first appearance, as `RESULT` path indexes do. With `WANT_OCCURRENCES`, the worker collects and encodes occurrence data for the selected paths, or for every distinct path when the flag is absent, as in version 18. `SELECT_FILES` is valid only on an occurrence request (`WANT_OCCURRENCES` set and `WANT_SCOPE` clear). The worker treats these requests as malformed: the flag without `WANT_OCCURRENCES` or with `WANT_SCOPE`; a negative count, or one above the distinct paths; and an index that is out of range or not above the previous one. `AnalysisWire.analyzeFrameSize` counts the selection.
- **`RESULT`'s layout doesn't change.** For a request with `WANT_OCCURRENCES`, its files section holds exactly the selected files, each once, or every distinct request path when there is no selection. The decoder treats a result as malformed if its files section differs from that set. The declarations table, the call signatures, and the string table hold what the selected files need, including their resolved-type declarations as in section 2. Both declaration and file path indexes refer to the distinct paths of the whole request. The result carries whole-program diagnostics, their omitted counts, and the statistics even when the selection is empty and the files section has no entries. `collect_us` measures only the selected files. A query analysis (`WANT_SCOPE` without `WANT_OCCURRENCES`) still returns the declarations of its answer, no files, and no diagnostics. The file-set check does not apply. The encoder distinguishes the two cases when the files section is empty. Today it drops diagnostics whenever it is given an empty files section.
- **Who sends a selection.** Partial automatic project analyses send one (section 6). A rename's preflight, the development request `virgil-lsp/analyze`, and the CLI's `analyze` send no selection and get every file when they ask for occurrences. A rename's preflight compares bindings in every file (`LspRenameBindings`). The development request replaces its project's snapshot, which requests don't wait for (`LspDevelopmentAnalysis.complete`). Query analyses also send no selection and ask only for their query answer. When the selection would hold every distinct path, the server always omits the flag and the analysis is complete.

The selection changes only the request layout. No compiler object crosses, and only `src/analysis/` touches Aeneas types.

### 2. What a snapshot records

A snapshot is **complete** if its request asked for occurrences without a selection. Its files say which paths have occurrence data, since `AnalysisSnapshot.fileIndex(path)` is null for a path the result didn't name in the files section. A partial snapshot's `declarations` contains every declaration named in the selected files, every declaration an occurrence in them resolves to, and the resolved-type declarations their sites and uses need (the type-target pass in `AnalysisWire.encodeOccurrences`). Each declaration uses its path index in the whole request. Its parents cover only the selected files' declarations, and only when the parent is indexed. The development request `virgil-lsp/snapshot` reports `complete`.

Every snapshot of an automatic analysis records document versions as today. An overlay version records the open document's identity, and a disk version records none (`LspAnalysisCapture.capture`). Opening or closing a document makes every snapshot that captured the file stale (`AnalysisDocumentVersion.matchesDocument`), and both events schedule an analysis (`LspServer.documentOpened`, `documentClosed`). So a **current** partial snapshot holds the occurrence data of every document of its context that is open now. Open-document comparisons for refreshes only run against current snapshots (`LspSemanticTokens.compare`, `LspInlayHints.compare`), so they never see an open document without data.

### 3. Which requests need a complete snapshot

A request reads one of three things:

- **Named file**: the file the request names, plus the program-wide entries that this file's uses lead to. A position, range, or document request names its document. A type or call hierarchy item request names the item's file.
- **Every file**: other files' occurrences, sites, calls, or parents.
- **No occurrence data**.

| Request | What it reads | Class |
| --- | --- | --- |
| `textDocument/hover` | its file's use or site; the target's signature, use type, and comment span in the declaration's record; the target file's text for the comment | Named file |
| `textDocument/definition`, `textDocument/typeDefinition` | its file's use or site, and the declaration range of the definition or resolved type, including a target in an unselected file | Named file |
| `textDocument/documentHighlight` | See [Document highlights](../architecture.md#document-highlights) | Named file |
| `textDocument/inlayHint` | its file's hints and the ranges of their resolved-type targets, including targets in unselected files | Named file |
| `textDocument/semanticTokens/full` | its file's uses and sites; targets' kinds, flags, and paths | Named file |
| `textDocument/signatureHelp`, answered from the snapshot | its file's calls and their signatures | Named file |
| `textDocument/documentSymbol` | the outline; signatures from its own file's sites, when the snapshot matches the document | Named file; never waits |
| `textDocument/prepareCallHierarchy` | its file's use; the target's signature and its file's outline | Named file |
| `callHierarchy/outgoingCalls` | the item file's sites and calls | Named file (the item's). A wait for a closed item file needs a complete analysis. |
| `typeHierarchy/supertypes` | the item file's sites and their parents | Named file (the item's). A wait for a closed item file needs a complete analysis. |
| `textDocument/prepareTypeHierarchy` | the target's parent, for a variant case's `variant` data, which a partial result drops when the case is declared in an unselected file | Every file |
| `typeHierarchy/subtypes` | every file's parents | Every file |
| `callHierarchy/incomingCalls` | every file's calls and sites | Every file |
| `textDocument/references` | every file's occurrences | Every file |
| `textDocument/implementation` | every file's parents | Every file |
| `textDocument/prepareRename` | the override family (every file's parents) and its uses in every file | Every file |
| `textDocument/rename` | as prepare rename, and its preflight compares every file's bindings | Every file |
| `workspace/symbol` | every file's sites in the complete snapshots still available at reply time. Contexts without a snapshot or whose completion failed contribute nothing. | Every file. Registers waits for loaded contexts with a retained partial snapshot or a waiting or running analysis before starting new analyses (section 4). |
| completion, signature help after repair | a temporary query analysis that returns the declarations of its answer, with no files or diagnostics | No occurrence data |
| `completionItem/resolve` | cached declaration data from its completion list and the declaration's comment text when the item and file still match (`LspCompletionResolve.documentation`) | No occurrence data |
| semantic diagnostics | verification | No occurrence data |
| folding ranges, selection ranges, formatting, code actions | the document's own parse | No occurrence data |

A **named-file** request can use a current snapshot with data for its file. If it must wait, it needs a complete analysis whenever its file is not open in the context, because a partial analysis selects only open documents. This holds whatever data the retained snapshot has. An **every-file** request always needs a complete snapshot.

### 4. Waiting for a complete snapshot

`LspSnapshotRequests` answers a named-file request at once when its context's snapshot is current and has data for its file, or an every-file request when that snapshot is current and complete. Otherwise `whenAnalyzed` routes the wait according to whether the request needs a complete analysis, including the open-document check for a named-file request. A request that needs a complete analysis and finds the context's failure latch set (section 7) gets `RequestFailed` (-32803, `LspErrorCode.REQUEST_FAILED`) with the recorded reason as its message, regardless of the method's failure policy. Workspace symbols use the best-effort reply below.

- **A waiting analysis of the context** takes precedence over a running one and becomes urgent, as today. The request joins it, making it complete if needed.
- **A running complete analysis**: the request joins its listener.
- **A running partial analysis**: if the request needs a complete analysis, it waits for an urgent complete analysis queued after the running one. Otherwise it joins the running analysis.
- **Nothing waiting or running**: if the request needs a complete analysis and the context's snapshot is current and partial, `whenAnalyzed` schedules an urgent complete analysis. Workspace symbols also do this for a stale partial snapshot and defer starts until their waits are registered, as described below. For a request about a document, the existing demand path for a current context marked evicted with no snapshot schedules an urgent analysis of the needed kind. Otherwise it returns null, as today.

Once a waiting analysis is made complete, it stays complete until it runs. When an event coalesces into that analysis (`LspSemanticDiagnostics.enqueue`), it keeps its urgency and waiters and captures the latest inputs when it starts. This applies both to an upgraded wait and to a complete analysis queued behind a running one.

`MAX_WAITING` (256) bounds these requests, as it bounds the others. When the analysis ends, each request is answered once, without waiting again. A request whose own document changed while it waited still gets the method's document-changed reply. A request that needed a complete analysis and waited for one that failed gets `RequestFailed` with that run's reason, whether it was latched or not. Otherwise the reply uses the snapshot the context then holds, with the same freshness and position checks as today. A named-file request that needed a complete analysis and still finds no data for its file gets `RequestFailed` with "the project's complete analysis is not available". An every-file request still requires a complete snapshot. Other refusals keep the method's own failure policy.

`workspace/symbol` becomes a deferred request through `LspSnapshotRequests`. On arrival it waits for each loaded context with a retained partial snapshot, current or stale, or with an analysis waiting or running, whatever snapshot it holds. It registers all those waits before the scheduler starts any new analysis, so admission for one selected context cannot evict another's snapshot before its wait is registered. A pending partial analysis can install a partial snapshot even if the retained one was complete or admission already freed it. Following the routing above, the request upgrades a waiting partial analysis, queues an urgent complete analysis behind a running partial one if nothing is waiting, or schedules an urgent complete analysis for a retained partial snapshot if nothing is waiting or running. It joins a waiting or running complete analysis without scheduling another. Each waiting analysis keeps its completeness and its workspace-symbol waiters when another event coalesces into it. A latched failure counts as a failed completion for this request. Once all those analyses have ended, it searches the complete snapshots the contexts then hold, file by file as today. A context whose snapshot was evicted under the 32 MiB budget and still has none at reply time, whose completion failed, or that was never analyzed and has no pending analysis contributes nothing.

### 5. Idle completion

`IDLE_COMPLETION_MS` is 1,000 ms. A context gets a complete analysis when all of these hold:

- its retained snapshot is current and partial;
- no analysis of it waits or runs;
- no job waits and no other context is due;
- at least 1,000 ms have passed since the last event that scheduled it;
- it has no completion failure latched for that scheduling event (section 7).

Each partial snapshot that becomes current can trigger at most one idle completion. An evicted context is ineligible while it has no snapshot. A demand analysis that rebuilds a current partial snapshot can make the context eligible again under the same scheduling event (section 7).

Idle completion is an ordinary automatic analysis without a selection, and it isn't urgent. Contexts take turns in `loadedContexts` order, one analysis at a time, so after a configuration change, contexts with no open document complete one by one.

- **Debounce.** An edit's analysis is due 200 ms after the last change (`DEBOUNCE_MS`). A request can make it urgent under section 4, and running work can delay its start. Idle completion waits 1,000 ms from the same event, so the worker is idle for about 0.66 s when a 142 ms partial analysis starts at its debounce deadline and no other work is scheduled. Typing pauses shorter than 1 s never start one. Every change schedules a waiting analysis, partial unless the waiting one is already complete. The wait blocks idle completion until it has run.
- **Period.** The period was 2,000 ms when this decision was accepted and became 1,000 ms in December 2026. A scratch replay built on `scripts/bench-lsp.py`'s editor session, on the Aeneas sources, edited, waited for the edit's partial analysis, paused, and then timed `references`: after a pause of 1.1 s it took 104 ms instead of 319 ms, and after 1.8 s 1 ms instead of 315 ms. In two recorded LazyVim sessions for each period on a 225-file project with the shipped configuration, complete analyses rose from 73 and 76 to 108 per session and worker time from 37.1 and 37.2 s to 42.1 and 42.5 s, 13 to 14% more. Inlay hint, semantic token, and completion latencies stayed within run-to-run noise, and hints came back after a typing burst in 259 and 260 ms instead of 273 and 277 ms. In the same recorder, a period of 500 ms cost 16% more worker time, and starting as soon as the partial analysis ended cost 25% and made inlay hints slower (median 114 to 141 ms).
- **Turn-taking.** Idle completion has the lowest priority. Jobs and due or urgent contexts start first, and `jobLast` alternation is unchanged.
- **Staleness.** An edit during an idle completion waits behind it, at most one complete analysis. The waiting analysis keeps its waiters and runs with the latest inputs, complete if it was made complete under section 4. If the running analysis succeeds, it still becomes the context's snapshot, as any completed automatic analysis does. Its diagnostics are discarded as stale, and the waiting analysis replaces its snapshot on success. If the running analysis fails after the edit has scheduled the context, the newer event's latch stays clear and its waiting analysis is the only follow-up. A failure with no newer event follows section 7.
- **Worker replacement.** Idle completions count toward the worker's analysis count limit ([ADR-0004](0004-analysis-worker-process.md#restart-policy)) and its other limits like any other analysis.
- **Tests.** The idle timer contributes its due time to `pollTimeout()`. It leaves `busy()` false while the scheduler is otherwise idle, so a test's settle loop can exit before the timer expires. Once an idle completion starts, `LspServer.analyzing()` reports it like any other running analysis. `advance(ms)` moves the timer as it moves the debounce.

Replacing a partial snapshot with a complete one of the same inputs publishes and refreshes nothing new. Diagnostics are published only when their encoded notification differs from the last one sent (`LspDiagnosticLists.publish`). Token and inlay-hint refreshes compare content hashes of open documents, not declaration indexes (`LspSemanticTokens.remember`, `LspInlayHints.remember`, `targetFingerprint`). Both snapshots retain the resolved-type declarations needed for links in open documents, so an unchanged link into an unselected file keeps the same fingerprint.

### 6. Document set and contexts

A partial automatic analysis selects every source of its context whose document is open when its inputs are captured: the versions whose identity is not null. It selects all of these, not only the document that changed. A document open in several contexts is selected in each of their analyses, and requests use the active context's snapshot, as today. A context with no open document gets a partial analysis with an empty selection. Its result carries the whole program's diagnostics, their omitted counts, and the statistics, with no file entries. Single-file mode has no context and no automatic analysis, so it is unaffected.

### 7. Admission, eviction, and failure

Admission is unchanged. Every automatic analysis reserves `MAX_RESULT_ALLOCATION` plus its provenance before it starts (`LspSemanticDiagnostics.start`), and a retained snapshot is charged what it decodes to. If it needs room, admission can free the context's own snapshot without marking it evicted (`WorkspaceProjects.admitSnapshot`). A partial snapshot is charged less, which leaves more room for other contexts. A partial and a complete analysis reserve the same amount, so admission never refuses one and accepts the other.

A context's demand analysis after an eviction is complete when a waiting request needs a complete snapshot and the latch is clear. Otherwise a request for an open file can start a demand analysis of the open documents. If it rebuilds a current partial snapshot, the context can qualify for idle completion again under the same scheduling event, subject to section 5's eligibility rules. As today, starting the demand analysis clears the eviction.

A complete automatic analysis can fail where a partial one succeeds: its result exceeds the 16 MiB decoding budget (`TOO_LARGE`), or it crashes or times out. If a newer event has scheduled the context since the analysis started, its analysis is already waiting and the latch stays clear. Otherwise the scheduler latches the reason and, if the context has no current snapshot and its open documents cover fewer than its distinct paths, immediately schedules one ordinary automatic partial analysis. This publishes diagnostics and supplies open-file data on success, whether the previous snapshot was freed or retained stale. A failed recovery schedules no follow-up. With every distinct path open, the failure follows the existing automatic failure path, since a partial analysis would repeat the same work.

The next event that schedules the context clears the latch. Until then, idle completion stays off and requests that need a complete analysis, including named-file requests about closed files, get `RequestFailed` with the reason, even if the partial recovery succeeds. Workspace symbols skip the failed context as described in section 4. The warning that an automatic analysis failed (`window/showMessage`) is unchanged.

### 8. Budgets and benchmark

The [performance budgets](../performance-budgets.md#targets) ([ADR-0016](0016-performance-budgets.md)) keep their meaning:

- **`references`, `prepareRename`, and `rename`** keep their meaning on a complete snapshot.
- **`semantic_diagnostic`** and the two first-semantic rows measure from an edit or open to the diagnostics. They now measure a partial analysis, so their numbers fall on projects with closed files.
- **`definition`, `hover`, `completion_miss`, `completion_hit`, and `syntax_diagnostic`** are unaffected. So are `fresh_analysis`, `reused_analysis`, `error_analysis`, and `refresh_analysis`, which use the development request and remain complete.

Changing a budget's number is the maintainer's decision.

`scripts/bench-lsp.py` changes in three ways:

- **Navigation.** The benchmark opens only the query document. On builds that support selections, the first automatic analysis, which the configuration's `definition` waits for, is partial on fixtures with more than one file. Before the measured loop of `definition`, `hover`, `references`, `prepareRename`, and `rename`, one unmeasured `references` request ensures a complete analysis. The `snapshot()` precondition before each measured request requires `complete: true`. It accepts a missing member only on a build known to predate protocol version 19, whose snapshots are all complete. Use the build's `AnalysisWire.PROTOCOL_VERSION` from its sources or metadata generated from those sources to establish that independently of the reply. Nothing in the loop replaces the snapshot. A rename's preflight and completion analyses are temporary, so every measured request sees a complete snapshot.
- **Diagnostics and the editor session.** `syntax_diagnostic`, `semantic_diagnostic`, and `editor_session` keep their sequencing: `restore()`, then the measured edit or typing, with no pause of 1,000 ms. Their samples record `complete_analyses`, the complete automatic analyses during the operation, so that an idle completion inside a measurement is visible.
- **New scenario: `references_after_edit`.** Each operation runs `restore()`: an edit followed by `definition`, which waits for the edit's analysis. It then measures `references` at once. Under `--require-probes`, a selection-aware build must show exactly one automatic analysis transaction in total during the measured request, and that analysis must be complete. A build known to predate version 19 must show no transactions, since its `restore()` already left a complete snapshot. This proposes a new budget row for each fixture, with targets set from its first capture.

## Consequences

- **Faster while typing.** The analyses an editor waits for while typing take parse, verification, and the open documents' collection. Measured with one open file, the round trip falls from 363 ms to 142 ms, and semantic tokens and inlay hints arrive about three times sooner. Each further open document adds its own collection.
- **What waits.** The first every-file request after an edit, made before idle completion, waits for one complete analysis: about 360 ms on the measured project, plus any partial analysis already running. A named-file request about a closed document can answer at once from a current snapshot with data for that file. If it waits, it needs a complete analysis. Workspace symbols register waits for all loaded contexts with a retained partial snapshot or a waiting or running analysis before any new analysis starts. This includes contexts that still hold an older complete snapshot and those whose snapshot admission freed. Coverage remains best-effort under the 32 MiB budget. Contexts still without a snapshot at reply time and contexts whose completion failed contribute nothing.
- **Memory.** Retained partial snapshots are charged less, so evictions are rarer. The peak doesn't change: complete analyses still run, and a complete result can decode beside the snapshot it replaces, when admission has room for both.
- **Worker analyses.** Idle completion adds at most one complete analysis per context for each current partial snapshot. Under the 32 MiB budget, one context's completion can evict another's snapshot. A request that rebuilds the evicted context's partial snapshot can therefore cause another idle completion in the same pause. Every-file requests also add demand analyses. In exchange, every analysis during typing is cheaper.
- **Test surface.** These tests change:
  - `AnalysisWire` tests: the protocol version, selection encoding and decoding, malformed selections and missing or unexpected result files, and every distinct file in the result of an occurrence request without a selection. A resolved-type declaration in an unselected file keeps its path from the whole request, even when the selected files have different indexes in the selection. An empty selection retains diagnostics, their omitted counts, and the statistics. A query result still has the declarations of its answer, no files or diagnostics, and passes without a file-set check.
  - `AnalysisSupervisor` tests: the selection's frame size.
  - `LspSemanticDiagnostics` tests: a complete demand analysis, upgrading a waiting analysis, queueing after a running partial one, and idle completion and its due time. Check that an edit coalesced into a waiting complete analysis preserves the waiters and completeness and that the run uses the edited inputs. A partial-to-complete replacement sends no refresh when links into unselected files are unchanged. With a closed file, a failed completion that leaves no current snapshot schedules one partial recovery whether the old snapshot was freed or retained stale. Hover succeeds after a successful recovery. A failed recovery schedules no further work. A completion failure that leaves a current snapshot or occurs with every file open schedules no recovery. The latch blocks idle completion until the next event. An older completion failing after an edit leaves just the newer event's waiting analysis and leaves that event eligible for completion.
  - `LspSnapshotRequests` tests: waiting for a complete snapshot, including a closed-file item with data in a stale retained snapshot when a partial analysis is waiting or running. An every-file request or a closed-file request needing completeness gets `RequestFailed` with the actual reason when it joins a failed run or arrives after the latch is set. A waiter still gets that run's reason if a newer event prevented latching it. A closed-file request that needed completeness and still has no file data when the wait ends gets `RequestFailed` with the complete-analysis-unavailable message. A coalesced edit to another file preserves a waiting request's position. An edit to the request's own file still gives the document-changed reply.
  - Type definition and inlay-hint links from a selected file reach a type inferred from a declaration in an unselected file.
  - `workspace/symbol` waits for completion of each loaded context with a current or stale partial snapshot or a waiting or running analysis. If starting the first analysis evicts another selected context's partial snapshot, the request still waits for that context's completion and includes its closed-file symbols if its complete snapshot is retained at reply time. Cover upgrading a waiting partial analysis and following a running partial one when the context retains a complete snapshot or has no snapshot. It joins a waiting or running complete analysis without a duplicate run, including when admission already freed its snapshot. An edit coalescing into a waiting completion preserves the wait. The search includes closed-file symbols from the complete snapshots still available. A context still evicted at reply time, a context whose completion fails, and a never-analyzed context with no analysis pending contribute nothing.
  - The opt-in `test/protocol/evicted_snapshot.py` waits for 4 quiet seconds and checks that no analysis runs afterwards. The quiet period follows any eligible idle completions, including one rearmed in the same pause by a request that rebuilt an evicted context's partial snapshot. An evicted context left untouched does no further work.

  Tests that open every source of their project still get complete analyses on the ordinary path and don't change. Unit tests that build snapshots directly from `AnalysisWire.encodeResult` also stay complete. Tests whose closed files are read by a cross-file request get correct answers after a wait.
- **ADR-0004.** This changes ADR-0004's `ANALYZE` and `RESULT` rows, its occurrence-section description ("the files" become the selected files), and its first clients: automatic analyses send a selection. The implementation records version 19 in ADR-0004's wire table, as each earlier version did.
- **Out of scope.** Parsing and verifying unchanged files, about 120 ms of the remaining 142 ms on the measured project ([parsed-tree ownership](../architecture.md#parsed-tree-ownership)). Reusing any file's occurrences across analyses, and interrupting an analysis.

## Alternatives considered

- **Complete the snapshot after every debounce.** A complete analysis would start as soon as each partial one ended. A keystroke within its length, which at 10 keys a second is the next one, would wait for it, giving back the gain. The 1,000 ms idle period defers completion until the project has been quiet.
- **Collect only the changed document.** Another open document, such as a split view or the file a definition opened, would lack data in every snapshot. Its hover, highlights, hints, and tokens would wait for a complete analysis. Each analysis would also change which open documents have data, and refresh comparisons would ask clients for tokens and hints that the next request couldn't serve without waiting.
- **Keep the verified program in the worker and answer a follow-up request for the remaining occurrences.** [ADR-0004](0004-analysis-worker-process.md#alternatives-considered) rejected a long-lived program because a crash or replacement loses it. The worker's heap also rules it out:
  - The Aeneas sources' program needs 80 to 100 MB of live heap ([ADR-0004 measurements](0004-analysis-worker-process.md#measurements)). Kept across requests, it would exceed the live-heap limit of an eighth of the heap (48 MB) and retire the worker after every analysis.
  - Every collection would copy it. One copying collection of the live program added 230 ms to an analysis ([supported program size](0004-analysis-worker-process.md#supported-program-size)).
  - The forced collection after each sent result assumes nothing survives the request ([#283](0004-analysis-worker-process.md#supported-program-size), [ADR-0015](0015-gc-global-register-allocation.md)).
  - A follow-up request couldn't be interrupted either, and would save only parse and verification, about 120 ms.
- **Reuse unchanged files' occurrences from the previous snapshot.** An edit in one file changes other files' data. Uses in unchanged files resolve to declarations of the edited file, whose ranges and indexes move. A changed signature or a new declaration changes what an unchanged identifier binds to ("an edit to any file can change what an unchanged identifier binds to", `LspSnapshotRequests.current`; [parsed-tree ownership](../architecture.md#parsed-tree-ownership)). Telling which files are unaffected would need the dependency tracking that verification alone has.
- **Kill a superseded analysis's worker.** [#262](../benchmarks.md#reclaiming-obsolete-jobs) measured replacing obsolete work: diagnostics after a typing burst arrived later, and a fresh worker's analysis is slower than a reused one's. Idle completion keeps a complete analysis out of the way of typing instead of killing it.
- **Answer every-file requests from a partial snapshot.** References, rename, implementation, the hierarchies, and workspace symbols would silently omit closed files without attempting completion. Rename's preflight would refuse every rename, since its comparison requires the same files in both snapshots (`LspRenameBindings`). A workspace-symbol search that considered only retained snapshots could also lose closed-file symbols when a pending partial analysis replaces a complete snapshot during the wait. After waiting for completion, coverage stays best-effort under the 32 MiB budget. A context still evicted at reply time, a context whose completion failed, and a never-analyzed context with no analysis pending contribute nothing.
