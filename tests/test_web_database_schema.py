from __future__ import annotations

import logging
import sqlite3
import threading
import json
from pathlib import Path

from docxtool.web.admin_auth import get_admin_session, admin_session_hash
from docxtool.web.database_schema import (
    ADMIN_SESSION_HASH_MIGRATION_KEY,
    TASK_FORMAT_MODE_BACKFILL_KEY,
    initialize_web_database,
)


def _connect_factory(db_path: Path):
    """传入数据库路径，返回带 Row 工厂的连接构造函数。"""

    def connect():
        """无需传入数据，返回测试用 SQLite 连接。"""
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn

    return connect


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    """传入连接和表名，返回当前测试库中的列名集合。"""
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}


def test_initialize_web_database_creates_core_tables_and_indexes(tmp_path: Path) -> None:
    db_path = tmp_path / "stats.db"
    seeded = []

    def seed_default_presets(conn: sqlite3.Connection) -> None:
        """传入初始化后的连接，记录 seed 调用并插入默认模板。"""
        seeded.append(True)
        conn.execute(
            """INSERT INTO presets(id, name, config_json, is_system, is_default)
               VALUES(?,?,?,?,?)""",
            ("official_document", "党政机关公文格式", "{}", 1, 1),
        )
        conn.commit()

    initialize_web_database(_connect_factory(db_path), threading.Lock(), seed_default_presets)

    conn = _connect_factory(db_path)()
    try:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        indexes = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        preset = conn.execute("SELECT id,is_system,is_default FROM presets WHERE id=?", ("official_document",)).fetchone()
    finally:
        conn.close()

    assert seeded == [True]
    assert {"tasks", "daily_stats", "web_page_visits_daily", "banned_ips", "settings", "presets", "users", "user_sessions"} <= tables
    assert {"idx_tasks_ip", "idx_tasks_created", "idx_presets_owner_visibility"} <= indexes
    assert dict(preset) == {"id": "official_document", "is_system": 1, "is_default": 1}


def test_initialize_web_database_migrates_legacy_presets_without_losing_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = _connect_factory(db_path)()
    try:
        conn.execute(
            """CREATE TABLE presets (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                config_json TEXT NOT NULL,
                is_system INTEGER DEFAULT 0,
                is_default INTEGER DEFAULT 0,
                version INTEGER DEFAULT 1,
                created_at TEXT DEFAULT '',
                updated_at TEXT DEFAULT ''
            )"""
        )
        conn.execute(
            "INSERT INTO presets(id, name, config_json) VALUES(?,?,?)",
            ("legacy", "旧模板", "{}"),
        )
        conn.commit()
    finally:
        conn.close()

    def seed_default_presets(conn: sqlite3.Connection) -> None:
        """传入迁移后的连接，模拟旧逻辑在已有库中插入默认模板。"""
        conn.execute(
            "INSERT INTO presets(id, name, config_json, is_system, is_default) VALUES(?,?,?,?,?)",
            ("official_document", "党政机关公文格式", "{}", 1, 1),
        )
        conn.commit()

    initialize_web_database(_connect_factory(db_path), threading.Lock(), seed_default_presets)

    conn = _connect_factory(db_path)()
    try:
        columns = _table_columns(conn, "presets")
        rows = {
            row["id"]: (row["owner_id"], row["visibility"])
            for row in conn.execute("SELECT id, owner_id, visibility FROM presets").fetchall()
        }
    finally:
        conn.close()

    assert {"owner_id", "visibility"} <= columns
    assert rows["legacy"] == ("", "public")
    assert rows["official_document"] == ("", "public")


def test_initialize_web_database_adds_task_owner_and_web_device_columns_for_existing_tasks(tmp_path: Path) -> None:
    db_path = tmp_path / "tasks.db"
    conn = _connect_factory(db_path)()
    try:
        conn.execute(
            """CREATE TABLE tasks (
                id TEXT PRIMARY KEY,
                ip TEXT NOT NULL,
                created_at TEXT DEFAULT ''
            )"""
        )
        conn.execute("INSERT INTO tasks(id, ip, created_at) VALUES(?,?,?)", ("t1", "127.0.0.1", "now"))
        conn.commit()
    finally:
        conn.close()

    def seed_default_presets(conn: sqlite3.Connection) -> None:
        """传入连接，测试任务表迁移时不需要写入额外数据。"""
        return None

    initialize_web_database(_connect_factory(db_path), threading.Lock(), seed_default_presets)

    conn = _connect_factory(db_path)()
    try:
        columns = _table_columns(conn, "tasks")
        row = conn.execute("SELECT id, owner_id, web_device_id, ip_location FROM tasks WHERE id='t1'").fetchone()
        cache_table = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='ip_geolocation_cache'").fetchone()
    finally:
        conn.close()

    assert "owner_id" in columns
    assert "web_device_id" in columns
    assert "ip_location" in columns
    assert cache_table is not None
    assert dict(row) == {"id": "t1", "owner_id": "", "web_device_id": "", "ip_location": ""}


