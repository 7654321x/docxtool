"""Failure summaries keep independent receipts, access, and retention."""

from contextlib import closing
from datetime import datetime
import http.client
import json
import os
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from apps.wps.format_result_outbox import FormatDiagnosticOutbox, FormatResultOutbox
from apps.wps.public_api import PublicApiError, WpsPublicApi
from docxtool.web import app as server
from docxtool.wps_server.diagnostic_contract import MAX_BYTES, SCHEMA_VERSION, validate_diagnostic
from docxtool.wps_server.diagnostic_store import DiagnosticStore, RETENTION_SECONDS
from docxtool.wps_server.service import WpsServiceError


DIAGNOSTIC_PATH = "/wps-api/v1/machine/format-diagnostic"
ADMIN_PATH = "/admin/wps/tasks?view=diagnostics"
NOW = 1_796_613_120


def diagnostic(**overrides):
    return {
        "schema_version": SCHEMA_VERSION, "diagnostic_id": "a" * 32,
        "request_id": "pane-test-failed", "machine_code": "DCT-1234-ABCD-5678-90EF",
        "command": "apply", "outcome": "failed", "stage": "import", "app_version": "8.0.12",
        "platform": "win32", "duration_ms": 250, "finished_at": NOW - 1,
        "error_code": "WPS_FORMAT_IMPORT_FAILED", "error_type": "BadZipFile",
        **overrides,
    }


@pytest.fixture
def http_server(tmp_path, monkeypatch):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    for name, value in {
        "LOG_DIR": log_dir, "_DB_PATH": tmp_path / "stats.db", "_WPS_DB_PATH": tmp_path / "wps.db",
        "ADMIN_TOKEN": "synthetic-admin", "PRODUCTION_MODE": True, "PROXY_SECRET": "synthetic-gateway",
        "BIND_HOST": "127.0.0.1",
        "_now_unix": lambda: NOW, "MIN_FREE_DISK_BYTES": 0,
    }.items():
        monkeypatch.setattr(server, name, value)
    server._sql_init()
    with server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as httpd:
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        try:
            yield httpd.server_port, log_dir
        finally:
            httpd.shutdown()
            worker.join(timeout=5)


def request(port, path, *, body=None, gateway=True, headers=None):
    request_headers = dict(headers or {})
    if gateway:
        request_headers["X-Proxy-Secret"] = "synthetic-gateway"
    if body is not None:
        request_headers["Content-Type"] = "application/json"
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
        conn.request("POST" if body is not None else "GET", path, body=body, headers=request_headers)
        reply = conn.getresponse()
        return reply.status, dict(reply.getheaders()), reply.read().decode("utf-8")


def test_gateway_body_limit_privacy_and_durable_ack(http_server, monkeypatch):
    port, log_dir = http_server
    calls = []
    monkeypatch.setattr(server, "_auth_rate_allow", lambda *args: calls.append(args) or (True, 0))
    payload = json.dumps(diagnostic())
    assert request(port, DIAGNOSTIC_PATH, body=payload, gateway=False)[0] == 403
    calls.clear()  # Existing gateway policy also rate-limits the origin-direct peer.
    assert request(port, DIAGNOSTIC_PATH, body=payload.ljust(MAX_BYTES + 1))[0] == 413
    assert calls == []

    for invalid in (diagnostic(document_name="private.docx"), diagnostic(error_type="D:/private.docx"),
                    diagnostic(wps_version="12.1 /user"), diagnostic(outcome="unknown")):
        code, _, body = request(port, DIAGNOSTIC_PATH, body=json.dumps(invalid))
        assert code == 400
        assert "private.docx" not in body and "/user" not in body
    assert not DiagnosticStore(log_dir).path.exists()
    assert calls == [("wps-machine-diagnostic-ip", "127.0.0.1", 600, 180)] * 4
    monkeypatch.setattr(server, "_auth_rate_allow", lambda *_: (False, 42))
    status, headers, _ = request(port, DIAGNOSTIC_PATH, body=payload)
    assert status == 429 and headers["Retry-After"] == "42"
    monkeypatch.setattr(server, "_auth_rate_allow", lambda *_: (True, 0))

    status, _, response = request(port, DIAGNOSTIC_PATH, body=payload.ljust(MAX_BYTES))
    assert status == 200
    assert json.loads(response)["data"] == {"diagnostic_id": "a" * 32, "recorded": True}
    # Exercise the actual client endpoint and envelope on an idempotent retry.
    api = WpsPublicApi(public_api_base_url=f"http://127.0.0.1:{port}")
    with pytest.raises(PublicApiError) as denied:
        api.report_machine_diagnostic(diagnostic())
    assert denied.value.status == 403
    assert request(port, DIAGNOSTIC_PATH, body=json.dumps(diagnostic(duration_ms=251)))[0] == 409
    monkeypatch.setattr(server, "PRODUCTION_MODE", False)
    assert api.report_machine_diagnostic(diagnostic()) == {"diagnostic_id": "a" * 32, "recorded": True}
    store = DiagnosticStore(log_dir)
    assert store.get("a" * 32) == dict(diagnostic(), received_at=NOW)
    assert len(store.page({}, 1)) == 1
    assert store.path == log_dir / "wps-errors" / "diagnostics.sqlite3"
    if os.name == "posix":
        assert store.path.stat().st_mode & 0o777 == 0o600
        assert store.path.parent.stat().st_mode & 0o777 == 0o700


