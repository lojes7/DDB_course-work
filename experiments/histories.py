"""Seeded fixture generation and boundary checks for the evidence pipeline."""

import random
from time import perf_counter_ns

from src.audit import compress, dependencies, register


def fixture(seed, width=8, pairs=3):
    rng = random.Random(seed)
    initial = {f"item-{i}": 0 for i in range(width)}
    ops = []
    for i, key in enumerate(initial):
        for turn in range(pairs):
            value = rng.randrange(1, 1000)
            start = (turn * width + i) * 4
            ops.extend(
                [
                    {
                        "id": f"{key}-w{turn}",
                        "key": key,
                        "start": start,
                        "end": start + 1,
                        "action": "write",
                        "value": value,
                    },
                    {
                        "id": f"{key}-r{turn}",
                        "key": key,
                        "start": start + 2,
                        "end": start + 3,
                        "action": "read",
                        "value": value,
                    },
                ]
            )
    return {"initial": initial, "ops": ops}


def extension(evidence):
    history = fixture(evidence.seed)
    # Mark a deliberate value mutation for measuring the sampling tool against known input.
    probe = history["ops"][-1]
    probe["value"] = -1
    packed, stats = compress(history)
    (evidence.folder / "fixture.json.gz").write_bytes(packed)
    results = []
    for i in range(32):
        result = register(history, sample=2, seed=evidence.seed + i)
        results.append({"seed": evidence.seed + i, "verdict": result["verdict"]})
    evidence.event(
        "sampling",
        history=history,
        known_bad_key=probe["key"],
        keys_per_draw=2,
        draws=results,
        detected=sum(r["verdict"] == "invalid" for r in results),
        exact=register(history),
        compression=stats,
    )


def measure(evidence):
    # Each simultaneous pair writes then may read the new value. Pairs are ordered in real time.
    for size in (4, 8, 12):
        for repeat in range(5):
            history = fixture(evidence.seed + repeat, 1, size // 2)
            for index in range(1, len(history["ops"]), 2):
                history["ops"][index]["start"] -= 2
            start = perf_counter_ns()
            result = register(history)
            elapsed = perf_counter_ns() - start
            evidence.event(
                "timing",
                length=size,
                overlap=2,
                repeat=repeat,
                elapsed_ns=elapsed,
                history=history,
                states=result["states"],
                verdict=result["verdict"],
            )


def check_fixture(case, data):
    if case == "E09":
        # Compare supplied edge annotations against the actual recovered cycle.
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("expected_edges"), list)
            or not data["expected_edges"]
        ):
            raise ValueError("E09 需要 control、cycle 与独立标注的 expected_edges")
        control = dependencies(data["control"])
        outcome = dependencies(data["cycle"])
        fields = ("from", "to", "type", "key", "version")
        expected = {tuple(e[k] for k in fields) for e in data["expected_edges"]}
        actual = {tuple(e[k] for k in fields) for e in outcome.get("cycle", [])}
        return {
            "passed": control["verdict"] == "acyclic"
            and outcome["verdict"] == "cycle"
            and expected == actual,
            "control": control,
            "cycle": outcome,
        }
    result = register(data)
    return {
        "passed": bool(data.get("ops"))
        and result["verdict"] == ("valid" if case == "E07" else "invalid"),
        "observed": result,
    }
