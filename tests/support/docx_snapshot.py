"""Normalized DOCX snapshots for real-document regression tests.

The snapshot deliberately reads effective East Asian typography rather than
``Run.font.name``.  ``python-docx`` exposes that property as the direct
Latin-font slot, which is not the font Word uses for Chinese text in these
documents.
"""

from __future__ import annotations

from difflib import SequenceMatcher
import hashlib
import re
from typing import Any, Iterable

from docx import Document
from docx.oxml.ns import qn

from docxtool.document.effective_format import resolve_effective_run_format


_DATE_RE = re.compile(
    r"^[\s\u3000（(【\[]*[0-9〇零一二三四五六七八九]{4}年"
    r"[0-9一二三四五六七八九十]{1,3}月"
    r"[0-9一二三四五六七八九十〇零×xX?*]{1,3}日"
)
_HEADING_PREFIX_RE = re.compile(
    r"^(?:第[0-9一二三四五六七八九十百千]+章|"
    r"[一二三四五六七八九十百千零〇]+、|"
    r"[（(][一二三四五六七八九十百千零〇0-9]+[）)]|"
    r"[0-9]+[.．、])\s*"
)


def text_hash(text: str) -> str:
    """Return a short non-reversible identifier for failure diagnostics."""

    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def _normalized_text(text: str) -> str:
    return " ".join((text or "").replace("\u3000", " ").split())


def _alignment_key(text: str, style: str) -> str:
    value = _normalized_text(text)
    if "heading" in style.lower():
        value = _HEADING_PREFIX_RE.sub("", value, count=1)
        if value.endswith("。"):
            value = value[:-1].rstrip()
    return value


def _round_float(value: float | None) -> float | None:
    return round(float(value), 2) if value is not None else None


def _run_segments(paragraph) -> tuple[dict[str, Any], ...]:
    """Collapse adjacent runs with the same effective format.

    Segment text is represented by character count so diagnostics never
    print the source document body.  East Asian font, size and effects remain
    observable and are compared independently of XML run splitting.
    """

    segments: list[dict[str, Any]] = []
    for run in paragraph.runs:
        length = len(run.text or "")
        if not length:
            continue
        effective = resolve_effective_run_format(run, paragraph)
        properties = {
            "east_asia_font": effective.east_asia_font_name,
            "size_pt": _round_float(effective.font_size_pt),
            "bold": effective.bold,
            "italic": effective.italic,
            "underline": effective.underline,
        }
        if segments and all(
            segments[-1][name] == value for name, value in properties.items()
        ):
            segments[-1]["length"] += length
        else:
            segments.append({"length": length, **properties})
    return tuple(segments)


def _paragraph_indent(paragraph, name: str) -> float:
    """Return a character-based indent with a twip fallback."""

    attributes = {
        "first": ("w:firstLineChars", "w:firstLine"),
        "left": ("w:leftChars", "w:left"),
        "right": ("w:rightChars", "w:right"),
    }
    char_attribute, twip_attribute = attributes[name]
    properties = paragraph._p.pPr
    indent = properties.find(qn("w:ind")) if properties is not None else None
    if indent is None:
        return 0.0
    value = indent.get(qn(char_attribute))
    if value is not None:
        return round(float(value) / 100.0, 3)
    value = indent.get(qn(twip_attribute))
    if value is None:
        return 0.0
    first_run = next((run for run in paragraph.runs if run.text), None)
    effective = (
        resolve_effective_run_format(first_run, paragraph)
        if first_run is not None
        else None
    )
    size_pt = effective.font_size_pt if effective and effective.font_size_pt else 16.0
    return round(float(value) / max(size_pt * 20.0, 1.0), 3)


def _xml_int(paragraph, element_name: str, attribute: str) -> int | None:
    properties = paragraph._p.pPr
    element = properties.find(qn(element_name)) if properties is not None else None
    value = element.get(qn(attribute)) if element is not None else None
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _paragraph_snapshot(paragraph, index: int) -> dict[str, Any]:
    formatting = paragraph.paragraph_format
    spacing = paragraph._p.pPr.find(qn("w:spacing")) if paragraph._p.pPr is not None else None
    return {
        "index": index,
        "_text": paragraph.text,
        "text_hash": text_hash(paragraph.text),
        "style": paragraph.style.name if paragraph.style else "",
        "alignment": str(paragraph.alignment) if paragraph.alignment is not None else "",
        "run_segments": _run_segments(paragraph),
        "first_indent": _paragraph_indent(paragraph, "first"),
        "left_indent": _paragraph_indent(paragraph, "left"),
        "right_indent": _paragraph_indent(paragraph, "right"),
        "line_spacing": (
            _xml_int(paragraph, "w:spacing", "w:line"),
            spacing.get(qn("w:lineRule")) if spacing is not None else None,
        ),
        "space_before": _xml_int(paragraph, "w:spacing", "w:beforeLines"),
        "space_after": _xml_int(paragraph, "w:spacing", "w:afterLines"),
        "page_break_before": paragraph._p.pPr.find(qn("w:pageBreakBefore")) is not None
        if paragraph._p.pPr is not None
        else False,
        "keep_with_next": formatting.keep_with_next,
        "keep_together": formatting.keep_together,
    }


