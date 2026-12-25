from __future__ import annotations

import re

from ..core.models import DocumentData, FormatConfig, ParagraphData, StyleRule
from ..infra.logging_utils import bind_log_context, log_event


TYPE_TO_NODE = {
    "cover": "封面字段",
    "title": "论文题目",
    "body": "正文_段落",
    "heading1": "一级标题",
    "heading2": "二级标题",
    "heading3": "三级标题",
    "heading4": "四级标题",
    "chinese_abstract": "中文摘要_标题",
    "chinese_abstract_text": "中文摘要_正文",
    "chinese_abstract_body": "中文摘要_正文",
    "chinese_abstract_key": "中文摘要_关键词",
    "english_abstract": "英文摘要_标题",
    "english_abstract_text": "英文摘要_正文",
    "english_abstract_body": "英文摘要_正文",
    "english_abstract_key": "英文摘要_关键词",
    "toc": "目录_总标题",
    "toc_abstract": "目录_摘要",
    "toc1": "目录_一级标题",
    "toc2": "目录_二级标题",
    "toc3": "目录_三级标题",
    "toc4": "目录_三级标题",
    "toc_entry": "目录_参考文献",
    "toc_field": "目录_总标题",
    "conclusion": "结论_标题",
    "conclusion_body": "结论_正文",
    "references": "参考文献_标题",
    "references_entry": "参考文献_条目",
    "references_category": "参考文献_分类标题",
    "acknowledgments": "致谢_标题",
    "acknowledgments_body": "致谢_正文",
    "afterword": "后记_标题",
    "afterword_body": "后记_正文",
    "originality_statement": "独创性声明_标题",
    "originality_statement_body": "独创性声明_正文",
    "authorization": "授权书_标题",
    "authorization_body": "授权书_正文",
    "introduction": "引言_标题",
    "introduction_body": "引言_正文",
    "appendix": "附录_标题",
    "appendix_body": "附录_内容",
    "appendix_subheading": "附录_子附录标题",
    "figure": "图片_标题",
    "figure_caption": "图片_图注",
    "table": "表格_标题",
    "table_header": "表格_表头",
    "table_body": "表格_表内容",
    "table_caption": "表格_表注",
    "equation": "公式",
    "footnote": "脚注",
    "endnote": "尾注",
}

_HEADING_LEVELS = ["heading1", "heading2", "heading3", "heading4"]

_CHINESE_NUMERALS = "零一二三四五六七八九"
_REFERENCE_PREFIX_RE = re.compile(r"^\s*(?:[\[(［【]\s*\d+\s*[\])］】]|(?:\d+\s*[\.\．、]))")


def _rule_id(prefix: str, paragraph: ParagraphData, rule: StyleRule | None = None) -> str:
    slug = re.sub(r"[^0-9a-zA-Z]+", "_", paragraph.type_id).strip("_").upper() or "UNKNOWN"
    return f"{prefix}_{slug}"


def _style_snapshot(style: StyleRule | None) -> dict | None:
    if style is None:
        return None
    return {
        "node": style.node,
        "inherit": style.inherit,
        "propertyCount": len(style.properties),
        "properties": dict(style.properties),
    }


def _to_chinese_numeral(n: int) -> str:
    """Render positive heading counters in Chinese, including 100 and beyond."""
    if n <= 0:
        return "零"
    if n <= 9:
        return _CHINESE_NUMERALS[n]
    if n <= 19:
        return "十" + (_CHINESE_NUMERALS[n % 10] if n % 10 != 0 else "")
    if n <= 99:
        tens = n // 10
        ones = n % 10
        result = _CHINESE_NUMERALS[tens] + "十"
        if ones != 0:
            result += _CHINESE_NUMERALS[ones]
        return result

    def four_digit(value: int) -> str:
        parts: list[str] = []
        gap = False
        for unit, base in (("千", 1000), ("百", 100), ("十", 10), ("", 1)):
            digit = value // base
            value %= base
            if digit:
                if gap and parts:
                    parts.append("零")
                parts.append(_CHINESE_NUMERALS[digit] + unit)
                gap = False
            elif parts and value:
                gap = True
        return "".join(parts)

    groups: list[int] = []
    while n:
        groups.append(n % 10000)
        n //= 10000
    units = ("", "万", "亿", "兆", "京")
    chunks: list[str] = []
    for position in range(len(groups) - 1, -1, -1):
        group = groups[position]
        if group == 0:
            if chunks and any(groups[:position]):
                chunks.append("零")
            continue
        if chunks and group < 1000 and chunks[-1] != "零":
            chunks.append("零")
        if position >= len(units):
            raise ValueError("PAPER_NUMBER_COUNTER_OUT_OF_RANGE")
        segment = four_digit(group)
        if position > 0 and 10 <= group < 20 and segment.startswith("一十"):
            segment = segment[1:]
        chunks.append(segment + units[position])
    return "".join(chunks)


