"""Delay actual TCP replies and recover 2PC decisions using a new coordinator process."""

import hashlib
import json
import socket
import socketserver
import threading
import time
from contextlib import contextmanager

from src.audit import project, register
from src.evidence import dump
from src.lab import Unavailable

DELAY_MS = 100
DEADLINE_MS = 80
PHASES = {"prepare_delta": "intent", "commit": "commit_decision"}


@contextmanager
def delay_b_replies(lab, action, trace):
    endpoint = lab.evidence.data / "B" / "endpoint.json"
    original = json.loads(endpoint.read_text())

    class Relay(socketserver.StreamRequestHandler):
        def handle(self):
            request = self.rfile.readline(65537)
            if not request:
                return
            operation = json.loads(request)["action"]
            received_ns = time.monotonic_ns()
            with socket.create_connection(
                ("127.0.0.1", original["port"]), timeout=2
            ) as sock:
                sock.sendall(request)
                with sock.makefile("rb") as stream:
                    reply = stream.readline()
            backend_ns = time.monotonic_ns()
            if operation == action:
                time.sleep(DELAY_MS / 1_000)
            forwarding_ns = time.monotonic_ns()
            # Retain the real participant reply and timings. The endpoint token stays private.
            trace.append(
                {
                    "action": operation,
                    "received_ns": received_ns,
                    "backend_ns": backend_ns,
                    "forwarding_ns": forwarding_ns,
                    "reply": json.loads(reply),
                }
            )
            try:
                self.wfile.write(reply)
            except (BrokenPipeError, ConnectionResetError):
                pass  # The coordinator can close its socket before the reply is forwarded.

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Relay) as relay:
        server = threading.Thread(
            target=relay.serve_forever, kwargs={"poll_interval": 0.01}
        )
        server.start()
        try:
            dump(
                endpoint,
                {
                    **original,
                    "port": relay.server_address[1],
                    "timeout_s": DEADLINE_MS / 1_000,
                },
            )
            yield
        finally:
            try:
                dump(endpoint, original)
            finally:
                relay.shutdown()
                server.join()


def run_network(lab):
    data = lab.evidence.data
    evidence = lab.evidence
    for action in PHASES:
        transfer_id = f"net-{action}"
        tx = "x" + hashlib.sha256(transfer_id.encode()).hexdigest()[:32]
        args = {
            "source": "A",
            "target": "B",
            "quantity": 3,
            "mode": "2pc",
            "transfer_id": transfer_id,
        }
        evidence.event(
            "net_phase", rpc_action=action, transfer_id=transfer_id, participant_tx=tx
        )
        trace = []
        with delay_b_replies(lab, action, trace):
            lab.action(
                "coordinator", "inventory", {}
            )  # No delay on reads through the relay.
            try:
                lab.action("coordinator", "transfer", args)
            except Unavailable:
                pass  # Timeout is observed and recorded by the normal supervisor path.
        evidence.event(
            "tcp_relay", frames=trace, delay_ms=DELAY_MS, deadline_ms=DEADLINE_MS
        )
        for warehouse in ("A", "B"):
            lab.action(warehouse, "status", {"tx_id": tx})
        on_disk = json.loads((data / "coordinator" / "decisions.json").read_text())
        evidence.event("decision_on_disk", entry=on_disk[transfer_id])
        lab.action("coordinator", "kill", {})
        lab.action("coordinator", "restart", {})
        # Read the reloaded decision before the inventory request drives reconciliation.
        lab.action("coordinator", "decisions", {})
        lab.action("coordinator", "inventory", {})
        try:
            lab.action("coordinator", "transfer", args)
        except ValueError:
            pass  # Retrying an explicitly aborted transaction is a definite rejection.
        lab.action("coordinator", "decisions", {})
        for warehouse in ("A", "B"):
            lab.action(warehouse, "status", {"tx_id": tx})
            lab.action(warehouse, "inspect", {})


