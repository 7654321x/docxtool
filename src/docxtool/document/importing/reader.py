"""DOCX 物理读取与 body 块提取。

本模块只读取 python-docx 与 OOXML 的物理事实：打开经关系修复的文件、
保留 body XML 顺序、收集表格/图片/分节以及保护紧邻对象的题注。它不参与
逻辑拆段、候选生成、状态机、规范化或最终段落类型裁决。
"""

from __future__ import annotations

import copy
from typing import Callable, List

from docxtool.document.importing.physical_document import iter_physical_blocks
from docxtool.document.importing.images import (
    is_object_caption,
    is_standalone_image_paragraph,
)
from docxtool.document.importing.inline_tokens import extract_inline_tokens
from docxtool.document.importing.sections import (
    collect_section_header_footer_parts,
    extract_paragraph_sectPr,
)
from docxtool.document.models import DocumentData, ParagraphFeatures


def open_docx_document(
    filepath: str,
    *,
    document_factory: Callable[[str], object],
    repair_broken_rels_func: Callable[[str], str],
    import_error_type: type,
    cleanup_warning: Callable[[str], None],
):
    """打开一次 DOCX，并在打开后清理本次关系修复副本。

    传入原始文件路径、DOCX 构造器、关系修复函数、旧异常类型和告警回调。
    返回已打开的 python-docx 文档对象。修复副本的创建、异常形状和清理时机
    与旧 ``DocxImporter.load()`` 保持一致，调用方仍持有可 monkeypatch 的
    ``repair_broken_rels_func`` 边界。
    """
    from .preflight import prepare_docx

    try:
        with prepare_docx(
            filepath, repair_broken_rels_func=repair_broken_rels_func
        ) as prepared:
            doc = document_factory(str(prepared.path))
            # Provenance belongs to this document object, not to a temporary
            # path which may disappear after physical import.
            setattr(doc, "_docxtool_preflight_actions", prepared.actions)
            return doc
    except Exception as exc:
        error_code = getattr(exc, "code", type(exc).__name__)
        raise import_error_type(f"无法打开文件: {error_code}") from exc


