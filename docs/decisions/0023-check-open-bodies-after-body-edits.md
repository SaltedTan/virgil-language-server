# 0023. Check only the open files' bodies after edits inside bodies

- Status: Accepted
- Date: 2026-12-24
- Discussion: [#708](https://github.com/SaltedTan/virgil-language-server/issues/708); amends [ADR-0021](0021-partial-analysis-snapshots.md)

## Context

A partial analysis ([ADR-0021](0021-partial-analysis-snapshots.md)) collects occurrences only for the open documents, but type-checks every method body of the program, because its diagnostics are the whole program's. That is most of what remains of it. In recorded LazyVim sessions on a Wizard engine checkout's 225-file unit-test project, checking every body took 23 of the 55 ms that a partial analysis's round trip took.

Most keystrokes are inside a method body. Such an edit changes nothing that another file can name, so the bodies of the closed files are checked again only to report the errors they had before.

Other language servers use this too. gopls reports the diagnostics of the packages just edited first and the rest of the workspace's after a delay (`diagnosticsDelay`, 1 second by default), and an edit inside a function body doesn't make it check the importing packages again, since what they read of the package is unchanged. rust-analyzer keeps function bodies out of what other files' analysis depends on, by an invariant of its design.

## Decision

After edits that stayed inside block bodies, a partial analysis type-checks only the open files' bodies, and the server takes the closed files' diagnostics from the last analysis that checked every body. Every other analysis checks every body, as before. Diagnostics still cover the whole program, and none arrives later than it did.

### 1. When bodies are skipped

The **reference** is the context's last analysis that checked every body, partial or complete (`ProjectContext.checked`). An analysis can become it only if its program parsed and it reported fewer errors than Aeneas's limit of 15, at which verification stops.

A partial analysis skips the closed files' bodies when all of these hold for its captured inputs and the reference's (`LspCheckedProgram.refusal`):

- the same paths, in the same order;
- every file closed in either has the same length and XXH64 hash;
- every changed file was open in both, parses alone in both versions, and has the same bytes outside its block bodies and the same names `void` and `Pointer` in them. This is [ADR-0022](0022-merge-partial-results.md#1-when-a-partial-snapshot-may-be-merged)'s comparison (`AnalysisBodyOutline.sameOutside`);
- the reference has no error outside block bodies, in any file.

So a changed signature, field, or `=>` body, a file that doesn't parse, a file changed on disk, and a file opened or closed with different text each make the analysis check every body, and its result becomes the new reference. The reference and the latest inputs are compared directly, so any number of edits can lie between them. A project revision with other options or files makes a new context, which has no reference.

ADR-0022 argues why such edits leave what other files see the same, and tested it. A closed file's diagnostics depend on its own text, which is unchanged, and on those declarations.

The last condition is there because some inference depends on which body uses a member first: which member an inference cycle is entered from, and whether an initializer that names `this` is checked from its constructor. Both report their errors outside bodies, so skipping bodies could lose such an error or keep one that an edit fixed.

The reference can also lack such an error where skipping bodies adds one. So when an analysis that skipped bodies reports an error outside block bodies, in any file, the context is marked as depending on the skipped bodies (`ProjectContext.orderDependent`). Its analyses then check every body until an edit outside bodies, or another of the changes above, clears the mark. That one result is still published, so the extra error can show until the next keystroke or the complete analysis after a pause, whichever is first.

### 2. The request

`ANALYZE` gets the flag `CHECK_SELECTED` (16), in protocol version 20. It requires `SELECT_FILES`, and makes the worker type-check only the selected files' bodies, with the verification that completion's queries already use ([Query verification](../architecture.md#query-verification)), extended from one file to several. All of verification's other steps still cover every file, and members whose types are inferred still get them, so errors in declarations are always current. `RESULT` is unchanged.

### 3. Completing the diagnostics

Before anything reads the result, the server completes its diagnostics (`LspBodyChecks.merge`): the open files' come from the result, in the places the reference's had, and the closed files' from the reference. An error that the result reports in a closed file and the reference lacks is added. The snapshot then counts as verified only if the completed list is empty, which rename's [eligibility](../architecture.md#prepare-rename) relies on, and merging (ADR-0022) reads the completed list too.

### 4. Memory

The reference keeps the texts sent for the open documents, the other files' lengths and hashes, and the diagnostics. It is charged for each source, four times each open document's text, which covers its outline, and each diagnostic: about 230 KB for the Wizard unit-test project. The references of all contexts have a budget of their own, 5 MiB, which one project with the most open text that the server accepts fits. A new reference drops other contexts', least recently used first, until all fit. A context without one checks every body in its next partial analysis.

The snapshot budget doesn't count them. The server's 200 MiB heap leaves 100 MiB for live data, against 32 MiB of snapshots, so there is room.

### 5. Development

`BODY_CHECKS=0` (`LspBodyChecks.DEFAULT=false`) builds a server that always checks every body, for A/B benchmarks. The server probes `body_checks` and `body_checks_us` give the reason and the time of each decision ([benchmarks](../benchmarks.md)). Reason 6 is an error outside bodies in the reference, and 7 is the mark of section 1.

### Amendments to ADR-0021

- Partial analyses no longer always verify the whole program. After edits inside bodies they verify its declarations and the open files' bodies.

## Evidence

An in-process probe applied each generated edit to a program, analyzed it with every body checked and with only the edited files' bodies checked, completed the second's diagnostics from the unedited program's, and compared them with the first's. It used the edit kinds of ADR-0022's probe, and compared the encoded snapshots, which hold hover types, hints, and tokens, as well.

| Set | Edits | Skip bodies | Diagnostics differ | Of those, at the error limit |
| --- | ---: | ---: | ---: | ---: |
| Aeneas sources | 951 | 375 | 2 | 2 |
| Wizard unit-test project | 951 | 375 | 1 | 1 |
| 184 small programs | 8,985 | 891 | 4 | 4 |
| Targeted programs | 129 | 85 | 9 | 0 |

- **At the error limit.** Aeneas stops at 15 errors. A full check then reports the first 15 in its order, and the completed list can also hold closed files' errors that it stopped before. The extra errors are real.
- **Targeted programs.** All 9 add one error outside a body, a "duplicate value" in a match on a typed literal constant, and the mark of section 1 detects all of them.
- In 10 further edits of the small programs and 2 of the targeted ones, the list holds the same diagnostics in another order.
- The encoded snapshots are otherwise equal in every edit that skips bodies, apart from those at the error limit.

Without the condition on errors outside bodies, 1,407 of the small programs' edits would skip bodies, and the lost and stale errors of section 1 would occur. The condition costs nothing on the Aeneas and Wizard sets, which have no errors.

Merging refuses a partial snapshot at the error limit or with an error outside the edited bodies, so in both cases the analysis that follows a pause in typing is a full one, which replaces the list about 1 second after the last key.

The same probe measured what skipping bodies without a comparison would do. Among the edits that parse and are not inside bodies, the closed files' diagnostics would be out of date for 92 of 525 on the Aeneas sources, 95 of 520 on the Wizard project, and 166 of 1,407 small-program edits.

## Consequences

- While typing in a body, a partial analysis is about 30% shorter, and the replies that wait for it arrive sooner ([measurements](../benchmarks.md#checking-only-the-open-files-bodies-2026-12-24)).
- An edit to a signature, or any other edit outside bodies, takes as long as before.
- A project with an error outside any method body, such as an unresolved field type, checks every body until it is fixed.
- With every file of a project open, its analyses are complete and nothing changes.
- Each decision costs the server a comparison of the closed files' hashes and a parse of each changed file, about 0.5 ms at the median.
- The diagnostics of files that the editor hasn't opened now rest on ADR-0022's comparison as well as on verification. A pin bump must run this probe with ADR-0022's.

## Alternatives considered

- **Always check only the open files' bodies, and the rest after a pause** (#708's first proposal, and what gopls does between packages). It is as fast while typing in bodies, and faster after other edits. But after a signature change, the errors it causes in closed files would appear only about a second after the last key, and the ones it fixes would stay until then. In a recorded session of a prototype of it, a partial analysis's round trip took 37.9 ms on average, against 38.3 ms with this decision's prototype, so the delay would buy little.
- **Charge the references to the snapshot budget.** A workspace of several projects keeps that budget nearly full, because admission frees only as much as each analysis needs.
  - Freed before snapshots, the references were gone when they were needed: in a recorded session with 12 projects, 189 of 274 partial analyses found none.
  - Freed after them, or reserved at capture, a record that only saves time could evict another visible project's snapshot, or refuse an analysis.
- **Compare declarations rather than the bytes outside bodies.** It would skip bodies after whitespace or comment edits between declarations too, but ADR-0022 refuted it: it misses privacy, elided signatures, and inference order.
- **Reuse the checks of unchanged files inside the worker.** It could make open files' bodies cheaper as well, but Aeneas's types and members belong to one compilation, so nothing it checked can be kept across analyses without changing the compiler.