def _to_latin_letter(n: int) -> str:
    """Convert a positive counter to the spreadsheet-style A, ..., Z, AA form."""
    if n <= 0:
        return ""
    result = ""
    while n:
        n, remainder = divmod(n - 1, 26)
        result = chr(ord("A") + remainder) + result
    return result


def _resolve_rule(paragraph: ParagraphData, config: FormatConfig) -> StyleRule | None:
    explicit_node = paragraph.meta.get("style_node")
    if isinstance(explicit_node, str) and explicit_node in config.style_rules:
        return _resolve_style_rule(explicit_node, config)
    if paragraph.type_id in config.style_rules:
        return _resolve_style_rule(paragraph.type_id, config)
    node = TYPE_TO_NODE.get(paragraph.type_id)
    if node:
        return _resolve_style_rule(node, config)
    return None


def _resolve_style_rule(node: str, config: FormatConfig, seen: set[str] | None = None) -> StyleRule | None:
    style = config.style_rules.get(node)
    if style is None:
        return None
    if not style.inherit:
        return style

    seen = seen or set()
    if node in seen:
        return style
    seen.add(node)

    parent = _resolve_style_rule(str(style.inherit), config, seen)
    if parent is None:
        return style

    return StyleRule(
        module=style.module or parent.module,
        node=style.node,
        inherit=style.inherit,
        description=style.description or parent.description,
        text=style.text or parent.text,
        properties={**parent.properties, **style.properties},
        extra={**parent.extra, **style.extra},
    )


def _format_counter(
    counter: int,
    numbering_format: str,
    numbering_type: str | None = None,
    context: dict[str, int] | None = None,
) -> str:
    """Replace a placeholder in the format string with the counter value.

    If the format contains a Chinese numeral (一/二/…), replace it with the
    Chinese representation of *counter*.  Otherwise replace the first Arabic
    digit run with *counter*.
    """
    if not numbering_format:
        return ""
    if context:
        for key, value in context.items():
            numbering_format = numbering_format.replace(f"{{{key}}}", str(value))
    if "{字母}" in numbering_format:
        numbering_format = numbering_format.replace("{字母}", _to_latin_letter(counter))
    if "{n}" in numbering_format:
        value = _to_chinese_numeral(counter) if numbering_type == "中文" else str(counter)
        return numbering_format.replace("{n}", value)
    # Chinese placeholder detection
    if any(c in numbering_format for c in "一二三四五六七八九十零"):
        chinese = _to_chinese_numeral(counter)
        # Replace the FIRST occurrence of a Chinese numeral character
        for ch in "一二三四五六七八九十零":
            if ch in numbering_format:
                return numbering_format.replace(ch, chinese, 1)
    # Arabic placeholder — replace first digit sequence
    arabic_match = re.search(r"\d+", numbering_format)
    if arabic_match:
        return numbering_format.replace(arabic_match.group(), str(counter), 1)
    return numbering_format


def _strip_reference_entry_prefix(text: str) -> tuple[str, list[str]]:
    stripped = text.lstrip()
    removed: list[str] = []
    while True:
        match = _REFERENCE_PREFIX_RE.match(stripped)
        if match is None:
            break
        token = match.group(0).strip()
        if not token:
            break
        removed.append(token)
        stripped = stripped[match.end():].lstrip()
    return (stripped or text.strip()), removed


