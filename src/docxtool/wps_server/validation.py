"""Validation for current public WPS machine-code registration only.

No legacy username, password, device-secret, notification or session helpers.
"""
from __future__ import annotations

import re

_MACHINE_CODE_RE = re.compile(r"^DCT-[0-9A-F]{4}(?:-[0-9A-F]{4}){3}$")
_APP_VERSION_RE = re.compile(r"^[A-Za-z0-9._+-]{1,40}$")


class WpsValidationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(code)


def require_object_fields(payload: dict, *, required, optional=()) -> None:
    if not isinstance(payload, dict):
        raise WpsValidationError("WPS_JSON_INVALID", "请求体必须是 JSON 对象")
    missing = set(required) - set(payload)
    if missing:
        raise WpsValidationError("WPS_FIELD_REQUIRED", "缺少必填字段")
    if set(payload) - (set(required) | set(optional)):
        raise WpsValidationError("WPS_UNKNOWN_FIELD", "请求包含未知字段")


def validate_machine_code(value: object) -> str:
    if not isinstance(value, str) or _MACHINE_CODE_RE.fullmatch(value) is None:
        raise WpsValidationError("MACHINE_CODE_INVALID", "机器码格式无效")
    return value


def validate_app_version(value: object) -> str:
    if not isinstance(value, str) or not _APP_VERSION_RE.fullmatch(value):
        raise WpsValidationError("APP_VERSION_INVALID", "插件版本格式无效")
    return value


def validate_machine_identify_payload(value: object) -> dict:
    """Validate strictly public machine metadata; no credential parameters."""
    require_object_fields(
        value,
        required=("machine_code", "device_name", "platform", "app_version"),
    )
    result = {"machine_code": validate_machine_code(value["machine_code"])}
    for field, maximum in (("device_name", 100), ("platform", 40)):
        item = value[field]
        if (not isinstance(item, str) or not item or
                item != item.strip() or len(item) > maximum):
            raise WpsValidationError("DEVICE_FIELD_INVALID", "设备信息字段无效")
        result[field] = item
    result["app_version"] = validate_app_version(value["app_version"])
    return result
