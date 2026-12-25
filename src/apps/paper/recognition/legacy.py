"""Canonical legacy-authoritative Paper semantic rules.

All semantic type inference, contextual refinement and numbering cleanup live
here. The DOCX reader is a physical adapter and the V2 recognizer remains a
diagnostic Shadow until full golden-sample equivalence is proven.
"""

from __future__ import annotations

import re

from ..core.models import DocumentData, FormatConfig, HeadingRule, ParagraphData
from ..infra.logging_utils import bind_log_context, log_event, preview_text


_REF_RE = re.compile(r"^[\[(［【]\s*\d+\s*[\])］】]")
_TOC_RE = re.compile(r"\.{4,}\s*\d+$")
_TOC_LEVEL_TYPES = {"toc1", "toc2", "toc3", "toc4"}
_H1_RE = re.compile(r"^第[一二三四五六七八九十百\d]+[章节篇]\s*")
_H2_RE = re.compile(r"^[一二三四五六七八九十]+[、.．]\s*")
_H3_RE = re.compile(r"^（[一二三四五六七八九十]+）")
_H4_RE = re.compile(r"^(?:\d+[.．、]|[（(]\d+[）)])\s*")
_NUMERIC_DOTTED_HEADING_RE = re.compile(r"^(\d+(?:[.．]\d+){1,4})(?:[.．、]?\s*|\t+)(?=\D|$)")
_COVER_RE = re.compile(r"(大学|学院|本科毕业论文|毕业论文|论文题目|题目[:：]|学生姓名|姓名[:：]|学号[:：]|专业[:：]|指导教师)")
_FRONT_START_RE = re.compile(r"^(摘\s*要|Abstract|目\s*录|目录|绪\s*论|引\s*言|第[一二三四五六七八九十\d]+章)", re.IGNORECASE)
_SIGNATURE_RE = re.compile(r"(作者)?签\s*名[\s:：]")
_DATE_RE = re.compile(r"^\d{4}\s*年\d{1,2}\s*月\d{1,2}\s*日\s*$")
_FIGURE_RE = re.compile(r"^(图|Figure|Fig\.?)\s*\d")
_TABLE_RE = re.compile(r"^(表|Table)\s*\d")
_EQUATION_RE = re.compile(r"^\(\d+[.\-]?\d*\)\s*$")
_COVER_FIELD_RE = re.compile(r"(本科毕业论文|毕业论文|论文题目|题目[:：]|学生姓名|姓名[:：]|学号[:：]|专业[:：]|指导教师)")
_SCHOOL_NAME_RE = re.compile(r"(大学|学院)$")
_REFERENCE_ENTRY_TYPES = {"body", "heading4", "references_entry"}
_HEADING_PREFIX_RES = (
    _H1_RE,
    re.compile(r"^[一二三四五六七八九十百]+[、.．]\s*"),
    re.compile(r"^[（(][一二三四五六七八九十百]+[）)]\s*"),
    _NUMERIC_DOTTED_HEADING_RE,
    re.compile(r"^(?:\d+[.．、]\s*|[（(]\d+[）)]\s*)"),
)

_REAL_CHINESE_ABSTRACT_TITLES = {"\u6458\u8981", "\u4e2d\u6587\u6458\u8981"}
_REAL_ENGLISH_ABSTRACT_TITLES = {"abstract"}
_REAL_TOC_TITLES = {"\u76ee\u5f55", "\u76ee\u3000\u5f55"}
_REAL_REFERENCE_TITLES = {"\u53c2\u8003\u6587\u732e"}
_REAL_CONCLUSION_TITLES = {"\u7ed3\u8bba", "\u7ed3\u8bed"}
_REAL_ACKNOWLEDGMENT_TITLES = {"\u81f4\u8c22"}
_REAL_AFTERWORD_TITLES = {"\u540e\u8bb0"}
_REAL_ORIGINALITY_TITLES = {"\u72ec\u521b\u6027\u58f0\u660e"}
_REAL_AUTHORIZATION_TITLES = {"\u7248\u6743\u6388\u6743\u4e66", "\u6388\u6743\u4e66"}
_REAL_INTRODUCTION_TITLES = {"\u5f15\u8a00", "\u7eea\u8bba"}
_REAL_APPENDIX_TITLES = {"\u9644\u5f55"}
_REAL_REFERENCE_CATEGORY_TITLES = {"\u4e2d\u6587\u8457\u4f5c", "\u4e2d\u6587\u8bba\u6587", "\u5916\u6587\u8457\u4f5c", "\u5916\u6587\u8bba\u6587"}
_APPENDIX_SUBHEADING_RE = re.compile(r"^(\u9644\u5f55\s*[A-ZＡ-Ｚ])(?:\s|$)", re.IGNORECASE)
_SECTION_TITLE_NOISE_RE = re.compile(r"[\s\u3000:：;；,，.。、\[\]【】（）()《》<>\"'“”‘’\-—_]+")
_ENGLISH_ABSTRACT_BODY_RE = re.compile(r"^\s*abstract\s*[:：]\s*\S+", re.IGNORECASE)
_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_CJK_RE = re.compile(r"[\u3400-\u9fff]")


