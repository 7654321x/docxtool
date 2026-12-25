"""Shared physical style facts are consumed by Paper without semantic inference."""

from __future__ import annotations

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from docxtool.document.importing.physical_facts import (
    PhysicalParagraphFacts,
    read_physical_facts as read_shared,
)
from apps.paper.recognition.model import PaperPhysicalFacts
from apps.paper.recognition.physical import read_physical_facts as read_paper


def test_shared_style_facts_have_domain_neutral_and_paper_equivalent_values():
    doc = Document()
    paragraph = doc.add_paragraph()
    paragraph.add_run("段落").font.size = Pt(14)
    paragraph.runs[0].bold = True
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    outline = OxmlElement("w:outlineLvl")
    outline.set(qn("w:val"), "1")
    paragraph._p.get_or_add_pPr().append(outline)

    common = read_shared(paragraph)
    paper = read_paper(paragraph)

    assert isinstance(common, PhysicalParagraphFacts)
    assert isinstance(paper, PaperPhysicalFacts)
    assert common.style_name == paper.style_name
    assert common.alignment == paper.alignment == "center"
    assert common.font_size == paper.font_size == 14
    assert common.bold is paper.bold is True
    assert common.outline_level == paper.outline_level == 2


def test_mixed_font_sizes_are_unknown_without_guessing():
    doc = Document()
    paragraph = doc.add_paragraph()
    paragraph.add_run("甲").font.size = Pt(12)
    paragraph.add_run("乙").font.size = Pt(15)
    common = read_shared(paragraph)
    assert common.font_size is None
    assert read_paper(paragraph).font_size is None
