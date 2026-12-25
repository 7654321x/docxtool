"""SQLite schema and connection helpers for WPS plugin accounts."""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from typing import Callable

from docxtool.document.diagnostics import log_event

from .config import resolve_wps_database_path

SCHEMA_VERSION = 11
LOGGER = logging.getLogger("docx_tool.wps")

_CORE_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS wps_users (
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
    """CREATE TABLE IF NOT EXISTS wps_devices (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        fingerprint_hash TEXT NOT NULL,
        machine_code TEXT NOT NULL DEFAULT '',
        device_name TEXT NOT NULL DEFAULT '',
        platform TEXT NOT NULL DEFAULT '',
        app_version TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'disabled')),
        created_at INTEGER NOT NULL,
        last_seen_at INTEGER NOT NULL DEFAULT 0,
        last_ip TEXT NOT NULL DEFAULT '',
        last_ip_country TEXT NOT NULL DEFAULT '',
        last_ip_region TEXT NOT NULL DEFAULT '',
        last_ip_city TEXT NOT NULL DEFAULT '',
        UNIQUE (user_id, fingerprint_hash),
        FOREIGN KEY (user_id) REFERENCES wps_users(id)
    )""",
    """CREATE TABLE IF NOT EXISTS wps_sessions (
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
    """CREATE TABLE IF NOT EXISTS wps_format_requests (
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
        paragraph_count INTEGER,
        error_code TEXT NOT NULL DEFAULT '',
        app_version TEXT NOT NULL DEFAULT '',
        FOREIGN KEY (user_id) REFERENCES wps_users(id),
        FOREIGN KEY (device_id) REFERENCES wps_devices(id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_wps_devices_user ON wps_devices(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_wps_devices_last_seen ON wps_devices(last_seen_at)",
    "CREATE INDEX IF NOT EXISTS idx_wps_sessions_user_device ON wps_sessions(user_id, device_id)",
    "CREATE INDEX IF NOT EXISTS idx_wps_sessions_expires ON wps_sessions(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_wps_requests_user_time ON wps_format_requests(user_id, requested_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_wps_requests_device_time ON wps_format_requests(device_id, requested_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_wps_requests_status_time ON wps_format_requests(status, requested_at DESC)",
)

_V2_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS wps_admin_audit_logs (
        audit_id TEXT PRIMARY KEY,
        actor_type TEXT NOT NULL CHECK (actor_type IN ('session', 'legacy_token')),
        actor_session_id_short TEXT NOT NULL DEFAULT '',
        target_user_id TEXT NOT NULL,
        event TEXT NOT NULL,
        result TEXT NOT NULL CHECK (result IN ('success', 'denied')),
        error_code TEXT NOT NULL DEFAULT '',
        correlation_id TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_wps_admin_audit_target_time ON wps_admin_audit_logs(target_user_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_wps_admin_audit_event_time ON wps_admin_audit_logs(event, created_at DESC)",
)

_V3_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS wps_notifications (
        notification_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        level TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error')),
        created_at INTEGER NOT NULL,
        acknowledged_at INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (user_id) REFERENCES wps_users(id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_wps_notifications_user_pending_time "
    "ON wps_notifications(user_id, acknowledged_at, created_at DESC, notification_id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_wps_notifications_pending_time "
    "ON wps_notifications(acknowledged_at, created_at DESC, notification_id DESC)",
)

_V4_SCHEMA_STATEMENTS = (
    "ALTER TABLE wps_format_requests ADD COLUMN document_name TEXT NOT NULL DEFAULT ''",
)

_V5_DEVICE_COLUMNS = (
    ("machine_code", "TEXT NOT NULL DEFAULT ''"),
    ("last_ip_country", "TEXT NOT NULL DEFAULT ''"),
    ("last_ip_region", "TEXT NOT NULL DEFAULT ''"),
    ("last_ip_city", "TEXT NOT NULL DEFAULT ''"),
)

_V5_SCHEMA_STATEMENTS = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_wps_devices_machine_code_unique "
    "ON wps_devices(machine_code) WHERE machine_code <> ''",
)

# Additive performance index: no schema-version change or device data rewrite.
_GROWTH_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_wps_devices_growth_created "
    "ON wps_devices(created_at) WHERE machine_code<>''"
)


def connect(path=None) -> sqlite3.Connection:
    db_path = resolve_wps_database_path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _execute_all(conn: sqlite3.Connection, statements: tuple[str, ...]) -> None:
    """Execute transactional schema statements without executescript's implicit commit."""
    for statement in statements:
        conn.execute(statement)


def _migrate_v1_to_v2(conn: sqlite3.Connection) -> None:
    """Create persistent WPS administrator audit storage and its query indexes."""
    _execute_all(conn, _V2_SCHEMA_STATEMENTS)


def _migrate_v2_to_v3(conn: sqlite3.Connection) -> None:
    """Create account-scoped WPS notification storage and its lookup indexes."""
    _execute_all(conn, _V3_SCHEMA_STATEMENTS)


def _migrate_v3_to_v4(conn: sqlite3.Connection) -> None:
    """Add the optional, path-free task filename used only by the WPS admin view."""
    columns = {
        str(row[1])
        for row in conn.execute("PRAGMA table_info(wps_format_requests)").fetchall()
    }
    if "document_name" not in columns:
        _execute_all(conn, _V4_SCHEMA_STATEMENTS)


def _migrate_v4_to_v5(conn: sqlite3.Connection) -> None:
    """Add explicit machine identity and optional trusted IP location fields."""
    columns = {
        str(row[1])
        for row in conn.execute("PRAGMA table_info(wps_devices)").fetchall()
    }
    for name, definition in _V5_DEVICE_COLUMNS:
        if name not in columns:
            conn.execute(f"ALTER TABLE wps_devices ADD COLUMN {name} {definition}")
    _execute_all(conn, _V5_SCHEMA_STATEMENTS)


def _migrate_v5_to_v6(conn: sqlite3.Connection) -> None:
    """Store optional paragraph counts without rewriting historical requests."""
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(wps_format_requests)")}
    if "paragraph_count" not in columns:
        conn.execute("ALTER TABLE wps_format_requests ADD COLUMN paragraph_count INTEGER")


_V7_CREDENTIAL_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS wps_device_credentials (
       credential_hash TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       device_id TEXT NOT NULL,
       machine_code TEXT NOT NULL DEFAULT '',
       created_at INTEGER NOT NULL,
       revoked_at INTEGER NOT NULL DEFAULT 0,
       FOREIGN KEY (user_id) REFERENCES wps_users(id),
       FOREIGN KEY (device_id) REFERENCES wps_devices(id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_wps_credentials_device ON wps_device_credentials(device_id,revoked_at)",
    "CREATE INDEX IF NOT EXISTS idx_wps_credentials_machine ON wps_device_credentials(machine_code)",
)


def _migrate_v6_to_v7(conn: sqlite3.Connection) -> None:
    # Keep all legacy records and identifiers unmodified. New credential-based
    # identities store machine metadata in the binding table, not in the
    # legacy UNIQUE machine_code column.
    _execute_all(conn, _V7_CREDENTIAL_SCHEMA_STATEMENTS)


_V8_DEVICE_AUDIT_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS wps_device_credential_audit (
        event_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        device_id TEXT NOT NULL,
        event TEXT NOT NULL CHECK (
            event IN ('registered','authenticated','bound','rotated','revoked')
        ),
        created_at INTEGER NOT NULL,
        FOREIGN KEY (user_id) REFERENCES wps_users(id),
        FOREIGN KEY (device_id) REFERENCES wps_devices(id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_wps_credential_audit_device_time "
    "ON wps_device_credential_audit(device_id,created_at DESC)",
)


def _migrate_v7_to_v8(conn: sqlite3.Connection) -> None:
    """Append-only, secret-free lifecycle audit; keep every existing row."""
    _execute_all(conn, _V8_DEVICE_AUDIT_SCHEMA_STATEMENTS)


_V9_ACTIVE_CREDENTIAL_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_wps_credentials_one_active_per_device "
    "ON wps_device_credentials(device_id) WHERE revoked_at=0"
)


def _migrate_v8_to_v9(conn: sqlite3.Connection) -> None:
    """Preserve retired credential rows; never block machine-only upgrades.

    Enforce the old optional index only if historical data is already clean.
    The v10 client no longer writes or authorizes through this credential table.
    """
    collision = conn.execute(
        """SELECT device_id FROM wps_device_credentials
           WHERE revoked_at=0 GROUP BY device_id HAVING COUNT(*)>1 LIMIT 1"""
    ).fetchone()
    if collision is not None:
        LOGGER.warning("wps.database.retired_credentials.conflict_preserved")
        return
    conn.execute(_V9_ACTIVE_CREDENTIAL_INDEX)


_V10_MACHINE_REGISTRY_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS wps_machine_registry (
        machine_code TEXT PRIMARY KEY,
        device_name TEXT NOT NULL DEFAULT '',
        platform TEXT NOT NULL DEFAULT '',
        app_version TEXT NOT NULL DEFAULT '',
        first_seen_at INTEGER NOT NULL,
        last_seen_at INTEGER NOT NULL,
        seen_count INTEGER NOT NULL DEFAULT 1 CHECK (seen_count>=1)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_wps_machine_registry_last_seen "
    "ON wps_machine_registry(last_seen_at DESC)",
)


def _migrate_v9_to_v10(conn: sqlite3.Connection) -> None:
    """Untrusted machine labels only: no link to historical users or sessions."""
    _execute_all(conn, _V10_MACHINE_REGISTRY_STATEMENTS)


def _migrate_v10_to_v11(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS wps_machine_format_requests (
        request_id TEXT PRIMARY KEY, machine_code TEXT NOT NULL,
        command TEXT NOT NULL, status TEXT NOT NULL,
        requested_at INTEGER NOT NULL, finished_at INTEGER NOT NULL,
        duration_ms INTEGER NOT NULL, paragraph_count INTEGER,
        document_name TEXT NOT NULL, app_version TEXT NOT NULL,
        error_code TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wps_machine_requests_time ON wps_machine_format_requests(requested_at DESC)")


def _upgrade_in_connection(conn: sqlite3.Connection, version: int) -> int:
    """Apply the strictly forward WPS schema chain inside the caller transaction."""
    if version == 0:
        _execute_all(conn, _CORE_SCHEMA_STATEMENTS)
        version = 1
    if version == 1:
        _migrate_v1_to_v2(conn)
        version = 2
    if version == 2:
        _migrate_v2_to_v3(conn)
        version = 3
    if version == 3:
        _migrate_v3_to_v4(conn)
        version = 4
    if version == 4:
        _migrate_v4_to_v5(conn)
        version = 5
    if version == 5:
        _migrate_v5_to_v6(conn)
        version = 6
    if version == 6:
        _migrate_v6_to_v7(conn)
        version = 7
    if version == 7:
        _migrate_v7_to_v8(conn)
        version = 8
    if version == 8:
        _migrate_v8_to_v9(conn)
        version = 9
    if version == 9:
        _migrate_v9_to_v10(conn)
        version = 10
    if version == 10:
        _migrate_v10_to_v11(conn)
        version = 11
    return version


def initialize_database(connect_func: Callable, sql_lock) -> None:
    """Create or forward-migrate the WPS database with rollback-safe lifecycle logs."""
    with sql_lock:
        conn = connect_func()
        started = time.monotonic()
        version = 0
        try:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise RuntimeError("WPS_DATABASE_VERSION_UNSUPPORTED")
            if version == SCHEMA_VERSION:
                # v10 is machine-only. Never inspect or modify retired credential
                # rows/indices as part of normal startup or re-initialization.
                _migrate_v9_to_v10(conn)
                _migrate_v10_to_v11(conn)
                conn.execute(_GROWTH_INDEX_SQL)
                conn.commit()
                return
            LOGGER.info(
                "wps.database.migration.start | from_version=%s to_version=%s",
                version,
                SCHEMA_VERSION,
            )
            conn.execute("BEGIN IMMEDIATE")
            final_version = _upgrade_in_connection(conn, version)
            if final_version != SCHEMA_VERSION:
                raise RuntimeError("WPS_DATABASE_MIGRATION_INCOMPLETE")
            conn.execute(_GROWTH_INDEX_SQL)
            conn.execute(f"PRAGMA user_version={final_version}")
            conn.commit()
            LOGGER.info(
                "wps.database.migration.success | from_version=%s to_version=%s duration_ms=%s",
                version,
                final_version,
                int((time.monotonic() - started) * 1000),
            )
        except Exception as exc:
            if conn.in_transaction:
                conn.rollback()
            error_code = (
                str(exc)
                if isinstance(exc, RuntimeError)
                and re.fullmatch(r"WPS_DATABASE_[A-Z0-9_]+", str(exc))
                else "WPS_DATABASE_MIGRATION_FAILED"
            )
            log_event(
                LOGGER,
                logging.ERROR,
                "wps.database.migration.error",
                "WPS 数据库迁移失败，事务已回滚",
                module="wps",
                component="database",
                fields={
                    "from_version": version,
                    "to_version": SCHEMA_VERSION,
                    "error_code": error_code,
                    "duration_ms": int((time.monotonic() - started) * 1000),
                },
                error=exc,
            )
            raise
        finally:
            conn.close()


def database_ready(connect_func: Callable, sql_lock) -> bool:
    try:
        with sql_lock:
            conn = connect_func()
            try:
                conn.execute("SELECT 1 FROM wps_users LIMIT 1").fetchone()
                conn.execute("SELECT document_name,paragraph_count FROM wps_format_requests LIMIT 1").fetchone()
                conn.execute("SELECT machine_code FROM wps_devices LIMIT 1").fetchone()
                conn.execute("SELECT 1 FROM wps_admin_audit_logs LIMIT 1").fetchone()
                conn.execute("SELECT 1 FROM wps_notifications LIMIT 1").fetchone()
            finally:
                conn.close()
        return True
    except Exception as exc:
        log_event(
            LOGGER,
            logging.WARNING,
            "wps.database.readiness.failed",
            "WPS 数据库健康探测失败",
            module="wps",
            component="database",
            fields={"stage": "database_readiness_probe"},
            error=exc,
        )
        return False
