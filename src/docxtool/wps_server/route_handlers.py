"""HTTP boundary for the WPS public JSON API."""

from __future__ import annotations

import json
import logging
import time
import uuid

from .config import WPS_JSON_MAX_BYTES
from .diagnostic_contract import MAX_BYTES as DIAGNOSTIC_MAX_BYTES, validate_diagnostic
from .service import WpsServiceError, client_version, identify_machine, record_machine_format
from .relay_contract import SUMMARY_CAPABILITY, SUMMARY_SCHEMA, valid_relay_summary
from .validation import WpsValidationError, validate_machine_identify_payload

LOGGER = logging.getLogger("docx_tool.wps")
API_VERSION = "wps-api-v1"
WPS_MACHINE_IDENTIFY_WINDOW_SECONDS = 600
WPS_MACHINE_IDENTIFY_PER_MACHINE = 12
WPS_MACHINE_IDENTIFY_PER_IP = 1800  # shared NAT; still bounds rotating labels


def _request_id(handler) -> str:
    value = handler.headers.get("X-DocxTool-Request-Id", "")
    return value if value else f"srv-{uuid.uuid4().hex}"


def _envelope(data, request_id: str, now: int) -> dict:
    return {"ok": True, "api_version": API_VERSION, "request_id": request_id, "server_time": now, "data": data}


def _error(code: str, message: str, request_id: str, now: int) -> dict:
    return {"ok": False, "api_version": API_VERSION, "request_id": request_id, "server_time": now, "error": {"code": code, "message": message}}


def read_wps_json_request(handler, *, max_bytes=WPS_JSON_MAX_BYTES) -> dict:
    content_type = handler.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise WpsServiceError("WPS_CONTENT_TYPE_INVALID", "请求必须使用 JSON", 415)
    raw_length = handler.headers.get("Content-Length", "")
    try:
        length = int(raw_length)
    except ValueError as exc:
        raise WpsServiceError("WPS_JSON_INVALID", "请求长度无效", 400) from exc
    if length < 0 or length > max_bytes:
        raise WpsServiceError("WPS_REQUEST_TOO_LARGE", "请求体超过限制", 413)
    raw = handler.rfile.read(length)
    if len(raw) != length:
        raise WpsServiceError("WPS_JSON_INVALID", "请求体不完整", 400)
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WpsServiceError("WPS_JSON_INVALID", "请求体不是有效 JSON", 400) from exc
    if not isinstance(value, dict):
        raise WpsServiceError("WPS_JSON_INVALID", "请求体必须是 JSON 对象", 400)
    return value


