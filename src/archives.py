"""Verify a saved run from its original events and compressed inputs."""

import gzip
import json

from experiments.cases import grade

from .audit import project
from .evidence import read_events


def verify_archive(folder):
    meta = json.loads((folder / "meta.txt").read_text())
    rows = read_events(folder)
    if any(
        r["sequence"] != i or r["run_id"] != meta["run_id"]
        for i, r in enumerate(rows, 1)
    ):
        raise ValueError("日志运行编号或事件次序不连续")
    result = grade(meta["case"], rows, meta["seed"])
    saved = json.loads((folder / "result.json").read_text())

    # A run with no compressed input only has a saved-verdict comparison.
    archive_ok = True
    compressed_input = None
    if meta["case"] == "E11":
        compressed_input = "fixture.json.gz"
        sample = next((r["history"] for r in rows if r["kind"] == "sampling"), None)
        archive_ok = (
            sample is not None
            and json.loads(gzip.decompress((folder / "fixture.json.gz").read_bytes()))
            == sample
        )
    elif any(r["kind"] == "invoke" for r in rows):
        compressed_input = "history.json.gz"
        archive_ok = json.loads(
            gzip.decompress((folder / "history.json.gz").read_bytes())
        ) == project(rows)
    return {
        "recomputed": result,
        "matches_saved": saved == result,
        "archive_matches": archive_ok,
        "compressed_input": compressed_input,
    }


def list_archives(root):
    # Discover completed runs only; HTTP callers choose an opaque ID from this list.
    return {
        path.parent.name: path.parent
        for path in root.glob("*/*/result.json")
        if path.resolve().is_relative_to(root.resolve())
    }


def observations(folder):
    """Keep the evidence behind experiment headlines available to the browser."""
    selected = []
    for row in read_events(folder):
        kind = row["kind"]
        if kind == "commit_load":
            fields = {
                k: row[k] for k in ("window_ms", "dataset", "elapsed_ns", "flushes")
            }
        elif kind in ("labelled_fixture", "check"):
            fields = {"result": row["result"]}
        elif kind == "write_skew":
            fields = {
                k: row[k]
                for k in ("broken", "fixed", "witness", "repaired_witness")
                if k in row
            }
        elif kind == "timing":
            fields = {k: row[k] for k in ("length", "elapsed_ns", "states")}
        elif kind == "architecture":
            fields = {"decision": row["decision"]}
        elif kind == "sampling":
            fields = {
                k: row[k]
                for k in (
                    "known_bad_key",
                    "keys_per_draw",
                    "draws",
                    "detected",
                    "compression",
                )
            }
        elif kind in (
            "comparison",
            "probe_hit",
            "probe_exit",
            "graph_timing",
            "manual_lsn",
        ):
            fields = {
                k: v
                for k, v in row.items()
                if k not in ("token", "time_ns", "run_id", "sequence", "kind")
            }
        else:
            continue
        selected.append({"line": row["sequence"], "kind": kind, **fields})
    return selected
