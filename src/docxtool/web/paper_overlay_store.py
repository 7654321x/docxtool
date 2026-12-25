"""Owner-scoped persistence and change tracking for Paper Web overlays."""

from __future__ import annotations

import logging
from typing import Any, Callable

from docxtool.document.diagnostics import log_event


_LOGGER = logging.getLogger("docx_tool.web.paper")


class PaperOverlayVersionConflict(ValueError):
    code = "PAPER_OVERLAY_VERSION_CONFLICT"

    def __init__(self, current: dict):
        self.current = current
        self.current_version = int(current.get("version") or 0)
        self.current_updated_at = str(current.get("updated_at") or "")
        super().__init__(f"{self.code}: 论文模板覆盖版本冲突")


def _ensure_tables(conn) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS paper_overlays (
             owner_id TEXT NOT NULL, template_id TEXT NOT NULL, overlay_json TEXT NOT NULL,
             version INTEGER DEFAULT 1, updated_at TEXT NOT NULL,
             PRIMARY KEY (owner_id, template_id)
           )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS paper_overlay_changes (
             sequence INTEGER PRIMARY KEY AUTOINCREMENT, owner_id TEXT NOT NULL,
             template_id TEXT NOT NULL, operation TEXT NOT NULL, version INTEGER DEFAULT 0,
             changed_at TEXT NOT NULL, overlay_json TEXT DEFAULT '{}'
           )"""
    )


def _decode(value: str, json_loads: Callable[[str], Any]) -> dict:
    try:
        decoded = json_loads(value or "{}")
    except (TypeError, ValueError) as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.paper.overlay.decode.failed",
            "论文模板覆盖配置解析失败，回退为空配置",
            module="web",
            component="paper",
            fields={"stage": "overlay_json_decode"},
            error=exc,
        )
        return {}
    if not isinstance(decoded, dict):
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.paper.overlay.decode.invalid_shape",
            "论文模板覆盖配置结构无效，回退为空配置",
            module="web",
            component="paper",
            fields={"stage": "overlay_json_shape"},
        )
        return {}
    return dict(decoded)


def upsert_overlay(
    owner_id: str,
    template_id: str,
    overlay: dict,
    *,
    connect: Callable[[], Any],
    sql_lock,
    validate_overlay: Callable[[str, dict], Any],
    json_dumps: Callable[[dict], str],
    now_func: Callable[[], str],
    json_loads: Callable[[str], Any],
    base_version: int | None = None,
) -> dict:
    owner_id = str(owner_id or "").strip()
    template_id = str(template_id or "").strip()
    if not owner_id or not template_id or not isinstance(overlay, dict):
        raise ValueError("PAPER_FORMAT_CONFIG_INVALID: 论文格式覆盖无效")
    validate_overlay(template_id, overlay)
    now = now_func()
    with sql_lock:
        conn = connect()
        try:
            _ensure_tables(conn)
            row = conn.execute(
                "SELECT * FROM paper_overlays WHERE owner_id=? AND template_id=?",
                (owner_id, template_id),
            ).fetchone()
            if row is None:
                tombstone = conn.execute(
                    """SELECT version, changed_at FROM paper_overlay_changes
                       WHERE owner_id=? AND template_id=? AND operation='delete'
                       ORDER BY sequence DESC LIMIT 1""",
                    (owner_id, template_id),
                ).fetchone()
                if tombstone:
                    tombstone_version = int(tombstone["version"] or 0)
                    if base_version is None or int(base_version) != tombstone_version:
                        raise PaperOverlayVersionConflict({
                            "template_id": template_id,
                            "overlay": {},
                            "version": tombstone_version,
                            "updated_at": str(tombstone["changed_at"] or ""),
                            "deleted": True,
                        })
                    current_version = tombstone_version
                else:
                    current_version = 0
            else:
                current_version = int(row["version"] or 0)
            if base_version is not None and int(base_version) != current_version:
                current = {
                    "template_id": template_id,
                    "overlay": _decode(row["overlay_json"], json_loads) if row else {},
                    "version": current_version,
                    "updated_at": str(row["updated_at"] or "") if row else "",
                }
                raise PaperOverlayVersionConflict(current)
            version = current_version + 1
            payload = json_dumps(overlay)
            conn.execute(
                """INSERT INTO paper_overlays(owner_id, template_id, overlay_json, version, updated_at)
                   VALUES(?,?,?,?,?)
                   ON CONFLICT(owner_id, template_id) DO UPDATE SET
                     overlay_json=excluded.overlay_json, version=excluded.version, updated_at=excluded.updated_at""",
                (owner_id, template_id, payload, version, now),
            )
            conn.execute(
                """INSERT INTO paper_overlay_changes(owner_id, template_id, operation, version, changed_at, overlay_json)
                   VALUES(?,?,?,?,?,?)""",
                (owner_id, template_id, "upsert", version, now, payload),
            )
            conn.commit()
        finally:
            conn.close()
    return {"template_id": template_id, "overlay": overlay, "version": version, "updated_at": now}


def delete_overlay(
    owner_id: str,
    template_id: str,
    *,
    connect: Callable[[], Any],
    sql_lock,
    json_dumps: Callable[[dict], str],
    now_func: Callable[[], str],
    json_loads: Callable[[str], Any],
    base_version: int | None = None,
) -> dict:
    owner_id = str(owner_id or "").strip()
    template_id = str(template_id or "").strip()
    now = now_func()
    with sql_lock:
        conn = connect()
        try:
            _ensure_tables(conn)
            row = conn.execute(
                "SELECT * FROM paper_overlays WHERE owner_id=? AND template_id=?",
                (owner_id, template_id),
            ).fetchone()
            current_version = int(row["version"] or 0) if row else 0
            if row is None:
                tombstone = conn.execute(
                    """SELECT version, changed_at FROM paper_overlay_changes
                       WHERE owner_id=? AND template_id=? AND operation='delete'
                       ORDER BY sequence DESC LIMIT 1""",
                    (owner_id, template_id),
                ).fetchone()
                if tombstone:
                    deleted_version = int(tombstone["version"] or 0)
                    if base_version is None or int(base_version) in {deleted_version, max(0, deleted_version - 1)}:
                        return {
                            "deleted": True,
                            "template_id": template_id,
                            "version": deleted_version,
                            "updated_at": str(tombstone["changed_at"] or ""),
                        }
                    raise PaperOverlayVersionConflict({
                        "template_id": template_id,
                        "overlay": {},
                        "version": deleted_version,
                        "updated_at": str(tombstone["changed_at"] or ""),
                        "deleted": True,
                    })
            if base_version is not None and int(base_version) != current_version:
                raise PaperOverlayVersionConflict({
                    "template_id": template_id,
                    "overlay": _decode(row["overlay_json"], json_loads) if row else {},
                    "version": current_version,
                    "updated_at": str(row["updated_at"] or "") if row else "",
                })
            version = current_version + 1
            conn.execute("DELETE FROM paper_overlays WHERE owner_id=? AND template_id=?", (owner_id, template_id))
            conn.execute(
                """INSERT INTO paper_overlay_changes(owner_id, template_id, operation, version, changed_at, overlay_json)
                   VALUES(?,?,?,?,?,?)""",
                (owner_id, template_id, "delete", version, now, json_dumps({})),
            )
            conn.commit()
        finally:
            conn.close()
    return {"deleted": True, "template_id": template_id, "version": version, "updated_at": now}


def sync_overlays(
    owner_id: str,
    cursor: str | int | None = None,
    *,
    connect: Callable[[], Any],
    sql_lock,
    json_loads: Callable[[str], Any],
) -> dict:
    try:
        requested = max(0, int(cursor or 0))
    except (TypeError, ValueError):
        requested = 0
    owner_id = str(owner_id or "").strip()
    with sql_lock:
        conn = connect()
        try:
            _ensure_tables(conn)
            latest_row = conn.execute("SELECT COALESCE(MAX(sequence),0) AS sequence FROM paper_overlay_changes").fetchone()
            latest = int(latest_row["sequence"] if latest_row else 0)
            if requested <= 0:
                rows = conn.execute(
                    "SELECT * FROM paper_overlays WHERE owner_id=? ORDER BY updated_at ASC, template_id ASC",
                    (owner_id,),
                ).fetchall()
                changes = [
                    {"operation": "upsert", "template_id": row["template_id"], "overlay": _decode(row["overlay_json"], json_loads), "version": int(row["version"] or 0), "updated_at": row["updated_at"]}
                    for row in rows
                ]
                deleted = conn.execute(
                    "SELECT * FROM paper_overlay_changes WHERE owner_id=? AND operation='delete' ORDER BY sequence ASC",
                    (owner_id,),
                ).fetchall()
                changes.extend({"operation": "delete", "template_id": row["template_id"], "version": int(row["version"] or 0), "updated_at": row["changed_at"], "deleted": True} for row in deleted)
                full_sync = True
            else:
                rows = conn.execute(
                    "SELECT * FROM paper_overlay_changes WHERE owner_id=? AND sequence>? ORDER BY sequence ASC",
                    (owner_id, requested),
                ).fetchall()
                changes = []
                for row in rows:
                    changes.append({
                        "operation": row["operation"], "template_id": row["template_id"],
                        "overlay": _decode(row["overlay_json"], json_loads) if row["operation"] == "upsert" else {},
                        "version": int(row["version"] or 0), "updated_at": row["changed_at"],
                        "deleted": row["operation"] == "delete",
                    })
                full_sync = False
        finally:
            conn.close()
    return {"cursor": str(latest), "full_sync": full_sync, "changes": changes}