def _is_discardable_blank(paragraph: ParagraphData) -> bool:
    return bool(paragraph.meta.get("is_blank")) and not paragraph.meta.get("asset_passthrough")


def _strip_numbering(text: str) -> str:
    text = re.sub(r"^第[一二三四五六七八九十百\d]+[章节篇]\s*", "", text)
    text = re.sub(r"^[一二三四五六七八九十百]+[、.．]\s*", "", text)
    text = re.sub(r"^[（(][一二三四五六七八九十百]+[）)]\s*", "", text)
    text = re.sub(r"^\d+(?:[.．]\d+){1,4}[.．、]?\s*", "", text)
    text = re.sub(r"^\d+\.\d+\s*", "", text)
    text = re.sub(r"^\d+[.．、]\s*", "", text)
    text = re.sub(r"^[（(]\d+[）)]\s*", "", text)
    return text.strip()


def _section_title_key(text: str) -> str:
    return _SECTION_TITLE_NOISE_RE.sub("", text).lower()


def _heading_number_prefix(text: str) -> str:
    for pattern in _HEADING_PREFIX_RES:
        match = pattern.match(text)
        if match:
            return match.group(0)
    return ""


def _numeric_dotted_heading_type(text: str) -> str | None:
    match = _NUMERIC_DOTTED_HEADING_RE.match(text)
    if not match:
        return None
    level = match.group(1).replace("．", ".").count(".") + 1
    if level == 2:
        return "heading2"
    if level == 3:
        return "heading3"
    return "heading4"


def _match_heading_rule(text: str, config: FormatConfig | None = None) -> tuple[HeadingRule, re.Match[str]] | None:
    if config is None:
        return None
    for rule in sorted(config.heading_rules, key=lambda item: item.level, reverse=True):
        try:
            match = re.match(rule.pattern, text)
        except re.error as exc:
            log_event(
                "read_docx.heading_rule.invalid",
                rule_id=rule.node,
                pattern=rule.pattern,
                reason=str(exc),
                result="WARN",
            )
            continue
        if match:
            return rule, match
    return None


def _looks_like_english_title(text: str) -> bool:
    clean = text.strip()
    if not clean or _CJK_RE.search(clean):
        return False
    lower = clean.lower()
    if lower.startswith(("abstract", "keywords", "key words")):
        return False
    return bool(_ASCII_LETTER_RE.search(clean))


def _looks_like_english_abstract_body(text: str) -> bool:
    return bool(_ENGLISH_ABSTRACT_BODY_RE.match(text.strip()))


