"""Preset template validation and serialization helpers."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Mapping

from docxtool.document.configuration.validation import load_rules_and_settings
from docxtool.document.diagnostics import log_event
from docxtool.web.preset_defaults import page_settings_to_dict


_LOGGER = logging.getLogger("docx_tool.web.presets")


def normalize_template_name(name: str) -> str:
    """传入外部模板名称，返回压缩空白后的合法名称；非法时抛出 ValueError。"""
    cleaned = re.sub(r"\s+", " ", str(name or "")).strip()
    if not cleaned:
        raise ValueError("TEMPLATE_NAME_REQUIRED: 模板名称不能为空")
    if len(cleaned) > 80:
        raise ValueError("TEMPLATE_NAME_TOO_LONG: 模板名称不能超过 80 个字符")
    return cleaned


def normalize_template_id(value: str) -> str:
    """传入外部模板 ID，返回仅含安全字符的模板 ID；非法时抛出 ValueError。"""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip())
    cleaned = cleaned.strip("._-")
    if not cleaned:
        raise ValueError("TEMPLATE_ID_INVALID: 模板 ID 无效")
    if len(cleaned) > 80:
        raise ValueError("TEMPLATE_ID_TOO_LONG: 模板 ID 不能超过 80 个字符")
    return cleaned


def validate_template_config(config_obj: Mapping[str, Any], *, core_feature_defaults: Mapping[str, Any]) -> dict:
    """传入模板配置和核心功能默认值，返回可持久化的归一化模板配置。"""
    if not isinstance(config_obj, Mapping):
        raise ValueError("TEMPLATE_CONFIG_INVALID: config_json 必须是 JSON 对象")
    rules, settings, features = load_rules_and_settings(dict(config_obj))
    styles = []
    source_rows = config_obj.get("styles")
    for index, rule in enumerate(rules):
        source = source_rows[index] if isinstance(source_rows, list) and index < len(source_rows) else {}
        source = source if isinstance(source, dict) else {}
        style = {
            "name": rule.level_name,
            "font": rule.font,
            "size": rule.font_size_label,
            "bold": rule.bold,
            "pattern": rule.numbering_pattern,
            "lang": rule.language,
            "indent": rule.first_line_indent,
            "align": rule.alignment,
            "spacing_before": rule.spacing_before,
            "spacing_after": rule.spacing_after,
            "line_spacing_pt": rule.line_spacing_pt,
            "left_indent": rule.left_indent,
            "right_indent": rule.right_indent,
            "page_break_before": rule.page_break_before,
        }
        # 保存继承关系而非本次计算出的值，避免下一次修改全局设置后失效。
        for side in ("before", "after"):
            key = f"spacing_{side}"
            flag = f"{key}_follow_global"
            if flag in source:
                style[flag] = source[flag]
            if source.get(flag) or key not in source:
                del style[key]
        if not rule.first_line_indent_explicit:
            del style["indent"]
        if not rule.left_indent_explicit:
            del style["left_indent"]
        if not rule.right_indent_explicit:
            del style["right_indent"]
        if index in (6, 7) and not rule.font_size_explicit:
            del style["size"]
        if index == 16 or "glossary_label_font" in source:
            style["glossary_label_font"] = rule.glossary_label_font
        styles.append(style)
    normalized = {
        "schema_version": int(config_obj.get("schema_version", 1) or 1),
        "styles": styles,
        "page": page_settings_to_dict(settings),
        "letterhead": features["letterhead"],
        "chinese_line_break": features["chinese_line_break"],
        "features": {
            "key_value_follow_body": features["key_value_follow_body"],
            "page_number_enabled": features["page_number"]["enabled"],
            "numbered_bold_enabled": bool(features.get("numbered_bold_enabled", True)),
            "punctuation_enabled": bool(features.get("punctuation_enabled", True)),
        },
    }
    for key in (
        "punctuation",
        "classification",
        "numbering",
        "page_number",
        "signature_block",
        "table_format",
        "cleanup",
    ):
        normalized[key] = features.get(key, core_feature_defaults[key])
    if "processing" in config_obj:
        normalized["processing"] = features["processing"]
    for key in ("mode", "processing_mode", "preset_id", "preset_name", "template_type", "source", "output_suffix", "global"):
        if key in config_obj:
            normalized[key] = config_obj[key]
    return normalized


def preset_error_from_exception(exc: ValueError, *, not_found_status: int = 404, default_status: int = 400) -> tuple[str, str, int]:
    """传入模板 ValueError，返回稳定错误码、提示文本和 HTTP 状态码。"""
    raw = str(exc)
    code, message = raw.split(":", 1) if ":" in raw else ("TEMPLATE_INVALID", raw)
    code = code.strip() or "TEMPLATE_INVALID"
    message = message.strip()
    status = 409 if code == "TEMPLATE_VERSION_CONFLICT" else (not_found_status if code == "TEMPLATE_NOT_FOUND" else default_status)
    return code, message, status


def preset_mutation_context(owner_id: object = "", cookie_header: object = "", *, admin: bool = False) -> dict:
    """传入 owner、Cookie 和管理员标记，返回 preset 变更请求的兼容上下文。"""
    if admin:
        return {"owner_id": "", "cookie_header": "", "public_only": True, "admin": True}
    return {
        "owner_id": str(owner_id or ""),
        "cookie_header": str(cookie_header or ""),
        "public_only": False,
        "admin": False,
    }


def preset_template_origin_error() -> tuple[str, str, int]:
    """无需传入数据，返回模板请求来源校验失败的稳定错误字段。"""
    return "CSRF_INVALID", "模板请求来源校验失败", 403


def preset_user_csrf_error() -> tuple[str, str, int]:
    """无需传入数据，返回用户私有模板 CSRF 校验失败的稳定错误字段。"""
    return "CSRF_INVALID", "CSRF 校验失败", 403


def preset_row_to_dict(row: Mapping[str, Any], include_config: bool = False) -> dict:
    """传入数据库 preset 行和配置开关，返回面向 API 的脱敏模板字典。"""
    data = dict(row)
    data["is_system"] = bool(data.get("is_system"))
    data["is_default"] = bool(data.get("is_default"))
    data["visibility"] = data.get("visibility") or "public"
    data.pop("owner_id", None)
    if include_config:
        try:
            data["config_json"] = json.loads(data.get("config_json") or "{}")
        except json.JSONDecodeError as exc:
            log_event(
                _LOGGER,
                logging.WARNING,
                "web.preset.config.decode.failed",
                "已保存模板配置解析失败，回退为空配置",
                module="web",
                component="presets",
                fields={"stage": "preset_config_json_decode"},
                error=exc,
            )
            data["config_json"] = {}
    else:
        data.pop("config_json", None)
    return data
