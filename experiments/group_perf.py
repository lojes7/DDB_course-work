"""Measure the real WAL commit queue with fresh, equal-size loopback workloads."""

import os
import random
import tempfile
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median, quantiles
from unittest.mock import patch

from src.native import Warehouse, rpc
from src.store.engine import Store

COMMITS = 256
REPEATS = 5
BOOTSTRAP = 4_000
MATRIX = [(c, w, 0) for c in (1, 4, 16) for w in (0, 2, 5, 12)] + [
    (4, w, delay) for delay in (1, 3) for w in (0, 2)
]


def measure_fsync(folder):
    # Use an append to a regular file on the WAL's filesystem before each real fsync.
    samples = []
    with (folder / "fsync.jsonl").open("wb", buffering=0) as file:
        for _ in range(COMMITS):
            file.write(b'{"kind":"COMMIT","tx":"benchmark","lsn":1234,"prev":1233}\n')
            start = time.monotonic_ns()
            os.fsync(file.fileno())
            samples.append(time.monotonic_ns() - start)
    (folder / "fsync.jsonl").unlink()
    return samples


def run_trial(root, concurrency, window, delay):
    folder = root / "A"
    folder.mkdir()
    warehouse = Warehouse(folder, "A")
    transactions = {f"tx-{i}": i for i in range(COMMITS)}
    durations = []
    try:
        for tx, i in transactions.items():
            warehouse.execute("begin", {"tx_id": tx})
            warehouse.execute("put", {"tx_id": tx, "sku": f"item-{i}", "value": i})
        warehouse.execute("group", {"ms": window})
        # Warm up the connection path and have all clients enter their first request together.
        rpc(root, "A", "read", {})
        first = threading.Barrier(concurrency)
        tx_ids = list(transactions)

        def submit(client):
            first.wait(timeout=5)
            samples = []
            for tx in tx_ids[client::concurrency]:
                start = time.monotonic_ns()
                reply = rpc(root, "A", "commit", {"tx_id": tx})
                end = time.monotonic_ns()
                samples.append({"tx": tx, "start_ns": start, "end_ns": end, **reply})
            return samples

        fsync = os.fsync
        wal_fd = warehouse.wal.file.fileno()

        def sync_and_measure(fd):
            if fd != wal_fd:
                return fsync(fd)
            start = time.monotonic_ns()
            # Perturb one actual COMMIT sync at a time. Other file descriptors are unaffected.
            if delay:
                time.sleep(delay / 1_000)
            fsync(fd)
            durations.append(time.monotonic_ns() - start)

        with patch.object(os, "fsync", sync_and_measure), ThreadPoolExecutor(
            concurrency
        ) as pool:
            samples = [
                sample
                for client in pool.map(submit, range(concurrency))
                for sample in client
            ]
        flushes = [
            b
            for b in warehouse.wal.batches
            if any(tx in transactions for tx in b["commits"])
        ]
    finally:
        warehouse.close()

    # Reopen the same WAL with production recovery and verify every committed version.
    reopened = Store(folder, "A")
    try:
        recovered = [
            reopened.execute("read", {"sku": f"item-{i}"})["value"]
            for i in transactions.values()
        ]
    finally:
        reopened.close()
    return {
        "samples": samples,
        "flushes": flushes,
        "sync_ns": durations,
        "recovered": recovered,
    }


def run_group_perf(evidence):
    rng = random.Random(evidence.seed)
    for repeat in range(REPEATS):
        with tempfile.TemporaryDirectory(dir=evidence.data) as temp:
            # Use the evidence volume, not the OS's potentially RAM-backed temporary directory.
            samples = measure_fsync(Path(temp))
        evidence.event("fsync_baseline", repeat=repeat, samples_ns=samples)
        order = MATRIX.copy()
        rng.shuffle(order)
        for concurrency, window, delay in order:
            with tempfile.TemporaryDirectory(dir=evidence.data) as temp:
                trial = run_trial(Path(temp), concurrency, window, delay)
            evidence.event(
                "group_trial",
                repeat=repeat,
                concurrency=concurrency,
                window_ms=window,
                fsync_extra_ms=delay,
                **trial,
            )


def percentile95(values):
    return quantiles(values, n=100, method="inclusive")[94]


def bootstrap_median(values, draws):
    # Draw whole-run values together. Treating commits within a batch as independent is optimistic.
    estimates = [median(values[i] for i in draw) for draw in draws]
    bounds = quantiles(estimates, n=40, method="inclusive")
    return {"median": median(values), "ci95": [bounds[0], bounds[-1]]}


