"""Read-only WPS administrator views and permanent retirement of account mutations."""
from __future__ import annotations

import sqlite3
import threading
from types import SimpleNamespace

import pytest

from docxtool.wps_server import admin, database, service
from docxtool.wps_server import admin_routes

MACHINE = "DCT-1234-ABCD-5678-90EF"


def _seed(tmp_path):
    path = tmp_path / "wps-admin-historical.db"
    lock = threading.Lock()
    def connect():
        return database.connect(path)
    database.initialize_database(connect, lock)
    with sqlite3.connect(str(path)) as conn:
        conn.execute(
            """INSERT INTO wps_users
               (id,username,username_norm,password_hash,status,created_at,updated_at)
               VALUES ('u_hist','Historical','historical','hash','active',1,1)"""
        )
        conn.execute(
            """INSERT INTO wps_devices
               (id,user_id,fingerprint_hash,machine_code,device_name,platform,
                app_version,status,created_at,last_seen_at)
               VALUES ('d_hist','u_hist','oldfp','DCT-AAAA-BBBB-CCCC-DDDD','Old PC','windows',
                       '6.0.42','active',1,1)"""
        )
    return path, connect, lock


def test_machine_registry_is_current_owner_not_historical_login(tmp_path):
    path, connect, lock = _seed(tmp_path)
    assert admin.overview(connect_func=connect, sql_lock=lock, now=1000)["users"] == 0
    assert admin.list_machine_registry(connect_func=connect, sql_lock=lock)["total"] == 0
    assert admin.list_users(connect_func=connect, sql_lock=lock, now=1000)["total"] == 1
    service.identify_machine(
        {"machine_code": MACHINE, "device_name": "New PC", "platform": "windows",
         "app_version": "6.0.48"},
        connect_func=connect, sql_lock=lock, now_func=lambda: 1000,
    )
    summary = admin.overview(connect_func=connect, sql_lock=lock, now=1000)
    assert summary["users"] == 1
    assert summary["online_devices"] == 1
    assert admin.list_machine_registry(connect_func=connect, sql_lock=lock)["rows"][0]["machine_code"] == MACHINE
    # Historical account count stays read-only and does not become a machine.
    assert admin.list_users(connect_func=connect, sql_lock=lock, now=1000)["total"] == 1
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT status FROM wps_users WHERE id='u_hist'").fetchone()[0] == "active"


def test_current_wps_metrics_and_trend_exclude_historical_account_requests(tmp_path):
    path, connect, lock = _seed(tmp_path)
    with sqlite3.connect(str(path)) as conn:
        conn.executemany(
            """INSERT INTO wps_format_requests
               (request_id,user_id,device_id,command,status,config_version,requested_at,
                finished_at,duration_ms,paragraph_count,error_code,app_version,document_name)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                ("legacy-success", "u_hist", "d_hist", "apply", "success", "old",
                 1000, 1200, 2000, 12, "", "6.0.42", "legacy.docx"),
                ("legacy-pending", "u_hist", "d_hist", "apply", "authorized", "old",
                 1000, 0, 0, None, "", "6.0.42", "pending.docx"),
            ],
        )
        conn.executemany(
            """INSERT INTO wps_machine_format_requests
               (request_id,machine_code,command,status,requested_at,finished_at,
                duration_ms,paragraph_count,document_name,app_version,error_code)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            [
                ("current-success", MACHINE, "apply", "success", 1000, 1500,
                 500, 6, "current.docx", "8.0.5", ""),
                ("current-failed", MACHINE, "apply", "failed", 1000, 1700,
                 700, 2, "failed.docx", "8.0.5", "FORMAT_FAILED"),
            ],
        )

    summary = admin.overview(connect_func=connect, sql_lock=lock, now=1000)
    assert summary["requests"] == 2
    assert summary["success"] == 1
    assert summary["failed"] == 1
    assert summary["today_requests"] == 2
    assert summary["today_success"] == 1
    assert summary["today_failed"] == 1
    assert summary["average_duration_ms"] == 600
    assert summary["historical_pending"] == 1

    trend = admin.overview_trend(connect_func=connect, sql_lock=lock, now=1000, days=1)
    assert trend == [{
        "date": "1970-01-01", "total": 2, "success": 1, "failed": 1,
    }]

    all_rows = admin.list_format_requests(connect_func=connect, sql_lock=lock)
    current_rows = admin.list_format_requests(
        connect_func=connect, sql_lock=lock, source="current",
    )
    legacy_rows = admin.list_format_requests(
        connect_func=connect, sql_lock=lock, source="legacy",
    )
    assert all_rows["total"] == 4
    assert current_rows["total"] == 2
    assert legacy_rows["total"] == 2
    assert {row["record_source"] for row in current_rows["rows"]} == {"current"}
    assert {row["record_source"] for row in legacy_rows["rows"]} == {"legacy"}

    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM wps_format_requests").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM wps_machine_format_requests").fetchone()[0] == 2


