import logging
import sqlite3
import threading

import pytest

from docxtool.web import app as server
from docxtool.wps_server import database
from docxtool.wps_server.config import (
    require_separate_database_paths,
)


def _factory(path):
    return lambda: database.connect(path)


def test_wps_database_readiness_logs_probe_failure(caplog) -> None:
    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        assert database.database_ready(
            lambda: (_ for _ in ()).throw(RuntimeError("private database path")),
            threading.Lock(),
        ) is False

    failure = next(
        record
        for record in caplog.records
        if getattr(record, "event", "") == "wps.database.readiness.failed"
    )
    assert failure.error_type == "RuntimeError"
    assert failure.exception_chain == "RuntimeError"
    assert "private database path" not in caplog.text


def _downgrade_to_v1(path) -> None:
    """Create the exact pre-Phase-B shape needed to exercise the forward migration."""
    with sqlite3.connect(str(path)) as conn:
        conn.execute("DROP INDEX IF EXISTS idx_wps_notifications_user_pending_time")
        conn.execute("DROP INDEX IF EXISTS idx_wps_notifications_pending_time")
        conn.execute("DROP TABLE IF EXISTS wps_notifications")
        conn.execute("DROP INDEX IF EXISTS idx_wps_admin_audit_target_time")
        conn.execute("DROP INDEX IF EXISTS idx_wps_admin_audit_event_time")
        conn.execute("DROP TABLE IF EXISTS wps_admin_audit_logs")
        conn.execute("PRAGMA user_version=1")
        conn.commit()


def _downgrade_to_v2(path) -> None:
    """Restore the Phase-B shape needed to exercise the v2-to-v3 migration."""
    with sqlite3.connect(str(path)) as conn:
        conn.execute("DROP INDEX IF EXISTS idx_wps_notifications_user_pending_time")
        conn.execute("DROP INDEX IF EXISTS idx_wps_notifications_pending_time")
        conn.execute("DROP TABLE IF EXISTS wps_notifications")
        conn.execute("PRAGMA user_version=2")
        conn.commit()


def test_v6_to_v7_adds_credential_binding_without_rewriting_existing_rows(tmp_path):
    path = tmp_path / "legacy_v6.db"
    conn = database.connect(path)
    try:
        database._execute_all(conn, database._CORE_SCHEMA_STATEMENTS)
        database._migrate_v1_to_v2(conn)
        database._migrate_v2_to_v3(conn)
        database._migrate_v3_to_v4(conn)
        database._migrate_v4_to_v5(conn)
        database._migrate_v5_to_v6(conn)
        conn.execute(
            """INSERT INTO wps_users (id,username,username_norm,password_hash,
               status,created_at,updated_at,last_login_at) VALUES
               ('wusr_old','Legacy01','legacy01','hash','active',100,100,100)"""
        )
        conn.execute(
            """INSERT INTO wps_devices
               (id,user_id,fingerprint_hash,machine_code,device_name,platform,
                app_version,status,created_at,last_seen_at)
               VALUES ('wdev_old','wusr_old','','DCT-1234-ABCD-5678-90EF',
                       'legacy-pc','windows','6.0.42','active',100,100)"""
        )
        conn.execute(
            """INSERT INTO wps_sessions
               (session_hash,user_id,device_id,created_at,last_seen_at,expires_at)
               VALUES ('original_hash','wusr_old','wdev_old',100,101,300)"""
        )
        conn.execute(
            """INSERT INTO wps_notifications
               (notification_id,user_id,title,body,level,created_at)
               VALUES ('wnot_1234567890123456','wusr_old','keep','historical','info',100)"""
        )
        conn.execute("PRAGMA user_version=6")
        conn.commit()
    finally:
        conn.close()
    with sqlite3.connect(str(path)) as verify:
        before = [
            verify.execute("SELECT * FROM " + table).fetchall()
            for table in ("wps_users", "wps_devices", "wps_sessions", "wps_notifications")
        ]
    database.initialize_database(lambda: database.connect(path), threading.Lock())
    with sqlite3.connect(str(path)) as verify:
        assert verify.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
        after = [
            verify.execute("SELECT * FROM " + table).fetchall()
            for table in ("wps_users", "wps_devices", "wps_sessions", "wps_notifications")
        ]
        assert before == after
        assert verify.execute("SELECT COUNT(*) FROM wps_device_credentials").fetchone()[0] == 0


