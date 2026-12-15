"""SQLite store: WAL, foreign keys, versioned migrations (PRAGMA user_version) with a backup before migrating."""
from __future__ import annotations

import glob
import json
import os
import shutil
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

MIG_DIR = os.path.join(os.path.dirname(__file__), "migrations")


def app_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "VideoStudio")


class DB:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._tl = threading.local()
        self.migrate()

    @property
    def c(self) -> sqlite3.Connection:
        c = getattr(self._tl, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA busy_timeout=30000")
            self._tl.c = c
        return c

    def migrate(self) -> int:
        files = sorted(glob.glob(os.path.join(MIG_DIR, "*.sql")))
        cur = self.c.execute("PRAGMA user_version").fetchone()[0]
        todo = [f for f in files if int(os.path.basename(f).split("_")[0]) > cur]
        if todo and cur > 0:                                 # keep a copy of the pre-migration database
            bak = "%s.v%d.bak" % (self.path, cur)
            dst = sqlite3.connect(bak)
            self.c.backup(dst)
            dst.close()
        for f in todo:
            v = int(os.path.basename(f).split("_")[0])
            with open(f, encoding="utf-8") as fh:
                sql = fh.read()
            self.c.execute("BEGIN IMMEDIATE")
            try:
                body = "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--"))
                for stmt in body.split(";"):
                    if stmt.strip():
                        self.c.execute(stmt)
                self.c.execute("PRAGMA user_version=%d" % v)
                self.c.execute("COMMIT")
            except Exception:
                self.c.execute("ROLLBACK")
                raise
        return self.c.execute("PRAGMA user_version").fetchone()[0]

    # -------------------------------------------------------------------------------- helpers
    def q(self, sql: str, args: Iterable[Any] = ()) -> List[sqlite3.Row]:
        return self.c.execute(sql, tuple(args)).fetchall()

    def one(self, sql: str, args: Iterable[Any] = ()) -> Optional[sqlite3.Row]:
        return self.c.execute(sql, tuple(args)).fetchone()

    def x(self, sql: str, args: Iterable[Any] = ()) -> int:
        cur = self.c.execute(sql, tuple(args))
        return cur.lastrowid

    def tx(self):
        return _Tx(self.c)

    def get(self, key: str, default: Any = None) -> Any:
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(r["value"]) if r else default

    def put(self, key: str, value: Any) -> None:
        self.x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps(value)))

    def backup(self, dest: str) -> str:
        """Consistent copy while the app is running (SQLite online backup API)."""
        dst = sqlite3.connect(dest)
        with dst:
            self.c.backup(dst)
        dst.close()
        return dest


class _Tx:
    def __init__(self, c):
        self.c = c

    def __enter__(self):
        self.c.execute("BEGIN IMMEDIATE")
        return self.c

    def __exit__(self, et, ev, tb):
        self.c.execute("ROLLBACK" if et else "COMMIT")
        return False
