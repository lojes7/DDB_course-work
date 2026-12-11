"""Replay user-specified actions, observations and failpoints on a supplied backend."""

import json
import time
from concurrent.futures import ThreadPoolExecutor

from src.lab import Unavailable
from src.probes import arm

PHASES = {
    "E01a": "before_commit",
    "E01b": "after_commit",
    "E01c": "checkpoint",
    "E01d": "redo",
    "E02": "undo_clr",
}


def contains(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            k in actual and contains(actual[k], v) for k, v in expected.items()
        )
    return type(actual) is type(expected) and actual == expected


def invoke_at_probe(lab, node, action, args, phase):
    child = lab.nodes[node]
    folder = lab.evidence.data / node
    token = arm(folder, phase)
    marker = folder / (token + ".hit")
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            request = pool.submit(lab.action, node, action, args)
            deadline = time.monotonic() + 5
            while not marker.exists():
                if request.done():
                    request.result()
                    raise ValueError("操作已完成，预定故障点未命中")
                if time.monotonic() >= deadline:
                    raise ValueError("未观测到目标故障点")
                time.sleep(0.005)
            observed = json.loads(marker.read_text())
            handle = child.handle
            if (
                handle is None
                or observed["pid"] != handle.pid
                or observed["token"] != token
                or observed["phase"] != phase
            ):
                raise ValueError("故障点回执与本轮进程不匹配")
            lab.evidence.event("probe_hit", node_id=node, **observed)
            # The worker can be waiting for readiness or for a reply while its RPC lock is held.
            handle.kill()
            code = handle.wait(timeout=3)
            lab.evidence.event(
                "probe_exit", node_id=node, token=token, pid=handle.pid, returncode=code
            )
            try:
                request.result()
            except Unavailable:
                pass
            # Return the two observations from this exact barrier to the interactive replay.
            return {
                "phase": phase,
                "pid": observed["pid"],
                "returncode": code,
                "observations": observed["observations"],
            }
    finally:
        (folder / "armed.json").unlink(missing_ok=True)


def execute(lab, case, spec):
    if (
        not isinstance(spec, dict)
        or not isinstance(spec.get("steps"), list)
        or not spec["steps"]
    ):
        raise ValueError("实验规格需要非空 steps 数组")
    if not any("expect" in s for s in spec["steps"]):
        raise ValueError("请在规格中写入独立预期 expect")
    lab.evidence.event("scenario", case_id=case, spec=spec)
    for index, step in enumerate(spec["steps"]):
        node, action = step["node"], step["action"]
        if node not in lab.nodes or not isinstance(action, str):
            raise ValueError("实验步骤中的节点或操作无效")
        args = step.get("args", {})
        if "kill_at" in step:
            invoke_at_probe(lab, node, action, args, step["kill_at"])
        else:
            value = lab.action(node, action, args)
            if "expect" in step:
                lab.evidence.event(
                    "expectation", step=index, actual=value, expected=step["expect"]
                )


def evaluate(case, rows):
    specs = [r for r in rows if r["kind"] == "scenario"]
    if len(specs) != 1:
        return {"spec_recorded": False}
    steps = specs[0]["spec"]["steps"]
    expectations = {r["step"]: r for r in rows if r["kind"] == "expectation"}
    results = {"spec_recorded": True}
    for i, step in enumerate(steps):
        if "expect" in step:
            record = expectations.get(i)
            results[f"step_{i}"] = bool(record) and contains(
                record["actual"], step["expect"]
            )
    if case in PHASES:
        hits = [
            r for r in rows if r["kind"] == "probe_hit" and r["phase"] == PHASES[case]
        ]
        results["required_probe"] = any(
            e["kind"] == "probe_exit"
            and e["token"] == h["token"]
            and e["pid"] == h["pid"]
            and e["returncode"] == -9
            for e in rows
            for h in hits
        )
    return results