def test_v6_to_v7_migration_failure_rolls_back_new_table(tmp_path, monkeypatch):
    path = tmp_path / "legacy_v6_rollback.db"
    database.initialize_database(lambda: database.connect(path), threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        conn.execute("DROP TABLE wps_device_credentials")
        conn.execute("PRAGMA user_version=6")
        conn.commit()

    def fail_after_create(conn):
        database._migrate_v6_to_v7_original(conn)
        raise RuntimeError("forced v7 failure")

    monkeypatch.setattr(database, "_migrate_v6_to_v7_original", database._migrate_v6_to_v7, raising=False)
    monkeypatch.setattr(database, "_migrate_v6_to_v7", fail_after_create)
    with pytest.raises(RuntimeError, match="forced v7 failure"):
        database.initialize_database(lambda: database.connect(path), threading.Lock())
    with sqlite3.connect(str(path)) as verify:
        assert verify.execute("PRAGMA user_version").fetchone()[0] == 6
        assert verify.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wps_device_credentials'"
        ).fetchone() is None


def test_v7_to_v8_keeps_credentials_and_rolls_back_audit_on_error(tmp_path, monkeypatch):
    path = tmp_path / "v7_audit.db"
    database.initialize_database(_factory(path), threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        conn.execute("DROP TABLE wps_device_credential_audit")
        conn.execute("PRAGMA user_version=7")
        conn.commit()
    original = database._migrate_v7_to_v8

    def fail_midway(conn):
        original(conn)
        raise RuntimeError("forced audit failure")

    monkeypatch.setattr(database, "_migrate_v7_to_v8", fail_midway)
    with pytest.raises(RuntimeError, match="forced audit failure"):
        database.initialize_database(_factory(path), threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 7
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wps_device_credential_audit'"
        ).fetchone() is None
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wps_device_credentials'"
        ).fetchone() is not None
    monkeypatch.setattr(database, "_migrate_v7_to_v8", original)
    database.initialize_database(_factory(path), threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
        assert conn.execute(
            "SELECT COUNT(*) FROM wps_device_credential_audit"
        ).fetchone()[0] == 0


def test_v8_to_v9_preserves_historical_credentials_and_enforces_one_active(tmp_path):
    path = tmp_path / "credential-v8.db"
    database.initialize_database(_factory(path), threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        conn.execute("DROP INDEX idx_wps_credentials_one_active_per_device")
        conn.execute("PRAGMA user_version=8")
        conn.execute(
            """INSERT INTO wps_users
               (id,username,username_norm,password_hash,status,created_at,updated_at,last_login_at)
               VALUES ('u_original','Original','original','hash','active',1,1,1)"""
        )
        conn.execute(
            """INSERT INTO wps_devices
               (id,user_id,fingerprint_hash,machine_code,device_name,platform,
                app_version,status,created_at,last_seen_at)
               VALUES ('d_original','u_original','','','Original PC','windows','6.0.44','active',1,1)"""
        )
        for digest, revoked in (("a" * 64, 0), ("b" * 64, 10)):
            conn.execute(
                """INSERT INTO wps_device_credentials
                   (credential_hash,user_id,device_id,machine_code,created_at,revoked_at)
                   VALUES (?,?,?,?,?,?)""",
                (digest, "u_original", "d_original", "DCT-1234-ABCD-5678-90EF", 1, revoked),
            )
        conn.commit()
        before = conn.execute(
            "SELECT credential_hash, user_id, device_id, revoked_at FROM wps_device_credentials ORDER BY credential_hash"
        ).fetchall()
    database.initialize_database(_factory(path), threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
        assert conn.execute(
            "SELECT credential_hash,user_id,device_id,revoked_at FROM wps_device_credentials ORDER BY credential_hash"
        ).fetchall() == before
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """INSERT INTO wps_device_credentials
                   (credential_hash,user_id,device_id,machine_code,created_at,revoked_at)
                   VALUES (?,?,?,?,?,?)""",
                ("c" * 64, "u_original", "d_original", "DCT-1234-ABCD-5678-90EF", 20, 0),
            )


def test_v8_conflicting_credentials_upgrade_to_machine_mode_without_data_loss(tmp_path):
    path = tmp_path / "conflicting-credentials-v8.db"
    database.initialize_database(_factory(path), threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        conn.execute("DROP INDEX idx_wps_credentials_one_active_per_device")
        conn.execute("PRAGMA user_version=8")
        conn.execute(
            """INSERT INTO wps_users
               (id,username,username_norm,password_hash,status,created_at,updated_at,last_login_at)
               VALUES ('u_old','Original','original','hash','active',1,1,1)"""
        )
        conn.execute(
            """INSERT INTO wps_devices
               (id,user_id,fingerprint_hash,machine_code,device_name,platform,
                app_version,status,created_at,last_seen_at)
               VALUES ('d_old','u_old','','','Original PC','windows','6.0.44','active',1,1)"""
        )
        for digest in ("a" * 64, "b" * 64):
            conn.execute(
                """INSERT INTO wps_device_credentials
                   (credential_hash,user_id,device_id,machine_code,created_at)
                   VALUES (?,?,?,?,?)""",
                (digest, "u_old", "d_old", "DCT-1234-ABCD-5678-90EF", 1),
            )
        conn.commit()
        before = conn.execute(
            "SELECT credential_hash,user_id,device_id,revoked_at FROM wps_device_credentials ORDER BY credential_hash"
        ).fetchall()
    database.initialize_database(_factory(path), threading.Lock())
    database.initialize_database(_factory(path), threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
        assert conn.execute(
            "SELECT credential_hash,user_id,device_id,revoked_at FROM wps_device_credentials ORDER BY credential_hash"
        ).fetchall() == before
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_wps_credentials_one_active_per_device'"
        ).fetchone() is None
        assert conn.execute("SELECT COUNT(*) FROM wps_users").fetchone()[0] == 1


def test_wps_database_creates_core_admin_audit_and_notification_tables(tmp_path):
    path = tmp_path / "wps_plugin.db"
    connect = _factory(path)
    database.initialize_database(connect, threading.Lock())

    with sqlite3.connect(str(path)) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        version = conn.execute("PRAGMA user_version").fetchone()[0]

    assert tables == {
        "wps_users",
        "wps_devices",
        "wps_sessions",
        "wps_format_requests",
        "wps_admin_audit_logs",
        "wps_notifications",
        "wps_device_credentials",
        "wps_device_credential_audit",
        "wps_machine_registry",
        "wps_machine_format_requests",
    }
    assert version == database.SCHEMA_VERSION
    with sqlite3.connect(str(path)) as conn:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(wps_format_requests)")
        }
    assert "document_name" in columns
    assert "paragraph_count" in columns


def test_wps_v5_database_repairs_growth_index_without_version_bump(tmp_path):
    path = tmp_path / "wps_plugin.db"
    connect = _factory(path)
    database.initialize_database(connect, threading.Lock())
    with sqlite3.connect(path) as conn:
        conn.execute("DROP INDEX idx_wps_devices_growth_created")
    database.initialize_database(connect, threading.Lock())
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
        indexes = {row[1] for row in conn.execute("PRAGMA index_list(wps_devices)")}
    assert "idx_wps_devices_growth_created" in indexes


def test_wps_v10_does_not_recreate_retired_credential_index(tmp_path):
    path = tmp_path / "missing-active-guard.db"
    connect = _factory(path)
    database.initialize_database(connect, threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        conn.execute("DROP INDEX idx_wps_credentials_one_active_per_device")
        conn.commit()
    database.initialize_database(connect, threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        names = {r[1] for r in conn.execute("PRAGMA index_list(wps_device_credentials)")}
    assert "idx_wps_credentials_one_active_per_device" not in names


def test_wps_database_rejects_newer_schema(tmp_path):
    path = tmp_path / "wps_plugin.db"
    with sqlite3.connect(str(path)) as conn:
        conn.execute(f"PRAGMA user_version={database.SCHEMA_VERSION + 1}")

    try:
        database.initialize_database(_factory(path), threading.Lock())
    except RuntimeError as exc:
        assert str(exc) == "WPS_DATABASE_VERSION_UNSUPPORTED"
    else:
        raise AssertionError("newer WPS schema must fail fast")


def test_wps_database_migrates_v1_without_losing_existing_rows(tmp_path):
    path = tmp_path / "wps_plugin.db"
    connect = _factory(path)
    database.initialize_database(connect, threading.Lock())
    with sqlite3.connect(str(path)) as conn:
        conn.execute(
            """INSERT INTO wps_users
               (id,username,username_norm,password_hash,status,created_at,updated_at,last_login_at)
               VALUES ('wusr_legacy','Legacy01','legacy01','hash','active',1,1,1)"""
        )
        conn.commit()
    _downgrade_to_v1(path)

    database.initialize_database(connect, threading.Lock())

    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
        assert conn.execute("SELECT username FROM wps_users").fetchone()[0] == "Legacy01"
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wps_admin_audit_logs'"
        ).fetchone()
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wps_notifications'"
        ).fetchone()
        assert "document_name" in {
            row[1] for row in conn.execute("PRAGMA table_info(wps_format_requests)")
        }


def test_wps_database_v1_migration_failure_rolls_back(tmp_path, monkeypatch, caplog):
    path = tmp_path / "wps_plugin.db"
    connect = _factory(path)
    database.initialize_database(connect, threading.Lock())
    _downgrade_to_v1(path)
    caplog.set_level("INFO", logger="docx_tool")
    monkeypatch.setattr(
        database,
        "_migrate_v1_to_v2",
        lambda _conn: (_ for _ in ()).throw(RuntimeError("forced migration failure")),
    )

    with pytest.raises(RuntimeError, match="forced migration failure"):
        database.initialize_database(connect, threading.Lock())

    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wps_admin_audit_logs'"
        ).fetchone() is None
    assert "wps.database.migration.start" in caplog.text
    failure = next(
        record
        for record in caplog.records
        if getattr(record, "event", "") == "wps.database.migration.error"
    )
    assert failure.error_code == "WPS_DATABASE_MIGRATION_FAILED"
    assert failure.error_type == "RuntimeError"
    assert failure.exception_chain == "RuntimeError"
    assert failure.exc_info is False


def test_wps_database_v2_to_v3_migration_is_rollback_safe(tmp_path, monkeypatch):
    path = tmp_path / "wps_plugin.db"
    connect = _factory(path)
    database.initialize_database(connect, threading.Lock())
    _downgrade_to_v2(path)
    monkeypatch.setattr(
        database,
        "_migrate_v2_to_v3",
        lambda _conn: (_ for _ in ()).throw(RuntimeError("forced v3 migration failure")),
    )

    with pytest.raises(RuntimeError, match="forced v3 migration failure"):
        database.initialize_database(connect, threading.Lock())

    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wps_notifications'"
        ).fetchone() is None


