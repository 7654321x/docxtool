from __future__ import annotations

import re
import zipfile
from copy import deepcopy
from pathlib import Path

from docx import Document as DocxDocument
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import etree

from ..core.models import DocumentData, FormatConfig, HeadingRule, ParagraphData
from ..infra.logging_utils import log_event
from .docx_assets import has_relationship_references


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
_NESTED_FOOTNOTE_MARKER_RE = re.compile(r"[\[［【]\s*\[(\d+)]\s*[\]］】]")
_EMPTY_FOOTNOTE_MARKER_RE = re.compile(r"[\[［【]\s*[\]］】]")
_SPACE_BEFORE_FOOTNOTE_MARKER_RE = re.compile(r"\s+(\[\d+])")
_LEADING_EMPTY_FOOTNOTE_LABEL_RE = re.compile(r"^(?:\s*[\[［【]\s*[\]］】]\s*)+")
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


def _normalize_footnote_markers(text: str) -> str:
    text = text.replace("\u200b", "")
    previous = None
    while previous != text:
        previous = text
        text = _NESTED_FOOTNOTE_MARKER_RE.sub(r"[\1]", text)
    text = _EMPTY_FOOTNOTE_MARKER_RE.sub("", text)
    text = _SPACE_BEFORE_FOOTNOTE_MARKER_RE.sub(r"\1", text)
    return text


def _clean_footnote_text(text: str) -> str:
    return _LEADING_EMPTY_FOOTNOTE_LABEL_RE.sub("", text).strip()


def _iter_body_blocks(docx):
    body = docx.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, docx), {}
        elif child.tag == qn("w:tbl"):
            yield Table(child, docx), {}
        elif child.tag == qn("w:sdt"):
            content = child.find(qn("w:sdtContent"))
            if content is None:
                continue
            sdt_pr = child.find(qn("w:sdtPr"))
            gallery_value = None
            if sdt_pr is not None:
                gallery_node = sdt_pr.find(f"./{qn('w:docPartObj')}/{qn('w:docPartGallery')}")
                if gallery_node is not None:
                    gallery_value = gallery_node.get(qn("w:val"))
            container_kind = "toc" if str(gallery_value or "").casefold() == "table of contents" else "sdt"
            for container_index, nested in enumerate(content.iterchildren()):
                metadata = {
                    "container_type": "sdt",
                    "container_kind": container_kind,
                    "container_block_index": container_index,
                }
                if nested.tag == qn("w:p"):
                    yield Paragraph(nested, docx), metadata
                elif nested.tag == qn("w:tbl"):
                    yield Table(nested, docx), metadata


def _footnote_texts(path: Path) -> dict[int, str]:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/footnotes.xml")
    except (KeyError, FileNotFoundError, zipfile.BadZipFile):
        return {}

    root = etree.fromstring(xml)
    notes: dict[int, str] = {}
    for footnote in root.findall(qn("w:footnote")):
        raw_id = footnote.get(qn("w:id"))
        if raw_id is None:
            continue
        fn_id = int(raw_id)
        if fn_id < 0:
            continue
        footnote_type = footnote.get(qn("w:type"))
        text = _clean_footnote_text(
            "".join(
                footnote.xpath(
                    ".//w:t/text()",
                    namespaces={"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"},
                )
            ).strip()
        )
        if fn_id == 0 and (footnote_type == "continuationSeparator" or not text):
            continue
        if not text:
            continue
        notes[fn_id] = text
    return notes


def _paragraph_text(paragraph: Paragraph, footnotes: dict[int, str] | None = None) -> tuple[str, list[int]]:
    footnotes = footnotes or {}
    parts: list[str] = []
    footnote_ids: list[int] = []
    for elem in paragraph._p.iter():
        if elem.tag == qn("w:t"):
            parts.append(elem.text or "")
        elif elem.tag == qn("w:tab"):
            parts.append("\t")
        elif elem.tag == qn("w:br"):
            parts.append("\n")
        elif elem.tag == qn("w:footnoteReference"):
            raw_id = elem.get(qn("w:id"))
            if raw_id and raw_id.lstrip("-").isdigit():
                fn_id = int(raw_id)
                if fn_id > 0 or fn_id in footnotes:
                    footnote_ids.append(fn_id)
                    parts.append(f"[{fn_id}]")
    return _normalize_footnote_markers("".join(parts).strip()), footnote_ids


def _field_instructions(paragraph: Paragraph) -> str:
    return " ".join(
        str(value).strip()
        for value in paragraph._p.xpath(".//w:instrText/text()")
        if str(value).strip()
    )


def _is_blank_text(text: str) -> bool:
    return not text or not text.strip(" \t\n\r\x0b\x0c\xa0\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\u3000\ufeff")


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