def _infer_type(text: str, style_name: str = "", config: FormatConfig | None = None) -> str:
    clean = text.strip()
    style = style_name.lower()
    if not clean:
        return "body"
    if "toc 1" in style or "目录 1" in style:
        return "toc1"
    if "toc 2" in style or "目录 2" in style:
        return "toc2"
    if "toc 3" in style or "目录 3" in style:
        return "toc3"
    if "toc 4" in style or "目录 4" in style:
        return "toc4"
    section_key = _section_title_key(clean)
    if section_key in _REAL_CHINESE_ABSTRACT_TITLES:
        return "chinese_abstract"
    if section_key in _REAL_ENGLISH_ABSTRACT_TITLES:
        return "english_abstract"
    if section_key in _REAL_TOC_TITLES:
        return "toc"
    if section_key in _REAL_REFERENCE_TITLES:
        return "references"
    if section_key in _REAL_CONCLUSION_TITLES:
        return "conclusion"
    if section_key in _REAL_ACKNOWLEDGMENT_TITLES:
        return "acknowledgments"
    if section_key in _REAL_AFTERWORD_TITLES:
        return "afterword"
    if section_key in _REAL_ORIGINALITY_TITLES:
        return "originality_statement"
    if section_key in _REAL_AUTHORIZATION_TITLES:
        return "authorization"
    if section_key in _REAL_INTRODUCTION_TITLES:
        return "introduction"
    if section_key in _REAL_APPENDIX_TITLES:
        return "appendix"
    if section_key in _REAL_REFERENCE_CATEGORY_TITLES:
        return "references_category"
    if _APPENDIX_SUBHEADING_RE.match(clean):
        return "appendix_subheading"
    if section_key.startswith("\u5173\u952e\u8bcd") or section_key.startswith("\u4e2d\u6587\u5173\u952e\u8bcd"):
        return "chinese_abstract_key"
    if section_key.startswith(("keywords", "keyword")):
        return "english_abstract_key"
    heading_match = _match_heading_rule(clean, config)
    if heading_match:
        return heading_match[0].type_id
    if "heading 1" in style or "标题 1" in style:
        return "heading1"
    if "heading 2" in style or "标题 2" in style:
        return "heading2"
    if "heading 3" in style or "标题 3" in style:
        return "heading3"
    if clean in {"摘要", "中文摘要"}:
        return "chinese_abstract"
    if clean == "Abstract":
        return "english_abstract"
    if clean == "目录":
        return "toc"
    if _TOC_RE.search(clean):
        return "toc1"
    if clean == "参考文献":
        return "references"
    if clean in {"结论", "结语"}:
        return "conclusion"
    if clean == "致谢":
        return "acknowledgments"
    if clean == "后记":
        return "afterword"
    if clean.startswith("关键词"):
        return "chinese_abstract_key"
    if clean.startswith("Keywords"):
        return "english_abstract_key"
    if _REF_RE.match(clean):
        return "references_entry"
    if _H1_RE.match(clean):
        return "heading1"
    if _H2_RE.match(clean):
        return "heading2"
    if _H3_RE.match(clean):
        return "heading3"
    numeric_heading = _numeric_dotted_heading_type(clean)
    if numeric_heading:
        return numeric_heading
    if _H4_RE.match(clean):
        return "heading4"
    if _COVER_FIELD_RE.search(clean) and len(clean) <= 80:
        return "cover"
    if _SCHOOL_NAME_RE.search(clean) and len(clean) <= 30:
        return "cover"
    return "body"


