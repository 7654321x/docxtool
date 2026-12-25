"""Task status, download, and log route handlers for the Web app."""

from __future__ import annotations

import logging
import os
import time
from typing import Any
from urllib.parse import parse_qs

from docxtool.document.diagnostics import log_event


_STATUS_METRICS_LOGGER = logging.getLogger("docx_tool.web.status_metrics")


def handle_status(
    handler: Any,
    task_id: str,
    *,
    is_safe_uuid,
    invalid_task_id_error,
    task_not_found_error,
    principal,
    public_task_state,
    parsed=None,
    max_wait_ms: int = 5000,
    poll_interval_seconds: float = 0.2,
    monotonic=time.monotonic,
    sleep=time.sleep,
) -> None:
    """发送公开任务状态；DEBUG 记录仅含耗时、查询次数、返回状态的匿名指标。"""
    started_at = monotonic()
    if not is_safe_uuid(task_id):
        handler._json_error_fields(invalid_task_id_error())
        return
    principal_data = principal(handler.headers, handler.client_address)
    owner_id = principal_data["owner_id"]

    query = parse_qs(getattr(parsed, "query", "") or "", keep_blank_values=True)
    try:
        requested_wait_ms = int((query.get("wait_ms") or ["0"])[-1] or 0)
    except (TypeError, ValueError):
        requested_wait_ms = 0
    wait_ms = max(0, min(int(max_wait_ms), requested_wait_ms))
    known_status = str((query.get("known_status") or [""])[-1] or "")
    known_phase = str((query.get("known_phase") or [""])[-1] or "")

    state_reads = 0

    def load_state() -> dict:
        nonlocal state_reads
        state_reads += 1
        return dict(public_task_state(task_id, owner_id) or {})

    task = load_state()
    if not task:
        handler._json_error_fields(task_not_found_error())
        return

    terminal_statuses = {"done", "error", "failed", "timeout", "interrupted", "expired"}
    can_wait = (
        wait_ms > 0
        and known_status
        and str(task.get("status", "") or "") not in terminal_statuses
        and str(task.get("status", "") or "") == known_status
        and (not known_phase or str(task.get("phase", "") or "") == known_phase)
    )
    if can_wait:
        deadline = monotonic() + (wait_ms / 1000)
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            sleep(min(max(0.02, poll_interval_seconds), remaining))
            next_task = load_state()
            if not next_task:
                task = {}
                break
            task = next_task
            current_status = str(task.get("status", "") or "")
            current_phase = str(task.get("phase", "") or "")
            if current_status != known_status or (known_phase and current_phase != known_phase):
                break
            if current_status in terminal_statuses:
                break

    if not task:
        handler._json_error_fields(task_not_found_error())
        return
    if _STATUS_METRICS_LOGGER.isEnabledFor(logging.DEBUG):
        _STATUS_METRICS_LOGGER.debug(
            "web.status.metrics | duration_ms=%d state_reads=%d requested_wait_ms=%d waited=%s final_status=%s",
            int((monotonic() - started_at) * 1000),
            state_reads,
            wait_ms,
            can_wait,
            str(task.get("status") or "unknown"),
        )
    handler._json(task)