def _create_v3_database(path) -> None:
    """Build the exact v3 shape without relying on SQLite DROP COLUMN support."""
    conn = database.connect(path)
    try:
        database._execute_all(conn, database._CORE_SCHEMA_STATEMENTS)
        database._migrate_v1_to_v2(conn)
        database._migrate_v2_to_v3(conn)
        conn.execute("PRAGMA user_version=3")
        conn.commit()
    finally:
        conn.close()


def test_wps_database_v3_to_v4_adds_document_name(tmp_path):
    path = tmp_path / "wps_plugin.db"
    _create_v3_database(path)

    database.initialize_database(_factory(path), threading.Lock())

    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(wps_format_requests)")
        }
    assert "document_name" in columns


def test_wps_database_v3_to_v4_migration_is_rollback_safe(tmp_path, monkeypatch):
    path = tmp_path / "wps_plugin.db"
    _create_v3_database(path)
    monkeypatch.setattr(
        database,
        "_migrate_v3_to_v4",
        lambda _conn: (_ for _ in ()).throw(RuntimeError("forced v4 migration failure")),
    )

    with pytest.raises(RuntimeError, match="forced v4 migration failure"):
        database.initialize_database(_factory(path), threading.Lock())

    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(wps_format_requests)")
        }
    assert "document_name" not in columns


