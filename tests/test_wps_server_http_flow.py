import http.client
import json
import logging
import re
import threading
from urllib.parse import urlencode

from docxtool.web import app as server
from docxtool.wps_server import database
from docxtool.wps_server.admin import overview
from docxtool.wps_server.relay_contract import SUMMARY_CAPABILITY, SUMMARY_SCHEMA
from apps.wps.public_api import WpsPublicApi
from apps.wps.recognition_relay import relay_recognition
from apps.paper.service import PaperService
from apps.paper.templates import load_template
from docx import Document
from docxtool.application.official_document import recognize_official_document


def _seed_historical_user(connect, *, user_id: str, device_id: str, username: str) -> dict:
    """Seed an immutable historical fixture without resurrecting account APIs."""
    with connect() as conn:
        conn.execute(
            """INSERT INTO wps_users
               (id,username,username_norm,password_hash,status,created_at,updated_at)
               VALUES (?,?,?,?, 'active',1,1)""",
            (user_id, username, username.lower(), "historical-hash"),
        )
        conn.execute(
            """INSERT INTO wps_devices
               (id,user_id,fingerprint_hash,machine_code,device_name,platform,
                app_version,status,created_at,last_seen_at)
               VALUES (?,?,?,?, 'Legacy', 'windows','5.1','active',1,1)""",
            (device_id, user_id, "old-fingerprint", ""),
        )
        conn.execute(
            """INSERT INTO wps_sessions
               (session_hash,user_id,device_id,created_at,last_seen_at,expires_at)
               VALUES (?,?,?,1,1,1000)""",
            ("historical-" + user_id, user_id, device_id),
        )
    return {"user": {"id": user_id}, "device": {"id": device_id}}


def test_wps_public_http_flow_keeps_compat_accounts_out_of_device_identity_stats(tmp_path, monkeypatch, caplog):
    """End-to-end machine-only public API: no password login, no secret, no bearer."""
    caplog.set_level(logging.INFO, logger="docx_tool")
    database_path = tmp_path / "wps_plugin.db"
    monkeypatch.setattr(server, "_WPS_DB_PATH", database_path)
    monkeypatch.setattr(server, "_WPS_FORMAT_PROFILE", {"config_version": "config-http-1", "format_config": {"features": {}}})
    monkeypatch.setattr(server, "_now_unix", lambda: 1000)
    monkeypatch.setattr(server, "_auth_rate_allow", lambda *_args: (True, 0))
    database.initialize_database(server._wps_sql, server._WPS_SQL_LOCK)
    # Pre-existing account is intentionally present, but the machine registry
    # must not return it or merge its historical permissions and notifications.
    old = _seed_historical_user(server._wps_sql, user_id="user-http-old", device_id="device-http-old", username="HttpUser01")
    old_user_id = old["user"]["id"]
    old_device_id = old["device"]["id"]
    old_token = "expired-retired-token"
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = int(httpd.server_address[1])

    def request(path, payload=None, *, method="POST", token=""):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {}
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
        if token:
            headers["Authorization"] = "Bearer " + token
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        reply = json.loads(response.read().decode("utf-8"))
        status = response.status
        conn.close()
        return status, reply

    machine_code = "DCT-1234-ABCD-5678-90EF"
    identify_payload = {"machine_code": machine_code, "device_name": "HTTP 测试电脑",
                        "platform": "windows", "app_version": "6.0.45"}
    try:
        for route, payload in (
            ("/wps-api/v1/auth/register",
             {"username": "NewUser", "password": "Pass01", "device": {}}),
            ("/wps-api/v1/auth/login",
             {"username": "HttpUser01", "password": "Pass01", "device": {}}),
            ("/wps-api/v1/device/session", {**identify_payload, "device_secret": "A" * 43}),
            ("/wps-api/v1/heartbeat", {"device_id": old_device_id, "app_version": "6.0.45"}),
            ("/wps-api/v1/notifications/read", {"notification_ids": []}),
            ("/wps-api/v1/format/authorize", {"command": "apply", "request_id": "old"}),
            ("/wps-api/v1/format/result", {"status": "success", "request_id": "old"}),
            ("/wps-api/v1/auth/logout", {}),
        ):
            status, reply = request(route, payload, token=old_token)
            assert status == 410
            assert reply["ok"] is False
            assert reply["error"]["code"] == "WPS_ACCOUNT_MODE_RETIRED"

        status, reply = request("/wps-api/v1/auth/me", method="GET", token=old_token)
        assert status == 410 and reply["error"]["code"] == "WPS_ACCOUNT_MODE_RETIRED"

        status, identified = request("/wps-api/v1/device/identify", identify_payload)
        assert status == 200
        assert identified["data"] == {"machine_code": machine_code, "recorded": True,
                                      SUMMARY_CAPABILITY: SUMMARY_SCHEMA}
        assert "user" not in identified["data"]
        assert "session_token" not in identified["data"]
        assert old_user_id not in json.dumps(identified, ensure_ascii=False)
        assert old_device_id not in json.dumps(identified, ensure_ascii=False)

        client = WpsPublicApi(f"http://127.0.0.1:{port}")
        repeat = client.identify_machine({**identify_payload, "device_name": "New PC"})
        assert repeat == identified["data"]
        assert client.recognition_relay_schema == SUMMARY_SCHEMA
        status, rejected = request(
            "/wps-api/v1/device/identify", {**identify_payload, "device_secret": "A" * 43}
        )
        assert status == 400 and rejected["error"]["code"] == "MACHINE_IDENTIFY_METADATA_ONLY"

        relay = {"schema_version": "wps-recognition-relay-v1", "kind": "official",
                 "result": {"encoding": "gzip-base64", "content": "test-synthetic-relay-body"}}
        status, returned = request("/wps-api/v1/recognition/relay", relay)
        assert status == 200 and returned["data"] == relay
        assert client.relay_recognition(relay) == relay  # legacy client remains supported
        summary = {"schema_version": SUMMARY_SCHEMA, "kind": "official",
                   "nonce": "1" * 32, "paragraph_count": 792}
        assert client.relay_recognition(summary) == summary
        for invalid_summary in ({**summary, "paragraph_count": True}, {**summary, "nonce": "invalid"},
                                {**summary, "kind": "invalid"}, {**summary, "text": "unexpected"}):
            status, rejected = request("/wps-api/v1/recognition/relay", invalid_summary)
            assert status == 400 and rejected["error"]["code"] == "WPS_RELAY_INVALID"
        source = tmp_path / "synthetic-relay.docx"
        sample = Document()
        sample.add_paragraph("合成联调样本文字")
        sample.save(source)
        official = recognize_official_document(source).document
        paper = PaperService()._read_and_classify(source, load_template("science_general"))
        assert relay_recognition(official, "official", client) is official
        assert relay_recognition(paper, "paper", client) is paper
        status, invalid = request("/wps-api/v1/recognition/relay", {**relay, "kind": "invalid"})
        assert status == 400 and invalid["error"]["code"] == "WPS_RELAY_INVALID"
        assert "test-synthetic-relay-body" not in caplog.text
        assert "合成联调样本文字" not in caplog.text
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)

    with database.connect(database_path) as conn:
        assert conn.execute("SELECT id FROM wps_users").fetchone()[0] == old_user_id
        assert conn.execute("SELECT id FROM wps_devices").fetchone()[0] == old_device_id
        assert conn.execute("SELECT COUNT(*) FROM wps_sessions").fetchone()[0] == 1
        row = conn.execute(
            "SELECT machine_code,device_name,seen_count FROM wps_machine_registry"
        ).fetchone()
        assert tuple(row) == (machine_code, identify_payload["device_name"], 2)  # anonymous overwrite denied
        assert conn.execute("SELECT COUNT(*) FROM wps_format_requests").fetchone()[0] == 0

    summary = overview(connect_func=server._wps_sql, sql_lock=server._WPS_SQL_LOCK, now=1000)
    assert summary["users"] == 1
    assert summary["online_devices"] == 1
    assert summary["requests"] == 0
    assert "wps.machine.identify.start" in caplog.text
    assert "Pass01" not in caplog.text
    assert "device-key-http-001" not in caplog.text
    assert old_token not in caplog.text