def _refine_context_types(paragraphs: list[ParagraphData], config: FormatConfig | None = None) -> None:
    for paragraph in paragraphs:
        if paragraph.type_id.startswith("heading"):
            configured_match = _match_heading_rule(paragraph.text, config)
            if configured_match:
                rule, match = configured_match
                number_prefix = match.group(0)
                paragraph.text = paragraph.text[match.end():].strip()
                paragraph.meta["heading_rule_node"] = rule.node
                paragraph.meta["heading_rule_level"] = rule.level
                paragraph.meta["heading_rule_pattern"] = rule.pattern
                numeric_type = _numeric_dotted_heading_type(number_prefix.strip())
                if numeric_type is not None:
                    paragraph.type_id = numeric_type
                include_in_toc = rule.include_in_toc
                toc_level = rule.toc_level if rule.toc_level is not None else (rule.level if include_in_toc else None)
                if numeric_type is not None and numeric_type != rule.type_id:
                    numeric_level = int(numeric_type[-1])
                    include_in_toc = numeric_level <= 3
                    toc_level = numeric_level if include_in_toc else None
                paragraph.meta["include_in_toc"] = include_in_toc
                paragraph.meta["toc_level"] = toc_level
                if number_prefix and rule.preserve_numbering:
                    paragraph.meta["number_prefix"] = number_prefix
                    paragraph.meta["preserve_numbering"] = True
            else:
                number_prefix = _heading_number_prefix(paragraph.text)
                paragraph.text = _strip_numbering(paragraph.text)
                if number_prefix:
                    paragraph.meta["number_prefix"] = number_prefix
                    paragraph.meta["preserve_numbering"] = True
        elif paragraph.type_id == "appendix_subheading":
            match = _APPENDIX_SUBHEADING_RE.match(paragraph.text.strip())
            if match:
                paragraph.text = paragraph.text.strip()[match.end():].strip()
                paragraph.meta["number_prefix"] = f"{match.group(1).strip()} "
                paragraph.meta["preserve_numbering"] = True
        raw_text = str(paragraph.meta.get("raw_text") or paragraph.text).strip()
        if _SIGNATURE_RE.search(raw_text):
            paragraph.type_id = "signature"
        elif _DATE_RE.search(raw_text):
            paragraph.type_id = "date"
        elif _FIGURE_RE.match(raw_text):
            paragraph.type_id = "figure"
            paragraph.meta["no_numbering"] = True
        elif _TABLE_RE.match(raw_text):
            paragraph.type_id = "table"
            paragraph.meta["no_numbering"] = True
        elif _EQUATION_RE.match(raw_text):
            paragraph.type_id = "equation"
            paragraph.meta["no_numbering"] = True

    first_heading_index = next(
        (
            idx
            for idx, paragraph in enumerate(paragraphs)
            if paragraph.type_id.startswith("heading")
            or paragraph.type_id
            in {
                "conclusion",
                "references",
                "acknowledgments",
                "appendix",
                "originality_statement",
                "authorization",
                "introduction",
            }
        ),
        len(paragraphs),
    )
    for idx in range(max(first_heading_index - 1, 0)):
        title = paragraphs[idx]
        abstract_body = paragraphs[idx + 1]
        if title.type_id not in {"body", "cover"}:
            continue
        if abstract_body.type_id not in {"body", "cover"}:
            continue
        if not _looks_like_english_title(title.text):
            continue
        if not _looks_like_english_abstract_body(abstract_body.text):
            continue
        title.type_id = "english_abstract"
        abstract_body.type_id = "english_abstract_body"

    front_index = next(
        (
            idx
            for idx, paragraph in enumerate(paragraphs)
            if paragraph.type_id in {
                "chinese_abstract",
                "english_abstract",
                "toc",
                "originality_statement",
                "authorization",
                "introduction",
            } or _FRONT_START_RE.match(paragraph.text.strip())
        ),
        None,
    )
    if front_index is not None:
        title_marked = False
        school_marked = False
        for paragraph in paragraphs[:front_index]:
            if paragraph.type_id == "body" and not title_marked:
                candidate = paragraph.text.strip()
                if (
                    len(candidate) >= 6
                    and _CJK_RE.search(candidate)
                    and not _COVER_FIELD_RE.search(candidate)
                    and not _SCHOOL_NAME_RE.search(candidate)
                ):
                    paragraph.type_id = "title"
                    title_marked = True
                    paragraph.meta["style_node"] = "论文题目"
            if paragraph.type_id == "title":
                paragraph.meta["style_node"] = "论文题目"
            elif paragraph.type_id == "cover":
                if not school_marked and _SCHOOL_NAME_RE.search(paragraph.text):
                    paragraph.meta["style_node"] = "学校名称"
                    school_marked = True
                else:
                    paragraph.meta["style_node"] = "封面字段"
            if paragraph.type_id not in {"title", "cover"}:
                paragraph.type_id = "cover"
        paragraphs[:] = [
            paragraph
            for index, paragraph in enumerate(paragraphs)
            if index < front_index or not _is_discardable_blank(paragraph)
        ]
    else:
        paragraphs[:] = [paragraph for paragraph in paragraphs if not _is_discardable_blank(paragraph)]

    in_toc = False
    for paragraph in paragraphs:
        text = paragraph.text.strip()
        if paragraph.type_id in _TOC_LEVEL_TYPES:
            paragraph.meta["toc_level"] = int(paragraph.type_id[-1])
        if text in {"目录", "目  录", "目　录"}:
            paragraph.type_id = "toc"
            in_toc = True
            continue
        if in_toc:
            if _TOC_RE.search(text) or re.search(r"\t\d+\s*$", text):
                if paragraph.type_id not in _TOC_LEVEL_TYPES:
                    paragraph.type_id = "toc1"
                paragraph.meta["toc_level"] = int(paragraph.type_id[-1])
                continue
            in_toc = False

    section: str | None = None
    for paragraph in paragraphs:
        text = paragraph.text.strip()
        if paragraph.type_id == "chinese_abstract":
            section = "chinese_abstract"
            continue
        if paragraph.type_id == "english_abstract":
            section = "english_abstract"
            continue
        if paragraph.type_id == "chinese_abstract_key":
            section = None
            continue
        if paragraph.type_id == "english_abstract_key":
            section = None
            continue
        if paragraph.type_id == "originality_statement":
            section = "originality_statement"
            continue
        if paragraph.type_id == "authorization":
            section = "authorization"
            continue
        if paragraph.type_id == "introduction":
            section = "introduction"
            continue
        if paragraph.type_id in {
            "toc",
            "heading1",
            "references",
            "references_category",
            "conclusion",
            "acknowledgments",
            "afterword",
            "appendix",
            "appendix_subheading",
        }:
            section = None
            continue
        if section == "chinese_abstract" and paragraph.type_id in {"body", "cover"} and text:
            paragraph.type_id = "chinese_abstract_body"
        elif section == "english_abstract" and paragraph.type_id in {"body", "cover"} and text:
            paragraph.type_id = "english_abstract_body"
        elif section == "originality_statement" and paragraph.type_id in {"body", "cover"} and text:
            paragraph.type_id = "originality_statement_body"
        elif section == "authorization" and paragraph.type_id in {"body", "cover"} and text:
            paragraph.type_id = "authorization_body"
        elif section == "introduction" and paragraph.type_id in {"body", "cover"} and text:
            paragraph.type_id = "introduction_body"

    propagation: str | None = None
    for paragraph in paragraphs:
        if paragraph.type_id == "references":
            propagation = "references_entry"
            continue
        if paragraph.type_id == "conclusion":
            propagation = "conclusion_body"
            continue
        if paragraph.type_id == "appendix":
            propagation = "appendix_body"
            continue
        if paragraph.type_id == "acknowledgments":
            propagation = "acknowledgments_body"
            continue
        if paragraph.type_id == "afterword":
            propagation = "afterword_body"
            continue
        if paragraph.type_id == "references_category":
            # A category heading is still inside the bibliography module; the
            # entries that follow it must keep the references-entry style.
            propagation = "references_entry"
            continue
        if paragraph.type_id == "appendix_subheading":
            # Appendix subheadings do not end the appendix body context.
            propagation = "appendix_body"
            continue
        if propagation == "references_entry" and paragraph.type_id in _REFERENCE_ENTRY_TYPES and paragraph.text.strip():
            paragraph.type_id = "references_entry"
            continue
        if paragraph.type_id in {"heading1", "heading2", "heading3", "heading4", "chinese_abstract", "english_abstract", "toc"}:
            propagation = None
            continue
        if propagation and paragraph.type_id == "body" and paragraph.text.strip():
            paragraph.type_id = propagation


