"""Web SQLite schema initialization and lightweight migrations."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from threading import Lock

from docxtool.document.diagnostics import log_event
from docxtool.web.preset_config import preset_row_to_dict
from docxtool.web.preset_store import append_preset_change


_LOGGER = logging.getLogger("docx_tool.web.database")


TASKS_EXTRA_COLUMNS = {
    "log_filename": "TEXT DEFAULT ''",
    "log_path": "TEXT DEFAULT ''",
    "output_dir": "TEXT DEFAULT ''",
    "output_filename": "TEXT DEFAULT ''",
    "output_path": "TEXT DEFAULT ''",
    "started_at": "TEXT DEFAULT ''",
    "finished_at": "TEXT DEFAULT ''",
    "client_ip": "TEXT DEFAULT ''",
    "error_code": "TEXT DEFAULT ''",
    "error_message": "TEXT DEFAULT ''",
    "progress": "INTEGER DEFAULT 0",
    "message": "TEXT DEFAULT ''",
    "processing_options": "TEXT DEFAULT ''",
    "preset_id": "TEXT DEFAULT ''",
    "original_filename": "TEXT DEFAULT ''",
    "safe_download_filename": "TEXT DEFAULT ''",
    "input_size": "INTEGER DEFAULT 0",
    "owner_id": "TEXT DEFAULT ''",
    "web_device_id": "TEXT DEFAULT ''",
    "ip_location": "TEXT DEFAULT ''",
    "format_mode": "TEXT NOT NULL DEFAULT ''",
}

PRESETS_EXTRA_COLUMNS = {
    "is_system": "INTEGER DEFAULT 0",
    "is_default": "INTEGER DEFAULT 0",
    "version": "INTEGER DEFAULT 1",
    "created_at": "TEXT DEFAULT (datetime('now','localtime'))",
    "updated_at": "TEXT DEFAULT (datetime('now','localtime'))",
    "owner_id": "TEXT DEFAULT ''",
    "visibility": "TEXT DEFAULT 'public'",
}

TASK_FORMAT_MODE_BACKFILL_KEY = "tasks_format_mode_backfill_v1"
ADMIN_SESSION_HASH_MIGRATION_KEY = "admin_sessions_sha256_v1"
DEFAULT_SUBTITLE_SPACING_MIGRATION_KEY = "official_default_subtitle_spacing_v1"


def initialize_web_database(connect: Callable, sql_lock: Lock, seed_default_presets: Callable) -> None:
    """传入连接工厂、线程锁和默认模板种子函数，完成 Web 数据库建表、迁移和初始化。"""
    with sql_lock:
        conn = connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, ip TEXT NOT NULL, ua TEXT DEFAULT '',
                    filename TEXT DEFAULT '', file_size INTEGER DEFAULT 0,
                    doc_type TEXT DEFAULT '', paragraphs INTEGER DEFAULT 0,
                    headings INTEGER DEFAULT 0, body INTEGER DEFAULT 0,
                    duration_ms INTEGER DEFAULT 0, status TEXT DEFAULT 'pending',
                    error TEXT DEFAULT '',
                    log_filename TEXT DEFAULT '', log_path TEXT DEFAULT '',
                    output_dir TEXT DEFAULT '', output_filename TEXT DEFAULT '',
                    output_path TEXT DEFAULT '',
                    created_at TEXT DEFAULT (datetime('now','localtime')),
                    started_at TEXT DEFAULT '',
                    finished_at TEXT DEFAULT '',
                    client_ip TEXT DEFAULT '',
                    error_code TEXT DEFAULT '',
                    error_message TEXT DEFAULT '',
                    progress INTEGER DEFAULT 0,
                    message TEXT DEFAULT '',
                    processing_options TEXT DEFAULT '',
                    preset_id TEXT DEFAULT '',
                    original_filename TEXT DEFAULT '',
                    safe_download_filename TEXT DEFAULT '',
                    input_size INTEGER DEFAULT 0,
                    done_at TEXT DEFAULT '',
                    format_mode TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS daily_stats (
                    date TEXT PRIMARY KEY, total INTEGER DEFAULT 0,
                    done INTEGER DEFAULT 0, error INTEGER DEFAULT 0,
                    total_bytes INTEGER DEFAULT 0, total_ms INTEGER DEFAULT 0,
                    unique_ips INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS web_page_visits_daily (
                    date TEXT PRIMARY KEY,
                    views INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS banned_ips (
                    ip TEXT PRIMARY KEY,
                    reason TEXT DEFAULT '',
                    created_at TEXT DEFAULT (datetime('now','localtime'))
                );
                CREATE TABLE IF NOT EXISTS ip_geolocation_cache (
                    ip TEXT PRIMARY KEY,
                    location TEXT NOT NULL DEFAULT '',
                    fetched_at INTEGER NOT NULL DEFAULT 0,
                    retry_after INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS presets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    config_json TEXT NOT NULL,
                    is_system INTEGER DEFAULT 0,
                    is_default INTEGER DEFAULT 0,
                    owner_id TEXT DEFAULT '',
                    visibility TEXT DEFAULT 'public',
                    version INTEGER DEFAULT 1,
                    created_at TEXT DEFAULT (datetime('now','localtime')),
                    updated_at TEXT DEFAULT (datetime('now','localtime'))
                );
                CREATE TABLE IF NOT EXISTS preset_changes (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    preset_id TEXT NOT NULL,
                    owner_id TEXT DEFAULT '',
                    visibility TEXT DEFAULT 'private',
                    operation TEXT NOT NULL,
                    version INTEGER DEFAULT 0,
                    changed_at TEXT NOT NULL,
                    payload_json TEXT DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_preset_changes_owner_sequence
                    ON preset_changes(owner_id, sequence);
                CREATE INDEX IF NOT EXISTS idx_preset_changes_preset
                    ON preset_changes(preset_id, sequence);
                CREATE TABLE IF NOT EXISTS paper_overlays (
                    owner_id TEXT NOT NULL,
                    template_id TEXT NOT NULL,
                    overlay_json TEXT NOT NULL,
                    version INTEGER DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (owner_id, template_id)
                );
                CREATE TABLE IF NOT EXISTS paper_overlay_changes (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_id TEXT NOT NULL,
                    template_id TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    version INTEGER DEFAULT 0,
                    changed_at TEXT NOT NULL,
                    overlay_json TEXT DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_paper_overlay_changes_owner_sequence
                    ON paper_overlay_changes(owner_id, sequence);
                CREATE TABLE IF NOT EXISTS admin_sessions (
                    session_id TEXT PRIMARY KEY,
                    csrf_token TEXT NOT NULL,
                    user_agent TEXT DEFAULT '',
                    remote_ip TEXT DEFAULT '',
                    created_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, username TEXT NOT NULL, username_norm TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL, display_name TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active', created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL, last_login_at INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS user_sessions (
                    session_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, csrf_token TEXT NOT NULL,
                    created_at INTEGER NOT NULL, last_seen_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL, user_agent TEXT NOT NULL DEFAULT '', remote_ip TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS download_events (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_ip ON tasks(ip);
                CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at);
                CREATE INDEX IF NOT EXISTS idx_tasks_ip_created ON tasks(ip, created_at);
                CREATE INDEX IF NOT EXISTS idx_admin_sessions_expires ON admin_sessions(expires_at);
                CREATE INDEX IF NOT EXISTS idx_download_events_owner ON download_events(owner_id, created_at);
                """
            )
            _add_missing_columns(conn, "tasks", TASKS_EXTRA_COLUMNS)
            _add_missing_columns(conn, "presets", PRESETS_EXTRA_COLUMNS)
            _migrate_admin_session_hashes(conn)
            _backfill_task_format_mode(conn)
            _normalize_existing_preset_rows(conn)
            _migrate_default_subtitle_spacing(conn)
            _create_compatibility_indexes(conn)
            conn.commit()
            seed_default_presets(conn)
        finally:
            conn.close()