def summarize(rows, seed):
    rng = random.Random(seed)
    draws = [rng.choices(range(REPEATS), k=REPEATS) for _ in range(BOOTSTRAP)]
    groups = defaultdict(list)
    for row in rows:
        if row["kind"] == "group_trial":
            groups[row["concurrency"], row["window_ms"], row["fsync_extra_ms"]].append(
                row
            )

    stats, rates = {}, {}
    for setting, trials in sorted(groups.items()):
        trials.sort(key=lambda t: t["repeat"])
        durations = [
            [(s["end_ns"] - s["start_ns"]) / 1e6 for s in t["samples"]] for t in trials
        ]
        rates[setting] = [
            COMMITS
            * 1e9
            / (
                max(s["end_ns"] for s in t["samples"])
                - min(s["start_ns"] for s in t["samples"])
            )
            for t in trials
        ]
        stats[setting] = {
            "commits": sum(map(len, durations)),
            "flushes": median(len(t["flushes"]) for t in trials),
            "latency_p50_ms": bootstrap_median([median(d) for d in durations], draws),
            "latency_p95_ms": bootstrap_median(
                [percentile95(d) for d in durations], draws
            ),
            "commits_per_second": bootstrap_median(rates[setting], draws),
            "sync_p50_ms": median(median(t["sync_ns"]) for t in trials) / 1e6,
        }
    for (concurrency, window, delay), report in stats.items():
        paired = zip(rates[concurrency, window, delay], rates[concurrency, 0, delay])
        report["throughput_ratio"] = bootstrap_median([a / b for a, b in paired], draws)

    baseline = sorted(
        (r for r in rows if r["kind"] == "fsync_baseline"), key=lambda r: r["repeat"]
    )
    calls = [[ns / 1e6 for ns in r["samples_ns"]] for r in baseline]
    return {
        "fsync": {
            "samples": sum(map(len, calls)),
            "p50_ms": bootstrap_median([median(c) for c in calls], draws),
            "p95_ms": bootstrap_median([percentile95(c) for c in calls], draws),
        },
        "trials": [
            {"concurrency": c, "window_ms": w, "fsync_extra_ms": d, **s}
            for (c, w, d), s in stats.items()
        ],
    }


def covered_by_sync(trial):
    commits = {s["tx"]: s for s in trial["samples"]}
    covered = Counter(tx for batch in trial["flushes"] for tx in batch["commits"])
    return (
        len(commits) == len(trial["samples"]) == COMMITS
        and covered == Counter(commits.keys())
        and len(trial["sync_ns"]) == len(trial["flushes"])
        and all(ns > 0 for ns in trial["sync_ns"])
        and all(
            not (s := commits[tx])["duplicate"]
            and s["effects"] == {f"item-{tx[3:]}": int(tx[3:])}
            and s["start_ns"] <= b["at_ns"] <= s["ack_ns"] <= s["end_ns"]
            and s["commit_lsn"] <= b["through"] <= s["durable"]
            for b in trial["flushes"]
            for tx in b["commits"]
        )
    )


def grade_group_perf(rows, seed):
    rng = random.Random(seed)
    expected = []
    for repeat in range(REPEATS):
        settings = MATRIX.copy()
        rng.shuffle(settings)
        expected.extend((repeat, *s) for s in settings)
    trials = [r for r in rows if r["kind"] == "group_trial"]
    baseline = [r for r in rows if r["kind"] == "fsync_baseline"]
    return {
        "balanced_randomized_trials": [
            (r["repeat"], r["concurrency"], r["window_ms"], r["fsync_extra_ms"])
            for r in trials
        ]
        == expected,
        "fsync_baseline": [r["repeat"] for r in baseline] == list(range(REPEATS))
        and all(
            len(r["samples_ns"]) == COMMITS and all(ns > 0 for ns in r["samples_ns"])
            for r in baseline
        ),
        "commit_ack_after_sync": all(covered_by_sync(t) for t in trials),
        "all_values_after_reopen": all(
            t["recovered"] == list(range(COMMITS)) for t in trials
        ),
        "zero_window_and_single_client_flush_per_commit": all(
            len(t["flushes"]) == COMMITS
            for t in trials
            if t["window_ms"] == 0 or t["concurrency"] == 1
        ),
        "shared_batches_observed": any(
            len(t["flushes"]) < COMMITS for t in trials if t["concurrency"] > 1
        ),
    }
