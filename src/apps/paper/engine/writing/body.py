"""Paper DOCX writing: body (canonical owner)."""

from __future__ import annotations

from ...core.models import FormatConfig
from ...infra.logging_utils import log_event
from ..docx_assets import copy_element_with_relationships
from ..docx_assets import strip_comment_markers
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph as DocxParagraph
from docxtool.ooxml import local_name as _local_name
from .paragraphs import apply_paragraph_format, apply_run_fonts

def _append_body_element(docx, element) -> None:
    """Insert *element* before sectPr — the OOXML requirement that sectPr
    must be the last child of <w:body>."""
    body = docx.element.body
    sect_pr = body.sectPr
    if sect_pr is not None:
        sect_pr.addprevious(element)
    else:
        body.append(element)


def _last_body_content_element(docx):
    for element in reversed(list(docx.element.body)):
        if _local_name(element) != "sectPr":
            return element
    return None


def _element_has_page_break(element) -> bool:
    if element is None:
        return False
    return any(br.get(qn("w:type")) == "page" for br in element.iter(qn("w:br")))


def _element_has_section_break(element) -> bool:
    if element is None:
        return False
    return any(True for _ in element.iter(qn("w:sectPr")))


def _is_blank_page_break_paragraph(element) -> bool:
    if element is None or _local_name(element) != "p":
        return False
    if not _element_has_page_break(element) or _element_has_section_break(element):
        return False
    for node in element.iter():
        name = _local_name(node)
        if name in {"drawing", "pict", "object", "fldChar", "instrText", "oMath"}:
            return False
        if name in {"t", "delText"} and (node.text or "").strip():
            return False
        if name == "br" and node.get(qn("w:type")) != "page":
            return False
    return True


def _append_original_paragraph_xml(docx, paragraph, config: FormatConfig) -> bool:
    original_xml = paragraph.meta.get("cover_original_xml")
    preserve_structure = paragraph.meta.get("render_passthrough") or paragraph.meta.get("has_math")
    if paragraph.meta.get("asset_passthrough"):
        original_xml = paragraph.meta.get("original_xml")
    elif not preserve_structure and paragraph.type_id != "passthrough":
        return False
    if original_xml is None:
        return False
    copied_xml = copy_element_with_relationships(
        original_xml,
        source_part=paragraph.meta.get("asset_source_part"),
        target_part=docx.part,
        strip_section_breaks=True,
    )
    if preserve_structure and not paragraph.meta.get("asset_passthrough"):
        styled = DocxParagraph(copied_xml, docx)
        apply_paragraph_format(styled, paragraph)
        for run in styled.runs:
            apply_run_fonts(run, paragraph, config)
    comment_marker_count = strip_comment_markers(copied_xml)
    if (
        _is_blank_page_break_paragraph(copied_xml)
        and _is_blank_page_break_paragraph(_last_body_content_element(docx))
    ):
        log_event(
            "write_docx.passthrough",
            paragraph_id=paragraph.id,
            paragraph_type=paragraph.type_id,
            text_preview=paragraph.text,
            rule_id="WRITE_PASSTHROUGH_PARAGRAPH",
            reason="skip redundant consecutive blank page-break paragraph from source front matter",
            before={"hasOriginalXml": True},
            after={"xmlCopied": False},
            result="SKIP",
        )
        return True
    _append_body_element(docx, copied_xml)
    log_event(
        "write_docx.passthrough",
        paragraph_id=paragraph.id,
        paragraph_type=paragraph.type_id,
        text_preview=paragraph.text,
        rule_id="WRITE_PASSTHROUGH_PARAGRAPH",
        reason="preserve original paragraph structure and embedded objects",
        has_math=bool(paragraph.meta.get("has_math")),
        before={"hasOriginalXml": True},
        after={"xmlCopied": True, "commentMarkersStripped": comment_marker_count},
        result="OK",
    )
    return True


def _handle_table_passthrough(docx, paragraph) -> bool:
    """If *paragraph* represents a table block, deepcopy its XML into the
    target document.  Preserves merged cells, borders, row heights,
    column widths — everything in the original <w:tbl> tree.

    Returns True if a table was handled, False otherwise.
    """
    table_xml = paragraph.meta.get("original_xml")
    if table_xml is None:
        return False

    # Detect whether the stored XML is a <w:tbl> element
    tag = getattr(table_xml, "tag", "")
    if not tag.endswith("}tbl"):
        return False

    copied_xml = copy_element_with_relationships(
        table_xml,
        source_part=paragraph.meta.get("asset_source_part"),
        target_part=docx.part,
    )
    comment_marker_count = strip_comment_markers(copied_xml)
    _append_body_element(docx, copied_xml)
    log_event(
        "table.passthrough",
        paragraph_id=paragraph.id,
        paragraph_type=paragraph.type_id,
        text_preview=paragraph.text,
        rule_id="WRITE_TABLE_PASSTHROUGH",
        reason="reuse original table XML to preserve merged cells and layout",
        before={"tag": tag},
        after={"xmlCopied": True, "commentMarkersStripped": comment_marker_count},
        result="OK",
    )
    return True
