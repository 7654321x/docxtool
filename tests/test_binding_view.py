"""BindingView equivalence and single-physical-view WPS paper binding tests."""

from __future__ import annotations

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from apps.paper.engine.docx_reader import read_docx
from apps.paper.service import PaperService
from docxtool.document.importing.binding_view import (
    build_binding_view, is_blank_binding_text, raw_binding_text,
)
from docxtool.document.importing.physical_document import load_physical_document


def test_visible_text_keeps_unicode_whitespace_and_page_breaks():
    doc = Document()
    paragraph = doc.add_paragraph()
    paragraph.add_run(" 甲🙂")
    paragraph.add_run("\t乙  ")
    run = paragraph.add_run()
    br = OxmlElement("w:br")
    br.set(qn("w:type"), "page")
    run._r.append(br)
    run2 = paragraph.add_run("结束")
    footnote_ref = OxmlElement("w:footnoteReference")
    footnote_ref.set(qn("w:id"), "1")
    run2._r.append(footnote_ref)
    view = build_binding_view(load_physical_document(doc, expand_sdt=True))
    assert view.legacy_source_paragraphs() == ((0, " 甲🙂\t乙  \f结束"),)
    assert raw_binding_text(paragraph._p) == view.entries[0].raw_text
    assert not view.has_blank_candidates


def test_binding_reserves_table_index_and_section_does_not_shift_index():
    doc = Document()
    doc.add_paragraph("甲")
    doc.add_table(rows=1, cols=1)
    doc.add_paragraph("乙")
    view = build_binding_view(load_physical_document(doc, expand_sdt=True))
    assert view.legacy_source_paragraphs() == ((0, "甲"), (2, "乙"))
    assert all(entry.source_id for entry in view.entries)
    assert view.source_map.anchor(view.entries[1].source_id).source_block_index == 2
    assert view.source_map.anchor(view.entries[1].source_id).physical_paragraph_index == 1


def test_blank_candidate_uses_legacy_unicode_blank_definition():
    for value in ("", " \t\n", "\u3000", "\u200b", "\ufeff"):
        assert is_blank_binding_text(value)
    assert not is_blank_binding_text("🙂")


def test_legacy_blank_filter_reuses_opened_document_and_same_physical_view(tmp_path, monkeypatch):
    path = tmp_path / "paper.docx"
    doc = Document()
    doc.add_paragraph("论文题目")
    doc.add_paragraph("")
    doc.add_paragraph("摘要")
    doc.add_paragraph("摘要内容")
    doc.add_table(rows=1, cols=1)
    doc.add_paragraph("")
    doc.save(path)

    expected = read_docx(path)
    baseline = tuple(
        (p.meta["source_paragraph_index"], p.meta["binding_raw_text"])
        for p in expected.paragraphs
        if p.meta.get("block_type") != "table"
        and isinstance(p.meta.get("source_paragraph_index"), int)
    )
    import apps.paper.service as paper_service
    import apps.paper.engine.docx_reader as reader

    opened = []
    real_open = paper_service.DocxDocument
    def counted_open(*args, **kwargs):
        opened.append(args[0])
        return real_open(*args, **kwargs)

    monkeypatch.setattr(paper_service, "DocxDocument", counted_open)
    monkeypatch.setattr(reader, "DocxDocument", lambda *_args, **_kwargs: (
        (_ for _ in ()).throw(AssertionError("Reader reopened DOCX"))
    ))
    result = PaperService().source_physical_paragraphs(path)
    assert result == baseline
    assert len(opened) == 1


def test_paper_reader_uses_same_physical_document_when_supplied(tmp_path, monkeypatch):
    path = tmp_path / "paper.docx"
    doc = Document()
    doc.add_paragraph("第一章 绪论")
    doc.add_paragraph("普通正文")
    doc.save(path)
    loaded = Document(path)
    physical = load_physical_document(loaded, expand_sdt=True)
    import apps.paper.engine.docx_reader as reader
    monkeypatch.setattr(reader, "DocxDocument", lambda *_args, **_kwargs: (
        (_ for _ in ()).throw(AssertionError("Reader reopened DOCX"))
    ))
    result = read_docx(path, _physical_document=physical)
    assert len(result.paragraphs) == 2
    assert result.paragraphs[0].meta["source_paragraph_index"] == 0
