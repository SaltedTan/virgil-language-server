# 0024. Collect early and return free heap pages

- Status: Accepted
- Date: 2026-12-25
- Discussion: the pull request that adds this record; amends the memory consequences of [ADR-0004](0004-analysis-worker-process.md)

## Context

The heap of a Virgil program has the size it was compiled with: 200 MiB for the server and 384 MiB for the worker. The runtime's collector splits it into two halves, fills one before it collects, and keeps every page it ever touched. So a process grows to its heap's size whatever it holds. After 45 seconds of typing in a three-file project, the server had 195 MB resident for less than 0.5 MB of live data, and it kept them while idle. Each editor window has a server, so each costs that much.

The runtime has no setting for either behaviour, and `vendor/virgil` is the unmodified upstream pin ([ADR-0002](0002-pinned-virgil-adapter-boundary.md)).

## Decision

`HeapPolicy` and each target's `HostRuntime` apply this policy:

- The server collects after it has allocated four times its live bytes, but at least 4 MiB. After each collection on Linux, it returns the pages past what the next cycle can use.
- A server or worker that has had nothing to do for 2 seconds collects and returns all its free pages, on Linux. The server does so only if it allocated at least 1 MiB, or collected, since the last time, so an idle server then sleeps without a timer.
- The worker otherwise collects as before. An analysis of a large project needs most of its heap, and the next one follows soon.
- On Linux both ask for huge pages for their heaps, which makes the first use of the pages, and their reuse after a release, cheaper.

To do this, `HostRuntime` writes two variables of the pinned runtime: `CiRuntime.heapEndLoc`, where allocation stops to collect, and on Linux `Semispace.toSpace_dirty`, up to where a collection clears the other half. Until now `src/os/` only read the runtime's state. All of it stays in `HostRuntime`, whose comment at `manageHeap` lists the collector's rules that it relies on.

`HEAP_POLICY=0` builds without it.

## Consequences

Memory follows the project. In the same three-file session the server holds 9.8 MB while typing and 1.4 MB when idle. With the 208-file Aeneas project, the idle server and worker together went from 371 to 23 MB. While typing in Aeneas, the server still uses 186 to 200 MB, because four times its live 19 to 22 MB is nearly a half.

There are more collections, but shorter ones, and one can land in a request that had none before. Most of the benchmark's medians stayed within 0.2 ms or improved, and first diagnostics on Aeneas came 15 to 22% sooner thanks to huge pages. The medians that moved most were completions in the 33-file `util` project, and they moved both ways between runs: uncached ones by 0.3 ms less to 0.5 ms more, of about 4 ms, and cached ones from 0.75 to 1.25 ms in one run and from 0.80 to 0.62 ms in another.

A pin that changes the collector could break the rules without failing to compile, and memory that isn't zero or a lost object would then corrupt the server. So:

- `test/release/check_heap_contract.py`, in `make test`, fails when the collector's sources differ from the reviewed ones. It is a reminder to review, not a proof.
- The `HeapPolicy` unit tests check the program's data, and that new arrays are zero, over collections and releases at live sizes up to a full half.
- `test/protocol/idle_memory.py` checks the memory of a real server and worker, and their answers after a release.

macOS gets the earlier collections but doesn't return pages: its `MADV_DONTNEED` isn't documented to leave zeroed ones. The JVM build has its own heap settings, and no policy.

## Alternatives considered

- **A smaller heap.** Large projects need it: the live data of an analysis's result must fit in half.
- **An upstream setting.** The better long-term answer. If upstream adds one, a later pin bump can replace this.
- **More room between collections.** 8 and 16 MiB gave the same medians, and 17.8 and 33.7 MB resident while typing in three files.
- **Less room for large projects.** Twice the live bytes held Aeneas at 117 MB while typing, and raised the total pause of a benchmark run from 302 to 391 ms.
- **Return the worker's pages after every analysis.** Where the kernel gives no huge pages, an analysis's round trip rose from 220 to 261 ms.
