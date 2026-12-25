"""Private SQLite store for WPS failure summaries, separate from WPS task data."""

from __future__ import annotations

from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import shutil
import sqlite3
import threading

from .diagnostic_contract import DIAGNOSTIC_ID
from .service import WpsServiceError

RETENTION_SECONDS = 90 * 86_400
_STORE_LOCK = threading.Lock()


class DiagnosticStore:
    def __init__(self, log_dir, *, min_free_bytes: int = 0) -> None:
        self.path = Path(log_dir).absolute() / "wps-errors" / "diagnostics.sqlite3"
        self.min_free_bytes = min_free_bytes

    @contextmanager
    def _db(self, *, create: bool = False, write: bool = False):
        with _STORE_LOCK:
            folder = self.path.parent
            if create:
                folder.mkdir(mode=0o700, exist_ok=True)
            if folder.is_symlink() or self.path.is_symlink():
                raise PermissionError("unsafe WPS diagnostic storage location")
            if folder.exists() and os.name == "posix" and folder.stat().st_mode & 0o077:
                raise PermissionError("WPS diagnostic storage mode is too broad")
            if create and not self.path.exists():
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
            if not self.path.is_file():
                if create:
                    raise OSError("WPS diagnostic storage is not a regular file")
                yield None
                return
            if os.name == "posix" and self.path.stat().st_mode & 0o077:
                raise PermissionError("WPS diagnostic database mode is too broad")
            with closing(sqlite3.connect(self.path.as_uri() + ("?mode=rw" if create or write else "?mode=ro"),
                                         uri=True, timeout=2)) as conn, conn:
                yield conn

    @staticmethod
    def _schema(conn) -> None:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS diagnostics (
              diagnostic_id TEXT PRIMARY KEY, request_id TEXT NOT NULL, machine_code TEXT NOT NULL,
              app_version TEXT NOT NULL, command TEXT NOT NULL, outcome TEXT NOT NULL, stage TEXT NOT NULL,
              received_at INTEGER NOT NULL, payload TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS diagnostics_time ON diagnostics(received_at, diagnostic_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS diagnostics_task ON diagnostics(request_id, machine_code, app_version, command)")

    def record(self, payload: dict, *, now: int) -> dict:
        encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        identifier = payload["diagnostic_id"]
        with self._db(create=True) as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._schema(conn)
            row = conn.execute("SELECT payload FROM diagnostics WHERE diagnostic_id=?", (identifier,)).fetchone()
            if row:
                if row[0] != encoded:
                    raise WpsServiceError("WPS_TASK_CONFLICT", "诊断编号已被不同记录占用", 409)
            else:
                if self.min_free_bytes and shutil.disk_usage(self.path.parent).free < self.min_free_bytes:
                    raise WpsServiceError("STORAGE_CAPACITY_EXCEEDED", "诊断存储可用空间不足", 503)
                conn.execute(
                    "INSERT INTO diagnostics VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (identifier, payload["request_id"], payload["machine_code"], payload["app_version"],
                     payload["command"], payload["outcome"], payload["stage"], now, encoded),
                )
        return {"diagnostic_id": identifier, "recorded": True}

    @staticmethod
    def _read(conn, sql, values):
        # A process interrupted during the very first ingest may leave an empty database.
        if conn is None or not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='diagnostics'"
        ).fetchone():
            return []
        return [dict(json.loads(payload), received_at=received_at) for payload, received_at in conn.execute(sql, values)]

    def get(self, identifier: str) -> dict | None:
        if not DIAGNOSTIC_ID.fullmatch(identifier):
            return None
        with self._db() as conn:
            rows = self._read(conn, "SELECT payload, received_at FROM diagnostics WHERE diagnostic_id=?", (identifier,))
        return rows[0] if rows else None

    def for_task(self, task: dict) -> dict | None:
        if task.get("record_source") != "current" or task.get("status") != "failed":
            return None
        with self._db() as conn:
            rows = self._read(
                conn,
                """SELECT payload, received_at FROM diagnostics
                   WHERE request_id=? AND machine_code=? AND app_version=? AND command=? AND outcome='failed'
                   ORDER BY received_at DESC, diagnostic_id DESC LIMIT 1""",
                tuple(task.get(field) for field in ("request_id", "machine_code", "app_version", "command")),
            )
        return rows[0] if rows else None

    def page(self, filters: dict, page: int, page_size: int = 30) -> list[dict]:
        conditions = ["1=1"]
        values = []
        for key in ("outcome", "stage", "app_version"):
            if filters.get(key):
                conditions.append(f"{key}=?")
                values.append(filters[key])
        for field, operator in (("received_from", ">="), ("received_until", "<")):
            if filters.get(field) is not None:
                conditions.append(f"received_at {operator} ?")
                values.append(filters[field])
        with self._db() as conn:
            return self._read(
                conn,
                f"""SELECT payload, received_at FROM diagnostics WHERE {' AND '.join(conditions)}
                    ORDER BY received_at DESC, diagnostic_id DESC LIMIT ? OFFSET ?""",
                (*values, page_size + 1, (page - 1) * page_size),
            )

    def prune(self, *, now: int) -> int:
        removed = 0
        while True:
            with self._db(write=True) as conn:
                if conn is None or not conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='diagnostics'"
                ).fetchone():
                    return removed
                amount = conn.execute(
                    """DELETE FROM diagnostics WHERE diagnostic_id IN
                       (SELECT diagnostic_id FROM diagnostics WHERE received_at < ?
                        ORDER BY received_at LIMIT 500)""",
                    (now - RETENTION_SECONDS,),
                ).rowcount
            removed += amount
            if amount < 500:
                return removed