def _migrate_admin_session_hashes(conn) -> None:
    """Migrate existing raw admin session cookies to SHA-256 keys exactly once."""
    marker = conn.execute(
        "SELECT value FROM settings WHERE key=?", (ADMIN_SESSION_HASH_MIGRATION_KEY,)
    ).fetchone()
    if marker and marker[0] == "done":
        return
    rows = conn.execute("SELECT session_id FROM admin_sessions").fetchall()
    for row in rows:
        raw_id = str(row[0] or "")
        if not raw_id:
            continue
        if len(raw_id) == 64 and all(character in "0123456789abcdef" for character in raw_id):
            digest = raw_id
        else:
            digest = hashlib.sha256(raw_id.encode("utf-8")).hexdigest()
        if digest != raw_id:
            conn.execute(
                "UPDATE admin_sessions SET session_id=? WHERE session_id=?",
                (digest, raw_id),
            )
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (ADMIN_SESSION_HASH_MIGRATION_KEY, "done"),
    )


def _add_missing_columns(conn, table_name: str, columns: dict[str, str]) -> None:
    """传入连接、表名和列定义映射，为旧库补齐缺失列并返回 None。"""
    existing = _table_columns(conn, table_name)
    for name, definition in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {name} {definition}")


def _table_columns(conn, table_name: str) -> set[str]:
    """传入 SQLite 连接和表名，返回该表当前列名集合。"""
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}