def _create_v4_database(path) -> None:
    """Build the pre-device-identity v4 shape with representative persisted rows."""
    conn = database.connect(path)
    try:
        database._execute_all(
            conn,
            (
                """CREATE TABLE wps_users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    username_norm TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active'
                        CHECK (status IN ('active', 'disabled')),
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    last_login_at INTEGER NOT NULL DEFAULT 0
                )""",
                """CREATE TABLE wps_devices (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    fingerprint_hash TEXT NOT NULL,
                    device_name TEXT NOT NULL DEFAULT '',
                    platform TEXT NOT NULL DEFAULT '',
                    app_version TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active'
                        CHECK (status IN ('active', 'disabled')),
                    created_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL DEFAULT 0,
                    last_ip TEXT NOT NULL DEFAULT '',
                    UNIQUE (user_id, fingerprint_hash),
                    FOREIGN KEY (user_id) REFERENCES wps_users(id)
                )""",
                """CREATE TABLE wps_sessions (
                    session_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    remote_ip TEXT NOT NULL DEFAULT '',
                    app_version TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (user_id) REFERENCES wps_users(id),
                    FOREIGN KEY (device_id) REFERENCES wps_devices(id)
                )""",
                """CREATE TABLE wps_format_requests (
                    request_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    command TEXT NOT NULL,
                    status TEXT NOT NULL
                        CHECK (status IN ('authorized', 'success', 'failed')),
                    config_version TEXT NOT NULL,
                    requested_at INTEGER NOT NULL,
                    finished_at INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    error_code TEXT NOT NULL DEFAULT '',
                    app_version TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (user_id) REFERENCES wps_users(id),
                    FOREIGN KEY (device_id) REFERENCES wps_devices(id)
                )""",
            ),
        )
        database._migrate_v1_to_v2(conn)
        database._migrate_v2_to_v3(conn)
        database._migrate_v3_to_v4(conn)
        conn.execute(
            "INSERT INTO wps_users "
            "(id,username,username_norm,password_hash,status,created_at,updated_at,last_login_at) "
            "VALUES ('wusr_legacy','Legacy01','legacy01','hash','active',100,100,100)"
        )
        conn.execute(
            "INSERT INTO wps_devices "
            "(id,user_id,fingerprint_hash,device_name,platform,app_version,status,created_at,last_seen_at,last_ip) "
            "VALUES ('wdev_legacy','wusr_legacy','fingerprint','旧设备','windows','4.0','active',100,200,'203.0.113.8')"
        )
        conn.execute(
            "INSERT INTO wps_sessions "
            "(session_hash,user_id,device_id,created_at,last_seen_at,expires_at,remote_ip,app_version) "
            "VALUES ('session_hash','wusr_legacy','wdev_legacy',100,200,300,'203.0.113.8','4.0')"
        )
        conn.execute(
            "INSERT INTO wps_format_requests "
            "(request_id,user_id,device_id,command,status,config_version,requested_at,finished_at,duration_ms,error_code,app_version,document_name) "
            "VALUES ('request_legacy','wusr_legacy','wdev_legacy','format','success','config-1',100,200,50,'','4.0','legacy.docx')"
        )
        conn.execute("PRAGMA user_version=4")
        conn.commit()
    finally:
        conn.close()


