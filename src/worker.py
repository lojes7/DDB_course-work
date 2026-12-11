"""Line-delimited process adapter. stdout is reserved for protocol messages."""

import importlib
import json
import os
import sys
from pathlib import Path


def send(data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def main():
    role, directory, module = sys.argv[1:]
    # A student backend exports the same open_backend(root, role) entry.
    if module == "reference":
        from .reference import ReferenceBackend

        backend = ReferenceBackend(Path(directory), role)
    else:
        backend = importlib.import_module(module).open_backend(Path(directory), role)
    try:
        send({"ready": True, "pid": os.getpid(), "role": role})
        for line in sys.stdin:
            req = json.loads(line)
            try:
                send({"ok": True, "value": backend.execute(req["action"], req["args"])})
            except ValueError as exc:
                send({"ok": False, "error": str(exc), "state": "rejected"})
            except Exception as exc:  # noqa: BLE001 - archive unexpected backend errors at the process boundary
                # Unexpected worker errors can leave the business outcome unknown.
                send(
                    {
                        "ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                        "state": "unknown",
                    }
                )
    finally:
        backend.close()


if __name__ == "__main__":
    main()