def _table_text(table: Table) -> str:
    rows: list[str] = []
    for row in table.rows:
        cells = [" ".join(paragraph.text.strip() for paragraph in cell.paragraphs if paragraph.text.strip()) for cell in row.cells]
        rows.append(" | ".join(cell for cell in cells if cell))
    return "\n".join(row for row in rows if row).strip()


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
            if paragraph.type_id.startswith("heading") or paragraph.type_id in {"conclusion", "references", "acknowledgments"}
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
            if paragraph.type_id in {"chinese_abstract", "english_abstract", "toc"} or _FRONT_START_RE.match(paragraph.text.strip())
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
        if paragraph.type_id in {"toc", "heading1", "references", "conclusion", "acknowledgments", "afterword"}:
            section = None
            continue
        if section == "chinese_abstract" and paragraph.type_id in {"body", "cover"} and text:
            paragraph.type_id = "chinese_abstract_body"
        elif section == "english_abstract" and paragraph.type_id in {"body", "cover"} and text:
            paragraph.type_id = "english_abstract_body"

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
        if propagation == "references_entry" and paragraph.type_id in _REFERENCE_ENTRY_TYPES and paragraph.text.strip():
            paragraph.type_id = "references_entry"
            continue
        if paragraph.type_id in {"heading1", "heading2", "heading3", "heading4", "chinese_abstract", "english_abstract", "toc"}:
            propagation = None
            continue
        if propagation and paragraph.type_id == "body" and paragraph.text.strip():
            paragraph.type_id = propagation


def read_docx(path: str | Path, config: FormatConfig | None = None) -> DocumentData:
    source_path = Path(path)
    log_event("read_docx.start", path=source_path)
    docx = DocxDocument(str(source_path))
    footnotes = _footnote_texts(source_path)
    paragraphs: list[ParagraphData] = []

    for index, (block, container_meta) in enumerate(_iter_body_blocks(docx), start=1):
        if isinstance(block, Paragraph):
            text, footnote_ids = _paragraph_text(block, footnotes)
            has_assets = has_relationship_references(block._p)
            style_name = block.style.name if block.style is not None else ""
            field_instructions = _field_instructions(block)
            if container_meta.get("container_kind") == "toc":
                normalized_text = _section_title_key(text)
                if normalized_text in _REAL_TOC_TITLES:
                    type_id = "toc"
                else:
                    type_id = _infer_type(text, style_name, config)
                    if not type_id.startswith("toc"):
                        type_id = "toc1"
            else:
                type_id = _infer_type(text, style_name, config)
            if re.search(r"\bTOC\b", field_instructions, re.IGNORECASE):
                type_id = "toc_field"
            meta = {
                "raw_text": text,
                "style_name": style_name,
                "source_paragraph_index": index - 1,
                "cover_original_xml": deepcopy(block._p),
                "is_blank": _is_blank_text(text),
                **container_meta,
            }
            if field_instructions:
                meta["field_instructions"] = field_instructions
            if type_id == "toc_field":
                meta["toc_field"] = True
            if has_assets:
                meta["original_xml"] = deepcopy(block._p)
                meta["block_type"] = "paragraph"
                meta["asset_source_part"] = docx.part
                meta["asset_passthrough"] = True
            if footnote_ids:
                meta["footnotes"] = {fn_id: footnotes.get(fn_id, "") for fn_id in footnote_ids}
            paragraphs.append(
                ParagraphData(
                    id=f"p{index}",
                    text=text,
                    type_id=type_id,
                    meta=meta,
                )
            )
        else:
            text = _table_text(block)
            table_xml = deepcopy(block._tbl)
            has_assets = has_relationship_references(table_xml)
            meta = {
                "raw_text": text,
                "original_xml": table_xml,
                "block_type": "table",
                "source_paragraph_index": None,
            }
            if has_assets:
                meta["asset_source_part"] = docx.part
            paragraphs.append(
                ParagraphData(
                    id=f"tbl{index}",
                    text=text,
                    type_id="body",
                    meta={**meta, **container_meta},
                )
            )

    _refine_context_types(paragraphs, config)
    document = DocumentData(
        paragraphs=paragraphs,
        footnotes=footnotes,
        meta={"source_path": str(source_path)},
    )
    type_counts = {
        type_id: sum(1 for paragraph in document.paragraphs if paragraph.type_id == type_id)
        for type_id in sorted({paragraph.type_id for paragraph in document.paragraphs})
    }
    log_event(
        "read_docx.done",
        path=source_path,
        paragraph_count=len(document.paragraphs),
        footnote_count=len(document.footnotes),
        type_counts=type_counts,
    )
    return document
