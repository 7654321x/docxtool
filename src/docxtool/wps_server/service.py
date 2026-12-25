"""Public WPS machine-code registration, without accounts or credentials."""

from __future__ import annotations

import logging
import re

from docxtool.version import package_version
from .config import WPS_CLIENT_DOWNLOAD_PAGE
from .validation import validate_app_version, validate_machine_code, validate_machine_identify_payload

LOGGER = logging.getLogger("docx_tool.wps")


class WpsServiceError(RuntimeError):
    def __init__(self, code: str, message: str, status: int) -> None:
        self.code = code
        self.message = message
        self.status = status
        super().__init__(code)


def client_version() -> dict:
    """Return public WPS client version metadata without account information."""
    return {
        "latest_version": package_version(),
        "download_page": WPS_CLIENT_DOWNLOAD_PAGE,
        "release_notes": [],
    }


def record_machine_format(payload, *, connect_func, sql_lock, now_func) -> dict:
    """Record client-reported terminal metadata; machine labels are untrusted."""
    fields = {"request_id", "machine_code", "command", "status", "duration_ms", "finished_at",
              "paragraph_count", "document_name", "app_version", "error_code"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise WpsServiceError("WPS_TASK_INVALID", "排版记录格式无效", 400)
    request_id = payload["request_id"]
    machine = payload["machine_code"]
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", request_id):
        raise WpsServiceError("WPS_TASK_INVALID", "排版记录编号无效", 400)
    validate_machine_code(machine)
    validate_app_version(payload["app_version"])
    if payload["command"] not in ("apply", "paper_apply") or payload["status"] not in ("success", "failed"):
        raise WpsServiceError("WPS_TASK_INVALID", "排版记录状态无效", 400)
    duration = payload["duration_ms"]
    paragraphs = payload["paragraph_count"]
    if type(duration) is not int or not 0 <= duration <= 86400000 or (paragraphs is not None and (type(paragraphs) is not int or not 0 <= paragraphs <= 1000000)):
        raise WpsServiceError("WPS_TASK_INVALID", "排版记录数值无效", 400)
    for key, limit in (("document_name", 255), ("app_version", 40), ("error_code", 100)):
        if not isinstance(payload[key], str) or len(payload[key]) > limit or any(ord(c) < 32 for c in payload[key]):
            raise WpsServiceError("WPS_TASK_INVALID", "排版记录文本无效", 400)
    if "/" in payload["document_name"] or "\\" in payload["document_name"]:
        raise WpsServiceError("WPS_TASK_INVALID", "排版记录文件名无效", 400)
    finished = payload["finished_at"]
    if type(finished) is not int or not 0 < finished <= 253402300799:
        raise WpsServiceError("WPS_TASK_INVALID", "排版记录时间无效", 400)
    values = (request_id, machine, payload["command"], payload["status"], finished - duration // 1000,
              finished, duration, paragraphs, payload["document_name"], payload["app_version"], payload["error_code"])
    with sql_lock:
        conn = connect_func()
        try:
            if conn.execute("SELECT 1 FROM wps_format_requests WHERE request_id=?", (request_id,)).fetchone():
                raise WpsServiceError("WPS_TASK_CONFLICT", "排版记录编号冲突", 409)
            conn.execute("""INSERT OR IGNORE INTO wps_machine_format_requests
                (request_id,machine_code,command,status,requested_at,finished_at,duration_ms,
                 paragraph_count,document_name,app_version,error_code) VALUES (?,?,?,?,?,?,?,?,?,?,?)""", values)
            row = conn.execute("SELECT machine_code,command,status,duration_ms,paragraph_count,document_name,app_version,error_code,finished_at FROM wps_machine_format_requests WHERE request_id=?", (request_id,)).fetchone()
            if tuple(row) != (machine, payload["command"], payload["status"], duration, paragraphs, payload["document_name"], payload["app_version"], payload["error_code"], finished):
                raise WpsServiceError("WPS_TASK_CONFLICT", "排版记录编号冲突", 409)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    return {"request_id": request_id, "recorded": True}


MACHINE_REGISTRY_MAX_RECORDS = 100_000  # preserve old rows; refuse over-capacity inserts


def identify_machine(
    payload, *, connect_func, sql_lock, now_func,
) -> dict:
    """Record a caller-supplied machine label, without account authorization.

    Never return, inherit or modify any historical user/device/session record.
    """
    if not isinstance(payload, dict) or "device_secret" in payload:
        raise WpsServiceError(
            "MACHINE_IDENTIFY_METADATA_ONLY", "机器登记仅接受非机密设备元数据", 400,
        )
    data = validate_machine_identify_payload(payload)
    now = int(now_func())
    with sql_lock:
        conn = connect_func()
        try:
            conn.execute("BEGIN IMMEDIATE")
            exists = conn.execute(
                "SELECT 1 FROM wps_machine_registry WHERE machine_code=?",
                (data["machine_code"],),
            ).fetchone()
            if exists is None and conn.execute(
                "SELECT COUNT(*) FROM wps_machine_registry"
            ).fetchone()[0] >= MACHINE_REGISTRY_MAX_RECORDS:
                raise WpsServiceError(
                    "MACHINE_REGISTRY_CAPACITY", "机器登记容量已达上限", 503,
                )
            conn.execute(
                """INSERT INTO wps_machine_registry
                   (machine_code,device_name,platform,app_version,first_seen_at,last_seen_at,seen_count)
                   VALUES (?,?,?,?,?,?,1)
                   ON CONFLICT(machine_code) DO UPDATE SET
                     -- Caller-supplied code is not proof of device ownership.
                     -- Keep initial public labels; only update last version/seen.
                     app_version=excluded.app_version,
                     last_seen_at=excluded.last_seen_at,
                     seen_count=wps_machine_registry.seen_count+1""",
                (data["machine_code"], data["device_name"], data["platform"],
                 data["app_version"], now, now),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    return {"machine_code": data["machine_code"], "recorded": True}
