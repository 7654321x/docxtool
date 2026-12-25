"""格式配置校验、功能开关和配置加载。"""

from __future__ import annotations

import logging

from docxtool.document.diagnostics.logging import log_event, logger
from docxtool.document.errors import ConfigValidationError
from docxtool.paths import default_format_config_path
from .processing import DEFAULT_PROCESSING_STRATEGY, normalize_processing_strategy
from .models import (
    PageSettings,
    StyleRule,
    _bool_field,
    _nonempty_string_field,
    _safe_bool,
    finite_float,
)

def validate_format_config(config_dict: dict) -> dict:
    if not isinstance(config_dict, dict):
        raise ConfigValidationError("config", "必须是 JSON 对象")
    StyleRule.from_config_dict(config_dict)
    PageSettings.from_config_dict(config_dict)
    _parse_core_feature_options(config_dict)
    normalized = dict(config_dict)
    if config_dict.get("letterhead") is not None:
        from docxtool.document.letterhead_config import normalize_letterhead_config

        normalized["letterhead"] = normalize_letterhead_config(config_dict["letterhead"])
    return normalized


def _safe_mode(field_path: str, value, allowed: set[str], default: str) -> str:
    if value is None:
        return default
    normalized = str(value).strip().lower()
    if normalized not in allowed:
        raise ConfigValidationError(field_path, f"必须是 {', '.join(sorted(allowed))} 之一")
    return normalized


