"""Current machine-mode result reporting keeps old records and supports retries."""
import sqlite3
import threading

import pytest

from apps.wps.format_result_outbox import FormatResultOutbox
from apps.wps.public_api import PublicApiError, WpsPublicApi
from apps.wps.control.server import WpsControlApplication
from apps.wps.machine_identity_runtime import MachineIdentityRuntime
from docxtool.web import app as server
from docxtool.wps_server import database
from docxtool.wps_server.admin import format_request_detail, list_format_requests, overview, overview_trend
from docxtool.wps_server.service import WpsServiceError, record_machine_format


def sample():
    return {"request_id": "pane-abc-123", "machine_code": "DCT-1234-ABCD-5678-90EF",
            "command": "apply", "status": "success", "finished_at": 1000,
            "duration_ms": 1250, "paragraph_count": 4, "document_name": "report.docx",
            "app_version": "7.0.1", "error_code": ""}


def test_current_results_are_idempotent_and_visible_to_admin(tmp_path):
    path = tmp_path / "server.db"
    def connect():
        return database.connect(path)
    lock = threading.RLock()
    database.initialize_database(connect, lock)
    with connect() as conn:
        conn.execute("INSERT INTO wps_users (id,username,username_norm,password_hash,status,created_at,updated_at) VALUES ('u','u','u','x','active',1,1)")
        conn.execute("INSERT INTO wps_devices (id,user_id,fingerprint_hash,machine_code,device_name,platform,app_version,status,created_at,last_seen_at) VALUES ('d','u','f','DCT-AAAA-BBBB-CCCC-DDDD','old','windows','1','active',1,1)")
        conn.execute("INSERT INTO wps_format_requests (request_id,user_id,device_id,command,status,config_version,requested_at) VALUES ('old','u','d','apply','success','1',1)")
    for _ in range(2):
        assert record_machine_format(sample(), connect_func=connect, sql_lock=lock, now_func=lambda: 1000)["recorded"]
    result = list_format_requests(connect_func=connect, sql_lock=lock)
    assert result["total"] == 2
    assert {row["request_id"] for row in result["rows"]} == {"old", "pane-abc-123"}
    assert format_request_detail("pane-abc-123", connect_func=connect, sql_lock=lock)["paragraph_count"] == 4
    assert overview(connect_func=connect, sql_lock=lock, now=1000)["requests"] == 1  # current machine-code tasks only
    assert sum(row["total"] for row in overview_trend(connect_func=connect, sql_lock=lock, now=1000)) == 1  # legacy account task remains outside current trend
    conflicting = {**sample(), "status": "failed"}
    with pytest.raises(WpsServiceError, match="WPS_TASK_CONFLICT"):
        record_machine_format(conflicting, connect_func=connect, sql_lock=lock, now_func=lambda: 1000)
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM wps_format_requests").fetchone()[0] == 1


def test_queue_survives_restart_and_retries(tmp_path):
    class Api:
        offline = True
        calls = []
        def report_machine_format(self, value):
            self.calls.append(value)
            if self.offline:
                raise OSError("offline")
            return {"request_id": value["request_id"], "recorded": True}
    api = Api()
    path = tmp_path / "outbox.db"
    now = [1000]
    first = FormatResultOutbox(path, api, now_func=lambda: now[0])
    first.enqueue(sample())
    first.flush()
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT count(*) FROM pending_results").fetchone()[0] == 1
    api.offline = False
    now[0] += 30
    FormatResultOutbox(path, api, now_func=lambda: now[0]).flush()
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT count(*) FROM pending_results").fetchone()[0] == 0
    assert len(api.calls) == 2


