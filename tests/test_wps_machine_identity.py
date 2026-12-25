"""Machine-only WPS registration does not authenticate or inherit old identities."""
from __future__ import annotations

import sqlite3
import threading

import pytest

from docxtool.wps_server import database
from docxtool.wps_server.admin import list_machine_registry, overview
from docxtool.wps_server.service import identify_machine, WpsServiceError


MACHINE = "DCT-1234-ABCD-5678-90EF"


def payload(code=MACHINE):
    return {
        "machine_code": code,
        "device_name": "Test PC",
        "platform": "windows",
        "app_version": "6.0.45",
    }


def test_machine_identify_records_label_without_creating_account_or_session(tmp_path):
    path = tmp_path / "wps-machine.db"
    lock = threading.Lock()
    def connect():
        return database.connect(path)
    database.initialize_database(connect, lock)
    first = identify_machine(payload(), connect_func=connect, sql_lock=lock, now_func=lambda: 100)
    second = identify_machine(
        {**payload(), "device_name": "Renamed PC"},
        connect_func=connect, sql_lock=lock, now_func=lambda: 200,
    )
    assert first == second == {"machine_code": MACHINE, "recorded": True}
    listing = list_machine_registry(connect_func=connect, sql_lock=lock, query=MACHINE)
    assert listing["total"] == 1
    assert listing["rows"][0]["machine_code"] == MACHINE
    assert listing["rows"][0]["seen_count"] == 2
    assert overview(connect_func=connect, sql_lock=lock, now=200)["users"] == 1
    with sqlite3.connect(str(path)) as conn:
        record = conn.execute(
            "SELECT machine_code,device_name,first_seen_at,last_seen_at,seen_count FROM wps_machine_registry"
        ).fetchone()
        assert record == (MACHINE, "Test PC", 100, 200, 2)  # anonymous update cannot overwrite original tag
        for table in (
            "wps_users", "wps_devices", "wps_sessions",
            "wps_device_credentials", "wps_device_credential_audit",
            "wps_notifications", "wps_format_requests",
        ):
            assert conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0


def test_machine_identify_cannot_claim_historical_account_with_same_machine_code(tmp_path):
    path = tmp_path / "wps-legacy.db"
    lock = threading.Lock()
    def connect():
        return database.connect(path)
    database.initialize_database(connect, lock)
    with sqlite3.connect(str(path)) as conn:
        conn.execute(
            """INSERT INTO wps_users
               (id,username,username_norm,password_hash,status,created_at,updated_at,last_login_at)
               VALUES ('historical-user','Legacy','legacy','dummy','disabled',1,1,1)"""
        )
        conn.execute(
            """INSERT INTO wps_devices
               (id,user_id,fingerprint_hash,machine_code,device_name,platform,app_version,
                status,created_at,last_seen_at)
               VALUES ('historical-device','historical-user','',?,'Legacy PC','windows','old',
                       'disabled',1,1)""",
            (MACHINE,),
        )
        conn.commit()
    assert identify_machine(
        payload(), connect_func=connect, sql_lock=lock, now_func=lambda: 500,
    ) == {"machine_code": MACHINE, "recorded": True}
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT status FROM wps_users").fetchone()[0] == "disabled"
        assert conn.execute("SELECT status FROM wps_devices").fetchone()[0] == "disabled"
        assert conn.execute("SELECT COUNT(*) FROM wps_sessions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM wps_machine_registry").fetchone()[0] == 1


def test_machine_identify_rejects_any_device_secret(tmp_path):
    path = tmp_path / "wps-reject.db"
    lock = threading.Lock()
    def connect():
        return database.connect(path)
    database.initialize_database(connect, lock)
    with pytest.raises(WpsServiceError) as error:
        identify_machine(
            {**payload(), "device_secret": "A" * 43},
            connect_func=connect, sql_lock=lock, now_func=lambda: 100,
        )
    assert error.value.code == "MACHINE_IDENTIFY_METADATA_ONLY"
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM wps_machine_registry").fetchone()[0] == 0


def test_machine_registry_capacity_rejects_new_labels_without_deleting_rows(tmp_path, monkeypatch):
    from docxtool.wps_server import service

    path = tmp_path / "wps-capacity.db"
    lock = threading.Lock()

    def connect():
        return database.connect(path)

    database.initialize_database(connect, lock)
    monkeypatch.setattr(service, "MACHINE_REGISTRY_MAX_RECORDS", 1)
    assert identify_machine(payload(), connect_func=connect,
                            sql_lock=lock, now_func=lambda: 100)["recorded"]
    with pytest.raises(WpsServiceError) as rejected:
        identify_machine(payload("DCT-AAAA-BBBB-CCCC-DDDD"),
                         connect_func=connect, sql_lock=lock, now_func=lambda: 200)
    assert rejected.value.code == "MACHINE_REGISTRY_CAPACITY"
    assert rejected.value.status == 503
    assert identify_machine(payload(), connect_func=connect,
                            sql_lock=lock, now_func=lambda: 300)["recorded"]
    with sqlite3.connect(path) as conn:
        rows = conn.execute(
            "SELECT machine_code,first_seen_at,last_seen_at,seen_count "
            "FROM wps_machine_registry"
        ).fetchall()
    assert rows == [(MACHINE, 100, 300, 2)]


def test_machine_identify_migration_retains_historical_rows(tmp_path):
    path = tmp_path / "wps-v9.db"
    def connect():
        return database.connect(path)
    lock = threading.Lock()
    database.initialize_database(connect, lock)
    with sqlite3.connect(str(path)) as conn:
        conn.execute("DROP TABLE wps_machine_registry")
        conn.execute("PRAGMA user_version=9")
        conn.execute(
            """INSERT INTO wps_users
               (id,username,username_norm,password_hash,status,created_at,updated_at,last_login_at)
               VALUES ('u','U','u','hash','active',1,1,1)"""
        )
        conn.commit()
    database.initialize_database(connect, lock)
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
        assert conn.execute("SELECT id FROM wps_users").fetchone()[0] == "u"
        assert conn.execute("SELECT COUNT(*) FROM wps_machine_registry").fetchone()[0] == 0
