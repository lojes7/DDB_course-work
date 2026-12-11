"""Start the local inventory laboratory or replay its recorded evidence."""

import argparse
import json
import shutil
import signal
import sys
from pathlib import Path

from experiments.audit_diff import run_audit_diff
from experiments.cases import PLANNED, SUPPLEMENTAL, baseline, grade, smoke
from experiments.group_perf import run_group_perf
from experiments.histories import check_fixture, extension, measure
from experiments.native_cases import CHECKS, course
from experiments.net_timeout import run_network
from experiments.scenario import execute as execute_scenario
from experiments.selection import run_selection
from src.archives import verify_archive
from src.audit import compress, project
from src.evidence import ROOT, Evidence, dump
from src.lab import Lab
from src.webserver import make_server


def print_json(data):
    print(json.dumps(data, ensure_ascii=False, indent=2), flush=True)


def replay(folder):
    report = verify_archive(folder)
    print_json(report)
    return (
        0
        if report["matches_saved"]
        and report["archive_matches"]
        and report["recomputed"]["status"] != "FAIL"
        else 1
    )


def run(case, args):
    evidence = Evidence(
        case,
        args.seed,
        args.backend,
        argv=(
            ["--demo", "--port", str(args.port)] if case == "LIVE" else ["--case", case]
        )
        + ["--seed", str(args.seed), "--backend", args.backend]
        + (["--browser-check"] if args.browser_check and case == "D01" else [])
        + (["--input", str(args.input.resolve())] if args.input else []),
    )
    print("证据目录", evidence.folder, flush=True)
    try:
        if case in ("E07", "E08", "E09"):
            history = json.loads(args.input.read_text())
            result = check_fixture(case, history)
            evidence.event("labelled_fixture", history=history, result=result)
        elif case == "E11":
            extension(evidence)
        elif case == "AUDIT-PERF":
            measure(evidence)
        elif case == "GROUP-PERF":
            run_group_perf(evidence)
        elif case == "AUDIT-DIFF":
            run_audit_diff(evidence)
        elif case == "M02" and args.input is None:
            run_selection(evidence)
        else:
            with Lab(evidence, args.backend) as lab:
                lab.browser_check = args.browser_check and case == "D01"
                if case == "T00":
                    smoke(lab)
                elif case == "BASE":
                    if args.backend != "reference":
                        raise ValueError("BASE 须使用 reference 后端")
                    baseline(lab)
                elif case == "NET-2PC":
                    run_network(lab)
                elif case in CHECKS and args.input is None:
                    evidence.event("course_case", case_id=case, required=CHECKS[case])
                    course(lab, case)
                elif case != "LIVE":
                    execute_scenario(lab, case, json.loads(args.input.read_text()))
                else:
                    lab.action("coordinator", "inventory", {})
                    with make_server(lab, args.port) as server:
                        print(f"http://127.0.0.1:{server.server_port}", flush=True)
                        try:
                            server.serve_forever()
                        except KeyboardInterrupt:
                            pass
    except Exception as exc:  # noqa: BLE001 - archive unexpected backend errors at the process boundary
        evidence.event("run_error", error=str(exc))
        print(str(exc), file=sys.stderr)
    if args.backend == "src.native":
        # Preserve node-local WALs, decisions, checkpoints and recovery trails without RPC secrets.
        for source in evidence.data.glob("*/*"):
            if source.is_file() and source.name in (
                "wal.jsonl",
                "recovery.jsonl",
                "decisions.json",
                "reads.jsonl",
            ):
                target = evidence.folder / source.parent.name / source.name
                target.parent.mkdir(exist_ok=True)
                shutil.copy2(source, target)
    rows = evidence.events()
    result = grade(case, rows, args.seed)
    if any(r["kind"] == "run_error" for r in rows):
        result["status"] = "FAIL"
    if any(r["kind"] == "invoke" for r in rows):
        (evidence.folder / "history.json.gz").write_bytes(compress(project(rows))[0])
    dump(evidence.folder / "result.json", result)
    print_json(result)
    print(f"python3 run.py --replay {evidence.folder.relative_to(ROOT)}", flush=True)
    if result["status"] == "AWAITING_INTERPRETATION":
        return 2
    return 1 if result["status"] == "FAIL" else 0


def main():
    parser = argparse.ArgumentParser(description="多仓库存与故障审计实验台")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--demo", action="store_true")
    group.add_argument("--case", choices=[*PLANNED, *SUPPLEMENTAL])
    parser.add_argument("--input", type=Path, help="E07/E08/E09 本人标注的历史 JSON")
    group.add_argument("--suite", choices=["acceptance"])
    group.add_argument("--replay", type=Path)
    parser.add_argument(
        "--spec-dir",
        type=Path,
        default=ROOT / "experiments" / "specs",
        help="套件读取该目录下的 用例编号.json",
    )
    parser.add_argument("--seed", type=int, default=20261026)
    parser.add_argument("--port", type=int, default=8999)
    parser.add_argument(
        "--browser-check",
        action="store_true",
        help="在D01的同一运行中用本机Chrome操作页面并截图",
    )
    parser.add_argument(
        "--backend", default="src.native", help="reference 或本人实现的 Python 模块名"
    )
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("端口超出范围")
    if args.replay:
        return replay(args.replay)
    if args.suite:
        outcomes = {}
        for case in [*PLANNED, *SUPPLEMENTAL]:
            case_args = argparse.Namespace(**vars(args))
            path = args.spec_dir / (case + ".json")
            case_args.input = path if path.exists() else None
            if case == "BASE":
                case_args.backend = "reference"
            if (
                case_args.backend != "src.native"
                and (case in CHECKS or case in ("GROUP-PERF", "NET-2PC"))
                and case_args.input is None
            ):
                continue
            outcomes[case] = run(case, case_args)
        pending = [c for c in PLANNED if outcomes.get(c) != 0]
        print_json({"executed": outcomes, "pending_acceptance": pending})
        if 1 in outcomes.values():
            return 1
        return 2 if pending else 0
    if args.case in ("E07", "E08", "E09") and args.input is None:
        args.input = args.spec_dir / (args.case + ".json")
    if args.case == "BASE":
        args.backend = "reference"
    if (args.case in CHECKS or args.case in ("GROUP-PERF", "NET-2PC")) and args.backend != "src.native" and args.input is None:
        print_json({"status": "PENDING", "reason": "此用例需要原生后端或自定义规格"})
        return 2
    return run(args.case or "LIVE", args)


if __name__ == "__main__":
    # Graceful termination flushes evidence and reaps exactly this run's children.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(str(exc))
