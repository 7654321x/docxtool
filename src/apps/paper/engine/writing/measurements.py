"""Canonical Paper Writer numeric, unit and line-spacing parsers."""

from __future__ import annotations

import re
from docx.shared import Cm, Pt

from ...errors import PaperTemplateError
from .constants import FONT_SIZE_PT

def _twips(value) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except Exception:
        return None


def _number(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group(0)) if match else None


def _spacing_points(value) -> float | None:
    """Return an explicit point spacing value, preserving line-based defaults."""
    amount = _number(value)
    if amount is None or amount == 0:
        return None
    text = str(value).lower()
    if any(unit in text for unit in ("磅", "pt", "point")):
        return amount
    return None


def _spacing_length(value, *, char_pt: float = 12):
    """Return a physical spacing length when a template uses cm or pt units."""
    text = str(value or "").lower()
    if not any(unit in text for unit in ("cm", "厘米", "公分", "磅", "pt", "point")):
        return None
    return _length(value, char_pt=char_pt)


def _spacing_lines(value) -> float | None:
    """Return line-based paragraph spacing without treating it as a length."""
    amount = _number(value)
    if amount is None:
        return None
    text = str(value or "").strip().lower()
    if any(unit in text for unit in ("cm", "厘米", "公分", "磅", "pt", "point")):
        return None
    return amount


def _font_size_pt(value) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if text in FONT_SIZE_PT:
        return FONT_SIZE_PT[text]
    return _number(value)


def _line_spacing_spec(value) -> tuple[float, bool] | None:
    """Return ``(amount, is_multiple)`` using the template's explicit unit."""

    amount = _number(value)
    if amount is None:
        return None
    text = str(value or "").lower()
    point_value = any(unit in text for unit in ("磅", "pt", "point"))
    multiple_value = any(unit in text for unit in ("倍", "行", "line")) or (
        not point_value and amount < 5
    )
    return amount, multiple_value


def _length(value, *, char_pt: float = 12, default_unit: str = "pt"):
    amount = _number(value)
    if amount is None:
        return None
    text = str(value).lower()
    if any(unit in text for unit in ("字符", "字元", "char", "character")):
        return Pt(amount * char_pt)
    if any(unit in text for unit in ("cm", "厘米", "公分")):
        return Cm(amount)
    if any(unit in text for unit in ("行", "line")):
        return Pt(amount * char_pt)
    if any(unit in text for unit in ("磅", "pt", "point")):
        return Pt(amount)
    if default_unit == "line" or default_unit == "字符":
        return Pt(amount * char_pt)
    if default_unit == "cm":
        return Cm(amount)
    return Pt(amount)


def _physical_length(value):
    """Return a page-setting length without converting text or line units."""

    if isinstance(value, bool):
        raise PaperTemplateError("PAPER_TEMPLATE_PHYSICAL_LENGTH_INVALID")
    amount = _number(value)
    if amount is None:
        raise PaperTemplateError("PAPER_TEMPLATE_PHYSICAL_LENGTH_INVALID")
    text = str(value).strip().lower()
    if any(unit in text for unit in ("字符", "字元", "char", "character", "行", "line")):
        raise PaperTemplateError("PAPER_TEMPLATE_PHYSICAL_LENGTH_INVALID")
    if any(unit in text for unit in ("cm", "厘米", "公分")):
        return Cm(amount)
    if any(unit in text for unit in ("磅", "pt", "point")):
        return Pt(amount)
    raise PaperTemplateError("PAPER_TEMPLATE_PHYSICAL_LENGTH_INVALID")


def _char_count(value, *, default_unit: str = "pt") -> float | None:
    amount = _number(value)
    if amount is None:
        return None
    text = str(value).lower()
    if any(unit in text for unit in ("字符", "字元", "char", "character")):
        return amount
    if any(unit in text for unit in ("cm", "厘米", "公分", "行", "line", "磅", "pt", "point")):
        return None
    if default_unit == "字符":
        return amount
    return None
