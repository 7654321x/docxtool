"""Old WPS format requests stay as immutable archive, not active authorizations."""
from __future__ import annotations
import sqlite3
import threading
from docxtool.wps_server import database, service

def test_retired_format_auth_and_result_operations_absent():
    for attr in ("authorize_format", "record_format_result", "heartbeat"):
        assert not hasattr(service, attr)

def test_anonymous_registration_does_not_change_historical_format_rows(tmp_path):
    path = tmp_path / "retired-format.db"
    def connect():
        return database.connect(path)
    lock = threading.Lock()
    database.initialize_database(connect, lock)
    with sqlite3.connect(str(path)) as conn:
        conn.execute("""INSERT INTO wps_users
            (id,username,username_norm,password_hash,status,created_at,updated_at)
            VALUES ('u','Old','old','oldhash','active',1,1)""")
        conn.execute("""INSERT INTO wps_devices
            (id,user_id,fingerprint_hash,device_name,platform,app_version,
             status,created_at,last_seen_at)
            VALUES ('d','u','oldfp','Old PC','windows','6.0.42','active',1,1)""")
        conn.execute("""INSERT INTO wps_format_requests
            (request_id,user_id,device_id,command,status,config_version,requested_at)
            VALUES ('r','u','d','apply','success','cfg',1)""")
        before = conn.execute("SELECT * FROM wps_format_requests").fetchall()
    service.identify_machine(
        {"machine_code": "DCT-1234-ABCD-5678-90EF", "device_name": "New",
         "platform": "windows", "app_version": "6.0.48"},
        connect_func=connect, sql_lock=lock, now_func=lambda: 1000,
    )
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT * FROM wps_format_requests").fetchall() == before
        assert conn.execute("SELECT COUNT(*) FROM wps_machine_registry").fetchone()[0] == 1
