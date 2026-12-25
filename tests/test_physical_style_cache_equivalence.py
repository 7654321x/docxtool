"""Per-call physical formatting cache must never retain a changed Word style."""
from __future__ import annotations

from docx import Document
from docx.shared import Pt

from docxtool.document.importing.physical_facts import read_physical_facts


def test_run_style_inheritance_updates_between_reads():
    document = Document()
    para = document.add_paragraph()
    para.style = document.styles["Normal"]
    for _ in range(15):
        para.add_run("中文文字")
    document.styles["Normal"].font.size = Pt(12)
    document.styles["Normal"].font.bold = True
    first = read_physical_facts(para)
    assert first.font_size == 12.0
    assert first.bold is True

    document.styles["Normal"].font.size = Pt(16)
    document.styles["Normal"].font.bold = False
    second = read_physical_facts(para)
    assert second.font_size == 16.0
    assert second.bold is False


def test_direct_run_format_still_overrides_cached_inheritance():
    document = Document()
    para = document.add_paragraph()
    document.styles["Normal"].font.size = Pt(12)
    first = para.add_run("甲")
    second = para.add_run("乙")
    first.font.size = Pt(15)
    assert read_physical_facts(para).font_size is None
    second.font.size = Pt(15)
    assert read_physical_facts(para).font_size == 15.0
