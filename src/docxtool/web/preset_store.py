"""预设模板数据库读写辅助。"""

from __future__ import annotations

import logging
import re
import uuid
import json
from typing import Any, Callable

from docxtool.document.diagnostics import log_event


_LOGGER = logging.getLogger("docx_tool.web.presets")


class PresetVersionConflict(ValueError):
    """Raised when a client writes against an older server template version."""

    code = "TEMPLATE_VERSION_CONFLICT"

    def __init__(self, current: dict):
        self.current = current
        self.current_version = int(current.get("version") or 0)
        self.current_updated_at = str(current.get("updated_at") or "")
        super().__init__(f"{self.code}: 模板版本冲突")


def _fallback_row_to_dict(row: Any, include_config: bool = False) -> dict:
    data = dict(row) if row is not None else {}
    if include_config:
        try:
            data["config_json"] = json.loads(data.get("config_json") or "{}")
        except (TypeError, ValueError) as exc:
            log_event(
                _LOGGER,
                logging.WARNING,
                "web.preset.config.decode.failed",
                "已保存模板配置解析失败，回退为空配置",
                module="web",
                component="presets",
                fields={"stage": "fallback_preset_json_decode"},
                error=exc,
            )
            data["config_json"] = {}
    else:
        data.pop("config_json", None)
    data.pop("owner_id", None)
    return data


def append_preset_change(conn, row: Any, operation: str, *, version: int, changed_at: str, row_to_dict, json_dumps) -> None:
    """Append one durable change record without exposing owner data in its payload."""
    payload = row_to_dict(row, True) if row is not None else {}
    payload["version"] = int(version)
    payload["updated_at"] = changed_at
    if operation == "delete":
        payload["deleted"] = True
        payload["base_version"] = int(row["version"] or 1) if row is not None else max(0, int(version) - 1)
    conn.execute(
        """INSERT INTO preset_changes
           (preset_id, owner_id, visibility, operation, version, changed_at, payload_json)
           VALUES (?,?,?,?,?,?,?)""",
        (
            str(payload.get("id") or row["id"]),
            str(row["owner_id"] or "") if row is not None else "",
            str(row["visibility"] or "private") if row is not None else "private",
            operation,
            int(version),
            changed_at,
            json_dumps(payload),
        ),
    )


