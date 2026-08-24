from __future__ import annotations

import re

from ..core.models import DocumentData, FormatConfig, ParagraphData, StyleRule
from ..infra.logging_utils import log_event


TYPE_TO_STYLE_NODE = {
    "figure": "图片_标题",
    "table": "表格_标题",
    "equation": "公式",
}

DEFAULT_NUMBERING_FORMAT = {
    "figure": "图{n}",
    "table": "表{n}",
    "equation": "({n})",
}

EXISTING_NUMBER_RE = {
    "figure": re.compile(r"^\s*图\s*\d+(?:[.\-]\d+)?\s*"),
    "table": re.compile(r"^\s*表\s*\d+(?:[.\-]\d+)?\s*"),
    "equation": re.compile(r"^\s*[（(]\s*\d+(?:[.\-]\d+)?\s*[）)]\s*"),
}


def _resolve_rule(paragraph: ParagraphData, config: FormatConfig) -> StyleRule | None:
    if paragraph.style is not None:
        return paragraph.style
    node = TYPE_TO_STYLE_NODE.get(paragraph.type_id)
    if node is None:
        return None
    return config.style_rules.get(node)


def _format_numbering(format_text: str, counter: int, chapter: int | None) -> str:
    formatted = format_text.replace("{n}", str(counter))
    if chapter is not None:
        formatted = formatted.replace("{chapter}", str(chapter))
    else:
        formatted = formatted.replace("{chapter}.", "").replace("{chapter}", "")
    return formatted


def _chapter_counter(paragraph: ParagraphData) -> int | None:
    raw = paragraph.meta.get("counter")
    if isinstance(raw, int) and raw > 0:
        return raw
    prefix = str(paragraph.meta.get("number_prefix") or paragraph.text or "")
    match = re.search(r"(?:第\s*)?(\d+)\s*章", prefix)
    if match:
        return int(match.group(1))
    return None


def apply_figure_table_formula_numbering(doc: DocumentData, config: FormatConfig) -> DocumentData:
    counters = {"figure": 0, "table": 0, "equation": 0}
    current_chapter: int | None = None
    applied = 0
    preserved = 0

    for paragraph in doc.paragraphs:
        if paragraph.type_id == "heading1":
            current_chapter = _chapter_counter(paragraph) or current_chapter
            continue

        if paragraph.type_id not in counters:
            continue

        pattern = EXISTING_NUMBER_RE[paragraph.type_id]
        if paragraph.meta.get("number_prefix") or pattern.match(paragraph.text):
            preserved += 1
            log_event(
                "apply_special_numbering.preserved",
                paragraph_id=paragraph.id,
                paragraph_type=paragraph.type_id,
                text_preview=paragraph.text,
                reason="caption or equation already has numbering",
                result="SKIP",
            )
            continue

        counters[paragraph.type_id] += 1
        rule = _resolve_rule(paragraph, config)
        numbering_format = None
        if rule is not None:
            numbering_format = rule.properties.get("numbering_format")
        numbering_format = str(numbering_format or DEFAULT_NUMBERING_FORMAT[paragraph.type_id])
        prefix = _format_numbering(numbering_format, counters[paragraph.type_id], current_chapter)
        if paragraph.type_id in {"figure", "table"} and prefix and not prefix.endswith(" "):
            prefix = f"{prefix} "
        elif paragraph.type_id == "equation" and prefix and not prefix.endswith(" "):
            prefix = f"{prefix} "

        paragraph.meta["counter"] = counters[paragraph.type_id]
        paragraph.meta["number_prefix"] = prefix
        applied += 1
        log_event(
            "apply_special_numbering.paragraph",
            paragraph_id=paragraph.id,
            paragraph_type=paragraph.type_id,
            text_preview=paragraph.text,
            rule_id=f"FORMAT_SPECIAL_NUMBERING_{paragraph.type_id.upper()}",
            reason="apply figure/table/equation numbering to unnumbered structural paragraph",
            numbering_format=numbering_format,
            number_prefix=prefix,
            chapter=current_chapter,
            counter=counters[paragraph.type_id],
            result="OK",
        )

    log_event(
        "apply_figure_table_formula_numbering.done",
        paragraph_count=len(doc.paragraphs),
        applied=applied,
        preserved=preserved,
        counters=counters,
        result="OK",
    )
    return doc


def apply_endnotes(doc: DocumentData, config: FormatConfig) -> DocumentData:
    """Reserved hook for endnote handling."""
    log_event("apply_endnotes.placeholder", paragraph_count=len(doc.paragraphs))
    return doc