def test_native_unknown_rollback_is_recorded_without_fabricating_host_replacement(http_server, monkeypatch):
    port, log_dir = http_server
    monkeypatch.setattr(server, "_auth_rate_allow", lambda *_: (True, 0))
    value = diagnostic(outcome="unknown", stage="rollback", error_code="WPS_TRANSACTION_RECOVERY_REQUIRED",
                       recovery="recovery_required", error_type="Error")
    assert validate_diagnostic(value) == value
    assert request(port, DIAGNOSTIC_PATH, body=json.dumps(value))[0] == 200
    assert DiagnosticStore(log_dir).get(value["diagnostic_id"]) == dict(value, received_at=NOW)
    with pytest.raises(ValueError, match="invalid unknown outcome stage"):
        validate_diagnostic(dict(value, error_code="WPS_NATIVE_READBACK_MISMATCH"))
    with pytest.raises(ValueError, match="invalid unknown outcome stage"):
        validate_diagnostic(dict(value, stage="prepare"))


def test_admin_details_filters_download_and_unknown_scope(http_server, monkeypatch):
    port, log_dir = http_server
    monkeypatch.setattr(server, "_auth_rate_allow", lambda *_: (True, 0))
    near = diagnostic(diagnostic_id="b" * 32, request_id="pane-waiting", outcome="unknown",
                      stage="host_replaced", error_code="WPS_HOST_OUTCOME_UNKNOWN", app_version="8.0.13")
    store = DiagnosticStore(log_dir)
    store.record(diagnostic(), now=NOW)
    store.record(near, now=NOW - 5 * 86_400)
    store.record(diagnostic(diagnostic_id="c" * 32, request_id="pane-busy",
                            stage="prepare", error_code="WPS_FORMAT_BUSY"), now=NOW)
    task = {key: diagnostic()[key] for key in (
        "request_id", "machine_code", "command", "finished_at", "duration_ms", "app_version", "error_code",
    )}
    task.update(status="failed", document_name="test.docx", paragraph_count=None)
    assert request(port, "/wps-api/v1/machine/format-result", body=json.dumps(task))[0] == 200

    download = ADMIN_PATH + f"&diagnostic_id={near['diagnostic_id']}"
    assert request(port, download)[0] in (303, 401, 403)
    status, headers, _ = request(port, "/admin?token=synthetic-admin")
    assert status == 303
    auth = {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}
    status, headers, page = request(port, ADMIN_PATH + "&outcome=unknown&stage=host_replaced&version=8.0.13",
                                    headers=auth)
    assert status == 200 and headers["Cache-Control"] == "no-store"
    assert "结果待确认" in page and "pane-waiting" in page and "pane-test-failed" not in page
    assert '<h1 id="admin-page-title">失败诊断</h1>' in page
    assert 'aria-labelledby="admin-page-title" tabindex="0"' in page
    assert "WPS PLUGIN" not in page and "段落数量与耗时诊断" not in page
    assert "命令已送达，未收到结果" in page
    date = datetime.fromtimestamp(NOW).date().isoformat()
    status, _, page = request(port, f"{ADMIN_PATH}&start_date={date}&end_date={date}", headers=auth)
    assert status == 200 and "pane-test-failed" in page and "pane-waiting" not in page
    assert '<td>8.0.12</td><td>失败</td><td>排版准备</td><td>已有排版事务占用</td>' in page
    status, headers, response = request(port, download, headers=auth)
    assert status == 200 and headers["Cache-Control"] == "no-store"
    assert headers["Content-Disposition"].startswith("attachment;")
    assert json.loads(response) == dict(near, received_at=NOW - 5 * 86_400)
    status, headers, page = request(port, "/admin/wps/tasks?request_id=pane-test-failed&drawer=1", headers=auth)
    assert status == 200 and headers["Cache-Control"] == "no-store"
    assert "失败诊断" in page and "BadZipFile" in page
    assert "未记录" not in page and "事务状态" not in page and "WPS 版本" not in page
    assert request(port, "/admin/wps/tasks?request_id=pane-waiting", headers=auth)[0] == 404


