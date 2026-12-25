"""Format-configuration request parsing helpers for upload endpoints."""

from __future__ import annotations

import base64
import binascii
import json
from urllib.parse import unquote

from docxtool.document.configuration.processing import DEFAULT_PROCESSING_STRATEGY, normalize_processing_strategy
from docxtool.document.configuration.validation import configured_processing_strategy, validate_format_config
from docxtool.document.errors import ConfigValidationError


class FormatConfigRequestError(ValueError):
    """Request-level format config error carrying a stable code and safe details."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        field: str = "",
        reason: str = "",
        status: int = 400,
    ):
        """Store stable error data from code/message inputs and expose it as ValueError."""
        self.code = code
        self.message = message
        self.field = field
        self.reason = reason
        self.status = status
        super().__init__(f"{code}: {message}")


def format_config_error(code: str, message: str, *, field: str = "", reason: str = "") -> FormatConfigRequestError:
    """Build a format-config request error from a stable code and safe message."""
    return FormatConfigRequestError(
        code,
        message,
        field=field,
        reason=reason,
        status=413 if code in {"FORMAT_CONFIG_TOO_LARGE", "PAPER_FORMAT_CONFIG_TOO_LARGE"} else 400,
    )


def decode_format_config(
    headers,
    *,
    max_header_bytes: int,
    max_json_bytes: int,
) -> dict | None:
    """Decode X-Format-Config headers, validate the config object and return it."""
    raw = headers.get("X-Format-Config", "") if headers else ""
    if not raw:
        return None
    encoding = (headers.get("X-Format-Config-Encoding", "") if headers else "").strip().lower()
    if len(raw.encode("ascii", "ignore")) > max_header_bytes:
        raise format_config_error("FORMAT_CONFIG_TOO_LARGE", "配置请求头过大", reason="配置请求头过大")
    if encoding != "base64url-json":
        raise format_config_error("FORMAT_CONFIG_INVALID", "不支持的配置编码", reason="不支持的配置编码")
    try:
        padding = "=" * (-len(raw) % 4)
        decoded = base64.urlsafe_b64decode((raw + padding).encode("ascii"))
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise format_config_error("FORMAT_CONFIG_INVALID", "配置解码失败", reason="配置解码失败") from exc
    if len(decoded) > max_json_bytes:
        raise format_config_error("FORMAT_CONFIG_TOO_LARGE", "配置内容过大", reason="配置内容过大")
    try:
        config = json.loads(decoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise format_config_error("FORMAT_CONFIG_INVALID", "配置 JSON 无效", reason="配置 JSON 无效") from exc
    if not isinstance(config, dict):
        raise format_config_error("FORMAT_CONFIG_INVALID", "配置必须是 JSON 对象", reason="配置必须是 JSON 对象")
    if "styles" not in config or "page" not in config:
        raise format_config_error("FORMAT_CONFIG_INVALID", "配置缺少 styles 或 page", reason="配置缺少 styles 或 page")
    try:
        return validate_format_config(config)
    except ConfigValidationError as exc:
        field = getattr(exc, "field", "")
        reason = getattr(exc, "reason", "") or "配置无效"
        message = f"{field}: {reason}" if field else reason
        raise format_config_error(exc.code, message, field=field, reason=reason) from exc
    except ValueError as exc:
        raise format_config_error("FORMAT_CONFIG_INVALID", "配置无效", reason="配置无效") from exc


def decode_paper_format_config(
    raw: object,
    encoding: object,
    *,
    max_header_bytes: int,
    max_json_bytes: int,
) -> dict | None:
    """Decode one sparse Web paper-template overlay without defining paper fields."""
    text = str(raw or "")
    if not text:
        return None
    if len(text.encode("ascii", "ignore")) > max_header_bytes:
        raise format_config_error("PAPER_FORMAT_CONFIG_TOO_LARGE", "论文格式设置请求头过大", reason="论文格式设置请求头过大")
    if str(encoding or "").strip().lower() != "base64url-json":
        raise format_config_error("PAPER_FORMAT_CONFIG_INVALID", "不支持的论文配置编码", reason="不支持的论文配置编码")
    try:
        padding = "=" * (-len(text) % 4)
        decoded = base64.urlsafe_b64decode((text + padding).encode("ascii"))
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise format_config_error("PAPER_FORMAT_CONFIG_INVALID", "论文配置解码失败", reason="论文配置解码失败") from exc
    if len(decoded) > max_json_bytes:
        raise format_config_error("PAPER_FORMAT_CONFIG_TOO_LARGE", "论文格式设置内容过大", reason="论文格式设置内容过大")
    try:
        config = json.loads(decoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise format_config_error("PAPER_FORMAT_CONFIG_INVALID", "论文配置 JSON 无效", reason="论文配置 JSON 无效") from exc
    if not isinstance(config, dict):
        raise format_config_error("PAPER_FORMAT_CONFIG_INVALID", "论文配置必须是 JSON 对象", reason="论文配置必须是 JSON 对象")
    return config


def upload_request_meta(headers) -> dict:
    """Read upload metadata headers and return normalized request metadata."""
    format_mode_header_present = _header_present(headers, "X-Format-Mode")
    paper_template_header_present = _header_present(headers, "X-Paper-Template-Id")
    format_config_header_present = _header_present(headers, "X-Format-Config")
    format_config_encoding_header_present = _header_present(headers, "X-Format-Config-Encoding")
    paper_config_header_present = _header_present(headers, "X-Paper-Format-Config")
    paper_config_encoding_header_present = _header_present(headers, "X-Paper-Format-Config-Encoding")
    official_options_present = any(
        _header_present(headers, name)
        for name in (
            "X-Preset-Id",
            "X-Preset-Name",
            "X-Template-Type",
            "X-Processing-Mode",
        )
    )
    return {
        "processing_mode": headers.get("X-Processing-Mode", "smart") if headers else "smart",
        "processing_mode_header_present": _header_present(headers, "X-Processing-Mode"),
        "preset_id": headers.get("X-Preset-Id", "") if headers else "",
        "preset_name": unquote(headers.get("X-Preset-Name", "")) if headers else "",
        "template_type": headers.get("X-Template-Type", "") if headers else "",
        "format_mode": (headers.get("X-Format-Mode", "official") if headers else "official").strip().lower()
        or "official",
        "paper_template_id": (headers.get("X-Paper-Template-Id", "") if headers else "").strip(),
        "format_mode_header_present": format_mode_header_present,
        "paper_template_header_present": paper_template_header_present,
        "format_config_present": format_config_header_present,
        "format_config_encoding_present": format_config_encoding_header_present,
        "paper_config_present": paper_config_header_present,
        "paper_config_encoding_present": paper_config_encoding_header_present,
        "paper_config_raw": headers.get("X-Paper-Format-Config", "") if headers else "",
        "paper_config_encoding": headers.get("X-Paper-Format-Config-Encoding", "") if headers else "",
        "official_options_present": official_options_present,
    }


def _header_present(headers, name: str) -> bool:
    """Return whether a request header exists, including headers with an empty value."""
    if not headers:
        return False
    try:
        return any(str(key).lower() == name.lower() for key in headers.keys())
    except AttributeError:
        return bool(headers.get(name, ""))


def processing_strategy_from_mode(value: object) -> str:
    """Map an external processing mode value to the internal strategy string."""
    mode = str(value or "").strip().lower()
    if not mode:
        return ""
    try:
        return normalize_processing_strategy(mode)
    except ConfigValidationError as exc:
        raise format_config_error(
            "PROCESSING_MODE_INVALID",
            "处理模式仅支持 smart、structural、strict 或 normalize",
            field="X-Processing-Mode",
            reason="处理模式无效",
        ) from exc


def validate_requested_processing_mode(
    format_config: dict | None,
    request_meta: dict,
    *,
    paper_template_validator=None,
) -> None:
    """Validate format scenario and processing mode, then normalize request metadata."""
    format_mode = str(request_meta.get("format_mode", "official") or "official").strip().lower()
    if format_mode not in {"official", "paper"}:
        raise format_config_error(
            "FORMAT_MODE_INVALID",
            "排版类型仅支持 official 或 paper",
            field="X-Format-Mode",
            reason="排版类型无效",
        )
    request_meta["format_mode"] = format_mode

    if format_mode == "paper":
        if request_meta.get("paper_config_encoding_present") and not request_meta.get("paper_config_present"):
            raise format_config_error(
                "PAPER_FORMAT_CONFIG_INVALID",
                "论文配置编码缺少对应配置",
                field="X-Paper-Format-Config-Encoding",
                reason="缺少论文配置",
            )
        if format_config is not None or request_meta.get("format_config_present"):
            raise format_config_error(
                "PAPER_FORMAT_CONFIG_FORBIDDEN",
                "论文排版不接受公文排版配置",
                field="X-Format-Config",
                reason="论文模式不得传入公文配置",
            )
        if request_meta.get("format_config_encoding_present"):
            raise format_config_error(
                "PAPER_FORMAT_CONFIG_FORBIDDEN",
                "论文排版不接受公文排版配置",
                field="X-Format-Config-Encoding",
                reason="论文模式不得传入公文配置",
            )
        if request_meta.get("official_options_present"):
            raise format_config_error(
                "PAPER_OFFICIAL_OPTIONS_FORBIDDEN",
                "论文排版不接受公文模板参数",
                field="X-Format-Mode",
                reason="论文模式不得传入公文模板参数",
            )
        template_id = str(request_meta.get("paper_template_id", "") or "").strip()
        if not template_id:
            raise format_config_error(
                "PAPER_TEMPLATE_REQUIRED",
                "请选择论文模板后再开始排版",
                field="X-Paper-Template-Id",
                reason="未选择论文模板",
            )
        if paper_template_validator is not None:
            try:
                paper_template_validator(template_id)
            except Exception as exc:
                code = str(getattr(exc, "code", "PAPER_TEMPLATE_NOT_FOUND") or "PAPER_TEMPLATE_NOT_FOUND")
                if code not in {"PAPER_TEMPLATE_INVALID", "PAPER_TEMPLATE_NOT_FOUND", "PAPER_TEMPLATE_REQUIRED"}:
                    code = "PAPER_TEMPLATE_NOT_FOUND"
                messages = {
                    "PAPER_TEMPLATE_INVALID": "所选论文模板不可用，请重新选择",
                    "PAPER_TEMPLATE_NOT_FOUND": "所选论文模板不可用，请重新选择",
                    "PAPER_TEMPLATE_REQUIRED": "请选择论文模板后再开始排版",
                }
                raise format_config_error(
                    code,
                    messages[code],
                    field="X-Paper-Template-Id",
                    reason=messages[code],
                ) from exc
        request_meta["paper_template_id"] = template_id
        paper_config = request_meta.get("paper_format_config")
        if paper_config is not None and (
            not isinstance(paper_config, dict) or paper_config.get("template_id") != template_id
        ):
            raise format_config_error(
                "PAPER_FORMAT_CONFIG_INVALID",
                "论文配置与所选模板不一致",
                field="X-Paper-Format-Config",
                reason="模板标识不一致",
            )
        request_meta["processing_strategy"] = ""
        return

    if (
        request_meta.get("paper_template_header_present")
        or request_meta.get("paper_template_id")
        or request_meta.get("paper_config_present")
        or request_meta.get("paper_config_encoding_present")
    ):
        raise format_config_error(
            "PAPER_OPTIONS_FORBIDDEN",
            "公文排版不接受论文模板参数",
            field="X-Format-Mode",
            reason="公文模式不得传入论文模板参数",
        )

    # The historic metadata default "smart" is not an explicit choice.
    # Old direct callers supplied processing_mode without a presence flag.
    requested = (
        processing_strategy_from_mode(request_meta.get("processing_mode", ""))
        if request_meta.get("processing_mode_header_present", True) else ""
    )
    try:
        configured = configured_processing_strategy(format_config or {})
    except ConfigValidationError as exc:
        raise format_config_error(
            exc.code, str(exc), field=exc.field, reason=exc.reason,
        ) from exc
    if configured and requested and configured != requested:
        raise format_config_error(
            "PROCESSING_MODE_CONFLICT",
            "X-Processing-Mode 与排版配置中的处理模式不一致",
            field="X-Processing-Mode",
            reason="处理模式冲突",
        )
    request_meta["processing_strategy"] = requested or configured or DEFAULT_PROCESSING_STRATEGY
    if configured and not requested:
        request_meta["processing_mode"] = configured
