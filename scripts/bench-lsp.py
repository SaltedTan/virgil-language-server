#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Reproducible stdlib-only LSP benchmarks. See docs/benchmarks.md."""
import argparse
import collections
import datetime
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test/protocol"))
from worker import Session
from inlay_hints import HintsSession

spec = importlib.util.spec_from_file_location("corpus", ROOT / "scripts/bench-corpus.py")
corpus = importlib.util.module_from_spec(spec)
spec.loader.exec_module(corpus)

spec = importlib.util.spec_from_file_location("worker_affinity", ROOT / "scripts/bench-worker-cpu.py")
worker_affinity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker_affinity)


def check(condition, detail):
    if not condition:
        raise AssertionError(detail)


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def optional_file(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def percentile(values, fraction):
    """Linear interpolation between adjacent order statistics, including n=1."""
    at = (len(values) - 1) * fraction
    lo = int(at)
    return values[lo] + (values[min(lo + 1, len(values) - 1)] - values[lo]) * (at - lo)


def summarize(values):
    values = sorted(values)
    median = statistics.median(values)
    return {"n": len(values), "median": median, "p10": percentile(values, .1),
            "p50": percentile(values, .5), "p90": percentile(values, .9), "p95": percentile(values, .95),
            "min": values[0], "max": values[-1],
            "mad": statistics.median(abs(v - median) for v in values)}


def pin_cpu(cpu):
    before = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None
    method = None
    if cpu != "none":
        selected = (before[0] if before else None) if cpu == "auto" else int(cpu)
        if selected is not None and shutil.which("taskset"):
            subprocess.run(["taskset", "-pc", str(selected), str(os.getpid())],
                           stdout=subprocess.DEVNULL, check=True)
            method = "taskset"
        elif cpu != "auto":
            raise ValueError("explicit --cpu needs taskset; use --cpu none on macOS")
    return {"requested": cpu, "method": method, "before": before,
            "effective": sorted(os.sched_getaffinity(0)) if before else None}


WORKER_CPU_HELP = ("native Linux servers only: move every analysis worker's threads onto this CPU as it starts; "
                   "needs --cpu auto or a numeric --cpu that pins the client and server to a different CPU (#643)")
MAX_CPU_BEFORE_MOVE_NS = 5_000_000


def worker_cpu_problem(cpu, worker_cpu, executables, platform=None, allowed=None):
    """Why these benchmark options can't use split CPU placement, or None.

    Call it before pin_cpu narrows this process's allowed CPUs.
    """
    if worker_cpu is None:
        return None
    if (platform or sys.platform) != "linux" or not hasattr(os, "sched_setaffinity"):
        return "--worker-cpu needs Linux and os.sched_setaffinity; leave it out on macOS"
    if cpu != "auto" and not cpu.isdecimal():
        return "--worker-cpu needs --cpu auto or a numeric --cpu for the client and server"
    allowed = sorted(os.sched_getaffinity(0) if allowed is None else allowed)
    if worker_cpu not in allowed:
        return f"--worker-cpu {worker_cpu} is not one of this process's allowed CPUs {allowed}"
    selected = allowed[0] if cpu == "auto" else int(cpu)
    if selected == worker_cpu:
        return "--worker-cpu must name a different CPU from --cpu"
    if not shutil.which("taskset"):
        return "--worker-cpu needs taskset to pin the client and server"
    for exe in executables:
        try:
            with exe.open("rb") as file:
                if file.read(4) != b"\x7fELF":
                    return f"--worker-cpu needs a native Linux ELF server executable: {exe}"
        except OSError as error:
            return f"--worker-cpu cannot read server executable {exe}: {error.strerror}"
    return None


def cpu_list(text):
    """[0, 1, 2, 5] for the kernel's list format, such as "0-2,5"."""
    cpus = []
    for part in text.split(","):
        first, _, last = part.partition("-")
        cpus += range(int(first), int(last or first) + 1)
    return cpus


def allowed_cpus(pid):
    """The CPUs that {pid}'s main thread may run on, from /proc; None if it has gone."""
    status = optional_file(f"/proc/{pid}/status")
    match = status and re.search(r"^Cpus_allowed_list:\s*(\S+)$", status, re.M)
    return cpu_list(match[1]) if match else None


def worker_cpu_problems(cpu, moves, resources=None, summary=None, logged=(), settling=()):
    """Why one session's workers weren't all moved onto and kept on CPU {cpu}.

    {moves} are the helper's reports for the session's server, {resources}
    the final process listing with cpus_allowed, {summary} the resource
    sampler's summary, and {logged} the PIDs from the server's worker
    lifecycle logs and start probes. Every worker that any of
    them shows must have been moved. {settling} is the set of workers, as
    (PID, start time), still awaiting a report during the session's final
    wait. The moves and {settling} name each worker by PID and start time,
    so that a move of an earlier worker with the same PID doesn't count;
    the other sources name only PIDs, which any move of that PID satisfies.
    """
    problems = [("worker move failed", move) for move in moves if move["status"] == "failed"]
    moved = {worker_key(move) for move in moves if move["status"] == "moved"}
    gone = {move["worker"] for move in moves if move["status"] == "gone"}
    unmoved = {pid for pid, _ in (set(settling) | {worker_key(move) for move in moves}) - moved}
    seen = set(logged) | {r["pid"] for r in resources or () if r["role"] == "worker"}
    seen |= {r["pid"] for r in (summary or {}).get("processes", ()) if r["role"] == "worker"}
    unmoved |= (seen - {pid for pid, _ in moved}) | gone
    if unmoved:
        problems.append(("workers that weren't moved", sorted(unmoved)))
    problems += [("worker CPU time before its move exceeds the limit", move["worker"], move["cpu_before_move_ns"])
                 for move in moves
                 if move["status"] == "moved" and move["cpu_before_move_ns"] > MAX_CPU_BEFORE_MOVE_NS]
    for r in resources or ():
        if r["role"] == "worker" and r.get("cpus_allowed") not in (None, [cpu]):
            problems.append(("worker on another CPU at the end of the session", r["pid"], r["cpus_allowed"]))
    problems += [("worker on another CPU while sampled", v) for v in (summary or {}).get("cpu_violations", ())]
    return problems


def worker_key(move):
    """A helper report's worker as (PID, start time in clock ticks); the time is None if unknown."""
    return move["worker"], move.get("start_ticks")


class WorkerCpu:
    """Runs scripts/bench-worker-cpu.py, which moves every analysis worker onto CPU {cpu}.

    The helper is a separate process on the worker's CPU at nice 19, so that
    it takes no time from the client and server's CPU and no thread in the
    client (#643). It reports each worker it moves; session() claims the
    reports for one server and checks them against what the client observed.
    """
    HELPER = ROOT / "scripts/bench-worker-cpu.py"
    METHOD = ("sched_setaffinity on every worker thread, by scripts/bench-worker-cpu.py on the worker CPU "
              "at nice 19, polling the servers' children in /proc about every millisecond")

    def __init__(self, cpu, executables, timeout=10):
        self.cpu, self.offset, self.moves, self.late, self.end_cpu = cpu, 0, collections.defaultdict(list), {}, {}
        self.out = tempfile.TemporaryFile()
        self.proc = subprocess.Popen([sys.executable, "-I", str(self.HELPER), str(os.getpid()), str(cpu),
                                      *(str(exe) for exe in executables)],
                                     stdin=subprocess.PIPE, stdout=self.out)
        deadline, ready = time.monotonic() + timeout, None
        while ready is None:
            lines = self.lines()
            ready = next((line for line in lines if line.startswith("ready ")), None)
            check(ready or self.proc.poll() is None, ("the worker CPU helper exited", self.proc.returncode))
            check(ready or time.monotonic() < deadline, "the worker CPU helper didn't start")
            if ready is None:
                time.sleep(0.01)
        # host_info records this dictionary, which session() keeps up to date.
        self.info = {"requested": cpu, "method": self.METHOD,
                     "helper_sha256": corpus.sha256(self.HELPER.read_bytes()), "helper_pid": self.proc.pid,
                     "helper_affinity": cpu_list(ready.split()[1]), "sessions": 0, "workers_moved": 0,
                     "moved_at_end": 0, "problems": []}

    def lines(self):
        """The helper's complete output lines since the last call."""
        fd = self.out.fileno()
        data = os.pread(fd, os.fstat(fd).st_size - self.offset, self.offset)
        data = data[:data.rfind(b"\n") + 1]
        self.offset += len(data)
        return data.decode().splitlines()

    def collect(self):
        for line in self.lines():
            status, *fields = line.split(" ", 4)
            if status in ("moved", "gone", "failed"):
                move = {"status": status, "worker": int(fields[1]),
                        "start_ticks": None if fields[2] == "-" else int(fields[2])}
                if status == "moved":
                    move["threads"], move["cpu_before_move_ns"], move["cpu_at_move_ns"] = map(int, fields[3].split())
                elif status == "failed":
                    move["error"] = fields[3]
                self.moves[int(fields[0])].append(move)

    def live_cpu_time(self, server, worker, start):
        """The worker's CPU time if it still has this identity as {server}'s child, else None."""
        if worker_affinity.start_ticks(worker, server) != start:
            return None
        cpu = worker_affinity.cpu_time_ns(worker)
        if cpu is None or worker_affinity.start_ticks(worker, server) != start:
            return None
        return cpu

    def settle(self, server, timeout=0.5):
        """Wait until the helper has reported each worker that {server} has now.

        The helper polls about every millisecond, so it can't move a worker
        before a shorter session ends; call this before the session's final
        observations. session() counts workers whose move was still pending
        here and later succeeded as `moved_at_end`, and successful moves whose
        raw CPU time at the move was nonzero and equals the end-of-session CPU
        time read here for the same worker identity. It also checks workers
        that disappear while waiting or whose report doesn't come by {timeout}.
        Workers are (PID, start time), as in the helper's reports; one that
        exits before its start time is read is left to the other checks.
        """
        deadline = time.monotonic() + timeout
        late = self.late.setdefault(server, set())
        end_cpu = self.end_cpu.setdefault(server, {})
        while True:
            self.collect()
            reported = {worker_key(move) for move in self.moves.get(server, ())}
            workers = {(pid, worker_affinity.start_ticks(pid, server))
                       for pid, (role, _, _) in (process_tree(server) or {}).items() if role == "worker"}
            workers = {worker for worker in workers if worker[1] is not None}
            late.update(workers - reported)
            if workers <= reported or time.monotonic() >= deadline:
                for pid, start in workers:
                    cpu = self.live_cpu_time(server, pid, start)
                    if cpu is not None:
                        end_cpu[pid, start] = cpu
                return
            time.sleep(0.001)

    def session(self, server, resources=None, summary=None, logged=()):
        """The moves of {server}'s workers, and why they weren't all on the CPU."""
        self.collect()
        moves = self.moves.pop(server, [])
        moved = {worker_key(move) for move in moves if move["status"] == "moved"}
        late = self.late.pop(server, set())
        end_cpu = self.end_cpu.pop(server, {})
        unchanged = {worker_key(move) for move in moves
                     if move["status"] == "moved" and (move.get("cpu_at_move_ns") or 0) > 0
                     and end_cpu.get(worker_key(move)) == move.get("cpu_at_move_ns")}
        record = {"cpu": self.cpu, "moved": len(moved), "moved_at_end": len(moved & (late | unchanged)),
                  "moves": moves,
                  "problems": worker_cpu_problems(self.cpu, moves, resources, summary, logged, late)}
        self.info["sessions"] += 1
        self.info["workers_moved"] += record["moved"]
        self.info["moved_at_end"] += record["moved_at_end"]
        self.info["problems"] += [{"server": server, "problem": p} for p in record["problems"]]
        return record

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()
        finally:
            self.out.close()


def host_info(affinity, worker=None):
    cpu = platform.processor()
    if sys.platform == "darwin":
        cpu = command("sysctl", "-n", "machdep.cpu.brand_string")
    elif Path("/proc/cpuinfo").exists():
        match = re.search(r"^model name\s*:\s*(.*)$", Path("/proc/cpuinfo").read_text(), re.M)
        if match:
            cpu = match[1]
    cpus = (affinity["effective"] or []) + ([worker["requested"]] if worker else [])
    return {"cpu": cpu, "logical_cores": os.cpu_count(), "kernel": platform.platform(),
            "python": sys.version, "affinity": affinity, **({"worker_affinity": worker} if worker else {}),
            "governors": {str(c): optional_file(f"/sys/devices/system/cpu/cpu{c}/cpufreq/scaling_governor")
                          for c in cpus},
            "load_average": list(os.getloadavg()) if hasattr(os, "getloadavg") else None}


# Worker protocol version 19 lets an automatic analysis select files, so that
# its snapshot can be partial (ADR-0021). A build from before it retains only
# complete snapshots, and its virgil-lsp/snapshot reply has no `complete` member.
SELECTION_PROTOCOL = 19
PROTOCOL_SOURCE = "src/worker/AnalysisWire.v3"


def analysis_protocol(exe, build):
    """The worker protocol version {exe} was compiled with, and its source: (version, how), or (None, None).

    The benchmark metadata {build} records it as `analysis_protocol_version`.
    Older metadata doesn't, so the version is read from PROTOCOL_SOURCE in
    the checkout that built {exe}. A relative output path identifies the
    checkout. For an absolute output path, look up from {exe}'s directory.
    In either case the source must match the metadata's SHA-256.
    """
    if not build:
        return None, None
    if "analysis_protocol_version" in build:
        return build["analysis_protocol_version"], "metadata"
    digest = (build.get("source_sha256") or {}).get(PROTOCOL_SOURCE)
    output = next((arg[len("-output="):] for arg in (build.get("commands") or {}).get("virgil-lsp", ())
                   if arg.startswith("-output=")), None)
    if digest is None or output is None:
        return None, None
    output, directory = Path(output), Path(exe).parent
    if output.is_absolute():
        candidates = (directory, *directory.parents)
    else:
        parts = output.parts
        if not parts or len(parts) >= len(directory.parts) or directory.parts[-len(parts):] != parts:
            return None, None
        candidates = (directory.parents[len(parts) - 1],)
    for candidate in candidates:
        try:
            data = (candidate / PROTOCOL_SOURCE).read_bytes()
        except OSError:
            continue
        if corpus.sha256(data) == digest:
            match = re.search(rb"^\s*def PROTOCOL_VERSION = (\d+);", data, re.M)
            if match:
                return int(match[1]), "source"
    return None, None


def binary_info(exe, smoke=False):
    info = {"exe": str(exe), "version": command(str(exe), "--version"),
            "binaries": {p.name: {"sha256": corpus.sha256(p.read_bytes()), "bytes": p.stat().st_size}
                         for p in (exe, exe.with_name("virgil-lsp-worker"))},
            "build_info": optional_file(exe.parent / "gen/BuildInfo.v3")}
    manifest = exe.parent / "benchmark-build.json"
    check(smoke or manifest.exists(), f"missing {manifest}; run make bench-metadata from the build's checkout "
                                     "with BUILD set to the checkout-relative executable directory")
    info["build"] = json.loads(manifest.read_text()) if manifest.exists() else None
    version, source = analysis_protocol(exe, info["build"])
    info["analysis_protocol"] = {"version": version, "source": source}
    return info


def process_tree(pid):
    """{pid: (role, rss_bytes, hwm_bytes)} for a server and its direct children.

    Linux reads /proc without starting a process. Elsewhere `ps` supplies RSS and
    the OS high-water mark is None (unknown, never zero). A process that exits
    between listing and reading is omitted, as is one that has exited but isn't
    reaped yet: its RSS of 0 is not a peak. None means the listing failed.
    """
    tasks = Path(f"/proc/{pid}/task")
    if tasks.is_dir():
        try:
            children = [int(c) for task in tasks.iterdir()
                        for c in (task / "children").read_text().split()]
        except (OSError, ValueError):
            children = None
        if children is not None:
            result = {}
            for process in [pid, *children]:
                status = optional_file(f"/proc/{process}/status")
                rss = status and re.search(r"^VmRSS:\s+(\d+) kB$", status, re.M)
                if rss:
                    peak = re.search(r"^VmHWM:\s+(\d+) kB$", status, re.M)
                    result[process] = ("server" if process == pid else "worker", int(rss[1]) * 1024,
                                       int(peak[1]) * 1024 if peak else None)
            return result
    try:
        rows = [(int(process), int(parent), int(rss), state) for process, parent, rss, state
                in (row.split() for row in command("ps", "-axo", "pid=,ppid=,rss=,stat=").splitlines())]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    result = {}
    for process, parent, rss, state in rows:
        if (process == pid or parent == pid) and not state.startswith("Z"):
            status = optional_file(f"/proc/{process}/status") or ""
            peak = re.search(r"^VmHWM:\s+(\d+) kB$", status, re.M)
            result[process] = ("server" if process == pid else "worker", rss * 1024,
                               int(peak[1]) * 1024 if peak else None)
    return result


def resources(pid, cpus=False):
    """Current RSS for the server and its worker; Linux adds each process's HWM.

    With {cpus}, each process also has its allowed CPUs (None once it has gone).
    """
    tree = process_tree(pid)
    if tree is None:
        return None
    return [{"role": role, "pid": process, "rss_bytes": rss, "peak_rss_bytes": hwm,
             **({"cpus_allowed": allowed_cpus(process)} if cpus else {})}
            for process, (role, rss, hwm) in sorted(tree.items())]


def worker_starts(trace):
    """The server's completed worker starts in a probed build's trace; None for other builds."""
    if "BENCH " not in trace:
        return None
    return sum(p["process"] == "server" and p["metric"] == "worker_start_us" for p in probes(trace))


def worker_pids(trace):
    """Worker PIDs from server start probes, retirements, and failures."""
    started = {p["value"] for p in probes(trace) if p["process"] == "server" and p["metric"] == "worker_pid"}
    ended = re.findall(r"^virgil-lsp: (?:replacing analysis worker (\d+) "
                       r"|(?:warning: )?analysis worker (\d+) .*; it ended with )", trace, re.M)
    return started | {int(retired or failed) for retired, failed in ended}


class ResourceSampler:
    """Per-PID memory for one session: every 50 ms, at marks, and on PID-set changes.

    Every observed PID keeps its own sample maximum and last OS high-water mark,
    including after a replacement worker appears. Values are never summed across
    processes except within one sampling pass. A worker that exits between passes
    is never observed; `unobserved_workers` counts those when completed worker
    starts are known, and their peaks stay unknown.

    With {worker_cpu} (#643), each worker's allowed CPUs are read in every pass
    too. A worker found on any other CPU after it has used more than 5 ms of CPU
    time is a violation.
    """
    INTERVAL = 0.05

    def __init__(self, pid, phase="session", read=None, clock=time.monotonic, worker_cpu=None, cpus=None):
        self.read = read or (lambda: process_tree(pid))
        self.worker_cpu, self.cpus = worker_cpu, cpus or allowed_cpus
        self.clock, self.started = clock, clock()
        self.phase, self.processes, self.passes, self.failed_passes = phase, {}, 0, 0
        self.sample_seconds = 0.0
        self.max_total, self.lock, self.stopping, self.thread = None, threading.Lock(), threading.Event(), None

    def sample(self):
        """Take one pass; return whether the set of live PIDs changed."""
        with self.lock:
            phase_name = self.phase
            start = time.perf_counter() if self.worker_cpu is not None else None
            rows = self.read()
            now = round(self.clock() - self.started, 6)
            if rows is None:
                self.failed_passes += 1
                if start is not None:
                    self.sample_seconds += time.perf_counter() - start
                return False
            self.passes += 1
            live = set(rows)
            changed = live != {p for p, r in self.processes.items() if r["live"]}
            for pid, record in self.processes.items():
                record["live"] = pid in live
            for pid, (role, rss, hwm) in rows.items():
                record = self.processes.setdefault(pid, {
                    "pid": pid, "role": role, "first_seen_s": now, "last_seen_s": now, "samples": 0,
                    "max_rss_bytes": rss, "hwm_bytes": None, "phases": {}, "live": True})
                record["last_seen_s"], record["samples"] = now, record["samples"] + 1
                record["max_rss_bytes"] = max(record["max_rss_bytes"], rss)
                if hwm is not None:
                    record["hwm_bytes"] = max(record["hwm_bytes"] or 0, hwm)
                phase = record["phases"].setdefault(phase_name, {"samples": 0, "max_rss_bytes": rss, "hwm_bytes": None})
                phase["samples"] += 1
                phase["max_rss_bytes"] = max(phase["max_rss_bytes"], rss)
                if hwm is not None:
                    phase["hwm_bytes"] = hwm
                if self.worker_cpu is not None and role == "worker":
                    self.check_cpu(record, now)
            total = sum(rss for _, rss, _ in rows.values())
            self.max_total = total if self.max_total is None else max(self.max_total, total)
            if start is not None:
                self.sample_seconds += time.perf_counter() - start
            return changed

    def check_cpu(self, record, now):
        allowed = self.cpus(record["pid"])
        if allowed is None:
            return  # It has exited since the listing.
        seen = record.setdefault("cpus_allowed", [])
        if allowed not in seen:
            seen.append(allowed)
        if allowed == [self.worker_cpu]:
            return
        cpu_used = worker_affinity.cpu_time_ns(record["pid"])
        allowed = self.cpus(record["pid"])
        if allowed is None:
            return
        if allowed not in seen:
            seen.append(allowed)
        if allowed != [self.worker_cpu] and cpu_used is not None and cpu_used > MAX_CPU_BEFORE_MOVE_NS:
            off = record.setdefault("off_cpu", {"samples": 0, "first_at_s": now, "cpus_allowed": allowed,
                                                "cpu_used_ns": cpu_used})
            off["samples"] += 1

    def mark(self, phase):
        if self.phase != phase:
            self.phase = phase
            self.sample()

    def start(self):
        self.sample()
        self.thread = threading.Thread(target=self.loop, name="resource-sampler", daemon=True)
        self.thread.start()
        return self

    def loop(self):
        while not self.stopping.wait(self.INTERVAL):
            if self.sample() and not self.stopping.is_set():
                self.sample()  # Follow a PID transition at once.

    def stop(self, worker_starts=None):
        """Final pass, then join; call before the session shuts down."""
        if self.thread:
            self.stopping.set()
            self.thread.join()
            self.thread = None
            self.sample()
        observed = sum(r["role"] == "worker" for r in self.processes.values())
        # A PID gone before the final pass may have grown after its last sample.
        processes = [{**{key: value for key, value in r.items() if key != "live"}, "seen_at_stop": r["live"]}
                     for r in sorted(self.processes.values(), key=lambda r: (r["first_seen_s"], r["pid"]))]
        summary = {"interval_ms": self.INTERVAL * 1000, "passes": self.passes, "failed_passes": self.failed_passes,
                   "hwm_available": bool(processes) and all(r["hwm_bytes"] is not None for r in processes),
                   "max_sampled_total_rss_bytes": self.max_total, "worker_starts": worker_starts,
                   "unobserved_workers": None if worker_starts is None else max(0, worker_starts - observed),
                   "processes": processes}
        if self.worker_cpu is not None:
            summary["worker_cpu"] = self.worker_cpu
            summary["cpu_violations"] = [{"pid": r["pid"], **r["off_cpu"]} for r in processes if "off_cpu" in r]
        return summary


def logs(session, offset=0, end=None):
    # pread does not change the file offset shared with the child writing stderr.
    fd = session.err.fileno()
    if end is None:
        end = os.fstat(fd).st_size
    return os.pread(fd, end - offset, offset).decode(errors="replace")


def probes(text):
    return [{"process": role, "analysis_id": int(id), "metric": metric, "value": int(value)}
            for role, id, metric, value in re.findall(r"^BENCH (server|worker) (\d+) (\w+) (-?\d+)$", text, re.M)]


def snapshot_generations(session, offset, end):
    return [p["analysis_id"] for p in probes(logs(session, offset, end))
            if (p["process"], p["metric"]) == ("server", "snapshot_bytes")]


def discarded_analyses(trace):
    return len(re.findall(r"^virgil-lsp: discarded analysis ", trace, re.M))


def notify(session, method, params):
    session.send(method, params, request=False)


def open_document(session, path, text, language="virgil"):
    notify(session, "textDocument/didOpen", {"textDocument": {
        "uri": path.as_uri(), "languageId": language, "version": 1, "text": text}})


def location(site):
    return {"uri": (ROOT / site["path"]).as_uri(), "range": site["range"]}


# references_after_edit aims to send its timed request well before the idle
# period that the restore's edit starts (1,000 ms, ADR-0021 section 5).
# The timing guard leaves a 100 ms margin. Server scheduling still
# determines which event starts the complete analysis. A restore that
# reaches the limit is discarded and repeated, at most this many times in all.
REFERENCES_AFTER_EDIT_LIMIT_MS = 900
REFERENCES_AFTER_EDIT_ATTEMPTS = 3
FIRST_SEMANTIC_ORDERS = ("config_first", "source_first")

# --parse-work (#359): one unique anchor in each project's query file and two
# replacements that iterations alternate, so that every edit changes the text
# the previous analysis parsed. Each keeps the line count and the appended
# semantic edit's diagnostic, which is the oracle throughout.
PARSE_WORK_EDITS = {
    "small": {
        "body_edit": ("Shapes.square(3)", ("Shapes.square(4)", "Shapes.square(5)")),
        "signature_edit": ("def main() -> int {", ("def main() -> i32 {", "def main() -> int {"))},
    "util": {
        "body_edit": ("return if(index >= 0 && index < length, array[index]);",
                      ("return if(index > -1 && index < length, array[index]);",
                       "return if(0 <= index && index < length, array[index]);")),
        "signature_edit": ("def get(index: int) -> T {", ("def get(index: i32) -> T {", "def get(index: int) -> T {"))},
    "aeneas": {
        "body_edit": ("if (explicitName != null) return explicitName;",
                      ("if (null != explicitName) return explicitName;",
                       "if (!(explicitName == null)) return explicitName;")),
        "signature_edit": ("def name() -> string {", ("def name() -> Array<byte> {", "def name() -> string {"))},
}
# A library file no corpus project contains or refers to, added to and removed
# from the program by its unsaved configuration's virgilDependencies.
PARSE_WORK_MEMBER = "lib/math/Math.v3"
# A language option that the parser reads and the corpus doesn't need.
PARSE_WORK_OPTION = "-lang:open-types"
PARSE_WORK_SCENARIOS = ("unchanged_reanalysis", "body_edit", "signature_edit", "membership_add",
                        "membership_remove", "options_set", "options_reset")
PARSE_WORK_METRICS = ("parse_classify_us", "parse_unchanged_files", "parse_unchanged_bytes", "parse_unchanged_us",
                      "parse_changed_files", "parse_changed_bytes", "parse_changed_us", "parse_unvisited_files")
# Capture's source reads and its hash, which split capture_us (#413).
CAPTURE_SPLIT_METRICS = ("capture_read_us", "capture_hash_us")
# The worker collection's thread CPU time and context switches, reported beside
# each collection's wall-time probe in benchmark builds (#441). A probed build
# emits each field once per matching wall probe, however many collections a
# sample holds (a typing burst or a first-semantic open can hold several);
# an older build, and a darwin build, emits none.
GC_CPU_TRIPLES = (
    ("force_gc_us", ("force_gc_cpu_us", "force_gc_nvcsw", "force_gc_nivcsw")),
    ("force_gc_after_send_us", ("force_gc_after_send_cpu_us", "force_gc_after_send_nvcsw", "force_gc_after_send_nivcsw")),
)
GC_CPU_METRICS = tuple(metric for _, fields in GC_CPU_TRIPLES for metric in fields)

# --editor-session: a recorded Neovim pattern, replayed at a fixed speed.
EDITOR_CHANGE_MS = 150
EDITOR_TOKEN_MS = 200
EDITOR_HINT_RESEND_MS = 50
EDITOR_SEED = 20261205
EDITOR_NUMERIC_METRICS = ("keys", "changes", "completion_requests", "completion_names",
                          "completion_keywords_only", "completion_empty_incomplete", "completion_empty",
                          "completion_cancelled", "hints_ms", "tokens_ms")
# --editor-oracle body: the statement, inside the edited body, whose unresolved
# name, the corpus semantic edit's, makes the final diagnostic observable.
EDITOR_BODY_ORACLE = (b"var benchMissing = ", b"benchUnresolved", b";\n")


def editor_session_input(name, project, text, oracle="end"):
    """The lines --editor-session inserts before the query anchor, and their split.

    The caller types {typed} at byte {prefix}; the final text is
    prefix + typed + suffix + append. With {oracle} "end", {append} is the
    project's semantic edit, at the end of the file; with "body", it is empty,
    and {suffix} starts with EDITOR_BODY_ORACLE's statement, at the anchor
    line's indentation, after the typed text and inside the same body.
    {expected} is the final text's one semantic diagnostic. All three corpus
    tokens are ASCII, so a byte index is also a key index.
    """
    site, token, begin = project["query"], project["query"]["token"], project["query"]["offset"]
    check(token and token.isascii(), (name, "editor-session needs an ASCII query token", token))
    data = text.encode()
    check(data[begin:begin + len(token)] == token.encode(), (name, "query token moved", token))
    line_start = data.rfind(b"\n", 0, begin) + 1
    indent = re.match(rb"[ \t]*", data[line_start:])[0]
    typed = (indent + f"var benchA = {token};\n".encode() + indent + b"var benchB = benchA;\n")
    semantic = project["edits"]["semantic"]
    expected = json.loads(json.dumps(semantic["expected"]))
    suffix, append = data[line_start:], semantic["append"].encode()
    if oracle == "end":
        for end in ("start", "end"):
            expected["range"][end]["line"] += typed.count(b"\n")
    else:
        check(oracle == "body", (name, "unknown editor oracle", oracle))
        head, unresolved, tail = EDITOR_BODY_ORACLE
        span = expected["range"]
        check(append.count(unresolved) == 1 and span["start"]["line"] == span["end"]["line"] and
              span["end"]["character"] - span["start"]["character"] == len(unresolved),
              (name, "the semantic edit's diagnostic is not its unresolved name", semantic))
        line = site["range"]["start"]["line"] + typed.count(b"\n")
        character = len(indent) + len(head)
        expected["range"] = {"start": {"line": line, "character": character},
                             "end": {"line": line, "character": character + len(unresolved)}}
        suffix, append = indent + head + unresolved + tail + suffix, b""
    return {"prefix": data[:line_start], "suffix": suffix, "typed": typed, "append": append,
            "expected": expected, "line": site["range"]["start"]["line"]}


def typing_burst_probed(sample):
    trace = [(p["process"], p["metric"], p["analysis_id"]) for p in sample["probes"]]
    edits = [i for i, event in enumerate(trace) if event == ("server", "parser_diagnostics_us", 0)]
    if len(edits) != 4:
        return False
    # A cancelled query can finish after the fourth edit. Only count requests
    # that started after it. The supervisor runs one transaction at a time,
    # and worker counters and snapshot generations have their own numbering.
    starts = [i for i, event in enumerate(trace) if i > edits[-1] and event[:2] == ("server", "request_encode_us")]
    if len(starts) != 2:
        return False
    query, automatic = starts
    if trace[query][2] == trace[automatic][2]:
        return False
    for start, end in ((query, automatic), (automatic, len(trace))):
        transaction = iter(trace[start + 1:end])
        if not any(event[:2] == ("worker", "result_encode_us") for event in transaction):
            return False
        if ("server", "roundtrip_us", trace[start][2]) not in transaction:
            return False
        installed = any(event[:2] == ("server", "snapshot_bytes") for event in transaction)
        if installed != (start == automatic):
            return False
    return True


def editor_final_analysis_probed(sample):
    trace = [(probe["process"], probe["metric"], probe["analysis_id"]) for probe in sample["probes"]]
    edits = [index for index, event in enumerate(trace) if event == ("server", "parser_diagnostics_us", 0)]
    if not edits or len(edits) != sample["changes"]:
        return False
    for index in range(len(trace) - 1, edits[-1], -1):
        role, metric, analysis_id = trace[index]
        if (role, metric) == ("server", "request_encode_us"):
            transaction = iter(trace[index + 1:])
            return (any(event[:2] == ("worker", "result_encode_us") for event in transaction) and
                    ("server", "roundtrip_us", analysis_id) in transaction and
                    ("server", "complete_us", 0) in transaction)
    return False


def capture_split_problem(split_build, server_metrics):
    """Why a sample's capture-split probes are inconsistent, or None.

    A build with the split emits each split metric once for every capture_us,
    however many captures a sample holds (a typing burst or a first-semantic
    open can hold several); an older build, the control, emits none.
    """
    captures = server_metrics.count("capture_us")
    counts = {metric: server_metrics.count(metric) for metric in CAPTURE_SPLIT_METRICS}
    if split_build:
        if any(count != captures for count in counts.values()):
            return ("capture-split probes don't match the captures", captures, counts)
    elif any(counts.values()):
        return ("unexpected capture-split probes", counts)
    return None


def gc_cpu_problem(gc_cpu_build, worker_metrics):
    """Why a sample's collection CPU/switch probes are inconsistent, or None.

    A build with the probes emits each of the three fields once for every
    matching wall-time probe (force_gc_us and force_gc_after_send_us), however
    many collections a sample holds (a typing burst or a first-semantic open
    can hold several); an older build, the control, emits none. A darwin build
    has none, as its HostOs reports the readings unsupported.
    """
    for wall, fields in GC_CPU_TRIPLES:
        counts = {metric: worker_metrics.count(metric) for metric in fields}
        if gc_cpu_build:
            expected = worker_metrics.count(wall)
            if any(count != expected for count in counts.values()):
                return ("collection CPU/switch probes don't match " + wall, expected, counts)
        elif any(counts.values()):
            return ("unexpected collection CPU/switch probes beside " + wall, counts)
    return None


def parse_work_inputs(name, project):
    """The fixed texts and configurations of --parse-work, with their hashes."""
    text = (ROOT / project["query"]["path"]).read_text()
    oracle = text + project["edits"]["semantic"]["append"]
    edits = {}
    for scenario, (anchor, replacements) in PARSE_WORK_EDITS[name].items():
        check(oracle.count(anchor) == 1, (name, scenario, "edit anchor must occur once", anchor))
        texts = [oracle.replace(anchor, r) for r in replacements]
        check(len(set(texts)) == 2 and oracle.count("\n") == texts[0].count("\n") == texts[1].count("\n"),
              (name, scenario, "edits must differ and keep every line"))
        edits[scenario] = {"anchor": anchor, "replacements": list(replacements), "texts": texts,
                           "sha256": [corpus.sha256(t.encode()) for t in texts]}
    member = ROOT / "vendor/virgil" / PARSE_WORK_MEMBER
    check(member.as_uri() not in {(ROOT / f["path"]).as_uri() for f in project["files"]}, (name, "member already in project"))
    return {"query_sha256": corpus.sha256(text.encode()), "oracle_sha256": corpus.sha256(oracle.encode()),
            "oracle": oracle, "edits": edits, "member": str(member.relative_to(ROOT)),
            "member_sha256": corpus.sha256(member.read_bytes()), "option": PARSE_WORK_OPTION}


def matches_version(value, expected):
    # JSON true and 1.0 compare equal to 1 in Python. Disk documents require null.
    return type(value) is type(expected) and value == expected


class Block:
    def __init__(self, exe, project, args, row, mover=None, protocol=None):
        self.exe, self.p, self.args, self.row, self.mover = exe, project, args, row, mover
        # Only a build whose metadata or sources say it predates selections
        # may answer virgil-lsp/snapshot without `complete`.
        self.predates_selection = protocol is not None and protocol < SELECTION_PROTOCOL
        self.worker_cpu = mover.cpu if mover else None
        self.uri = (ROOT / project["query"]["path"]).as_uri()
        self.text = (ROOT / project["query"]["path"]).read_text()
        self.version = 1
        self.query = {"textDocument": {"uri": self.uri}, "position": project["query"]["range"]["start"]}
        self.uris = [(ROOT / f["path"]).as_uri() for f in project["files"]]
        # Keep all measured operations below retirement, including warmups and resets.
        self.options = ["--worker-max-analyses=" + str(50 + 20 * (args.warmups + args.operations))]
        self.s = None
        self.session_id = 0
        self.sampler = None
        self.analysis_generation = 0

    def analysis(self, result, diagnostics=None):
        self.snapshot(result, diagnostics)
        check(result["generation"] == self.analysis_generation + 1, result)
        self.analysis_generation = result["generation"]

    def request(self, method, params=None, *, after_send=None):
        request_id = self.s.send(method, params)
        if after_send is not None:
            after_send()
        return self.s.result(request_id, timeout=60)

    def snapshot(self, result=None, diagnostics=None, complete=False):
        """The current project snapshot, checked; with {complete}, it must be complete."""
        if result is None:
            result = self.request("virgil-lsp/snapshot")
        check(result is not None and result["diagnostics"] == (diagnostics or []), result)
        versions = result["documentVersions"]
        check(isinstance(versions, list) and len(versions) == len(self.uris), result)
        for uri, document in zip(self.uris, versions):
            check(isinstance(document, dict) and set(document) == {"uri", "version", "current"} and
                  document["uri"] == uri and document["current"] is True and
                  matches_version(document["version"], self.version if uri == self.uri else None), result)
        check(not complete or self.snapshot_complete(result), ("snapshot is not complete", result))
        return result

    def snapshot_complete(self, result):
        """Whether a snapshot reply is complete; a missing member means so only before selections."""
        if "complete" not in result:
            check(self.predates_selection, ("snapshot without `complete` from a build not known to "
                                            f"predate worker protocol {SELECTION_PROTOCOL}", result))
            return True
        check(type(result["complete"]) is bool, ("snapshot `complete`", result))
        return result["complete"]

    def definition(self, result):
        check(result == location(self.p["definition"]), ("definition", result))

    def mark(self, scenario, iteration):
        if self.sampler:
            self.sampler.mark("warmup" if iteration < self.args.warmups else scenario)

    def measure(self, scenario, iteration, action, validate):
        try:
            self.mark(scenario, iteration)
            offset = os.fstat(self.s.err.fileno()).st_size
            start = time.perf_counter_ns()
            result = action()
            elapsed = (time.perf_counter_ns() - start) / 1e6
        finally:
            if scenario == "references_after_edit" and self.sampler:
                self.sampler.sample()
                self.sampler.mark("session")
        end = (os.fstat(self.s.err.fileno()).st_size
               if scenario in ("syntax_diagnostic", "semantic_diagnostic") else None)
        validate(result)  # Do not publish a fast sample for a failed/fallback answer.
        sample = {"scenario": scenario, "iteration": iteration, "warmup": iteration < self.args.warmups,
                  "version": self.version, "server_pid": self.s.proc.pid, "latency_ms": elapsed,
                  "probes": probes(logs(self.s, offset))}
        if end is not None:
            sample["_session_id"] = self.session_id
            sample["_snapshot_generations"] = snapshot_generations(self.s, offset, end)
        self.row["samples"].append(sample)

    def change(self, text):
        self.version += 1
        notify(self.s, "textDocument/didChange", {"textDocument": {"uri": self.uri, "version": self.version},
                                                "contentChanges": [{"text": text}]})

    def restore(self, text=None):
        self.change(self.text if text is None else text)
        self.definition(self.request("textDocument/definition", self.query))
        self.snapshot()

    def current_diagnostics(self, params):
        return (params["uri"] == self.uri and matches_version(params.get("version"), self.version)
                and bool(params["diagnostics"]))

    def diagnostic(self, kind, extra=""):
        self.change(self.text + self.p["edits"][kind]["append"] + extra)
        deadline = time.monotonic() + 60
        while True:
            msg = self.s.receive(deadline)
            check("id" not in msg, ("unexpected pending request", msg))
            params = msg["params"]
            if self.current_diagnostics(params):
                return params

    def validate_diagnostic(self, kind, result, expected=None):
        expected = expected or self.p["edits"][kind]["expected"]
        check(isinstance(result, dict) and set(result) == {"uri", "version", "diagnostics"} and
              self.current_diagnostics(result) and result["diagnostics"] == [expected], (kind, result))

    def validate_completion(self, result):
        check(isinstance(result, dict) and any(item["label"] == self.p["completion_label"] and
              item.get("kind") != 14 and item.get("detail") == self.p["hover_prefix"]
              for item in result["items"]), ("semantic completion", result))

    def editor_message(self, deadline_ns):
        try:
            deadline = None if deadline_ns is None else deadline_ns / 1e9
            return self.s.receive(deadline, wake_on_refresh=True)
        except AssertionError as error:
            if error.args in (("timed out waiting for a protocol reply",),
                              ("server did not answer before the deadline",)):
                return None
            raise

    def editor_session(self, iteration):
        """Replay the typing pattern described in docs/benchmarks.md#editor-session."""
        self.restore()
        inputs = editor_session_input(self.row["project"], self.p, self.text, self.args.editor_oracle)
        typed, prefix, suffix, append = inputs["typed"], inputs["prefix"], inputs["suffix"], inputs["append"]
        token = self.p["query"]["token"]
        token_word, bench_word = typed.find(token.encode()), typed.rfind(b"benchA")
        check(token_word >= 0 and bench_word >= 0 and token != "benchA",
              ("editor-session words", token, token_word, bench_word))
        offset = os.fstat(self.s.err.fileno()).st_size
        start = time.monotonic_ns()
        rng = random.Random(EDITOR_SEED)
        targets = [start + int((i * self.args.key_ms + rng.uniform(-.3, .3) * self.args.key_ms) * 1e6)
                   for i in range(len(typed))]
        current_text = (prefix + suffix + append).decode()
        key_times = []
        sent, replies, completion_owners = {}, {}, {}
        cancelled_ids = set()
        changes = 0
        last_change_ns = held_due = token_due = None
        last_hint = final_token = diagnostic_ns = None
        last_hint_refresh = len(self.s.refreshes)
        held, word = None, None

        def identifier(value):
            return value == 95 or 48 <= value <= 57 or 65 <= value <= 90 or 97 <= value <= 122

        def position_at(count):
            done = typed[:count]
            return {"line": inputs["line"] + done.count(b"\n"),
                    "character": len(done.rsplit(b"\n", 1)[-1])}

        def begin_word(index):
            return {"start": index, "pending": None, "requested": False, "incomplete": False}

        def final_change_sent():
            return len(key_times) == len(typed) and held is None

        def send_hint():
            nonlocal last_hint, last_hint_refresh
            lines = current_text.count("\n") + 1
            request = self.s.send("textDocument/inlayHint", {
                "textDocument": {"uri": self.uri},
                "range": {"start": {"line": 0, "character": 0},
                          "end": {"line": lines, "character": 0}}})
            sent[request] = ("textDocument/inlayHint", time.monotonic_ns())
            last_hint = request
            last_hint_refresh = len(self.s.refreshes)

        def send_change(text):
            nonlocal changes, last_change_ns, held, held_due, token_due
            self.change(text)
            changes += 1
            last_change_ns, held, held_due = time.monotonic_ns(), None, None
            token_due = last_change_ns + EDITOR_TOKEN_MS * 1_000_000
            if self.args.editor_hints == "every-change":
                send_hint()

        def send_tokens():
            nonlocal token_due, final_token
            request = self.s.send("textDocument/semanticTokens/full", {"textDocument": {"uri": self.uri}})
            sent[request] = ("textDocument/semanticTokens/full", time.monotonic_ns())
            if final_change_sent():
                final_token = request
            token_due = None

        def send_completion(context, owner):
            request = self.s.send("textDocument/completion", {
                "textDocument": {"uri": self.uri}, "position": position_at(len(key_times)), "context": context})
            sent[request] = ("textDocument/completion", time.monotonic_ns())
            completion_owners[request] = owner
            owner.update(requested=True, pending=request, incomplete=False)

        def completion_result(result, owner):
            incomplete = False
            if isinstance(result, dict):
                incomplete = result.get("isIncomplete")
                items = result.get("items")
                check(type(incomplete) is bool, ("editor completion isIncomplete", result))
            else:
                items = [] if result is None else result
            check(isinstance(items, list) and all(
                isinstance(item, dict) and isinstance(item.get("label"), str) and
                ("kind" not in item or type(item["kind"]) is int and item["kind"] > 0) and
                ("detail" not in item or isinstance(item["detail"], str)) for item in items),
                ("editor completion items", result))
            names = [item for item in items if item.get("kind") != 14]
            if names and owner["start"] == token_word:
                check(any(item["label"] == self.p["completion_label"] and item.get("detail") == self.p["hover_prefix"]
                          for item in names), ("editor query completion", result))
            if names and owner["start"] == bench_word:
                check(any(item["label"] == "benchA" for item in names), ("editor benchA completion", result))
            return bool(names), incomplete, not items

        def valid_hint(hint):
            if not isinstance(hint, dict) or not isinstance(hint.get("position"), dict):
                return False
            position, label = hint["position"], hint.get("label")
            if not all(type(position.get(axis)) is int and position[axis] >= 0 for axis in ("line", "character")):
                return False
            if "kind" in hint and (type(hint["kind"]) is not int or hint["kind"] not in (1, 2)):
                return False
            if isinstance(label, str):
                return bool(label)
            return isinstance(label, list) and bool(label) and all(
                isinstance(part, dict) and isinstance(part.get("value"), str) and part["value"] for part in label)

        def handle(msg):
            nonlocal diagnostic_ns
            received = time.monotonic_ns()
            if "id" not in msg:
                check(msg.get("method") == "textDocument/publishDiagnostics", ("editor notification", msg))
                params = msg["params"]
                if final_change_sent() and self.current_diagnostics(params):
                    self.validate_diagnostic("semantic", params, inputs["expected"])
                    if diagnostic_ns is None:
                        diagnostic_ns = received
                return
            request = msg["id"]
            check("method" not in msg and type(request) is int and request in sent and request not in replies and
                  ("result" in msg) != ("error" in msg), ("editor reply envelope", msg))
            method, _ = sent[request]
            result = msg.get("result")
            if "error" in msg:
                error = msg["error"]
                check(isinstance(error, dict) and type(error.get("code")) is int and isinstance(error.get("message"), str),
                      ("editor reply error", msg))
                check((request in cancelled_ids and error["code"] == -32800) or
                      (method == "textDocument/semanticTokens/full" and request != final_token and error["code"] == -32801),
                      ("unexpected editor reply error", msg))
            elif method == "textDocument/completion":
                owner = completion_owners[request]
                result = completion_result(result, owner)
                if owner["pending"] == request:
                    owner.update(pending=None, incomplete=result[1])
            elif method == "textDocument/inlayHint":
                check(isinstance(result, list) and all(valid_hint(hint) for hint in result), ("editor hint reply", msg))
            else:
                data = result.get("data") if isinstance(result, dict) else None
                check(isinstance(data, list) and len(data) % 5 == 0 and
                      all(type(value) is int and 0 <= value < 2**31 for value in data), ("editor tokens reply", msg))
            replies[request] = (result, received)

        def type_key(index, now):
            nonlocal held, held_due, current_text, word
            current_text = (prefix + typed[:index + 1] + suffix + append).decode()
            key_times.append(now)
            value = typed[index]
            is_ident = identifier(value)
            if last_change_ns is None or now - last_change_ns >= EDITOR_CHANGE_MS * 1_000_000:
                send_change(current_text)
            else:
                held = current_text
                held_due = last_change_ns + EDITOR_CHANGE_MS * 1_000_000
            if is_ident:
                if word is None:
                    word = begin_word(index)
                if word["pending"] is None and (not word["requested"] or word["incomplete"]):
                    if held is not None:
                        send_change(current_text)
                    send_completion({"triggerKind": 3 if word["incomplete"] else 1}, word)
            else:
                if word is not None and word["pending"] is not None:
                    notify(self.s, "$/cancelRequest", {"id": word["pending"]})
                    cancelled_ids.add(word["pending"])
                word = None
                if value == 46 and index and identifier(typed[index - 1]):
                    if held is not None:
                        send_change(current_text)
                    word = begin_word(index + 1)
                    send_completion({"triggerKind": 2, "triggerCharacter": "."}, word)
            if index + 1 == len(typed) and self.args.editor_hints == "after-typing":
                if held is not None:
                    send_change(current_text)
                send_hint()

        next_key = 0
        settlement = None
        while True:
            now = time.monotonic_ns()
            due = []
            if next_key < len(targets):
                due.append((targets[next_key], 0))
            if held_due is not None:
                due.append((held_due, 1))
            if token_due is not None:
                due.append((token_due, 2))
            if final_change_sent():
                hint_reply = replies.get(last_hint)
                if (hint_reply and hint_reply[0] and final_token in replies and diagnostic_ns is not None and
                        len(sent) == len(replies)):
                    break
                if settlement is None:
                    settlement = now + 60_000_000_000
                check(now < settlement, ("editor session did not settle", self.version,
                      [request for request in sent if request not in replies], hint_reply, diagnostic_ns))
                due.append((settlement, 4))
                if hint_reply and not hint_reply[0]:
                    retry = sent[last_hint][1] + EDITOR_HINT_RESEND_MS * 1_000_000
                    due.append((now if len(self.s.refreshes) > last_hint_refresh else retry, 3))
            at, kind = min(due)
            msg = self.editor_message(at if at > now else None)
            if msg is not None:
                if msg.get("method") != "workspace/inlayHint/refresh":
                    handle(msg)
                continue
            if at > now:
                continue
            if kind == 0:
                type_key(next_key, time.monotonic_ns())
                next_key += 1
            elif kind == 1:
                send_change(held)
            elif kind == 2:
                send_tokens()
            elif kind == 3:
                send_hint()

        end = os.fstat(self.s.err.fileno()).st_size
        last_key_ns = key_times[-1]
        names = keywords_only = empty = empty_incomplete = 0
        names_latency_ms = []
        first_names = {}
        for request, owner in completion_owners.items():
            result, received = replies[request]
            if result is None:
                continue
            has_names, incomplete, is_empty = result
            if has_names:
                names += 1
                names_latency_ms.append((received - sent[request][1]) / 1e6)
                begin = owner["start"]
                first_names[begin] = min(first_names.get(begin, received), received)
            elif not is_empty:
                keywords_only += 1
            elif incomplete:
                empty_incomplete += 1
            else:
                empty += 1
        word_first_names_ms = {label: (first_names[begin] - key_times[begin]) / 1e6 if begin in first_names else None
                               for label, begin in ((token, token_word), ("benchA", bench_word))}
        trace = logs(self.s, offset)
        self.row["samples"].append({
            "scenario": "editor_session", "iteration": iteration,
            "warmup": iteration < self.args.warmups, "version": self.version,
            "server_pid": self.s.proc.pid, "keys": len(typed), "changes": changes,
            "completion_requests": len(completion_owners), "completion_names": names,
            "completion_keywords_only": keywords_only, "completion_empty_incomplete": empty_incomplete,
            "completion_empty": empty, "completion_cancelled": len(cancelled_ids),
            "names_latency_ms": names_latency_ms, "word_first_names_ms": word_first_names_ms,
            "hints_ms": (hint_reply[1] - last_key_ns) / 1e6, "tokens_ms": (replies[final_token][1] - last_key_ns) / 1e6,
            "diagnostic_latency_ms": (diagnostic_ns - last_key_ns) / 1e6,
            "discarded_analyses": discarded_analyses(trace),
            "worker_replacements": len(re.findall(r"^virgil-lsp: replacing analysis worker ", trace, re.M)),
            "request_ids": list(sent), "probes": probes(trace),
            "_session_id": self.session_id,
            "_snapshot_generations": snapshot_generations(self.s, offset, end)})

    def typing_burst(self, iteration):
        """Four edits 20 ms apart, cancelling the preceding completion each time.

        Type the last four letters of the pinned token. An appended unresolved
        name makes the final semantic publication observable (an empty parser
        publication cannot satisfy it). Only overlays change, never corpus files.
        """
        self.restore()
        self.mark("typing_burst", iteration)
        offset = os.fstat(self.s.err.fileno()).st_size
        site = self.p["query"]
        token, begin = site["token"], site["offset"]
        # Corpus offsets count bytes; all selected tokens are ASCII.
        before = self.text.encode()[:begin].decode()
        after = self.text.encode()[begin + len(token):].decode()
        ids, sent = [], []
        burst_start = time.perf_counter_ns()
        for step in range(4):
            target = burst_start + step * 20_000_000
            time.sleep(max(0, (target - time.perf_counter_ns()) / 1e9))
            if ids:
                notify(self.s, "$/cancelRequest", {"id": ids[-1]})
            length = len(token) - 3 + step
            self.change(before + token[:length] + after + self.p["edits"]["semantic"]["append"])
            position = {**site["range"]["start"],
                        "character": site["range"]["start"]["character"] + length}
            sent.append(time.perf_counter_ns())
            ids.append(self.s.send("textDocument/completion", {**self.query, "position": position}))
        replies, diagnostic_ms = {}, None
        deadline = time.monotonic() + 60
        while len(replies) < len(ids) or diagnostic_ms is None:
            msg = self.s.receive(deadline)
            elapsed = (time.perf_counter_ns() - sent[-1]) / 1e6
            if "id" in msg:
                check(msg["id"] in ids, ("unexpected burst reply", msg))
                replies[msg["id"]] = (msg, elapsed)
            elif self.current_diagnostics(msg["params"]):
                self.validate_diagnostic("semantic", msg["params"])
                diagnostic_ms = elapsed
        for id in ids[:-1]:
            reply = replies[id][0]
            if "error" in reply:
                check(reply["error"]["code"] == -32800, reply)
            else:
                # A small corpus may finish between keystrokes.
                self.validate_completion(reply["result"])
        self.validate_completion(replies[ids[-1]][0].get("result"))
        trace = logs(self.s, offset)
        metrics = probes(trace)
        self.row["samples"].append({"scenario": "typing_burst", "iteration": iteration,
            "warmup": iteration < self.args.warmups, "version": self.version,
            "server_pid": self.s.proc.pid, "latency_ms": replies[ids[-1]][1],
            "diagnostic_latency_ms": diagnostic_ms,
            "worker_replacements": len(re.findall(r"reclaiming analysis worker", trace)),
            "worker_starts": sum(p["metric"] == "worker_start_us" for p in metrics),
            "request_ids": ids, "probes": metrics})

    def validate_references(self, result):
        check(isinstance(result, list) and sorted(result, key=lambda value: json.dumps(value, sort_keys=True)) ==
              sorted(map(location, self.p["references"]), key=lambda value: json.dumps(value, sort_keys=True)),
              ("references", result))

    def validate_rename(self, result):
        check(isinstance(result, dict) and set(result) == {"documentChanges"}, result)
        actual = []
        for change in result["documentChanges"]:
            document = change["textDocument"]
            check(matches_version(document["version"], self.version if document["uri"] == self.uri else None), change)
            for edit in change["edits"]:
                check(edit["newText"] == self.p["rename_to"], edit)
                actual.append({"uri": document["uri"], "range": edit["range"]})
        check(sorted(actual, key=lambda value: json.dumps(value, sort_keys=True)) == sorted(map(location, self.p["references"]), key=lambda value: json.dumps(value, sort_keys=True)), result)

    def initialize(self, inlay_refresh=False, *, editor=False):
        document_capabilities = {"hover": {"contentFormat": ["plaintext"]}}
        if editor:
            document_capabilities["completion"] = {"contextSupport": True}
        initialized = self.request("initialize", {"initializationOptions": {"virgilRoot": str(ROOT / "vendor/virgil")},
                     "capabilities": {"workspace": {"workspaceEdit": {"documentChanges": True},
                                     "inlayHint": {"refreshSupport": inlay_refresh}},
                                      "textDocument": document_capabilities}})
        self.has_inlay_hints = initialized['capabilities'].get('inlayHintProvider', False)
        notify(self.s, "initialized", {})

    def session(self, editor=False):
        self.version = 1
        self.analysis_generation = 0
        options = self.options
        if editor:
            keys = len(editor_session_input(self.row["project"], self.p, self.text)["typed"])
            analyses_per_replay = 3 * keys + 1
            count = self.args.warmups + self.args.operations
            options = [f"--worker-max-analyses={50 + analyses_per_replay * count}"]
        self.command = [str(self.exe), "--stdio", *options]
        inlay_refresh = self.args.inlay_refresh or editor
        self.session_id += 1
        self.s = (HintsSession if inlay_refresh else Session)(self.exe, *options)
        if not editor and (self.args.error_result or self.args.parse_work):
            # Per-process memory for the opt-in workloads; the default run is unsampled.
            self.sampler = ResourceSampler(self.s.proc.pid, worker_cpu=self.worker_cpu).start()
        self.initialize(inlay_refresh, editor=editor)
        open_document(self.s, ROOT / self.p["query"]["path"], self.text)

    def stop_sampler(self):
        if not self.sampler:
            return None
        # Normal builds emit no probes, so their completed worker starts are unknown.
        summary, self.sampler = self.sampler.stop(worker_starts(logs(self.s))), None
        return summary

    def finish_session(self):
        if self.s:
            if self.mover:
                self.mover.settle(self.s.proc.pid)
            summary = self.stop_sampler()  # Before shutdown, while the PIDs are still this session's.
            record = {"_session_id": self.session_id, "pid": self.s.proc.pid, "command": self.command,
                      "resources": resources(self.s.proc.pid, cpus=bool(self.mover)), "stderr": logs(self.s)}
            if summary:
                record["resource_summary"] = summary
            if self.mover:
                record["worker_cpu"] = self.mover.session(self.s.proc.pid, record["resources"], summary,
                                                          logged=worker_pids(record["stderr"]))
            self.row["processes"].append(record)
            self.s.shutdown()
            record["stderr"] = logs(self.s)
            self.s.close()
            self.s = None

    def config(self, member=False, option=False):
        # Unsaved config: the original source files and their directories stay untouched.
        project = {"name": self.row["project"], "sources": self.p["patterns"],
                   "compilerArgs": self.p["compiler_args"] + ([PARSE_WORK_OPTION] if option else [])}
        if member:
            project["virgilDependencies"] = [PARSE_WORK_MEMBER]
        return {"version": 1, "projects": [project]}

    def semantic_snapshot_diagnostics(self):
        expected = self.p["edits"]["semantic"]["expected"]
        begin, end = expected["range"]["start"], expected["range"]["end"]
        return [{"path": str(ROOT / self.p["query"]["path"]),
                 "beginLine": begin["line"] + 1, "beginColumn": begin["character"] + 1,
                 "endLine": end["line"] + 1, "endColumn": end["character"] + 1,
                 "kind": expected["code"], "message": expected["message"]}]

    def first_publication(self, launch, deadline):
        """Wait for the exact semantic publication at version 1, recording earlier ones.

        A parser publication, an empty clearing, another version or URI, or a
        different diagnostic never ends the interval; only the deadline does.
        """
        expected, seen = [self.p["edits"]["semantic"]["expected"]], []
        while True:
            msg = self.s.receive(deadline)
            now = time.perf_counter_ns()
            check("id" not in msg, ("unexpected pending request", msg))
            params = msg["params"]
            if (params["uri"] == self.uri and matches_version(params.get("version"), 1) and
                    params["diagnostics"] == expected):
                return now, seen
            seen.append({"uri": params["uri"], "version": params.get("version"),
                         "codes": [d.get("code") for d in params["diagnostics"]], "ms": (now - launch) / 1e6})

    def first_semantic(self, order, iteration):
        """A fresh process pair from launch to the opened edit's exact semantic publication."""
        scenario, warmup = "first_semantic_" + order, iteration < self.args.warmups
        documents = [(ROOT / self.p["base"] / ".virgil-lsp.json", json.dumps(self.config()), "json"),
                     (ROOT / self.p["query"]["path"], self.text + self.p["edits"]["semantic"]["append"], "virgil")]
        if order == "source_first":
            documents.reverse()
        self.version, self.command = 1, [str(self.exe), "--stdio"]
        self.session_id += 1
        launch = time.perf_counter_ns()
        self.s = Session(self.exe)
        self.sampler = ResourceSampler(self.s.proc.pid, "warmup" if warmup else scenario,
                                       worker_cpu=self.worker_cpu).start()
        started = time.perf_counter_ns()
        self.initialize()
        initialized = time.perf_counter_ns()
        opened = {}
        for path, text, language in documents:
            opened[language] = time.perf_counter_ns()
            open_document(self.s, path, text, language)
        published, seen = self.first_publication(launch, time.monotonic() + 60)
        # Untimed semantic barrier: the project snapshot holds exactly that diagnostic.
        self.snapshot(diagnostics=self.semantic_snapshot_diagnostics())
        trace = logs(self.s)
        self.row["samples"].append({"scenario": scenario, "iteration": iteration, "warmup": warmup,
            "version": 1, "server_pid": self.s.proc.pid, "latency_ms": (published - launch) / 1e6,
            "open_latency_ms": (published - opened["virgil"]) / 1e6,
            "config_open_latency_ms": (published - opened["json"]) / 1e6,
            "initialize_ms": (initialized - started) / 1e6,
            "discarded_analyses": discarded_analyses(trace),
            "earlier_publications": seen, "probes": probes(trace)})
        self.finish_session()

    def run_first_semantic(self):
        for i in range(self.args.warmups + self.args.operations):
            # Alternate which order runs first so neither always follows the other.
            for order in FIRST_SEMANTIC_ORDERS[::1 if i % 2 == 0 else -1]:
                self.first_semantic(order, i)

    def publication(self):
        """The query file's next nonempty publication at its current version.

        The parser's publication of an edit is empty, since it drops the
        file's semantic diagnostics, and a configuration change clears them
        before the replacement analysis; so only that analysis ends this.
        """
        deadline = time.monotonic() + 60
        while True:
            msg = self.s.receive(deadline)
            check("id" not in msg, ("unexpected pending request", msg))
            params = msg["params"]
            if self.current_diagnostics(params):
                return params

    def configure(self, config):
        self.config_version += 1
        self.config_text = json.dumps(config)
        notify(self.s, "textDocument/didChange", {"textDocument": {"uri": self.config_uri, "version": self.config_version},
                                                "contentChanges": [{"text": self.config_text}]})
        return self.publication()

    def edit(self, text):
        self.change(text)
        return self.publication()

    def checked(self, result):
        """Semantic oracle: the exact publication, then an untimed current snapshot."""
        self.validate_diagnostic("semantic", result)
        self.analysis_generation = self.snapshot(diagnostics=self.semantic_snapshot_diagnostics())["generation"]

    def run_parse_work(self):
        """Fixed edits and controls for unchanged versus changed parse work (#359)."""
        count = self.args.warmups + self.args.operations
        inputs = parse_work_inputs(self.row["project"], self.p)
        base_uris, member_uri = self.uris, (ROOT / inputs["member"]).as_uri()
        self.session()
        self.config_uri, self.config_version = (ROOT / self.p["base"] / ".virgil-lsp.json").as_uri(), 1
        open_document(self.s, ROOT / self.p["base"] / ".virgil-lsp.json", json.dumps(self.config()), "json")
        self.checked(self.edit(inputs["oracle"]))
        diagnostics = self.semantic_snapshot_diagnostics()
        # Every file unchanged: the explicit project analysis of the same texts.
        for i in range(count):
            self.measure("unchanged_reanalysis", i, lambda: self.request("virgil-lsp/analyze", {"uri": self.uri}),
                         lambda r: self.analysis(r, diagnostics))
        for scenario in ("body_edit", "signature_edit"):
            for i in range(count):
                self.measure(scenario, i, lambda: self.edit(inputs["edits"][scenario]["texts"][i % 2]), self.checked)
            self.checked(self.edit(inputs["oracle"]))
        for name, setting in (("membership", {"member": True}), ("options", {"option": True})):
            changed, reset = ("membership_add", "membership_remove") if name == "membership" else ("options_set", "options_reset")
            for i in range(count):
                if name == "membership":
                    self.uris = base_uris + [member_uri]
                self.measure(changed, i, lambda: self.configure(self.config(**setting)), self.checked)
                self.uris = base_uris
                self.measure(reset, i, lambda: self.configure(self.config()), self.checked)
        self.row["parse_work"] = {key: value for key, value in inputs.items() if key != "oracle"}
        self.row["parse_work"]["configurations"] = {
            name: {"text": text, "sha256": corpus.sha256(text.encode())} for name, text in (
                ("base", json.dumps(self.config())), ("member", json.dumps(self.config(member=True))),
                ("option", json.dumps(self.config(option=True))))}
        for edit in self.row["parse_work"]["edits"].values():
            del edit["texts"]
        self.finish_session()

    def run(self):
        count = self.args.warmups + self.args.operations
        try:
            if self.args.first_semantic:
                self.run_first_semantic()
                return
            if self.args.parse_work:
                self.run_parse_work()
                return
            for i in range(count):
                self.session()
                self.measure("fresh_analysis", i, lambda: self.request("virgil-lsp/analyze", {"uris": self.uris}),
                             self.analysis)
                if i != count - 1:
                    self.finish_session()
            for i in range(count):
                self.measure("reused_analysis", i, lambda: self.request("virgil-lsp/analyze", {"uris": self.uris}),
                             self.analysis)
            config_path = ROOT / self.p["base"] / ".virgil-lsp.json"
            open_document(self.s, config_path, json.dumps(self.config()), "json")
            self.definition(self.request("textDocument/definition", self.query))
            self.snapshot()
            if self.args.inlay_refresh:
                # Explicit URI lists have no project context and cannot run
                # the refresh comparison. Measure project-scoped transactions
                # after the unsaved configuration has been discovered.
                self.analysis_generation = self.snapshot()["generation"]
                # Discovering the config can add hints to an already open
                # single-file document. Only subsequent unchanged analyses
                # are required to leave the refresh count unchanged.
                refreshes_before = len(self.s.refreshes)
                for i in range(count):
                    self.measure("refresh_analysis", i,
                                 lambda: self.request("virgil-lsp/analyze", {"uri": self.uri}), self.analysis)
                if self.has_inlay_hints:
                    check(len(self.s.refreshes) == refreshes_before, "unchanged project analyses refreshed hints")
            references = {"context": {"includeDeclaration": True}}
            # The definition above waited for the configuration's first automatic
            # analysis, which a build with selections makes partial. An unmeasured
            # references request waits for a complete one, so that every
            # navigation request below sees a complete snapshot (ADR-0021).
            self.validate_references(self.request("textDocument/references", {**self.query, **references}))
            for i in range(count):
                for method, extra, validate in (
                    ("definition", {}, self.definition),
                    ("hover", {}, lambda r: check(r is not None and r["contents"]["kind"] == "plaintext" and
                                                 r["contents"]["value"].startswith(self.p["hover_prefix"]) and
                                                 r["range"] == self.p["query"]["range"], ("hover", r))),
                    ("references", references, self.validate_references),
                    ("prepareRename", {}, lambda r: check(r == {"placeholder": self.p["query"]["token"],
                                                               "range": self.p["query"]["range"]}, r)),
                    ("rename", {"newName": self.p["rename_to"]}, self.validate_rename)):
                    # Unmeasured freshness precondition; never a polling loop.
                    self.snapshot(complete=True)
                    self.measure(method, i, lambda: self.request("textDocument/" + method, {**self.query, **extra}), validate)
                comp = {**self.query, "position": self.p["completion_positions"][i % 2]}
                self.snapshot()
                self.measure("completion_miss", i, lambda: self.request("textDocument/completion", comp), self.validate_completion)
                self.measure("completion_hit", i, lambda: self.request("textDocument/completion", comp), self.validate_completion)
            for kind in ("syntax", "semantic"):
                for i in range(count):
                    self.restore()  # A definition reply drains the restore's analysis without sleeps.
                    self.measure(kind + "_diagnostic", i, lambda: self.diagnostic(kind),
                                 lambda r: self.validate_diagnostic(kind, r))
            if self.sampler:
                self.sampler.sample()
                self.sampler.mark("session")
            anchor = self.p["query"]["anchor"]
            check(self.text.count(anchor) == 1, ("query anchor must occur once", anchor))
            for i in range(count):
                # The restore's definition waits for the edit's automatic analysis,
                # which a build with partial analyses makes partial; references then
                # needs a complete one (ADR-0021, section 8). A restore that took
                # too long to leave time before the idle period is repeated.
                late = 0
                while True:
                    restore_started = time.monotonic()
                    self.restore(self.text.replace(anchor, f"{anchor} /* {self.version + 1} */"))
                    complete = self.snapshot_complete(self.snapshot())
                    delay_ms = (time.monotonic() - restore_started) * 1000
                    if delay_ms < REFERENCES_AFTER_EDIT_LIMIT_MS:
                        break
                    late += 1
                    check(late < REFERENCES_AFTER_EDIT_ATTEMPTS,
                          ("references_after_edit", i, "restore-to-flush delay reached its limit (ms)",
                           round(delay_ms, 1), REFERENCES_AFTER_EDIT_LIMIT_MS))

                def check_send_deadline():
                    delay_ms = (time.monotonic() - restore_started) * 1000
                    check(delay_ms < REFERENCES_AFTER_EDIT_LIMIT_MS,
                          ("references_after_edit", i, "restore-to-flush delay reached its limit (ms)",
                           round(delay_ms, 1), REFERENCES_AFTER_EDIT_LIMIT_MS))

                self.measure("references_after_edit", i,
                             lambda: self.request("textDocument/references", {**self.query, **references},
                                                  after_send=check_send_deadline),
                             self.validate_references)
                self.row["samples"][-1]["complete_before"] = complete
                self.row["samples"][-1]["late_restores"] = late
            self.restore()
            if self.args.error_result and self.row["project"] == "aeneas":
                # Reproduce #240's diagnostic-bearing RESULT growth cliff.
                # Generated overlays leave the reviewed corpus pin unchanged.
                extra = "".join(f"def reviewPad{i}(x: int) -> int {{ var y = x + 1; return y; }}\n"
                                for i in range(900))
                self.validate_diagnostic("semantic", self.diagnostic("semantic", extra))
                diagnostics = self.semantic_snapshot_diagnostics()
                self.analysis_generation = self.snapshot(diagnostics=diagnostics)["generation"]
                for i in range(count):
                    self.measure("error_analysis", i,
                                 lambda: self.request("virgil-lsp/analyze", {"uris": self.uris}),
                                 lambda r: self.analysis(r, diagnostics))
            if self.args.typing_burst:
                for i in range(count):
                    self.typing_burst(i)
            self.finish_session()
            if self.args.editor_session:
                self.session(editor=True)
                open_document(self.s, config_path, json.dumps(self.config()), "json")
                for i in range(count):
                    self.editor_session(i)
                self.finish_session()
        except BaseException:
            if self.s:
                self.row["failure"] = {"_session_id": self.session_id, "pid": self.s.proc.pid,
                                       "transcript": self.s.transcript, "stderr": logs(self.s)}
            raise
        finally:
            if self.sampler:
                self.sampler.stop()
                self.sampler = None
            if self.s:
                self.s.close()


def record_complete_analyses(blocks):
    probed_builds, inconsistent, session_flags = set(), {}, []
    for block in blocks:
        build = block["build"]
        traces = {record.pop("_session_id"): record for record in block["processes"]}
        if "failure" in block:
            failed = block["failure"]
            traces[failed.pop("_session_id")] = failed
        by_session = {}
        for session_id, record in traces.items():
            server = [p for p in probes(record["stderr"]) if p["process"] == "server"]
            installed = collections.Counter(p["analysis_id"] for p in server if p["metric"] == "snapshot_bytes")
            flags = [p for p in server if p["metric"] == "snapshot_complete"]
            if flags:
                probed_builds.add(build)
            values = {p["analysis_id"]: p["value"] for p in flags if p["value"] in (0, 1)}
            if installed != collections.Counter(p["analysis_id"] for p in flags) or len(values) != len(flags):
                inconsistent.setdefault(build, (build, block["project"], record["pid"], "inconsistent snapshot_complete probes"))
            by_session[session_id] = values
        session_flags.append(by_session)

    for block, by_session in zip(blocks, session_flags):
        for sample in block["samples"]:
            if sample["scenario"] in ("syntax_diagnostic", "semantic_diagnostic", "editor_session"):
                generations = sample.pop("_snapshot_generations")
                flags = by_session[sample.pop("_session_id")]
                known = block["build"] in probed_builds and sample["probes"] and all(g in flags for g in generations)
                sample["complete_analyses"] = sum(flags[g] for g in generations) if known else None
    return next((problem for build, problem in inconsistent.items() if build in probed_builds), None)


def summaries(blocks):
    groups = collections.defaultdict(list)
    for block in blocks:
        for sample in block["samples"]:
            scenario = sample["scenario"]
            if scenario == "editor_session":
                check(sample["completion_requests"] > 0, "editor session sent no completion requests")
            if sample["warmup"]:
                continue
            key = (block["build"], block["project"], scenario)
            if scenario != "editor_session":
                groups[key + ("latency_ms",)].append(sample["latency_ms"])
            for metric in ("diagnostic_latency_ms", "worker_replacements", "worker_starts", "open_latency_ms",
                           "config_open_latency_ms", "initialize_ms", "discarded_analyses",
                           *EDITOR_NUMERIC_METRICS):
                if metric in sample:
                    groups[key + (metric,)].append(sample[metric])
            # Unknown without probes; never a measured zero.
            if sample.get("complete_analyses") is not None:
                groups[key + ("complete_analyses",)].append(sample["complete_analyses"])
            for value in sample.get("names_latency_ms", ()):
                groups[key + ("names_latency_ms",)].append(value)
            for word, value in sample.get("word_first_names_ms", {}).items():
                if value is not None:
                    groups[key + ("word_first_names_ms." + word,)].append(value)
            # Preserve each worker transaction, even if an operation runs several.
            for probe in sample["probes"]:
                if (probe["process"], probe["metric"]) != ("server", "snapshot_complete"):
                    groups[key + (probe["process"] + "." + probe["metric"],)].append(probe["value"])
        # One value per observed PID and measured phase; an unknown HWM is left out, not zero.
        for process in block.get("processes", ()):
            for record in process.get("resource_summary", {}).get("processes", []):
                for phase, values in record["phases"].items():
                    if phase in ("session", "warmup"):
                        continue
                    key = (block["build"], block["project"], phase)
                    groups[key + (record["role"] + ".max_rss_bytes",)].append(values["max_rss_bytes"])
                    if values["hwm_bytes"] is not None:
                        groups[key + (record["role"] + ".hwm_bytes",)].append(values["hwm_bytes"])
    return [{"build": b, "project": p, "scenario": s, "metric": m, **summarize(v)}
            for (b, p, s, m), v in sorted(groups.items())]


def write_json(path, result):
    text = json.dumps(result, indent=2) + "\n"
    if path == "-":
        sys.stdout.write(text)
    else:
        Path(path).write_text(text)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", action="append", type=Path, help="repeat for interleaved A/B process blocks")
    parser.add_argument("--blocks", type=int, default=3)
    parser.add_argument("--operations", type=int, default=5)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--project", action="append", choices=["small", "util", "aeneas"])
    parser.add_argument("--cpu", default="auto", help="auto pins the first allowed CPU with taskset; none disables")
    parser.add_argument("--worker-cpu", type=int, help=WORKER_CPU_HELP)
    parser.add_argument("--output", default="-", help="JSON file, or - for stdout")
    parser.add_argument("--smoke", action="store_true", help="small fixture, one block/operation, no warmups")
    parser.add_argument("--require-probes", action="store_true", help="fail unless all phase/GC metrics are present")
    parser.add_argument("--inlay-refresh", action="store_true", help="advertise and acknowledge inlay-hint refresh requests")
    parser.add_argument("--error-result", action="store_true",
                        help="also repeat Aeneas analyses with an unresolved name and 900 extra functions (#240)")
    parser.add_argument("--typing-burst", action="store_true",
                        help="also type four letters 20 ms apart, cancelling obsolete completions (#262)")
    parser.add_argument("--editor-session", action="store_true",
                        help="also replay a recorded editor session: type fixed text key by key with "
                             "coalesced changes, inlay hints, completion and semantic tokens")
    parser.add_argument("--editor-hints", choices=("every-change", "after-typing"),
                        help="with --editor-session: inlay hints after every change, or one after typing")
    parser.add_argument("--key-ms", type=float,
                        help="with --editor-session: mean milliseconds between typed keys (default 100)")
    parser.add_argument("--editor-oracle", choices=("end", "body"),
                        help="with --editor-session: the unresolved name that makes the final diagnostic "
                             "observable, appended at the end of the file (end, the default) or on its own "
                             "line inside the edited body, after the typed text (body)")
    parser.add_argument("--first-semantic", action="store_true",
                        help="instead time fresh launches to the first semantic diagnostic, in both open orders (#338)")
    parser.add_argument("--parse-work", action="store_true",
                        help="instead time fixed edits, membership and option changes, and an unchanged control (#359)")
    args = parser.parse_args(argv)
    executables = [(ROOT / p).resolve() for p in args.exe or [ROOT / "build/virgil-lsp"]]
    problem = worker_cpu_problem(args.cpu, args.worker_cpu, executables)
    if problem:
        parser.error(problem)
    if args.first_semantic and (args.error_result or args.typing_burst or args.inlay_refresh or
                                args.parse_work or args.editor_session):
        parser.error("--first-semantic runs alone; measure the other workloads separately")
    if args.parse_work and (args.error_result or args.typing_burst or args.inlay_refresh or args.editor_session):
        parser.error("--parse-work runs alone; measure the other workloads separately")
    if not args.editor_session and (args.editor_hints is not None or args.key_ms is not None or
                                    args.editor_oracle is not None):
        parser.error("--editor-hints, --editor-oracle, and --key-ms require --editor-session")
    if args.editor_hints is None:
        args.editor_hints = "every-change"
    if args.editor_oracle is None:
        args.editor_oracle = "end"
    if args.key_ms is None:
        args.key_ms = 100
    if not math.isfinite(args.key_ms) or args.key_ms <= 0:
        parser.error("--key-ms must be positive and finite")
    if args.smoke and args.editor_session:
        parser.error("--editor-session cannot be combined with --smoke")
    if args.smoke:
        args.blocks, args.operations, args.warmups, args.project = 1, 1, 0, ["small"]
    check(args.blocks > 0 and args.operations > 0 and args.warmups >= 0, "invalid sample counts")
    return args, executables


def configuration(args):
    return {"blocks": args.blocks, "operations": args.operations, "warmups": args.warmups,
            "error_result": args.error_result, "typing_burst": args.typing_burst,
            "inlay_refresh": args.inlay_refresh, "first_semantic": args.first_semantic,
            "parse_work": args.parse_work, "editor_session": args.editor_session,
            "editor_hints": args.editor_hints, "editor_oracle": args.editor_oracle, "key_ms": args.key_ms}


def main():
    args, executables = parse_args()
    os.chdir(ROOT)
    pinned, checked_projects = corpus.validate(strict=not args.smoke)
    affinity = pin_cpu(args.cpu)
    mover = WorkerCpu(args.worker_cpu, executables) if args.worker_cpu is not None else None
    result = {"schema": 1, "started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "command": [sys.executable, *sys.argv], "root": str(ROOT),
              "server_revision": corpus.git_revision(ROOT, "rev-parse", "HEAD"),
              "git_status": corpus.git_revision(ROOT, "status", "--short"),
              "host": host_info(affinity, mover.info if mover else None),
              "corpus_sha256": corpus.sha256(corpus.MANIFEST.read_bytes()), "corpus": pinned,
              "configuration": configuration(args),
              "builds": [binary_info(p, args.smoke) for p in executables], "blocks": []}
    try:
        try:
            for block in range(args.blocks):
                order = list(range(len(executables)))
                if block % 2:
                    order.reverse()
                for project in args.project or pinned["projects"]:
                    for build in order:
                        row = {"block": block, "build": build, "project": project, "samples": [], "processes": []}
                        result["blocks"].append(row)
                        protocol = (result["builds"][build].get("analysis_protocol") or {}).get("version")
                        Block(executables[build], pinned["projects"][project], args, row, mover, protocol).run()
                        print(f"block {block + 1}, build {build}, {project}: all semantic checks passed", file=sys.stderr)
        finally:
            completeness_problem = record_complete_analyses(result["blocks"])
        check(completeness_problem is None, completeness_problem)
        if mover:
            check(not mover.info["problems"], ("workers not kept on --worker-cpu", mover.info["problems"]))
        expected = {**pinned, "projects": {name: pinned["projects"][name] for name in checked_projects}}
        check(corpus.generate(checked_projects, pinned["virgil_source_revision"]) == expected,
              "benchmark mutated the corpus")
        result["summary"] = summaries(result["blocks"])
        if args.require_probes:
            worker_metrics = {"parse_us", "verify_us", "collect_us", "query_us", "request_decode_us",
                              "result_encode_us", "gc_count", "allocated_bytes", "heap_after_handle_bytes",
                              "live_after_gc_bytes", "force_gc_us", "result_bytes"}
            server_metrics = {"request_encode_us", "result_decode_us", "roundtrip_us", "gc_count", "allocated_bytes"}
            # A build either has the parse-work probes in every transaction or in none.
            parse_builds = {block["build"] for block in result["blocks"] for sample in block["samples"]
                            for probe in sample["probes"] if probe["metric"] in PARSE_WORK_METRICS}
            # A build either splits capture into its read and its hash in every
            # capture or in none, so an older build can be the control.
            split_builds = {block["build"] for block in result["blocks"] for sample in block["samples"]
                            for probe in sample["probes"] if probe["metric"] in CAPTURE_SPLIT_METRICS}
            # A build either reports the collection's CPU and context switches
            # in every worker transaction that has force_gc_us or in none, so an
            # older build, and a darwin build, can be the control.
            gc_cpu_builds = {block["build"] for block in result["blocks"] for sample in block["samples"]
                             for probe in sample["probes"] if probe["metric"] in GC_CPU_METRICS}
            check(not args.parse_work or parse_builds, "no build has the parse-work probes")
            for block in result["blocks"]:
                for sample in block["samples"]:
                    measured = collections.defaultdict(list)
                    for probe in sample["probes"]:
                        measured[probe["process"]].append(probe["metric"])
                    scenario = sample["scenario"]
                    if scenario == "typing_burst":
                        check(typing_burst_probed(sample), (scenario, "missing useful transactions"))
                    elif scenario == "editor_session":
                        check(editor_final_analysis_probed(sample),
                              (scenario, "missing completed automatic analysis"))
                    elif scenario.startswith("first_semantic_"):
                        # A discarded or single-file analysis may precede the project's.
                        for role, required in (("worker", worker_metrics), ("server", server_metrics)):
                            check(all(metric in measured[role] for metric in required),
                                  ("missing transaction probes", block["build"], block["project"], scenario, role, measured[role]))
                        check("capture_us" in measured["server"] and "worker_start_us" in measured["server"],
                              (scenario, "missing capture or worker start"))
                    elif scenario in PARSE_WORK_SCENARIOS:
                        probed = block["build"] in parse_builds
                        required = {"worker": worker_metrics | (set(PARSE_WORK_METRICS) if probed else set()),
                                    "server": server_metrics | {"capture_us"} | (
                                        {"substitution_us", "substituted_files", "prepare_us"} if probed else set())}
                        if probed and scenario != "unchanged_reanalysis":
                            required["server"].add("complete_us")
                        for role in ("worker", "server"):
                            check(all(measured[role].count(metric) == 1 for metric in required[role]),
                                  ("missing/duplicate transaction probes", block["build"], block["project"], scenario, role, measured[role]))
                        check("worker_start_us" not in measured["server"], (scenario, "unexpected worker replacement/start"))
                    elif scenario == "references_after_edit" and not sample["complete_before"] and any(
                            p["metric"] == "merged" for p in sample["probes"]):
                        # The restore left a partial snapshot, which the request
                        # merged into the context's base (ADR-0022): one merge, for
                        # the request, and no worker transaction.
                        merges = [p["value"] for p in sample["probes"] if p["metric"] == "merged"]
                        check(merges == [2], (scenario, block["build"], "not one merge for the request", merges))
                        check(not measured["worker"], (scenario, "unexpected worker transaction beside a merge", measured["worker"]))
                        check("snapshot_complete" not in measured["server"], (scenario, "unexpected analysis beside a merge"))
                    elif scenario == "references_after_edit" and not sample["complete_before"]:
                        # The restore left a partial snapshot: exactly one automatic
                        # analysis transaction, and a complete one.
                        required = {"worker": worker_metrics,
                                    "server": server_metrics | {"capture_us", "snapshot_bytes", "snapshot_complete"}}
                        for role in ("worker", "server"):
                            check(all(measured[role].count(metric) == 1 for metric in required[role]),
                                  ("missing/duplicate transaction probes", block["build"], block["project"], scenario, role, measured[role]))
                        flags = [p["value"] for p in sample["probes"] if p["metric"] == "snapshot_complete"]
                        check(flags == [1], (scenario, block["build"], "the analysis wasn't complete", flags))
                        check("worker_start_us" not in measured["server"], (scenario, "unexpected worker replacement/start"))
                    elif scenario in ("fresh_analysis", "reused_analysis", "completion_miss", "rename", "semantic_diagnostic", "error_analysis", "refresh_analysis"):
                        for role, required in (("worker", worker_metrics), ("server", server_metrics)):
                            check(all(measured[role].count(metric) == 1 for metric in required),
                                  ("missing/duplicate transaction probes", block["build"], block["project"], scenario, role, measured[role]))
                        capture = "rename_capture_us" if scenario == "rename" else "capture_us"
                        check(measured["server"].count(capture) == 1, (scenario, "missing capture"))
                        started = "worker_start_us" in measured["server"]
                        check(started == (scenario == "fresh_analysis"), (scenario, "unexpected worker replacement/start"))
                    else:
                        # Also references_after_edit after a complete snapshot: a build
                        # without partial analyses, or one whose analysis selected every file.
                        # An edit's synchronous parser diagnostics are the server's own parse.
                        measured["server"] = [m for m in measured["server"] if m != "parser_diagnostics_us"]
                        check(not any(measured.values()), (scenario, "unexpected analysis on cached/syntax path", dict(measured)))
                    problem = capture_split_problem(block["build"] in split_builds, measured["server"])
                    check(problem is None, (scenario, block["build"], problem))
                    problem = gc_cpu_problem(block["build"] in gc_cpu_builds, measured["worker"])
                    check(problem is None, (scenario, block["build"], problem))

        for row in result["summary"]:
            first = row["scenario"].startswith("first_semantic_")
            if row["scenario"] == "editor_session":
                if row["metric"].startswith(("server.", "worker.")):
                    continue
                print(f"build {row['build']} {row['project']} {row['scenario']} {row['metric']}: "
                      f"median {row['median']:.3f}, p10–p90 {row['p10']:.3f}–{row['p90']:.3f}, "
                      f"MAD {row['mad']:.3f}", file=sys.stderr)
            elif row["metric"] == "latency_ms" or first and row["metric"] in ("open_latency_ms", "initialize_ms"):
                metric = f" {row['metric']}" if row["metric"] != "latency_ms" else ""
                tail = f", p50 {row['p50']:.3f}, p95 {row['p95']:.3f}" if first else ""
                print(f"build {row['build']} {row['project']} {row['scenario']}{metric}: "
                      f"median {row['median']:.3f} ms, p10–p90 {row['p10']:.3f}–{row['p90']:.3f}, "
                      f"MAD {row['mad']:.3f}{tail}", file=sys.stderr)
        editor = collections.defaultdict(lambda: [0, 0])
        for block in result["blocks"]:
            for sample in block["samples"]:
                if sample["scenario"] == "editor_session" and not sample["warmup"]:
                    counts = editor[(block["build"], block["project"])]
                    counts[0] += sample["completion_names"]
                    counts[1] += sample["completion_requests"]
        for (build, project), (names, requests) in sorted(editor.items()):
            print(f"build {build} {project} editor_session completion names/requests: "
                  f"{names}/{requests} ({names / requests:.1%})", file=sys.stderr)
    except BaseException as error:
        result["error"] = repr(error)
        if args.output != "-" or (mover and mover.info["problems"]):
            write_json("-" if args.output == "-" else args.output + ".failure.json", result)
        raise
    finally:
        if mover:
            mover.close()
    write_json(args.output, result)


if __name__ == "__main__":
    main()
