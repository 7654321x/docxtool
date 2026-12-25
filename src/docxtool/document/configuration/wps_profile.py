"""Resolve WPS official-document presets without importing server or desktop code."""

from __future__ import annotations

import json

from docxtool.document.configuration.models import _paragraph_spacing_from_profile
from docxtool.document.configuration.validation import validate_format_config
from docxtool.paths import default_format_config_path
from docxtool.version import package_version


_ROW_ALIASES = (
    ("indent", "first_line_indent", "字符"), ("left_indent", "leftIndent", "字符"),
    ("right_indent", "rightIndent", "字符"), ("spacing_before", "spacingBefore", "行"),
    ("spacing_after", "spacingAfter", "行"), ("align", "alignment", ""),
    ("pattern", "numbering_pattern", ""), ("lang", "language", ""),
)
_PAGE_ALIASES = (
    ("line_spacing_pt", "line_spacing", "磅"), ("space_before_line", "space_before", "行"),
    ("space_after_line", "space_after", "行"), ("grid_alignment", "grid_align", ""),
    *((f"margin_{side}_cm", f"margin_{side}", "cm") for side in ("top", "bottom", "left", "right")),
)
_PAPER_CM = {"A4": (21, 29.7), "A3": (29.7, 42), "Letter": (21.59, 27.94)}


def _read_aliases(item, aliases):
    resolved = dict(item)
    for key, old, unit in aliases:
        if key not in item and old in item:
            value = item[old]
            if unit and isinstance(value, str) and value.strip().endswith(unit):
                value = value.strip()[:-len(unit)].strip()
            resolved[key] = value
    return resolved


def execution_profile(config: dict | None) -> dict:
    """No explicit request means the WPS system default, never another account."""
    resolved = load_active_format_profile()["format_config"] if config is None else resolve_wps_profile(config)
    if not isinstance(resolved, dict):
        return resolved
    spacing = resolved.get("page")
    spacing = spacing if isinstance(spacing, dict) else {}
    rows = resolved.get("styles")
    # Quick-style sync needs numeric values as well as the inheritance flags.
    # Resolve on a copy using exactly the same units and precedence as StyleRule.
    for index, row in enumerate(rows if isinstance(rows, list) else []):
        if not isinstance(row, dict):
            continue
        for side in ("before", "after"):
            target = f"spacing_{side}"
            if row.get(f"{target}_follow_global") is True:
                row[target], _ = _paragraph_spacing_from_profile(row, spacing, index, side, 0.0)
    return resolved


def resolve_wps_profile(config: dict) -> dict:
    """Resolve the editor's legacy keys on read, never changing the stored template.

    Shared validation owns types, ranges and the older punctuation/page switches.
    Do not replace an explicitly supplied zero or false with an alias.
    """
    if not isinstance(config, dict):
        return config  # Normal config validation supplies the field-level error.
    resolved = dict(config)
    page = config.get("page")
    if isinstance(page, dict):
        page = _read_aliases(page, _PAGE_ALIASES)
        paper = page.get("paper_size", page.get("paper"))
        if isinstance(paper, str) and paper in _PAPER_CM:
            width, height = _PAPER_CM[paper]
            page.setdefault("width_cm", width)
            page.setdefault("height_cm", height)
        resolved["page"] = page
    features = config.get("features")
    if isinstance(features, dict) and "special_bold" in features:
        resolved["features"] = _read_aliases(features, (("numbered_bold_enabled", "special_bold", ""),))
    rows = config.get("styles", config.get("style_rules"))
    styles = [
        _read_aliases(row, _ROW_ALIASES) if isinstance(row, dict) else row
        for row in (rows if isinstance(rows, list) else [])
    ]
    global_styles = config.get("global")
    if isinstance(global_styles, dict):
        for index, key in ((6, "number"), (7, "letter")):
            legacy = global_styles.get(key)
            if not isinstance(legacy, dict):
                continue
            # An existing row with no size explicitly means "leave size unchanged".
            missing = index >= len(styles) or not isinstance(styles[index], dict)
            if missing:
                while len(styles) <= index:
                    styles.append({})
                styles[index] = {}
                if legacy.get("size") not in (None, ""):
                    styles[index]["size"] = legacy["size"]
            if legacy.get("font"):
                styles[index].setdefault("font", legacy["font"])
    if styles:
        resolved["styles"] = styles
    return resolved


def load_active_format_profile() -> dict:
    raw = json.loads(default_format_config_path().read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise RuntimeError("FORMAT_CONFIG_INVALID")
    # Omitted values select automatic placement in the WPS settings editor.
    # Existing system overrides, saved templates and Web defaults stay intact.
    styles = raw["styles"]
    for i in (17, 18):
        styles[i].pop("indent", None)
    styles[22].pop("right_indent", None)
    config = validate_format_config(raw)
    return {
        "config_version": f"docxtool-{package_version()}",
        "format_config": config,
    }