def test_outbox_persists_long_backoff_for_permanent_errors_and_retries_forever(tmp_path):
    now = [1000]

    class Api:
        calls = 0
        def report_machine_format(self, _value):
            self.calls += 1
            raise PublicApiError("WPS_CLIENT_INVALID", "invalid client payload", 400)

    api = Api()
    path = tmp_path / "permanent-error.db"
    outbox = FormatResultOutbox(path, api, now_func=lambda: now[0])
    outbox.enqueue(sample())
    outbox.flush()

    with sqlite3.connect(str(path)) as conn:
        row = conn.execute(
            "SELECT attempt_count,next_attempt_at,last_error_code,last_error_status,last_error_class FROM pending_results"
        ).fetchone()
    assert row == (1, 1900, "WPS_CLIENT_INVALID", 400, "PublicApiError")
    outbox.flush()
    assert api.calls == 1
    now[0] = 1899
    outbox.flush()
    assert api.calls == 1
    now[0] = 1900
    outbox.flush()
    assert api.calls == 2
    with sqlite3.connect(str(path)) as conn:
        row = conn.execute("SELECT attempt_count,next_attempt_at FROM pending_results").fetchone()
    assert row == (2, 3700)


def test_outbox_additively_migrates_existing_pending_rows(tmp_path):
    path = tmp_path / "legacy-outbox.db"
    with sqlite3.connect(str(path)) as conn:
        conn.execute("CREATE TABLE pending_results(request_id TEXT PRIMARY KEY,payload TEXT NOT NULL)")
        conn.execute(
            "INSERT INTO pending_results(request_id,payload) VALUES(?,?)",
            ("pane-abc-123", __import__("json").dumps(sample())),
        )
    class Api:
        def report_machine_format(self, value):
            return {"request_id": value["request_id"], "recorded": True}
    outbox = FormatResultOutbox(path, Api(), now_func=lambda: 1000)
    with sqlite3.connect(str(path)) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(pending_results)")}
        assert {"attempt_count", "next_attempt_at", "last_error_code", "last_error_status", "last_error_class", "last_error_at"} <= columns
        assert conn.execute("SELECT count(*) FROM pending_results").fetchone()[0] == 1
    outbox.flush()
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT count(*) FROM pending_results").fetchone()[0] == 0


def test_running_worker_sends_new_records_without_user_action(tmp_path):
    delivered = threading.Event()
    class Api:
        def report_machine_format(self, value):
            delivered.set()
            return {"request_id": value["request_id"], "recorded": True}
    outbox = FormatResultOutbox(tmp_path / "outbox.db", Api())
    outbox.start()
    try:
        outbox.enqueue(sample())
        assert delivered.wait(5)
    finally:
        outbox.stop()


def test_v10_migration_preserves_legacy_tasks_and_rolls_back_on_failure(tmp_path, monkeypatch):
    path = tmp_path / "migration.db"
    def connect():
        return database.connect(path)
    lock = threading.RLock()
    database.initialize_database(connect, lock)
    with connect() as conn:
        conn.execute("INSERT INTO wps_users (id,username,username_norm,password_hash,status,created_at,updated_at) VALUES ('u','u','u','x','active',1,1)")
        conn.execute("INSERT INTO wps_devices (id,user_id,fingerprint_hash,machine_code,device_name,platform,app_version,status,created_at,last_seen_at) VALUES ('d','u','f','DCT-AAAA-BBBB-CCCC-DDDD','old','windows','1','active',1,1)")
        conn.execute("INSERT INTO wps_format_requests (request_id,user_id,device_id,command,status,config_version,requested_at) VALUES ('old','u','d','apply','success','1',1)")
        conn.execute("DROP TABLE wps_machine_format_requests")
        conn.execute("PRAGMA user_version=10")
    original = database._migrate_v10_to_v11
    def fail(conn):
        original(conn)
        raise RuntimeError("forced failure")
    monkeypatch.setattr(database, "_migrate_v10_to_v11", fail)
    with pytest.raises(RuntimeError, match="forced failure"):
        database.initialize_database(connect, lock)
    with connect() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 10
        assert conn.execute("SELECT count(*) FROM wps_format_requests").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name='wps_machine_format_requests'").fetchone()[0] == 0
    monkeypatch.setattr(database, "_migrate_v10_to_v11", original)
    database.initialize_database(connect, lock)
    with connect() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 11
        assert conn.execute("SELECT count(*) FROM wps_format_requests").fetchone()[0] == 1


