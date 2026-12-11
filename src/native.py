"""Warehouse process RPC adapter for the native storage and transfer engines."""

import json
import socket
import socketserver
import threading

from src.store.engine import Store
from src.store.wal import durable_json
from src.transactions.transfer import Coordinator


def rpc(root, node, action, args):
    endpoint = json.loads((root / node / "endpoint.json").read_text())
    # A run can shorten its own deadline to exercise timeouts with small link delays.
    timeout = endpoint.get("timeout_s", 4)
    with socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=timeout) as sock:
        sock.sendall(
            json.dumps(
                {"action": action, "args": args, "token": endpoint["token"]}
            ).encode()
            + b"\n"
        )
        with sock.makefile("rb") as stream:
            line = stream.readline()
    if not line:
        raise ConnectionError("节点退出，回执未知")
    response = json.loads(line)
    if "error" in response:
        if response["state"] == "rejected":
            raise ValueError(response["error"])
        raise RuntimeError(response["error"])
    return response["result"]


class Warehouse(Store):
    def __init__(self, folder, node):
        import secrets

        super().__init__(folder, node)
        token = secrets.token_hex(24)
        store = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                request = json.loads(self.rfile.readline(65537))
                if request.get("token") != token:
                    return
                try:
                    result = {
                        "result": store.execute(request["action"], request["args"])
                    }
                except ValueError as exc:
                    result = {"error": str(exc), "state": "rejected"}
                except (OSError, RuntimeError, KeyError) as exc:
                    result = {"error": str(exc), "state": "unknown"}
                self.wfile.write(json.dumps(result).encode() + b"\n")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        durable_json(
            folder / "endpoint.json",
            {"port": self.server.server_address[1], "token": token},
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.025},
            daemon=True,
        )
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        super().close()


def open_backend(root, role):
    folder = root / role
    folder.mkdir(parents=True, exist_ok=True)
    if role == "coordinator":
        return Coordinator(
            folder, lambda node, action, args: rpc(root, node, action, args)
        )
    return Warehouse(folder, role)