def _section_snapshot(section) -> dict[str, int | None]:
    def emu(value) -> int | None:
        return int(value) if value is not None else None

    return {
        "page_width": emu(section.page_width),
        "page_height": emu(section.page_height),
        "top_margin": emu(section.top_margin),
        "bottom_margin": emu(section.bottom_margin),
        "left_margin": emu(section.left_margin),
        "right_margin": emu(section.right_margin),
        "header_distance": emu(section.header_distance),
        "footer_distance": emu(section.footer_distance),
    }


def snapshot(path) -> dict[str, Any]:
    """Read a normalized semantic/layout snapshot from a DOCX file."""

    document = Document(path)
    return {
        "paragraphs": [
            _paragraph_snapshot(paragraph, index)
            for index, paragraph in enumerate(document.paragraphs)
        ],
        "sections": [_section_snapshot(section) for section in document.sections],
        "tables": len(document.tables),
        "inline_shapes": len(document.inline_shapes),
        "headers": sum(len(section.header.paragraphs) for section in document.sections),
        "footers": sum(len(section.footer.paragraphs) for section in document.sections),
    }


def align_paragraphs(
    actual: Iterable[dict[str, Any]], expected: Iterable[dict[str, Any]]
) -> dict[str, list[Any]]:
    """Align paragraphs by normalized text while preserving duplicate order."""

    actual_items = list(actual)
    expected_items = list(expected)
    actual_keys = [
        _alignment_key(item["_text"], item["style"]) for item in actual_items
    ]
    expected_keys = [
        _alignment_key(item["_text"], item["style"]) for item in expected_items
    ]
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    actual_unmatched: list[dict[str, Any]] = []
    expected_unmatched: list[dict[str, Any]] = []
    matcher = SequenceMatcher(None, actual_keys, expected_keys, autojunk=False)
    for tag, actual_start, actual_end, expected_start, expected_end in matcher.get_opcodes():
        if tag == "equal":
            pairs.extend(
                (
                    actual_items[actual_index],
                    expected_items[expected_index],
                )
                for actual_index, expected_index in zip(
                    range(actual_start, actual_end),
                    range(expected_start, expected_end),
                )
            )
        else:
            actual_unmatched.extend(actual_items[actual_start:actual_end])
            expected_unmatched.extend(expected_items[expected_start:expected_end])
    return {
        "pairs": pairs,
        "actual_unmatched": actual_unmatched,
        "expected_unmatched": expected_unmatched,
    }


def _date_line(text: str) -> bool:
    return bool(_DATE_RE.match(_normalized_text(text)))


def _compared_fields(item: dict[str, Any]) -> tuple[str, ...]:
    fields = [
        "style",
        "alignment",
        "run_segments",
        "first_indent",
        "left_indent",
        "right_indent",
        "line_spacing",
        "page_break_before",
        "keep_with_next",
        "keep_together",
    ]
    if _date_line(item["_text"]):
        return tuple(fields)
    fields.extend(("space_before", "space_after", "bold_runs"))
    return tuple(fields)


def _field_value(item: dict[str, Any], field: str) -> Any:
    if field == "bold_runs":
        return tuple(segment["bold"] for segment in item["run_segments"])
    if field == "run_segments":
        return tuple(
            (
                segment["length"],
                segment["east_asia_font"],
                segment["size_pt"],
                segment["italic"],
                segment["underline"],
            )
            for segment in item["run_segments"]
        )
    return item[field]


def _comparable_field_value(field: str, value: Any) -> Any:
    """Normalize representation-only layout differences for Golden comparison.

    An absent before/after line value and an explicit zero are visually
    equivalent. Engine-specific tests separately require managed paragraphs to
    emit explicit zero values, while real-document Golden fixtures remain a
    visual/semantic baseline rather than an XML-serialization baseline.
    """

    if field in {"space_before", "space_after"} and value in {None, 0}:
        return 0
    return value