def test_wps_database_v4_to_v5_preserves_legacy_rows_and_adds_device_identity_columns(tmp_path):
    path = tmp_path / "wps_plugin.db"
    _create_v4_database(path)

    database.initialize_database(_factory(path), threading.Lock())

    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
        device_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(wps_devices)")
        }
        assert {
            "machine_code",
            "last_ip_country",
            "last_ip_region",
            "last_ip_city",
        }.issubset(device_columns)
        assert conn.execute(
            "SELECT username FROM wps_users WHERE id='wusr_legacy'"
        ).fetchone()[0] == "Legacy01"
        assert conn.execute(
            "SELECT device_name,last_ip FROM wps_devices WHERE id='wdev_legacy'"
        ).fetchone() == ("旧设备", "203.0.113.8")
        assert conn.execute(
            "SELECT COUNT(*) FROM wps_sessions WHERE session_hash='session_hash'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT document_name FROM wps_format_requests WHERE request_id='request_legacy'"
        ).fetchone()[0] == "legacy.docx"
        assert conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND name='idx_wps_devices_machine_code_unique'"
        ).fetchone()[0] == "idx_wps_devices_machine_code_unique"


def test_wps_database_v5_to_v6_preserves_old_task_with_unknown_paragraphs(tmp_path):
    path = tmp_path / "wps_plugin.db"
    _create_v4_database(path)
    with database.connect(path) as conn:
        database._migrate_v4_to_v5(conn)
        conn.execute("PRAGMA user_version=5")
        conn.commit()

    database.initialize_database(_factory(path), threading.Lock())

    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
        assert conn.execute(
            "SELECT document_name, paragraph_count, duration_ms FROM wps_format_requests "
            "WHERE request_id='request_legacy'"
        ).fetchone() == ("legacy.docx", None, 50)


def test_retired_wps_admin_mutations_flag_has_no_runtime_effect(monkeypatch):
    from docxtool.wps_server import config
    monkeypatch.setenv("WPS_ADMIN_MUTATIONS_ENABLED", "nonsense")
    assert not hasattr(config, "resolve_wps_admin_mutations_enabled")
    assert not hasattr(config, "WPS_ADMIN_MUTATIONS_ENABLED")
    assert config.resolve_wps_database_path() is not None


def test_web_and_wps_database_paths_must_be_different(tmp_path):
    database_path = tmp_path / "shared.db"

    with pytest.raises(RuntimeError, match="WPS_DATABASE_PATH_CONFLICT"):
        require_separate_database_paths(database_path, database_path.parent / "." / "shared.db")


def test_sql_init_rejects_database_path_conflict_before_initialization(tmp_path, monkeypatch):
    database_path = tmp_path / "shared.db"
    calls = []
    monkeypatch.setattr(server, "_DB_PATH", database_path)
    monkeypatch.setattr(server, "_WPS_DB_PATH", database_path)
    monkeypatch.setattr(server, "_web_sql_init", lambda: calls.append("web"))
    monkeypatch.setattr(server, "_wps_initialize_database", lambda *_args: calls.append("wps"))

    with pytest.raises(RuntimeError, match="WPS_DATABASE_PATH_CONFLICT"):
        server._sql_init()

    assert calls == []
