"""Synthetic cross-domain OOXML fidelity golden: image, notes, sections and rels.

No user document or network resource is used. Preserve semantic source content
and package relationships, not byte-for-byte ZIP or domain-specific typography.
"""
from __future__ import annotations

import base64
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from docx import Document
from docx.enum.section import WD_SECTION
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm

from apps.paper.engine.footnotes import FootnoteManager
from apps.paper.service import PaperService
from apps.paper.templates import load_template
from docxtool.application.official_document import format_official_document
from docxtool.document.importing.physical_document import load_physical_document
from docxtool.security import validate_docx_integrity


_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
)
_NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/package/2006/relationships",
}


def _fixture(path: Path) -> None:
    image = path.parent / "synthetic.png"
    image.write_bytes(base64.b64decode(_PNG))
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "SYNTHETIC_HEADER"
    doc.sections[0].header.paragraphs[0].add_run().add_picture(str(image), width=Cm(0.3))
    doc.sections[0].footer.paragraphs[0].text = "SYNTHETIC_FOOTER"
    doc.add_paragraph("第一章 引言")
    paragraph = doc.add_paragraph("正文图片与脚注 ")
    paragraph.add_run().add_picture(str(image), width=Cm(1))
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "SYNTHETIC_TABLE"
    table.cell(0, 0).paragraphs[0].add_run().add_picture(str(image), width=Cm(0.5))
    link_id = doc.part.relate_to(
        "https://example.com/docxtool-golden", RT.HYPERLINK, is_external=True
    )
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), link_id)
    link_run = OxmlElement("w:r")
    link_text = OxmlElement("w:t")
    link_text.text = "SYNTHETIC_LINK"
    link_run.append(link_text)
    link.append(link_run)
    table.cell(0, 0).paragraphs[0]._p.append(link)
    note = FootnoteManager(load_template("xizheng").style_rules["脚注"])
    note.add_footnote(paragraph.runs[0], "SYNTHETIC_FOOTNOTE")
    note.apply_references()
    note.build_footnotes_part(doc)
    second = doc.add_section(WD_SECTION.NEW_PAGE)
    second.header.is_linked_to_previous = False
    second.header.paragraphs[0].text = "SYNTHETIC_HEADER_2"
    doc.add_paragraph("第二节 后续正文")
    doc.save(path)


def _signature(path: Path) -> dict:
    with ZipFile(path) as archive:
        names = set(archive.namelist())
        main = ET.fromstring(archive.read("word/document.xml"))
        main_text = "".join(n.text or "" for n in main.findall(".//" + qn("w:t")))
        sections = main.findall(".//" + qn("w:sectPr"))
        media = [name for name in names if name.startswith("word/media/")]
        relationships = []
        for part in names:
            if not (part.endswith(".rels") and part.startswith("word/")):
                continue
            root = ET.fromstring(archive.read(part))
            relationships.extend((
                node.attrib.get("Type", "").split("/")[-1],
                node.attrib.get("Target", ""),
            ) for node in root)
        notes = ""
        if "word/footnotes.xml" in names:
            note_root = ET.fromstring(archive.read("word/footnotes.xml"))
            notes = "".join(n.text or "" for n in note_root.findall(".//" + qn("w:t")))
        headers = []
        for item in names:
            if item.startswith("word/header") and item.endswith(".xml"):
                root = ET.fromstring(archive.read(item))
                headers.append("".join(n.text or "" for n in root.findall(".//" + qn("w:t"))))
        return {
            "main": main_text,
            "sections": len(sections),
            "media": len(media),
            "footnotes": notes,
            "headers": headers,
            "relationships": relationships,
        }


def test_complex_synthetic_docx_source_fact_and_both_outputs(tmp_path: Path) -> None:
    source = tmp_path / "complex-source.docx"
    official = tmp_path / "official.docx"
    paper = tmp_path / "paper.docx"
    _fixture(source)
    original = source.read_bytes()
    before = _signature(source)
    assert before["sections"] >= 2
    assert before["media"]
    assert "SYNTHETIC_FOOTNOTE" in before["footnotes"]
    assert "SYNTHETIC_HEADER" in " ".join(before["headers"])
    assert any(kind == "hyperlink" for kind, _ in before["relationships"])

    physical = load_physical_document(Document(source))
    assert sum(bool(block.relationship_ids()) for block in physical.blocks) >= 2
    assert any(anchor.kind == "table" for anchor in physical.source_map.anchors)

    format_official_document(source, official)
    PaperService().format(source, paper, "science_general")
    for dest in (official, paper):
        validate_docx_integrity(dest)
        after = _signature(dest)
        assert after["media"], dest.name
        assert "SYNTHETIC_TABLE" in after["main"], dest.name
        assert after["sections"] >= 2, dest.name
        assert "SYNTHETIC_FOOTNOTE" in after["footnotes"], dest.name
        assert "SYNTHETIC_HEADER" in " ".join(after["headers"]), dest.name
        assert any(kind == "hyperlink" for kind, _ in after["relationships"]), dest.name
        assert all(target for _, target in after["relationships"])
    assert source.read_bytes() == original

def test_plain_body_footnotes_survive_both_domains(tmp_path: Path) -> None:
    source = tmp_path / "plain-notes.docx"
    document = Document()
    paragraph = document.add_paragraph("普通正文段落")
    manager = FootnoteManager(load_template("xizheng").style_rules["脚注"])
    manager.add_footnote(paragraph.runs[0], "SYNTHETIC_PLAIN_NOTE")
    manager.apply_references()
    manager.build_footnotes_part(document)
    document.save(source)

    for domain in ("official", "paper"):
        target = tmp_path / (domain + ".docx")
        if domain == "official":
            format_official_document(source, target)
        else:
            PaperService().format(source, target, "science_general")
        validate_docx_integrity(target)
        signature = _signature(target)
        assert "SYNTHETIC_PLAIN_NOTE" in signature["footnotes"], domain


def test_conflicting_section_count_fails_instead_of_discarding_header(tmp_path: Path):
    from docxtool.ooxml_package import preserve_source_section_headers

    source = tmp_path / "section-source.docx"
    original = Document()
    original.sections[0].header.paragraphs[0].text = "PRESERVE_SOURCE_HEADER"
    original.add_section(WD_SECTION.NEW_PAGE)
    original.save(source)

    target = Document()
    target.add_paragraph("正文")
    with __import__("pytest").raises(ValueError, match="SECTION_SOURCE_MAPPING_UNRESOLVED"):
        preserve_source_section_headers(source, target)
    assert len(target.sections) == 1


def test_paper_footer_merges_original_without_removing_template_page_field(tmp_path: Path):
    source = tmp_path / "source.docx"
    doc = Document()
    doc.sections[0].footer.paragraphs[0].text = "PRESERVE_SOURCE_FOOTER"
    doc.add_paragraph("第一章 正文")
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.add_paragraph("第二节 后续正文")
    doc.save(source)
    target = tmp_path / "paper.docx"
    PaperService().format(source, target, "science_general")
    with ZipFile(target) as archive:
        footers = []
        for name in archive.namelist():
            if name.startswith("word/footer") and name.endswith(".xml"):
                root = ET.fromstring(archive.read(name))
                footers.append("".join(n.text or "" for n in root.findall(".//" + qn("w:t"))))
    assert any("PRESERVE_SOURCE_FOOTER" in text for text in footers)
