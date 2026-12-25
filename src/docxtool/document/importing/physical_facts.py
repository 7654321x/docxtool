"""Read immutable, domain-neutral paragraph formatting facts from a DOCX."""

from __future__ import annotations

from collections.abc import Iterable

from docx.oxml.ns import qn

from dataclasses import dataclass


@dataclass(frozen=True)
class PhysicalParagraphFacts:
    """Effective paragraph facts read from OOXML without semantic inference."""

    style_name: str = ""
    alignment: str | None = None
    font_size: float | None = None
    bold: bool | None = None
    outline_level: int | None = None


_FALSE_VALUES = frozenset({"0", "false", "off", "no", "none"})


def _style_property(style, parent_tag: str, tag: str):
    element = getattr(style, "element", None)
    parent = element.find(qn(parent_tag)) if element is not None else None
    return parent.find(qn(tag)) if parent is not None else None


def _style_chain_property(style, parent_tag: str, tag: str):
    seen: set[str] = set()
    current = style
    while current is not None:
        style_id = str(getattr(current, "style_id", "") or id(current))
        if style_id in seen:
            break
        seen.add(style_id)
        value = _style_property(current, parent_tag, tag)
        if value is not None:
            return value
        current = getattr(current, "base_style", None)
    return None


def _doc_default_run_property(paragraph, tag: str):
    styles = getattr(getattr(paragraph, "part", None), "styles", None)
    styles_element = getattr(styles, "element", None)
    defaults = styles_element.find(qn("w:docDefaults")) if styles_element is not None else None
    rpr_default = defaults.find(qn("w:rPrDefault")) if defaults is not None else None
    rpr = rpr_default.find(qn("w:rPr")) if rpr_default is not None else None
    return rpr.find(qn(tag)) if rpr is not None else None


def _run_property(run, paragraph, tag: str, cache=None):
    rpr = getattr(getattr(run, "_r", None), "rPr", None)
    direct = rpr.find(qn(tag)) if rpr is not None else None
    if direct is not None:
        return direct
    run_style = getattr(run, "style", None)
    def inherited(style):
        if cache is None:
            return _style_chain_property(style, "w:rPr", tag)
        key = ("style", getattr(style, "style_id", None), tag)
        if key not in cache:
            cache[key] = _style_chain_property(style, "w:rPr", tag)
        return cache[key]

    result = inherited(run_style)
    if result is not None:
        return result
    paragraph_style = getattr(paragraph, "style", None)
    result = inherited(paragraph_style)
    if result is not None:
        return result
    if cache is None:
        return _doc_default_run_property(paragraph, tag)
    key = ("defaults", tag)
    if key not in cache:
        cache[key] = _doc_default_run_property(paragraph, tag)
    return cache[key]


def _font_size(run, paragraph, cache=None) -> float | None:
    element = _run_property(run, paragraph, "w:sz", cache)
    value = element.get(qn("w:val")) if element is not None else None
    try:
        return float(value) / 2.0 if value is not None else None
    except (TypeError, ValueError):
        return None


def _bold(run, paragraph, cache=None) -> bool | None:
    element = _run_property(run, paragraph, "w:b", cache)
    if element is None:
        return None
    value = (element.get(qn("w:val")) or "true").strip().lower()
    return value not in _FALSE_VALUES


def _unambiguous(values: Iterable[object]) -> object | None:
    values = tuple(values)
    if not values or any(value is None for value in values):
        return None
    first = values[0]
    return first if all(value == first for value in values[1:]) else None


def _paragraph_property(paragraph, tag: str):
    ppr = getattr(getattr(paragraph, "_p", None), "pPr", None)
    element = ppr.find(qn(tag)) if ppr is not None else None
    if element is not None:
        return element
    style = getattr(paragraph, "style", None)
    return _style_chain_property(style, "w:pPr", tag)


def _paragraph_alignment(paragraph) -> str | None:
    element = _paragraph_property(paragraph, "w:jc")
    value = element.get(qn("w:val")) if element is not None else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _paragraph_outline_level(paragraph) -> int | None:
    element = _paragraph_property(paragraph, "w:outlineLvl")
    value = element.get(qn("w:val")) if element is not None else None
    try:
        xml_level = int(value)
    except (TypeError, ValueError):
        return None
    if not 0 <= xml_level <= 8:
        return None
    return xml_level + 1


def read_physical_facts(paragraph) -> PhysicalParagraphFacts:
    """Read only source paragraph/run properties without mutating the DOCX.

    Mixed effective run formatting is intentionally reported as unknown rather
    than reduced to a guessed paragraph-wide value.  The values may come from
    direct XML, the Word style chain, or document defaults; legacy semantic
    types and formatter output are never consulted.
    """

    runs = tuple(run for run in paragraph.runs if run.text)
    style = getattr(paragraph, "style", None)
    style_name = str(getattr(style, "name", "") or "")
    # Cache only within one read. Word styles may change between calls.
    inherited_cache = {}
    return PhysicalParagraphFacts(
        style_name=style_name,
        alignment=_paragraph_alignment(paragraph),
        font_size=_unambiguous(_font_size(run, paragraph, inherited_cache) for run in runs),
        bold=_unambiguous(_bold(run, paragraph, inherited_cache) for run in runs),
        outline_level=_paragraph_outline_level(paragraph),
    )


__all__ = ["PhysicalParagraphFacts", "read_physical_facts"]