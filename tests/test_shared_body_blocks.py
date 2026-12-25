"""Equivalence tests for the shared OOXML body iterator used by both domains."""

from __future__ import annotations

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from apps.paper.engine.docx_reader import _iter_body_blocks
from docxtool.document.importing.body_blocks import iter_document_body_elements


def _append_content_control(document: Document, *, gallery: str | None):
    sdt = OxmlElement("w:sdt")
    properties = OxmlElement("w:sdtPr")
    if gallery is not None:
        doc_part = OxmlElement("w:docPartObj")
        doc_gallery = OxmlElement("w:docPartGallery")
        doc_gallery.set(qn("w:val"), gallery)
        doc_part.append(doc_gallery)
        properties.append(doc_part)
    sdt.append(properties)
    content = OxmlElement("w:sdtContent")
    para = OxmlElement("w:p")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "目录项目"
    run.append(text)
    para.append(run)
    content.append(para)
    content.append(OxmlElement("w:tbl"))
    sdt.append(content)
    document.element.body.insert(-1, sdt)
    return sdt


def test_official_legacy_body_owner_remains_usable():
    document = Document()
    document.add_paragraph("正文")

    class CompatDocument:
        _body = document._body

    tags = [element.tag for element, _ in iter_document_body_elements(CompatDocument())]
    assert tags == [qn("w:p"), qn("w:sectPr")]


def test_default_keeps_all_top_level_children_and_the_sdt_wrapper():
    document = Document()
    document.add_paragraph("段落")
    document.add_table(rows=1, cols=1)
    sdt = _append_content_control(document, gallery="Table of Contents")

    actual = list(iter_document_body_elements(document))

    assert [child.tag for child, _ in actual] == [
        qn("w:p"), qn("w:tbl"), qn("w:sdt"), qn("w:sectPr")
    ]
    assert actual[2] == (sdt, {})
    assert all(metadata == {} for _, metadata in actual)


def test_paper_expansion_preserves_sdt_toc_metadata_and_block_order():
    document = Document()
    document.add_paragraph("前言")
    _append_content_control(document, gallery="Table of Contents")
    document.add_paragraph("第一章")

    physical = list(iter_document_body_elements(document, expand_sdt=True))
    assert [child.tag for child, _ in physical] == [
        qn("w:p"), qn("w:p"), qn("w:tbl"), qn("w:p"), qn("w:sectPr")
    ]
    assert physical[1][1] == {
        "container_type": "sdt",
        "container_kind": "toc",
        "container_block_index": 0,
    }
    assert physical[2][1]["container_block_index"] == 1
    assert physical[0][1] == {}

    paper_blocks = list(_iter_body_blocks(document))
    assert [p.text if hasattr(p, "text") else "table" for p, _ in paper_blocks] == [
        "前言", "目录项目", "table", "第一章"
    ]
    assert paper_blocks[1][1] == physical[1][1]


def test_paper_expansion_ignores_empty_sdt_and_tracks_other_containers():
    document = Document()
    empty = OxmlElement("w:sdt")
    document.element.body.insert(-1, empty)
    _append_content_control(document, gallery="Glossary")

    blocks = list(_iter_body_blocks(document))

    assert len(blocks) == 2
    assert all(meta["container_kind"] == "sdt" for _, meta in blocks)
    assert [meta["container_block_index"] for _, meta in blocks] == [0, 1]
