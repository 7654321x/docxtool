"""Isolated anonymous visit aggregation and request failure contracts."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
import sqlite3
import threading

import pytest

from docxtool.web.page_visit_route_handlers import handle_page_visit
from docxtool.web.page_visits import get_page_visit_stats, record_page_visit


@pytest.fixture
def visit_store(tmp_path):
    path = tmp_path / "visits.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE web_page_visits_daily(date TEXT PRIMARY KEY, views INTEGER NOT NULL DEFAULT 0)")

    def connect():
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn

    return connect, threading.Lock()


class VisitHandler:
    def __init__(self, body=b'{"path":"/format"}', *, content_type="application/json"):
        self.headers = {"Content-Length": str(len(body)), "Content-Type": content_type}
        self.rfile = BytesIO(body)
        self.path = "/page-visit?path=/"
        self.responses = []

    def _json_error(self, code, _message, status):
        self.responses.append((status, {"code": code}))

    def _json(self, payload):
        self.responses.append((200, payload))


def test_page_loads_and_refreshes_add_counts_across_local_midnight(visit_store):
    connect, lock = visit_store
    first = int(datetime(2026, 9, 24, 23, 59, 59).timestamp())
    second = int(datetime(2026, 9, 25, 0, 0, 0).timestamp())
    for path in ("/", "/index.html", "/format"):
        record_page_visit(path, connect=connect, sql_lock=lock, now=first)
    record_page_visit("/format", connect=connect, sql_lock=lock, now=second)

    stats = get_page_visit_stats(connect=connect, sql_lock=lock, now=second, start_date="2026-09-24", end_date="2026-09-25")

    assert stats == {"total": 4, "today": 1, "last_7_days": 4, "last_30_days": 4,
                     "daily_counts": {"2026-09-24": 3, "2026-09-25": 1}}


@pytest.mark.parametrize("path", ["/admin", "/admin/growth", "/api/upload", "/assets/site.js", "/format?identity=1", None, 1])
def test_visits_reject_non_public_paths_without_incrementing(visit_store, path):
    connect, lock = visit_store
    now = int(datetime(2026, 9, 24, 12).timestamp())
    with pytest.raises(ValueError):
        record_page_visit(path, connect=connect, sql_lock=lock, now=now)
    assert get_page_visit_stats(connect=connect, sql_lock=lock, now=now, start_date="2026-09-24", end_date="2026-09-24")["total"] == 0


@pytest.mark.parametrize("body,content_type,origin_allowed,status,code", [
    (b'{"path":"/format"}', "application/json", False, 403, "ORIGIN_INVALID"),
    (b'{"path":"/format"}', "text/plain", True, 415, "CONTENT_TYPE_INVALID"),
    (b"{", "application/json", True, 400, "JSON_INVALID"),
    (b"[]", "application/json", True, 400, "JSON_INVALID"),
    (b"{}", "application/json", True, 400, "PAGE_PATH_INVALID"),
    (b'{"path":"/admin/growth"}', "application/json", True, 400, "PAGE_PATH_INVALID"),
])
def test_visit_route_errors_do_not_record_or_use_query_params(visit_store, body, content_type, origin_allowed, status, code):
    connect, lock = visit_store
    handler = VisitHandler(body, content_type=content_type)
    now = int(datetime(2026, 9, 24, 12).timestamp())

    handle_page_visit(handler, origin_allowed=lambda _headers: origin_allowed, connect=connect, sql_lock=lock, now_func=lambda: now)

    assert handler.responses == [(status, {"code": code})]
    assert get_page_visit_stats(connect=connect, sql_lock=lock, now=now, start_date="2026-09-24", end_date="2026-09-24")["total"] == 0


def test_visit_storage_failure_is_reported_and_logged(caplog):
    def broken_connect():
        raise sqlite3.OperationalError("isolated database unavailable")

    handler = VisitHandler()
    handle_page_visit(handler, origin_allowed=lambda _headers: True, connect=broken_connect,
                      sql_lock=threading.Lock(), now_func=lambda: 0)

    assert handler.responses == [(503, {"code": "VISIT_STATS_UNAVAILABLE"})]
    assert any(
        getattr(record, "event", "") == "web.page_visit.record.failed"
        and getattr(record, "exception_chain", "") == "OperationalError"
        and record.exc_info is False
        for record in caplog.records
    )


def test_visit_body_read_failure_is_reported_before_storage(visit_store):
    class BrokenStream:
        def read(self, _size):
            raise OSError("isolated stream failure")

    connect, lock = visit_store
    handler = VisitHandler()
    handler.rfile = BrokenStream()

    handle_page_visit(handler, origin_allowed=lambda _headers: True, connect=connect, sql_lock=lock, now_func=lambda: 0)

    assert handler.responses == [(400, {"code": "BODY_READ_FAILED"})]