def grade_network(rows):
    markers = [i for i, r in enumerate(rows) if r["kind"] == "net_phase"]
    rules = {"two_phases": [rows[i]["rpc_action"] for i in markers] == list(PHASES)}
    ready = next(
        (r for r in rows if r["kind"] == "ready" and r["node_id"] == "coordinator"), {}
    )
    for start, end in zip(markers, [*markers[1:], len(rows)]):
        phase, *events = rows[start:end]
        action, transfer_id, tx = (
            phase[k] for k in ("rpc_action", "transfer_id", "participant_tx")
        )
        preparing = action == "prepare_delta"
        returns = [r for r in events if r["kind"] == "return"]
        decision_reads = [
            r["result"][transfer_id]
            for r in returns
            if r["action"] == "decisions" and r["state"] == "ok"
        ]
        transfers = [r for r in returns if r["action"] == "transfer"]
        inventories = [
            r["result"]["stock"]
            for r in returns
            if r["action"] == "inventory" and r["state"] == "ok"
        ]
        status = [
            r["result"]["status"]
            for r in returns
            if r["action"] == "status" and r["state"] == "ok"
        ]
        wals = [
            r["result"]["wal"]
            for r in returns
            if r["action"] == "inspect" and r["state"] == "ok"
        ]
        outcomes = [[r["kind"] for r in wal if r["tx"] == tx] for wal in wals]
        disk = [r["entry"] for r in events if r["kind"] == "decision_on_disk"]
        relays = [r for r in events if r["kind"] == "tcp_relay"]
        frames = [f for r in relays for f in r["frames"] if f["action"] == action]
        restarts = [
            r["result"]
            for r in returns
            if r["action"] == "restart" and r["state"] == "ok"
        ]
        exits = [
            r
            for r in events
            if r["kind"] == "exit"
            and r["node_id"] == "coordinator"
            and r["requested"] == "SIGKILL"
        ]
        pending = "prepared" if preparing else "committed"
        final = "aborted" if preparing else "committed"
        rules[f"{action}_wire_timeout"] = (
            len(relays) == len(frames) == 1
            and relays[0]["delay_ms"] == DELAY_MS
            and relays[0]["deadline_ms"] == DEADLINE_MS
            and any(
                f["action"] == "read" and "result" in f["reply"]
                for f in relays[0]["frames"]
            )
            and len(transfers) == 2
            and transfers[0]["state"] == "unknown"
            and "TimeoutError" in transfers[0]["error"]
            and frames[0]["forwarding_ns"] - frames[0]["backend_ns"]
            >= DELAY_MS * 1_000_000
            and frames[0]["received_ns"]
            <= frames[0]["backend_ns"]
            <= transfers[0]["time_ns"]
            < frames[0]["forwarding_ns"]
        )
        expected_reply = (
            frames[0]["reply"].get("result", {}) if len(frames) == 1 else {}
        )
        rules[f"{action}_participant_applied"] = (
            expected_reply.get("status") == "prepared"
            if preparing
            else expected_reply.get("commit_lsn", 0) > 0
        ) and status == [pending, pending, final, final]
        rules[f"{action}_decision_reloaded"] = (
            len(exits) == len(restarts) == len(disk) == 1
            and len(decision_reads) == 2
            and exits[0]["returncode"] == -9
            and exits[0]["pid"] != restarts[0]["pid"]
            and exits[0]["generation"] + 1 == restarts[0]["generation"]
            and restarts[0]["directory"] == ready.get("directory")
            and disk[0] == decision_reads[0]
            and disk[0]["stage"] == PHASES[action]
            and decision_reads[1]["stage"] == ("aborted" if preparing else "done")
        )
        initial = {"A": 12, "B": 5}
        wal_tail = ["CLR", "ABORT"] if preparing else ["COMMIT"]
        rules[f"{action}_once_after_recovery"] = (
            inventories == [initial, initial if preparing else {"A": 9, "B": 8}]
            and outcomes == [["BEGIN", "UPDATE", "PREPARE", *wal_tail]] * 2
            and len(transfers) == 2
            and (
                transfers[1]["state"] == "rejected"
                if preparing
                else transfers[1]["state"] == "ok"
                and transfers[1]["result"]["duplicate"]
            )
        )
    rules["audit_cannot_assume_lost_ack"] = (
        register(project(rows))["verdict"] == "unknown"
    )
    return rules
