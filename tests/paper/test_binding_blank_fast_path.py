"""Equivalent post-front Paper binding and fallbacks around ambiguous blanks."""
from __future__ import annotations

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from apps.paper.service import PaperService
from apps.paper.engine.docx_reader import read_docx
from apps.paper.recognition.binding_policy import post_front_blank_binding
from docxtool.document.importing.physical_document import load_physical_document
from docxtool.document.importing.binding_view import build_binding_view


def legacy(path):
    doc = read_docx(path)
    return tuple(
        (p.meta["source_paragraph_index"], p.meta["binding_raw_text"])
        for p in doc.paragraphs
        if p.meta.get("block_type") != "table"
        and isinstance(p.meta.get("source_paragraph_index"), int)
    )


def build(tmp_path, *, cover_blank=False, asset_blank=False):
    path = tmp_path / "paper.docx"
    doc = Document()
    doc.add_paragraph("研究论文")
    if cover_blank:
        doc.add_paragraph("")
    doc.add_paragraph("摘 要")
    doc.add_paragraph("论文研究内容。")
    paragraph = doc.add_paragraph("")
    if asset_blank:
        run = paragraph.add_run()
        ref = OxmlElement("w:footnoteReference")
        ref.set(qn("w:id"), "1")
        run._r.append(ref)
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "表格"
    doc.add_paragraph("第一章 绪论")
    doc.save(path)
    return path


def test_post_front_plain_blank_fast_path_matches_legacy(tmp_path, monkeypatch):
    path = build(tmp_path)
    assert PaperService().source_physical_paragraphs(path) == legacy(path)
    from apps.paper import service
    def fail(*args, **kwargs):
        raise AssertionError("unneeded Legacy parsing")
    monkeypatch.setattr(service, "read_docx", fail)
    assert PaperService().source_physical_paragraphs(path) == legacy_from_known(path)


def legacy_from_known(path):
    # Known exact anchors for this fixture, including the source table slot.
    from docx import Document
    doc = Document(path)
    return ((0, doc.paragraphs[0].text), (1, doc.paragraphs[1].text),
            (2, doc.paragraphs[2].text), (5, doc.paragraphs[4].text))


def test_pre_front_cover_blank_falls_back(tmp_path, monkeypatch):
    path = build(tmp_path, cover_blank=True)
    assert PaperService().source_physical_paragraphs(path) == legacy(path)
    from apps.paper import service
    original = service.read_docx
    hits = []
    def spy(*args, **kwargs):
        hits.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(service, "read_docx", spy)
    PaperService().source_physical_paragraphs(path)
    assert hits


def test_special_blank_footnote_falls_back(tmp_path, monkeypatch):
    path = build(tmp_path, asset_blank=True)
    from apps.paper import service
    original = service.read_docx
    hits = []
    def spy(*args, **kwargs):
        hits.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(service, "read_docx", spy)
    assert PaperService().source_physical_paragraphs(path) == legacy(path)
    assert hits


@pytest.mark.parametrize("marker", (
    "fldSimple", "commentReference", "bookmarkStart", "lastRenderedPageBreak", "pageBreak",
))
def test_structural_blank_stays_on_legacy_authority(tmp_path, monkeypatch, marker):
    path = build(tmp_path)
    document = Document(path)
    paragraph = document.paragraphs[3]
    if marker == "pageBreak":
        element = OxmlElement("w:br")
        element.set(qn("w:type"), "page")
        paragraph.add_run()._r.append(element)
    elif marker == "fldSimple":
        element = OxmlElement("w:fldSimple")
        element.set(qn("w:instr"), "PAGE")
        paragraph._p.append(element)
    elif marker == "bookmarkStart":
        element = OxmlElement("w:bookmarkStart")
        element.set(qn("w:id"), "1")
        element.set(qn("w:name"), "blank_anchor")
        paragraph._p.append(element)
    else:
        element = OxmlElement("w:" + marker)
        if marker == "commentReference":
            element.set(qn("w:id"), "1")
        paragraph.add_run()._r.append(element)
    document.save(path)
    expected = legacy(path)
    from apps.paper import service
    original = service.read_docx
    calls = []

    def spy(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "read_docx", spy)
    assert PaperService().source_physical_paragraphs(path) == expected
    assert calls, f"{marker} must use the existing authority"


def test_binding_shortcut_leaves_uncertain_no_marker_untouched(tmp_path):
    path = tmp_path / "untitled.docx"
    doc = Document()
    doc.add_paragraph("第一页")
    doc.add_paragraph("")
    doc.save(path)
    assert PaperService().source_physical_paragraphs(path) == legacy(path)
    physical = load_physical_document(Document(path), expand_sdt=True)
    binding = build_binding_view(physical)
    assert post_front_blank_binding(physical, binding) is None
