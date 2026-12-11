"""Regression checks for durable participant decisions and recovery of audit evidence."""

import tempfile
import unittest
from pathlib import Path

from src.evidence import ROOT
from src.store.engine import Store


class NativeRecoveryTests(unittest.TestCase):
    def setUp(self):
        (ROOT / "var").mkdir(exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(dir=ROOT / "var")
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name)
        self.store = Store(self.folder, "A")
        self.addCleanup(lambda: self.store.close())

    def reopen(self):
        self.store.close()
        self.store = Store(self.folder, "A")

    def test_prepared_lock_and_idempotent_decision(self):
        self.store.execute("prepare_delta", {"tx_id": "p", "delta": -2})
        self.reopen()
        with self.assertRaises(ValueError):
            self.store.execute("write", {"value": 31})
        self.assertFalse(
            any(s["status"] == "active" for s in self.store.states.values())
        )
        first = self.store.execute("commit", {"tx_id": "p"})
        again = self.store.execute("commit", {"tx_id": "p"})
        self.assertTrue(again["duplicate"])
        self.assertEqual(first["commit_lsn"], again["commit_lsn"])
        self.assertEqual(self.store.execute("read", {})["value"], 10)

    def test_torn_tail_and_read_from_observations_survive(self):
        self.store.execute("begin", {"tx_id": "reader"})
        self.store.execute("get", {"tx_id": "reader"})
        self.store.execute("commit", {"tx_id": "reader"})
        expected = self.store.execute("graph", {})
        # A process can leave an incomplete final frame after all acknowledged writes.
        with (self.folder / "wal.jsonl").open("ab") as log:
            log.write(b'{"lsn":')
        self.reopen()
        self.assertEqual(self.store.execute("graph", {}), expected)
        self.assertEqual(self.store.execute("read", {})["value"], 12)

    def test_invalid_autocommit_does_not_start_transaction(self):
        before = len(self.store.wal.records)
        with self.assertRaises(ValueError):
            self.store.execute("write", {"value": -1})
        self.assertEqual(len(self.store.wal.records), before)
