"""Regression tests for test infrastructure and the SQLite comparison backend."""

import itertools
import tempfile
import unittest
from pathlib import Path

from experiments.cases import baseline, grade, smoke
from experiments.histories import extension, fixture
from experiments.scenario import evaluate, execute
from src.audit import dependencies, project, register
from src.evidence import ROOT, Evidence, read_events
from src.invariants import inventory_invariants
from src.lab import Lab, Offline
from src.reference import SKU


class RegisterTests(unittest.TestCase):
    def test_small_histories_against_independent_permutations(self):
        # Compare the production search against exhaustive enumeration on three operations.
        for times in [
            [(0, 4), (1, 6), (2, 5)],
            [(0, 1), (2, 3), (4, 5)],
            [(0, 3), (1, 2), (4, 5)],
        ]:
            for kinds in itertools.product(("read", "write"), repeat=3):
                for values in itertools.product((0, 1), repeat=3):
                    rows = [
                        {
                            "id": str(i),
                            "key": "x",
                            "action": kinds[i],
                            "value": values[i],
                            "start": a,
                            "end": b,
                        }
                        for i, (a, b) in enumerate(times)
                    ]
                    legal = False
                    for order in itertools.permutations(range(3)):
                        if any(
                            rows[a]["end"] < rows[b]["start"]
                            and order.index(a) > order.index(b)
                            for a in range(3)
                            for b in range(3)
                        ):
                            continue
                        value = 0
                        for i in order:
                            if kinds[i] == "read" and value != values[i]:
                                break
                            value = values[i]
                        else:
                            legal = True
                            break
                    self.assertEqual(
                        register({"initial": {"x": 0}, "ops": rows})["verdict"],
                        "valid" if legal else "invalid",
                    )

    def test_incomplete_and_duplicate(self):
        hist = fixture(1, 1, 1)
        hist["ops"][0]["end"] = None
        self.assertEqual(register(hist)["verdict"], "unknown")
        hist = fixture(1, 1, 1)
        hist["ops"][1]["id"] = hist["ops"][0]["id"]
        with self.assertRaises(ValueError):
            register(hist)

    def test_limited_budget(self):
        hist = fixture(1, 1, 2)
        for op in hist["ops"]:
            op.update(start=0, end=8)
        self.assertEqual(register(hist, budget=0)["verdict"], "unknown")

    def test_graph_and_unknown_version(self):
        versions = {
            "x": [{"id": "0", "tx": "@initial"}, {"id": "1", "tx": "b"}],
            "y": [{"id": "0", "tx": "@initial"}, {"id": "1", "tx": "a"}],
        }
        reads = [
            {"key": "x", "version": "0", "tx": "a"},
            {"key": "y", "version": "0", "tx": "b"},
        ]
        result = dependencies({"versions": versions, "reads": reads})
        self.assertEqual(result["verdict"], "cycle")
        self.assertEqual(
            {(e["from"], e["to"], e["type"]) for e in result["cycle"]},
            {("a", "b", "rw"), ("b", "a", "rw")},
        )
        self.assertEqual(
            dependencies({"versions": versions, "reads": reads[:1]})["verdict"],
            "acyclic",
        )
        self.assertEqual(
            dependencies(
                {"versions": versions, "reads": [{**reads[0], "version": "?"}]}
            )["verdict"],
            "unknown",
        )

    def test_ww_and_wr_keep_versions(self):
        graph = {
            "versions": {"x": [{"id": "v1", "tx": "u"}, {"id": "v2", "tx": "v"}]},
            "reads": [{"key": "x", "version": "v1", "tx": "r"}],
        }
        self.assertEqual(
            {e["type"] for e in dependencies(graph)["edges"]}, {"wr", "ww", "rw"}
        )


class ProcessTests(unittest.TestCase):
    def setUp(self):
        # The caller requested that all writes, including per-test databases, remain project-local.
        (ROOT / "var").mkdir(exist_ok=True)
        self.work = tempfile.TemporaryDirectory(dir=ROOT / "var")
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)

    def run_lab(self, case="BASE", backend="reference"):
        e = Evidence(case, 42, backend, self.root, [])
        lab = Lab(e, backend)
        self.enterContext(lab)
        return lab

    def test_transfer_and_replay(self):
        lab = self.run_lab()
        baseline(lab)
        rows = read_events(lab.evidence.folder)
        self.assertEqual(grade("BASE", rows, 42)["status"], "PASS")
        self.assertEqual(inventory_invariants(rows)["verdict"], "satisfied")
        # Corrupting a recorded receipt must change the independently calculated verdict.
        receipt = next(
            x
            for x in rows
            if x["kind"] == "return"
            and x["action"] == "transfer"
            and x["state"] == "ok"
        )
        receipt["result"]["after"]["B"] = 88
        self.assertEqual(inventory_invariants(rows)["verdict"], "violated")

    def test_process_isolation(self):
        lab = self.run_lab("T00")
        smoke(lab)
        self.assertEqual(grade("T00", lab.evidence.events(), 42)["status"], "PASS")

    def test_deleted_stock_stays_deleted(self):
        lab = self.run_lab()
        lab.action("A", "delete", {"sku": SKU})
        lab.action("A", "kill", {})
        with self.assertRaises(Offline):
            lab.action("A", "read", {"sku": SKU})
        lab.action("A", "restart", {})
        self.assertIsNone(lab.action("A", "read", {"sku": SKU})["value"])
        self.assertEqual(register(project(lab.evidence.events()))["verdict"], "valid")

    def test_duplicate_conflict(self):
        lab = self.run_lab()
        req = {"transfer_id": "K", "source": "A", "target": "B", "quantity": 1}
        lab.action("coordinator", "transfer", req)
        with self.assertRaises(ValueError):
            lab.action("coordinator", "transfer", {**req, "quantity": 2})
        self.assertEqual(
            lab.action("coordinator", "inventory", {})["stock"], {"A": 11, "B": 6}
        )

    def test_imported_failpoint_with_dummy_worker(self):
        lab = self.run_lab("probe", "tests.probe_backend")
        spec = {
            "steps": [
                {"node": "A", "action": "park", "kill_at": "test_barrier"},
                {"node": "A", "action": "restart", "expect": {"online": True}},
                {
                    "node": "A",
                    "action": "echo",
                    "args": {"mark": 9},
                    "expect": {"mark": 9},
                },
            ]
        }
        execute(lab, "probe", spec)
        rows = lab.evidence.events()
        self.assertTrue(all(evaluate("probe", rows).values()))
        self.assertTrue(
            any(r["kind"] == "probe_exit" and r["returncode"] == -9 for r in rows)
        )

    def test_compression_and_sampling(self):
        e = Evidence("E11", 42, "reference", self.root, [])
        extension(e)
        self.assertEqual(grade("E11", e.events(), 42)["status"], "PASS")
