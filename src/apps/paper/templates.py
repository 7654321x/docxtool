"""Runtime discovery and loading of built-in paper templates."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

from .errors import PaperTemplateError
from .core.models import FormatConfig
from .engine.config_loader import load_template_config
from .infra.logging_utils import log_event
from docxtool.logging_evidence import failure_description, failure_facts


TEMPLATE_DIR = Path(__file__).resolve().parent / "resources" / "templates"
DEFAULT_PAPER_TEMPLATE_ID = "xizheng"


def list_templates() -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    paths = sorted(TEMPLATE_DIR.glob("*.json"))
    paths.sort(key=lambda path: (path.stem != DEFAULT_PAPER_TEMPLATE_ID, path.name))
    for path in paths:
        if path.name.endswith(".schema.json"):
            continue
        try:
            config = load_template_config(path)
        except Exception as exc:
            log_event(
                "paper.template.list.failed.diagnostic", level="DEBUG",
                builtin_template=True, reason_summary=failure_description(exc),
                **failure_facts(exc),
            )
            log_event("paper.template.list.failed", level="ERROR",
                      builtin_template=True, reason_summary=failure_description(exc))
            raise PaperTemplateError("PAPER_TEMPLATE_INVALID") from exc
        log_event("paper.template.loaded", builtin_template=True)
        result.append(
            {
                "template_id": path.stem,
                "name": config.name,
                "version": config.version,
            }
        )
    if not result:
        raise PaperTemplateError("PAPER_TEMPLATE_NOT_FOUND")
    return result


def template_details(template_id: str) -> dict:
    """Return a path-free, read-only template summary for client settings views."""
    config = load_template(template_id)
    settings = config.global_settings
    return {
        "template_id": template_id,
        "name": config.name,
        "version": config.version,
        "global_settings": {
            "page_size": settings.page_size,
            "orientation": settings.orientation,
            "margin_top": settings.margin_top,
            "margin_bottom": settings.margin_bottom,
            "margin_left": settings.margin_left,
            "margin_right": settings.margin_right,
            "western_font": settings.western_font,
            "digit_font": settings.digit_font,
            "formula_font": settings.formula_font,
            "header_distance": settings.header_distance,
            "footer_distance": settings.footer_distance,
            "page_number_font": settings.page_number_font,
            "page_number_font_size": settings.page_number_font_size,
            "page_number_alignment": settings.page_number_alignment,
            "header": {
                "enabled": settings.header_enabled,
                "odd_text": settings.header_odd_text,
                "even_text": settings.header_even_text,
                "font": settings.header_font,
                "font_size": settings.header_font_size,
                "odd_alignment": settings.header_odd_alignment,
                "even_alignment": settings.header_even_alignment,
                "first_page": settings.header_first_page,
                "even_odd": settings.header_even_odd,
            },
        },
        "flow_rules": [
            {
                "order": rule.order,
                "module": rule.module,
                "start_node": rule.start_node,
                "alternate_start_nodes": list(rule.alternate_start_nodes),
                "break_action": rule.break_action.value,
                "page_number_rule": rule.page_number_rule,
                "header_rule": rule.header_rule,
            }
            for rule in config.flow_rules
        ],
        "heading_rules": [
            {
                "node": rule.node,
                "type_id": rule.type_id,
                "level": rule.level,
                "include_in_toc": rule.include_in_toc,
                "toc_level": rule.toc_level,
            }
            for rule in config.heading_rules
        ],
        "style_rules": {
            node: {
                "module": rule.module,
                "inherit": rule.inherit,
                "description": rule.description,
                "text": rule.text,
                "properties": dict(rule.properties),
                "extra": dict(rule.extra),
            }
            for node, rule in config.style_rules.items()
        },
    }


def load_template(template_id: str) -> FormatConfig:
    if not isinstance(template_id, str) or not template_id.strip():
        raise PaperTemplateError("PAPER_TEMPLATE_REQUIRED")
    template_id = template_id.strip()
    if Path(template_id).name != template_id or Path(template_id).suffix:
        raise PaperTemplateError("PAPER_TEMPLATE_INVALID")
    path = _template_path(template_id)
    try:
        return load_template_config(path)
    except PaperTemplateError:
        raise
    except Exception as exc:
        log_event("paper.template.load.failed.diagnostic", level="DEBUG",
                  builtin_template=True, reason_summary=failure_description(exc),
                  **failure_facts(exc))
        log_event("paper.template.load.failed", level="ERROR",
                  builtin_template=True, reason_summary=failure_description(exc))
        raise PaperTemplateError("PAPER_TEMPLATE_INVALID") from exc


def template_mapping(template_id: str) -> dict[str, Any]:
    """Return a validated built-in template mapping for a paper profile copy."""
    path = _template_path(template_id)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        log_event("paper.template.mapping.failed.diagnostic", level="DEBUG",
                  builtin_template=True, reason_summary=failure_description(exc),
                  **failure_facts(exc))
        log_event("paper.template.mapping.failed", level="ERROR",
                  builtin_template=True, reason_summary=failure_description(exc))
        raise PaperTemplateError("PAPER_TEMPLATE_READ_FAILED") from exc
    if not isinstance(raw, dict):
        raise PaperTemplateError("PAPER_TEMPLATE_INVALID")
    return deepcopy(raw)


def _template_path(template_id: str) -> Path:
    if not isinstance(template_id, str) or not template_id.strip():
        raise PaperTemplateError("PAPER_TEMPLATE_REQUIRED")
    value = template_id.strip()
    if Path(value).name != value or Path(value).suffix:
        raise PaperTemplateError("PAPER_TEMPLATE_INVALID")
    path = TEMPLATE_DIR / f"{value}.json"
    if not path.is_file():
        raise PaperTemplateError("PAPER_TEMPLATE_NOT_FOUND")
    return path
