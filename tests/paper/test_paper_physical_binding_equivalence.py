"""Golden equivalence: source binding must match the legacy Paper importer."""

from __future__ import annotations

from docx import Document

from apps.paper.service import PaperService
from apps.paper.engine.docx_reader import read_docx


def _legacy_anchors(path):
    document = read_docx(path)
    return tuple(
        (paragraph.meta["source_paragraph_index"], paragraph.meta["binding_raw_text"])
        for paragraph in document.paragraphs
        if paragraph.meta.get("block_type") != "table"
        and isinstance(paragraph.meta.get("source_paragraph_index"), int)
    )


def test_bind_matches_legacy_with_blank_paragraphs_tables_and_headers(tmp_path):
    path = tmp_path / "paper.docx"
    document = Document()
    document.add_paragraph("论文题目")
    document.add_paragraph("")
    document.add_paragraph("摘 要")
    document.add_paragraph("摘要内容")
    document.add_paragraph("")
    document.add_table(rows=1, cols=1)
    document.add_paragraph("第一章 绪论")
    document.add_paragraph("")
    document.save(path)
    assert PaperService().source_physical_paragraphs(path) == _legacy_anchors(path)


def test_bind_matches_legacy_with_unicode_and_tabs(tmp_path):
    path = tmp_path / "paper.docx"
    document = Document()
    document.add_paragraph("  前导空格")
    document.add_paragraph("段落\t标签  ")
    document.add_paragraph("研究内容🙂")
    document.save(path)
    assert PaperService().source_physical_paragraphs(path) == _legacy_anchors(path)