def test_initialize_web_database_backfills_only_explicit_task_format_modes(tmp_path: Path, caplog) -> None:
    db_path = tmp_path / "legacy-format-mode.db"
    conn = _connect_factory(db_path)()
    try:
        conn.execute(
            "CREATE TABLE tasks (id TEXT PRIMARY KEY, ip TEXT NOT NULL, created_at TEXT, processing_options TEXT)"
        )
        rows = (
            ("paper", json.dumps({"request_meta": {"format_mode": "paper"}})),
            ("official", json.dumps({"request_meta": {"format_mode": "official"}})),
            ("unknown", json.dumps({"request_meta": {"format_mode": "other"}})),
            ("missing", json.dumps({"request_meta": {"processing_mode": "smart"}})),
            ("invalid", "{"),
        )
        conn.executemany(
            "INSERT INTO tasks(id,ip,created_at,processing_options) VALUES(?,?,?,?)",
            [(task_id, "127.0.0.1", "2026-09-01", options) for task_id, options in rows],
        )
        conn.commit()
    finally:
        conn.close()

    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.database"):
        initialize_web_database(_connect_factory(db_path), threading.Lock(), lambda _conn: None)

    conn = _connect_factory(db_path)()
    try:
        values = dict(conn.execute("SELECT id,format_mode FROM tasks").fetchall())
        marker = conn.execute("SELECT value FROM settings WHERE key=?", (TASK_FORMAT_MODE_BACKFILL_KEY,)).fetchone()
    finally:
        conn.close()

    assert values == {"paper": "paper", "official": "official", "unknown": "", "missing": "", "invalid": ""}
    assert marker["value"] == "done"
    failure = next(record for record in caplog.records if getattr(record, "event", "") == "web.database.task_mode_backfill.decode.failed")
    assert failure.error_type == "JSONDecodeError"
    assert failure.exception_chain == "JSONDecodeError"


def test_task_format_mode_backfill_runs_once(tmp_path: Path) -> None:
    db_path = tmp_path / "format-mode-backfill-once.db"
    initialize_web_database(_connect_factory(db_path), threading.Lock(), lambda _conn: None)

    conn = _connect_factory(db_path)()
    try:
        conn.execute(
            "INSERT INTO tasks(id,ip,processing_options) VALUES(?,?,?)",
            ("late-legacy-row", "127.0.0.1", json.dumps({"request_meta": {"format_mode": "paper"}})),
        )
        conn.commit()
    finally:
        conn.close()

    initialize_web_database(_connect_factory(db_path), threading.Lock(), lambda _conn: None)

    conn = _connect_factory(db_path)()
    try:
        row = conn.execute("SELECT format_mode FROM tasks WHERE id='late-legacy-row'").fetchone()
    finally:
        conn.close()

    assert row["format_mode"] == ""


def test_initialize_web_database_hashes_legacy_admin_sessions_without_invalidating_cookies(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy-admin-sessions.db"
    conn = _connect_factory(db_path)()
    try:
        conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT DEFAULT '')")
        conn.execute(
            """CREATE TABLE admin_sessions(
                session_id TEXT PRIMARY KEY, csrf_token TEXT NOT NULL,
                user_agent TEXT DEFAULT '', remote_ip TEXT DEFAULT '',
                created_at INTEGER NOT NULL, last_seen_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            )"""
        )
        conn.execute(
            "INSERT INTO admin_sessions VALUES(?,?,?,?,?,?,?)",
            ("legacy-cookie-token", "legacy-csrf", "ua", "127.0.0.1", 1, 2, 100),
        )
        conn.commit()
    finally:
        conn.close()

    connect = _connect_factory(db_path)
    initialize_web_database(connect, threading.Lock(), lambda _conn: None)
    initialize_web_database(connect, threading.Lock(), lambda _conn: None)

    conn = connect()
    try:
        stored = conn.execute("SELECT session_id FROM admin_sessions").fetchone()[0]
        marker = conn.execute(
            "SELECT value FROM settings WHERE key=?", (ADMIN_SESSION_HASH_MIGRATION_KEY,)
        ).fetchone()[0]
    finally:
        conn.close()
    session = get_admin_session(
        "legacy-cookie-token", connect=connect, sql_lock=threading.Lock(),
        ttl_seconds=60, now_func=lambda: 10,
    )

    assert stored == admin_session_hash("legacy-cookie-token")
    assert marker == "done"
    assert session["session_id"] == "legacy-cookie-token"
    assert session["csrf_token"] == "legacy-csrf"
    assert session["expires_at"] == 70
