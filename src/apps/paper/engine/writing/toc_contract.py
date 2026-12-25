"""Host-neutral resolved Paper TOC formatting contract and type-safe style facts."""

from __future__ import annotations

from ...core.models import FormatConfig
from .constants import TOC_TITLE_STYLE, TOC_STYLE_NODES
from .measurements import _number, _char_count, _font_size_pt, _line_spacing_spec

def _toc_alignment_name(value) -> str | None:
    return {
        "左对齐": "left",
        "右对齐": "right",
        "居中": "center",
        "两端对齐": "justify",
        "left": "left",
        "right": "right",
        "center": "center",
        "justify": "justify",
    }.get(str(value).strip().lower())


def _toc_length_points(value, *, char_pt: float) -> float | None:
    amount = _number(value)
    if amount is None:
        return None
    text = str(value or "").strip().lower()
    if any(unit in text for unit in ("cm", "厘米", "公分")):
        return amount * 72 / 2.54
    if any(unit in text for unit in ("磅", "pt", "point")):
        return amount
    return amount * char_pt


def _resolved_toc_rule(config: FormatConfig, node: str):
    # Keep inheritance resolution in the formatter's existing canonical owner.
    from ..formatter import _resolve_style_rule

    return _resolve_style_rule(node, config)


def _toc_rule_contract(
    style_id: str,
    rule,
    config: FormatConfig,
    *,
    style_name: str | None = None,
) -> dict[str, object]:
    properties = rule.properties if rule else {}
    font_size_pt = _font_size_pt(properties.get("font_size"))
    char_pt = font_size_pt or 12
    line_spacing_spec = _line_spacing_spec(properties.get("line_spacing"))
    line_spacing = line_spacing_spec[0] if line_spacing_spec else None
    line_spacing_mode = (
        "multiple" if line_spacing_spec and line_spacing_spec[1] else "exact"
        if line_spacing_spec
        else None
    )
    font = properties.get("font")
    western_font = config.global_settings.western_font or config.global_settings.digit_font
    left_indent_chars = _char_count(properties.get("left_indent"), default_unit="字符")
    first_line_indent_chars = _char_count(
        properties.get("first_line_indent"), default_unit="字符"
    )
    return {
        "style_id": style_id,
        "style_name": style_name,
        "east_asia_font": str(font) if font else None,
        "ascii_font": str(western_font) if western_font else None,
        "hansi_font": str(western_font) if western_font else None,
        "cs_font": str(western_font) if western_font else None,
        "font_size_pt": font_size_pt,
        "bold": bool(properties["bold"]) if "bold" in properties else None,
        "alignment": _toc_alignment_name(properties.get("alignment")),
        "line_spacing": line_spacing,
        "line_spacing_mode": line_spacing_mode,
        "space_before_pt": _toc_length_points(
            properties.get("space_before"), char_pt=char_pt
        ),
        "space_after_pt": _toc_length_points(
            properties.get("space_after"), char_pt=char_pt
        ),
        "left_indent_chars": left_indent_chars,
        "left_indent_pt": _toc_length_points(
            properties.get("left_indent"), char_pt=char_pt
        ),
        "first_line_indent_chars": first_line_indent_chars,
        "first_line_indent_pt": _toc_length_points(
            properties.get("first_line_indent"), char_pt=char_pt
        ),
    }


def build_toc_format_contract(config: FormatConfig) -> dict[str, object]:
    """Return the resolved, text-free TOC formatting contract for WPS Host.

    The contract contains only style values.  It deliberately carries no
    document text, so the Host can format field results without loading a
    second template or copying paper content across the control boundary.
    """
    return {
        "schema_version": 1,
        "title_style_id": TOC_TITLE_STYLE[0],
        "title": _toc_rule_contract(
            TOC_TITLE_STYLE[0],
            _resolved_toc_rule(config, TOC_TITLE_STYLE[2]),
            config,
            style_name=TOC_TITLE_STYLE[1],
        ),
        "levels": {
            str(index): _toc_rule_contract(
                style_id,
                _resolved_toc_rule(config, node),
                config,
                style_name=_style_name,
            )
            for index, (style_id, _style_name, node) in enumerate(
                TOC_STYLE_NODES, start=1
            )
        },
    }
