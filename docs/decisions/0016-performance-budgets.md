# 0016. Performance budgets

- Status: Accepted, amended 2026-11-29 ([the worker runs on its own core](#amendment-2026-11-29)) and 2026-12-10 ([targets for `references_after_edit`](#amendment-2026-12-10))
- Date: 2026-11-03
- Discussion: [#345](https://github.com/SaltedTan/virgil-language-server/issues/345)

## Context

The [roadmap](../../ROADMAP.md#v10-is-ready-when) makes defined performance budgets a v1.0 requirement: budgets based on published benchmark fixtures that pass in CI or scheduled runs. The proposal in [performance-budgets.md](../performance-budgets.md) recorded measured baselines and candidate targets for the three benchmark fixtures (small, util, Aeneas) on the reference host, with every number traceable to a raw capture. It came from [#345](https://github.com/SaltedTan/virgil-language-server/issues/345), and its numbers were re-measured at revision `139db84582d7f230bd28e3609d2699a200878fe1` in [PR #452](https://github.com/SaltedTan/virgil-language-server/pull/452). The document's [adoption decision table](../performance-budgets.md#adoption-decision-table) left the adoption to the maintainer.

## Decision

On 2026-11-03 the maintainer adopted the proposal in [performance-budgets.md](../performance-budgets.md) exactly as proposed, with every row of its adoption decision table and its proposed values unchanged:

- **Exact numeric rows:** the target tables at revision `139db84582d7f230bd28e3609d2699a200878fe1` on the i7-14700KF reference host, CPU 12.
- **Platforms:** Linux x86-64 only; macOS/Rosetta unmeasured.
- **Noise and sample policy:** 30 measured operations per cell, p50/p95, no trimming; a second run before any failure is declared.
- **Memory envelope:** server 256 MiB HWM, worker 256 MiB HWM, 512 MiB largest simultaneous total.
- **Enforcement mode:** advisory; no CI gate enabled.
- **Exception and retest authority:** the maintainer.

The failure and retest procedure and the baseline-change procedure in [performance-budgets.md](../performance-budgets.md) are adopted with it. That document is the source of the target numbers; this ADR does not copy them.

What the adoption does not cover:

- No CI gate is enabled, and no workflow, test setting, heap, or code changes with it.
- The thresholds of [#347](https://github.com/SaltedTan/virgil-language-server/issues/347) (a >5% per-scenario allocation increase, new worker collections in clean analyses, the <2 MiB semispace-headroom warning, scenario exclusions, and its baseline-migration rules) are not in the adopted table. #347 may now be implemented and calibrated, but enabling its gate needs the maintainer's separate approval of its resource-policy file.
- The v1.0 readiness clause for performance budgets still needs a run of a candidate checked against the adopted table; no candidate has been checked yet.

## Consequences

- Enforcement is advisory on the reference host only: the calibrated absolute checks are meaningful only on the i7-14700KF reference host (CPU 12, pinned, warm file caches, the recorded build and corpus), and no check is enabled by this decision.
- A baseline change needs the recorded baseline-change procedure: a recorded decision by the maintainer, a new capture with the same settings at the new revision, and an update to the document's evidence and baseline tables.
- macOS/Rosetta remains unmeasured, so there is no macOS target and the cross-platform qualification is incomplete.
- The gate of [#347](https://github.com/SaltedTan/virgil-language-server/issues/347) needs its own approval of its resource-policy file; it is not part of this adoption.
- Changes to workflows, dependencies, or suite-wide test settings that would enable a gate need a human merge.

## Alternatives considered

- **Enable a CI gate with the adoption.** The proposal set enforcement to advisory. Its [Enforcement](../performance-budgets.md#enforcement) section finds the absolute checks meaningful only on the reference host, and records no evidence that supports a timing gate on the hosted runners of the scheduled comparison.

## Amendment (2026-11-29)

For [#643](https://github.com/SaltedTan/virgil-language-server/issues/643), the maintainer amended the reference environment: the benchmark client and the server run on CPU 12, as before, and the analysis worker runs on CPU 14 (`--cpu 12 --worker-cpu 14`). CPUs 12 and 14 are on separate physical cores of the i7-14700KF reference host; CPU 13 is CPU 12's hyperthread sibling, and CPU 15 is CPU 14's.

With all three processes on CPU 12, the worker's forced collection after each Aeneas analysis, about 20 ms ([PR #290](https://github.com/SaltedTan/virgil-language-server/pull/290)), ran on the CPU that the server answers from. `definition`, `hover`, and `references` samples sometimes took 1 to 4 ms instead of 0.2 to 0.8 ms and missed their p95 targets. That setup measured the worker's collection, not the server: on a user's machine, the worker runs on another core. Four alternating Aeneas captures of the 1.0.0 benchmark build (`18cd1325`), with each worker moved to CPU 14 as it started in two of them, compared the two setups:

| Run | Slow samples (`definition` / `hover` / `references`, over 0.6 / 0.6 / 1.2 ms) | `references` p95 | `completion_hit` p50 |
| --- | --- | --- | --- |
| All on CPU 12, run 1 | 0 / 2 / 3 of 30 | 1.911 ms | 6.06 ms |
| Worker on CPU 14, run 1 | 0 / 0 / 0 | 0.913 ms | 3.17 ms |
| All on CPU 12, run 2 | 0 / 1 / 2 | 1.465 ms | 5.97 ms |
| Worker on CPU 14, run 2 | 0 / 0 / 0 | 0.897 ms | 3.16 ms |

With the worker on its own core, 0 of 180 navigation samples were slow, compared with 8 of 180 with all three processes on CPU 12. The median of `completion_hit`, which also waited for the collection, halved, and the analysis cells were 2 to 3% faster. `prepareRename` stayed at 11.7 ms, so its wait for the worker isn't caused by sharing the CPU.

The amendment changes only where the benchmark runs the worker. The adopted targets, the noise and sample policy, the memory envelope, and the enforcement mode don't change. The measured baselines in [performance-budgets.md](../performance-budgets.md#measured-baselines) were recorded with the worker on CPU 12 and stay so until the next capture refreshes them and the drift tables. `scripts/bench-lsp.py`, `scripts/bench-memory-soak.py`, and `scripts/bench-tolerance.py` take `--worker-cpu`, which moves every worker, including replacements, onto that CPU, records it in the capture, and fails the capture if a worker isn't moved ([Run](../benchmarks.md#run)).

## Amendment (2026-12-10)

The maintainer adopted targets for the benchmark's `references_after_edit` scenario, which times the first every-file request after an edit ([benchmark guide](../benchmarks.md#complete-snapshots)). The scenario was added on 2026-12-06 with [ADR-0021](0021-partial-analysis-snapshots.md), after the adoption, so the adopted tables had no row for it.

The rows come from the 2026-12-10 capture at revision `244fa177821e75e6383af98bd8538fa205ab6525`, in the reference environment of the 2026-11-29 amendment, with 30 measured operations per cell. Each sample in that capture used one merge with no worker transaction. The targets follow the adopted margin policy. ([2026-12-10 baseline](../performance-budgets.md#references_after_edit-budgetsjson-of-2026-12-10), [target tables](../performance-budgets.md#targets), [ADR-0022](0022-merge-partial-results.md))

The amendment adds these rows only. The other targets, the reference environment, the noise and sample policy, the memory envelope, and the enforcement mode don't change, and the other measured baselines stay those of 2026-11-29. The resource checks exclude the scenario whether it merges, uses an already complete snapshot, or waits for one complete analysis when merging is unavailable or refused. ([Resource checks](../benchmarks.md#resource-checks))

## Amendment (2027-01-02)

The Intel Core i7-14700KF Linux x86-64 reference host has been retired. The 2026-11-29 and 2026-12-10 absolute latency and memory baselines in [performance-budgets.md](../performance-budgets.md) remain historical records of that host and cannot be recaptured on the same hardware until a new Linux x86-64 reference host is designated and baselined under the baseline-change procedure.

Ongoing regression detection continues through the enforced allocation and resource checks (`test/benchmarks/resource-policy.json` in `.github/workflows/benchmarks.yml` on `ubuntu-24.04` and `macos-15`) and interleaved A/B comparisons (`scripts/bench-lsp.py --exe A --exe B`) on the same machine.