__all__ = ["infer_type", "refine_context_types"]

infer_type = _infer_type
refine_context_types = _refine_context_types

# Final legacy-authoritative context classification (Paper semantic owner).
REFERENCE_STOP_TYPES = {"acknowledgments", "afterword", "appendix", "heading1", "conclusion"}
REFERENCE_ENTRY_TYPES = {"body", "heading4", "references_entry"}
FRONT_START_TYPES = {"chinese_abstract", "english_abstract", "toc"}
COVER_CONTENT_TYPES = {"cover", "title"}
POST_COVER_FRONT_TYPES = {
    "originality_statement",
    "originality_statement_body",
    "authorization",
    "authorization_body",
}
COVER_BOUNDARY_TYPES = FRONT_START_TYPES | POST_COVER_FRONT_TYPES
FRONT_START_RE = re.compile(r"^(摘\s*要|Abstract|目\s*录|目录)$", re.IGNORECASE)


def _neighbor_preview(doc: DocumentData, index: int) -> dict[str, str]:
    context: dict[str, str] = {}
    if index > 0:
        context["prev"] = preview_text(doc.paragraphs[index - 1].text)
    if index + 1 < len(doc.paragraphs):
        context["next"] = preview_text(doc.paragraphs[index + 1].text)
    return context


def _propagate_references_safely(doc: DocumentData) -> None:
    refs_active = False
    for index, paragraph in enumerate(doc.paragraphs):
        if paragraph.type_id == "references":
            refs_active = True
            log_event(
                "classify.references.start",
                paragraph_id=paragraph.id,
                text_preview=paragraph.text,
                paragraph_type=paragraph.type_id,
                rule_id="CLASSIFY_REFERENCE_SECTION_001",
                reason="references heading enables reference-entry propagation",
                result="OK",
                context=_neighbor_preview(doc, index),
            )
            continue
        if refs_active and paragraph.type_id in REFERENCE_STOP_TYPES:
            refs_active = False
            log_event(
                "classify.references.stop",
                paragraph_id=paragraph.id,
                text_preview=paragraph.text,
                paragraph_type=paragraph.type_id,
                rule_id="CLASSIFY_REFERENCE_SECTION_STOP_001",
                reason=f"stop propagation because paragraph type is {paragraph.type_id}",
                result="OK",
                context=_neighbor_preview(doc, index),
            )
            continue
        if refs_active and paragraph.type_id in REFERENCE_ENTRY_TYPES:
            previous_type = paragraph.type_id
            paragraph.type_id = "references_entry"
            log_event(
                "classify.references.entry",
                paragraph_id=paragraph.id,
                text_preview=paragraph.text,
                paragraph_type=paragraph.type_id,
                rule_id="CLASSIFY_REFERENCE_ENTRY_001",
                reason="paragraph inside active references block becomes references_entry",
                before={"type": previous_type},
                after={"type": paragraph.type_id},
                result="OK",
                context=_neighbor_preview(doc, index),
            )


