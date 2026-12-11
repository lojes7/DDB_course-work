"""Exercise overlapping registers and compare small histories against full enumeration."""

import itertools
import random

from src.audit import register


def operation(id_, action, value, start, end, key="k", **fields):
    return dict(
        id=id_, action=action, value=value, start=start, end=end, key=key, **fields
    )


def legal_order(initial, ordered):
    """Simulate a proposed total order, including all real-time constraints."""
    if any(
        left["start"] > right["end"]
        for left, right in itertools.combinations(ordered, 2)
    ):
        return False
    state = initial.copy()
    for op in ordered:
        key = op["key"]
        if op["action"] == "write":
            state[key] = op["value"]
        elif state.get(key) != op["value"]:
            return False
    return True


def exhaustive(history):
    # Enumerate full permutations, then simulate them. Shares neither the search nor its cache.
    ops = history["ops"]
    if any(op.get("status") == "unknown" or op["end"] is None for op in ops):
        return "unknown"
    active = [op for op in ops if op.get("status") != "aborted"]
    return (
        "valid"
        if any(
            legal_order(history["initial"], ordered)
            for ordered in itertools.permutations(active)
        )
        else "invalid"
    )


def valid_witness(history, outcome):
    # Independently verify the returned witness for each key, including its membership.
    confirmed = [op for op in history["ops"] if op.get("status", "ok") == "ok"]
    orders = outcome["orders"]
    if set(orders) != {op["key"] for op in confirmed}:
        return False
    for key, ids in orders.items():
        active = {op["id"]: op for op in confirmed if op["key"] == key}
        if sorted(ids) != sorted(active) or not legal_order(
            history["initial"], [active[id_] for id_ in ids]
        ):
            return False
    return True


def adversarial():
    def history(ops):
        return {"initial": {"k": 0}, "ops": ops}

    def overlapping(size, ordered_reads):
        pairs = size // 2
        # Supply writes in reverse order. Consecutive, nonoverlapping reads force backtracking.
        writes = [operation(f"w{i}", "write", i, 0, 100) for i in range(pairs, 0, -1)]
        reads = [
            operation(
                f"r{i}",
                "read",
                i,
                2 * i if ordered_reads else 0,
                2 * i + 1 if ordered_reads else 100,
            )
            for i in range(1, pairs + 1)
        ]
        return history(writes + reads)

    forced = overlapping(10, True)
    dense = overlapping(20, False)
    # The same fully overlapping history can be easy or expensive with a different search order.
    dense_ordered = {
        **dense,
        "ops": [
            op
            for write, read in zip(dense["ops"][:10], reversed(dense["ops"][10:]))
            for op in (write, read)
        ],
    }
    impossible = {
        **forced,
        "ops": [*forced["ops"][:-1], {**forced["ops"][-1], "value": 99}],
    }
    aborted = operation("aborted", "write", 7, 0, 2, status="aborted")
    return [
        ("forced-order", forced, 50_000, "valid"),
        ("fully-overlapping", dense_ordered, 50_000, "valid"),
        ("fully-overlapping-budget", dense, 50_000, "unknown"),
        ("no-linearization", impossible, 50_000, "invalid"),
        ("budget-exhausted", forced, 1, "unknown"),
        (
            "overlap-cap",
            history([operation(f"w{i}", "write", i, 0, 2) for i in range(25)]),
            50_000,
            "unknown",
        ),
        (
            "aborted-no-effect",
            history([aborted, operation("r", "read", 0, 3, 4)]),
            50_000,
            "valid",
        ),
        (
            "aborted-value-read",
            history([aborted, operation("r", "read", 7, 3, 4)]),
            50_000,
            "invalid",
        ),
        (
            "known-return-time-unknown-effect",
            history([{**aborted, "status": "unknown"}]),
            50_000,
            "unknown",
        ),
        (
            "pending",
            history([{**aborted, "status": "ok", "end": None}]),
            50_000,
            "unknown",
        ),
    ]


def random_histories(seed):
    rng = random.Random(seed)
    values = (None, 0, 1, 2)
    for size in range(2, 8):
        for trial in range(80):
            initial = {key: rng.choice(values) for key in ("k", "j")}
            state = initial.copy()
            ops = []
            for i in range(size):
                key = rng.choice(list(initial))
                t = 2 * i + 1  # A known valid witness before modifying any reads.
                start, end = max(0, t - rng.randrange(6)), t + rng.randrange(6)
                if i < size - 1 and rng.random() < 0.6:
                    value = rng.choice(values)
                    op = operation(str(i), "write", value, start, end, key)
                    if rng.random() < 0.12:
                        op["status"] = "aborted"
                    else:
                        state[key] = value
                else:
                    op = operation(str(i), "read", state[key], start, end, key)
                ops.append(op)
            if trial % 4 == 1:
                ops[-1]["value"] = 99  # A value no completed write can explain.
            elif trial % 4 in (2, 3):
                changed = rng.choice([op for op in ops if op["action"] == "read"])
                changed["value"] = rng.choice(
                    [v for v in values if v != changed["value"]]
                )
            rng.shuffle(ops)
            yield {"initial": initial, "ops": ops}


def observe(history, budget=50_000):
    outcome = register(history, budget=budget)
    verdict = outcome["verdict"]
    return {
        "verdict": verdict,
        "states": outcome.get("states", 0),
        "reason": outcome.get("reason"),
        "orders": outcome.get("orders"),
        "witness_valid": verdict != "valid" or valid_witness(history, outcome),
    }


def run_audit_diff(evidence):
    for name, history, budget, expected in adversarial():
        evidence.event(
            "adversarial_register",
            name=name,
            history=history,
            budget=budget,
            expected=expected,
            observed=observe(history, budget),
        )
    samples = [
        {"history": h, "oracle": exhaustive(h), "checker": observe(h)}
        for h in random_histories(evidence.seed)
    ]
    evidence.event("differential_register", samples=samples)


def differential_counts(samples):
    return {
        "oracle_valid": sum(s["oracle"] == "valid" for s in samples),
        "oracle_invalid": sum(s["oracle"] == "invalid" for s in samples),
        "false_alarms": sum(
            s["oracle"] == "valid" and s["checker"]["verdict"] == "invalid"
            for s in samples
        ),
        "misses": sum(
            s["oracle"] == "invalid" and s["checker"]["verdict"] == "valid"
            for s in samples
        ),
        "unknown": sum(s["checker"]["verdict"] == "unknown" for s in samples),
    }


def grade_audit_diff(rows, seed):
    cases = [r for r in rows if r["kind"] == "adversarial_register"]
    records = [r for r in rows if r["kind"] == "differential_register"]
    samples = records[0]["samples"] if len(records) == 1 else []
    counts = differential_counts(samples)
    return {
        "adversarial_inputs": [
            (r["name"], r["history"], r["budget"], r["expected"]) for r in cases
        ]
        == adversarial(),
        "adversarial_verdicts": all(
            r["observed"] == observe(r["history"], r["budget"])
            and r["observed"]["verdict"] == r["expected"]
            and r["observed"]["witness_valid"]
            for r in cases
        ),
        "reproducible_random_inputs": [s["history"] for s in samples]
        == list(random_histories(seed)),
        "independent_oracle_and_witnesses": all(
            s["oracle"] == exhaustive(s["history"])
            and s["checker"] == observe(s["history"])
            and s["checker"]["witness_valid"]
            for s in samples
        ),
        "both_classes_and_no_disagreements": counts["oracle_valid"] > 0
        and counts["oracle_invalid"] > 0
        and counts["false_alarms"] == counts["misses"] == counts["unknown"] == 0,
    }