def _trim_run_segments(
    segments: tuple[tuple[Any, ...], ...], length: int
) -> tuple[tuple[Any, ...], ...]:
    """Trim only a terminal text difference from normalized run segments."""

    remaining = length
    trimmed: list[tuple[Any, ...]] = []
    for segment in segments:
        if remaining <= 0:
            break
        segment_length = min(segment[0], remaining)
        trimmed.append((segment_length, *segment[1:]))
        remaining -= segment_length
    return tuple(trimmed)


def _comparable_run_segments(
    actual: dict[str, Any], expected: dict[str, Any]
) -> tuple[tuple[Any, ...], ...]:
    """Compare heading formatting over text shared by both aligned paragraphs."""

    actual_segments = _field_value(actual, "run_segments")
    actual_text = _normalized_text(actual["_text"])
    expected_text = _normalized_text(expected["_text"])
    same_except_period = (
        actual_text + "。" == expected_text
        or expected_text + "。" == actual_text
    )
    if (
        same_except_period
        and "heading" in actual["style"].lower()
        and "heading" in expected["style"].lower()
    ):
        return _trim_run_segments(
            actual_segments,
            min(len(actual["_text"]), len(expected["_text"])),
        )
    return actual_segments


def compare_snapshots(
    actual: dict[str, Any],
    expected: dict[str, Any],
    *,
    allowed_unmatched: tuple[tuple[int, ...], tuple[int, ...]] = ((), ()),
) -> list[dict[str, Any]]:
    """Return field-level differences with text-free paragraph diagnostics."""

    differences: list[dict[str, Any]] = []
    actual_document_fields = ("sections", "tables", "inline_shapes", "headers", "footers")
    for field in actual_document_fields:
        if actual[field] != expected[field]:
            differences.append(
                {
                    "paragraph_index": None,
                    "expected_paragraph_index": None,
                    "text_hash": "document",
                    "field": field,
                    "expected": expected[field],
                    "actual": actual[field],
                }
            )

    alignment = align_paragraphs(actual["paragraphs"], expected["paragraphs"])
    actual_unmatched = tuple(item["index"] for item in alignment["actual_unmatched"])
    expected_unmatched = tuple(item["index"] for item in alignment["expected_unmatched"])
    if (actual_unmatched, expected_unmatched) != allowed_unmatched:
        for item in alignment["actual_unmatched"]:
            differences.append(
                {
                    "paragraph_index": item["index"],
                    "expected_paragraph_index": None,
                    "text_hash": item["text_hash"],
                    "field": "paragraph_presence",
                    "expected": "matched paragraph",
                    "actual": "unmatched paragraph",
                }
            )
        for item in alignment["expected_unmatched"]:
            differences.append(
                {
                    "paragraph_index": None,
                    "expected_paragraph_index": item["index"],
                    "text_hash": item["text_hash"],
                    "field": "paragraph_presence",
                    "expected": "unmatched paragraph",
                    "actual": "missing paragraph",
                }
            )

    for actual_item, expected_item in alignment["pairs"]:
        for field in _compared_fields(expected_item):
            actual_value = (
                _comparable_run_segments(actual_item, expected_item)
                if field == "run_segments"
                else _field_value(actual_item, field)
            )
            expected_value = _field_value(expected_item, field)
            if field == "run_segments":
                expected_value = _comparable_run_segments(
                    expected_item, actual_item
                )
            actual_value = _comparable_field_value(field, actual_value)
            expected_value = _comparable_field_value(field, expected_value)
            if actual_value != expected_value:
                differences.append(
                    {
                        "paragraph_index": actual_item["index"],
                        "expected_paragraph_index": expected_item["index"],
                        "text_hash": actual_item["text_hash"],
                        "field": field,
                        "expected": expected_value,
                        "actual": actual_value,
                    }
                )
    return differences


def format_differences(document_name: str, differences: Iterable[dict[str, Any]]) -> str:
    """Format compact failure details without exposing paragraph contents."""

    return "\n".join(
        (
            f"{document_name}: paragraph index={item['paragraph_index']} "
            f"text_hash={item['text_hash']} field={item['field']} "
            f"expected={item['expected']!r} actual={item['actual']!r}"
        )
        for item in differences
    )


__all__ = [
    "compare_snapshots",
    "format_differences",
    "snapshot",
    "text_hash",
]
