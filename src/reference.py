"""Independent SQLite baseline used by the supervisor and by the comparison suite."""

import json
import re
import sqlite3
from pathlib import Path

WAREHOUSES = ("A", "B")
INITIAL = {"A": 12, "B": 5}
SKU = "SKU-01"


def identifier(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError(f"{field} 需要 1–64 位字母、数字、下划线或连字符")
    return value


def quantity(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 1_000_000_000:
        raise ValueError(f"数量须为 {minimum} 至 1000000000 的整数")
    return value


def balances(db, sku):
    # A single SQLite statement observes both attached files in one read transaction.
    return dict(
        db.execute(
            "SELECT 'A', qty FROM A.stock WHERE sku=? UNION ALL "
            "SELECT 'B', qty FROM B.stock WHERE sku=?",
            (sku, sku),
        )
    )


class ReferenceBackend:
    """All roles run in separate processes. Only SQLite implements baseline atomicity."""

    def __init__(self, root: Path, role: str):
        self.role = role
        folder = root / role
        folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(folder / "data.sqlite")
        self.db.execute("PRAGMA journal_mode=DELETE")
        self.db.execute("PRAGMA synchronous=FULL")
        if role in WAREHOUSES:
            with self.db:
                self.db.execute(
                    "CREATE TABLE IF NOT EXISTS stock(sku TEXT PRIMARY KEY, qty INTEGER NOT NULL CHECK(qty >= 0))"
                )
                self.db.execute(
                    "CREATE TABLE IF NOT EXISTS metadata(id INTEGER PRIMARY KEY)"
                )
                # A separate marker prevents deleted seed inventory from reappearing on restart.
                if not self.db.execute("SELECT 1 FROM metadata").fetchone():
                    self.db.execute(
                        "INSERT INTO stock VALUES (?, ?)", (SKU, INITIAL[role])
                    )
                    self.db.execute("INSERT INTO metadata VALUES (1)")
        else:
            with self.db:
                for node in WAREHOUSES:
                    self.db.execute(
                        f"ATTACH DATABASE ? AS {node}",
                        (str(root / node / "data.sqlite"),),
                    )
                self.db.execute(
                    "CREATE TABLE IF NOT EXISTS transfers(id TEXT PRIMARY KEY, request TEXT, receipt TEXT)"
                )

    def execute(self, action, args):
        sku = identifier(args.get("sku", SKU), "SKU")
        if self.role == "coordinator":
            if action == "inventory":
                return {"stock": balances(self.db, sku), "sku": sku}
            if action == "transfer":
                return self.transfer(sku, args)
        elif action in ("read", "write", "delete"):
            with self.db:
                if action == "write":
                    self.db.execute(
                        "INSERT INTO stock VALUES (?,?) ON CONFLICT(sku) DO UPDATE SET qty=excluded.qty",
                        (sku, quantity(args.get("value"))),
                    )
                elif action == "delete":
                    self.db.execute("DELETE FROM stock WHERE sku=?", (sku,))
                row = self.db.execute(
                    "SELECT qty FROM stock WHERE sku=?", (sku,)
                ).fetchone()
                return {"sku": sku, "value": row[0] if row else None}
        raise ValueError("当前后端不支持该操作")

    def transfer(self, sku, args):
        key = identifier(args.get("transfer_id"), "调拨编号")
        source, target = args.get("source"), args.get("target")
        if source not in WAREHOUSES or target not in WAREHOUSES or source == target:
            raise ValueError("请选择两个不同的仓")
        amount = quantity(args.get("quantity"), 1)
        signature = json.dumps([source, target, sku, amount])
        # Serialize receipt lookup with both balance updates, including duplicate requests.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            previous = self.db.execute(
                "SELECT request,receipt FROM transfers WHERE id=?", (key,)
            ).fetchone()
            if previous:
                if previous[0] != signature:
                    raise ValueError("同一调拨编号对应的参数已改变")
                return {**json.loads(previous[1]), "duplicate": True}
            before = balances(self.db, sku)
            if before.get(source, 0) < amount:
                raise ValueError("源仓库存不足")
            self.db.execute(
                f"UPDATE {source}.stock SET qty=qty-? WHERE sku=?", (amount, sku)
            )
            self.db.execute(
                f"INSERT INTO {target}.stock VALUES (?,?) ON CONFLICT(sku) DO UPDATE SET qty=qty+excluded.qty",
                (sku, amount),
            )
            result = {
                "transfer_id": key,
                "sku": sku,
                "before": before,
                "after": balances(self.db, sku),
                "source": source,
                "target": target,
                "quantity": amount,
                "duplicate": False,
            }
            self.db.execute(
                "INSERT INTO transfers VALUES (?,?,?)",
                (key, signature, json.dumps(result)),
            )
        return result

    def close(self):
        self.db.close()
