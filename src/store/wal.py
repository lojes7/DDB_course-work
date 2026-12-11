"""Append-only, one-based WAL and atomic persistent snapshots for the crash laboratory."""

import json
import os
import time


def durable_json(path, value):
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, separators=(",", ":"))
        file.flush()
        os.fsync(file.fileno())
    os.replace(temp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Journal:
    def __init__(self, folder):
        self.path = folder / "wal.jsonl"
        self.records = []
        self.last = {}
        self.batches = []
        self.file = self.path.open("a+b", buffering=0)
        self.file.seek(0)
        while line := self.file.readline():
            if not line.endswith(b"\n"):
                # Discard only a torn final frame. Interior corruption is an error.
                self.file.truncate(self.file.tell() - len(line))
                break
            r = json.loads(line)
            if r["lsn"] != len(self.records) + 1:
                raise ValueError("WAL 的 LSN 不连续")
            self.records.append(r)
            if r["tx"]:
                self.last[r["tx"]] = r["lsn"]
        self.durable = len(self.records)

    def add(self, kind, tx=None, **fields):
        lsn = len(self.records) + 1
        record = {
            "lsn": lsn,
            "kind": kind,
            "tx": tx,
            "prev": self.last.get(tx, 0),
            **fields,
        }
        self.file.write(json.dumps(record, separators=(",", ":")).encode() + b"\n")
        self.records.append(record)
        if tx:
            self.last[tx] = lsn
        return lsn

    def flush(self, commits=()):
        if self.durable < len(self.records):
            os.fsync(self.file.fileno())
            self.durable = len(self.records)
            self.batches.append(
                {
                    "through": self.durable,
                    "commits": list(commits),
                    "at_ns": time.monotonic_ns(),
                }
            )
        return self.durable