def handle_wps_action(
    handler,
    action: str,
    *,
    connect_func,
    sql_lock,
    format_profile,
    now_func,
    client_ip_func,
    rate_allow,
    client_location_func=None,
    diagnostic_store=None,
) -> None:
    """Public machine, version, recognition relay and result routes; old endpoints return 410.

    Never import old authentication/session/notification service functions here.
    Their historical database tables remain accessible to read-only admin code.
    """
    request_id = _request_id(handler)
    started = time.monotonic()
    if action == "device_identify":
        LOGGER.info("【WPS 服务】开始接收机器登记请求 | wps.machine.identify.start | request_id=%s", request_id[:16])
    try:
        if action == "client_version":
            data = client_version()
        elif action == "recognition_relay":
            payload = read_wps_json_request(handler, max_bytes=8 * 1024 * 1024)
            if payload.get("schema_version") == SUMMARY_SCHEMA:
                valid = valid_relay_summary(payload)
            else:
                valid = (set(payload) == {"schema_version", "kind", "result"}
                         and payload["schema_version"] == "wps-recognition-relay-v1"
                         and payload["kind"] in ("official", "paper")
                         and isinstance(payload["result"], dict)
                         and set(payload["result"]) == {"encoding", "content"}
                         and payload["result"]["encoding"] == "gzip-base64"
                         and isinstance(payload["result"]["content"], str))
            if not valid:
                raise WpsServiceError("WPS_RELAY_INVALID", "识别结果格式无效", 400)
            data = payload
        elif action == "machine_format_result":
            payload = read_wps_json_request(handler, max_bytes=4096)
            data = record_machine_format(payload, connect_func=connect_func, sql_lock=sql_lock, now_func=now_func)
        elif action == "machine_format_diagnostic":
            payload = read_wps_json_request(handler, max_bytes=DIAGNOSTIC_MAX_BYTES)
            try:
                diagnostic = validate_diagnostic(payload)
            except ValueError as exc:
                raise WpsServiceError("WPS_TASK_INVALID", "排版诊断格式无效", 400) from exc
            data = diagnostic_store.record(diagnostic, now=int(now_func()))
        elif action == "device_identify":
            payload = read_wps_json_request(handler)
            # Never consume a rate bucket with malformed metadata or secrets.
            if "device_secret" in payload:
                raise WpsServiceError(
                    "MACHINE_IDENTIFY_METADATA_ONLY",
                    "机器登记仅接受非机密设备元数据", 400,
                )
            machine_code = validate_machine_identify_payload(payload)["machine_code"]
            ip = client_ip_func(handler.headers, handler.client_address)
            ip_allowed, ip_retry = rate_allow(
                "wps-machine-identify-ip", ip,
                WPS_MACHINE_IDENTIFY_WINDOW_SECONDS, WPS_MACHINE_IDENTIFY_PER_IP,
            )
            if not ip_allowed:
                raise WpsServiceError(
                    "RATE_LIMITED",
                    f"请求过于频繁，请在 {ip_retry} 秒后重试", 429,
                )
            machine_allowed, machine_retry = rate_allow(
                "wps-machine-identify-code", ip + ":" + machine_code,
                WPS_MACHINE_IDENTIFY_WINDOW_SECONDS, WPS_MACHINE_IDENTIFY_PER_MACHINE,
            )
            if not machine_allowed:
                raise WpsServiceError(
                    "RATE_LIMITED",
                    f"请求过于频繁，请在 {machine_retry} 秒后重试", 429,
                )
            data = identify_machine(
                payload, connect_func=connect_func,
                sql_lock=sql_lock, now_func=now_func,
            )
            # Public capability only. Legacy clients continue to send V1, and
            # no old account or authorization metadata is introduced.
            data[SUMMARY_CAPABILITY] = SUMMARY_SCHEMA
        else:
            raise WpsServiceError(
                "WPS_ACCOUNT_MODE_RETIRED",
                "账号与设备凭据接口已停用，WPS 仅登记机器码", 410,
            )
        handler._json(_envelope(data, request_id, int(now_func())), 200)
        LOGGER.info(
            "【WPS 服务】公网接口请求处理完成 | wps.api.%s.completed | request_id=%s duration_ms=%s",
            action, request_id[:16], int((time.monotonic() - started) * 1000),
        )
    except (WpsServiceError, WpsValidationError) as exc:
        LOGGER.warning(
            "【WPS 服务】公网请求被协议或业务校验拒绝；客户端可见原因由接口错误对象返回 "
            "| wps.api.%s.failed | request_id=%s error_code=%s duration_ms=%s",
            action, request_id[:16], exc.code,
            int((time.monotonic() - started) * 1000),
        )
        handler._json(
            _error(exc.code, exc.message, request_id, int(now_func())),
            getattr(exc, "status", 400),
        )
    except Exception as exc:
        # Raw exception traceback may contain user-controlled paths or values.
        from docxtool.document.diagnostics.logging import log_event, log_failure_evidence
        from docxtool.logging_evidence import failure_description

        log_failure_evidence(
            LOGGER, "wps.api.request.failed.diagnostic", exc,
            module="wps", component="api",
            fields={"request_id": request_id[:16], "stage": "request_handling",
                    "duration_ms": int((time.monotonic() - started) * 1000)},
        )
        log_event(
            LOGGER, logging.ERROR, "wps.api.request.failed",
            "WPS 公网请求处理失败；" + failure_description(exc) +
            "；已保留同请求现场诊断供排查",
            module="wps", component="api",
            fields={"request_id": request_id[:16],
                    "duration_ms": int((time.monotonic() - started) * 1000)},
        )
        handler._json(
            _error("WPS_DATABASE_FAILED", "WPS 服务处理失败", request_id, int(now_func())),
            500,
        )
