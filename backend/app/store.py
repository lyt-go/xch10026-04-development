"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import FINALIZATION_SEED_ROWS, SEED_ROWS, ensure_finalization_seed


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )
            # 旧库补入本次新增的模块（先建空行，再交给 ensure 判断要不要填样例）
            for name in FINALIZATION_SEED_ROWS:
                db.execute(
                    "INSERT OR IGNORE INTO modules VALUES (?, '[]')", (name,)
                )
            ensure_finalization_seed(db)

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        """写事务。支持嵌套：同一事务内可继续修订其它模块。

        终孔回执、封孔交接等流程必须把钻孔、地层、申请、回执写在同一个
        数据库事务里；旧实现每次 edit 另开连接，嵌套时会被 SQLite 的
        BEGIN IMMEDIATE 锁住。
        """
        active = self.active.get()
        if active:
            db, records = active
            if module not in records:
                records[module] = self.read(db, module)
            yield
            return
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = {module: self.read(db, module)}
            token = self.active.set((db, records))
            try:
                yield
                for name, rows in records.items():
                    db.execute(
                        "UPDATE modules SET records=? WHERE name=?",
                        (json.dumps(rows, ensure_ascii=False), name),
                    )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        with closing(self.connect()) as db:
            return [
                row[0] for row in db.execute("SELECT name FROM modules ORDER BY name")
            ]

    def rows(self, module):
        active = self.active.get()
        if active:
            db, records = active
            # 事务内读取的模块也纳入快照：跨模块流程（终孔回执、封孔交接）
            # 需要把读取到的申请/回执在同一事务里改写并提交。
            if module not in records:
                records[module] = self.read(db, module)
            return records[module]
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