def apply_numbering(doc: DocumentData, config: FormatConfig) -> DocumentData:
    with bind_log_context(stage="numbering", engine="FormatEngine", module="NumberingFormatter"):
        log_event("apply_numbering.start", paragraph_count=len(doc.paragraphs), result="OK")
        counters: dict[str, int] = {level: 0 for level in _HEADING_LEVELS}
        ref_counter: int = 0  # 参考文献条目独立计数器
        appendix_counter: int = 0

        for paragraph in doc.paragraphs:
            type_id = paragraph.type_id

            if type_id == "references":
                ref_counter = 0
                log_event(
                    "apply_numbering.reset.references",
                    paragraph_id=paragraph.id,
                    paragraph_type=paragraph.type_id,
                    text_preview=paragraph.text,
                    rule_id="FORMAT_NUMBERING_REFERENCES_RESET",
                    reason="references heading resets references-entry counter",
                    after={"refCounter": ref_counter},
                    result="OK",
                )

            if type_id in counters:
                level_idx = _HEADING_LEVELS.index(type_id)
                previous_counters = dict(counters)
                counters[type_id] += 1
                for sub_idx in range(level_idx + 1, len(_HEADING_LEVELS)):
                    counters[_HEADING_LEVELS[sub_idx]] = 0

                paragraph.meta["counter"] = counters[type_id]
                numbering_context = {
                    "chapter": counters["heading1"],
                    "section": counters["heading2"],
                    "subsection": counters["heading3"],
                    "subsubsection": counters["heading4"],
                }
                _apply_number_prefix(
                    paragraph,
                    config,
                    counters[type_id],
                    rule_id="FORMAT_NUMBERING_HEADING",
                    reason="heading paragraph increments its own counter and resets deeper levels",
                    before={"counters": previous_counters},
                    after={"counters": dict(counters)},
                    numbering_context=numbering_context,
                )
                continue

            if type_id == "appendix":
                appendix_counter = 0

            if type_id == "appendix_subheading":
                existing_prefix = paragraph.meta.get("number_prefix")
                if existing_prefix:
                    log_event(
                        "apply_numbering.appendix_subheading_preserved",
                        paragraph_id=paragraph.id,
                        paragraph_type=paragraph.type_id,
                        text_preview=paragraph.text,
                        reason="preserve an explicit appendix letter from the imported document",
                        number_prefix=existing_prefix,
                        result="OK",
                    )
                    continue
                appendix_counter += 1
                rule = _resolve_rule(paragraph, config)
                numbering_format = str(
                    rule.properties.get("numbering_format") if rule is not None else ""
                )
                if numbering_format:
                    paragraph.meta["counter"] = appendix_counter
                    paragraph.meta["number_prefix"] = (
                        _format_counter(
                            appendix_counter,
                            numbering_format,
                            str(rule.properties.get("numbering_type") or "") if rule else None,
                        ).rstrip()
                        + " "
                    )
                    log_event(
                        "apply_numbering.appendix_subheading",
                        paragraph_id=paragraph.id,
                        paragraph_type=paragraph.type_id,
                        text_preview=paragraph.text,
                        reason="apply the configured appendix-letter numbering format",
                        number_prefix=paragraph.meta["number_prefix"],
                        counter=appendix_counter,
                        result="OK",
                    )
                continue

            if type_id == "references_entry":
                previous_ref_counter = ref_counter
                ref_counter += 1
                original_text = paragraph.text
                cleaned_text, removed_tokens = _strip_reference_entry_prefix(original_text)
                if removed_tokens:
                    paragraph.text = cleaned_text
                    log_event(
                        "apply_numbering.references_entry.cleaned",
                        paragraph_id=paragraph.id,
                        paragraph_type=paragraph.type_id,
                        text_preview=original_text,
                        rule_id="FORMAT_NUMBERING_REFERENCES_ENTRY_CLEANUP",
                        reason="remove existing leading bibliography numbering before applying normalized prefix",
                        before={"text": original_text},
                        after={"text": paragraph.text, "removedTokens": removed_tokens},
                        result="OK",
                    )
                rule = _resolve_rule(paragraph, config)
                previous_prefix = paragraph.meta.pop("number_prefix", None)
                numbering_format = None
                if rule is not None:
                    numbering_format = rule.properties.get("numbering_format")
                paragraph.meta["counter"] = ref_counter
                paragraph.meta["word_auto_numbering"] = True
                paragraph.meta["numbering_format"] = str(numbering_format or "[{n}]")
                log_event(
                    "apply_numbering.paragraph",
                    paragraph_id=paragraph.id,
                    paragraph_type=paragraph.type_id,
                    text_preview=paragraph.text,
                    counter=ref_counter,
                    rule_id=_rule_id("FORMAT_NUMBERING_REFERENCES_ENTRY", paragraph, rule),
                    reason="references entry uses Word automatic bibliography numbering",
                    before={"refCounter": previous_ref_counter, "numberPrefix": previous_prefix},
                    after={
                        "refCounter": ref_counter,
                        "numberPrefix": None,
                        "wordAutoNumbering": True,
                        "styleNode": rule.node if rule is not None else None,
                    },
                    numbering_format=numbering_format,
                    number_prefix=None,
                    result="OK",
                )
                continue

        log_event("apply_numbering.done", counters=counters, ref_counter=ref_counter, result="OK")
        return doc


