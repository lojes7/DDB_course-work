"""Append-only run evidence and deterministic reconstruction helpers."""

import hashlib
import json
import os
import platform
import shlex
import sqlite3
import sys
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def dump(path, data):
    # Replace complete JSON files atomically so a concurrent reader sees one revision.
    temp = path.with_suffix(".new")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temp.replace(path)


def read_events(folder):
    return [
        json.loads(line) for line in (folder / "output.log").read_text().splitlines()
    ]


class Evidence:
    def __init__(self, case, seed, backend, base=ROOT, argv=None):
        self.id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
        self.case = case
        self.seed = seed
        self.folder = base / "evidence" / case / self.id
        self.folder.mkdir(parents=True)
        self.data = base / "var" / self.id
        self.data.mkdir(parents=True)
        self.lock = threading.Lock()
        self.rows = []
        (self.folder / "output.log").touch()
        command = shlex.join(
            ["python3", "run.py", *(sys.argv[1:] if argv is None else argv)]
        )
        (self.folder / "command.txt").write_text(command + "\n")
        files = sorted(
            [
                ROOT / "run.py",
                *(ROOT / "src").rglob("*.py"),
                *(ROOT / "src/web").glob("*.*"),
                *(ROOT / "experiments").glob("*.py"),
            ]
        )
        digest = hashlib.sha256()
        for file in dict.fromkeys(files):
            digest.update(
                str(file.relative_to(ROOT)).encode() + b"\x00" + file.read_bytes()
            )
        dump(
            self.folder / "meta.txt",
            {
                "case": case,
                "run_id": self.id,
                "backend": backend,
                "seed": seed,
                "started_at": datetime.now(UTC).isoformat(),
                "cwd": str(ROOT),
                "source_sha256": digest.hexdigest(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "os": platform.platform(),
                "node_ids": ["A", "B", "coordinator"],
                "fixture": {"SKU-01": {"A": 12, "B": 5}},
            },
        )

    def event(self, kind, **fields):
        with self.lock:
            row = {
                "sequence": len(self.rows) + 1,
                "run_id": self.id,
                "time_ns": time.monotonic_ns(),
                "kind": kind,
                **fields,
            }
            with (self.folder / "output.log").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            self.rows.append(row)
        return row

    def events(self, after=0):
        with self.lock:
            return self.rows[after:].copy()
