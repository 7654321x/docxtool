"""Chinese kinsoku and optional table formatting are separate, opt-in features."""
from __future__ import annotations

from docx import Document
from docx.oxml.ns import qn

from docxtool.document.engine.line_breaks import apply_chinese_line_break_rules
from docxtool.document.engine.core import export_doc
from docxtool.document.importer import DocxImporter
from docxtool.document.style_config import PageSettings, StyleRule
from docxtool.security.docx_integrity import validate_docx_integrity


def _rules():
    return [StyleRule.default_for_row(i) for i in range(24)]


def test_chinese_line_break_disabled_is_exact_noop():
    doc = Document()
    p = doc.add_paragraph("第一段，包含中文标点。")
    ppr = p._p.get_or_add_pPr()
    before = ppr.xml
    assert apply_chinese_line_break_rules(doc, {"enabled": False}) == 0
    assert ppr.xml == before


def test_chinese_line_break_writes_ordered_properties_preserving_content():
    doc = Document()
    p = doc.add_paragraph("第一段，包含中文标点。")
    p.paragraph_format.first_line_indent = 0
    body = p.text
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "表中中文。"
    doc.add_paragraph("")
    enabled = {"enabled": True, "scope": {
        "body": True, "tables": True, "headers": False, "footers": False,
    }}
    assert apply_chinese_line_break_rules(doc, enabled) == 2
    assert apply_chinese_line_break_rules(doc, enabled) == 2
    ppr = p._p.get_or_add_pPr()
    assert len(ppr.findall(qn("w:kinsoku"))) == 1
    assert len(ppr.findall(qn("w:overflowPunct"))) == 1
    assert ppr.find(qn("w:kinsoku")).get(qn("w:val")) == "1"
    assert ppr.find(qn("w:overflowPunct")).get(qn("w:val")) == "0"
    children = list(ppr)
    assert children.index(ppr.find(qn("w:kinsoku"))) < children.index(ppr.find(qn("w:ind")))
    assert p.text == body
    table_ppr = table.cell(0, 0).paragraphs[0]._p.get_or_add_pPr()
    assert table_ppr.find(qn("w:kinsoku")) is not None


def test_export_line_break_and_table_settings_are_opt_in(tmp_path):
    source = tmp_path / "source.docx"
    document = Document()
    document.add_paragraph("关于做好中文排版工作的通知")
    document.add_paragraph("请遵照执行，按时办理。")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "项目"
    table.cell(0, 1).text = "金额"
    table.cell(1, 0).text = "支出"
    table.cell(1, 1).text = "20.5"
    document.save(source)
    data = DocxImporter().load(str(source), _rules(), features={
        "processing": {"strategy": "structural"},
    })
    enabled = tmp_path / "enabled.docx"
    export_doc(data, _rules(), PageSettings(), str(enabled),
        page_number_enabled=False,
        chinese_line_break_options={"enabled": True},
        table_format_options={
            "enabled": True,
            "width_pct": 100,
            "header_repeat": True,
            "header_bold": True,
        },
    )
    assert validate_docx_integrity(enabled).ok
    result = Document(enabled)
    assert result.paragraphs[0]._p.get_or_add_pPr().find(qn("w:kinsoku")) is not None
    assert result.tables[0]._tbl.tblPr.find(qn("w:tblW")).get(qn("w:type")) == "pct"
    assert result.tables[0].rows[0]._tr.get_or_add_trPr().find(qn("w:tblHeader")) is not None
    assert result.tables[0].cell(0, 0).text == "项目"
    assert result.tables[0].cell(1, 1).text == "20.5"

    disabled = tmp_path / "disabled.docx"
    export_doc(data, _rules(), PageSettings(), str(disabled),
        page_number_enabled=False,
        chinese_line_break_options={"enabled": False},
        table_format_options={"enabled": False},
    )
    assert validate_docx_integrity(disabled).ok
    inactive = Document(disabled)
    assert inactive.paragraphs[0]._p.get_or_add_pPr().find(qn("w:kinsoku")) is None
    assert inactive.tables[0].rows[0]._tr.get_or_add_trPr().find(qn("w:tblHeader")) is None
