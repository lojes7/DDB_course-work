"""Reference oracles for bounded register histories and explicitly ordered versions."""

import gzip
import itertools
import json
import random
from collections import defaultdict

from .reference import INITIAL, SKU


def project(events):
    """Project reference inventory operations to single-key registers in the observer's clock."""
    starts = {}
    ops = []
    for event in events:
        action = event.get("action")
        if action not in ("transfer", "inventory", "read", "write", "delete", "commit"):
            continue
        id_ = event["op_id"]
        if event["kind"] == "invoke":
            starts[id_] = event
            continue
        start = starts.pop(id_)
        # Historical/transaction-local reads belong to their own model, not the current-value register.
        if "as_of_lsn" in start["args"] or (
            "tx_id" in start["args"] and action in ("read", "delete")
        ):
            continue
        if event["state"] == "rejected":
            continue
        if event["state"] != "ok":
            return {"reason": "历史包含结果未知的操作", "op_id": id_}
        result = event["result"]
        if action == "commit":
            if result.get("duplicate"):
                continue
            for sku, value in result.get("effects", {}).items():
                ops.append(
                    {
                        "id": f"{id_}/{sku}",
                        "key": f"{event['node_id']}/{sku}",
                        "action": "write",
                        "value": value,
                        "start": start["time_ns"],
                        "end": event["time_ns"],
                    }
                )
            continue
        if not isinstance(result, dict) or "sku" not in result:
            return {"reason": "后端回执没有仓储历史投影所需的 SKU", "op_id": id_}
        sku = result["sku"]
        if action == "transfer":
            if result["duplicate"]:
                continue
            updates = [(node, "write", qty) for node, qty in result["after"].items()]
        elif action == "inventory":
            updates = [(node, "read", result["stock"].get(node)) for node in INITIAL]
        else:
            updates = [
                (
                    event["node_id"],
                    "read" if action == "read" else "write",
                    result["value"],
                )
            ]
        for node, kind, value in updates:
            ops.append(
                {
                    "id": f"{id_}/{node}",
                    "key": f"{node}/{sku}",
                    "action": kind,
                    "value": value,
                    "start": start["time_ns"],
                    "end": event["time_ns"],
                }
            )
    if starts:
        return {"reason": "历史含有未返回的操作", "op_id": next(iter(starts))}
    return {
        "initial": {f"{node}/{SKU}": value for node, value in INITIAL.items()},
        "ops": ops,
    }


def search_register(rows, value, budget):
    """Return the witness and state count for one overlapping key."""
    explored = 0
    predecessors = [
        sum(1 << j for j, prev in enumerate(rows) if prev["end"] < row["start"])
        for row in rows
    ]
    dead = set()

    def visit(mask, current):
        nonlocal explored
        if mask == (1 << len(rows)) - 1:
            return []
        if (mask, current) in dead:
            return None
        if explored >= budget:
            raise TimeoutError(explored)
        explored += 1
        for i, row in enumerate(rows):
            bit = 1 << i
            if mask & bit or predecessors[i] & ~mask:
                continue
            if row["action"] == "read" and row["value"] != current:
                continue
            suffix = visit(mask | bit, row["value"])
            if suffix is not None:
                return [row["id"], *suffix]
        dead.add((mask, current))
        return None

    return visit(0, value), explored


