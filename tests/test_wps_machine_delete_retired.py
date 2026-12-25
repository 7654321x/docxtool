"""Regression: retired WPS admin delete never mutates FK-linked historical rows."""
from __future__ import annotations

import sqlite3
import threading
from types import SimpleNamespace

import pytest

from docxtool.wps_server import database
from docxtool.wps_server import admin
from docxtool.wps_server.admin_routes import handle_user_delete

MACHINE = "DCT-1234-ABCD-5678-90EF"


def test_f03_retired_delete_preserves_all_historical_fk_rows(tmp_path):
    path = tmp_path / "wps-f03.db"
    lock = threading.Lock()

    def connect():
        return database.connect(path)

    database.initialize_database(connect, lock)
    tables = (
        "wps_users", "wps_devices", "wps_sessions", "wps_format_requests",
        "wps_notifications", "wps_device_credentials",
        "wps_device_credential_audit", "wps_admin_audit_logs",
    )
    with sqlite3.connect(str(path)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            """INSERT INTO wps_users
               (id,username,username_norm,password_hash,status,created_at,updated_at)
               VALUES ('historical','Historical','historical','oldhash','active',1,1)"""
        )
        conn.execute(
            """INSERT INTO wps_devices
               (id,user_id,fingerprint_hash,machine_code,device_name,platform,app_version,
                status,created_at,last_seen_at)
               VALUES ('device','historical','oldfp',?,'Old PC','windows','6.0.45',
                       'active',1,1)""",
            (MACHINE,),
        )
        conn.execute(
            """INSERT INTO wps_sessions
               (session_hash,user_id,device_id,created_at,last_seen_at,expires_at)
               VALUES ('sessionhash','historical','device',1,1,1000)"""
        )
        conn.execute(
            """INSERT INTO wps_format_requests
               (request_id,user_id,device_id,command,status,config_version,requested_at)
               VALUES ('request-historical','historical','device','apply','success','cfg',2)"""
        )
        conn.execute(
            """INSERT INTO wps_notifications
               (notification_id,user_id,title,body,level,created_at)
               VALUES ('wnot_historical','historical','title','body','info',2)"""
        )
        conn.execute(
            """INSERT INTO wps_device_credentials
               (credential_hash,user_id,device_id,machine_code,created_at)
               VALUES ('historical-hash','historical','device',?,2)""",
            (MACHINE,),
        )
        conn.execute(
            """INSERT INTO wps_device_credential_audit
               (event_id,user_id,device_id,event,created_at)
               VALUES ('event-historical','historical','device','registered',2)"""
        )
        before = {table: conn.execute("SELECT * FROM " + table).fetchall()
                  for table in tables}
        conn.commit()

    # There is no executable historical hard-delete implementation to revive.
    assert not hasattr(admin, "delete_user")

    class Handler:
        def __init__(self):
            self.responses = []

        def _json_error(self, code, message, status):
            self.responses.append((code, status))

    handler = Handler()
    handle_user_delete(
        handler, SimpleNamespace(query=""), "historical",
        require_admin_post=lambda _parsed: True,
        request_params=lambda _parsed: pytest.fail("retired delete parsed POST data"),
        wps_connect=connect, wps_lock=lock, now_func=lambda: 100,
        mutations_enabled=True,
    )
    assert handler.responses == [("WPS_ADMIN_MUTATIONS_DISABLED", 403)]

    with sqlite3.connect(str(path)) as conn:
        after = {table: conn.execute("SELECT * FROM " + table).fetchall()
                 for table in tables}
        assert after == before
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
