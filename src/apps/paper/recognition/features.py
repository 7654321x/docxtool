"""Fact extraction for the independent paper-recognition Shadow pipeline."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from ..core.models import DocumentData, FormatConfig, ParagraphData
from .model import PaperPhysicalFacts, PaperParagraphFeatures


_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_ASCII_RE = re.compile(r"[A-Za-z0-9]")
_REFERENCE_PREFIX_RE = re.compile(r"^\s*[\[［【]\s*\d+\s*[\]］】]")
_CHAPTER_PREFIX_RE = re.compile(r"^\s*第[一二三四五六七八九十百千万\d]+[章节篇](?:\s*|$)")
_DOTTED_PREFIX_RE = re.compile(
    r"^\s*\d+(?:[.．]\d+){1,3}(?:[.．、]?\s*|\t+)(?=\D|$)"
)
_CHINESE_LEVEL2_RE = re.compile(r"^\s*[一二三四五六七八九十百千万]+[、.．]\s*")
_CHINESE_LEVEL3_RE = re.compile(r"^\s*[（(][一二三四五六七八九十百千万]+[）)]\s*")
_NUMERIC_LEVEL4_RE = re.compile(r"^\s*(?:\d+[.．、]|[（(]\d+[）)])\s*")
_NUMERIC_LEVEL1_RE = re.compile(r"^\s*\d+(?:[、]|\s+|$)")
_FIGURE_PREFIX_RE = re.compile(r"^\s*(?:图|Figure|Fig\.?)\s*\d+", re.IGNORECASE)
_TABLE_PREFIX_RE = re.compile(r"^\s*(?:表|Table)\s*\d+", re.IGNORECASE)
_EQUATION_NUMBER_ONLY_RE = re.compile(
    r"^\s*[（(]\s*\d+(?:[.\-]\d*)?\s*[）)]\s*$"
)
_TITLE_PUNCTUATION_RE = re.compile(
    r"[\s\u3000:：;；,，.。！？!?、\[\]［］【】（）()《》<>\"'“”‘’\-—_]+"
)
_SENTENCE_PUNCTUATION = frozenset("。！？!?；;.")


def normalize_text(text: str) -> str:
    """Normalize width and whitespace while retaining visible word order."""

    normalized = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", " ", normalized).strip()


def compact_text(text: str) -> str:
    """Remove whitespace only; punctuation remains an observable fact."""

    return re.sub(r"\s+", "", normalize_text(text))


def title_key(text: str) -> str:
    """Return a conservative key for exact structural section titles."""

    return _TITLE_PUNCTUATION_RE.sub("", normalize_text(text)).casefold()


def _configured_heading_match(
    text: str, config: FormatConfig | None
) -> tuple[Any, re.Match[str]] | None:
    if config is None:
        return None
    for rule in sorted(config.heading_rules, key=lambda item: item.level, reverse=True):
        try:
            match = re.match(rule.pattern, text)
        except re.error:
            continue
        if match and not (
            match.end() < len(text)
            and text[match.end()] in "0123456789.．"
        ):
            return rule, match
    return None


def _heading_fact(text: str, config: FormatConfig | None) -> tuple[str, int | None, str]:
    configured = _configured_heading_match(text, config)
    if configured is not None:
        rule, match = configured
        return match.group(0), rule.level, f"template:{rule.node}"

    for pattern, level, source in (
        (_CHAPTER_PREFIX_RE, 1, "structural:chapter-prefix"),
        (_DOTTED_PREFIX_RE, None, "structural:dotted-prefix"),
        (_CHINESE_LEVEL2_RE, 2, "structural:chinese-level2-prefix"),
        (_CHINESE_LEVEL3_RE, 3, "structural:chinese-level3-prefix"),
        (_NUMERIC_LEVEL4_RE, 4, "structural:numeric-level4-prefix"),
        (_NUMERIC_LEVEL1_RE, 1, "structural:numeric-level1-prefix"),
    ):
        match = pattern.match(text)
        if not match:
            continue
        if level is None:
            level = match.group(0).count(".") + match.group(0).count("．") + 1
        return match.group(0), level, source
    return "", None, ""


def _optional_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _optional_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _feature_for_paragraph(
    paragraph: ParagraphData, paragraph_index: int, config: FormatConfig | None
) -> PaperParagraphFeatures:
    meta = paragraph.meta
    raw_value = meta.get("raw_text")
    raw_text = raw_value if isinstance(raw_value, str) else paragraph.text
    if not raw_text and paragraph.text:
        raw_text = paragraph.text
    normalized = normalize_text(raw_text)
    compact = compact_text(raw_text)
    heading_prefix, numeric_level, _heading_source = _heading_fact(raw_text, config)
    source_index = _optional_int(meta.get("source_paragraph_index"))
    container_kind = _optional_text(meta.get("container_kind")) or ""
    field_instructions = _optional_text(meta.get("field_instructions")) or ""
    binding_raw_text = meta.get("binding_raw_text")
    block_type = _optional_text(meta.get("block_type")) or ""
    is_in_toc_container = (
        _optional_bool(meta.get("is_in_toc_container")) is True
        or container_kind.casefold() == "toc"
    )
    is_table = _optional_bool(meta.get("is_table")) is True or block_type == "table"
    explicit_blank = _optional_bool(meta.get("is_blank"))
    is_blank = explicit_blank if explicit_blank is not None else not raw_text.strip()
    explicit_page_break = _optional_bool(meta.get("has_page_break"))
    has_page_break = explicit_page_break
    if has_page_break is None and isinstance(binding_raw_text, str) and "\f" in binding_raw_text:
        has_page_break = True

    toc_level = _optional_int(meta.get("toc_level"))
    legacy_type_id = paragraph.type_id if isinstance(paragraph.type_id, str) else ""
    physical = meta.get("physical_facts")
    if isinstance(physical, PaperPhysicalFacts):
        style_name = physical.style_name
        alignment = physical.alignment
        font_size = physical.font_size
        bold = physical.bold
        outline_level = physical.outline_level
    else:
        style_name = _optional_text(meta.get("style_name")) or ""
        alignment = _optional_text(meta.get("alignment"))
        font_size = meta.get("font_size") if isinstance(meta.get("font_size"), (str, int, float)) else None
        bold = _optional_bool(meta.get("bold"))
        outline_level = _optional_int(meta.get("outline_level"))

    return PaperParagraphFeatures(
        paragraph_id=paragraph.id,
        paragraph_index=paragraph_index,
        raw_text=raw_text,
        normalized_text=normalized,
        compact_text=compact,
        text_length=len(normalized),
        contains_cjk=bool(_CJK_RE.search(normalized)),
        contains_ascii=bool(_ASCII_RE.search(normalized)),
        ends_with_sentence_punctuation=bool(normalized and normalized[-1] in _SENTENCE_PUNCTUATION),
        contains_colon=":" in normalized or "：" in normalized,
        heading_number_prefix=heading_prefix,
        numeric_heading_level=numeric_level,
        reference_number_prefix=(
            _REFERENCE_PREFIX_RE.match(raw_text).group(0).strip()
            if _REFERENCE_PREFIX_RE.match(raw_text)
            else ""
        ),
        figure_prefix=(
            _FIGURE_PREFIX_RE.match(raw_text).group(0).strip()
            if _FIGURE_PREFIX_RE.match(raw_text)
            else ""
        ),
        table_prefix=(
            _TABLE_PREFIX_RE.match(raw_text).group(0).strip()
            if _TABLE_PREFIX_RE.match(raw_text)
            else ""
        ),
        equation_prefix=(
            _EQUATION_NUMBER_ONLY_RE.match(raw_text).group(0).strip()
            if _EQUATION_NUMBER_ONLY_RE.match(raw_text)
            else ""
        ),
        style_name=style_name,
        alignment=alignment,
        font=_optional_text(meta.get("font")),
        dominant_font=_optional_text(meta.get("dominant_font")),
        font_size=font_size,
        bold=bold,
        outline_level=outline_level,
        paragraph_source_index=source_index,
        container_kind=container_kind,
        is_in_toc_container=is_in_toc_container,
        is_table=is_table,
        is_blank=is_blank,
        has_page_break=has_page_break,
        has_section_break=_optional_bool(meta.get("has_section_break")),
        field_instructions=field_instructions,
        toc_level=toc_level,
        legacy_type_id=legacy_type_id,
    )


def extract_features(
    document: DocumentData, config: FormatConfig | None = None
) -> tuple[PaperParagraphFeatures, ...]:
    """Extract facts without mutating ``document`` or any paragraph in it."""

    return tuple(
        _feature_for_paragraph(paragraph, index, config)
        for index, paragraph in enumerate(document.paragraphs)
    )


class PaperFeatureExtractor:
    """Small object facade for callers that prefer an explicit extractor."""

    def __init__(self, config: FormatConfig | None = None) -> None:
        self.config = config

    def extract(self, document: DocumentData) -> tuple[PaperParagraphFeatures, ...]:
        return extract_features(document, self.config)


extract_paragraph_features = extract_features


__all__ = [
    "PaperFeatureExtractor",
    "compact_text",
    "extract_features",
    "extract_paragraph_features",
    "normalize_text",
    "title_key",
]
