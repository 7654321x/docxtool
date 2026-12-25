"""DOCX 上传路由处理辅助。

本模块只负责 HTTP 上传请求的限流、落盘、DOCX 安全校验和任务入队编排；实际识别、
排版和导出仍由后台任务处理，不在这里执行。
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

from docxtool.document.diagnostics.logging import log_event, log_failure_evidence
from docxtool.logging_evidence import failure_description


_LOGGER = logging.getLogger("docx_tool.web.upload")


def file_md5(path: str, *, chunk_size: int = 1024 * 1024) -> str:
    """传入文件路径和分块大小，返回该文件内容的 MD5 十六进制字符串。"""
    digest = hashlib.md5()
    with open(path, "rb") as file_obj:
        while True:
            chunk = file_obj.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _send_format_config_error(handler, error: Any) -> None:
    """传入 handler 和格式配置异常对象，按旧 JSON 错误合同发送响应。"""
    handler._json_error(
        error.code,
        error.message,
        error.status,
        field=error.field,
        reason=error.reason,
    )


def _restore_connection_timeout(connection, old_timeout: object) -> None:
    """传入连接对象和旧超时值，尽力恢复连接超时并返回 None。"""
    if old_timeout is None:
        return
    try:
        connection.settimeout(old_timeout)
    except Exception as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.upload.connection_timeout.restore.failed",
            "上传结束后恢复连接超时设置失败",
            module="web",
            component="upload",
            fields={"stage": "connection_timeout_restore"},
            error=exc,
        )


def _web_device_id_from_headers(headers) -> str:
    """Return a validated browser-generated Web device ID, never a hardware identifier."""
    value = str(headers.get("X-DocxTool-Web-Device-ID", "") or "").strip()
    return value if re.fullmatch(r"device_[A-Za-z0-9_-]{8,64}", value) else ""


def handle_upload_raw(
    handler,
    *,
    principal: Callable[[Any, Any], dict[str, object]],
    client_ip: Callable[[Any, Any], str],
    is_ip_banned: Callable[[str], bool],
    upload_limit_exceeded: Callable[[str], bool],
    allow_upload: Callable[[str], bool],
    logger,
    upload_ip_banned_error: Callable[[], tuple[str, str, int] | tuple[str, str, int, int]],
    upload_limit_exceeded_error: Callable[[], tuple[str, str, int] | tuple[str, str, int, int]],
    upload_rate_limited_error: Callable[[], tuple[str, str, int] | tuple[str, str, int, int]],
    decode_format_config: Callable[[Any], dict | None],
    format_config_error_type: type[Exception],
    upload_request_meta: Callable[[Any], dict[str, object]],
    validate_requested_processing_mode: Callable[[dict | None, dict[str, object]], None],
    max_size: int,
    new_task_id: Callable[[], str],
    task_upload_dir: Callable[[str], str],
    task_upload_input_path: Callable[[str, str], str],
    upload_read_timeout_seconds: int,
    read_exact_to_file: Callable[..., int],
    timeout_errors: tuple[type[BaseException], ...],
    cleanup_incomplete_upload: Callable[[str, str], None],
    upload_timeout_error: Callable[[], tuple[str, str, int] | tuple[str, str, int, int]],
    upload_failed_error: Callable[[], tuple[str, str, int] | tuple[str, str, int, int]],
    incomplete_upload_error: Callable[[], tuple[str, str, int] | tuple[str, str, int, int]],
    validate_docx_upload: Callable[..., None],
    docx_validation_error_type: type[Exception],
    docx_validation_limits: dict[str, int],
    detect_docx_complexity: Callable[[str], list[dict[str, object]]],
    ensure_workers_started: Callable[[], None],
    enqueue_task: Callable[..., dict[str, object]],
    queue_full_error: Callable[[OverflowError], tuple[str, str, int] | tuple[str, str, int, int]],
    queued_upload_body: Callable[[str, dict[str, object], list[dict[str, object]]], dict[str, object]],
    optional_set_cookie_headers: Callable[[str], list[tuple[str, str]]],
    file_too_large_error: Callable[[], tuple[str, str, int] | tuple[str, str, int, int]],
    internal_server_error: Callable[[], tuple[str, str, int] | tuple[str, str, int, int]],
    reserve_storage: Callable[[str, int], object],
    release_storage: Callable[[str], None],
    storage_capacity_error_type: type[Exception],
    storage_capacity_error: Callable[[BaseException], tuple[str, str, int]],
    try_reserve_task_slot: Callable[[str], bool] | None = None,
    release_task_reservation: Callable[[str], None] | None = None,
) -> None:
    """传入 handler 和上传依赖，完成上传校验、落盘、入队和 JSON 响应。"""
    current_principal = principal(handler.headers, handler.client_address)
    ip = client_ip(handler.headers, handler.client_address)
    web_device_id = _web_device_id_from_headers(handler.headers)
    if is_ip_banned(ip):
        log_event(logger, logging.WARNING, "web.upload.security.ip_blocked",
                  "上传来源已被现有安全策略禁止，本次请求未进入文件读取",
                  module="web", component="upload")
        handler._json_error_fields(upload_ip_banned_error())
        return
    if upload_limit_exceeded(ip):
        log_event(logger, logging.WARNING, "web.upload.security.limit_exceeded",
                  "上传来源已经达到现行限制，本次请求被拒绝",
                  module="web", component="upload")
        handler._json_error_fields(upload_limit_exceeded_error())
        return
    if not allow_upload(ip):
        log_event(logger, logging.WARNING, "web.upload.rate_limited",
                  "上传请求触发速率限制，服务端未读取文件正文",
                  module="web", component="upload")
        handler._json_error_fields(upload_rate_limited_error())
        return

    task_id = ""
    input_path = ""
    reservation_active = False
    task_accepted = False
    try:
        request_meta = upload_request_meta(handler.headers)
        # Paper uses its own template/profile contract.  Do not decode a
        # public-document FormatConfig before the scenario validator gets a
        # chance to reject cross-mode parameters.
        is_paper = str(request_meta.get("format_mode", "official") or "official").strip().lower() == "paper"
        if is_paper:
            format_config = None
        else:
            try:
                format_config = decode_format_config(handler.headers)
            except format_config_error_type as error:
                log_event(logger, logging.WARNING, "web.upload.config.invalid",
                          "公文格式配置未通过请求校验，本次上传已拒绝；请检查配置字段要求",
                          module="web", component="upload")
                _send_format_config_error(handler, error)
                return
        try:
            validate_requested_processing_mode(format_config, request_meta)
        except format_config_error_type as error:
            log_event(logger, logging.WARNING, "web.upload.mode.invalid",
                      "上传的业务模式与格式配置不兼容，校验阶段拒绝请求",
                      module="web", component="upload")
            _send_format_config_error(handler, error)
            return

        try:
            length = int(handler.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length <= 0 or length > max_size:
            log_event(logger, logging.WARNING, "web.upload.length.invalid",
                      "上传大小不在允许范围，正文尚未读取", module="web",
                      component="upload", fields={"size_bytes": length, "limit_bytes": max_size})
            handler._json_error_fields(file_too_large_error())
            return

        task_id = new_task_id()
        task_slot_reserved = False
        if try_reserve_task_slot is not None:
            if not try_reserve_task_slot(task_id):
                log_event(logger, logging.WARNING, "web.upload.queue.full",
                          "任务队列没有可用槽位，本次上传未入队",
                          module="web", component="upload", fields={"task_short": task_id[:8]})
                handler._json_error_fields(queue_full_error(OverflowError("QUEUE_FULL: 服务器繁忙，请稍后再试")))
                return
            task_slot_reserved = True
        try:
            reserve_storage(task_id, length)
            reservation_active = True
        except storage_capacity_error_type as error:
            log_failure_evidence(logger, "web.upload.storage.reserve.failed.diagnostic", error,
                                 module="web", component="upload",
                                 fields={"stage": "reserve_storage", "task_short": task_id[:8],
                                         "size_bytes": length})
            log_event(logger, logging.WARNING, "web.upload.storage.reserve.failed",
                      "上传预留存储空间失败；" + failure_description(error) + "；请核对容量检查结果",
                      module="web", component="upload")
            if task_slot_reserved and release_task_reservation is not None:
                release_task_reservation(task_id)
                task_slot_reserved = False
            handler._json_error_fields(storage_capacity_error(error))
            return
        raw_name = unquote(handler.headers.get("X-Filename", "upload.docx"))
        os.makedirs(task_upload_dir(task_id), exist_ok=True)
        input_path = task_upload_input_path(task_id, raw_name)

        try:
            old_timeout = handler.connection.gettimeout()
        except Exception as exc:
            log_event(
                _LOGGER,
                logging.WARNING,
                "web.upload.connection_timeout.read.failed",
                "上传前读取连接超时设置失败，将跳过超时恢复",
                module="web",
                component="upload",
                fields={"stage": "connection_timeout_read"},
                error=exc,
            )
            old_timeout = None
        try:
            handler.connection.settimeout(upload_read_timeout_seconds)
            written = read_exact_to_file(
                handler.rfile,
                input_path,
                length,
                timeout=upload_read_timeout_seconds,
            )
        except timeout_errors as exc:
            log_failure_evidence(logger, "web.upload.read.timeout.diagnostic", exc,
                                 module="web", component="upload",
                                 fields={"stage": "read_upload", "task_short": task_id[:8],
                                         "size_bytes": length, "timeout_seconds": upload_read_timeout_seconds})
            log_event(logger, logging.ERROR, "web.upload.read.timeout",
                      "上传正文读取阶段超时；请检查请求实际耗时与连接状态",
                      module="web", component="upload")
            if task_slot_reserved and release_task_reservation is not None:
                release_task_reservation(task_id)
                task_slot_reserved = False
            cleanup_incomplete_upload(task_id, input_path)
            handler._json_error_fields(upload_timeout_error())
            return
        except Exception as exc:
            log_failure_evidence(logger, "web.upload.read.failed.diagnostic", exc,
                                 module="web", component="upload",
                                 fields={"stage": "read_upload", "task_short": task_id[:8],
                                         "size_bytes": length})
            log_event(logger, logging.ERROR, "web.upload.read.failed",
                      "上传流读取未完成；" + failure_description(exc) + "；请核对读取阶段诊断",
                      module="web", component="upload")
            if task_slot_reserved and release_task_reservation is not None:
                release_task_reservation(task_id)
                task_slot_reserved = False
            cleanup_incomplete_upload(task_id, input_path)
            handler._json_error_fields(upload_failed_error())
            return
        finally:
            _restore_connection_timeout(handler.connection, old_timeout)

        if written != length:
            log_event(logger, logging.ERROR, "web.upload.read.incomplete",
                      "上传正文实际接收字节数与声明长度不一致，拒绝提交",
                      module="web", component="upload",
                      fields={"task_short": task_id[:8], "written_bytes": written,
                              "size_bytes": length})
            if task_slot_reserved and release_task_reservation is not None:
                release_task_reservation(task_id)
                task_slot_reserved = False
            cleanup_incomplete_upload(task_id, input_path)
            handler._json_error_fields(incomplete_upload_error())
            return

        try:
            validate_docx_upload(input_path, max_upload_bytes=max_size, **docx_validation_limits)
        except docx_validation_error_type as error:
            log_failure_evidence(logger, "web.upload.validation.failed.diagnostic", error,
                                 module="web", component="upload",
                                 fields={"stage": "docx_validation", "task_short": task_id[:8],
                                         "size_bytes": written})
            log_event(logger, logging.WARNING, "web.upload.validation.failed",
                      "DOCX 文件未通过上传安全校验；请核对格式与限制条件",
                      module="web", component="upload")
            if task_slot_reserved and release_task_reservation is not None:
                release_task_reservation(task_id)
                task_slot_reserved = False
            cleanup_incomplete_upload(task_id, input_path)
            handler._json_error(error.code, error.message, error.status)
            return

        compatibility_warnings = detect_docx_complexity(input_path)
        # Content hashes, client-supplied filenames and free-form template names
        # must not be copied into diagnostic logs. Preserve operational counts.
        log_event(logger, logging.INFO, "web.upload.validated",
                  "DOCX 上传内容和安全校验完成，准备进入后台任务队列",
                  module="web", component="upload",
                  fields={"task_short": task_id[:8], "written_bytes": written,
                          "size_bytes": length, "config_provided": bool(format_config),
                          "warning_count": len(compatibility_warnings)})

        ensure_workers_started()
        try:
            info = enqueue_task(
                task_id,
                input_path,
                raw_name,
                ip,
                handler.headers.get("User-Agent", ""),
                format_config=format_config,
                request_meta=request_meta,
                compatibility_warnings=compatibility_warnings,
                owner_id=current_principal["owner_id"],
                web_device_id=web_device_id,
            )
            task_slot_reserved = False
            task_accepted = True  # Accepted source is now owned by the queued task.
        except OverflowError as error:
            log_failure_evidence(logger, "web.upload.queue.enqueue.failed.diagnostic", error,
                                 module="web", component="upload",
                                 fields={"stage": "enqueue", "task_short": task_id[:8]})
            log_event(logger, logging.WARNING, "web.upload.queue.enqueue.failed",
                      "上传文件校验通过，但提交任务队列失败；请查看队列容量诊断",
                      module="web", component="upload")
            if task_slot_reserved and release_task_reservation is not None:
                release_task_reservation(task_id)
                task_slot_reserved = False
            cleanup_incomplete_upload(task_id, input_path)
            handler._json_error_fields(queue_full_error(error))
            return

        log_event(logger, logging.INFO, "web.upload.queued",
                  "上传任务已成功入队，后续由后台 Worker 处理",
                  module="web", component="upload", fields={"task_short": task_id[:8]})
        payload = queued_upload_body(task_id, info, compatibility_warnings)
        handler._json(payload, extra_headers=optional_set_cookie_headers(current_principal.get("cookie", "")))
    except Exception as exc:
        log_failure_evidence(logger, "web.upload.request.failed.diagnostic", exc,
                             module="web", component="upload",
                             fields={"stage": "response" if task_accepted else "upload_request",
                                     "task_short": task_id[:8] if task_id else ""})
        if task_accepted:
            # HTTP responses can fail after a successful enqueue. Never erase
            # a worker-owned source file or attempt a second HTTP response.
            log_event(logger, logging.WARNING, "web.upload.response.failed.after_queue",
                      "任务已成功入队，但上传 HTTP 响应发送失败；保留任务与源文件",
                      module="web", component="upload", fields={"task_short": task_id[:8]})
            return
        if 'task_slot_reserved' in locals() and task_slot_reserved and release_task_reservation is not None:
            try:
                release_task_reservation(task_id)
            except Exception as release_exc:
                log_failure_evidence(logger, "web.upload.reservation.release.failed.diagnostic",
                                     release_exc, module="web", component="upload",
                                     fields={"stage": "release_reservation",
                                             "task_short": task_id[:8] if task_id else ""})
        try:
            if task_id:
                cleanup_incomplete_upload(task_id, input_path)
        except Exception as cleanup_exc:
            log_failure_evidence(logger, "web.upload.cleanup.failed.diagnostic",
                                 cleanup_exc, module="web", component="upload",
                                 fields={"stage": "cleanup", "task_short": task_id[:8]})
        log_event(logger, logging.ERROR, "web.upload.request.failed",
                  "上传请求发生意外错误，未确认任务入队；请核对现场状态、清理和预留容量诊断",
                  module="web", component="upload")
        handler._json_error_fields(internal_server_error())
    finally:
        if reservation_active:
            release_storage(task_id)
