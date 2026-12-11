"""Local-only HTTP surface shared by the browser and the CLI smoke test."""

import json
import mimetypes
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .audit import compress, dependencies, project, register
from .evidence import ROOT
from .invariants import inventory_invariants
from .lab import Unavailable


def make_server(lab, port):
    assets = ROOT / "src" / "web"
    prefix = f"/api/runs/{lab.evidence.id}"
    handout = ROOT / "report/库存实验答辩准备.pdf"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Business events are recorded once by the supervisor.

        def reply(self, status, value, mime="application/json", attachment=None):
            data = (
                value
                if isinstance(value, bytes)
                else json.dumps(value, ensure_ascii=False).encode()
            )
            self.send_response(status)
            self.send_header(
                "Content-Type",
                mime
                + (
                    "; charset=utf-8"
                    if mime.startswith(("text/", "application/json"))
                    else ""
                ),
            )
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if attachment:
                self.send_header(
                    "Content-Disposition", f'attachment; filename="{attachment}"'
                )
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.dispatch("GET")

        def do_POST(self):
            self.dispatch("POST")

        def dispatch(self, method):
            try:
                url = urlsplit(self.path)
                if self.headers.get("Host") not in (
                    f"127.0.0.1:{self.server.server_port}",
                    f"localhost:{self.server.server_port}",
                ):
                    return self.reply(403, {"error": "需要本机地址"})
                if method == "GET" and url.path in ("/", "/app.css", "/app.js"):
                    file = assets / (url.path.lstrip("/") or "index.html")
                    return self.reply(
                        200, file.read_bytes(), mimetypes.guess_type(file.name)[0]
                    )
                if method == "GET" and url.path == "/defense.pdf" and handout.is_file():
                    return self.reply(200, handout.read_bytes(), "application/pdf")
                status = {
                    "run_id": lab.evidence.id,
                    "backend": lab.backend,
                    "nodes": [n.status() for n in lab.nodes.values()],
                    "seed": lab.evidence.seed,
                    "prefix": prefix,
                    "defense_handout": handout.is_file(),
                }
                if method == "GET" and url.path == "/api/status":
                    return self.reply(200, status)
                if not url.path.startswith(prefix + "/"):
                    return self.reply(404, {"error": "运行或资源不存在"})
                route = url.path[len(prefix) :]
                if method == "GET":
                    args = {k: v[-1] for k, v in parse_qs(url.query).items()}
                    if route == "/archives":
                        from .archives import (
                            list_archives,
                            observations,
                            verify_archive,
                        )

                        archives = list_archives(lab.evidence.folder.parents[1])
                        selected = args.get("id")
                        if selected is None:
                            return self.reply(
                                200,
                                [
                                    {"id": key, "case": p.parent.name}
                                    for key, p in sorted(archives.items(), reverse=True)
                                ],
                            )
                        if selected not in archives:
                            return self.reply(404, {"error": "已归档运行不存在"})
                        record = archives[selected]
                        # Only the named evidence files from the selected archive can be downloaded.
                        names = (
                            "output.log",
                            "A/wal.jsonl",
                            "B/wal.jsonl",
                            "A/recovery.jsonl",
                            "B/recovery.jsonl",
                            "coordinator/decisions.json",
                            "command.txt",
                        )
                        files = [
                            n
                            for n in names
                            if (record / n).is_file()
                            and (record / n).resolve().is_relative_to(record.resolve())
                        ]
                        if "file" in args:
                            if args["file"] not in files:
                                return self.reply(404, {"error": "该归档没有此附件"})
                            file = record / args["file"]
                            return self.reply(
                                200, file.read_bytes(), "text/plain", file.name
                            )
                        return self.reply(
                            200,
                            verify_archive(record)
                            | {
                                "observations": observations(record),
                                "evidence_files": files,
                            },
                        )
                    if route == "/counterexample":
                        return self.reply(
                            200,
                            json.loads(
                                (ROOT / "experiments/specs/E08.json").read_text()
                            ),
                        )
                    if route == "/node-log":
                        node = args.get("node", "A")
                        if node not in ("A", "B") or lab.backend != "src.native":
                            raise ValueError("请选择原生仓储节点")
                        result = lab.action(node, "inspect", {}, "web")
                        trace = lab.evidence.data / node / "recovery.jsonl"
                        return self.reply(
                            200,
                            result
                            | {
                                "trace": [
                                    json.loads(s)
                                    for s in trace.read_text().splitlines()[-32:]
                                ]
                            },
                        )
                    if route == "/decisions":
                        return self.reply(
                            200, lab.action("coordinator", "decisions", {}, "web")
                        )
                    if route == "/events":
                        cursor = int(args.get("after", "0"))
                        if cursor < 0:
                            raise ValueError("游标必须非负")
                        return self.reply(200, lab.evidence.events(cursor))
                    if route == "/history.gz":
                        history = project(lab.evidence.events())
                        data, _ = compress(history)
                        return self.reply(
                            200, data, "application/gzip", "register-history.json.gz"
                        )
                    if route == "/inventory":
                        return self.reply(
                            200, lab.action("coordinator", "inventory", args, "web")
                        )
                    if route == "/stock":
                        if "as_of_lsn" in args and lab.backend == "reference":
                            return self.reply(
                                409, {"error": "按 LSN 查询需要接入课程存储后端"}
                            )
                        return self.reply(
                            200, lab.action(args.get("node", "A"), "read", args, "web")
                        )
                else:
                    if self.headers.get_content_type() != "application/json":
                        return self.reply(415, {"error": "请求需要 JSON"})
                    origin = self.headers.get("Origin")
                    if origin and origin != "http://" + self.headers["Host"]:
                        return self.reply(403, {"error": "来源与本次运行不一致"})
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 1_000_000:
                        return self.reply(413, {"error": "请求超出大小限制"})
                    args = json.loads(self.rfile.read(length))
                    if not isinstance(args, dict):
                        raise ValueError("请求需要对象")
                    if route == "/native-demo":
                        if lab.backend != "src.native":
                            raise ValueError("请选择原生后端")
                        from experiments.native_cases import live_fault, skew

                        scenario = args.get("scenario")
                        result = (
                            skew(lab)
                            if scenario == "skew"
                            else live_fault(lab, scenario)
                        )
                        return self.reply(200, result)
                    if route == "/transfers":
                        if (
                            lab.backend == "reference"
                            and args.get("mode", "reference") != "reference"
                        ):
                            raise ValueError("SQLite 基线仅支持 reference 模式")
                        return self.reply(
                            200, lab.action("coordinator", "transfer", args, "web")
                        )
                    if route in ("/faults", "/restarts"):
                        if (
                            route == "/faults"
                            and args.get("point", "process") != "process"
                        ):
                            return self.reply(409, {"error": "该故障点尚未接入"})
                        return self.reply(
                            200,
                            lab.action(
                                args.get("node"),
                                "kill" if route == "/faults" else "restart",
                                {},
                                "web",
                            ),
                        )
                    if route == "/checks":
                        history = args.get("history")
                        live = history is None
                        snapshot = lab.evidence.events() if live else []
                        if live:
                            history = project(snapshot)
                        mode = args.get("mode", "exact")
                        if mode == "inventory":
                            if not live:
                                raise ValueError("库存约束检查使用本轮业务回执")
                            history = [
                                e
                                for e in snapshot
                                if e["kind"] == "return"
                                and e.get("action") in ("transfer", "inventory")
                            ]
                            result = inventory_invariants(history)
                        elif mode == "graph":
                            if live:
                                if lab.backend != "src.native":
                                    raise ValueError("参考后端需要导入版本图")
                                history = lab.action("A", "graph", {}, "web")
                                snapshot = lab.evidence.events()
                            result = dependencies(history)
                        elif mode == "compression":
                            _, result = compress(history)
                        elif mode in ("exact", "sample"):
                            result = register(
                                history,
                                sample=args.get("keys", 1)
                                if mode == "sample"
                                else None,
                                seed=lab.evidence.seed,
                            )
                        else:
                            raise ValueError("未知检查模式")
                        aid = uuid.uuid4().hex
                        # Preserve imported inputs with their findings for offline replay.
                        lab.evidence.event(
                            "check",
                            audit_id=aid,
                            mode=mode,
                            source="warehouse_A"
                            if live and mode == "graph"
                            else "live"
                            if live
                            else "import",
                            history=history,
                            cursor=len(snapshot),
                            sample=args.get("keys", 1),
                            result=result,
                        )
                        return self.reply(200, {"audit_id": aid, **result})
                self.reply(404, {"error": "接口不存在"})
            except (ValueError, TypeError, KeyError, RecursionError) as exc:
                self.reply(400, {"error": str(exc)})
            except Unavailable as exc:
                self.reply(503, {"error": str(exc)})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
