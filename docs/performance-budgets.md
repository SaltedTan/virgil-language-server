# Adopted performance budgets

These performance budgets record measured
baselines and adopted targets for the roadmap's requirement that published
performance budgets pass in CI or scheduled runs. The maintainer adopted the
original numbers, the reference environments, and the enforcement policy on
2026-11-03 ([ADR-0016](decisions/0016-performance-budgets.md)). Enforcement
of these latency and memory targets is advisory; no workflow, test setting,
heap, or code changed with the adoption.

| Item | Status |
| --- | --- |
| Adoption | Adopted |
| Original adoption date | 2026-11-03 |
| Target amendment date | 2026-12-10 ([`references_after_edit`](decisions/0016-performance-budgets.md#amendment-2026-12-10)) |
| Measured baselines | 2026-11-29, with the worker on CPU 14; `references_after_edit` on 2026-12-10 |
| Reference host | Retired (2027-01-02); baselines below are historical until a new Linux x86-64 reference host is designated ([ADR-0016 amendment](decisions/0016-performance-budgets.md#amendment-2027-01-02)) |
| Authority | The maintainer, per [ADR-0016](decisions/0016-performance-budgets.md) |

## Evidence

> **Note (2027-01-02):** The Intel Core i7-14700KF reference host below has been retired ([ADR-0016 amendment](decisions/0016-performance-budgets.md#amendment-2027-01-02)). The 2026-11-29 and 2026-12-10 captures remain historical records; ongoing regression checks rely on CI's enforced `test/benchmarks/resource-policy.json` checks on `ubuntu-24.04` and `macos-15` and same-host interleaved A/B runs (`scripts/bench-lsp.py --exe A --exe B`).

The [measured baselines](#measured-baselines), except for the
[`references_after_edit` rows](#references_after_edit-budgetsjson-of-2026-12-10),
come from captures that ran on 2026-11-29 (UTC) on the host of the
[reference baseline](benchmarks.md#reference-baseline): an Intel Core i7-14700KF
(28 logical CPUs), Linux `7.0.0-44-generic` x86-64/glibc 2.43, Python
3.14.4. The benchmark client and the server ran on CPU 12 and the analysis
worker on CPU 14, a separate physical core, both with governor `powersave`
(`--cpu 12 --worker-cpu 14`). That has been the reference environment since
the maintainer decided it for
[#643](https://github.com/SaltedTan/virgil-language-server/issues/643)
([ADR-0016 amendment](decisions/0016-performance-budgets.md#amendment-2026-11-29)).
The executables came from `make bench-build` at source revision
`b987c84cb25036fe4baa753f384f0c2d789778a3` (`v1.0.0-4-gb987c84cb250`),
whose server and worker sources are those of 1.0.0, with pinned Virgil
`4aa91254616288250b79b5456073107848ad6f39`, the default 384 MiB worker heap
(402,653,184 bytes), the server's default 200 MiB heap, and the runtime's
collector compiled with the global register allocator
([ADR-0015](decisions/0015-gc-global-register-allocation.md)). Binary SHA-256
hashes: server `a661fb0c237d5b463261386722fe64b0fa061e6bab8330a0bb9b2872d146f789`
(1,059,928 bytes), worker `2b7ef17c4c983459ed629fe33616ebe9ef3381346554b7ee8615aa380411d2b1`
(998,464 bytes). The corpus manifest SHA-256 was
`bd603842ddc94b638349204e87b2b9793574c25f743570b1dfe49bd02fa886ab`, the
corpus pinned for Virgil `4aa91254`.

The original targets come from earlier captures at revision `139db845`, on
2026-11-03 with the worker on CPU 12. The [adoption
captures](#adoption-captures-2026-11-03) section records them, and
[Changes since the 2026-11-03 capture](#changes-since-the-2026-11-03-capture)
compares the two November sets. The `references_after_edit` targets come
from the [2026-12-10 capture](#references_after_edit-budgetsjson-of-2026-12-10).

| Capture | Command | Raw JSON |
| --- | --- | --- |
| Full scenarios | `python3 scripts/bench-lsp.py --exe build/bench/virgil-lsp --blocks 6 --operations 5 --warmups 2 --cpu 12 --worker-cpu 14 --require-probes --output budgets.json` | `budgets.json` |
| First semantic diagnostics | `python3 scripts/bench-lsp.py --exe build/bench/virgil-lsp --first-semantic --blocks 6 --operations 5 --warmups 2 --cpu 12 --worker-cpu 14 --require-probes --output first-semantic.json` | `first-semantic.json` |
| Error-result workload | `python3 scripts/bench-lsp.py --exe build/bench/virgil-lsp --project aeneas --error-result --require-probes --cpu 12 --worker-cpu 14 --blocks 6 --operations 5 --warmups 2 --output error-result.json` | `error-result.json` |
| Memory soak | `python3 scripts/bench-memory-soak.py --exe build/bench/virgil-lsp --cpu 12 --worker-cpu 14 --work-dir soak-work --output soak.json` | `soak.json` |

The three `bench-lsp.py` captures ran under the shared benchmark
lock, each with six process blocks, two warmups, and five measured
operations per scenario per block, so that each of their latency cells
summarizes 30 measured operations. The soak ran 80 measured cycles after two
warmup cycles. Every capture passed its correctness checks. The helper moved
every worker to CPU 14 (126, 252, and 42 in the three `bench-lsp.py` captures
and 4 in the soak). The largest recorded estimates of CPU time before the
move (`cpu_before_move_ns`) were 0.72 ms across the three `bench-lsp.py`
captures and 2.55 ms in the soak. The [benchmark guide](benchmarks.md#run)
explains what the estimate can miss. No capture reported a placement problem,
no sample was removed, and no capture was rerun.

The one-minute load average was 1.2, 3.3, 3.3, and 3.6 when the four
captures started, counting the previous capture's own processes. A sampler
pinned to CPU 20 found other processes using 90 to 220 ms of CPU 12 and 10 to
40 ms of CPU 14 during each capture, under 0.2% of either CPU. The raw JSON
files, the build log, the load log, and the binary hashes are retained
outside the repository in `$HOME/.t3/scratch-virgil/budgets-2026-11-29/bench/`.

An earlier recapture the same day, at `f5bde288`, stopped at its
first-semantic capture: its placement check rejected a worker recorded with
6.23 ms of CPU time before its move. The helper then read that time after
moving the worker, so it also counted time the worker had run on CPU 14
before the helper's read;
[#648](https://github.com/SaltedTan/virgil-language-server/pull/648) fixed
that. This set replaced the earlier one wholesale, which is retained in
`bench-f5bde288/` beside it.

The [memory soak record in `docs/benchmarks.md`](benchmarks.md#memory-soak)
was measured at revision `500b9f53` with different server and worker binaries,
so it does not match this revision, build, and corpus. The soak was rerun
with the bounded tool above; its results follow.

The `references_after_edit` scenario is newer than these captures. Its
[baseline](#references_after_edit-budgetsjson-of-2026-12-10) and
[targets](#targets) come from one more capture, on 2026-12-10 (UTC) on the
same host, with the same placement and the "Full scenarios" command above,
under the shared benchmark lock. The executables came from `make bench-build`
at source revision `244fa177821e75e6383af98bd8538fa205ab6525`
(`v1.0.0-45-g244fa177821e`), the first revision that answers this scenario
by merging ([ADR-0022](decisions/0022-merge-partial-results.md)), with the
same pinned Virgil, heaps, and corpus. Binary SHA-256 hashes: server
`25b4846ac4be2b82c8abf32e86be63a600de1d8dbcfcd7e4d5ff2e9bf68ca2ec`
(1,180,016 bytes), worker
`68d11b414ebae7630685baecf7bcd7d7a31011132a8d366fcc8a715c1bd00560`
(1,032,504 bytes). The capture passed its correctness checks, the helper
moved all 126 workers to CPU 14, with at most 0.86 ms of CPU time before a
move, and no sample was removed. The one-minute load average was 0.8 when it
started, and the sampler found other processes using 340 ms of CPU 12 and
40 ms of CPU 14 during its 83 seconds. Only the `references_after_edit` rows
are taken from this capture: its other rows don't replace the 2026-11-29
baselines, and each of them met its target. The raw JSON, the build log, the
load log, and the binary hashes are retained outside the repository in
`$HOME/.t3/scratch-virgil/budgets-2026-12-10/bench/`.

## Changes since the 2026-11-03 capture

Between the [adoption captures](#adoption-captures-2026-11-03) at `139db845`
and the 2026-11-29 captures at `b987c84c`, 31 commits changed `src/`, across
the releases from 0.1.0-alpha.6 to 1.0.0. The Virgil pin moved from
`b86f43f1` to `4aa91254`
([#590](https://github.com/SaltedTan/virgil-language-server/pull/590)), which
changed the Aeneas corpus and the soak's fixture. The kernel moved from
`7.0.0-42-generic` to `7.0.0-44-generic`, and the worker moved to CPU 14
([#646](https://github.com/SaltedTan/virgil-language-server/pull/646)). No
cause below was ablated.

The captures of the 1.0.0 candidate, `18cd1325`, on the same day ran the
same server and worker sources with the worker on CPU 12, as recorded in the
[readiness ledger](v1-readiness.md#the-100-record). The capture sets differ
mainly in the worker's CPU, with other differences in the benchmark tooling,
the build's path and revision strings, and the host's other load. The
effect of the worker's CPU on Aeneas navigation and `completion_hit` was
established by alternating runs of one build, recorded in the [ADR-0016
amendment](decisions/0016-performance-budgets.md#amendment-2026-11-29).
The worker reports each post-send collection with its next request. In the
CPU 14 captures, every Aeneas scenario that reports it except `rename` showed
10.4 to 10.5 ms of wall time at p50, within 0.2 ms of its 10.3 ms of CPU
time, against 20.2 ms of wall time in the 1.0.0 captures, where the worker
shared CPU 12 with the server decoding the result. The collection reported
during `rename` took 8.0 ms of wall time against 14.3 ms. By the rules below,
these cells moved against the 1.0.0 captures; every other cell, the analyses
included, did not:

| Cell | 1.0.0, worker on CPU 12 | 2026-11-29, worker on CPU 14 |
| --- | ---: | ---: |
| Aeneas `hover` p95 | 2.137 ms | 0.187 ms |
| Aeneas `definition` p95, error-result capture | 2.045 ms | 0.225 ms |
| Aeneas `completion_hit` p95 | 7.478 ms | 3.809 ms |
| Aeneas `completion_hit` p95, error-result capture | 6.826 ms | 3.822 ms |
| util `completion_hit` p95 | 1.087 ms | 0.860 ms |
| small `rename` p50 / p95 | 0.482 / 0.509 ms | 0.406 / 0.455 ms |
| small `reused_analysis` p50 | 0.175 ms | 0.139 ms |
| small `semantic_diagnostic` p50 | 202.062 ms | 200.648 ms |
| small `syntax_diagnostic` p95 | 0.089 ms | 0.078 ms |

Aeneas `completion_hit` p50 fell from 6.054 to 3.135 ms. Its p10–p90
intervals overlap only because the 1.0.0 capture's p10 was 3.247 ms.

A latency p50 counts as moved when the two captures' p10–p90 intervals are
disjoint, the test the [scheduled
comparison](benchmarks.md#scheduled-comparison) uses. A p95 counts as moved
when the two captures' p90-to-maximum ranges are disjoint and it changed by
more than 10%. The raw files of the adoption captures are gone, so their
maxima are unknown: against them, a lower p95 is tested exactly, because
the new maximum must be below the old p90, but a higher p95 can't be
confirmed. A memory value counts as moved when it changed by more than its
spread across sessions or workers in this capture, the adoption captures'
spread being unknown, and a frame length, corpus count, or charge when it
changed at all. The cells that moved against the adoption captures, with
the likely cause:

| Cell | 2026-11-03 | 2026-11-29 | Likely cause |
| --- | ---: | ---: | --- |
| Aeneas `completion_hit` p95 | 19.107 ms | 3.809 ms | No hit took more than 5.8 ms, so this capture had no 17 to 23 ms tail. A temporary probe traced the same slow-hit pattern in an earlier build to a server collection ([#433](https://github.com/SaltedTan/virgil-language-server/issues/433)). The benchmark has no server collection probe for cache hits, so the fast hits only suggest that they avoided a collection. The alternating runs above show that moving the worker also reduces median latency for this request. In the 2026-11-03 capture, the fourth measured hit of each block took 17.0 to 19.4 ms. The 1.0.0 captures' slowest hit took 8.4 ms. In the 1.0.0-rc.1 captures, the fourth hit of every block took 17.7 to 23.2 ms. The tail varies between builds, and this p95 can return to about 20 ms. Its p50 fell from 6.226 to 3.135 ms, and the p10–p90 intervals overlap only because the old p10 was 3.400 ms. |
| small `rename` p50 | 0.470 ms | 0.406 ms | Not identified. Possibly the worker on CPU 14: it moved the same way against the 1.0.0 captures, but no controlled run measured the small project. |
| small `semantic_diagnostic` p50 | 202.192 ms | 200.648 ms | Not identified. Possibly the worker on CPU 14: it moved the same way against the 1.0.0 captures, but no controlled run measured the small project. |
| small `syntax_diagnostic` p95 | 0.091 ms | 0.078 ms | Not identified. Possibly the worker on CPU 14: it moved the same way against the 1.0.0 captures, but no controlled run measured the small project. |
| util `fresh_analysis` p50 | 14.976 ms | 16.480 ms | Not identified. The same server source measured 15.191 ms (p10–p90 14.914 to 16.315 ms) in the 1.0.0 captures and 16.181 ms in the stopped recapture at `f5bde288`. The [drift comparison of 2026-11-21](benchmarks.md#drift-since-the-budget-baseline-2026-11-21) found rebuilds of `139db845` itself measuring up to 7% above its adoption values. |
| util `semantic_diagnostic` p50 | 218.684 ms | 214.169 ms | Not identified. The 1.0.0 captures' 220.081 ms overlaps both. |
| Aeneas `error_analysis`, `fresh_analysis`, `reused_analysis`, and `semantic_diagnostic` p95, error-result capture | 457.413, 521.058, 496.516, and 673.821 ms | 320.065, 367.710, 315.684, and 514.046 ms | Other work on the host slowed the adoption error-result capture's last four blocks ([adoption captures](#adoption-captures-2026-11-03)). This capture's blocks were even: its `error_analysis` block medians were 299.5 to 314.9 ms. |
| small first semantic, worker HWM | 950,272 bytes | 966,656 bytes | The worker executable grew from 927,936 to 998,464 bytes. |
| Aeneas corpus | 208 files, 3,068,198 bytes, 84,272 lines | 208 files, 3,070,435 bytes, 84,316 lines | #590. |
| Aeneas RESULT frame, fresh, reused, and rename analyses | 4,379,351 bytes | 4,381,849 bytes | #590's corpus and the server's changes are possible contributors. These frames use file IDs. |
| Aeneas RESULT frame, semantic diagnostic | 4,379,601 bytes | 4,382,105 bytes | #590's corpus, the longer checkout path in the encoded diagnostics, and the server's changes are possible contributors. Their effects were measured together. |
| Aeneas RESULT frame, `error_analysis` | 4,510,920 bytes | 4,513,428 bytes | Same contributors as for the semantic diagnostic frame. |
| Aeneas RESULT frame, `completion_miss` | 62,959 bytes | 62,961 bytes | #590's corpus and the server's changes are possible contributors. The query-only frame uses file IDs. |
| Aeneas snapshot charge | 13,113,155 bytes | 13,121,331 bytes | #590's corpus, the longer file paths and URIs, and the server's changes are possible contributors. Their effects were measured together. |
| Soak server RSS and HWM | 210,599,936 bytes | 210,673,664 bytes | Not identified. |
| Soak worker HWM, four workers | 193,957,888 to 193,966,080 bytes | 194,121,728 to 194,129,920 bytes | Not identified; the worker executable is 70,528 bytes larger. |
| Soak largest sum of RSS in one pass | 404,566,016 bytes | 404,803,584 bytes | The server's and the workers' HWM above. |
| Soak worker live bytes after collection | 180,816 bytes | 195,888 bytes, 180,816 after each retirement | Not identified. |
| Soak largest parseable-text charge | 4,148,406 bytes | 4,153,560 bytes | The larger fixture and longer file URIs described below both affect the cache charge. |
| Soak contexts' parseable texts together | 9,601,449 bytes | 9,613,176 bytes | #590's fixture adds 2,237 source bytes to each copy of Aeneas, and the longer work directory adds 8 bytes to each of the 627 file URIs. |
| Soak snapshot charges, ordinary analyses and broken-file or descriptor steps | 13,123,358 to 13,123,808 bytes and up to 13,125,956 bytes | 13,132,893 to 13,133,343 bytes and up to 13,135,507 bytes | The larger fixture and longer file paths and URIs affect the snapshot charges. Their effects were measured together. |
| Soak largest retained snapshot charge, and with the reservation | 26,249,314 / 30,009,605 bytes | 26,268,400 / 30,022,500 bytes | The same changes affect the retained snapshots. The reservation also includes file path and URI lengths. |

Six p95 values rose by more than 10% with the new p90 above the old p95,
which a move would need, but can't be tested against the lost maxima:
Aeneas `completion_miss` (118.729 to 132.963 ms), small `completion_hit`
(0.505 to 0.625 ms) and `fresh_analysis` (0.538 to 0.696 ms), util
`reused_analysis` (13.087 to 15.003 ms), small first semantic config first
(1.157 to 1.281 ms), and util first semantic source first (16.380 to
19.023 ms). None of them moved against the 1.0.0 captures, and each is
within its target. Every latency cell in the 2026-11-29 captures meets its
adopted target, and every memory value its memory target. The targets stay
fixed through a re-baseline ([Enforcement](#enforcement)).

## Measured baselines

Every latency cell is in milliseconds over 30 measured operations, with p50,
p95, p10, p90, and the median absolute deviation (MAD). The baselines were
recorded on 2026-11-29, except for [`references_after_edit` on
2026-12-10](#references_after_edit-budgetsjson-of-2026-12-10). Both used CPU
14 for the worker ([Evidence](#evidence)).
The earlier CPU 12 baselines are linked from the [adoption
captures](#adoption-captures-2026-11-03). The definitions of the clocks,
percentiles, sample counts, and correctness barriers are [below](#definitions).

### Full scenarios, `budgets.json`

From `budgets.json`, the `summary` rows with `metric: latency_ms`.

| Scenario | small p50 | small p95 | small p10 | small p90 | small MAD | util p50 | util p95 | util p10 | util p90 | util MAD | Aeneas p50 | Aeneas p95 | Aeneas p10 | Aeneas p90 | Aeneas MAD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `fresh_analysis` | 0.490 | 0.696 | 0.461 | 0.542 | 0.020 | 16.480 | 17.515 | 15.990 | 17.344 | 0.428 | 359.060 | 372.408 | 350.671 | 370.715 | 5.030 |
| `reused_analysis` | 0.139 | 0.178 | 0.127 | 0.166 | 0.006 | 12.955 | 15.003 | 12.525 | 14.416 | 0.360 | 302.418 | 317.829 | 289.989 | 314.417 | 8.088 |
| `definition` | 0.057 | 0.061 | 0.055 | 0.059 | 0.001 | 0.085 | 0.102 | 0.080 | 0.092 | 0.004 | 0.196 | 0.218 | 0.159 | 0.210 | 0.016 |
| `hover` | 0.055 | 0.062 | 0.052 | 0.060 | 0.002 | 0.080 | 0.088 | 0.074 | 0.086 | 0.004 | 0.163 | 0.187 | 0.141 | 0.185 | 0.018 |
| `references` | 0.058 | 0.062 | 0.056 | 0.062 | 0.001 | 0.124 | 0.134 | 0.116 | 0.133 | 0.005 | 0.840 | 0.891 | 0.776 | 0.881 | 0.031 |
| `prepareRename` | 0.148 | 0.160 | 0.144 | 0.159 | 0.004 | 1.368 | 1.457 | 1.293 | 1.420 | 0.033 | 11.333 | 12.227 | 11.159 | 12.051 | 0.160 |
| `rename` | 0.406 | 0.455 | 0.393 | 0.444 | 0.013 | 15.855 | 17.238 | 15.088 | 16.405 | 0.331 | 325.583 | 336.990 | 312.187 | 335.184 | 6.365 |
| `completion_miss` | 0.675 | 0.762 | 0.633 | 0.713 | 0.025 | 7.364 | 8.354 | 6.969 | 7.856 | 0.252 | 117.286 | 132.963 | 113.673 | 129.364 | 2.716 |
| `completion_hit` | 0.464 | 0.625 | 0.435 | 0.553 | 0.017 | 0.799 | 0.860 | 0.761 | 0.829 | 0.020 | 3.135 | 3.809 | 3.040 | 3.631 | 0.061 |
| `syntax_diagnostic` | 0.067 | 0.078 | 0.064 | 0.071 | 0.002 | 0.272 | 0.294 | 0.255 | 0.292 | 0.015 | 0.377 | 0.399 | 0.370 | 0.393 | 0.007 |
| `semantic_diagnostic` | 200.648 | 200.919 | 200.597 | 200.809 | 0.056 | 214.169 | 217.389 | 213.622 | 216.482 | 0.492 | 498.463 | 513.018 | 493.278 | 511.437 | 4.871 |

The Aeneas `completion_hit` p95 value (3.809 ms) is close to its p50 value
(3.135 ms), and the slowest hit took 5.8 ms. The fourth hit of each adoption
block took 17.0 to 19.4 ms, setting the p95 at 19.107 ms. The 30 ms p95
target covers that tail ([changes](#changes-since-the-2026-11-03-capture)).

### `references_after_edit`, `budgets.json` of 2026-12-10

From the 2026-12-10 capture ([Evidence](#evidence)), the `summary` rows with
`metric: latency_ms`. Each of the 90 measured samples, and each of the 36
warmups, started from a partial snapshot and was answered by one merge for
the request, with no worker transaction. The Aeneas samples took 4.209 to
4.976 ms.

| Project | p50 | p95 | p10 | p90 | MAD |
| --- | ---: | ---: | ---: | ---: | ---: |
| small | 0.092 | 0.127 | 0.084 | 0.124 | 0.009 |
| util | 0.537 | 0.601 | 0.474 | 0.574 | 0.023 |
| Aeneas | 4.591 | 4.887 | 4.416 | 4.798 | 0.071 |

### First semantic diagnostics, `first-semantic.json`

From `first-semantic.json`, the `summary` rows with `metric: latency_ms` for
the launch interval (process launch to the first exact semantic publication).
Each of the 252 sessions, warmups included, had one worker, every PID was
observed, and no worker was unobserved.

| Project | Order | p50 | p95 | p10 | p90 | MAD |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| small | config first | 1.109 | 1.281 | 1.072 | 1.185 | 0.025 |
| small | source first | 0.999 | 1.087 | 0.968 | 1.082 | 0.025 |
| util | config first | 30.628 | 32.421 | 28.846 | 32.251 | 1.331 |
| util | source first | 16.845 | 19.023 | 16.303 | 18.893 | 0.527 |
| Aeneas | config first | 659.069 | 674.012 | 646.540 | 667.369 | 5.174 |
| Aeneas | source first | 356.886 | 368.361 | 350.663 | 366.199 | 4.294 |

### Error-result workload, `error-result.json`

From `error-result.json`, the `summary` rows with `metric: latency_ms`, for
the Aeneas project. Only `error_analysis` runs with the pinned
unresolved-name edit and 900 generated ordinary functions (54,790 extra
source bytes); the other rows use the ordinary workloads.

| Scenario | p50 | p95 | p10 | p90 | MAD |
| --- | ---: | ---: | ---: | ---: | ---: |
| `error_analysis` | 308.435 | 320.065 | 296.513 | 315.350 | 6.150 |
| `fresh_analysis` | 355.502 | 367.710 | 347.556 | 364.662 | 5.346 |
| `reused_analysis` | 303.830 | 315.684 | 292.606 | 313.592 | 5.732 |
| `semantic_diagnostic` | 502.942 | 514.046 | 492.702 | 509.298 | 3.808 |
| `completion_miss` | 116.555 | 128.507 | 111.858 | 127.609 | 3.890 |
| `rename` | 324.527 | 344.664 | 315.800 | 340.399 | 5.304 |

This capture's blocks were even: its `error_analysis` block medians were
299.5 to 314.9 ms. The full-scenario capture's Aeneas rows measure the same
ordinary workloads without the memory sampler that this capture runs on
CPU 12 in every session.

### Memory, per-PID and simultaneous

From the `resource_summary` of each session's process records in
`first-semantic.json` and `error-result.json`: the largest sampled RSS and
the OS high-water mark (HWM) over every observed server and worker PID, and
the largest sum of RSS within one 50 ms sampling pass.

| Capture, project | Server HWM | Worker HWM | Largest simultaneous total |
| --- | ---: | ---: | ---: |
| `first-semantic.json`, small | 1,118,208 bytes | 966,656 bytes | 2,080,768 bytes |
| `first-semantic.json`, util | 4,304,896 bytes | 11,112,448 bytes | 15,417,344 bytes |
| `first-semantic.json`, Aeneas | 53,567,488 bytes | 196,980,736 bytes | 250,544,128 bytes |
| `error-result.json`, Aeneas | 210,677,760 bytes | 197,943,296 bytes | 408,616,960 bytes |

The independent server and worker maxima are not a simultaneous peak; the
simultaneous column is the only sum of two processes' RSS in one pass.

### Memory soak, `soak.json`

The rerun of the [memory soak](benchmarks.md#memory-soak) ran one server
lifetime through two warmup cycles and 80 measured cycles over three physical
copies of the Aeneas sources (fixture tree hash
`e38abfbdfedb300e5108c8a6bc3bf6c847dea460f0407f90e107e4d3ec6f6b95`, which
differs from the recorded soak's tree because the Virgil pin changed), in
103.4 seconds with 0 findings. The worker
completed 381 analyses (240 measured main), four workers ran, three were
retired after 100 analyses each, and every PID was observed over 2,138
sampler passes with 0 unobserved workers.

| Bound | Observed | Limit |
| --- | ---: | ---: |
| Parseable-text charge, 299 completions | at most 4,153,560 bytes | 4,194,304 bytes |
| Contexts' parseable texts together | 9,613,176 bytes, evictions in 271 completions | more than 4,194,304 bytes |
| Retained snapshot charge, 381 admissions | at most 26,268,400 bytes | 33,554,432 bytes |
| Retained charge and reservation after admission | at most 30,022,500 bytes | 33,554,432 bytes |
| Server RSS and HWM | 210,673,664 bytes, from cycle 1 to cycle 80 | |
| Worker HWM, four workers | 194,121,728 to 194,129,920 bytes | |
| Largest sum of RSS in one pass | 404,803,584 bytes | |
| Worker live bytes after collection | 195,888 bytes, and 180,816 after each of the three retirements | 50,331,648 bytes (an eighth of the heap) |

The server's settled RSS was 210,673,664 bytes after every cycle, a slope of
0 bytes per cycle. The worker's slope was 150.9 bytes per cycle: each
worker's settled RSS rose by 8,192 to 77,824 bytes over its own cycles, and
every worker ended between 194,121,728 and 194,129,920 bytes, so it
describes the differences within and between workers, not growth across the
session. These are this schedule's values, not a proof that nothing leaks.

## Supported envelope

The corpus pins the source density each cell measures: small is 2 files,
441 bytes, and 20 lines; util is 33 files, 161,421 bytes, and 5,033 lines;
Aeneas is 208 files, 3,070,435 bytes, and 84,316 lines. A project's program
may select at most 1,024 files and 4 MiB of paths and source. The Aeneas
corpus analysis encodes a RESULT frame of 4,381,849 bytes for fresh,
reused, and rename analyses and 4,382,105 bytes for the semantic
diagnostic, and charges a snapshot of 13,121,331 bytes against the 32 MiB
retained-snapshot budget, from the `result_bytes` and `snapshot_bytes`
probes in `budgets.json` and `error-result.json`. The soak's 209-file
fixture is a different program: its ordinary analyses charged snapshots of
13,132,893 to 13,133,343 bytes, its broken-file and descriptor steps up to
13,135,507 bytes, and it held the parseable-text cache at most 4,153,560
bytes against its 4 MiB limit. The worker's heap is 402,653,184 bytes
(384 MiB) and the server's is 200 MiB. These budgets bound what the server
supports; they are not a universal file or line count guarantee, and no
target below applies to a program outside this envelope.

## Targets

Every target is a p50/p95 pair in milliseconds on the reference host above.
The original targets were set from the [adoption
captures](#adoption-captures-2026-11-03) of 2026-11-03. Their Measured
columns keep those captures' p50 and p95. The [measured
baselines](#measured-baselines) record the newer captures. The margin
policy is: the p50 target is the measured p50 multiplied by 1.25, and the p95
target is the measured p95 multiplied by 1.5, each rounded up to the value
shown. The 25% p50 margin is larger than the ordinary analysis spread the
[scheduled comparison](benchmarks.md#scheduled-comparison) records (6–18% of
the median for fresh/reused analysis), and the 50% p95 margin is larger than
the 25% median-change threshold used by that workflow. Its warning also
requires disjoint p10–p90 intervals; an absolute p50 or p95 target failure
does not imply that it would flag a comparison. Thirty measured operations give a rough p95, not
an SLA; the p10, p90, and MAD columns in [Measured baselines](#measured-baselines)
record the current spread of each cell.

The `references_after_edit` rows are the exception: the scenario didn't exist
at the adoption captures, so its Measured columns and its targets, by the
same margin policy, come from the [2026-12-10
capture](#references_after_edit-budgetsjson-of-2026-12-10)
([ADR-0016 amendment](decisions/0016-performance-budgets.md#amendment-2026-12-10)).
Those targets reflect one successful merge per sample with no worker
transaction. An already complete snapshot serves the request directly.
If merging is unavailable or refused, the request waits for one complete
analysis. Without merging, the earlier Aeneas comparison measured a median
of about 225 ms. ([ADR-0022](decisions/0022-merge-partial-results.md),
[Aeneas comparison](benchmarks.md#merging-partial-analyses-2026-12-07))

Targets are Linux reference-host values. The macOS/Rosetta cells are
[unmeasured](#unmeasured-cells), so there is no macOS target.

### small

| Scenario | Measured p50 | Measured p95 | Target p50 | Target p95 | p50 margin | p95 margin |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `fresh_analysis` | 0.485 ms | 0.538 ms | 1 ms | 1 ms | 0.515 ms | 0.462 ms |
| `reused_analysis` | 0.172 ms | 0.198 ms | 1 ms | 1 ms | 0.828 ms | 0.802 ms |
| `definition` | 0.055 ms | 0.059 ms | 1 ms | 1 ms | 0.945 ms | 0.941 ms |
| `hover` | 0.053 ms | 0.064 ms | 1 ms | 1 ms | 0.947 ms | 0.936 ms |
| `references` | 0.058 ms | 0.064 ms | 1 ms | 1 ms | 0.942 ms | 0.936 ms |
| `references_after_edit` | 0.092 ms | 0.127 ms | 1 ms | 1 ms | 0.908 ms | 0.873 ms |
| `prepareRename` | 0.156 ms | 0.172 ms | 1 ms | 1 ms | 0.844 ms | 0.828 ms |
| `rename` | 0.470 ms | 0.490 ms | 1 ms | 1 ms | 0.530 ms | 0.510 ms |
| `completion_miss` | 0.708 ms | 0.757 ms | 1 ms | 2 ms | 0.292 ms | 1.243 ms |
| `completion_hit` | 0.451 ms | 0.505 ms | 1 ms | 1 ms | 0.549 ms | 0.495 ms |
| `syntax_diagnostic` | 0.073 ms | 0.091 ms | 1 ms | 1 ms | 0.927 ms | 0.909 ms |
| `semantic_diagnostic` | 202.192 ms | 202.307 ms | 300 ms | 350 ms | 97.808 ms | 147.693 ms |
| first semantic, config first | 1.116 ms | 1.157 ms | 2 ms | 2 ms | 0.884 ms | 0.843 ms |
| first semantic, source first | 1.004 ms | 1.059 ms | 2 ms | 2 ms | 0.996 ms | 0.941 ms |

### util

| Scenario | Measured p50 | Measured p95 | Target p50 | Target p95 | p50 margin | p95 margin |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `fresh_analysis` | 14.976 ms | 15.968 ms | 20 ms | 25 ms | 5.024 ms | 9.032 ms |
| `reused_analysis` | 12.661 ms | 13.087 ms | 20 ms | 20 ms | 7.339 ms | 6.913 ms |
| `definition` | 0.083 ms | 0.094 ms | 1 ms | 1 ms | 0.917 ms | 0.906 ms |
| `hover` | 0.080 ms | 0.083 ms | 1 ms | 1 ms | 0.920 ms | 0.917 ms |
| `references` | 0.114 ms | 0.130 ms | 1 ms | 1 ms | 0.886 ms | 0.870 ms |
| `references_after_edit` | 0.537 ms | 0.601 ms | 1 ms | 1 ms | 0.463 ms | 0.399 ms |
| `prepareRename` | 1.318 ms | 1.553 ms | 2 ms | 3 ms | 0.682 ms | 1.447 ms |
| `rename` | 15.041 ms | 15.701 ms | 20 ms | 25 ms | 4.959 ms | 9.299 ms |
| `completion_miss` | 7.136 ms | 7.894 ms | 10 ms | 15 ms | 2.864 ms | 7.106 ms |
| `completion_hit` | 0.772 ms | 0.982 ms | 1 ms | 2 ms | 0.228 ms | 1.018 ms |
| `syntax_diagnostic` | 0.269 ms | 0.303 ms | 1 ms | 1 ms | 0.731 ms | 0.697 ms |
| `semantic_diagnostic` | 218.684 ms | 226.171 ms | 300 ms | 350 ms | 81.316 ms | 123.829 ms |
| first semantic, config first | 28.627 ms | 29.949 ms | 40 ms | 50 ms | 11.373 ms | 20.051 ms |
| first semantic, source first | 16.077 ms | 16.380 ms | 25 ms | 25 ms | 8.923 ms | 8.620 ms |

### Aeneas

| Scenario | Measured p50 | Measured p95 | Target p50 | Target p95 | p50 margin | p95 margin |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `fresh_analysis` | 347.288 ms | 363.882 ms | 450 ms | 550 ms | 102.712 ms | 186.118 ms |
| `reused_analysis` | 289.981 ms | 306.919 ms | 375 ms | 500 ms | 85.019 ms | 193.081 ms |
| `definition` | 0.199 ms | 0.214 ms | 1 ms | 1 ms | 0.801 ms | 0.786 ms |
| `hover` | 0.156 ms | 0.189 ms | 1 ms | 1 ms | 0.844 ms | 0.811 ms |
| `references` | 0.790 ms | 1.167 ms | 1 ms | 2 ms | 0.210 ms | 0.833 ms |
| `references_after_edit` | 4.591 ms | 4.887 ms | 6 ms | 8 ms | 1.409 ms | 3.113 ms |
| `prepareRename` | 11.141 ms | 11.819 ms | 15 ms | 20 ms | 3.859 ms | 8.181 ms |
| `rename` | 316.391 ms | 323.924 ms | 400 ms | 500 ms | 83.609 ms | 176.076 ms |
| `completion_miss` | 115.136 ms | 118.729 ms | 175 ms | 250 ms | 59.864 ms | 131.271 ms |
| `completion_hit` | 6.226 ms | 19.107 ms | 10 ms | 30 ms | 3.774 ms | 10.893 ms |
| `syntax_diagnostic` | 0.374 ms | 0.388 ms | 1 ms | 1 ms | 0.626 ms | 0.612 ms |
| `semantic_diagnostic` | 507.046 ms | 522.047 ms | 650 ms | 800 ms | 142.954 ms | 277.953 ms |
| `error_analysis` | 328.439 ms | 457.413 ms | 450 ms | 800 ms | 121.561 ms | 342.587 ms |
| first semantic, config first | 645.277 ms | 675.403 ms | 900 ms | 1,100 ms | 254.723 ms | 424.597 ms |
| first semantic, source first | 356.124 ms | 367.895 ms | 450 ms | 600 ms | 93.876 ms | 232.105 ms |

The issue's starting numbers for Aeneas, measured at an older revision,
compare as follows: hover/definition 5/25 ms covers the measured 0.156/0.189
ms and 0.199/0.214 ms; completion miss 150/250 ms covers 115.136/118.729 ms
with 34.864 ms and 131.271 ms of margin; completion hit 10/50 ms covers
6.226/19.107 ms with 3.774 ms and 30.893 ms of margin; reused analysis
350/500 ms covers 289.981/306.919 ms with 60.019 ms and 193.081 ms of margin;
publication 600/800 ms covers 507.046/522.047 ms with 92.954 ms and
277.953 ms of margin; first-semantic config-first 750/1,000 ms covers
645.277/675.403 ms with 104.723 ms and 324.597 ms of margin. The policy's
Aeneas rows match the issue's starting rows where they coincide: completion
hit p50 at 10 ms, completion miss p95 at 250 ms, reused analysis p95 at
500 ms, and publication p95 at 800 ms. The policy's completion hit p95,
30 ms, is below the issue's 50 ms.

### Memory targets

The measured maxima over the adoption captures were: server HWM
210,608,128 bytes (200.9 MiB) in the error-result capture and 210,599,936
bytes (200.8 MiB) in the soak; worker HWM 197,775,360 bytes (188.6 MiB) in
the error-result capture and 193,966,080 bytes (185.0 MiB) in the soak;
largest simultaneous total 408,379,392 bytes (389.5 MiB) in the error-result
capture and 404,566,016 bytes (385.8 MiB) in the soak. The adopted targets are:

| Quantity | Measured maximum | Target | Margin |
| --- | ---: | ---: | ---: |
| Server HWM | 210,608,128 bytes | 256 MiB (268,435,456 bytes) | 57,827,328 bytes (27.5%) |
| Worker HWM | 197,775,360 bytes | 256 MiB (268,435,456 bytes) | 70,660,096 bytes (35.7%) |
| Largest simultaneous total | 408,379,392 bytes | 512 MiB (536,870,912 bytes) | 128,491,520 bytes (31.5%) |

The issue's starting proposal of 224/400 MiB for server/worker peak RSS
covers the measured server HWM with 24,272,896 bytes (11.5%) of margin and the
worker HWM with 221,655,040 bytes (112.1%) of margin. This document sets both
processes at 256 MiB, which leaves 27.5% and 35.7% of headroom over the
measured maxima, and adds a simultaneous-total target of 512 MiB, because the
independent maxima are not a simultaneous peak.

The 2026-11-29 captures' maxima, all in the error-result capture, are a
server HWM of 210,677,760 bytes, a worker HWM of 197,943,296 bytes, and a
largest simultaneous total of 408,616,960 bytes. They leave 57,757,696
(27.4%), 70,492,160 (35.6%), and 128,253,952 bytes (31.4%) of margin under
the targets.

## Unmeasured cells

- Every macOS/Rosetta cell. No Mac is available for this capture, so no
  macOS measurement exists at this revision, and the cross-platform
  qualification is incomplete. The scheduled
  [macOS comparison](benchmarks.md#scheduled-comparison) continues to record
  runner variability, but it produces no baseline for these targets.
- Full editor launch, from starting the editor to the client's first
  request. The first-semantic capture starts at process launch, and the
  editor's own startup is a separate product boundary the existing tools do
  not measure.
- Continuous typing and general cancellation latency. The
  [typing-burst scenario](benchmarks.md#cancelled-completion-typing-burst)
  measures a fixed burst followed by a pause, not continuous typing, and no
  tool here measures an open-ended typing session.
- Any target for a program outside the [supported envelope](#supported-envelope).
  The corpus pins three programs, and no measurement generalizes beyond
  their file, byte, and line counts.

## Definitions

- **Clocks.** Protocol latencies (`latency_ms`, `open_latency_ms`,
  `config_open_latency_ms`, `initialize_ms`) run on Python's monotonic
  `perf_counter_ns` clock from the client. Internal phase clocks use the
  `System.ticksUs` wall clock. The memory sampler reads `/proc` every
  50 ms. No timed interval contains a sleep or a polling request.
- **Timing boundaries.** Each scenario's timed interval starts and ends as
  the [scenarios and boundaries
  table](benchmarks.md#scenarios-and-boundaries) in `docs/benchmarks.md`
  defines, and the [first-semantic
  section](benchmarks.md#first-semantic-diagnostics) defines the
  first-semantic cells (process launch to the first exact semantic
  publication). The post-edit semantic publication
  (`semantic_diagnostic`) includes the 200 ms debounce, `DEBOUNCE_MS` in
  `src/protocol/LspSemanticDiagnostics.v3`, plus the full project
  analysis, and the first-semantic cells include the first automatic
  analysis. Since
  [ADR-0021](decisions/0021-partial-analysis-snapshots.md#8-budgets-and-benchmark),
  it collects occurrences only for the open documents on a project with
  closed files, so these cells measure less work there than the baselines
  and targets below, which were captured when it collected every file's.
- **Units.** Latencies are milliseconds; memory is bytes, with MiB
  (1,048,576 bytes) given where used.
- **Percentiles.** Each percentile interpolates linearly between the order
  statistics around position (*n* − 1) × *q* of the sorted samples, so p50
  equals the median. No samples are trimmed.
- **Sample counts.** Every latency cell summarizes 30 measured operations
  (six process blocks × five operations), with two warmups per block
  retained as `warmup: true` and excluded. The soak summarizes 80 measured
  cycles after two warmup cycles.
- **Correctness barriers.** Every measured operation checks its answer
  before the sample is accepted: analyses require the expected diagnostics,
  the exact source list, current document versions, and an advancing
  generation; navigation checks the exact definition location, hover
  signature and range, and every reference; completion requires the named
  semantic item and its detail, so a keyword-only fallback fails; and
  `--require-probes` requires the complete probe transactions. An empty
  parser clearing, a publication for another version, or a fallback answer
  never finishes a timed semantic publication, so no fast reply is counted
  as a successful semantic latency sample.

## Enforcement

The checks split into two kinds.

**Deterministic resource checks** pass or fail without a timing budget and
can run in CI or scheduled runs as-is:

- The corpus pin check, `python3 scripts/bench-corpus.py --check`.
- The per-sample semantic correctness checks the client already enforces,
  with `--require-probes` requiring the complete probe transactions.
- The soak's budget checks: the 4 MiB parseable-text charge, the 32 MiB
  retained-snapshot charge, the live-heap limit of an eighth of the worker
  heap, the retirement classifications, and the binding and version checks.
- The worker collection counts, and the RESULT frame lengths checked
  against a documented bound: the lengths vary within a scenario (small's
  semantic diagnostic records 865, 867, and 868 bytes), so a constant
  length is not a valid check.

The [resource checks](benchmarks.md#resource-checks) of the scheduled
comparison check worker allocation, RESULT bytes, and worker collections
under the policy of
[#347](https://github.com/SaltedTan/virgil-language-server/issues/347), which
the maintainer approved as proposed on 2026-11-06. They are enforced: a failed
check fails the scheduled job.

**Calibrated absolute reference-run checks** compare p50/p95 latency and RSS
against the targets above. They are meaningful only on the reference host
(i7-14700KF, the client and server pinned to CPU 12 and the worker to CPU 14,
warm file caches, the recorded build and corpus), because source and path
layout, the governor, and the file cache move the numbers. They need a
recorded baseline and a re-baseline when the build, corpus, or host changes.
For a v1.0 candidate, the
[readiness ledger](v1-readiness.md#4-performance-budgets) records the
maintainer's decision of 2026-11-20: the adopted targets apply to every
candidate as they stand, without a new baseline, and a re-baseline only
refreshes the recorded drift tables.

The hosted timing A/B of the [weekly scheduled
comparison](benchmarks.md#scheduled-comparison) stays advisory: its 25%
change and disjoint-interval heuristic produces warning annotations, never a
failed timing check, and no evidence here supports making it a gate.

No check is enabled by this document, and no heap, workflow, or test setting
changes with it.

### Failure and retest procedure

A target failure on the reference host is not a regression until a second
run with the same settings reproduces it. A large spread or a moving median
calls for another run, not a claimed regression or win. A retest reruns the
failing capture under the shared benchmark lock with the same command,
build, and corpus, and compares the new p50, p95, and MAD against the
recorded ones before any conclusion.

### Baseline-change procedure

An approved baseline change requires a recorded decision by the maintainer,
a new capture with the same settings at the new revision, and an update to
this document's evidence and baseline tables. A follow-up adoption change
requires that recorded decision, and changes to workflows, dependencies, or
suite-wide test settings require a human merge.

## Adoption decision table

The maintainer adopted the original rows on 2026-11-03, with the values
exactly as proposed ([ADR-0016](decisions/0016-performance-budgets.md)).

| Question | Adopted value | Status |
| --- | --- | --- |
| Exact numeric rows | The target tables above, at revision `139db84582d7f230bd28e3609d2699a200878fe1` on the i7-14700KF reference host, CPU 12. Amended on 2026-11-29: the client and server on CPU 12 and the worker on CPU 14 ([ADR-0016](decisions/0016-performance-budgets.md#amendment-2026-11-29)) | Adopted 2026-11-03 |
| Platforms | Linux x86-64 only; macOS/Rosetta unmeasured | Adopted 2026-11-03 |
| Noise and sample policy | 30 measured operations per cell, p50/p95, no trimming; a second run before any failure is declared | Adopted 2026-11-03 |
| Memory envelope | Server 256 MiB HWM, worker 256 MiB HWM, 512 MiB largest simultaneous total | Adopted 2026-11-03 |
| Enforcement mode | Advisory; no CI gate enabled | Adopted 2026-11-03 |
| Exception and retest authority | The maintainer | Adopted 2026-11-03 |
| `references_after_edit` targets | The rows from the [2026-12-10 capture](#references_after_edit-budgetsjson-of-2026-12-10) at revision `244fa177821e75e6383af98bd8538fa205ab6525` ([ADR-0016](decisions/0016-performance-budgets.md#amendment-2026-12-10)) | Adopted 2026-12-10 |

## Adoption captures, 2026-11-03

The original targets come from captures that ran on 2026-11-03 (UTC) on the
same reference host, pinned with `taskset` to CPU 12 (governor `powersave`),
with the analysis worker on CPU 12 too, beside the client and the server:
Linux `7.0.0-42-generic` x86-64/glibc 2.43 and Python 3.14.4. The
executables came from `make bench-build` at source revision
`139db84582d7f230bd28e3609d2699a200878fe1`
(`v0.1.0-alpha.5-64-g139db84582d7`), with pinned Virgil
`b86f43f102406e94dc2ac4a85909c38ef414e214`, the default 384 MiB worker heap
(402,653,184 bytes), the server's default 200 MiB heap, and the runtime's
collector compiled with the global register allocator
([ADR-0015](decisions/0015-gc-global-register-allocation.md)). Binary SHA-256
hashes: server `e929102493d18bfe01fc26021ece346dbcb2e386149963fca172aa3dc22a08c6`
(983,656 bytes), worker `01ce31782fc21944bafc91f18448bd3737a2a80e2ba8b9ffdbb837781b6979f6`
(927,936 bytes). The corpus manifest SHA-256 was
`b2204f108da69144d4d2769e562082244e78533e8f3c578fdc6cf210cd951145`, the
corpus pinned for Virgil `b86f43f1`.

They ran the commands in [Evidence](#evidence) without `--worker-cpu`.
The three `bench-lsp.py` captures ran under the shared benchmark lock with
the same blocks, warmups, and operations. The soak ran 80 measured cycles
after two warmup cycles. That soak was rerun with the bounded tool because
the [memory soak record](benchmarks.md#memory-soak) in `docs/benchmarks.md`
was measured at revision `500b9f53` with different server and worker binaries.
Every capture passed its correctness checks, no
sample was removed, and the replacement set was not rerun. Other work on the
host slowed the last four blocks of the error-result capture; those blocks
set its p95 values and the `error_analysis` p95 target, as the changes below
describe. The raw JSON files, build log, and binary and corpus hashes were
kept in a scratch directory that no longer exists. The [target
tables](#targets) keep each original cell's measured p50 and p95 and the [memory
targets](#memory-targets) the measured maxima. See the [full baseline
tables before the 2026-11-29 re-baseline](https://github.com/SaltedTan/virgil-language-server/blob/b987c84cb25036fe4baa753f384f0c2d789778a3/docs/performance-budgets.md#measured-baselines).

### Changes from the 2026-11-02 to the 2026-11-03 capture

The previous version of this proposal was measured at
`bf9e70a8ba3bd272330c48c7b55df40d6812c308` on 2026-11-02 in the
maintainer's time zone (2026-11-01 in UTC), with the same commands, host, and
CPU; its raw data was kept in a scratch directory that no longer exists.
Between the two
revisions, the server's source changed in #427 and #438 (bounded parses of
dense documents), #443 (CPU-time and context-switch probes for the worker's
collections, which only benchmark builds such as these compile in), #444 (the
runtime's collector compiled with the global register allocator), and #445
(the Virgil pin moved from `57318d37` to `b86f43f1`, with upstream's unrolled
collector loops and new float parsing in the bundled `lib/util`). #445 also
changed the corpus and the soak's fixture, which copies the Aeneas sources.

The host's one-minute load average was 0.5, 1.0, and 1.0 when the three
`bench-lsp.py` captures started, against 2.3, 1.5, and 1.3 before. The
full-scenario and first-semantic captures were even across their blocks:
Aeneas `fresh_analysis` had block medians of 343.6 to 357.0 ms. The
error-result capture was not. Other work started on the host during it, and
the load average was 10.0 when it ended. Its `error_analysis` block medians
were 296.8 and 297.3 ms in the first two blocks and 332.6 to 452.0 ms in
the last four, and its other analyses slowed in the same blocks, so that
capture's p95 values and the `error_analysis` p95 target rest on a loaded
host. An earlier capture of this revision on the same day, whose full-scenario
capture met the same kind of load, was replaced wholesale by this one, as
decided before this one ran. The data from both sets was kept, as the procedure
required, until their scratch directory was removed. The soak also ran after
the load rose; its memory values matched the earlier capture's to within
8,192 bytes.

A latency p50 counts as moved when the two captures' p10–p90 intervals are
disjoint, the test the [scheduled
comparison](benchmarks.md#scheduled-comparison) uses. A p95 counts as moved
when the two captures' p90-to-maximum ranges are disjoint and it changed by
more than 10%, because the p95 of 30 samples rests on its second- and
third-slowest samples. A
memory value counts as moved when it changed by more than its spread across
sessions or workers in either capture, and a frame length, corpus count, or
charge when it changed at all. The cells that moved, with the likely cause;
no cause was ablated:

| Cell | 2026-11-02 | 2026-11-03 | Likely cause |
| --- | ---: | ---: | --- |
| Aeneas `completion_hit` p95 | 33.564 ms | 19.107 ms | #444. The fourth measured hit of every block still meets a server collection, as #433 found, but took 17.0 to 19.4 ms instead of 29.6 to 35.3 ms; the other hits took at most 8.0 ms. The server's collector is compiled with the global register allocator too. The collection itself wasn't timed. |
| Aeneas `prepareRename` p95 | 23.534 ms | 11.819 ms | #444. On one CPU this request waits for the worker's collection after sending ([prepareRename on one CPU](benchmarks.md#preparerename-on-one-cpu-2026-10-31)), which is shorter, below. Its p50 fell from 20.492 to 11.141 ms; the p10–p90 intervals overlap only because six of the old 30 samples took 11.1 to 11.5 ms, which put the old p10 at 11.159 ms. |
| Aeneas `references` p95 | 4.242 ms | 1.167 ms | Not identified: the old capture's slowest few samples. Its p50 didn't move. |
| Aeneas `syntax_diagnostic` p95 | 2.801 ms | 0.388 ms | Not identified: the old capture's slowest three samples. Its p50 didn't move. |
| util `reused_analysis` p95 | 15.148 ms | 13.087 ms | #444 and #445, not separated: the worker's collection after sending fell from 1.311 to 0.256 ms at p50, and the smaller util corpus allocates 9,751,160 bytes instead of 9,983,928. |
| util `rename` p50 | 16.393 ms | 15.041 ms | #444 and #445, as above. |
| util `completion_hit` p95 | 1.560 ms | 0.982 ms | Not identified: the old capture's slowest few samples. Its p50 didn't move. |
| small `fresh_analysis` p95 | 0.480 ms | 0.538 ms | Not identified. Its p50 didn't move. |
| util first semantic, config first, p50 | 30.010 ms | 28.627 ms | #444: this session discards one analysis, and the second waits for the worker's collection after sending the first, which fell from 1.431 to 0.286 ms at p50. |
| Aeneas `error_analysis`, `fresh_analysis`, `reused_analysis`, and `semantic_diagnostic` p95, error-result capture | 339.061, 371.950, 330.490, and 535.177 ms | 457.413, 521.058, 496.516, and 673.821 ms | The host's load in that capture's last four blocks, above. |
| small first semantic, worker HWM / largest simultaneous total | 933,888 / 2,027,520 bytes | 950,272 / 2,064,384 bytes | #443 and #445: the worker executable is 11,144 bytes larger. |
| util corpus | 31 files, 166,628 bytes, 5,360 lines | 33 files, 161,421 bytes, 5,033 lines | #445. |
| Aeneas corpus | 206 files, 3,072,972 bytes, 84,585 lines | 208 files, 3,068,198 bytes, 84,272 lines | #445. |
| Aeneas RESULT frame, fresh, reused, and rename analyses | 4,384,791 bytes | 4,379,351 bytes | #445's smaller corpus. |
| Aeneas RESULT frame, semantic diagnostic | 4,385,026 bytes | 4,379,601 bytes | #445, as above. |
| Aeneas RESULT frame, `error_analysis` | 4,516,395 bytes | 4,510,920 bytes | #445, as above. |
| Aeneas RESULT frame, `completion_miss` | 62,858 bytes | 62,959 bytes | #445, as above. |
| Aeneas snapshot charge | 13,123,309 bytes | 13,113,155 bytes | #445, as above. |
| Soak fixture | 207 files | 209 files | #445. |
| Soak worker HWM, four workers | 194,048,000 to 194,064,384 bytes | 193,957,888 to 193,966,080 bytes | #445's smaller fixture. |
| Soak worker live bytes after collection | 180,960 bytes | 180,816 bytes | #445, as above. |
| Soak largest sum of RSS in one pass | 404,656,128 bytes | 404,566,016 bytes | The worker's HWM above. |
| Soak largest parseable-text charge | 4,155,623 bytes | 4,148,406 bytes | #445's smaller fixture. |
| Soak largest retained snapshot charge, and with the reservation | 26,268,564 / 30,017,837 bytes | 26,249,314 / 30,009,605 bytes | #445, as above. |

The worker's collection after sending an Aeneas analysis, which #434
explained, took 19.6 to 20.2 ms of wall time and 10.2 to 10.3 ms of CPU at
p50 in every scenario that reports it except `rename`, against 43.9 to
55.2 ms of wall time before; `rename` took 14.7 to 14.9 ms and 7.8 to
7.9 ms of CPU. That agrees with the 20.1 ms of wall time and about 10 ms of
CPU that the [ADR-0015](decisions/0015-gc-global-register-allocation.md)
comparison recorded and with the [pin
comparison](benchmarks.md#pinned-virgil-revision-comparison-2026-11-03),
which found clearing the same at both pins, so #444, not #445, likely made it
shorter. An analysis that follows another one in a session likely gains part
of that: in the full-scenario capture, Aeneas `reused_analysis` p50 fell from
309.889 to 289.981 ms and `rename` from 340.288 to 316.391 ms, and the
first-semantic config-first p50 from 698.004 to 645.277 ms, but their
p10–p90 intervals overlap the old ones, so they don't count as moved. Every
other cell moved by less than its noise. The soak's server HWM was
210,599,936 bytes, 8,192 more than before, and the error-result capture's
largest was 210,608,128 bytes; that capture's server HWM varies by about
179 MB across sessions.

Thirteen proposed latency targets changed, each by the unchanged rule:

- Lowered by a faster or tighter measurement: Aeneas `completion_hit` p95
  from 75 to 30 ms, Aeneas `prepareRename` from 30/40 to 15/20 ms, Aeneas
  `references` from 2/10 to 1/2 ms, Aeneas `rename` from 450/550 to
  400/500 ms, Aeneas `reused_analysis` p50 from 400 to 375 ms, Aeneas
  `syntax_diagnostic` p95 from 5 to 1 ms, Aeneas first semantic source first
  p50 from 500 to 450 ms, small `completion_miss` p95 from 3 to 2 ms, util
  `completion_hit` p95 from 3 to 2 ms, util `prepareRename` p95 from 5 to
  3 ms, util `rename` from 25/30 to 20/25 ms, and util `reused_analysis` p95
  from 25 to 20 ms.
- Raised by the error-result capture's loaded blocks: Aeneas
  `error_analysis` p95 from 550 to 800 ms. Its p50 target stayed at 450 ms.

The previous capture set the Aeneas `completion_hit` p95 target to 75 ms
because one server collection fell in every block's fourth hit (#433,
explained in #437). That collection still falls there, but it is shorter, so
the target is 30 ms, below the issue's starting 50 ms. The `error_analysis`
p95 target of 800 ms rests on the loaded blocks; a capture on a quiet host
would likely bring it back down. The rule was not changed to correct for
that, and the decision to adopt targets from this capture is the
maintainer's. The memory targets did not change: the largest measured values
moved by less than 1 MiB.
