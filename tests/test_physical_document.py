"""Source-located physical IR contract shared by Official and Paper readers."""

from __future__ import annotations

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.document.importing.physical_document import PhysicalBlock, iter_physical_blocks


def test_physical_blocks_preserve_source_order_and_distinguish_paragraph_from_table():
    doc = Document()
    doc.add_paragraph("甲")
    doc.add_table(rows=1, cols=1)
    doc.add_paragraph("乙")

    blocks = list(iter_physical_blocks(doc))
    assert all(isinstance(item, PhysicalBlock) for item in blocks)
    assert [(x.kind, x.block_index, x.physical_paragraph_index) for x in blocks] == [
        ("paragraph", 0, 0), ("table", 1, None),
        ("paragraph", 2, 1), ("section", 3, None),
    ]
    assert blocks[0].source_locator() == {
        "block_index": 0,
        "kind": "paragraph",
        "physical_paragraph_index": 0,
        "container_kind": None,
        "container_block_index": None,
    }
    assert all("text" not in x.source_locator() for x in blocks)


def test_physical_blocks_default_preserve_content_control_and_paper_flattens():
    doc = Document()
    control = OxmlElement("w:sdt")
    props = OxmlElement("w:sdtPr")
    obj = OxmlElement("w:docPartObj")
    gallery = OxmlElement("w:docPartGallery")
    gallery.set(qn("w:val"), "Table of Contents")
    obj.append(gallery)
    props.append(obj)
    control.append(props)
    content = OxmlElement("w:sdtContent")
    content.append(OxmlElement("w:p"))
    content.append(OxmlElement("w:tbl"))
    control.append(content)
    doc.element.body.insert(-1, control)

    raw = list(iter_physical_blocks(doc))
    assert [x.kind for x in raw] == ["other", "section"]
    paper = list(iter_physical_blocks(doc, expand_sdt=True))
    assert [(x.kind, x.container_kind, x.container_block_index) for x in paper] == [
        ("paragraph", "toc", 0), ("table", "toc", 1), ("section", None, None)
    ]
    assert paper[0].container_metadata() == {
        "container_type": "sdt", "container_kind": "toc", "container_block_index": 0
    }
    assert paper[0].physical_paragraph_index == 0


def test_physical_block_is_immutable_but_references_original_xml():
    doc = Document()
    paragraph = doc.add_paragraph("原文")
    block = next(iter_physical_blocks(doc))
    assert block.element is paragraph._p
    from dataclasses import FrozenInstanceError
    import pytest
    with pytest.raises(FrozenInstanceError):
        block.block_index = 2
