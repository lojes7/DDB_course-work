"""The supervisor owns its subprocesses and all externally observed call times."""

import json
import select
import subprocess
import sys
import threading
import uuid
from contextlib import ExitStack

from .evidence import ROOT


class Unavailable(RuntimeError):
    pass


class Offline(Unavailable):
    """The supervisor knows the request did not reach the worker."""


class Child:
    def __init__(self, role, lab):
        self.role = role
        self.lab = lab
        self.handle = None
        self.generation = 0
        self.lock = threading.RLock()

    def receive(self):
        p = self.handle
        if not select.select([p.stdout], [], [], 8)[0]:
            # Retire the stream after a timeout so late replies cannot match a new request.
            self.stop(kill=True)
            raise Unavailable("子进程响应超时，操作结果待确认")
        data = p.stdout.readline()
        if not data:
            raise Unavailable("子进程已退出，操作结果待确认")
        return json.loads(data)

    def start(self):
        with self.lock:
            if self.online():
                return
            self.stop()
            self.generation += 1
            log = self.lab.evidence.folder / f"{self.role}.stderr.log"
            with log.open("a") as err:
                self.handle = subprocess.Popen(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "src.worker",
                        self.role,
                        str(self.lab.evidence.data),
                        self.lab.backend,
                    ],
                    cwd=ROOT,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=err,
                    text=True,
                    encoding="utf-8",
                    bufsize=1,
                )
            try:
                ack = self.receive()
                if not ack.get("ready") or ack.get("pid") != self.handle.pid:
                    raise Unavailable("就绪回执异常")
            except BaseException:
                self.stop(kill=True)
                raise
            self.lab.evidence.event("ready", **self.status())

    def online(self):
        return self.handle is not None and self.handle.poll() is None

    def status(self):
        return {
            "node_id": self.role,
            "online": self.online(),
            "pid": self.handle.pid if self.handle else None,
            "generation": self.generation,
            "directory": str(self.lab.evidence.data / self.role),
        }

    def stop(self, kill=False):
        with self.lock:
            p = self.handle
            if p is None:
                return
            if kill and self.online():
                p.kill()
            p.stdin.close()
            try:
                code = p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
                code = p.wait()
            p.stdout.close()
            self.handle = None
            self.lab.evidence.event(
                "exit",
                node_id=self.role,
                pid=p.pid,
                generation=self.generation,
                returncode=code,
                requested="SIGKILL" if kill else "close",
            )

    def call(self, action, args):
        with self.lock:
            if not self.online():
                raise Offline(f"{self.role} 离线")
            try:
                self.handle.stdin.write(
                    json.dumps({"action": action, "args": args}) + "\n"
                )
                self.handle.stdin.flush()
                reply = self.receive()
            except (OSError, EOFError) as exc:
                raise Unavailable("通信中断，操作结果待确认") from exc
            if not reply["ok"]:
                if reply.get("state") == "unknown":
                    raise Unavailable(reply["error"])
                raise ValueError(reply["error"])
            return reply["value"]


class Lab:
    def __init__(self, evidence, backend="reference"):
        self.evidence = evidence
        self.backend = backend
        self.nodes = {name: Child(name, self) for name in ("A", "B", "coordinator")}
        self.cleanup = ExitStack()

    def __enter__(self):
        try:
            for node in self.nodes.values():
                self.cleanup.callback(node.stop)
                node.start()
        except BaseException:
            self.cleanup.close()
            raise
        return self

    def __exit__(self, *exc):
        self.cleanup.close()

    def action(self, node, action, args, client="cli"):
        if node not in self.nodes:
            raise ValueError("仓储节点不存在")
        op = uuid.uuid4().hex
        scope = {
            "op_id": op,
            "node_id": node,
            "action": action,
            "client_id": client,
            "tx_id": args.get("transfer_id", args.get("tx_id", op)),
        }
        self.evidence.event("invoke", args=args, **scope)
        try:
            if action == "kill":
                if not self.nodes[node].online():
                    raise ValueError("节点已离线")
                self.nodes[node].stop(kill=True)
                result = self.nodes[node].status()
            elif action == "restart":
                self.nodes[node].start()
                result = self.nodes[node].status()
            else:
                if action in ("inventory", "transfer") and not all(
                    self.nodes[w].online() for w in ("A", "B")
                ):
                    raise Offline("盘点或调拨需要两个仓均在线")
                result = self.nodes[node].call(action, args)
        except (ValueError, Unavailable) as exc:
            self.evidence.event(
                "return",
                state="rejected"
                if isinstance(exc, (ValueError, Offline))
                else "unknown",
                error=str(exc),
                **scope,
            )
            raise
        self.evidence.event("return", state="ok", result=result, **scope)
        return result