@pytest.mark.parametrize("name", (
    "set_user_status", "set_device_status", "reset_user_password",
    "send_notification", "delete_user",
))
def test_no_historical_admin_mutator_is_exported(name):
    assert not hasattr(admin, name)


@pytest.mark.parametrize("handler_name,identifier", (
    ("handle_user_status", "u_hist"),
    ("handle_device_status", "d_hist"),
    ("handle_user_password_reset", "u_hist"),
    ("handle_user_notification", "u_hist"),
    ("handle_user_delete", "u_hist"),
))
def test_retired_admin_handler_fails_closed_even_if_forced_enabled(
    tmp_path, handler_name, identifier,
):
    path, connect, lock = _seed(tmp_path)
    with sqlite3.connect(str(path)) as conn:
        before = conn.execute("SELECT * FROM wps_users").fetchall()
    class Handler:
        responses = []
        def _json_error(self, code, message, status):
            self.responses.append((code, status))
    handler = Handler()
    getattr(admin_routes, handler_name)(
        handler, SimpleNamespace(query=""), identifier,
        require_admin_post=lambda _parsed: True,
        request_params=lambda _parsed: pytest.fail("retired write parsed form"),
        wps_connect=connect, wps_lock=lock, now_func=lambda: 100,
        mutations_enabled=True,
    )
    assert handler.responses == [("WPS_ADMIN_MUTATIONS_DISABLED", 403)]
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT * FROM wps_users").fetchall() == before
        assert conn.execute("SELECT COUNT(*) FROM wps_admin_audit_logs").fetchone()[0] == 0


def test_historical_audit_table_is_preserved_and_queryable(tmp_path):
    _, connect, lock = _seed(tmp_path)
    result = admin.list_admin_audit_logs("u_hist", connect_func=connect, sql_lock=lock)
    assert result["total"] == 0 and result["rows"] == []


def test_wps_task_route_passes_source_filter_to_query(monkeypatch):
    captured = {}

    def fake_list_format_requests(**kwargs):
        captured.update(kwargs)
        return {"rows": [], "total": 0, "page": 1, "page_size": 20}

    monkeypatch.setattr(admin_routes, "list_format_requests", fake_list_format_requests)

    class Handler:
        response = None

        def _admin_csrf_token(self, _parsed):
            return "csrf"

        def _text(self, body, mime):
            self.response = (body, mime)

    handler = Handler()
    admin_routes.handle_tasks(
        handler,
        SimpleNamespace(query="source=legacy"),
        require_admin=lambda _parsed: True,
        wps_connect=None,
        wps_lock=None,
        csrf_input=lambda _token: "",
        render_page=lambda **_kwargs: "<main>tasks</main>",
        now_func=lambda: 1000,
    )

    assert captured["source"] == "legacy"
    assert handler.response == ("<main>tasks</main>", "text/html; charset=utf-8")
