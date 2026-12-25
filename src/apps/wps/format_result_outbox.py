"""Durable per-user queue for terminal WPS format metadata."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from .control.logging_adapter import log_event, log_failure_diagnostics
from .public_api import PublicApiError

LOGGER = logging.getLogger("docx_tool.wps")


class FormatResultOutbox:
    _table = "pending_results"
    _key = "request_id"
    _worker_name = "wps-result-outbox"

    def __init__(self, path: Path, api, *, now_func=None) -> None:
        self.path = Path(path)
        self.api = api
        self._now = now_func or time.time
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize_schema()

    def _connect(self):
        return sqlite3.connect(str(self.path), timeout=10)

    def _initialize_schema(self) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                f"CREATE TABLE IF NOT EXISTS {self._table} "
                f"({self._key} TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({self._table})").fetchall()}
            additions = {
                "attempt_count": "INTEGER NOT NULL DEFAULT 0",
                "next_attempt_at": "INTEGER NOT NULL DEFAULT 0",
                "last_error_code": "TEXT NOT NULL DEFAULT ''",
                "last_error_status": "INTEGER NOT NULL DEFAULT 0",
                "last_error_class": "TEXT NOT NULL DEFAULT ''",
                "last_error_at": "INTEGER NOT NULL DEFAULT 0",
            }
            for name, definition in additions.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE {self._table} ADD COLUMN {name} {definition}")

    @staticmethod
    def _retry_delay(attempt_count: int, *, transient: bool) -> int:
        base_seconds, maximum_seconds = (30, 1800) if transient else (900, 86400)
        exponent = min(max(0, int(attempt_count) - 1), 16)
        return min(base_seconds * (2 ** exponent), maximum_seconds)

    @staticmethod
    def _failure_details(exc: Exception) -> tuple[bool, str, int, str]:
        status = int(getattr(exc, "status", 0) or 0)
        transient = isinstance(exc, (OSError, TimeoutError))
        if isinstance(exc, PublicApiError):
            transient = transient or exc.network or exc.degradable or status == 429 or status >= 500
        raw_code = getattr(exc, "code", "") or str(exc)
        if not isinstance(raw_code, str):
            raw_code = ""
        if not re.fullmatch(r"[A-Z0-9_]{1,80}", raw_code):
            raw_code = "WPS_RESULT_REPORT_FAILED"
        return transient, raw_code, status, type(exc).__name__[:80]

    def _send(self, payload: dict) -> dict:
        return self.api.report_machine_format(payload)

    def _retry_at(self, now: int, attempts: int, *, transient: bool) -> int:
        return now + self._retry_delay(attempts, transient=transient)

    def _log_send_failure(self, exc, error_code, status, error_class, transient):
        LOGGER.warning(
            "wps.task.report.failed | error_code=%s error_class=%s status=%s retry_class=%s",
            error_code, error_class, status, "transient" if transient else "permanent",
        )

    def _log_storage_failure(self, exc):
        LOGGER.error("wps.task.outbox.failed | error_type=%s", type(exc).__name__)

    def enqueue(self, payload: dict) -> None:
        serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        with closing(self._connect()) as db, db:
            db.execute(
                f"INSERT OR IGNORE INTO {self._table}({self._key},payload) VALUES (?,?)",
                (payload[self._key], serialized),
            )
            existing = db.execute(
                f"SELECT payload FROM {self._table} WHERE {self._key}=?", (payload[self._key],),
            ).fetchone()
            if existing is None or existing[0] != serialized:
                raise RuntimeError("WPS_RESULT_QUEUE_CONFLICT")
        self._wake.set()

    def flush(self) -> None:
        now = int(self._now())
        with closing(self._connect()) as db:
            rows = db.execute(
                f"""SELECT {self._key},payload,attempt_count FROM {self._table}
                    WHERE next_attempt_at BETWEEN 0 AND ? ORDER BY rowid""",
                (now,),
            ).fetchall()
        for identifier, serialized, previous_attempts in rows:
            if self._stop.is_set():
                return
            try:
                response = self._send(json.loads(serialized))
                if not isinstance(response, dict) or response.get("recorded") is not True or response.get(self._key) != identifier:
                    raise RuntimeError("WPS_TASK_REPORT_RESPONSE_INVALID")
            except Exception as exc:
                transient, error_code, status, error_class = self._failure_details(exc)
                attempts = int(previous_attempts or 0) + 1
                next_attempt = self._retry_at(now, attempts, transient=transient)
                self._log_send_failure(exc, error_code, status, error_class, transient)
                with closing(self._connect()) as db, db:
                    db.execute(
                        f"""UPDATE {self._table} SET attempt_count=?,next_attempt_at=?,
                           last_error_code=?,last_error_status=?,last_error_class=?,last_error_at=?
                           WHERE {self._key}=? AND payload=?""",
                        (attempts, next_attempt, error_code, status, error_class, now, identifier, serialized),
                    )
                if transient:
                    return
                continue
            with closing(self._connect()) as db, db:
                db.execute(
                    f"DELETE FROM {self._table} WHERE {self._key}=? AND payload=?", (identifier, serialized),
                )

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=self._worker_name, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.flush()
            except (OSError, sqlite3.Error) as exc:
                self._log_storage_failure(exc)
            self._wake.wait(30)
            self._wake.clear()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)


class FormatDiagnosticOutbox(FormatResultOutbox):
    """Separate lane, independent sender and acknowledgement for diagnostics."""

    _table = "pending_diagnostics"
    _key = "diagnostic_id"
    _worker_name = "wps-diagnostic-outbox"

    def _connect(self):
        return sqlite3.connect(str(self.path), timeout=0.1)

    def _send(self, payload: dict) -> dict:
        return self.api.report_machine_diagnostic(payload)

    @staticmethod
    def _failure_details(exc):
        transient, code, status, error_class = FormatResultOutbox._failure_details(exc)
        # Old gateways, missing acknowledgements and temporary storage errors
        # keep the summary eligible for delivery after a rollout or reconnect.
        retryable = transient or status in (0, 404, 405, 410) or 200 <= status < 300
        return retryable, code, status, error_class

    def _retry_at(self, now: int, attempts: int, *, transient: bool) -> int:
        return super()._retry_at(now, attempts, transient=True) if transient else -1

    def _log_send_failure(self, exc, error_code, status, error_class, transient):
        fields = {"stage": "diagnostic_upload", "http_status": status, "error_code": error_code,
                  "error_type": error_class}
        log_failure_diagnostics("format", "diagnostic.upload.failed.diagnostic", exc, fields)
        message = ("WPS 排版诊断发送未确认，已保留待重试" if transient
                   else "WPS 排版诊断被协议拒绝，已保留并暂停重试")
        log_event("WARNING", "format", "diagnostic.upload.failed", message, fields)

    def _log_storage_failure(self, exc):
        fields = {"stage": "diagnostic_outbox", "error_type": type(exc).__name__}
        log_failure_diagnostics("format", "diagnostic.outbox.failed.diagnostic", exc, fields)
        log_event("ERROR", "format", "diagnostic.outbox.failed", "WPS 排版诊断队列访问失败", fields)