def read_body_blocks(
    document,
    data: DocumentData,
    *,
    strict_preservation: bool,
    protected_letterhead_indexes: set[int],
    extract_features_func: Callable[[object, int], ParagraphFeatures],
) -> List[tuple]:
    """按 source body XML 顺序读取可供后续拆段的物理块。

    传入已打开的 DOCX、承载物理分节/表格事实的 ``DocumentData``、处理模式、
    版头保护索引和既有特征提取回调。返回值沿用旧 importer 的 tuple 布局，
    所以调用方后续的逻辑拆段和识别循环不需要改变任何判断或顺序。
    """
    from docx.oxml.ns import qn
    from docx.table import Table as DocxTable
    from docx.text.paragraph import Paragraph as DocxParagraph

    data.even_and_odd_headers = copy.deepcopy(
        document.settings._element.find(qn("w:evenAndOddHeaders"))
    )

    raw_blocks: List[tuple] = []
    paragraph_index = 0
    numbering_ordinals: dict[tuple[int, int], int] = {}
    body_index = 0
    # Plain text tokens cannot represent relationships, fields or math.
    # A complex field can span several physical paragraphs.
    semantic_tags = {qn(name) for name in (
        "w:fldChar", "w:instrText", "w:fldSimple", "w:hyperlink", "w:sym",
        "w:footnoteReference", "w:endnoteReference", "w:noBreakHyphen",
        "w:softHyphen", "w:ptab", "w:sdt", "m:oMath", "m:oMathPara",
    )}
    field_depth = 0
    for physical in iter_physical_blocks(document):
        child = physical.element
        if child.tag == qn("w:p"):
            paragraph = DocxParagraph(child, document._body)
            paragraph_features = extract_features_func(paragraph, paragraph_index)
            data.source_body_blocks.append(
                ("paragraph", paragraph_index, paragraph, paragraph_features)
            )
            native_numbering = paragraph_features.native_numbering
            if native_numbering is not None:
                key = (native_numbering.num_id, native_numbering.ilvl)
                current = numbering_ordinals.get(
                    key,
                    native_numbering.effective_start,
                )
                paragraph_features.native_numbering = type(native_numbering)(
                    **{**native_numbering.__dict__, "ordinal": current}
                )
                numbering_ordinals[key] = current + 1
                for counter_key in tuple(numbering_ordinals):
                    counter_num_id, counter_level = counter_key
                    if (
                        counter_num_id == native_numbering.num_id
                        and counter_level > native_numbering.ilvl
                    ):
                        numbering_ordinals.pop(counter_key)
                data.native_numbering_definitions.setdefault(
                    native_numbering.num_id,
                    (native_numbering.num_xml, native_numbering.abstract_num_xml),
                )
            inline_tokens = extract_inline_tokens(paragraph)
            sect_pr = extract_paragraph_sectPr(paragraph)
            collect_section_header_footer_parts(document, sect_pr, data)
            paragraph_index += 1
            preserve_inline = field_depth > 0
            for node in child.iter():
                if node.tag in semantic_tags:
                    preserve_inline = True
                    if node.tag == qn("w:fldChar"):
                        kind = node.get(qn("w:fldCharType"))
                        if kind == "begin":
                            field_depth += 1
                        elif kind == "end":
                            field_depth = max(0, field_depth - 1)
            if body_index in protected_letterhead_indexes:
                raw_blocks.append(("letterhead_paragraph_xml", paragraph))
            elif paragraph_features.contains_image:
                raw_blocks.append(("paragraph_xml", paragraph))
            elif preserve_inline:
                raw_blocks.append(("semantic_paragraph_xml", paragraph, paragraph_features))
            elif (
                strict_preservation
                or paragraph.text.strip()
                or sect_pr is not None
                or any(token.kind == "page_break" for token in inline_tokens)
            ):
                raw_blocks.append(
                    ("paragraph", paragraph, paragraph_features, inline_tokens, sect_pr)
                )
        elif child.tag in {qn("w:sdt"), qn("m:oMathPara"), qn("m:oMath")}:
            raw_blocks.append(("semantic_body_xml", child, document.part))
        elif child.tag == qn("w:tbl"):
            table = DocxTable(child, document._body)
            data.source_body_blocks.append(("table", None, table))
            raw_blocks.append(("table", table))
            data.tables.append(table)
        elif child.tag == qn("w:sectPr"):
            data.body_sectPr = copy.deepcopy(child)
            collect_section_header_footer_parts(document, child, data)
            continue
        body_index += 1

    # 题注保护只覆盖紧邻表格或纯图片的第一行，不能让题注继续充当下一行锚点。
    for block_index in range(1, len(raw_blocks)):
        block = raw_blocks[block_index]
        previous = raw_blocks[block_index - 1]
        previous_is_caption_anchor = (
            previous[0] == "table"
            or (
                previous[0] == "paragraph_xml"
                and is_standalone_image_paragraph(previous[1])
            )
        )
        if (
            block[0] == "paragraph"
            and previous_is_caption_anchor
            and is_object_caption(block[1])
        ):
            raw_blocks[block_index] = (
                "protected_paragraph_xml",
                block[1],
                block[2],
            )

    format_scope = data.format_scope
    if format_scope is not None:
        if any(block[0] == "semantic_body_xml" for block in raw_blocks):
            from docxtool.document.errors import ExportError
            raise ExportError("所选页包含无法按段定位的正文控件或公式，请改用全文排版")
        selected = format_scope.source_physical_paragraph_indexes
        source_index_by_element = {
            id(source_block[2]._element): source_block[1]
            for source_block in data.source_body_blocks
            if source_block[0] == "paragraph"
        }
        raw_blocks = [
            block
            for block in raw_blocks
            if block[0] != "table"
            and (
                (
                    block[2].source_physical_paragraph_index
                    if block[0] in {"paragraph", "protected_paragraph_xml", "semantic_paragraph_xml"}
                    else source_index_by_element[id(block[1]._element)]
                )
                in selected
            )
        ]

    return raw_blocks
