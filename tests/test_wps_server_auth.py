"""Retired WPS public account and credential APIs must remain unreachable."""
from __future__ import annotations
import sqlite3
import threading
import pytest
from docxtool.wps_server import database, service
from docxtool.wps_server.route_handlers import handle_wps_action

RETIRED_ACTIONS = (
    "auth_register", "auth_login", "auth_me", "auth_logout",
    "device_session", "device_credential_bind", "device_credential_rotate",
    "device_credential_revoke", "heartbeat", "notifications_read",
    "format_authorize", "format_result",
)
RETIRED_FUNCTIONS = (
    "register_user", "login_user", "create_device_session", "logout_user",
    "bind_device_credential", "rotate_device_credential", "revoke_device_credential",
    "heartbeat", "authorize_format", "record_format_result",
    "acknowledge_notifications", "list_pending_notifications",
)

class Handler:
    headers = {}
    client_address = ("127.0.0.1", 9090)
    def __init__(self):
        self.responses = []
    def _json(self, data, status):
        self.responses.append((status, data))

@pytest.mark.parametrize("name", RETIRED_FUNCTIONS)
def test_old_service_function_is_absent(name):
    assert not hasattr(service, name)

@pytest.mark.parametrize("action", RETIRED_ACTIONS)
def test_legacy_api_returns_410_without_opening_database(action):
    handler = Handler()
    def prohibited():
        pytest.fail("retired route opened historical database")
    handle_wps_action(
        handler, action, connect_func=prohibited,
        sql_lock=threading.Lock(), format_profile={},
        now_func=lambda: 1000,
        client_ip_func=lambda *_: "127.0.0.1",
        rate_allow=lambda *_: (True, 0),
    )
    assert handler.responses[0][0] == 410
    assert handler.responses[0][1]["error"]["code"] == "WPS_ACCOUNT_MODE_RETIRED"

def test_machine_registration_preserves_historical_user_and_no_session(tmp_path):
    path = tmp_path / "retired-auth.db"
    def connect():
        return database.connect(path)
    lock = threading.Lock()
    database.initialize_database(connect, lock)
    with sqlite3.connect(str(path)) as conn:
        conn.execute(
            """INSERT INTO wps_users
               (id,username,username_norm,password_hash,status,created_at,updated_at)
               VALUES ('u_old','Old','old','hash','active',1,1)"""
        )
        before = conn.execute("SELECT * FROM wps_users").fetchall()
    assert service.identify_machine(
        {"machine_code": "DCT-1234-ABCD-5678-90EF", "device_name": "New",
         "platform": "windows", "app_version": "6.0.48"},
        connect_func=connect, sql_lock=lock, now_func=lambda: 1000,
    )["recorded"] is True
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT * FROM wps_users").fetchall() == before
        for table in ("wps_devices", "wps_sessions", "wps_format_requests", "wps_notifications"):
            assert conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0