def register(history, sample=None, seed=20261026, budget=50000):
    if not isinstance(history, dict):
        raise TypeError("历史须为对象")
    if "reason" in history:
        return {"verdict": "unknown", "reason": history["reason"]}
    initial, ops = history.get("initial"), history.get("ops")
    if not isinstance(initial, dict) or not isinstance(ops, list):
        raise TypeError("历史需要 initial 对象与 ops 数组")
    if not all(v is None or type(v) is int for v in initial.values()):
        raise ValueError("初态数量需要整数或 null")
    groups = defaultdict(list)
    seen = set()
    for op in ops:
        if not isinstance(op, dict) or not all(
            k in op for k in ("id", "key", "start", "end", "action", "value")
        ):
            raise ValueError("操作记录缺少字段")
        if (
            not isinstance(op["id"], str)
            or not isinstance(op["key"], str)
            or op["id"] in seen
        ):
            raise ValueError("操作编号必须唯一，键和编号须为字符串")
        seen.add(op["id"])
        status = op.get("status", "ok")
        if status not in ("ok", "aborted", "unknown"):
            raise ValueError("操作状态无效")
        if status == "unknown":
            return {"verdict": "unknown", "reason": "操作结果未知", "op_id": op["id"]}
        if op["end"] is None:
            return {"verdict": "unknown", "reason": "操作未完成", "op_id": op["id"]}
        if (
            op["action"] not in ("read", "write")
            or type(op["start"]) is not int
            or type(op["end"]) is not int
            or op["end"] < op["start"]
            or (op["value"] is not None and type(op["value"]) is not int)
        ):
            raise ValueError("操作类型、值或时间区间无效")
        # Only definite aborts can be omitted without guessing whether a write took effect.
        if status == "ok":
            groups[op["key"]].append(op)
    keys = sorted(groups)
    if sample is not None:
        if type(sample) is not int or sample <= 0:
            raise ValueError("抽取键数须为正整数")
        keys = random.Random(seed).sample(keys, min(sample, len(keys)))
    explored = 0
    orders = {}
    for key in keys:
        rows = groups[key]
        # A nonoverlapping history has a unique real-time order and needs no exponential search.
        ordered = sorted(rows, key=lambda row: row["start"])
        value = initial.get(key)
        if all(
            left["end"] < right["start"] for left, right in itertools.pairwise(ordered)
        ):
            for row in ordered:
                explored += 1
                if row["action"] == "read" and row["value"] != value:
                    return {
                        "verdict": "invalid",
                        "key": key,
                        "read": row["id"],
                        "expected": value,
                        "observed": row["value"],
                        "counterexample": ordered,
                        "states": explored,
                    }
                if row["action"] == "write":
                    value = row["value"]
            orders[key] = [row["id"] for row in ordered]
            continue
        if len(rows) > 24:
            return {
                "verdict": "unknown",
                "key": key,
                "reason": "重叠历史超过 24 项搜索上限",
            }
        try:
            witness, used = search_register(rows, value, budget - explored)
            explored += used
        except TimeoutError as exc:
            return {
                "verdict": "unknown",
                "reason": "搜索预算耗尽",
                "states": explored + exc.args[0],
                "key": key,
            }
        if witness is None:
            return {
                "verdict": "invalid",
                "key": key,
                "counterexample": rows,
                "reason": "所有符合实时偏序的执行均与读值冲突",
                "states": explored,
            }
        orders[key] = witness
    return {
        "verdict": "sample_clear" if sample is not None else "valid",
        "orders": orders,
        "states": explored,
        "checked_keys": keys,
        "total_keys": len(groups),
        "seed": seed,
    }


def dependencies(history):
    """Each version chain is supplied in committed version order, independent of wall time."""
    if not isinstance(history, dict):
        raise TypeError("版本历史须为对象")
    chains, reads = history.get("versions"), history.get("reads")
    if not isinstance(chains, dict) or not isinstance(reads, list):
        raise TypeError("版本历史需要 versions 对象和 reads 数组")
    index = {}
    edges = []

    def edge(a, b, kind, key, version):
        if a != b and a != "@initial" and b != "@initial":
            edges.append(
                {"from": a, "to": b, "type": kind, "key": key, "version": version}
            )

    for key, versions in chains.items():
        if not isinstance(versions, list):
            raise TypeError("版本链须为数组")
        previous = None
        for i, version in enumerate(versions):
            if not isinstance(version, dict) or not all(
                isinstance(version.get(k), str) for k in ("id", "tx")
            ):
                raise ValueError("版本需要 id 和 tx")
            if (key, version["id"]) in index:
                raise ValueError("版本重复")
            index[key, version["id"]] = i
            if previous:
                edge(previous["tx"], version["tx"], "ww", key, version["id"])
            previous = version
    for read in reads:
        if not isinstance(read, dict) or not all(
            isinstance(read.get(k), str) for k in ("key", "version", "tx")
        ):
            raise ValueError("读取记录需要 key、version 和 tx")
        key, ver, tx = read["key"], read["version"], read["tx"]
        if (key, ver) not in index:
            return {"verdict": "unknown", "reason": "所读版本未登记", "read": read}
        i = index[key, ver]
        versions = chains[key]
        edge(versions[i]["tx"], tx, "wr", key, ver)
        if i + 1 < len(versions):
            edge(tx, versions[i + 1]["tx"], "rw", key, ver)
    # Iterative DFS retains the actual edges, including their version evidence.
    adj = defaultdict(list)
    for e in edges:
        adj[e["from"]].append(e)
    done = set()
    for root in list(adj):
        if root in done:
            continue
        active = {root: 0}
        stack = [(root, iter(adj[root]))]
        path = []
        while stack:
            node, outgoing = stack[-1]
            e = next(outgoing, None)
            if e is None:
                done.add(node)
                del active[node]
                stack.pop()
                if path:
                    path.pop()
                continue
            child = e["to"]
            if child in active:
                return {
                    "verdict": "cycle",
                    "cycle": path[active[child] :] + [e],
                    "edges": edges,
                }
            if child not in done:
                path.append(e)
                active[child] = len(path)
                stack.append((child, iter(adj[child])))
    return {"verdict": "acyclic", "edges": edges}


def compress(history):
    # Canonical JSON and a fixed gzip timestamp make compression reproducible.
    raw = json.dumps(
        history, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    packed = gzip.compress(raw, mtime=0)
    return packed, {
        "raw_bytes": len(raw),
        "gzip_bytes": len(packed),
        "ratio": len(packed) / len(raw),
        "roundtrip": json.loads(gzip.decompress(packed)) == history,
    }
