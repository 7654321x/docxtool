"""Relationship facts shared by Official PhysicalBlock and Paper asset copier."""

from __future__ import annotations

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.document.importing.physical_document import load_physical_document
from docxtool.document.importing.relationship_facts import (
    iter_relationship_attributes, relationship_ids,
)
from apps.paper.engine.docx_assets import has_relationship_references


def test_physical_relationship_ids_and_paper_asset_scan_share_same_semantics():
    doc = Document()
    paragraph = doc.add_paragraph("正文")
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), "rId7")
    paragraph._p.append(hyperlink)
    rel_drawing = OxmlElement("w:drawing")
    rel_drawing.set(qn("r:embed"), "rId9")
    paragraph.add_run()._r.append(rel_drawing)

    block = load_physical_document(doc).blocks[0]
    assert block.relationship_ids() == ("rId7", "rId9")
    assert relationship_ids(paragraph._p) == block.relationship_ids()
    assert [value for _, _, value in iter_relationship_attributes(paragraph._p)] == [
        "rId7", "rId9"
    ]
    assert has_relationship_references(paragraph._p)
    assert paragraph.text == "正文"


def test_section_reference_omission_preserves_old_paper_passthrough_policy():
    doc = Document()
    paragraph = doc.add_paragraph("正文")
    sect_pr = OxmlElement("w:sectPr")
    header = OxmlElement("w:headerReference")
    header.set(qn("r:id"), "rIdHeader")
    sect_pr.append(header)
    paragraph._p.get_or_add_pPr().append(sect_pr)

    block = load_physical_document(doc).blocks[0]
    assert block.relationship_ids() == ("rIdHeader",)
    assert block.relationship_ids(include_section_references=False) == ()
    assert not has_relationship_references(paragraph._p)
