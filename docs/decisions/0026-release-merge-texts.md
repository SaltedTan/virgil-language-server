# 0026. Release cached merge texts to admit a replacement analysis

- Status: Accepted
- Date: 2026-12-30
- Discussion: [#857](https://github.com/SaltedTan/virgil-language-server/pull/857), amending [ADR-0022, section 4](0022-merge-partial-results.md#4-what-snapshots-keep-and-memory)

## Context

In [source mutation](../../test/protocol/README.md#seeded-source-mutations) case `stress-20261028-0005`, a large edit leaves a snapshot charged more than 16 MiB. The supervisor keeps it until another analysis succeeds. Even undoing the edit needs a 16 MiB decoder reservation plus provenance and open texts, so no replacement fits in 32 MiB. Hover keeps returning null.

## Decision

If an automatic or demand analysis would otherwise be refused even after all allowed evictions, count how much of the latest snapshot's charge comes from open texts cached for merging. Drop those texts only if doing so makes room for the full reservation after any necessary evictions. Never change a rename's pinned original or drop texts to admit a merge, a mergeable analysis or a temporary query.

## Consequences

The latest result keeps its diagnostics, indexes and document versions even if the worker fails. Without its texts it cannot serve as a merge base. A later request that needs a complete snapshot may require a worker analysis. A refused admission still frees nothing.

## Alternatives considered

Raising the budget would move the threshold. Discarding the latest snapshot would lose the last successful result if the worker failed.
