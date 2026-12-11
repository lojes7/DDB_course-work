"""Predeclared observations for the native storage and distributed transfer experiments."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import Request, urlopen

from experiments.histories import measure
from experiments.scenario import PHASES, invoke_at_probe
from src.audit import dependencies, project, register
from src.evidence import ROOT
from src.invariants import inventory_invariants
from src.lab import Unavailable
from src.native import rpc
from src.reference import SKU

CHECKS = {
    "T01": ["own", "hidden", "committed", "tombstone", "reborn", "aborted"],
    "T02": ["rc", "snapshot", "writer_returned", "conflict"],
    "T03": ["manual_before", "manual_after"],
    "T04": ["same_outputs", "same_deleted"],
    "E01a": ["values", "stable", "undone"],
    "E01b": ["values", "stable", "durable_commit"],
    "E01c": ["values", "stable", "fallback"],
    "E01d": ["values", "stable", "redo_reentered"],
    "E02": ["values", "stable", "unique_clr", "resumed"],
    "E03": ["broken", "cycle", "lock_rejected", "fixed"],
    "E04": [
        "prepared",
        "preserved",
        "aborted",
        "decision",
        "atomic",
        "retry",
        "rejection",
    ],
    "E05": ["success", "compensation", "once", "retry_rejected"],
    "E06": ["shared_flush", "ack_order", "durability", "equal_work"],
    "E10": ["register", "cycle", "violation", "repaired", "transfer"],
    "M01": ["sizes", "storage_samples", "durable", "recovery_phases"],
    "M02": ["dimensions", "source_links", "selection"],
    "D01": [
        "page",
        "transfer",
        "clock",
        "fault",
        "restored",
        "audit",
        "counterexample",
    ],
    "D02": [
        "clean_start",
        "crash_replay",
        "counterexample_replay",
        "report",
        "evidence_index",
    ],
}


def check(lab, name, actual, expected):
    lab.evidence.event("comparison", name=name, actual=actual, expected=expected)


def call(lab, act, node="A", **args):
    return lab.action(node, act, args)


def rejected(f):
    try:
        f()
    except ValueError:
        return True
    return False


def restart(lab, node="A"):
    call(lab, "kill", node)
    call(lab, "restart", node)


def value(lab, sku=SKU, **args):
    return call(lab, "read", sku=sku, **args)["value"]


def transfer(lab, id="t", **args):
    return call(
        lab,
        "transfer",
        "coordinator",
        **({"transfer_id": id, "source": "A", "target": "B", "quantity": 3} | args),
    )


def stock(lab):
    return call(lab, "inventory", "coordinator")["stock"]


def local_cases(lab, case):
    if case == "T01":
        call(lab, "begin", tx_id="x")
        call(lab, "put", tx_id="x", value=27)
        check(lab, "own", value(lab, tx_id="x"), 27)
        check(lab, "hidden", value(lab), 12)
        call(lab, "commit", tx_id="x")
        check(lab, "committed", value(lab), 27)
        call(lab, "delete")
        check(lab, "tombstone", value(lab), None)
        call(lab, "write", value=4)
        check(lab, "reborn", value(lab), 4)
        call(lab, "begin", tx_id="abortme")
        call(lab, "delete", tx_id="abortme")
        call(lab, "abort", tx_id="abortme")
        check(lab, "aborted", value(lab), 4)
    elif case == "T02":
        for tx, iso in (("rc", "RC"), ("si", "SI")):
            call(lab, "begin", tx_id=tx, isolation=iso)
        before = [value(lab, tx_id=t) for t in ("rc", "si")]
        result = call(lab, "write", value=18)
        check(lab, "writer_returned", result["value"], 18)
        check(lab, "rc", [before[0], value(lab, tx_id="rc")], [12, 18])
        check(lab, "snapshot", [before[1], value(lab, tx_id="si")], [12, 12])
        call(lab, "put", tx_id="si", value=22)
        check(lab, "conflict", rejected(lambda: call(lab, "commit", tx_id="si")), True)
        call(lab, "abort", tx_id="si")
    elif case == "T03":
        # The fixture starts at LSN 3. Each committed single-key update adds BEGIN, UPDATE, COMMIT.
        call(lab, "write", value=16)
        call(lab, "delete")
        call(lab, "begin", tx_id="loser")
        call(lab, "put", tx_id="loser", value=99)
        call(lab, "abort", tx_id="loser")
        marks = [2, 3, 5, 6, 8, 9, 11, 13]
        expected = [None, 12, 12, 16, 16, None, None, None]
        lab.evidence.event("manual_lsn", marks=marks, expected=expected)
        check(lab, "manual_before", [value(lab, as_of_lsn=i) for i in marks], expected)
        restart(lab)
        check(lab, "manual_after", [value(lab, as_of_lsn=i) for i in marks], expected)
    else:
        from src.reference import ReferenceBackend

        folder = lab.evidence.data / "baseline"
        ref = [ReferenceBackend(folder, n) for n in ("A", "B", "coordinator")]
        try:
            args = {
                "source": "A",
                "target": "B",
                "sku": SKU,
                "quantity": 3,
                "transfer_id": "ref",
            }
            ref[2].execute("transfer", args)
            ref[2].execute("transfer", args)
            ref_reject = rejected(
                lambda: ref[2].execute(
                    "transfer", {**args, "quantity": 100, "transfer_id": "reject"}
                )
            )
            transfer(lab, "ref")
            transfer(lab, "ref")
            native_reject = rejected(lambda: transfer(lab, "reject", quantity=100))
            check(
                lab,
                "same_outputs",
                [stock(lab), native_reject],
                [ref[2].execute("inventory", {})["stock"], ref_reject],
            )
            # Exercise explicit rollback on both engines using the same tentative balance.
            db = ref[0].db
            db.execute("BEGIN")
            db.execute("UPDATE stock SET qty = 1 WHERE sku = ?", (SKU,))
            db.rollback()
            call(lab, "begin", tx_id="rollback")
            call(lab, "put", tx_id="rollback", value=1)
            call(lab, "abort", tx_id="rollback")
            check(
                lab,
                "explicit_rollback",
                stock(lab),
                ref[2].execute("inventory", {})["stock"],
            )
            ref[0].execute("delete", {})
            call(lab, "delete")
            check(
                lab,
                "same_deleted",
                stock(lab),
                ref[2].execute("inventory", {})["stock"],
            )
        finally:
            for conn in ref:
                conn.close()


def crash(lab, case):
    if case == "E01b":
        call(lab, "write", sku="confirmed", value=23)
    baseline = call(lab, "checkpoint")["checkpoint"]
    call(lab, "begin", tx_id="fault")
    call(lab, "put", tx_id="fault", value=41)
    call(lab, "put", tx_id="fault", sku="AUX", value=7)
    if case in ("E01a", "E02"):
        call(lab, "steal")
    if case in ("E01a", "E01b"):
        invoke_at_probe(lab, "A", "commit", {"tx_id": "fault"}, PHASES[case])
    else:
        if case != "E02":
            call(lab, "commit", tx_id="fault")
        if case == "E01c":
            invoke_at_probe(lab, "A", "checkpoint", {}, "checkpoint")
        else:
            call(lab, "kill")
            invoke_at_probe(lab, "A", "restart", {}, PHASES[case])
    call(lab, "restart")
    info = call(lab, "inspect")
    expected = [12, None] if case in ("E01a", "E02") else [41, 7]
    check(lab, "values", [value(lab), value(lab, "AUX")], expected)
    logs = [r for r in info["wal"] if r["tx"] == "fault"]
    clrs = [r for r in logs if r["kind"] == "CLR"]
    if case == "E01a":
        check(lab, "undone", len(clrs), 2)
    if case == "E01b":
        check(
            lab,
            "known_ack_and_lost_reply",
            [
                value(lab, "confirmed"),
                any(
                    r["kind"] == "return"
                    and r.get("action") == "commit"
                    and r.get("tx_id") == "fault"
                    and r.get("state") == "unknown"
                    for r in lab.evidence.events()
                ),
            ],
            [23, True],
        )
        check(
            lab,
            "durable_commit",
            call(lab, "status", tx_id="fault")["status"],
            "committed",
        )
    if case == "E01c":
        check(lab, "fallback", info["recovery"]["checkpoint"], baseline)
    if case == "E01d":
        check(lab, "redo_reentered", info["recovery"]["redo_count"] > 1, True)
        # Replay the same atomic write in a fresh store with no interruption during recovery.
        from src.store.engine import Store

        folder = lab.evidence.data / "uninterrupted"
        folder.mkdir()
        control = Store(folder, "A")
        try:
            control.execute("checkpoint", {})
            control.execute("begin", {"tx_id": "control"})
            for key, qty in ((SKU, 41), ("AUX", 7)):
                control.execute("put", {"tx_id": "control", "sku": key, "value": qty})
            control.execute("commit", {"tx_id": "control"})
        finally:
            control.close()
        control = Store(folder, "A")
        try:
            check(
                lab,
                "uninterrupted_control",
                [value(lab), value(lab, "AUX")],
                [control.execute("read", {"sku": k})["value"] for k in (SKU, "AUX")],
            )
        finally:
            control.close()
    if case == "E02":
        check(
            lab,
            "unique_clr",
            sorted(r["undo"] for r in clrs),
            [r["lsn"] for r in logs if r["kind"] == "UPDATE"],
        )
        check(
            lab,
            "resumed",
            len(clrs) == 2 and clrs[0]["undoNextLSN"] == clrs[1]["undo"],
            True,
        )
    restart(lab)
    check(lab, "stable", [value(lab), value(lab, "AUX")], expected)


def skew(lab, tag="demo"):
    # Two substitute SKUs must retain at least one available unit in total.
    from uuid import uuid4

    tag = tag + uuid4().hex[:6]
    keys = [tag + "-x", tag + "-y"]

    def setup():
        for k in keys:
            call(lab, "write", sku=k, value=1)

    def see(tx):
        return [call(lab, "get", sku=k, tx_id=tx)["value"] for k in keys]

    def version_history():
        # Limit each witness to this run's two item keys even when the user repeats the demonstration.
        data = call(lab, "graph")
        return {
            "versions": {k: data["versions"][k] for k in keys},
            "reads": [r for r in data["reads"] if r["key"] in keys],
        }

    setup()
    for i in range(2):
        tx = tag + str(i)
        call(lab, "begin", tx_id=tx)
        if sum(see(tx)) > 1:
            call(lab, "put", tx_id=tx, sku=keys[i], value=0)
    for i in range(2):
        call(lab, "commit", tx_id=tag + str(i))
    broken = [value(lab, k) for k in keys]
    graph = version_history()
    witness = dependencies(graph)
    keys = [tag + "-guard-x", tag + "-guard-y"]
    setup()
    t, u = tag + "g", tag + "h"
    call(lab, "begin", tx_id=t)
    call(lab, "begin", tx_id=u)
    call(lab, "lock", tx_id=t, guard=tag)
    conflict = rejected(lambda: call(lab, "lock", tx_id=u, guard=tag))
    call(lab, "abort", tx_id=u)
    if sum(see(t)) > 1:
        call(lab, "put", tx_id=t, sku=keys[0], value=0)
    call(lab, "commit", tx_id=t)
    call(lab, "begin", tx_id=u + "2")
    call(lab, "lock", tx_id=u + "2", guard=tag)
    if sum(see(u + "2")) > 1:
        call(lab, "put", tx_id=u + "2", sku=keys[1], value=0)
    call(lab, "commit", tx_id=u + "2")
    repaired_graph = version_history()
    return {
        "broken": broken,
        "fixed": [value(lab, k) for k in keys],
        "graph": graph,
        "witness": witness,
        "repaired_graph": repaired_graph,
        "repaired_witness": dependencies(repaired_graph),
        "conflict": conflict,
    }


def distributed(lab, case):
    if case == "E04":
        req = {
            "transfer_id": "pending",
            "mode": "2pc",
            "source": "A",
            "target": "B",
            "quantity": 3,
        }
        invoke_at_probe(lab, "coordinator", "transfer", req, "participant_prepared")
        state = call(lab, "inspect")["wal"]
        tx = next(r["tx"] for r in state if r["kind"] == "PREPARE")
        check(lab, "prepared", call(lab, "status", tx_id=tx)["status"], "prepared")
        restart(lab)
        check(lab, "preserved", call(lab, "status", tx_id=tx)["status"], "prepared")
        try:
            stock(lab)
        except Unavailable:
            pending_read = "unavailable"
        else:
            pending_read = "returned"
        check(lab, "pending_inventory", pending_read, "unavailable")
        call(lab, "restart", "coordinator")
        check(lab, "aborted", stock(lab), {"A": 12, "B": 5})
        req["transfer_id"] = "decided"
        invoke_at_probe(lab, "coordinator", "transfer", req, "coordinator_decided")
        check(
            lab,
            "decision",
            json.loads((lab.evidence.data / "coordinator/decisions.json").read_text())[
                "decided"
            ]["stage"],
            "commit_decision",
        )
        call(lab, "restart", "coordinator")
        check(lab, "atomic", stock(lab), {"A": 9, "B": 8})
        check(lab, "retry", transfer(lab, "decided")["duplicate"], True)
        check(
            lab, "rejection", rejected(lambda: transfer(lab, "bad", quantity=100)), True
        )
    else:
        check(
            lab, "success", transfer(lab, "ok", mode="saga")["after"], {"A": 9, "B": 8}
        )
        req = {
            "transfer_id": "saga-fail",
            "source": "B",
            "target": "A",
            "quantity": 2,
            "mode": "saga",
            "reject_credit": True,
        }
        invoke_at_probe(lab, "coordinator", "transfer", req, "saga_debited")
        # A local observer can see the in-transit inventory before the recovery coordinator settles it.
        raw = [call(lab, "read", n)["value"] for n in ("A", "B")]
        stage = json.loads(
            (lab.evidence.data / "coordinator/decisions.json").read_text()
        )["saga-fail"]["stage"]
        check(
            lab,
            "in_transit",
            [stage, raw, sum(raw) + req["quantity"]],
            ["debited", [9, 6], 17],
        )
        call(lab, "restart", "coordinator")
        invoke_at_probe(lab, "coordinator", "inventory", {}, "saga_compensation")
        call(lab, "restart", "coordinator")
        check(lab, "compensation", stock(lab), {"A": 9, "B": 8})
        journal = call(lab, "decisions", "coordinator")["saga-fail"]
        wal = call(lab, "inspect", "B")["wal"]
        check(
            lab,
            "once",
            sum(
                r["kind"] == "COMMIT" and r["tx"] == "x" + journal["token"] + "r"
                for r in wal
            ),
            1,
        )
        check(
            lab,
            "retry_rejected",
            rejected(lambda: call(lab, "transfer", "coordinator", **req)),
            True,
        )


def flush_load(lab, window, count=16):
    call(lab, "group", ms=window)
    for i in range(count):
        t = f"load{window}_{i}"
        call(lab, "begin", tx_id=t)
        call(lab, "put", tx_id=t, sku=f"item{i}", value=i + (1000 if window else 0))
    # Each client has its own RPC, so the batch is formed by the production commit queue.
    barrier = threading.Barrier(4)

    def submit(i):
        tx = f"load{window}_{i}"
        barrier.wait(timeout=5)
        start = time.monotonic_ns()
        result = rpc(lab.evidence.data, "A", "commit", {"tx_id": tx})
        return {"tx": tx, "latency_ns": time.monotonic_ns() - start, **result}

    start = time.monotonic_ns()
    with ThreadPoolExecutor(max_workers=4) as pool:
        samples = list(pool.map(submit, range(count)))
    elapsed = time.monotonic_ns() - start
    flushes = [
        b
        for b in call(lab, "inspect")["flushes"]
        if any(t.startswith(f"load{window}_") for t in b["commits"])
    ]
    lab.evidence.event(
        "commit_load",
        window_ms=window,
        concurrency=4,
        dataset=count,
        samples=samples,
        elapsed_ns=elapsed,
        flushes=flushes,
    )
    return samples, flushes


def course(lab, case):
    if case in ("T01", "T02", "T03", "T04"):
        local_cases(lab, case)
    elif case in PHASES:
        crash(lab, case)
    elif case in ("E04", "E05"):
        distributed(lab, case)
    elif case in ("E03", "E10"):
        if case == "E10":
            call(lab, "write", sku="register", value=4)
            value(lab, "register")
            check(
                lab,
                "register",
                register(project(lab.evidence.events()))["verdict"],
                "valid",
            )
            check(lab, "transfer", transfer(lab)["after"], {"A": 9, "B": 8})
            failed = rejected(
                lambda: transfer(
                    lab, "compensate", mode="saga", quantity=2, reject_credit=True
                )
            )
            entry = call(lab, "decisions", "coordinator")["compensate"]
            check(
                lab,
                "compensated_transfer",
                [failed, entry["stage"], stock(lab)],
                [True, "compensated", {"A": 9, "B": 8}],
            )
            stock(lab)
            business = inventory_invariants(lab.evidence.events())
            lab.evidence.event("inventory_validation", result=business)
            check(lab, "business", business["verdict"], "satisfied")
        observed = skew(lab)
        lab.evidence.event("write_skew", **observed)
        check(lab, "cycle", observed["witness"]["verdict"], "cycle")
        check(lab, "repaired_graph", observed["repaired_witness"]["verdict"], "acyclic")
        if case == "E03":
            check(lab, "broken", observed["broken"], [0, 0])
            check(lab, "fixed", observed["fixed"], [0, 1])
            check(lab, "lock_rejected", observed["conflict"], True)
        else:
            check(lab, "violation", sum(observed["broken"]) >= 1, False)
            check(lab, "repaired", sum(observed["fixed"]) >= 1, True)
    elif case in ("E06", "M01"):
        single, a = flush_load(lab, 0)
        restart(lab)
        check(
            lab,
            "single_durability",
            [value(lab, f"item{i}") for i in range(16)],
            list(range(16)),
        )
        grouped, b = flush_load(lab, 12)
        restart(lab)
        persisted = [value(lab, f"item{i}") for i in range(16)]
        if case == "E06":
            check(lab, "shared_flush", max(len(x["commits"]) for x in b) >= 2, True)
            check(
                lab,
                "ack_order",
                all(
                    any(
                        x["through"] >= s["commit_lsn"]
                        and x["at_ns"] <= s["ack_ns"]
                        and s["tx"] in x["commits"]
                        for x in b
                    )
                    for s in grouped
                ),
                True,
            )
            check(lab, "durability", persisted, list(range(1000, 1016)))
            check(lab, "equal_work", [len(single), len(grouped), len(a)], [16, 16, 16])
        else:
            measure(lab.evidence)
            check(
                lab,
                "sizes",
                sorted(
                    {
                        r["length"]
                        for r in lab.evidence.events()
                        if r["kind"] == "timing"
                    }
                ),
                [4, 8, 12],
            )
            check(lab, "storage_samples", [len(single), len(grouped)], [16, 16])
            check(lab, "durable", persisted, list(range(1000, 1016)))
            recovery = call(lab, "inspect")["recovery"]
            # Retain the actual graph size and traversal time alongside the register measurements.
            fixture = json.loads((ROOT / "experiments/specs/E09.json").read_text())
            for label in ("control", "cycle"):
                graph = fixture[label]
                start = time.monotonic_ns()
                outcome = dependencies(graph)
                elapsed = time.monotonic_ns() - start
                vertices = {
                    v["tx"] for chain in graph["versions"].values() for v in chain
                }
                vertices.update(r["tx"] for r in graph["reads"])
                lab.evidence.event(
                    "graph_timing",
                    fixture=label,
                    vertices=len(vertices - {"@initial"}),
                    edges=len(outcome["edges"]),
                    elapsed_ns=elapsed,
                    verdict=outcome["verdict"],
                )
            check(
                lab,
                "recovery_phases",
                all(recovery[k] > 0 for k in ("analysis_ns", "redo_ns", "undo_ns")),
                True,
            )
    elif case == "D01":
        web_walk(lab)
    elif case == "D02":
        clean_replay(lab)
    else:
        raise ValueError("未知内置用例")


def web_walk(lab):
    from src.webserver import make_server

    server = make_server(lab, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    prefix = url + f"/api/runs/{lab.evidence.id}"

    def request(path, body=None):
        req = Request(
            prefix + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"},
        )
        with urlopen(req, timeout=10) as result:
            return json.load(result)

    try:
        if getattr(lab, "browser_check", False):
            # Point the real browser at this run so screenshots and server evidence share the same ID.
            env = os.environ | {"BROWSER_EVIDENCE_CASE": "D01"}
            browser = subprocess.run(
                ["node", "tests/browser.cjs", url],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=75,
                check=False,
            )
            lab.evidence.event(
                "browser",
                code=browser.returncode,
                stdout=browser.stdout,
                stderr=browser.stderr,
            )
            check(lab, "browser_controls", browser.returncode, 0)
            if browser.returncode:
                raise RuntimeError(browser.stderr)
            # The interactive walk ends at 9/8. Return the fixture to 12/5 for the HTTP walk.
            transfer(lab, "browser-reset", source="B", target="A", quantity=3)
        with urlopen(url, timeout=3) as result:
            check(lab, "page", b"app.js" in result.read(), True)
        receipt = request(
            "/transfers",
            {
                "source": "A",
                "target": "B",
                "quantity": 4,
                "transfer_id": "web",
                "mode": "2pc",
            },
        )
        check(lab, "transfer", receipt["after"], {"A": 8, "B": 9})
        check(lab, "clock", request("/stock?node=A&as_of_lsn=3")["value"], 12)
        fault = request("/native-demo", {"scenario": "checkpoint"})
        check(lab, "fault", fault["phase"], "checkpoint")
        check(lab, "restored", request("/inventory")["stock"], {"A": 8, "B": 9})
        check(
            lab,
            "audit",
            request("/checks", {"mode": "inventory"})["verdict"],
            "satisfied",
        )
        fixture = json.loads((ROOT / "experiments/specs/E08.json").read_text())
        check(
            lab,
            "counterexample",
            request("/checks", {"mode": "exact", "history": fixture})["verdict"],
            "invalid",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def clean_replay(lab):
    with tempfile.TemporaryDirectory(dir=lab.evidence.data) as temp:
        copy = Path(temp)
        for name in ("src", "experiments"):
            shutil.copytree(
                ROOT / name, copy / name, ignore=shutil.ignore_patterns("__pycache__")
            )
        shutil.copy2(ROOT / "run.py", copy / "run.py")
        for case, gate in (
            ("T00", "clean_start"),
            ("E01b", "crash_replay"),
            ("E08", "counterexample_replay"),
        ):
            proc = subprocess.run(
                [sys.executable, "-B", "run.py", "--case", case],
                cwd=copy,
                capture_output=True,
                check=False,
                text=True,
                timeout=30,
            )
            folder = next((copy / "evidence" / case).glob("*"))
            replay = subprocess.run(
                [sys.executable, "-B", "run.py", "--replay", str(folder)],
                cwd=copy,
                capture_output=True,
                check=False,
                text=True,
                timeout=8,
            )
            lab.evidence.event(
                "clean_replay",
                case_id=case,
                output=proc.stdout,
                errors=proc.stderr,
                replay=replay.stdout,
            )
            check(lab, gate, [proc.returncode, replay.returncode], [0, 0])
    # The submitted PDF and its checked-in archive map use the same names as the build.
    pdf = ROOT / "report/main.pdf"
    index = ROOT / "report/generated/evidence.json"
    check(lab, "report", pdf.is_file() and pdf.read_bytes().startswith(b"%PDF-"), True)
    check(
        lab,
        "evidence_index",
        index.is_file() and set(CHECKS) <= {
            entry["case"] for entry in json.loads(index.read_text())["archives"]
        },
        True,
    )


def live_fault(lab, phase):
    """Interrupt the live warehouse at a deterministic marker and retain the same run ID."""
    from uuid import uuid4

    if phase not in PHASES.values():
        raise ValueError("未知实验场景")
    tx = "ui" + uuid4().hex[:10]
    call(lab, "checkpoint")
    call(lab, "begin", tx_id=tx)
    call(lab, "put", sku=tx, tx_id=tx, value=2)
    call(lab, "put", sku=tx + "b", tx_id=tx, value=3)
    if phase in ("before_commit", "undo_clr"):
        call(lab, "steal")
    if phase in ("before_commit", "after_commit"):
        probe = invoke_at_probe(lab, "A", "commit", {"tx_id": tx}, phase)
    else:
        if phase != "undo_clr":
            call(lab, "commit", tx_id=tx)
        if phase == "checkpoint":
            probe = invoke_at_probe(lab, "A", "checkpoint", {}, phase)
        else:
            call(lab, "kill")
            probe = invoke_at_probe(lab, "A", "restart", {}, phase)
    restored = call(lab, "restart")
    info = call(lab, "inspect")
    return {
        "phase": phase,
        "probe": probe,
        "restored": {"pid": restored["pid"], "generation": restored["generation"]},
        "tx_id": tx,
        "final": [value(lab, tx), value(lab, tx + "b")],
        "recovery": info["recovery"],
        "wal": [r for r in info["wal"] if r["tx"] == tx],
    }
