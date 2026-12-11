"""Versioned inventory, first-committer-wins isolation and restartable WAL recovery."""

import json
import os
import threading
import time
import uuid
from collections import defaultdict

from src.probes import hit
from src.reference import INITIAL, SKU, identifier, quantity

from .wal import Journal, durable_json


class Store:
    def __init__(self, folder, node):
        self.folder, self.node = folder, node
        self.cv = threading.Condition(threading.RLock())
        self.wal = Journal(folder)
        self.states = {}
        self.pages = {}
        self.guards = {}
        self.pending = {}
        # Read-from observations belong to the audit stream, independent of committed version pages.
        self.audit_path = folder / "reads.jsonl"
        self.reads = []
        with self.audit_path.open("a+b") as audit:
            audit.seek(0)
            while line := audit.readline():
                if not line.endswith(b"\n"):
                    audit.truncate(audit.tell() - len(line))
                    break
                self.reads.append(json.loads(line))
        self.epoch = 0
        self.group_ms = 0
        self.recover()
        if not self.wal.records:
            self.execute("write", {"sku": SKU, "value": INITIAL[node], "tx_id": "seed"})

    def trace(self, phase, **fields):
        with (self.folder / "recovery.jsonl").open("a") as out:
            out.write(
                json.dumps({"phase": phase, "ns": time.monotonic_ns(), **fields}) + "\n"
            )

    def apply(self, r):
        if r["kind"] == "UPDATE":
            self.pages[r["lsn"]] = r
        elif r["kind"] == "CLR":
            self.pages.pop(r["undo"], None)

    def recover(self):
        start = time.monotonic_ns()
        checkpoint = 0
        # Analyze transaction status including durable PREPARE, which must survive local recovery.
        for r in self.wal.records:
            tx = r["tx"]
            kind = r["kind"]
            if kind == "BEGIN":
                self.states[tx] = {
                    "status": "active",
                    "snapshot": r["snapshot"],
                    "iso": r["iso"],
                }
            elif kind in ("PREPARE", "COMMIT", "ABORT"):
                self.states[tx]["status"] = {
                    "PREPARE": "prepared",
                    "COMMIT": "committed",
                    "ABORT": "aborted",
                }[kind]
                if kind == "COMMIT":
                    self.states[tx]["commit"] = self.epoch = r["lsn"]
            elif kind == "END_CKPT":
                checkpoint = r["begin"]
        analysis = time.monotonic_ns()
        self.trace(
            "analysis",
            checkpoint=checkpoint,
            transactions={t: s["status"] for t, s in self.states.items()},
        )
        sources = [self.folder / "stolen.json"]
        if checkpoint:
            sources.append(self.folder / f"checkpoint-{checkpoint}.json")
        snapshots = [json.loads(p.read_text()) for p in sources if p.exists()]
        page = max(
            snapshots,
            key=lambda x: x["page_lsn"],
            default={"page_lsn": 0, "versions": []},
        )
        self.pages = {r["lsn"]: r for r in page["versions"]}
        redo_records = self.wal.records[page["page_lsn"] :]
        for i, r in enumerate(redo_records):
            self.apply(r)
            self.trace("redo", lsn=r["lsn"], kind=r["kind"])
            if r["kind"] in ("UPDATE", "CLR") and i + 1 < len(redo_records):
                hit(
                    self.folder,
                    "redo",
                    lsn=r["lsn"],
                    remaining=len(redo_records) - i - 1,
                )
        redo = time.monotonic_ns()
        for tx, s in self.states.items():
            if s["status"] == "active":
                self.undo(tx)
        end = time.monotonic_ns()
        self.recovery = {
            "checkpoint": checkpoint,
            "page_lsn": page["page_lsn"],
            "redo_count": len(redo_records),
            "analysis_ns": analysis - start,
            "redo_ns": redo - analysis,
            "undo_ns": end - redo,
            "total_ns": end - start,
        }
        self.trace("ready", **self.recovery)

    def undo(self, tx):
        pos = self.wal.last[tx]
        while pos:
            r = self.wal.records[pos - 1]
            pos = r.get("undoNextLSN", r["prev"])
            if r["kind"] == "UPDATE":
                lsn = self.wal.add("CLR", tx, undo=r["lsn"], undoNextLSN=pos)
                self.wal.flush()
                self.apply(self.wal.records[-1])
                self.trace("undo", tx=tx, lsn=lsn, original=r["lsn"], next=pos)
                hit(self.folder, "undo_clr", lsn=lsn, undoNextLSN=pos)
        self.wal.add("ABORT", tx)
        self.wal.flush()
        self.states[tx]["status"] = "aborted"
        self.release(tx)

    def release(self, tx):
        self.guards = {key: owner for key, owner in self.guards.items() if owner != tx}

    def begin(self, tx, iso):
        if tx in self.states or iso not in ("SI", "RC"):
            raise ValueError("事务编号重复或隔离级别无效")
        self.wal.add("BEGIN", tx, iso=iso, snapshot=self.epoch)
        self.states[tx] = {"status": "active", "snapshot": self.epoch, "iso": iso}

    def active(self, tx):
        s = self.states.get(tx, {})
        if s.get("status") != "active" or tx in self.pending:
            raise ValueError("事务未处于可操作状态")
        return s

    def visible(self, key, cut, tx=None):
        best = (-1, 0)
        answer = None
        for lsn, r in self.pages.items():
            if r["key"] != key:
                continue
            s = self.states[r["tx"]]
            if tx and r["tx"] == tx:
                rank = (float("inf"), lsn)
            elif s["status"] == "committed" and s["commit"] <= cut:
                rank = (s["commit"], lsn)
            else:
                continue
            if rank > best:
                best, answer = rank, r
        return {
            "sku": key,
            "value": answer["value"] if answer else None,
            "version": answer["lsn"] if answer else 0,
            "writer": answer["tx"] if answer else "@initial",
            "observed_lsn": cut,
            "epoch": self.epoch,
        }

    def change(self, tx, key, value):
        self.active(tx)
        if value is not None:
            quantity(value)
        self.wal.add("UPDATE", tx, key=key, value=value)
        self.apply(self.wal.records[-1])

    def validate(self, tx):
        s = self.active(tx)
        keys = {r["key"] for r in self.pages.values() if r["tx"] == tx}
        for r in self.pages.values():
            other = self.states[r["tx"]]
            if (
                r["key"] in keys
                and r["tx"] != tx
                and (
                    other["status"] == "prepared"
                    or r["tx"] in self.pending
                    or (s["iso"] == "SI" and other.get("commit", 0) > s["snapshot"])
                )
            ):
                raise ValueError("写冲突，请回滚并重新开始事务")

    def commit(self, tx):
        s = self.states.get(tx)
        if not s or s["status"] == "aborted":
            raise ValueError("无法提交不存在或已撤销的事务")
        if s["status"] == "committed":
            return s["commit"]
        if s["status"] != "prepared":
            self.validate(tx)
        hit(self.folder, "before_commit", tx=tx, last=self.wal.last[tx])
        self.pending[tx] = True
        if self.group_ms:
            # Waiting releases the condition lock so independently submitted transactions can join.
            self.cv.wait_for(
                lambda: tx not in self.pending, timeout=self.group_ms / 1000
            )
        if tx in self.pending:
            batch = list(self.pending)
            lsns = {t: self.wal.add("COMMIT", t) for t in batch}
            self.wal.flush(batch)
            for t, lsn in lsns.items():
                self.states[t].update(status="committed", commit=lsn)
                self.epoch = lsn
                self.release(t)
            self.pending.clear()
            self.cv.notify_all()
        hit(self.folder, "after_commit", tx=tx, durable=self.wal.durable)
        return s["commit"]

    def graph(self):
        versions = defaultdict(list)
        committed = sorted(
            (
                r
                for r in self.pages.values()
                if self.states[r["tx"]]["status"] == "committed"
            ),
            key=lambda r: (self.states[r["tx"]]["commit"], r["lsn"]),
        )
        for r in committed:
            chain = versions[r["key"]]
            if not chain:
                chain.append({"id": "0", "tx": "@initial"})
            chain.append({"id": str(r["lsn"]), "tx": r["tx"]})
        reads = [r for r in self.reads if self.states[r["tx"]]["status"] == "committed"]
        for r in reads:
            versions.setdefault(r["key"], [{"id": "0", "tx": "@initial"}])
        return {"versions": dict(versions), "reads": reads}

    def execute(self, action, a):
        with self.cv:
            tx = a.get("tx_id")
            key = identifier(a.get("sku", SKU), "SKU")
            if action == "begin":
                identifier(tx, "事务")
                self.begin(tx, a.get("isolation", "SI"))
                return {"tx_id": tx, "snapshot": self.epoch}
            if action in ("read", "get"):
                cut = int(a.get("as_of_lsn", self.epoch))
                if cut < 0 or cut > len(self.wal.records):
                    raise ValueError("LSN 超出本仓历史")
                if tx:
                    s = self.active(tx)
                    cut = s["snapshot"] if s["iso"] == "SI" else self.epoch
                result = self.visible(key, cut, tx)
                if tx:
                    observation = {
                        "key": key,
                        "version": str(result["version"]),
                        "tx": tx,
                    }
                    with self.audit_path.open("a") as audit:
                        audit.write(json.dumps(observation) + "\n")
                        audit.flush()
                        os.fsync(audit.fileno())
                    self.reads.append(observation)
                return result
            if action == "lock":
                self.active(tx)
                guard = identifier(a["guard"], "约束")
                if self.guards.get(guard, tx) != tx:
                    raise ValueError("约束锁已被其他事务持有")
                if self.states[tx]["snapshot"] != self.epoch:
                    raise ValueError("快照已过期，重开事务后检查约束")
                self.guards[guard] = tx
                return {"locked": guard}
            if action in ("put", "write", "delete"):
                auto = action == "write" or (action == "delete" and not tx)
                tx = tx or uuid.uuid4().hex
                value = None if action == "delete" else quantity(a["value"])
                if auto:
                    self.begin(tx, "SI")
                self.change(tx, key, value)
                if auto:
                    try:
                        committed = self.commit(tx)
                    except ValueError:
                        # Implicit transactions have no caller that could later abort them.
                        self.undo(tx)
                        raise
                    return self.visible(key, committed)
                return self.visible(key, self.epoch, tx)
            if action in ("prepare_delta", "delta"):
                identifier(tx, "事务")
                if tx not in self.states:
                    before = self.visible(key, self.epoch)["value"] or 0
                    after = quantity(before + a["delta"])
                    self.begin(tx, "SI")
                    self.change(tx, key, after)
                s = self.states[tx]
                if s["status"] == "active":
                    self.validate(tx)
                    if action == "prepare_delta":
                        self.wal.add("PREPARE", tx)
                        self.wal.flush()
                        s["status"] = "prepared"
                    else:
                        self.commit(tx)
                if s["status"] == "aborted":
                    raise ValueError("事务已撤销")
                r = next(
                    r
                    for r in self.wal.records
                    if r["tx"] == tx and r["kind"] == "UPDATE"
                )
                return {
                    "before": r["value"] - a["delta"],
                    "after": r["value"],
                    "status": s["status"],
                }
            if action == "commit":
                duplicate = self.states.get(tx, {}).get("status") == "committed"
                lsn = self.commit(tx)
                effects = {
                    r["key"]: r["value"] for r in self.pages.values() if r["tx"] == tx
                }
                return {
                    "duplicate": duplicate,
                    "commit_lsn": lsn,
                    "effects": effects,
                    "durable": self.wal.durable,
                    "ack_ns": time.monotonic_ns(),
                }
            if action == "abort":
                if tx in self.pending:
                    raise ValueError("提交进行中")
                if tx in self.states and self.states[tx]["status"] not in (
                    "aborted",
                    "committed",
                ):
                    self.undo(tx)
                return {"status": self.states.get(tx, {}).get("status", "absent")}
            if action == "status":
                return dict(self.states.get(tx, {"status": "absent"}))
            if action in ("checkpoint", "steal"):
                begin = self.wal.add("BEGIN_CKPT") if action == "checkpoint" else 0
                self.wal.flush()
                name = f"checkpoint-{begin}.json" if begin else "stolen.json"
                durable_json(
                    self.folder / name,
                    {
                        "page_lsn": self.wal.durable,
                        "versions": list(self.pages.values()),
                    },
                )
                if begin:
                    hit(self.folder, "checkpoint", begin=begin)
                    self.wal.add("END_CKPT", begin=begin)
                    self.wal.flush()
                return {"checkpoint": begin, "durable": self.wal.durable}
            if action == "group":
                self.group_ms = quantity(a["ms"])
                return {"ms": self.group_ms}
            if action == "inspect":
                return {
                    "wal": self.wal.records,
                    "flushes": self.wal.batches,
                    "recovery": self.recovery,
                    "epoch": self.epoch,
                }
            if action == "graph":
                return self.graph()
            raise ValueError("未知仓储操作")

    def close(self):
        self.wal.file.close()
