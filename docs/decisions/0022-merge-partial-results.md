# 0022. Merge a partial snapshot into the last complete one, lazily

- Status: Accepted
- Date: 2026-12-08
- Discussion: [#701](https://github.com/SaltedTan/virgil-language-server/issues/701); amends [ADR-0021](0021-partial-analysis-snapshots.md)

## Context

[ADR-0021](0021-partial-analysis-snapshots.md) made an automatic analysis collect occurrence data only for the open documents. A request that reads every file, such as `references`, `rename`, the hierarchies, or `workspace/symbol`, then waits for a complete analysis, and one runs by itself 1,000 ms after the last change (idle completion). A running analysis can't be interrupted, so the next keystroke's analysis waits behind an idle completion.

On the Aeneas sources (208 files), with `scripts/bench-lsp.py --require-probes --project aeneas --cpu 12 --worker-cpu 14` at `e24aeebb`, the first `references` request after an edit took 220.2 ms (median of 15):

| ms | complete analysis (`references_after_edit`) | partial analysis (`semantic_diagnostic`) |
| --- | ---: | ---: |
| worker parse and verify | 74.4 | 80.2 |
| worker collect | 75.7 | 0.33 |
| worker encode | 46.5 | 0.30 |
| server decode | 12.9 | 0.49 |
| round trip | 213.7 | 85.3 |

Collecting, encoding, and decoding a complete result repeats for every file what the previous complete analysis already produced, unless the edit changed what that file's data reads. A file's collected data reads more than its own bytes:
- the declarations its uses resolve to, with their ranges, signatures, flags, and types;
- the types that verification gives its uses and locals, which come from other files' headers and from the inferred types of their untyped fields and `=>` methods;
- the call signatures and parameter labels of its calls;
- the parents of its classes and methods;
- whether verification reached it, which Aeneas's 15-error limit decides;
- the order in which members' types were inferred, where inference meets a cycle;
- whether any file declares something named `void` or `Pointer` (`AnalysisDeclaredNames`);
- the language options, the target, and the file list.

The decoded result of a partial analysis already holds what a merge needs about the files it selected. For every file of the Aeneas sources (208) and of a Wizard engine checkout's 225-file unit-test project, a one-file partial result's data equals the file's data in the complete result. The comparison normalizes declarations to their path, kind, name, and range and strings to their text. It covers sites, signatures, flags, comment spans, resolved types, uses, use types, builtin uses, calls, and hints. Parents are left out, since a partial result sends a parent only when it indexes it.

## Decision

### 1. When a partial snapshot may be merged

A context's partial snapshot is merged into its *base*, the last complete snapshot the context installed, when all of these hold between the two:

- **A.** They have the same project revision, which fixes the language options and target, and the same source paths in the same order.
- **B.** Both parsed.
- **C.** Each has fewer than 15 diagnostics (`AeneasAdapter.PROGRAM_MAX_ERRORS`), so verification ran to the end.
- **C'.** In both, every diagnostic lies within a block body, a method's or a constructor's, of a file whose bytes changed. Each version is judged by its own parse.
- **E.** Every file whose bytes changed was open in both: its sent bytes are kept in both (section 4). Its text parses on its own in both, with the project's language options. Its bytes outside its block bodies are the same, with the bodies in the same places among them. It declares something named `void` or `Pointer` in both texts or in neither (`AeneasAdapter.bodyOutline`, `AnalysisBodyOutline.sameOutside`).

A file's bytes are the bytes each analysis sent, after any [method-body fallback](0008-method-body-fallback.md) or [repair](0009-current-text-repair.md). A file closed in either is unchanged when its length and XXH64 hash are the same in both; otherwise the merge is refused, since its text isn't kept. The criterion compares the base with the latest partial snapshot only. The analyses between them don't matter: a pair spans any chain of edits, whose intermediate states can be unparseable, reach the error limit, or edit outside bodies and be reverted. A file's bytes outside its bodies, with each version's own body boundaries, decide whether the edit stays inside bodies, so typing a `}` that closes a body early changes the outside bytes and is refused.

**Unchanged inputs.** When no file's bytes changed and A holds, the partial snapshot analyzed the base's inputs: the same sources, paths, project revision, options, and target. The worker then repeats the base's analysis, so a fresh complete analysis of those inputs is the base. No body moved a first use, so C' protects nothing, and there are no bodies to compare. Such a pair skips C and C'. The partial snapshot must have parsed as the base did, and its diagnostics must equal the base's: the same paths, ranges and offsets, kinds, and messages, in the same order (`AnalysisMergeDiagnostics.same`). This guards the determinism the rule rests on. A partial snapshot that differs is refused and logged, as other refusals are.

**Why these conditions suffice.** The same bytes outside the bodies, under the same parser and options, give the same syntax for every declaration that another file can name: its kind and name, privacy, header types, class hierarchy, override family, enum case arguments, packings, and layouts. That includes field initializers and `=>` bodies, which lie outside block bodies. A block body declares nothing nameable from outside. Locals and lambda parameters are body declarations, and the synthetic members that a body's lambdas add to a compound have names no source can spell.

So the other files' verification sees the same declarations. Their inferred member types are the same too, provided that inference doesn't depend on its order. Aeneas infers an untyped field or a `=>` method on demand, from the first use that verification meets (`MethodEnv.inferMemberType`). A body can move that first use earlier. Two things then depend on order:
- which member an inference cycle is entered from;
- whether an initializer that names `this` or a constructor parameter is checked from the component's constructor or from the bare compound (`enterCompound`), the review's case below.

Both report errors outside the edited bodies, at the cycle's member or at the initializer, which C' refuses. Below the error limit (C), errors don't change other compounds' bindings. E covers the `void` and `Pointer` names, and A covers the options, target, and file list.

**Why a pair suffices.** The base and the partial snapshot each come from an analysis of a whole program, the base's and the latest, and the argument above compares those two programs, however many edits lie between them. What the analyses between them leave behind is the worker's state: the previous parse that lean parsing reuses, which its equivalence tests cover. The merged snapshot is built from the base's data and the partial snapshot's only.

**Evidence.** An in-process probe applied each edit to a program, analyzed it again, and compared every unchanged file's normalized data with the base's. It ran with lean parsing on, as the server ships.

| Set | Edits | Criterion allows | Allowed and data differ |
| --- | ---: | ---: | ---: |
| Aeneas sources, 39 edit kinds, 25 each | 951 | 349 | 0 |
| Wizard unit-test project, the same kinds | 951 | 345 | 0 |
| 149 multi-file corpus programs, 2 per kind | 8,985 | 738 | 0 |
| Targeted programs | 40 | 4 | 0 |
| An independent review's programs | 14 | 6 | 0 |

The generated kinds cover:
- body edits: adding or renaming locals, whitespace, type errors, 14 and 16 errors, clearing a body, two bodies, two files, lambdas, and uses of other files' declarations;
- edits that break parsing;
- edits outside bodies: between declarations, field initializers, `=>` bodies, renames, retypes, added and removed members, privacy changes, and enum case arguments;
- added and removed files.

On the Aeneas and Wizard sets, the criterion allows 25 of 25 edits of every body-edit kind. It refuses the edits that reach the error limit, including renamed locals whose uses then report 15 or more errors (24 and 20 of 25 renames were allowed), the edits that break parsing, and the locals named `void` or `Pointer`.

A second probe ran chains of edits, each step a set of the generated edits analyzed in turn in one process with lean parsing on, as the worker would, and applied the criterion to the base and the last step only. Ten templates mix a final body edit, or the base itself, with intermediate unparseable bodies, 16 errors, locals named `void` or `Pointer`, and edits outside bodies that are reverted, and three end in a state the criterion must refuse. Where the criterion allowed a pair, the last step's partial snapshot was merged into the base and compared with a fresh complete analysis of the last step.

| Chains | Chains | Allowed | Merged | Merged and differ |
| --- | ---: | ---: | ---: | ---: |
| Aeneas sources, 10 of each template | 100 | 70 | 70 | 0 |
| Wizard unit-test project, the same | 100 | 70 | 70 | 0 |
| 149 corpus programs, 1 of each template | 1,410 | 298 | 294 | 0 |

The criterion allowed every chain whose last step was a body edit, or the base, on the Aeneas and Wizard sets, and refused every chain that ended unparseable, outside a body, or at the error limit. On the corpus, most refusals of the other templates are bases that already reach the error limit. The 4 allowed corpus chains not merged select every file, so their result is complete; the server never merges those. All 163 chains that returned to the base merged under the unchanged-inputs rule.

For the unchanged-inputs rule, the lean-parsing `ParseReuse` unit tests compare the encoded results of the same inputs analyzed in one worker. A scratch probe compared 102,272 pairs of encoded results, each program analyzed twice in one process, the second time lean. They differed only in the count of IDs used ([Lean parsing of unchanged files](../benchmarks.md#lean-parsing-of-unchanged-files-2026-12-06)). The evidence runs also analyzed each edited program that parses twice in one process: 9,252 programs, 7,355 of them with diagnostics. Each second analysis reported the first's diagnostics, and merging it, partial, into the first with no file changed gave a snapshot equal to the first (`AnalysisSnapshotDiff`).

Every merge that the criterion allows compared equal to a fresh complete analysis of the edited program, chained merges included, and was charged at least what the fresh one was. That holds for 349 merges on the Aeneas sources, 345 on the Wizard project, 708 on the corpus, and the 4 targeted and 6 review cases. The corpus's 30 other allowed edits select every file. `LspMerge` and `AnalysisSnapshotMerge` unit tests cover the cases that independent reviews found in the merge and its scheduling: a moved declaration's comment span, a refusal that changed its base, a request that waited on a refused or failed merge, a merging analysis whose worker can't start, a merge on demand while another context's analysis runs, the bytes a snapshot keeps for its open documents, the base's lifetime, and the skipped uses of a chain of merges.

Weaker criteria were refuted, each by programs in which an unchanged file's data differs:
- **The interface criterion.** It allows reuse when every non-local declaration of the changed file keeps its kind, name, flags, signature text, parent, and resolved-type target. It is wrong for 45 of the 10,887 generated edits, for three reasons:
  - privacy isn't in a signature: making a method private, or public, changes another file's binding or override (one case in the Wizard project, with no diagnostic anywhere);
  - a change past the 256-byte signature bound leaves the signature text the same but changes a caller's call labels;
  - inference cycles, below.
- **The body criterion without the `void`/`Pointer` names.** A local `var Pointer = 0;` makes another file's unbound `Pointer.atField(...)` a call.
- **The body criterion with only a cycle guard and a check that diagnostics outside the changed files are unchanged ("A–F").** An independent review refuted it. A body edit `var k = Lib.copy;`, earlier in a component, has Aeneas infer `def copy = this.value;` before its constructor's check, where `this` is unbound. `copy` gets an error type, and another file's hint for `Lib.copy` disappears. The errors are reported at the initializer, in the changed file but outside its bodies. With deep types or long text, the file's signatures stay the same.
- **The same weakness with a component constructor's parameter.** A field initializer names a component constructor's parameter, which is already an error. Inferred early, the name resolves to another file's declaration of the same name, or to nothing. C' refuses it, because the constructor's error lies outside every body.

C' costs no coverage on the Aeneas and Wizard sets, which are clean projects, against A–F (694 of 1,902 edits allowed by both). It costs coverage only for projects with errors outside the edited bodies: 738 against 1,236 of the corpus's 8,985 edits.

### 2. How a merge works

`AnalysisSnapshotMerge.merge` builds a new complete snapshot from the base and the partial snapshot, and changes neither, apart from handing on the base's table lookups (below). A partial snapshot is encoded differently from a complete one: its resolved-type defaults are chosen by the first name in file order, its signatures are ranked by use within its files, and it sends a parent only when it indexes the parent. So the merge reads what the records mean, not their encoding.

- **Declarations.** Each site run keeps its place, and a changed file's run takes its new length. The changed file's sites outside its bodies are paired with the base's in order. They must have the same kind, name, flag, signature, comment span, and position after the edit, and they keep the base's resolved-type defaults and parents, against which the other files' records are encoded. Its body sites come from the result.
- **Other declarations.** The table entries after the site runs, such as a data type's case, which shares its type's name token, are kept only while something in the merged snapshot names them, as a fresh result keeps them. One of a changed file's takes its range after the edit, and its comment span moves with it.
- **Records.** Unchanged files' records keep their ranges, use types, builtin uses, and calls, and get their declaration indexes shifted where they moved. A changed file's record comes from the result, with its declarations, strings, signatures, and hint labels mapped into the merged tables. Its resolved-type overrides are encoded again, against the merged defaults, so that every name resolves as in the result.
- **Tables.** The string and signature tables keep the base's entries and add the result's new ones. A lookup of each table lets a chain of merges find existing entries (`AnalysisMergeTables`). A merge into a base without lookups builds them, without giving them to the base. The merged snapshot keeps them, extended, and the next merge into it takes them over. A refused merge removes what it added to them, so that it leaves its base as it was, with what the base retains and is charged.

The merge refuses, returning null with a reason, when:
- its inputs are not a complete base and a partial result with the same paths;
- a changed file's outline doesn't pair with the base's;
- another file's record, parent, or resolved type names a declaration inside an edited body;
- a moved declaration's comment lies inside an edited body;
- the merged snapshot's charge exceeds the 16 MiB result budget.

The context then keeps its partial snapshot and its base, and the server does what it would without merging.

### 3. Policy: merge lazily, at idle and on demand

Typing is analyzed as without merging: an automatic partial analysis is captured, run, and installed with no merge work, and its replies don't wait for a merge. Only a request that needs a complete snapshot checks whether the context's partial snapshot is current. Typing differs from `MERGE=0` in memory only (section 4). Each automatic analysis reserves, and its snapshot keeps, the bytes it sent for the open documents: admission counts each open document's bytes, and 64 more, once for the analysis and once for each snapshot that keeps them, so it can free a snapshot or refuse an analysis slightly sooner. The context also keeps its base, which admission frees first, before any snapshot. A unit test replays typing, with hover and definition requests, with merging on and off, and gets the same snapshots and the same messages to the client (`LspMerge:typing_replay`).

- **The base.** When a partial snapshot replaces a complete one, the context keeps the complete one beside it, as its base (`ProjectContext.base`), while the budget allows (section 4). A later partial snapshot keeps the same base. A new complete snapshot, fresh or merged, replaces it.
- **At idle.** When idle completion is due for a context whose current snapshot is partial ([ADR-0021, section 5](0021-partial-analysis-snapshots.md#5-idle-completion)), the server merges it into the base if it can, and installs the merged snapshot as the context's complete snapshot, and the supervisor's latest, with no worker analysis. Otherwise the idle completion's analysis runs as before.
- **On demand.** When a request needs a complete snapshot ([ADR-0021, section 4](0021-partial-analysis-snapshots.md#4-waiting-for-a-complete-snapshot)):
  - if the context's partial snapshot is current, with nothing of its own waiting or running, the server merges it and answers from the merged snapshot, or falls back to an urgent complete analysis. While another context's analysis or a job runs, the merge waits, since admission can't see what that analysis will install: the request queues an urgent complete analysis, and when nothing runs, the scheduler merges the snapshot instead of starting it, if the snapshot is still current;
  - if a partial analysis that typing started runs, the request waits behind it for an urgent complete analysis of its own, as with `MERGE=0`, so that the hover and definition requests waiting for the partial result are answered when it arrives; when nothing runs, the scheduler merges the partial snapshot instead of starting that analysis, if the snapshot is current, and otherwise starts it as below. The request joins a running partial analysis only if a request that needs a complete snapshot started it;
  - a waiting analysis that the request makes complete runs partial instead, if its inputs could be merged when it starts, and is merged on arrival. If an event scheduled the context while it ran, or its snapshot is no longer current, it is not merged: the request moves to the context's waiting analysis, made complete and urgent, which may again run partial and be merged.

  "Could be merged" means A, E, and the base's side of C and C' hold for the analysis's inputs. If the merge is then refused, the requests waiting for that analysis that don't need a complete snapshot are answered from its partial snapshot, as when an analysis that typing started arrives, and the request moves to an urgent complete analysis without a merge; if the analysis fails, the request and those waiting with it move there. That analysis's failure latches and reaches the request, as the failure of any complete analysis it waits for does. A partial analysis whose worker can't start fails at once as the complete analysis it stands for: its failure latches and reaches the request, as with `MERGE=0`. If an event schedules the context again before that analysis starts, whether it may run partial and be merged is decided again when it starts. If another request's listener already waits for it, the moved listener goes behind that one, and neither is notified before it ends. A request that needs a complete snapshot is never answered from a partial one, and never waits without bound.
- **Nothing changed.** A partial snapshot of the base's own bytes merges under section 1's unchanged-inputs rule, whatever the project's diagnostics. Opening a file as it is on disk makes one. So, usually, does typing that leaves a body unparseable: the method-body fallback then sends the file's last parseable text, which the base usually analyzed.

### 4. What snapshots keep, and memory

- **Sent texts.** Every automatic snapshot keeps the bytes it sent for each open document (`AnalysisSnapshot.sentTexts`), charged at 64 bytes plus their length, so that a later one can be compared with it. Admission reserves them at capture (`LspAnalysisInputs.reserveSentTexts`). Another open document's text is usually the same array.
- **Bases.** Admission counts every context's base beside the snapshots, and frees bases first: least recently used first, before any context's current snapshot. Bases count on both sides of its check, so admission never refuses an analysis that it would admit without them. Admission for a merge, and for an analysis that a request made partial so that it can merge, keeps the active context's base and frees only other contexts' bases, never their snapshots, so that a merge evicts nothing that the analysis it replaces would leave. A probe counts the bases that admission frees.
- **During a merge.** The base, the partial snapshot, and the merged snapshot are alive at once. Before merging, admission reserves room for the merged snapshot beside the other two: their charges together and the table lookups that the merge builds, which bound it. It frees other contexts' bases for that, and if they don't make room, the merge is refused and the analysis runs instead, under its own admission. Once installed, the merged snapshot replaces both.
- **Charges.** A merged snapshot is charged what the decoder would charge a result with the same tables and records (`AnalysisSnapshotCharges`), plus 1/64 and 1 KiB, and its lookups. Arrays it shares with its base count in full in each.

  A fresh analysis of the same program numbers its tables differently. Across the corpus, that made a fresh snapshot's charge at most 75 bytes, or 1.8% of a 4 KB program, larger than the merged one's own contents. The extra covers that, and every merged snapshot of the evidence runs was charged at least what a fresh analysis's was.
- **Statistics.** A merged snapshot's `collectUs` is the partial analysis's. Its `skippedUses` is what a fresh complete analysis would count: the base's when no file changed; the partial analysis's, which are the changed files', when the base skipped none; and otherwise unknown (-1), since snapshots don't keep each file's count. No program known skips any, and `--merge-check` reports a difference if one does.

### 5. Development

- `MERGE=0` (`AnalysisSnapshotMerge.DEFAULT=false`) builds a server that never merges, keeps no base, and keeps and reserves no sent texts, for A/B benchmarks, as `PARSE_REUSE=0` does for lean parsing.
- The `--stdio` development option `--merge-check` analyzes the sources of each merge completely, as a job that installs nothing, and logs any difference from the merged snapshot (`AnalysisSnapshotDiff`). The job is queued without starting the next analysis, since a merge can happen while a `workspace/symbol` request registers its waits, and whoever merged starts it.
- The server's benchmark probes add `merge_us`, `merged_bytes`, and `merged`, whose value says what asked for the merge (1 idle, 2 a current partial snapshot for a request, 3 the arrival of the analysis a request waited for); `merge_skipped`, whose value is 100 times that trigger plus why the merge didn't happen (`LspMergeRefusal`: no base, a base admission freed, each clause of the criterion, admission, or the merge); and `admit_base_freed_bytes` for each base that admission frees.

### Amendments to ADR-0021

- Section 2: a snapshot is also complete when a context's partial snapshot was merged into its base.
- Section 4: a request that needs a complete analysis merges a current partial snapshot, if it can, at once or, while another analysis or a job runs, once none does; and makes a waiting one complete, which runs partial and is merged if it could be when it starts.
- Section 5: an idle completion is a merge, with no worker analysis, when the context's partial snapshot can be merged into its base.
- Section 7: admission counts bases and frees them first, reserves the bytes a snapshot keeps for its open documents, and admits a merge with room for its result.

## Consequences

- Typing replies don't change: no merge work is done on their path, and the base and the sent texts only cost memory (sections 3 and 4). The benchmark results are in [benchmarks.md](../benchmarks.md#merging-partial-analyses-2026-12-07).
- After body edits in a project whose diagnostics all lie in the edited bodies, a pause merges the latest partial snapshot instead of analyzing every file, and a request that needs a complete snapshot gets a merge instead of an analysis. That holds once the project has had one complete analysis, from a pause or a request, and while admission keeps its base. Keys that leave a body unparseable merge under the unchanged-inputs rule. On the Aeneas sources, the first `references` request after such an edit took 5.0 ms instead of 225 ms, and in an editing session with pauses of about 1.5 seconds between keys the worker ran 56 analyses instead of 103, for 4.7 s instead of 15.3 s.
- A merge costs the server about 4 ms on the Aeneas sources and the Wizard project when its base is itself a merged snapshot, and about 9 ms when the base is a fresh complete analysis, half of it building the lookups of the base's tables. It also costs one parse of each changed file in each version, 0.4 to 2 ms for files of 8 to 144 KB. Those costs fall at idle or on a request that would otherwise wait for an analysis of every file.
- A context keeps a second complete snapshot while its current one is partial: about 13 MB for the Aeneas sources. Under the 32 MiB budget, a workspace that edits several large projects keeps few bases, and those projects get the idle completion's analysis as before.
- In a project with any error outside the bodies being edited, only partial snapshots of the base's own inputs merge, such as the fallback's while a body doesn't parse. Its parseable edits behave as under ADR-0021. So do an edit outside bodies, a changed closed file, and a parse failure outside a body.
- The unchanged-inputs rule rests on the worker analyzing identical inputs identically, which its guard checks for the diagnostics only. A worker whose analysis of the same inputs differed in its other data but not its diagnostics would merge silently. `--merge-check` and the evidence runs compare such merges with fresh complete analyses.
- The criterion rests on how the pinned Aeneas verifies. A pin bump must run the probe's edit sets and chains again (`AnalysisSnapshotMerge` and `AnalysisBodyOutline` tests cover the cases that refuted weaker criteria).
- Wrong merged data would be silent. `--merge-check` and the merge unit tests, which compare merged snapshots with fresh complete analyses deeply, are the guard. The comparison (`AnalysisSnapshotDiff`) reads every field of every declaration, including those that only records name, so that a stale comment span shows, and the resolved type wherever a snapshot reads one. It leaves out only what differs between two analyses of one program by design: the generation, the statistics other than skipped uses, the charges, the server's records of the inputs, and each declaration's resolved-type default, an encoding choice that a merged snapshot keeps from its base.

## Alternatives considered

- **Merging every eligible automatic analysis as it arrives (policy P, this decision's first version).** The snapshot stayed complete while the user typed inside bodies, and no idle completion ran. But the merge, and its plan at capture, sat on the reply path of typing. LazyVim recordings on a Wizard engine checkout's 225-file unit-test project in a 12-project workspace, with `MERGE=0` against policy P, two sessions each, in both orders, showed:

  | Median per session | `MERGE=0` | Policy P |
  | --- | ---: | ---: |
  | Semantic tokens | 72 / 78 ms | 84 / 87 ms |
  | Inlay hints back after a typing burst | 214 / 223 ms | 239 / 241 ms |
  | Completion names | 86 / 87 ms | 92 / 89 ms |
  | Inlay hints, 90th percentile | 137 / 141 ms | 166 / 159 ms |
  | Worker CPU | 31.8 / 31.2 s | 27.7 / 27.8 s |

  On that project the merge took 6.2 ms at the median, 11.3 ms at the 90th percentile, and 39.8 ms at most, besides the plan at capture. The session edited files of three projects, whose complete snapshots (12.5 to 14 MB each) and the 16 MiB reservation don't fit the 32 MiB budget together, so the contexts evicted each other's snapshots, and only 64 of 349 automatic analyses merged; every capture refusal was a missing or partial base, none the criterion.
- **Merging only when a request needs a complete snapshot.** It keeps typing as before too, but each pause still runs the idle completion's analysis of every file, which a merge at idle replaces.
- **A worker-side cache of collected data, re-encoding a full result.** It saves only the collection, about 75 ms of 220. Encoding and decoding remain. Its live heap, about the size of a decoded snapshot, would add about 4 ms to each of the worker's two forced collections per analysis (0.47 ms per live MB measured), partial analyses included.
- **A delta result with tables mirrored in the worker.** It saves about the same as the merge, but needs a protocol change, worker state that a replacement or another context loses, and either stable numbering, which every snapshot consumer that assumes one site run per file would have to follow, or the same re-indexing that the merge does in 1 to 1.4 ms.
- **An interface criterion,** comparing the changed file's non-local declarations. It allows more edits, such as whitespace between declarations, but the refutations in section 1 show that it misses privacy, elided signatures, and inference order.
