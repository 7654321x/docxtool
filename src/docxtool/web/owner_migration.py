"""匿名 owner 资源迁移辅助。"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable

from docxtool.document.diagnostics import log_event


_LOGGER = logging.getLogger("docx_tool.web.owner_migration")


def is_anonymous_owner_id(value: str) -> bool:
    """传入 owner ID 字符串，返回它是否符合匿名用户 ID 形态。"""
    return bool(re.fullmatch(r"usr_[0-9a-f]{32}", str(value or "")))


def migrate_anonymous_owner(conn, anonymous_id: str, user_id: str, *, now_func: Callable[[], str] | None = None) -> None:
    """传入已开启事务的连接、匿名 ID 和用户 ID，将匿名任务/私人模板归属迁移给用户。"""
    if not is_anonymous_owner_id(anonymous_id):
        return
    changed_at = now_func or _migration_timestamp
    conn.execute("UPDATE tasks SET owner_id=? WHERE owner_id=?", (user_id, anonymous_id))
    existing_names = {
        str(row["name"]).casefold()
        for row in conn.execute(
            "SELECT name FROM presets WHERE owner_id=? AND visibility='private'",
            (user_id,),
        ).fetchall()
    }
    migrating = conn.execute(
        "SELECT * FROM presets WHERE owner_id=? AND visibility='private' ORDER BY created_at,id",
        (anonymous_id,),
    ).fetchall()
    for row in migrating:
        original = str(row["name"] or "个人模板")
        candidate = original
        suffix = 2
        while candidate.casefold() in existing_names:
            candidate = f"{original}（导入 {suffix}）"
            suffix += 1
        if candidate != original:
            conn.execute("UPDATE presets SET name=? WHERE id=?", (candidate, row["id"]))
        existing_names.add(candidate.casefold())
    conn.execute("UPDATE presets SET owner_id=? WHERE owner_id=? AND visibility='private'", (user_id, anonymous_id))
    for row in migrating:
        migrated = conn.execute("SELECT * FROM presets WHERE id=? AND owner_id=? AND visibility='private'", (row["id"], user_id)).fetchone()
        if migrated is not None:
            _append_preset_migration_change(conn, migrated, changed_at())
    if _table_exists(conn, "paper_overlays"):
        migrating_overlays = conn.execute(
            "SELECT * FROM paper_overlays WHERE owner_id=? ORDER BY template_id",
            (anonymous_id,),
        ).fetchall()
        for row in migrating_overlays:
            current = conn.execute(
                "SELECT 1 FROM paper_overlays WHERE owner_id=? AND template_id=?",
                (user_id, row["template_id"]),
            ).fetchone()
            if current is not None:
                conn.execute(
                    "DELETE FROM paper_overlays WHERE owner_id=? AND template_id=?",
                    (anonymous_id, row["template_id"]),
                )
                continue
            conn.execute(
                "UPDATE paper_overlays SET owner_id=? WHERE owner_id=? AND template_id=?",
                (user_id, anonymous_id, row["template_id"]),
            )
            migrated = conn.execute(
                "SELECT * FROM paper_overlays WHERE owner_id=? AND template_id=?",
                (user_id, row["template_id"]),
            ).fetchone()
            if migrated is not None and _table_exists(conn, "paper_overlay_changes"):
                _append_paper_overlay_migration_change(conn, migrated, changed_at())


def _table_exists(conn, table_name: str) -> bool:
    """传入事务连接和表名，返回可选迁移表是否存在。"""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _migration_timestamp() -> str:
    """Return an ISO timestamp for a migration-generated change-feed row."""
    return datetime.now(timezone.utc).isoformat()


def _preset_migration_payload(row: Any) -> dict:
    payload = dict(row)
    payload.pop("owner_id", None)
    payload["is_system"] = bool(payload.get("is_system"))
    payload["is_default"] = bool(payload.get("is_default"))
    try:
        payload["config_json"] = json.loads(payload.get("config_json") or "{}")
    except (TypeError, ValueError) as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.owner_migration.preset_config.decode.failed",
            "匿名模板配置解析失败，迁移时保留空配置并记录诊断",
            module="web",
            component="owner_migration",
            fields={"stage": "anonymous_preset_config_decode"},
            error=exc,
        )
        payload["config_json"] = {}
    return payload


def _row_value(row: Any, key: str, default: Any = None) -> Any:
    """Read an optional legacy column without weakening the current schema contract."""
    keys = row.keys() if hasattr(row, "keys") else ()
    return row[key] if key in keys else default


def _append_preset_migration_change(conn, row: Any, changed_at: str) -> None:
    payload = _preset_migration_payload(row)
    version = int(_row_value(row, "version", 1) or 0)
    payload["version"] = version
    payload["updated_at"] = changed_at
    conn.execute(
        """INSERT INTO preset_changes
           (preset_id, owner_id, visibility, operation, version, changed_at, payload_json)
           VALUES (?,?,?,?,?,?,?)""",
        (
            str(row["id"]),
            str(row["owner_id"] or ""),
            str(row["visibility"] or "private"),
            "upsert",
            version,
            changed_at,
            json.dumps(payload, ensure_ascii=False),
        ),
    )


def _append_paper_overlay_migration_change(conn, row: Any, changed_at: str) -> None:
    conn.execute(
        """INSERT INTO paper_overlay_changes
           (owner_id, template_id, operation, version, changed_at, overlay_json)
           VALUES (?,?,?,?,?,?)""",
        (
            str(row["owner_id"]),
            str(row["template_id"]),
            "upsert",
            int(_row_value(row, "version", 1) or 0),
            changed_at,
            str(row["overlay_json"] or "{}"),
        ),
    )


def migrate_anonymous_resources(
    anonymous_id: str,
    user_id: str,
    *,
    connect: Callable[[], Any],
    sql_lock,
    now_func: Callable[[], str] | None = None,
) -> None:
    """传入匿名 ID、用户 ID 和数据库依赖，开启事务并迁移该匿名 owner 的资源。"""
    with sql_lock:
        conn = connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            migrate_anonymous_owner(conn, anonymous_id, user_id, now_func=now_func)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