def _ensure_change_table(conn) -> None:
    """Keep direct store tests and old databases usable before app bootstrap runs."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS preset_changes (
             sequence INTEGER PRIMARY KEY AUTOINCREMENT,
             preset_id TEXT NOT NULL, owner_id TEXT DEFAULT '', visibility TEXT DEFAULT 'private',
             operation TEXT NOT NULL, version INTEGER DEFAULT 0, changed_at TEXT NOT NULL,
             payload_json TEXT DEFAULT '{}'
           )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_preset_changes_owner_sequence ON preset_changes(owner_id, sequence)")


def list_presets(
    owner_id: str = "",
    *,
    connect: Callable[[], Any],
    sql_lock,
    row_to_dict: Callable[[Any, bool], dict],
) -> list:
    """传入 owner ID、数据库依赖和行转换函数，返回该 owner 可见的预设模板列表。"""
    with sql_lock:
        conn = connect()
        try:
            rows = conn.execute(
                """SELECT id, name, description, is_system, is_default, visibility,
                          version, created_at, updated_at
                   FROM presets
                   WHERE is_system=1 OR visibility='public' OR (visibility='private' AND owner_id=?)
                   ORDER BY is_default DESC, is_system DESC, updated_at DESC, name ASC""",
                (owner_id or "",),
            ).fetchall()
        finally:
            conn.close()
    return [row_to_dict(row, False) for row in rows]


def get_preset(
    preset_id: str,
    owner_id: str = "",
    public_only: bool = False,
    *,
    connect: Callable[[], Any],
    sql_lock,
    row_to_dict: Callable[[Any, bool], dict],
) -> dict:
    """传入模板 ID、owner ID 和可见性限制，返回带配置的模板字典或空字典。"""
    with sql_lock:
        conn = connect()
        try:
            if public_only:
                row = conn.execute(
                    "SELECT * FROM presets WHERE id=? AND (is_system=1 OR visibility='public')",
                    (preset_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    """SELECT * FROM presets
                       WHERE id=? AND (is_system=1 OR visibility='public' OR (visibility='private' AND owner_id=?))""",
                    (preset_id, owner_id or ""),
                ).fetchone()
        finally:
            conn.close()
    if not row:
        return {}
    return row_to_dict(row, True)


def insert_preset(
    name: str,
    description: str,
    config_json: dict,
    is_system: bool = False,
    is_default: bool = False,
    preset_id: str = "",
    owner_id: str = "",
    visibility: str = "public",
    *,
    connect: Callable[[], Any],
    sql_lock,
    normalize_id: Callable[[str], str],
    normalize_name: Callable[[str], str],
    validate_config: Callable[[dict], dict],
    json_dumps: Callable[[dict], str],
    now_func: Callable[[], str],
    get_one: Callable[[str, str, bool], dict],
    row_to_dict: Callable[[Any, bool], dict] | None = None,
) -> dict:
    """传入模板字段和数据库依赖，插入模板并返回新模板详情。"""
    preset_id = normalize_id(preset_id) if preset_id else f"tpl_{uuid.uuid4().hex[:12]}"
    name = normalize_name(name)
    normalized = validate_config(config_json)
    payload = json_dumps(normalized)
    visibility = "private" if visibility == "private" else "public"
    owner_id = str(owner_id or "").strip() if visibility == "private" else ""
    if visibility == "private" and not re.fullmatch(r"usr_[0-9a-f]{32}", owner_id):
        raise ValueError("TEMPLATE_OWNER_INVALID: 模板所有者无效")
    now = now_func()
    with sql_lock:
        conn = connect()
        try:
            _ensure_change_table(conn)
            row = conn.execute(
                """SELECT id FROM presets
                   WHERE lower(name)=lower(?) AND id<>? AND visibility=? AND owner_id=?""",
                (name, preset_id, visibility, owner_id),
            ).fetchone()
            if row:
                raise ValueError("TEMPLATE_NAME_CONFLICT: 已存在同名模板，请先重命名")
            existing = conn.execute("SELECT * FROM presets WHERE id=?", (preset_id,)).fetchone()
            if existing:
                raise ValueError("TEMPLATE_ID_CONFLICT: 模板 ID 已存在")
            tombstone = conn.execute(
                "SELECT sequence FROM preset_changes WHERE preset_id=? AND operation='delete' LIMIT 1",
                (preset_id,),
            ).fetchone()
            if tombstone:
                raise ValueError("TEMPLATE_ID_TOMBSTONED: 已删除模板不能复用原 ID")
            conn.execute(
                """INSERT INTO presets
                   (id, name, description, config_json, is_system, is_default, owner_id, visibility,
                    version, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    preset_id,
                    name,
                    description or "",
                    payload,
                    1 if is_system else 0,
                    1 if is_default else 0,
                    owner_id,
                    visibility,
                    1,
                    now,
                    now,
                ),
            )
            inserted = conn.execute("SELECT * FROM presets WHERE id=?", (preset_id,)).fetchone()
            append_preset_change(
                conn,
                inserted,
                "upsert",
                version=1,
                changed_at=now,
                row_to_dict=row_to_dict or _fallback_row_to_dict,
                json_dumps=json_dumps,
            )
            conn.commit()
        finally:
            conn.close()
    return get_one(preset_id, owner_id, visibility == "public")


