"""Mechanical checks for the supervisor, the SQLite baseline, and audit artifacts."""

import json
import signal
import threading
from urllib.request import urlopen

from experiments.audit_diff import grade_audit_diff
from experiments.group_perf import grade_group_perf
from experiments.histories import check_fixture
from experiments.net_timeout import grade_network
from experiments.scenario import evaluate
from experiments.selection import grade_selection
from src.audit import compress, dependencies, project, register
from src.invariants import inventory_invariants
from src.reference import SKU
from src.webserver import make_server

PLANNED = [
    "T00",
    "T01",
    "T02",
    "T03",
    "T04",
    "E01a",
    "E01b",
    "E01c",
    "E01d",
    *[f"E{i:02}" for i in range(2, 12)],
    "M01",
    "M02",
    "D01",
    "D02",
]

# Keep the course case IDs stable; extended experiments have independent, replayable archives.
SUPPLEMENTAL = ["BASE", "AUDIT-PERF", "GROUP-PERF", "AUDIT-DIFF", "NET-2PC"]


def smoke(lab):
    # Test the real Web entry point while one of its child processes is down.
    server = make_server(lab, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(base, timeout=5) as page:
            lab.evidence.event(
                "page", status=page.status, has_app=b"app.js" in page.read()
            )
        lab.action("A", "kill", {})
        with urlopen(base + "/api/status", timeout=5) as response:
            lab.evidence.event("offline_view", snapshot=json.load(response))
        lab.action("A", "restart", {})
        lab.action("A", "read", {"sku": SKU})
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def baseline(lab):
    lab.action("coordinator", "inventory", {})
    req = {
        "source": "A",
        "target": "B",
        "sku": SKU,
        "quantity": 3,
        "transfer_id": "baseline-001",
    }
    lab.action("coordinator", "transfer", req)
    lab.action("coordinator", "transfer", req)
    try:
        lab.action(
            "coordinator",
            "transfer",
            {**req, "quantity": 99, "transfer_id": "baseline-002"},
        )
    except ValueError:
        pass
    lab.action("B", "kill", {})
    lab.action("B", "restart", {})
    lab.action("coordinator", "inventory", {})


def grade(case, rows, seed):
    # Compute from archived observations rather than trusting the previously saved verdict.
    if case == "T00":
        ready = {
            n["node_id"]: n
            for n in rows
            if n["kind"] == "ready" and n["generation"] == 1
        }
        second = next(
            (
                n
                for n in rows
                if n["kind"] == "ready" and n["node_id"] == "A" and n["generation"] == 2
            ),
            {},
        )
        snapshots = [
            n["snapshot"]["nodes"] for n in rows if n["kind"] == "offline_view"
        ]
        facts = {
            "three_processes": len({n["pid"] for n in ready.values()}) == 3,
            "distinct_storage": len({n["directory"] for n in ready.values()}) == 3,
            "page_served": any(
                n["kind"] == "page" and n["status"] == 200 and n["has_app"]
                for n in rows
            ),
            "observed_sigkill": any(
                n["kind"] == "exit"
                and n["node_id"] == "A"
                and n["returncode"] == -signal.SIGKILL
                for n in rows
            ),
            "supervisor_survived": any(
                {n["node_id"]: n["online"] for n in view}
                == {"A": False, "B": True, "coordinator": True}
                for view in snapshots
            ),
            "same_directory": bool(second)
            and second["directory"] == ready.get("A", {}).get("directory"),
            "new_process": bool(second)
            and second["pid"] != ready.get("A", {}).get("pid"),
            "read_after_restart": any(
                n["kind"] == "return"
                and n["action"] == "read"
                and n.get("result", {}).get("value") == 12
                for n in rows
            ),
        }
    elif case == "BASE":
        returns = [r for r in rows if r["kind"] == "return"]
        receipts = [
            r["result"]
            for r in returns
            if r["action"] == "transfer" and r["state"] == "ok"
        ]
        counts = [
            r["result"]["stock"]
            for r in returns
            if r["action"] == "inventory" and r["state"] == "ok"
        ]
        facts = {
            "initial_and_final": counts == [{"A": 12, "B": 5}, {"A": 9, "B": 8}],
            "deduplicated": len(receipts) == 2
            and [r["duplicate"] for r in receipts] == [False, True],
            "insufficient_rejected": any(
                r["action"] == "transfer" and r["state"] == "rejected" for r in returns
            ),
            "after_restart": any(
                r["action"] == "restart" and r["state"] == "ok" for r in returns
            ),
            "register_projections": register(project(rows))["verdict"] == "valid",
        }
    elif case in ("E07", "E08", "E09"):
        inputs = [r for r in rows if r["kind"] == "labelled_fixture"]
        facts = {
            "independent_fixture": len(inputs) == 1
            and check_fixture(case, inputs[0]["history"])["passed"]
        }
    elif case == "E11":
        import gzip
        import json as json_codec
        import random

        records = [r for r in rows if r["kind"] == "sampling"]
        facts = {"sampling_record": len(records) == 1}
        for record in records:
            history = record["history"]
            packed, stats = compress(history)
            restored = json_codec.loads(gzip.decompress(packed))
            bad = record["known_bad_key"]
            keys = sorted(history["initial"])
            expected = [
                bad in random.Random(seed + i).sample(keys, record["keys_per_draw"])
                for i in range(32)
            ]
            observed = [
                register(restored, sample=record["keys_per_draw"], seed=seed + i)[
                    "verdict"
                ]
                for i in range(32)
            ]
            facts.update(
                roundtrip=history == restored,
                compression=stats == record["compression"],
                exact=register(restored) == record["exact"]
                and record["exact"]["verdict"] == "invalid",
                detection=[x == "invalid" for x in observed] == expected
                and sum(expected) == record["detected"],
                recorded=record["draws"]
                == [{"seed": seed + i, "verdict": v} for i, v in enumerate(observed)],
            )
    elif case == "AUDIT-PERF":
        samples = [r for r in rows if r["kind"] == "timing"]
        facts = {
            "sizes": sorted(r["length"] for r in samples)
            == [4] * 5 + [8] * 5 + [12] * 5,
            "samples": all(
                r["elapsed_ns"] > 0
                and register(r["history"])["verdict"] == r["verdict"] == "valid"
                for r in samples
            ),
        }
    elif case == "GROUP-PERF":
        facts = grade_group_perf(rows, seed)
    elif case == "AUDIT-DIFF":
        facts = grade_audit_diff(rows, seed)
    elif case == "NET-2PC":
        facts = grade_network(rows)
    elif case == "M02" and any(r["kind"] == "quantitative_selection" for r in rows):
        facts = grade_selection(rows)
    elif any(r["kind"] == "course_case" for r in rows):
        from experiments.native_cases import CHECKS
        from experiments.scenario import PHASES

        comparisons = {r["name"]: r for r in rows if r["kind"] == "comparison"}
        facts = {
            name: name in comparisons
            and comparisons[name]["actual"] == comparisons[name]["expected"]
            for name in CHECKS[case]
        }
        # Later measurements extend earlier recipes without changing their archived verdicts.
        for name in comparisons.keys() - facts.keys():
            facts[name] = comparisons[name]["actual"] == comparisons[name]["expected"]
        if case == "E10" and any(r["kind"] == "inventory_validation" for r in rows):
            facts["business"] = inventory_invariants(rows)["verdict"] == "satisfied"
        if case in PHASES:
            hits = [
                r
                for r in rows
                if r["kind"] == "probe_hit" and r["phase"] == PHASES[case]
            ]
            facts["real_sigkill"] = any(
                e["kind"] == "probe_exit"
                and e["token"] == h["token"]
                and e["pid"] == h["pid"]
                and e["returncode"] == -9
                for h in hits
                for e in rows
            )
    elif case not in ("LIVE",):
        facts = evaluate(case, rows)
    else:
        facts = {}
    replayed = []
    for row in rows:
        if row["kind"] == "check":
            h, mode = row["history"], row["mode"]
            if row.get("source") == "warehouse_A":
                # The warehouse's read-from stream and committed version order are independently archived.
                readings = [
                    r["result"]
                    for r in rows[: row["cursor"]]
                    if r["kind"] == "return"
                    and r.get("action") == "graph"
                    and r["node_id"] == "A"
                    and r["state"] == "ok"
                ]
                replayed.append(bool(readings) and h in readings)
            if row.get("source") == "live":
                prefix = rows[: row["cursor"]]
                original = (
                    [
                        e
                        for e in prefix
                        if e["kind"] == "return"
                        and e.get("action") in ("transfer", "inventory")
                    ]
                    if mode == "inventory"
                    else project(prefix)
                )
                replayed.append(h == original)
            if mode == "inventory":
                actual = inventory_invariants(h)
            elif mode == "graph":
                actual = dependencies(h)
            elif mode == "compression":
                actual = compress(h)[1]
            else:
                actual = register(
                    h, sample=row["sample"] if mode == "sample" else None, seed=seed
                )
            replayed.append(actual == row["result"])
    if replayed:
        facts["audit_replay"] = all(replayed)
    status = (
        ("PASS" if all(facts.values()) else "FAIL") if case != "LIVE" else "OBSERVED"
    )
    if any(r["kind"] == "run_error" for r in rows):
        status = "FAIL"
    if any(r["kind"] == "scenario" for r in rows) and status == "PASS":
        status = "AWAITING_INTERPRETATION"
    if replayed and not all(replayed):
        status = "FAIL"
    return {
        "case": case,
        "status": status,
        "checks": facts,
        "events": len(rows),
        "audits": sum(row["kind"] == "check" for row in rows),
    }