def _apply_number_prefix(
    paragraph,
    config: FormatConfig,
    counter: int,
    *,
    rule_id: str,
    reason: str,
    before: dict | None = None,
    after: dict | None = None,
    numbering_context: dict[str, int] | None = None,
) -> None:
    """Resolve the style rule and attach a formatted number_prefix."""
    rule = _resolve_rule(paragraph, config)
    event_rule_id = _rule_id(rule_id, paragraph, rule)
    if _should_preserve_heading_numbering(paragraph, rule):
        log_event(
            "apply_numbering.preserved",
            paragraph_id=paragraph.id,
            paragraph_type=paragraph.type_id,
            text_preview=paragraph.text,
            counter=counter,
            rule_id=event_rule_id,
            reason="preserve imported heading numbering style and only update hierarchy counter",
            before={
                **(before or {}),
                "numberPrefix": paragraph.meta.get("number_prefix"),
            },
            after={
                **(after or {}),
                "numberPrefix": paragraph.meta.get("number_prefix"),
                "styleNode": rule.node if rule is not None else None,
            },
            result="OK",
        )
        return
    if rule is None:
        log_event(
            "apply_numbering.skipped",
            paragraph_id=paragraph.id,
            paragraph_type=paragraph.type_id,
            text_preview=paragraph.text,
            rule_id=event_rule_id,
            reason="no style rule resolved for numbering",
            before=before,
            after=after,
            result="SKIP",
        )
        return
    numbering_format = rule.properties.get("numbering_format")
    if not numbering_format:
        log_event(
            "apply_numbering.skipped",
            paragraph_id=paragraph.id,
            paragraph_type=paragraph.type_id,
            text_preview=paragraph.text,
            rule_id=event_rule_id,
            reason="resolved rule has no numbering_format",
            before=before,
            after=after,
            result="SKIP",
        )
        return
    numbering_type = rule.properties.get("numbering_type")
    previous_prefix = paragraph.meta.get("number_prefix")
    numbering_format = _hierarchical_arabic_numbering_format(
        paragraph,
        config,
        str(numbering_format),
        str(numbering_type) if numbering_type else None,
        numbering_context,
    )
    number_prefix = _format_counter(
        counter,
        numbering_format,
        str(numbering_type) if numbering_type else None,
        numbering_context,
    )
    if paragraph.type_id == "heading1" and number_prefix and number_prefix.endswith(("章", "节", "篇")):
        number_prefix = f"{number_prefix} "
    if paragraph.type_id == "references_entry" and number_prefix:
        number_prefix = f"{number_prefix.rstrip()}  "
    paragraph.meta["number_prefix"] = number_prefix
    log_event(
        "apply_numbering.paragraph",
        paragraph_id=paragraph.id,
        paragraph_type=paragraph.type_id,
        text_preview=paragraph.text,
        counter=counter,
        rule_id=event_rule_id,
        reason=reason,
        before={
            **(before or {}),
            "numberPrefix": previous_prefix,
        },
        after={
            **(after or {}),
            "numberPrefix": paragraph.meta["number_prefix"],
            "styleNode": rule.node,
        },
        numbering_format=numbering_format,
        numbering_type=numbering_type,
        number_prefix=paragraph.meta["number_prefix"],
        result="OK",
    )


