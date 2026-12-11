"""Recompute the decision model from versioned, source-attributed system measurements."""

import json
from datetime import date

from src.evidence import ROOT

DATA = ROOT / "evidence/M02/2026-12-12/metrics.json"
DIMENSIONS = {
    "consistency",
    "time",
    "sharding",
    "replication",
    "interface",
    "verification",
}
SCORED = DIMENSIONS - {"sharding"}


def utilities(metrics):
    def value(name):
        return metrics[name]["value"]

    # Four hours, a one-voter failure and two row images are the chosen workload targets.
    return {
        "consistency": 2 - value("consistency"),
        "time": min(1, value("time") / 240),
        "replication": min(1, (value("replication") - 1) // 2),
        "interface": 1 / (1 + value("interface")),
        "verification": value("verification") / 2,
    }


def compute_scores(data):
    def score(weights):
        return {
            name: round(sum(weights[k] * v for k, v in utility.items()), 3)
            for name, utility in normalized.items()
        }

    normalized = {name: utilities(metrics) for name, metrics in data["systems"].items()}
    baseline = data["weights"]["日常调拨"]
    other = sum(v for k, v in baseline.items() if k != "verification")
    # Sweep the audit weight and preserve relative weights of the other four dimensions.
    sweep = {
        str(w): score(
            {
                k: w if k == "verification" else v * (100 - w) / other
                for k, v in baseline.items()
            }
        )
        for w in (0, 20, 30, 35, 40, 50, 100)
    }
    return {
        "utilities": normalized,
        "scenarios": {
            name: score(weights) for name, weights in data["weights"].items()
        },
        "audit_weight_sweep": sweep,
    }


def run_selection(evidence):
    data = json.loads(DATA.read_text())
    evidence.event("quantitative_selection", data=data, scores=compute_scores(data))


def grade_selection(rows):
    records = [r for r in rows if r["kind"] == "quantitative_selection"]
    if len(records) != 1:
        return {"one_dataset": False}
    data = records[0]["data"]
    systems, sources = data["systems"], data["sources"]
    metrics = [
        v for system in systems.values() for k, v in system.items() if k in DIMENSIONS
    ]
    return {
        "three_systems_six_numeric_dimensions": set(systems)
        == {"TiDB", "CockroachDB", "Spanner"}
        and all(
            set(system) == DIMENSIONS | {"scope"} and system["scope"]
            for system in systems.values()
        )
        and all(
            m["unit"]
            and (
                type(m["value"]) is int
                or (
                    m["value"]
                    and len(m["value"]) == len(m["unit"])
                    and all(type(v) is int for v in m["value"])
                )
            )
            for m in metrics
        ),
        "dated_sources": date.fromisoformat(data["checked_on"]).isoformat()
        == data["checked_on"]
        and all(
            m["sources"]
            and all(sources.get(s, "").startswith("https://") for s in m["sources"])
            for m in metrics
        )
        and data["public_benchmark"]["source"] in sources,
        "normalized_weights": all(
            set(w) == SCORED and sum(w.values()) == 100 and min(w.values()) >= 0
            for w in data["weights"].values()
        ),
        "sensitivity_recomputed": records[0]["scores"] == compute_scores(data),
    }
