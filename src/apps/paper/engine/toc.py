from __future__ import annotations

from dataclasses import replace

from ..core.models import DocumentData, FormatConfig, ParagraphData
from ..infra.logging_utils import log_event


TOC_TYPES = {"toc", "toc_abstract", "toc1", "toc2", "toc3", "toc4", "toc_entry", "toc_field"}
TOC_SOURCE_TAIL_TYPES = {"references", "acknowledgments", "afterword", "conclusion", "appendix"}
TOC_INSERT_BEFORE_TYPES = {
    "heading1",
    "heading2",
    "heading3",
    "heading4",
    "body",
    "references",
    "conclusion",
    "acknowledgments",
    "appendix",
}


def _to_roman(n: int) -> str:
    values = [
        (1000, "m"),
        (900, "cm"),
        (500, "d"),
        (400, "cd"),
        (100, "c"),
        (90, "xc"),
        (50, "l"),
        (40, "xl"),
        (10, "x"),
        (9, "ix"),
        (5, "v"),
        (4, "iv"),
        (1, "i"),
    ]
    result = []
    for value, symbol in values:
        while n >= value:
            result.append(symbol)
            n -= value
    return "".join(result).upper()


def _toc_style_type(source: ParagraphData) -> str | None:
    type_id = source.type_id
    if type_id in {"chinese_abstract", "english_abstract"}:
        return "toc_abstract"
    if type_id.startswith("heading") and type_id[-1].isdigit():
        if "include_in_toc" in source.meta:
            if not source.meta.get("include_in_toc"):
                return None
            toc_level = source.meta.get("toc_level")
            if isinstance(toc_level, int) and toc_level > 0:
                return f"toc{toc_level}"
        level = int(type_id[-1])
        if level > 3:
            return None
        return f"toc{level}"
    if type_id in TOC_SOURCE_TAIL_TYPES:
        return "toc1"
    return None


def _source_title(source: ParagraphData) -> str:
    if source.type_id == "chinese_abstract":
        return source.text or "摘要"
    if source.type_id == "english_abstract":
        return source.text or "Abstract"
    prefix = source.meta.get("number_prefix", "")
    text = source.text
    return f"{prefix}{text}" if prefix and not text.startswith(prefix) else text


def _estimated_page(source: ParagraphData, roman_seen: int, arabic_page: int) -> tuple[str, int, int]:
    if source.type_id in {"chinese_abstract", "english_abstract"}:
        roman_seen += 1
        return _to_roman(roman_seen), roman_seen, arabic_page
    return str(max(arabic_page, 1)), roman_seen, arabic_page


def collect_toc_entries(doc: DocumentData, config: FormatConfig) -> list[ParagraphData]:
    log_event("collect_toc_entries.start", paragraph_count=len(doc.paragraphs))
    entries: list[ParagraphData] = []
    roman_seen = 0
    arabic_page = 1
    chars_on_page = 0

    for source in doc.paragraphs:
        if source.type_id in TOC_TYPES:
            continue

        toc_type = _toc_style_type(source)
        if toc_type is None:
            if source.type_id not in {"chinese_abstract_text", "english_abstract_text"}:
                chars_on_page += len(source.text)
                if chars_on_page > 1200:
                    arabic_page += 1
                    chars_on_page = 0
            continue

        page, roman_seen, arabic_page = _estimated_page(source, roman_seen, arabic_page)
        entries.append(
            ParagraphData(
                id=f"toc:{source.id}",
                text=f"{_source_title(source)}\t{page}",
                type_id=toc_type,
                meta={"toc_source_id": source.id, "toc_page": page},
            )
        )
        log_event(
            "collect_toc_entries.entry",
            source_id=source.id,
            source_type=source.type_id,
            toc_type=toc_type,
            title=_source_title(source),
            page=page,
        )
        chars_on_page += len(source.text)
        if chars_on_page > 1200:
            arabic_page += 1
            chars_on_page = 0

    log_event("collect_toc_entries.done", entry_count=len(entries))
    return entries


