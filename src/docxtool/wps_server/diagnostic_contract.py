"""Field allowlist shared by the WPS client and diagnostic intake."""

from __future__ import annotations

import re

from .validation import validate_machine_code

SCHEMA_VERSION = "wps-format-diagnostic-v1"
MAX_BYTES = 4096
DIAGNOSTIC_ID = re.compile(r"[0-9a-f]{32}")
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,160}")
VERSION = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,4}")
PHASES = {
    "unknown": "阶段未确认",
    "prepare": "排版准备",
    "config_load": "载入排版配置",
    "legacy_conversion": "旧格式转换",
    "import": "导入",
    "recognition": "导入与识别",
    "recognition_relay": "识别中转",
    "engine_export": "排版导出",
    "integrity_validation": "输出完整性校验",
    "commit": "提交结果",
    "reopen": "重开结果",
    "finalize": "收尾",
    "rollback": "回滚",
    "host_replaced": "宿主会话切换",
}
# Values are stable, already-emitted WPS codes. Free text never enters the payload.
ERROR_PHASES = {
    "WPS_COMMAND_BUSY": "prepare",
    "WPS_FORMAT_BUSY": "prepare",
    "WPS_FORMAT_CONFIG_FAILED": "config_load",
    "WPS_FORMAT_CONFIG_INVALID": "config_load",
    "WPS_LEGACY_UPGRADE_TARGET_EXISTS": "legacy_conversion",
    "WPS_LEGACY_INPUT_INVALID": "legacy_conversion",
    "WPS_FORMAT_IMPORT_FAILED": "import",
    "WPS_FORMAT_EXPORT_FAILED": "engine_export",
    "WPS_FORMAT_INTEGRITY_FAILED": "integrity_validation",
    "WPS_FORMAT_SCOPE_BIND_FAILED": "prepare",
    "PAPER_IMPORT_FAILED": "import",
    "PAPER_RENDER_FAILED": "engine_export",
    "WPS_DOCUMENT_PREFLIGHT_FAILED": "prepare",
    "WPS_DOCUMENT_OPEN_FAILED": "reopen",
    "WPS_DOCUMENT_REOPEN_TIMEOUT": "reopen",
    "WPS_FORMAT_FAILED": "unknown",
    "PAPER_APPLY_FAILED": "unknown",
    "WPS_RELAY_FAILED": "recognition_relay",
    "WPS_RELAY_INVALID": "recognition_relay",
    "WPS_RELAY_RATE_LIMITED": "recognition_relay",
    "WPS_RELAY_RESPONSE_INVALID": "recognition_relay",
    "WPS_RELAY_SERIALIZATION_FAILED": "recognition_relay",
    "WPS_RELAY_TOO_LARGE": "recognition_relay",
    "WPS_PUBLIC_SERVER_UNAVAILABLE": "recognition_relay",
    "WPS_TRANSACTION_BACKUP_FAILED": "commit",
    "WPS_NATIVE_READBACK_MISMATCH": "finalize",
    "WPS_TRANSACTION_RECOVERY_REQUIRED": "rollback",
    "WPS_FORMAT_RECOVERY_REQUIRED": "rollback",
    "WPS_DOCUMENT_CHANGED_DURING_FORMAT": "unknown",
    "WPS_HOST_CONTEXT_REPLACED": "host_replaced",
    "WPS_HOST_OUTCOME_UNKNOWN": "host_replaced",
    "WPS_COMMAND_FAILED": "unknown",
}
ERROR_TYPES = {
    "BadZipFile", "ConnectionAbortedError", "ConnectionRefusedError",
    "ConnectionResetError", "DocxIntegrityError", "Error", "FileNotFoundError", "KeyError", "OSError",
    "OfficialDocumentStageError", "PackageNotFoundError", "PermissionError",
    "PublicApiError", "RuntimeError", "TimeoutError", "TypeError", "ValueError",
    "XMLSyntaxError",
}
RECOVERIES = {"rolled_back", "no_transaction", "recovery_required"}
SOURCE_FORMATS = {"doc", "docx", "wps"}
TRANSACTION_STATES = {"preparing", "conversion_pending", "prepared", "commit_started", "committed"}
REQUIRED = {
    "schema_version", "diagnostic_id", "request_id", "machine_code",
    "command", "outcome", "stage", "app_version", "platform", "duration_ms", "finished_at",
}
OPTIONAL_ENUMS = {
    "error_code": ERROR_PHASES,
    "error_type": ERROR_TYPES,
    "recovery": RECOVERIES,
    "transaction_state": TRANSACTION_STATES,
    "source_format": SOURCE_FORMATS,
}


def validate_diagnostic(payload: object) -> dict:
    """Accept only the bounded v1 projection and return an owned copy."""
    if not isinstance(payload, dict) or not REQUIRED <= payload.keys() <= REQUIRED | OPTIONAL_ENUMS.keys() | {"wps_version"}:
        raise ValueError("invalid diagnostic fields")
    for field, pattern in (("diagnostic_id", DIAGNOSTIC_ID), ("request_id", REQUEST_ID), ("app_version", VERSION)):
        value = payload[field]
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise ValueError("invalid diagnostic identifier")
    validate_machine_code(payload["machine_code"])
    if payload["schema_version"] != SCHEMA_VERSION or payload["command"] not in ("apply", "paper_apply"):
        raise ValueError("invalid diagnostic command")
    if payload["outcome"] not in ("failed", "unknown") or payload["platform"] not in ("win32", "linux"):
        raise ValueError("invalid diagnostic state")
    if not isinstance(payload["stage"], str) or payload["stage"] not in PHASES:
        raise ValueError("invalid diagnostic stage")
    if payload["outcome"] == "unknown" and payload["stage"] != "host_replaced":
        # Native Undo may return without a provably restored snapshot. This
        # is an UNKNOWN rollback outcome even when the host never changed.
        if not (payload["stage"] == "rollback" and payload.get("error_code") in (
                "WPS_TRANSACTION_RECOVERY_REQUIRED", "WPS_FORMAT_RECOVERY_REQUIRED")):
            raise ValueError("invalid unknown outcome stage")
    for field, low, high in (("duration_ms", 0, 86_400_000), ("finished_at", 1, 253402300799)):
        value = payload[field]
        if type(value) is not int or not low <= value <= high:
            raise ValueError("invalid diagnostic measurement")
    for field, allowed in OPTIONAL_ENUMS.items():
        if field in payload and (not isinstance(payload[field], str) or payload[field] not in allowed):
            raise ValueError("invalid diagnostic evidence")
    if "wps_version" in payload and (
        not isinstance(payload["wps_version"], str) or not VERSION.fullmatch(payload["wps_version"])
    ):
        raise ValueError("invalid WPS version")
    return dict(payload)
