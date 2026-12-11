"""Check quantities and receipts at completed reference transfer boundaries."""


def inventory_invariants(events):
    receipts = {}
    violations = []
    unknown = []
    checked = 0
    for event in events:
        if event["kind"] != "return" or event["action"] not in (
            "inventory",
            "transfer",
        ):
            continue
        if event["state"] == "unknown":
            unknown.append(event["op_id"])
        if event["state"] != "ok":
            continue
        result = event["result"]
        reasons = []
        if event["action"] == "inventory":
            values = result["stock"]
        else:
            values = result["after"]
            before = result["before"]
            expected = dict(before)
            expected[result["source"]] -= result["quantity"]
            expected[result["target"]] = (
                expected.get(result["target"], 0) + result["quantity"]
            )
            if sum(before.values()) != sum(values.values()) or expected != values:
                reasons.append("调拨数量或总量不符")
            # A duplicate receipt describes the original transfer, including its original balances.
            fingerprint = {k: v for k, v in result.items() if k != "duplicate"}
            original = receipts.get(result["transfer_id"])
            if original is not None and (
                original != fingerprint or not result["duplicate"]
            ):
                reasons.append("同一业务编号重复生效或回执改变")
            receipts[result["transfer_id"]] = fingerprint
        if any(type(v) is not int or v < 0 for v in values.values()):
            reasons.append("库存非负约束被破坏")
        checked += 1
        if reasons:
            violations.append(
                {
                    "op_id": event["op_id"],
                    "tx_id": event["tx_id"],
                    "sequence": event["sequence"],
                    "reasons": reasons,
                }
            )
    verdict = (
        "violated"
        if violations
        else ("unknown" if unknown or not checked else "satisfied")
    )
    return {
        "verdict": verdict,
        "checked": checked,
        "violations": violations,
        "unknown": unknown,
    }