def test_public_report_route(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_WPS_DB_PATH", tmp_path / "wps.db")
    monkeypatch.setattr(server, "_now_unix", lambda: 1000)
    monkeypatch.setattr(server, "_auth_rate_allow", lambda *_: (True, 0))
    database.initialize_database(server._wps_sql, server._WPS_SQL_LOCK)
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        api = WpsPublicApi(public_api_base_url=f"http://127.0.0.1:{httpd.server_address[1]}")
        assert api.report_machine_format(sample()) == {"request_id": "pane-abc-123", "recorded": True}
        monkeypatch.setattr("apps.wps.platform_paths.wps_data_root", lambda: tmp_path)
        runtime = MachineIdentityRuntime({"machine_code": sample()["machine_code"], "recorded": True}, api)
        runtime.report_format_result({"request_id": "pane-second", "command": "paper_apply",
                                      "request_status": "FAIL", "error_code": "WPS_RELAY_FAILED",
                                      "duration_ms": 100, "document_name": "paper.docx"})
        runtime._result_outbox().flush()
        rows = list_format_requests(connect_func=server._wps_sql, sql_lock=server._WPS_SQL_LOCK)["rows"]
        assert {row["request_id"] for row in rows} == {"pane-abc-123", "pane-second"}
        assert next(row for row in rows if row["request_id"] == "pane-second")["status"] == "failed"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_terminal_state_is_queued_once_and_preserves_local_success(tmp_path, monkeypatch):
    class Api:
        def report_machine_format(self, value):
            raise OSError("offline")
    monkeypatch.setattr("apps.wps.platform_paths.wps_data_root", lambda: tmp_path)
    runtime = MachineIdentityRuntime({"machine_code": sample()["machine_code"], "recorded": True}, Api())
    application = WpsControlApplication(tmp_path, "test", machine_runtime=runtime)
    application._authorized_requests["pane-abc-123"] = {"command": "apply", "state": "executing"}
    completed = {"active_request": {"request_id": "pane-abc-123", "command": "apply",
                                    "request_status": "PASS", "duration_ms": 100,
                                    "document_name": "report.docx", "paragraph_count": 4}}
    application._complete_local_request(completed)
    application._complete_local_request(completed)
    with sqlite3.connect(str(tmp_path / "format_result_outbox.db")) as conn:
        assert conn.execute("SELECT count(*) FROM pending_results").fetchone()[0] == 1
    assert "pane-abc-123" not in application._authorized_requests
    assert completed["active_request"]["request_status"] == "PASS"


def test_local_queue_write_failure_is_logged_without_changing_the_format_result(tmp_path, caplog):
    class Runtime:
        def relay_document(self, document, kind):
            return document
        def report_format_result(self, result):
            raise OSError("disk unavailable")
    application = WpsControlApplication(tmp_path, "test", machine_runtime=Runtime())
    application._authorized_requests["pane-abc-123"] = {"command": "apply", "state": "executing"}
    state = {"message": "排版完成", "active_request": {"request_id": "pane-abc-123",
             "command": "apply", "request_status": "PASS"}}
    application._complete_local_request(state)
    assert state["active_request"]["request_status"] == "PASS"
    assert state["message"] == "排版完成"
    assert "format.result.queue.failed" in caplog.text
    assert "pane-abc-123" in application._authorized_requests


def test_diagnostic_write_failure_preserves_paper_terminal_result(tmp_path):
    reports = []

    class Runtime:
        def report_failure_diagnostic(self, result, evidence, identifier):
            raise OSError("local diagnostic queue unavailable")

        def report_format_result(self, result):
            reports.append(result)

    application = WpsControlApplication(tmp_path, "test", machine_runtime=Runtime())
    request_id = "pane-paper-failure"
    application._authorized_requests[request_id] = {"command": "paper_apply", "state": "executing"}
    result = {"request_id": request_id, "command": "paper_apply", "request_status": "FAIL",
              "error_code": "PAPER_RENDER_FAILED"}
    state = {"message": "论文排版失败", "active_request": result}
    application._complete_local_request(state)

    assert reports == [result]
    assert request_id not in application._authorized_requests
    assert state["message"] == "论文排版失败"