def _is_cover_boundary(paragraph) -> bool:
    text = paragraph.text.strip()
    raw_text = str(paragraph.meta.get("raw_text") or "").strip()
    return (
        paragraph.type_id in COVER_BOUNDARY_TYPES
        or bool(FRONT_START_RE.match(text))
        or bool(raw_text and FRONT_START_RE.match(raw_text))
    )


def _mark_cover_content_passthrough(doc: DocumentData) -> None:
    boundary_index = next(
        (index for index, paragraph in enumerate(doc.paragraphs) if _is_cover_boundary(paragraph)),
        None,
    )
    if boundary_index is None or boundary_index == 0:
        return

    cover_content = doc.paragraphs[:boundary_index]
    if not all(paragraph.type_id in COVER_CONTENT_TYPES for paragraph in cover_content):
        return

    for index, paragraph in enumerate(cover_content):
        log_event(
            "classify.passthrough",
            paragraph_id=paragraph.id,
            text_preview=paragraph.text,
            paragraph_type=paragraph.type_id,
            rule_id="CLASSIFY_PREFRONT_PASSTHROUGH_001",
            reason="pre-front content keeps its semantic type while rendering reuses original Word XML",
            before={
                "type": paragraph.type_id,
                "renderPassthrough": bool(paragraph.meta.get("render_passthrough")),
            },
            after={"type": paragraph.type_id, "renderPassthrough": True},
            result="OK",
            context=_neighbor_preview(doc, index),
        )
        paragraph.meta["render_passthrough"] = True


def classify_document(doc: DocumentData, config: FormatConfig) -> DocumentData:
    with bind_log_context(stage="classify", engine="ClassifyEngine", module="ParagraphClassifier"):
        log_event("classify_document.start", paragraph_count=len(doc.paragraphs), result="OK")
        _mark_cover_content_passthrough(doc)
        _propagate_references_safely(doc)
        log_event("classify_document.done", paragraph_count=len(doc.paragraphs), result="OK")
        return doc


def recognize_imported_document(
    document: DocumentData, config: FormatConfig | None = None
) -> DocumentData:
    """Sole owner of Paper's pre-classification types and contextual refinement.

    Physical readers record only text, structure, style and OOXML; all semantic
    inference is performed here. This preserves the old read_docx() contract.
    """
    for paragraph in document.paragraphs:
        meta = paragraph.meta
        if meta.get("block_type") == "table":
            continue
        if meta.get("container_kind") == "toc":
            if _section_title_key(paragraph.text) in _REAL_TOC_TITLES:
                kind = "toc"
            else:
                kind = _infer_type(
                    paragraph.text, str(meta.get("style_name", "")), config
                )
                if not kind.startswith("toc"):
                    kind = "toc1"
        else:
            kind = _infer_type(
                paragraph.text, str(meta.get("style_name", "")), config
            )
        instructions = str(meta.get("field_instructions", ""))
        if re.search(r"\bTOC\b", instructions, re.IGNORECASE):
            kind = "toc_field"
            meta["toc_field"] = True
        paragraph.type_id = kind
    _refine_context_types(document.paragraphs, config)
    return document


def recognize_authoritative_document(
    physical: DocumentData, config: FormatConfig
) -> DocumentData:
    """The complete production Paper authority: one entry, two legacy stages."""
    recognize_imported_document(physical, config)
    return classify_document(physical, config)