def _backfill_task_format_mode(conn) -> None:
    """Recover only explicitly recorded official/paper modes from legacy task metadata."""
    marker = conn.execute(
        "SELECT value FROM settings WHERE key=?",
        (TASK_FORMAT_MODE_BACKFILL_KEY,),
    ).fetchone()
    if marker is not None and marker["value"] == "done":
        return

    rows = conn.execute(
        "SELECT rowid, processing_options FROM tasks WHERE format_mode IS NULL OR format_mode=''"
    ).fetchall()
    for row in rows:
        try:
            options = json.loads(str(row["processing_options"] or ""))
        except (TypeError, ValueError) as exc:
            log_event(
                _LOGGER,
                logging.WARNING,
                "web.database.task_mode_backfill.decode.failed",
                "历史任务处理元数据解析失败，跳过该记录的格式模式回填",
                module="web",
                component="database",
                fields={"stage": "task_format_mode_backfill"},
                error=exc,
            )
            continue
        if not isinstance(options, dict):
            continue
        request_meta = options.get("request_meta")
        if not isinstance(request_meta, dict):
            continue
        mode = str(request_meta.get("format_mode") or "").strip().lower()
        if mode in {"official", "paper"}:
            conn.execute("UPDATE tasks SET format_mode=? WHERE rowid=?", (mode, row["rowid"]))
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (TASK_FORMAT_MODE_BACKFILL_KEY, "done"),
    )


def _normalize_existing_preset_rows(conn) -> None:
    """传入 SQLite 连接，归一旧 presets 行的 owner_id 和 visibility 默认值。"""
    conn.execute("UPDATE presets SET owner_id='' WHERE owner_id IS NULL")
    conn.execute("UPDATE presets SET visibility='public' WHERE visibility IS NULL OR visibility=''")


def _migrate_default_subtitle_spacing(conn) -> None:
    """Bring the legacy built-in 1-line subtitle spacing to the bundled default."""
    marker = conn.execute(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO NOTHING",
        (DEFAULT_SUBTITLE_SPACING_MIGRATION_KEY, "done"),
    )
    if marker.rowcount == 0:
        return

    row = conn.execute(
        "SELECT * FROM presets WHERE id='official_document' AND is_system=1 AND is_default=1 "
        "AND owner_id='' AND visibility='public'",
    ).fetchone()
    if row is None:
        return

    config = preset_row_to_dict(row, include_config=True)["config_json"]
    styles = config.get("styles") if isinstance(config, dict) else None
    if not isinstance(styles, list) or len(styles) <= 14:
        return
    subtitle = styles[14]
    if not isinstance(subtitle, dict) or subtitle.get("name") != "居中小标题":
        return
    if (subtitle.get("spacing_before"), subtitle.get("spacing_after")) != (1, 1):
        return

    subtitle.update(spacing_before=0.5, spacing_after=0.5)
    conn.execute(
        "UPDATE presets SET config_json=?, version=COALESCE(version,1)+1, "
        "updated_at=datetime('now','localtime') WHERE id=?",
        (json.dumps(config, ensure_ascii=False), row["id"]),
    )
    updated = conn.execute("SELECT * FROM presets WHERE id=?", (row["id"],)).fetchone()
    append_preset_change(
        conn, updated, "upsert", version=updated["version"], changed_at=updated["updated_at"],
        row_to_dict=preset_row_to_dict, json_dumps=json.dumps,
    )


def _create_compatibility_indexes(conn) -> None:
    """传入 SQLite 连接，创建迁移后查询路径需要的兼容索引。"""
    conn.execute("CREATE INDEX IF NOT EXISTS idx_presets_owner_visibility ON presets(owner_id, visibility)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_owner_created ON tasks(owner_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_format_mode_created ON tasks(format_mode, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_user_sessions_expires ON user_sessions(expires_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_preset_changes_visibility_sequence ON preset_changes(visibility, sequence)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_paper_overlays_owner ON paper_overlays(owner_id, template_id)")
