"""Load validated JSON paper templates without runtime Excel dependencies."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..core.models import (
    BreakAction,
    FlowRule,
    FormatConfig,
    GlobalSettings,
    HeadingRule,
    StyleRule,
)
from ..errors import PaperTemplateError
from ..infra.logging_utils import log_event


def _required_text(value: Any, code: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PaperTemplateError(code)
    return value.strip()


def _as_dict(value: Any, code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PaperTemplateError(code)
    return value


def _global_settings(raw: Any) -> GlobalSettings:
    values = _as_dict(raw, "PAPER_TEMPLATE_GLOBAL_SETTINGS_INVALID")
    header = values.get("header", {})
    if not isinstance(header, dict):
        raise PaperTemplateError("PAPER_TEMPLATE_GLOBAL_SETTINGS_INVALID")
    exceptions = values.get("western_font_exceptions", [])
    if not isinstance(exceptions, list) or not all(isinstance(item, str) for item in exceptions):
        raise PaperTemplateError("PAPER_TEMPLATE_GLOBAL_SETTINGS_INVALID")
    return GlobalSettings(
        page_size=str(values.get("page_size", "A4")),
        orientation=str(values.get("orientation", "纵向")),
        margin_top=str(values.get("margin_top", "3.5cm")),
        margin_bottom=str(values.get("margin_bottom", "2.5cm")),
        margin_left=str(values.get("margin_left", "2.8cm")),
        margin_right=str(values.get("margin_right", "2.6cm")),
        western_font=str(values.get("western_font", "Times New Roman")),
        digit_font=str(values.get("digit_font", "Times New Roman")),
        formula_font=str(values.get("formula_font", "Cambria Math")),
        header_distance=str(values.get("header_distance", "2.5cm")),
        footer_distance=str(values.get("footer_distance", "2cm")),
        page_number_font=str(values.get("page_number_font", "Times New Roman")),
        page_number_font_size=str(values.get("page_number_font_size", "小五")),
        page_number_alignment=str(values.get("page_number_alignment", "居中")),
        header_enabled=bool(header.get("enabled", values.get("header_enabled", False))),
        header_odd_text=str(header.get("odd_text", values.get("header_odd_text", ""))),
        header_even_text=str(header.get("even_text", values.get("header_even_text", ""))),
        header_font=str(header.get("font", values.get("header_font", "宋体"))),
        header_font_size=str(header.get("font_size", values.get("header_font_size", "小五"))),
        header_odd_alignment=str(
            header.get("odd_alignment", values.get("header_odd_alignment", "右对齐"))
        ),
        header_even_alignment=str(
            header.get("even_alignment", values.get("header_even_alignment", "左对齐"))
        ),
        header_first_page=bool(
            header.get("first_page", values.get("header_first_page", False))
        ),
        header_even_odd=bool(header.get("even_odd", values.get("header_even_odd", True))),
        western_font_exceptions=frozenset(exceptions),
        punctuation_fix_enabled=bool(values.get("punctuation_fix_enabled", True)),
        punctuation_fix_scope_nodes=frozenset(values.get("punctuation_fix_scope_nodes", [])),
        punctuation_fix_skip_nodes=frozenset(values.get("punctuation_fix_skip_nodes", [])),
    )


def _flow_rules(raw: Any) -> list[FlowRule]:
    if not isinstance(raw, list):
        raise PaperTemplateError("PAPER_TEMPLATE_FLOW_RULES_INVALID")
    rules: list[FlowRule] = []
    for item in raw:
        value = _as_dict(item, "PAPER_TEMPLATE_FLOW_RULE_INVALID")
        try:
            action = BreakAction(str(value.get("break_action", "无")))
            order = int(value["order"])
            alternate_start_nodes = value.get("alternate_start_nodes", [])
            if not isinstance(alternate_start_nodes, list):
                raise ValueError("alternate_start_nodes must be a list")
            alternate_nodes = tuple(
                _required_text(node, "PAPER_TEMPLATE_FLOW_RULE_INVALID")
                for node in alternate_start_nodes
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise PaperTemplateError("PAPER_TEMPLATE_FLOW_RULE_INVALID") from exc
        rules.append(
            FlowRule(
                order=order,
                module=_required_text(value.get("module"), "PAPER_TEMPLATE_FLOW_RULE_INVALID"),
                start_node=_required_text(value.get("start_node"), "PAPER_TEMPLATE_FLOW_RULE_INVALID"),
                break_action=action,
                page_number_rule=str(value.get("page_number_rule", "")),
                header_rule=str(value.get("header_rule", "")),
                alternate_start_nodes=alternate_nodes,
            )
        )
    return sorted(rules, key=lambda item: item.order)


def _style_rules(raw: Any) -> dict[str, StyleRule]:
    values = _as_dict(raw, "PAPER_TEMPLATE_STYLE_RULES_INVALID")
    result: dict[str, StyleRule] = {}
    for node, item in values.items():
        value = _as_dict(item, "PAPER_TEMPLATE_STYLE_RULE_INVALID")
        properties = value.get("properties", {})
        extra = value.get("extra", {})
        if not isinstance(properties, dict) or not isinstance(extra, dict):
            raise PaperTemplateError("PAPER_TEMPLATE_STYLE_RULE_INVALID")
        result[str(node)] = StyleRule(
            module=str(value.get("module", "paper")),
            node=str(node),
            inherit=value.get("inherit"),
            description=value.get("description"),
            text=value.get("text"),
            properties=dict(properties),
            extra=dict(extra),
        )
    if "正文_段落" not in result:
        raise PaperTemplateError("PAPER_TEMPLATE_BODY_STYLE_MISSING")
    return result


def _heading_rules(raw: Any) -> list[HeadingRule]:
    if not isinstance(raw, list):
        raise PaperTemplateError("PAPER_TEMPLATE_HEADING_RULES_INVALID")
    result: list[HeadingRule] = []
    for item in raw:
        value = _as_dict(item, "PAPER_TEMPLATE_HEADING_RULE_INVALID")
        try:
            level = int(value["level"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PaperTemplateError("PAPER_TEMPLATE_HEADING_RULE_INVALID") from exc
        result.append(
            HeadingRule(
                node=_required_text(value.get("node"), "PAPER_TEMPLATE_HEADING_RULE_INVALID"),
                type_id=_required_text(value.get("type_id"), "PAPER_TEMPLATE_HEADING_RULE_INVALID"),
                level=level,
                pattern=_required_text(value.get("pattern"), "PAPER_TEMPLATE_HEADING_RULE_INVALID"),
                preserve_numbering=bool(value.get("preserve_numbering", True)),
                include_in_toc=bool(value.get("include_in_toc", level <= 3)),
                toc_level=value.get("toc_level", level if level <= 3 else None),
                description=value.get("description"),
            )
        )
    return result


def load_template_config_from_mapping(
    raw: dict[str, Any], *, source_path: str | Path = "<paper-profile>"
) -> FormatConfig:
    """Validate one paper profile through the same loader as built-in JSON.

    Profile editors may change formatting values, but they must not bypass the
    template parser or introduce a second interpretation of the paper config.
    ``source_path`` is diagnostic metadata only and is never returned to WPS.
    """
    # Mapping-backed profiles are validated in memory and do not have a real
    # source file.  Keep a stable, platform-safe diagnostic path instead of
    # resolving the angle-bracket sentinel on Windows, where ``<`` and ``>``
    # are invalid path characters.
    source = Path(source_path)
    if str(source_path) == "<paper-profile>":
        source = Path("paper-profile.json")
    root = _as_dict(raw, "PAPER_TEMPLATE_INVALID")
    config = FormatConfig(
        name=_required_text(root.get("name"), "PAPER_TEMPLATE_NAME_REQUIRED"),
        version=_required_text(root.get("version"), "PAPER_TEMPLATE_VERSION_REQUIRED"),
        source_path=source,
        global_settings=_global_settings(root.get("global_settings", {})),
        flow_rules=_flow_rules(root.get("flow_rules", [])),
        style_rules=_style_rules(root.get("style_rules", {})),
        heading_rules=_heading_rules(root.get("heading_rules", [])),
    )
    log_event(
        "paper.template.loaded",
        template_name=config.name,
        template_version=config.version,
        style_rule_count=len(config.style_rules),
        heading_rule_count=len(config.heading_rules),
    )
    return config


def load_template_config(path: str | Path) -> FormatConfig:
    source = Path(path).resolve()
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PaperTemplateError("PAPER_TEMPLATE_READ_FAILED") from exc
    return load_template_config_from_mapping(raw, source_path=source)


__all__ = ["load_template_config", "load_template_config_from_mapping"]