def update_preset(
    preset_id: str,
    name: str,
    description: str,
    config_json: dict,
    owner_id: str = "",
    public_only: bool = True,
    *,
    connect: Callable[[], Any],
    sql_lock,
    normalize_id: Callable[[str], str],
    normalize_name: Callable[[str], str],
    validate_config: Callable[[dict], dict],
    json_dumps: Callable[[dict], str],
    now_func: Callable[[], str],
    get_one: Callable[[str, str, bool], dict],
    base_version: int | None = None,
    row_to_dict: Callable[[Any, bool], dict] | None = None,
) -> dict:
    """传入模板 ID、更新字段和数据库依赖，更新模板并返回更新后的详情。"""
    preset_id = normalize_id(preset_id)
    name = normalize_name(name)
    normalized = validate_config(config_json)
    payload = json_dumps(normalized)
    now = now_func()
    with sql_lock:
        conn = connect()
        try:
            _ensure_change_table(conn)
            if public_only:
                row = conn.execute(
                    "SELECT * FROM presets WHERE id=? AND (is_system=1 OR visibility='public')",
                    (preset_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM presets WHERE id=? AND visibility='private' AND owner_id=?",
                    (preset_id, owner_id or ""),
                ).fetchone()
            if not row:
                raise ValueError("TEMPLATE_NOT_FOUND: 模板不存在")
            if base_version is not None and int(base_version) != int(row["version"] or 1):
                raise PresetVersionConflict((row_to_dict or _fallback_row_to_dict)(row, True))
            dup = conn.execute(
                """SELECT id FROM presets
                   WHERE lower(name)=lower(?) AND id<>? AND visibility=? AND owner_id=?""",
                (name, preset_id, row["visibility"] or "public", row["owner_id"] or ""),
            ).fetchone()
            if dup:
                raise ValueError("TEMPLATE_NAME_CONFLICT: 已存在同名模板，请先重命名")
            version = int(row["version"] or 1) + 1
            conn.execute(
                """UPDATE presets SET
                   name=?, description=?, config_json=?, version=?, updated_at=?
                   WHERE id=?""",
                (name, description or "", payload, version, now, preset_id),
            )
            updated = conn.execute("SELECT * FROM presets WHERE id=?", (preset_id,)).fetchone()
            append_preset_change(
                conn,
                updated,
                "upsert",
                version=version,
                changed_at=now,
                row_to_dict=row_to_dict or _fallback_row_to_dict,
                json_dumps=json_dumps,
            )
            conn.commit()
        finally:
            conn.close()
    return get_one(preset_id, owner_id, public_only)


def delete_preset(
    preset_id: str,
    owner_id: str = "",
    public_only: bool = True,
    *,
    connect: Callable[[], Any],
    sql_lock,
    normalize_id: Callable[[str], str],
    row_to_dict: Callable[[Any, bool], dict] | None = None,
    json_dumps: Callable[[dict], str] | None = None,
    now_func: Callable[[], str] | None = None,
    base_version: int | None = None,
) -> dict:
    """传入模板 ID、owner ID 和可见性限制，删除允许删除的模板并返回删除结果。"""
    preset_id = normalize_id(preset_id)
    with sql_lock:
        conn = connect()
        try:
            _ensure_change_table(conn)
            if public_only:
                row = conn.execute(
                    "SELECT * FROM presets WHERE id=? AND (is_system=1 OR visibility='public')",
                    (preset_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM presets WHERE id=? AND visibility='private' AND owner_id=?",
                    (preset_id, owner_id or ""),
                ).fetchone()
            if not row:
                if base_version is not None:
                    if public_only:
                        tombstone = conn.execute(
                            """SELECT version, changed_at, payload_json FROM preset_changes
                               WHERE preset_id=? AND operation='delete' AND visibility='public'
                               ORDER BY sequence DESC LIMIT 1""",
                            (preset_id,),
                        ).fetchone()
                    else:
                        tombstone = conn.execute(
                            """SELECT version, changed_at, payload_json FROM preset_changes
                               WHERE preset_id=? AND operation='delete' AND owner_id=?
                               ORDER BY sequence DESC LIMIT 1""",
                            (preset_id, owner_id or ""),
                        ).fetchone()
                    if tombstone:
                        deleted_version = int(tombstone["version"] or 0)
                        try:
                            tombstone_payload = json.loads(tombstone["payload_json"] or "{}")
                        except (TypeError, ValueError) as exc:
                            log_event(
                                _LOGGER,
                                logging.WARNING,
                                "web.preset.tombstone.decode.failed",
                                "已删除模板变更记录解析失败，使用兼容版本回退",
                                module="web",
                                component="presets",
                                fields={"stage": "preset_tombstone_decode"},
                                error=exc,
                            )
                            tombstone_payload = {}
                        expected_base = int(tombstone_payload.get("base_version") or max(0, deleted_version - 1))
                        if int(base_version) in {expected_base, deleted_version}:
                            return {"deleted": True, "id": preset_id}
                raise ValueError("TEMPLATE_NOT_FOUND: 模板不存在")
            if row["is_system"]:
                raise ValueError("TEMPLATE_SYSTEM_LOCKED: 系统模板不能删除")
            if base_version is not None and int(base_version) != int(row["version"] or 1):
                raise PresetVersionConflict((row_to_dict or _fallback_row_to_dict)(row, True))
            changed_at = now_func() if now_func else str(row["updated_at"] or "")
            version = int(row["version"] or 1) + 1
            if row_to_dict and json_dumps:
                append_preset_change(conn, row, "delete", version=version, changed_at=changed_at, row_to_dict=row_to_dict, json_dumps=json_dumps)
            conn.execute("DELETE FROM presets WHERE id=?", (preset_id,))
            conn.commit()
        finally:
            conn.close()
    return {"deleted": True, "id": preset_id}


def sync_presets(
    owner_id: str = "",
    cursor: str | int | None = None,
    *,
    connect: Callable[[], Any],
    sql_lock,
    row_to_dict: Callable[[Any, bool], dict],
    json_loads: Callable[[str], dict],
) -> dict:
    """Return a full or incremental owner-scoped preset change set."""
    try:
        requested_cursor = max(0, int(cursor or 0))
    except (TypeError, ValueError):
        requested_cursor = 0
    owner_id = str(owner_id or "")
    with sql_lock:
        conn = connect()
        try:
            _ensure_change_table(conn)
            latest_row = conn.execute("SELECT COALESCE(MAX(sequence),0) AS sequence FROM preset_changes").fetchone()
            latest = int(latest_row["sequence"] if latest_row else 0)
            changes: list[dict] = []
            if requested_cursor <= 0:
                rows = conn.execute(
                    """SELECT * FROM presets
                       WHERE is_system=1 OR visibility='public' OR (visibility='private' AND owner_id=?)
                       ORDER BY updated_at ASC, id ASC""",
                    (owner_id,),
                ).fetchall()
                for row in rows:
                    payload = row_to_dict(row, True)
                    payload["operation"] = "upsert"
                    changes.append(payload)
                deleted_rows = conn.execute(
                    """SELECT preset_id, version, changed_at, payload_json
                       FROM preset_changes
                       WHERE operation='delete' AND (visibility='public' OR owner_id=?)
                       ORDER BY sequence ASC""",
                    (owner_id,),
                ).fetchall()
                for row in deleted_rows:
                    payload = _decode_change_payload(row, json_loads)
                    payload.update({"id": payload.get("id") or row["preset_id"], "operation": "delete", "deleted": True})
                    changes.append(payload)
                full_sync = True
            else:
                rows = conn.execute(
                    """SELECT sequence, operation, preset_id, version, changed_at, payload_json,
                              owner_id, visibility
                       FROM preset_changes
                       WHERE sequence>? AND (visibility='public' OR owner_id=?)
                       ORDER BY sequence ASC""",
                    (requested_cursor, owner_id),
                ).fetchall()
                for row in rows:
                    payload = _decode_change_payload(row, json_loads)
                    payload.update({"id": payload.get("id") or row["preset_id"], "operation": row["operation"], "version": int(row["version"] or 0), "updated_at": row["changed_at"]})
                    if row["operation"] == "delete":
                        payload["deleted"] = True
                    changes.append(payload)
                full_sync = False
        finally:
            conn.close()
    return {"cursor": str(latest), "full_sync": full_sync, "changes": changes}


def _decode_change_payload(row: Any, json_loads: Callable[[str], dict]) -> dict:
    try:
        value = json_loads(row["payload_json"] or "{}")
    except (TypeError, ValueError) as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.preset.change_payload.decode.failed",
            "模板同步变更记录解析失败，回退为空变更",
            module="web",
            component="presets",
            fields={"stage": "preset_change_payload_decode"},
            error=exc,
        )
        return {}
    if not isinstance(value, dict):
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.preset.change_payload.decode.invalid_shape",
            "模板同步变更记录结构无效，回退为空变更",
            module="web",
            component="presets",
            fields={"stage": "preset_change_payload_shape"},
        )
        return {}
    return dict(value)