def _toc_meta_for_source(source: ParagraphData) -> dict[str, object]:
    if source.type_id in {"chinese_abstract", "english_abstract"}:
        return {"toc_tc_text": _source_title(source), "toc_tc_level": 1, "toc_suppress_outline": True}
    if source.type_id in TOC_SOURCE_TAIL_TYPES:
        return {"toc_tc_text": _source_title(source), "toc_tc_level": 1, "toc_suppress_outline": True}
    if source.type_id.startswith("heading") and source.type_id[-1].isdigit():
        meta: dict[str, object] = {}
        if "include_in_toc" in source.meta:
            include_in_toc = bool(source.meta.get("include_in_toc"))
            toc_level = source.meta.get("toc_level")
            meta["toc_outline_level"] = toc_level if include_in_toc and isinstance(toc_level, int) else None
        return meta
    return {}


def _mark_word_toc_sources(paragraphs: list[ParagraphData]) -> list[ParagraphData]:
    marked: list[ParagraphData] = []
    for paragraph in paragraphs:
        meta = _toc_meta_for_source(paragraph)
        if meta:
            marked.append(replace(paragraph, meta={**paragraph.meta, **meta}))
        else:
            marked.append(paragraph)
    return marked


def _find_toc_index(paragraphs: list[ParagraphData]) -> int | None:
    for idx, paragraph in enumerate(paragraphs):
        if paragraph.type_id == "toc":
            return idx
    return None


def _default_toc_insert_index(paragraphs: list[ParagraphData]) -> int:
    for idx, paragraph in enumerate(paragraphs):
        if paragraph.type_id in TOC_INSERT_BEFORE_TYPES:
            return idx
    return len(paragraphs)


def _skip_existing_toc(paragraphs: list[ParagraphData], start: int) -> int:
    idx = start
    while idx < len(paragraphs) and paragraphs[idx].type_id in TOC_TYPES:
        idx += 1
    return idx


def apply_toc(doc: DocumentData, config: FormatConfig, *, prefer_word_field: bool = True) -> DocumentData:
    log_event("apply_toc.start", paragraph_count=len(doc.paragraphs))
    entries = collect_toc_entries(doc, config)
    existing_toc_index = _find_toc_index(doc.paragraphs)
    if not entries and existing_toc_index is None:
        log_event("apply_toc.skipped", reason="no_entries")
        return doc

    paragraphs = _mark_word_toc_sources(list(doc.paragraphs))
    title_text = (config.style_rules.get("目录_总标题").text if config.style_rules.get("目录_总标题") else None) or "目录"
    toc_index = _find_toc_index(paragraphs)
    if toc_index is None:
        toc_index = _default_toc_insert_index(paragraphs)
        remove_until = toc_index
        title = ParagraphData(
            id="toc:title",
            text=title_text,
            type_id="toc",
            meta={"toc_suppress_outline": True},
        )
    else:
        remove_until = _skip_existing_toc(paragraphs, toc_index)
        title = ParagraphData(
            id=paragraphs[toc_index].id,
            text=title_text,
            type_id="toc",
            meta={**paragraphs[toc_index].meta, "toc_suppress_outline": True},
        )

    if prefer_word_field:
        toc_block = [title, ParagraphData(id="toc:field", text="", type_id="toc_field", meta={"toc_field": True})]
        mode = "word_field"
    else:
        toc_block = [title, *entries]
        mode = "static_entries"
    updated = paragraphs[:toc_index] + toc_block + paragraphs[remove_until:]
    log_event(
        "apply_toc.done",
        mode=mode,
        toc_index=toc_index,
        removed_until=remove_until,
        entry_count=len(entries),
        paragraph_count=len(updated),
    )
    return replace(doc, paragraphs=updated)