def _dict_field(config_dict: dict, key: str) -> dict:
    value = config_dict.get(key, {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        legacy_enabled = _legacy_feature_enabled(key, value)
        if legacy_enabled is not None:
            return {"enabled": legacy_enabled}
        raise ConfigValidationError(key, "必须是对象或布尔值")
    return value


def _legacy_feature_enabled(field_path: str, value) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return bool(value)
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in {"1", "true", "yes", "on", "启用", "是"}:
            return True
        if raw in {"0", "false", "no", "off", "禁用", "否"}:
            return False
    return None


def _scope_options(field_path: str, value) -> dict:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ConfigValidationError(field_path, "必须是对象")
    return {
        "body": _safe_bool(value.get("body", True), True),
        "tables": _safe_bool(value.get("tables", False), False),
        "headers": _safe_bool(value.get("headers", False), False),
        "footers": _safe_bool(value.get("footers", False), False),
    }


def _parse_punctuation_options(
    punctuation: dict,
    legacy_punctuation_enabled: bool | None,
    *,
    explicit_canonical: bool,
) -> dict:
    """解析 punctuation 配置，执行 canonical-first 规则。

    - canonical punctuation.enabled 显式出现时拥有最终优先级，启用后走
      canonical 新标点引擎。
    - canonical 完全没有出现时才允许读取 legacy features.punctuation_enabled。
    - canonical 未显式时不写入 enabled 键，由下游 legacy 路径决定行为。
    """
    if explicit_canonical and "enabled" in punctuation:
        return {
            "enabled": _bool_field(
                punctuation, "enabled", "punctuation.enabled", False
            ),
            "mode": _safe_mode(
                "punctuation.mode",
                punctuation.get("mode", "safe"),
                {"off", "safe", "standard"},
                "safe",
            ),
            "scope": _scope_options(
                "punctuation.scope", punctuation.get("scope", {})
            ),
        }
    result = {
        "mode": _safe_mode(
            "punctuation.mode",
            punctuation.get("mode", "safe"),
            {"off", "safe", "standard"},
            "safe",
        ),
        "scope": _scope_options("punctuation.scope", punctuation.get("scope", {})),
    }
    if legacy_punctuation_enabled is not None:
        result["enabled"] = legacy_punctuation_enabled
    return result


def load_default_format_config() -> dict:
    """读取随包默认格式配置 JSON，作为默认 styles/page/feature 的 canonical 来源。"""
    import json as _json

    path = default_format_config_path()
    try:
        with open(str(path), "r", encoding="utf-8") as f:
            data = _json.load(f)
    except (OSError, ValueError) as exc:
        log_event(
            logger,
            logging.WARNING,
            "document.config.default_load.failed",
            "随包默认格式配置读取失败，使用空默认配置",
            module="document",
            component="configuration",
            fields={"stage": "default_format_config_load"},
            error=exc,
        )
        return {}
    if not isinstance(data, dict):
        log_event(
            logger,
            logging.WARNING,
            "document.config.default_load.invalid_shape",
            "随包默认格式配置结构无效，使用空默认配置",
            module="document",
            component="configuration",
            fields={"stage": "default_format_config_shape"},
        )
        return {}
    return data


def default_feature_options() -> dict:
    """返回随包默认配置中的 canonical 功能开关默认值（不含 processing/letterhead）。"""
    parsed = _parse_core_feature_options(
        load_default_format_config(), explicit_canonical=False
    )
    return {
        key: parsed[key]
        for key in (
            "punctuation",
            "chinese_line_break",
            "classification",
            "numbering",
            "page_number",
            "signature_block",
            "table_format",
            "cleanup",
        )
    }


def configured_processing_strategy(config_dict: dict) -> str | None:
    """Read aliases in the same priority order for uploads and the renderer.

    Missing is deliberately distinct from smart: an explicit request header
    may select strict mode when the profile has no processing preference.
    """
    processing = _dict_field(config_dict, "processing")
    raw = (
        processing.get("strategy")
        or processing.get("mode")
        or config_dict.get("processing_mode")
        or config_dict.get("mode")
    )
    return normalize_processing_strategy(raw) if raw else None


def _parse_core_feature_options(config_dict: dict, *, explicit_canonical: bool = True) -> dict:
    """解析配置中的功能开关。

    explicit_canonical=False 时（默认配置来源），canonical 字段的值只作为
    默认值存在，不视为调用方显式提供，legacy 兼容键仍可兜底。
    """
    punctuation = _dict_field(config_dict, "punctuation")
    classification = _dict_field(config_dict, "classification")
    numbering = _dict_field(config_dict, "numbering")
    page_number = _dict_field(config_dict, "page_number")
    signature_block = _dict_field(config_dict, "signature_block")
    table_format = _dict_field(config_dict, "table_format")
    chinese_line_break = _dict_field(config_dict, "chinese_line_break")
    cleanup = _dict_field(config_dict, "cleanup")
    raw_features = config_dict.get("features", {})
    legacy_page_number_enabled = None
    if isinstance(raw_features, dict) and "page_number_enabled" in raw_features:
        legacy_page_number_enabled = _safe_bool(raw_features.get("page_number_enabled"), True)
    legacy_punctuation_enabled = None
    if isinstance(raw_features, dict) and "punctuation_enabled" in raw_features:
        legacy_punctuation_enabled = _safe_bool(raw_features.get("punctuation_enabled"), True)
    if "enabled" in page_number:
        page_number_enabled = _bool_field(page_number, "enabled", "page_number.enabled", True)
    elif legacy_page_number_enabled is not None:
        page_number_enabled = legacy_page_number_enabled
    else:
        page_number_enabled = True
    processing_strategy = configured_processing_strategy(config_dict) or DEFAULT_PROCESSING_STRATEGY
    return {
        "key_value_follow_body": _bool_field(
            raw_features if isinstance(raw_features, dict) else {},
            "key_value_follow_body", "features.key_value_follow_body", False,
        ),
        "processing": {
            "strategy": processing_strategy,
        },
        "punctuation": _parse_punctuation_options(
            punctuation,
            legacy_punctuation_enabled,
            explicit_canonical=explicit_canonical,
        ),
        "classification": {
            "enabled": _safe_bool(classification.get("enabled", True), True),
            "minimum_auto_format_confidence": finite_float(
                "classification.minimum_auto_format_confidence",
                classification.get("minimum_auto_format_confidence", 0.85),
                0,
                1,
            ),
        },
        "numbering": {
            "enabled": _safe_bool(numbering.get("enabled", True), True),
            "mode": _safe_mode("numbering.mode", numbering.get("mode", "safe"), {"off", "safe"}, "safe"),
        },
        "page_number": {
            "enabled": page_number_enabled,
            "font_name": _nonempty_string_field(
                page_number, "font_name", "page_number.font_name", "宋体"
            ),
            "font_size_pt": finite_float(
                "page_number.font_size_pt",
                page_number.get("font_size_pt", 14),
                1,
                72,
            ),
            "bold": _bool_field(page_number, "bold", "page_number.bold", False),
            "style": _safe_mode(
                "page_number.style",
                page_number.get("style", "dash"),
                {"plain", "number", "page", "dash", "cn", "chinese", "cn_total", "chinese_total", "page_numpages"},
                "dash",
            ),
            "position": _safe_mode(
                "page_number.position",
                page_number.get("position", "outside"),
                {"left", "center", "centre", "right", "outside"},
                "outside",
            ),
            "first_page": _bool_field(
                page_number, "first_page", "page_number.first_page", True
            ),
            "section_numbering": _safe_mode(
                "page_number.section_numbering",
                page_number.get("section_numbering", "continue"),
                {"continue", "restart", "restart_each_section", "new"},
                "continue",
            ),
            "offset_from_text_mm": finite_float(
                "page_number.offset_from_text_mm",
                page_number.get("offset_from_text_mm", 7),
                0,
                30,
            ),
        },
        "signature_block": {
            "mode": _safe_mode(
                "signature_block.mode",
                signature_block.get("mode", "preserve"),
                {"preserve", "without_seal", "with_seal"},
                "preserve",
            ),
        },
        "chinese_line_break": {
            "enabled": _bool_field(chinese_line_break, "enabled", "chinese_line_break.enabled", False),
            "scope": _scope_options("chinese_line_break.scope", chinese_line_break.get("scope", {})),
        },
        "table_format": {
            "enabled": _bool_field(table_format, "enabled", "table_format.enabled", False),
            "smart_alignment": _bool_field(table_format, "smart_alignment", "table_format.smart_alignment", False),
            "header_repeat": _bool_field(table_format, "header_repeat", "table_format.header_repeat", False),
            "header_bold": _bool_field(table_format, "header_bold", "table_format.header_bold", False),
            "cell_margin_cm": None if table_format.get("cell_margin_cm") in (None, "") else finite_float(
                "table_format.cell_margin_cm", table_format["cell_margin_cm"], 0, 1
            ),
            "width_pct": None if table_format.get("width_pct") in (None, "") else finite_float(
                "table_format.width_pct", table_format["width_pct"], 10, 100
            ),
        },
        "cleanup": {
            "enabled": _safe_bool(cleanup.get("enabled", False), False),
            "mode": _safe_mode("cleanup.mode", cleanup.get("mode", "safe"), {"off", "safe"}, "safe"),
        },
    }

def load_rules_and_settings(config_dict: dict = None):
    """加载本次任务的 rules/settings/features。

    config_dict 为空时使用服务器默认格式配置；不为空时只对当前任务生效。
    """
    if config_dict:
        rules = StyleRule.from_config_dict(config_dict)
        settings = PageSettings.from_config_dict(config_dict)
        raw_features = config_dict.get("features", {}) if isinstance(config_dict, dict) else {}
        if not isinstance(raw_features, dict):
            raw_features = {}
    else:
        rules = StyleRule.from_config()
        settings = PageSettings.from_config()
        raw_features = {}
    features = {
        "numbered_bold_enabled": _safe_bool(raw_features.get("numbered_bold_enabled", True), True),
        "punctuation_enabled": _safe_bool(raw_features.get("punctuation_enabled", True), True),
        "page_number_enabled": _safe_bool(raw_features.get("page_number_enabled", True), True),
    }
    if isinstance(config_dict, dict):
        features.update(_parse_core_feature_options(config_dict))
        from docxtool.document.letterhead_config import normalize_letterhead_config

        features["letterhead"] = normalize_letterhead_config(config_dict.get("letterhead"))
    else:
        default_config = load_default_format_config()
        features.update(
            _parse_core_feature_options(default_config, explicit_canonical=False)
        )
        from docxtool.document.letterhead_config import normalize_letterhead_config

        features["letterhead"] = normalize_letterhead_config(default_config.get("letterhead"))
    # A:B and responsibility lines share the body rule. Bind the per-request
    # preference here, without sending it through recognition or changing roles.
    rules[5].key_value_follow_body = features["key_value_follow_body"]
    return rules, settings, features