def handle_download(
    handler: Any,
    task_id: str,
    *,
    is_safe_uuid,
    invalid_task_id_error,
    file_not_ready_error,
    file_expired_error,
    principal,
    tasks,
    tasks_lock,
    sql_lock,
    connect,
    safe_download_filename,
    content_disposition_filename,
    docx_download_headers,
    stream_file,
    path_exists=os.path.exists,
    path_getsize=os.path.getsize,
) -> None:
    """传入 handler、任务 ID、任务存储和文件回调，发送 DOCX 下载或稳定错误。"""
    if not is_safe_uuid(task_id):
        handler._json_error_fields(invalid_task_id_error())
        return
    principal_data = principal(handler.headers, handler.client_address)
    owner_id = principal_data["owner_id"]
    with tasks_lock:
        task = tasks.get(task_id)
        if task and owner_id and task.get("owner_id", "") != owner_id:
            task = None
    if not task or task.get("status") != "done":
        with sql_lock:
            conn = connect()
            row = conn.execute(
                "SELECT status, output_path, output_filename, filename FROM tasks WHERE id=? AND owner_id=?",
                (task_id, owner_id),
            ).fetchone()
            conn.close()
        if not row or row["status"] != "done":
            handler._json_error_fields(file_not_ready_error())
            return
        path = row["output_path"] or ""
        download_name = row["output_filename"] or safe_download_filename(row["filename"] or "download.docx")
    else:
        path = task.get("output_path") or task.get("output") or ""
        download_name = task.get("download_name") or safe_download_filename(task.get("filename", "download.docx"))
    if not path or not path_exists(path):
        handler._json_error_fields(file_expired_error())
        return
    try:
        file_size = path_getsize(path)
    except OSError as exc:
        log_event(
            _STATUS_METRICS_LOGGER,
            logging.WARNING,
            "web.task.download.size.failed",
            "任务下载文件大小读取失败，按文件已过期处理",
            module="web",
            component="task",
            fields={"stage": "download_size", "task_short": task_id[:8]},
            error=exc,
        )
        handler._json_error_fields(file_expired_error())
        return
    handler.send_response(200)
    for key, value in docx_download_headers(content_disposition_filename(download_name), file_size):
        handler.send_header(key, value)
    handler._set_cors_headers()
    handler._set_security_headers()
    handler.end_headers()
    stream_file(path, handler.wfile)


def read_redacted_task_log(
    task_id: str,
    *,
    is_safe_uuid,
    tasks,
    tasks_lock,
    sql_lock,
    connect,
    log_dir: str,
    redact_sensitive_log,
    path_abspath=os.path.abspath,
    path_exists=os.path.exists,
    open_text=open,
) -> tuple[object | None, str, str]:
    """Read one log under the configured log root and return its redacted text or stable absence reason."""
    if not is_safe_uuid(task_id):
        return None, "", "invalid_task_id"
    path = ""
    with tasks_lock:
        task = tasks.get(task_id)
        if task:
            filename = task.get("log_filename", "")
            if filename:
                path = os.path.join(log_dir, filename)
    with sql_lock:
        conn = connect()
        try:
            row = conn.execute(
                """SELECT filename,status,duration_ms,error_code,error_message,
                          created_at,log_path FROM tasks WHERE id=?""",
                (task_id,),
            ).fetchone()
        finally:
            conn.close()
    if not path:
        path = row["log_path"] if row else ""
    if not path:
        return row, "", "not_found"
    root = path_abspath(log_dir)
    resolved_path = path_abspath(path)
    if not resolved_path.startswith(root + os.sep) or not path_exists(resolved_path):
        return row, "", "expired"
    with open_text(resolved_path, "r", encoding="utf-8", errors="replace") as stream:
        text = redact_sensitive_log(stream.read())
    return row, text, ""


def handle_log(
    handler: Any,
    task_id: str,
    *,
    is_safe_uuid,
    invalid_task_id_error,
    log_not_found_error,
    tasks,
    tasks_lock,
    sql_lock,
    connect,
    log_dir: str,
    redact_sensitive_log,
    render_task_log_html,
    path_abspath=os.path.abspath,
    path_exists=os.path.exists,
    open_text=open,
) -> None:
    """传入 handler、任务 ID、任务存储和日志回调，发送日志 HTML 或稳定错误。"""
    if not is_safe_uuid(task_id):
        handler._json_error_fields(invalid_task_id_error())
        return
    row, log_text, error = read_redacted_task_log(
        task_id,
        is_safe_uuid=is_safe_uuid,
        tasks=tasks,
        tasks_lock=tasks_lock,
        sql_lock=sql_lock,
        connect=connect,
        log_dir=log_dir,
        redact_sensitive_log=redact_sensitive_log,
        path_abspath=path_abspath,
        path_exists=path_exists,
        open_text=open_text,
    )
    if error == "not_found":
        handler._json_error_fields(log_not_found_error())
        return
    if error == "expired":
        handler._json_error_fields(log_not_found_error(expired=True))
        return
    if error:
        handler._json_error_fields(invalid_task_id_error())
        return
    body = render_task_log_html(task_id, row, log_text)
    handler._text(body, "text/html")
