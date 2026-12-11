"""Durable transfer decisions. Participants are addressed through independent loopback RPC."""

import json
import threading

from src.probes import hit
from src.reference import SKU, WAREHOUSES, identifier, quantity
from src.store.wal import durable_json


class Coordinator:
    def __init__(self, folder, call):
        self.folder = folder
        self.call = call
        self.path = folder / "decisions.json"
        self.entries = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.lock = threading.RLock()

    def save(self, e, stage):
        e["stage"] = stage
        e["steps"].append(stage)
        durable_json(self.path, self.entries)

    def participant(self, e, node, action, suffix="", **fields):
        return self.call(
            node,
            action,
            {"tx_id": "x" + e["token"] + suffix, "sku": e["sku"], **fields},
        )

    def two_phase(self, e, recovery=False):
        nodes = (e["source"], e["target"])
        if e["stage"] == "intent":
            if recovery:
                # Without a durable commit decision the coordinator can safely drive an abort.
                self.save(e, "abort_decision")
            else:
                try:
                    for sign, node in zip((-1, 1), nodes):
                        result = self.participant(
                            e, node, "prepare_delta", delta=sign * e["quantity"]
                        )
                        e["before"][node] = result["before"]
                        e["after"][node] = result["after"]
                        hit(
                            self.folder,
                            "participant_prepared",
                            node=node,
                            transfer_id=e["transfer_id"],
                        )
                except ValueError as exc:
                    e["reason"] = str(exc)
                    self.save(e, "abort_decision")
                else:
                    self.save(e, "commit_decision")
                    hit(
                        self.folder, "coordinator_decided", transfer_id=e["transfer_id"]
                    )
        if e["stage"] in ("commit_decision", "abort_decision"):
            commit = e["stage"] == "commit_decision"
            for node in nodes:
                self.participant(e, node, "commit" if commit else "abort")
            self.save(e, "done" if commit else "aborted")

    def saga(self, e):
        # Each local step has its own stable transaction ID. A lost reply can be retried.
        if e["stage"] == "intent":
            try:
                res = self.participant(
                    e, e["source"], "delta", "d", delta=-e["quantity"]
                )
            except ValueError as exc:
                e["reason"] = str(exc)
                self.save(e, "aborted")
                return
            e["before"][e["source"]] = res["before"]
            e["after"][e["source"]] = res["after"]
            self.save(e, "debited")
            hit(self.folder, "saga_debited", in_transit=e["quantity"])
        if e["stage"] == "debited":
            try:
                if e["reject_credit"]:
                    raise ValueError("实验注入目标仓拒收")
                res = self.participant(
                    e, e["target"], "delta", "c", delta=e["quantity"]
                )
            except ValueError as exc:
                e["reason"] = str(exc)
                self.save(e, "compensating")
            else:
                e["before"][e["target"]] = res["before"]
                e["after"][e["target"]] = res["after"]
                self.save(e, "done")
        if e["stage"] == "compensating":
            self.participant(e, e["source"], "delta", "r", delta=e["quantity"])
            hit(self.folder, "saga_compensation", transfer_id=e["transfer_id"])
            self.save(e, "compensated")

    def finish(self, e, recovery):
        if e["mode"] == "2pc":
            self.two_phase(e, recovery)
        else:
            self.saga(e)

    def execute(self, action, a):
        import hashlib

        with self.lock:
            if action == "decisions":
                return json.loads(json.dumps(self.entries))
            # The coordinator serializes the public transfer/stock interface and settles old decisions first.
            for e in self.entries.values():
                if e["stage"] not in ("done", "aborted", "compensated"):
                    self.finish(e, True)
            sku = identifier(a.get("sku", SKU), "SKU")
            if action == "inventory":
                for _ in range(5):
                    first = {n: self.call(n, "read", {"sku": sku}) for n in WAREHOUSES}
                    if all(
                        self.call(n, "read", {"sku": sku})["epoch"] == v["epoch"]
                        for n, v in first.items()
                    ):
                        return {
                            "sku": sku,
                            "stock": {
                                n: v["value"]
                                for n, v in first.items()
                                if v["value"] is not None
                            },
                            "positions": {n: v["epoch"] for n, v in first.items()},
                        }
                raise RuntimeError("读期间持续发生更新，请重试盘点")
            if action != "transfer":
                raise ValueError("未知协调操作")
            key = identifier(a.get("transfer_id"), "调拨编号")
            src, dst = a.get("source"), a.get("target")
            mode = a.get("mode", "2pc").lower()
            if {src, dst} != set(WAREHOUSES) or mode not in ("2pc", "saga"):
                raise ValueError("仓库或协议无效")
            payload = {
                "sku": sku,
                "source": src,
                "target": dst,
                "quantity": quantity(a.get("quantity"), 1),
                "mode": mode,
                "reject_credit": bool(a.get("reject_credit", False)),
            }
            duplicate = key in self.entries
            if duplicate:
                e = self.entries[key]
                if any(e[k] != v for k, v in payload.items()):
                    raise ValueError("调拨编号已用于不同参数")
            else:
                e = {
                    **payload,
                    "transfer_id": key,
                    "token": hashlib.sha256(key.encode()).hexdigest()[:32],
                    "before": {},
                    "after": {},
                    "steps": [],
                }
                self.entries[key] = e
                self.save(e, "intent")
                self.finish(e, False)
            if e["stage"] != "done":
                raise ValueError(e["stage"] + " " + e.get("reason", "无提交决议"))
            return {
                k: e[k]
                for k in (
                    "transfer_id",
                    "mode",
                    "sku",
                    "source",
                    "target",
                    "quantity",
                    "before",
                    "after",
                )
            } | {"duplicate": duplicate}

    def close(self):
        pass