def test_offline_queue_survives_restart_lost_ack_and_independent_terminal_pending(tmp_path):
    now = [NOW]
    store = DiagnosticStore(tmp_path)

    class Api:
        action = "offline"

        def __init__(self):
            self.sent = []

        def report_machine_diagnostic(self, report):
            self.sent.append(report)
            if self.action == "offline":
                raise PublicApiError("WPS_PUBLIC_SERVER_UNAVAILABLE", "offline", network=True)
            if self.action == "old_gateway":
                raise PublicApiError("WPS_PUBLIC_RESPONSE_INVALID", "old gateway", 404)
            ack = store.record(report, now=now[0])
            if self.action == "lost_ack":
                return {}
            if self.action == "invalid_envelope":
                raise PublicApiError("WPS_PUBLIC_RESPONSE_INVALID", "partial response", 200)
            return ack

    api = Api()
    db_path = tmp_path / "format_result_outbox.db"
    FormatResultOutbox(db_path, api).enqueue({"request_id": "pane-test-failed", "status": "failed"})
    outbox = FormatDiagnosticOutbox(db_path, api, now_func=lambda: now[0])
    outbox.enqueue(diagnostic())
    outbox.flush()
    assert store.get("a" * 32) is None
    now[0] += 29
    outbox = FormatDiagnosticOutbox(db_path, api, now_func=lambda: now[0])
    outbox.flush()
    assert len(api.sent) == 1
    now[0] += 1
    api.action = "old_gateway"
    outbox.flush()
    now[0] += 60
    api.action = "lost_ack"
    outbox.flush()
    assert len(store.page({}, 1)) == 1
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT attempt_count FROM pending_diagnostics").fetchone() == (3,)
    now[0] += 120
    api.action = "invalid_envelope"
    outbox.flush()
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT attempt_count FROM pending_diagnostics").fetchone() == (4,)
    now[0] += 240
    api.action = "online"
    FormatDiagnosticOutbox(db_path, api, now_func=lambda: now[0]).flush()
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT count(*) FROM pending_diagnostics").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM pending_results").fetchone() == (1,)
    assert api.sent == [diagnostic()] * 5
    assert len(store.page({}, 1)) == 1


def test_protocol_rejection_is_retained_and_does_not_starve_new_reports(tmp_path):
    sent = []

    class Api:
        def report_machine_diagnostic(self, report):
            identifier = report["diagnostic_id"]
            sent.append(identifier)
            if identifier == "a" * 32:
                raise PublicApiError("WPS_TASK_INVALID", "invalid payload", 400)
            return {"diagnostic_id": identifier, "recorded": True}

    path = tmp_path / "format_result_outbox.db"
    outbox = FormatDiagnosticOutbox(path, Api(), now_func=lambda: NOW)
    outbox.enqueue(diagnostic())
    outbox.enqueue(diagnostic(diagnostic_id="b" * 32))
    outbox.flush()
    FormatDiagnosticOutbox(path, Api(), now_func=lambda: NOW + 365 * 86_400).flush()
    assert sent == ["a" * 32, "b" * 32]
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT diagnostic_id, next_attempt_at, last_error_status FROM pending_diagnostics").fetchall() == [
            ("a" * 32, -1, 400),
        ]


def test_retention_is_opt_in_and_scoped_to_receipt_age(http_server, monkeypatch):
    _, log_dir = http_server
    store = DiagnosticStore(log_dir)
    old = diagnostic(finished_at=NOW - RETENTION_SECONDS - 1)
    keep = diagnostic(diagnostic_id="b" * 32, finished_at=1)
    store.record(old, now=NOW - RETENTION_SECONDS - 1)
    store.record(keep, now=NOW - RETENTION_SECONDS)
    previous_log = log_dir / "previous.log"
    previous_log.write_text("historical runtime log", encoding="utf-8")
    callbacks = []
    monkeypatch.setattr(server, "_maintenance_cleaner_loop", lambda *_, **kwargs: callbacks.append(kwargs))
    monkeypatch.delenv("WPS_DIAGNOSTICS_PRUNE_ENABLED", raising=False)
    server._cleaner_loop()
    assert callbacks == [{}] and store.get(old["diagnostic_id"]) is not None
    monkeypatch.setenv("WPS_DIAGNOSTICS_PRUNE_ENABLED", "true")
    monkeypatch.setattr(server, "time", SimpleNamespace(time=lambda: NOW))
    server._cleaner_loop()
    callbacks[1]["diagnosis_maintenance"]()
    assert store.get(old["diagnostic_id"]) is None
    assert store.get(keep["diagnostic_id"]) is not None
    assert previous_log.read_text(encoding="utf-8") == "historical runtime log"
    assert (log_dir.parent / "wps.db").is_file()


def test_storage_capacity_returns_retryable_error_but_existing_receipt_survives(tmp_path):
    store = DiagnosticStore(tmp_path)
    store.record(diagnostic(), now=NOW)
    constrained = DiagnosticStore(tmp_path, min_free_bytes=2**64)
    assert constrained.record(diagnostic(), now=NOW + 1)["recorded"]
    with pytest.raises(WpsServiceError) as exc:
        constrained.record(diagnostic(diagnostic_id="b" * 32), now=NOW + 1)
    assert exc.value.status == 503
    assert store.get("b" * 32) is None