def test_wps_admin_http_retired_account_mutations_preserve_existing_rows(tmp_path, monkeypatch):
    """Exercise the real Handler route from admin login through one gated WPS mutation."""
    web_database_path = tmp_path / "stats.db"
    wps_database_path = tmp_path / "wps_plugin.db"
    monkeypatch.setattr(server, "_DB_PATH", web_database_path)
    monkeypatch.setattr(server, "_WPS_DB_PATH", wps_database_path)
    monkeypatch.setattr(server, "ADMIN_TOKEN", "test-admin-token")
    server._sql_init()
    registered = _seed_historical_user(server._wps_sql, user_id="user-admin-old", device_id="device-admin-old", username="AdminHttp01")
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = int(httpd.server_address[1])

    def request(path, *, method="GET", form=None, headers=None):
        body = None
        request_headers = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            request_headers["Content-Type"] = "application/x-www-form-urlencoded"
            request_headers["Content-Length"] = str(len(body))
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(method, path, body=body, headers=request_headers)
        response = conn.getresponse()
        payload = response.read()
        result = (response.status, dict(response.getheaders()), payload)
        conn.close()
        return result

    user_id = registered["user"]["id"]
    try:
        status, headers, _body = request("/admin?token=test-admin-token")
        assert status == 303
        assert headers["Location"] == "/admin"
        cookie = headers["Set-Cookie"].split(";", 1)[0]

        status, _headers, page = request(
            f"/admin/wps/users/{user_id}?tab=manage",
            headers={"Cookie": cookie},
        )
        assert status == 200
        match = re.search(rb'name="csrf_token" value="([^"]+)"', page)
        assert match is not None
        csrf_token = match.group(1).decode("ascii")

        status, _headers, denied = request(
            f"/admin/wps/users/{user_id}/status",
            method="POST",
            form={"status": "disabled"},
            headers={"Cookie": cookie},
        )
        assert status == 403
        assert json.loads(denied.decode("utf-8"))["code"] == "CSRF_INVALID"

        status, headers, _body = request(
            f"/admin/wps/users/{user_id}/status",
            method="POST",
            form={"csrf_token": csrf_token, "status": "disabled"},
            headers={"Cookie": cookie},
        )
        assert status == 403
        assert json.loads(_body.decode("utf-8"))["code"] == "WPS_ADMIN_MUTATIONS_DISABLED"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)

    with database.connect(wps_database_path) as conn:
        assert conn.execute("SELECT status FROM wps_users WHERE id=?", (user_id,)).fetchone()[0] == "active"
        assert conn.execute("SELECT COUNT(*) FROM wps_sessions WHERE user_id=?", (user_id,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM wps_admin_audit_logs WHERE target_user_id=?", (user_id,)).fetchone()[0] == 0