def _should_preserve_heading_numbering(paragraph: ParagraphData, rule: StyleRule | None) -> bool:
    if paragraph.type_id not in _HEADING_LEVELS or not paragraph.meta.get("preserve_numbering"):
        return False
    if rule is None:
        return True
    numbering_type = str(rule.properties.get("numbering_type") or "")
    prefix = str(paragraph.meta.get("number_prefix") or "")
    if numbering_type == "阿拉伯" and prefix and not re.search(r"\d", prefix):
        return False
    return True


def _hierarchical_arabic_numbering_format(
    paragraph: ParagraphData,
    config: FormatConfig,
    numbering_format: str,
    numbering_type: str | None,
    context: dict[str, int] | None,
) -> str:
    if numbering_type != "阿拉伯" or not context or not _uses_arabic_heading_hierarchy(config):
        return numbering_format
    normalized = numbering_format.strip().replace("．", ".")
    chapter = context.get("chapter", 0)
    section = context.get("section", 0)
    subsection = context.get("subsection", 0)

    if paragraph.type_id == "heading2" and chapter > 0 and normalized in {"{n}", "{n}."}:
        return "{chapter}.{n}"
    if paragraph.type_id == "heading3" and chapter > 0 and section > 0 and normalized == "{section}.{n}":
        return "{chapter}.{section}.{n}"
    if (
        paragraph.type_id == "heading4"
        and chapter > 0
        and section > 0
        and subsection > 0
        and normalized == "{section}.{subsection}.{n}"
    ):
        return "{chapter}.{section}.{subsection}.{n}"
    return numbering_format


def _uses_arabic_heading_hierarchy(config: FormatConfig) -> bool:
    heading1 = _style_rule_for_type("heading1", config)
    heading2 = _style_rule_for_type("heading2", config)
    return (
        heading1 is not None
        and heading2 is not None
        and heading1.properties.get("numbering_type") == "阿拉伯"
        and heading2.properties.get("numbering_type") == "阿拉伯"
    )


def _style_rule_for_type(type_id: str, config: FormatConfig) -> StyleRule | None:
    if type_id in config.style_rules:
        return _resolve_style_rule(type_id, config)
    node = TYPE_TO_NODE.get(type_id)
    if node:
        return _resolve_style_rule(node, config)
    return None


def apply_styles(doc: DocumentData, config: FormatConfig) -> DocumentData:
    with bind_log_context(stage="styles", engine="FormatEngine", module="StyleFormatter"):
        log_event("apply_styles.start", paragraph_count=len(doc.paragraphs), result="OK")
        for paragraph in doc.paragraphs:
            previous_style = paragraph.style
            resolved_style = _resolve_rule(paragraph, config)
            paragraph.style = resolved_style
            has_style = resolved_style is not None
            log_event(
                "apply_styles.paragraph",
                paragraph_id=paragraph.id,
                paragraph_type=paragraph.type_id,
                text_preview=paragraph.text,
                rule_id=_rule_id("FORMAT_STYLE", paragraph, resolved_style),
                reason="style rule resolved from paragraph type and configured node mapping" if has_style else "no style rule matched paragraph type",
                before={"style": _style_snapshot(previous_style)},
                after={"style": _style_snapshot(resolved_style)},
                node=resolved_style.node if resolved_style else None,
                has_style=has_style,
                result="OK" if has_style else "SKIP",
            )
        log_event("apply_styles.done", paragraph_count=len(doc.paragraphs), result="OK")
        return doc
