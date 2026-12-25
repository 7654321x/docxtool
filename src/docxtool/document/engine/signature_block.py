"""Conservative signature and document-date layout helpers."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.document.diagnostics.logging import logger
from docxtool.document.errors import ExportError
from docxtool.document.normalization.dates import normalize_sign_date


_SIGNATURE_STYLE_ID = "DCT-Signature"
_DATE_STYLE_ID = "DCT-Date"
_COMPLEX_TAGS = ("w:drawing", "w:pict", "w:object")
_MULTI_AGENCY_SPACING_RE = re.compile(r"\s{2,}")


def apply_signature_block(document, options: Mapping[str, Any] | None = None, *, profile_rules=None) -> int:
    """Apply the selected layout to reliable single-agency signature pairs."""

    mode = str((options or {}).get("mode", "preserve")).strip().lower()
    if mode == "preserve":
        return 0
    if mode not in {"without_seal", "with_seal"}:
        return 0

    adjusted = 0
    for date_paragraph in document.paragraphs:
        if _style_id(date_paragraph) != _DATE_STYLE_ID:
            continue
        signature_paragraph = _reliable_signature_before(date_paragraph)
        if signature_paragraph is None:
            continue
        if profile_rules is not None:
            # Both rows have already been formatted from the active profile.
            # Only the automatic seal offset remains; do not rewrite the date
            # or clear the user's alignment, first line and left indent.
            org, date = profile_rules[22], profile_rules[23]
            automatic = (mode == "with_seal" and not org.right_indent_explicit
                         and org.alignment in {"右对齐", "right"} and date.alignment in {"右对齐", "right"})
            logger.debug("[落款] 模式=%s 自动对中=%s 署名右缩进已设置=%s 日期右缩进=%s",
                         mode, automatic, org.right_indent_explicit, date.right_indent)
            if not automatic:
                continue
            right = _seal_offset(signature_paragraph, date_paragraph, date.right_indent)
            _set_right_indent(signature_paragraph, right, keep_layout=True, size_pt=org.font_size_pt)
        elif mode == "with_seal":
            _apply_with_seal(signature_paragraph, date_paragraph)
        else:
            _apply_without_seal(signature_paragraph, date_paragraph)
        adjusted += 1
    return adjusted


def normalize_signature_attachment_order(paragraphs: list[Any]) -> list[Any]:
    """整理尾部块顺序；传入段落数据列表，返回新的段落数据列表。"""
    normalized = list(paragraphs)
    allowed = {"attachment_note", "attachment_note_item", "sign_org", "sign_date"}

    index = 0
    while index < len(normalized):
        if getattr(normalized[index], "type_id", "") not in allowed:
            index += 1
            continue
        end = index
        while end < len(normalized) and (
            getattr(normalized[end], "type_id", "") in allowed or _is_ignorable_tail_gap(normalized[end])
        ):
            end += 1
        block = [item for item in normalized[index:end] if getattr(item, "type_id", "") in allowed]
        notes = [item for item in block if getattr(item, "type_id", "") == "attachment_note"]
        note_items = [item for item in block if getattr(item, "type_id", "") == "attachment_note_item"]
        organizations = [item for item in block if getattr(item, "type_id", "") == "sign_org"]
        dates = [item for item in block if getattr(item, "type_id", "") == "sign_date"]
        if notes or (organizations and dates):
            normalized[index:end] = notes + note_items + organizations + dates
            end = index + len(notes) + len(note_items) + len(organizations) + len(dates)
        index = end
    return normalized


def validate_signature_attachment_order(paragraphs: list[Any]) -> None:
    """校验落款连续性；传入段落数据列表，异常表示导出计划不安全。"""
    visible = [item for item in paragraphs if str(getattr(item, "text", "") or "").strip()]
    for index, item in enumerate(visible):
        if getattr(item, "type_id", "") != "sign_date":
            continue
        prior_org_indexes = [
            position for position, candidate in enumerate(visible[:index])
            if getattr(candidate, "type_id", "") == "sign_org"
        ]
        if not prior_org_indexes:
            continue
        previous_org = prior_org_indexes[-1]
        if previous_org != index - 1:
            raise ExportError("落款单位与落款日期未保持连续，已中止导出")
        if any(
            getattr(candidate, "type_id", "") in {"attachment_note", "attachment_note_item"}
            for candidate in visible[previous_org + 1:index]
        ):
            raise ExportError("附件说明插入落款单位与日期之间，已中止导出")


def _is_ignorable_tail_gap(item: Any) -> bool:
    """判断尾部空段是否可丢弃；传入段落数据，返回布尔值。"""
    return bool(
        not str(getattr(item, "text", "") or "").strip()
        and not getattr(item, "type_id", "").startswith("__")
        and not (getattr(item, "inline_tokens", None) or [])
        and not (getattr(item, "meta", None) or {}).get("sectPr")
    )


def _adjacent_content(element, *, forward=False):
    """Look across layout blanks only, never across controls or section breaks."""
    while True:
        element = element.getnext() if forward else element.getprevious()
        if element is None or element.tag != qn("w:p"):
            return element
        if (element.xpath("./w:pPr/w:sectPr | ./w:pPr/w:pageBreakBefore | ./w:pPr/w:numPr")
                or any(c.tag not in (qn("w:pPr"), qn("w:r")) for c in element)
                or any(c.tag != qn("w:rPr") and (c.tag != qn("w:t") or c.text)
                       for r in element.findall(qn("w:r")) for c in r)):
            return element


def _reliable_signature_before(date_paragraph):
    date_element = date_paragraph._p
    signature_element = _adjacent_content(date_element)
    if signature_element is None or signature_element.tag != qn("w:p"):
        return None
    if _element_style_id(signature_element) != _SIGNATURE_STYLE_ID:
        return None
    if date_element.getparent() is not signature_element.getparent():
        return None

    previous = _adjacent_content(signature_element)
    if previous is not None and previous.tag == qn("w:p"):
        if _element_style_id(previous) == _SIGNATURE_STYLE_ID:
            return None
    following = _adjacent_content(date_element, forward=True)
    if following is not None and following.tag == qn("w:p"):
        if _element_style_id(following) == _DATE_STYLE_ID:
            return None

    signature_paragraph = next(
        (paragraph for paragraph in date_paragraph._parent.paragraphs if paragraph._p is signature_element),
        None,
    )
    if signature_paragraph is None:
        return None
    if not _is_simple_single_line(signature_paragraph) or not _is_simple_single_line(date_paragraph):
        return None
    if _MULTI_AGENCY_SPACING_RE.search(signature_paragraph.text):
        return None
    return signature_paragraph


def _is_simple_single_line(paragraph) -> bool:
    if not paragraph.text.strip() or "\n" in paragraph.text or "\t" in paragraph.text:
        return False
    return not any(
        paragraph._p.find(".//" + qn(tag)) is not None for tag in _COMPLEX_TAGS
    )


def _style_id(paragraph) -> str:
    return paragraph.style.style_id if paragraph.style is not None else ""


def _element_style_id(element) -> str:
    properties = element.find(qn("w:pPr"))
    style = properties.find(qn("w:pStyle")) if properties is not None else None
    return style.get(qn("w:val"), "") if style is not None else ""


def _apply_without_seal(signature_paragraph, date_paragraph) -> None:
    _set_right_indent(signature_paragraph, 2.0)
    _set_right_indent(date_paragraph, 4.0)


def _seal_offset(signature_paragraph, date_paragraph, date_right_indent: float) -> float:
    signature_width = _display_width(signature_paragraph.text)
    # Use the same reference width without rewriting an in-place Chinese date.
    date_width = _display_width(normalize_sign_date(date_paragraph.text))
    return max(0.0, date_right_indent + (date_width - signature_width) / 2)


def _apply_with_seal(signature_paragraph, date_paragraph) -> None:
    _set_right_indent(signature_paragraph, _seal_offset(signature_paragraph, date_paragraph, 4.0))
    _set_right_indent(date_paragraph, 4.0)


def _display_width(text: str) -> float:
    width = 0.0
    for character in text.strip():
        if character.isspace():
            continue
        width += 1.0 if unicodedata.east_asian_width(character) in {"W", "F", "A"} else 0.5
    return width


def _set_right_indent(paragraph, characters: float, *, keep_layout=False, size_pt=16.0) -> None:
    if not keep_layout:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    properties = paragraph._element.get_or_add_pPr()
    indent = properties.find(qn("w:ind"))
    if indent is None:
        indent = OxmlElement("w:ind")
        properties.append(indent)
    if not keep_layout:
        for name in ("w:left", "w:leftChars", "w:right", "w:rightChars",
                     "w:firstLine", "w:firstLineChars", "w:hanging", "w:hangingChars"):
            indent.attrib.pop(qn(name), None)
    hundredths = max(0, round(characters * 100))
    indent.set(qn("w:rightChars"), str(hundredths))
    indent.set(qn("w:right"), str(round(characters * size_pt * 20)))
