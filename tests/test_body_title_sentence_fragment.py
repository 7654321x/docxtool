"""A short physical paragraph is not necessarily a standalone heading."""

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.document.engine import export_doc
from docxtool.document.importer import DocxImporter
from docxtool.document.style_config import PageSettings, StyleRule


@pytest.mark.parametrize("mode", ["strict", "structural", "normalize"])
def test_lead_sentence_and_body_fragment_stay_body(tmp_path, mode):
    source = tmp_path / "source.docx"
    doc = Document()
    doc.add_paragraph("年度工作报告")
    doc.add_paragraph("一、重点工作情况")
    doc.add_paragraph("各项工作有序推进，相关任务已经完成。")
    paragraph = doc.add_paragraph()
    paragraph.add_run("加强统筹协调，完善工作机制。").bold = True
    paragraph.add_run("持续落实相关主体").bold = False
    text = paragraph.text
    continuation = "责任，及时研究解决实际问题，推动各项任务落实，进一步提高工作质量。"
    doc.add_paragraph(continuation)
    doc.save(source)
    rules = StyleRule.from_config()
    data = DocxImporter().load(str(source), rules, features={"processing": {"strategy": mode}})
    target = next(p for p in data.paragraphs if p.original_text == text)
    assert target.type_id == "body"
    output = tmp_path / "output.docx"
    export_doc(data, rules, PageSettings(), str(output))
    paragraphs = Document(output).paragraphs
    index = next(i for i, p in enumerate(paragraphs) if p.text == text)
    assert paragraphs[index].style.style_id == "DCT-Body"
    if mode != "strict":
        # Inline emphasis changes weight only; a body paragraph keeps its
        # body character format rather than inheriting heading typography.
        assert paragraphs[index].runs[0]._r.rPr.rFonts.get(qn("w:eastAsia")) == rules[5].font
    assert paragraphs[index].runs[-1]._r.rPr.rFonts.get(qn("w:eastAsia")) == rules[5].font
    assert paragraphs[index + 1].text == continuation


@pytest.mark.parametrize("text", ["强化统筹，完善机制", "工作安排与实施计划"])
def test_standalone_unnumbered_heading_remains_available(tmp_path, text):
    doc = Document()
    doc.add_paragraph("年度工作报告")
    doc.add_paragraph("一、重点工作情况")
    doc.add_paragraph("各项工作有序推进，相关任务已经完成。")
    doc.add_paragraph(text).runs[0].bold = True
    doc.add_paragraph("责任落实到位，及时研究解决实际问题，推动各项任务落实，进一步提高工作质量。")
    source = tmp_path / "heading.docx"
    doc.save(source)
    data = DocxImporter().load(str(source), StyleRule.from_config())
    assert next(p for p in data.paragraphs if p.original_text == text).type_id == "title2"


def test_cross_page_body_continuation_renders_as_one_source_backed_paragraph(tmp_path):
    first = (
        "八届区政协提案工作坚持党的领导、统一战线、协商民主有机结合，坚持围绕中心、"
        "服务大局、提高质量、讲求实效的工作方针，着力推进提案工作制度化、规范化、"
        "程序化和信息化"
    )
    continuation = "建设，切实发挥提案办理协商在凝聚共识双向发力上的重要作用。"
    source = tmp_path / "cross-page-body-continuation.docx"
    doc = Document()
    doc.add_paragraph("提案工作情况报告")
    doc.add_paragraph("一、加强领导力度")
    first_paragraph = doc.add_paragraph(first)
    first_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    indent = OxmlElement("w:ind")
    indent.set(qn("w:firstLine"), "640")
    indent.set(qn("w:firstLineChars"), "0")
    first_paragraph._p.get_or_add_pPr().append(indent)
    continuation_paragraph = doc.add_paragraph(continuation)
    continuation_paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    doc.add_paragraph("二、下一部分")
    doc.save(source)

    rules = StyleRule.from_config()
    data = DocxImporter().load(
        str(source),
        rules,
        features={"processing": {"strategy": "structural"}},
        recognition_mode="authoritative",
    )
    source_items = [
        item for item in data.paragraphs
        if item.features is not None
        and item.features.source_physical_paragraph_index in {2, 3}
    ]

    assert [item.type_id for item in source_items] == ["body", "body"]
    assert source_items[1].meta["body_continuation_from_previous"] is True
    assert [
        (
            item.features.source_physical_paragraph_index,
            item.features.source_start_utf16,
            item.features.source_end_utf16,
            item.original_text,
        )
        for item in source_items
    ] == [(2, 0, len(first), first), (3, 0, len(continuation), continuation)]

    output = tmp_path / "cross-page-body-continuation-output.docx"
    export_doc(data, rules, PageSettings(), str(output))
    rendered_texts = [paragraph.text for paragraph in Document(output).paragraphs]
    assert first + continuation in rendered_texts
    assert first not in rendered_texts
    assert continuation not in rendered_texts



@pytest.mark.parametrize("mode", ["strict", "structural"])
def test_unnumbered_body_titles_look_past_layout_blanks(tmp_path, mode):
    doc = Document()
    title = doc.add_paragraph("公共服务工作情况报告")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.runs[0].bold = True
    doc.add_paragraph("一、以往工作开展情况")
    prose = "各项工作按计划推进，已梳理相关任务、明确责任分工并完成阶段性评估，还将持续跟踪后续办理情况。"
    marked_indexes = set()
    for heading in ("以往工作与进展", "需要改进的环节", "下一步工作安排"):
        doc.add_paragraph(prose)
        doc.add_paragraph()
        marked_indexes.add(len(doc.paragraphs))
        doc.add_paragraph(heading)
        doc.add_paragraph()
        doc.add_paragraph(prose)
    while len(doc.paragraphs) < 49:
        doc.add_paragraph(prose)
    source = tmp_path / "headings-with-layout-blanks.docx"
    doc.save(source)
    rules = StyleRule.from_config()
    data = DocxImporter().load(
        str(source), rules, features={"processing": {"strategy": mode}},
        recognition_mode="authoritative",
    )
    paragraphs = {
        row.features.source_physical_paragraph_index: row
        for row in data.paragraphs if row.features is not None
    }
    assert {index: paragraphs[index].type_id for index in marked_indexes} == {
        index: "title2" for index in marked_indexes
    }
    assert all(paragraphs[index + 2].type_id == "body" for index in marked_indexes)
    if mode == "strict":
        assert all(not paragraphs[index + offset].original_text for index in marked_indexes for offset in (-1, 1))


@pytest.mark.parametrize("separator", ["page", "section", "table", "numbered_heading", "ordinary_short_line"])
def test_unnumbered_candidate_does_not_borrow_body_across_other_content(tmp_path, separator):
    doc = Document()
    doc.add_paragraph("公共服务工作情况报告")
    doc.add_paragraph("一、以往工作开展情况")
    prose = "各项工作按计划推进，已梳理相关任务、明确责任分工并完成阶段性评估，还将持续跟踪后续办理情况。"
    doc.add_paragraph(prose)
    doc.add_paragraph()
    target_index = len(doc.paragraphs)
    doc.add_paragraph("有关情况与说明")
    doc.add_paragraph()
    if separator == "page":
        doc.add_page_break()
    elif separator == "section":
        doc.add_section()
    elif separator == "table":
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "中间表格"
    elif separator == "numbered_heading":
        doc.add_paragraph("二、下一部分")
    else:
        doc.add_paragraph("请先阅读此说明。")
    doc.add_paragraph(prose)
    source = tmp_path / "headings-with-body-boundary.docx"
    doc.save(source)
    data = DocxImporter().load(
        str(source), StyleRule.from_config(), features={"processing": {"strategy": "strict"}},
        recognition_mode="authoritative",
    )
    role = next(row.type_id for row in data.paragraphs if row.features is not None
                and row.features.source_physical_paragraph_index == target_index)
    assert role == "body"



@pytest.mark.parametrize("mode", ["strict", "structural"])
@pytest.mark.parametrize("side", ["before", "after"])
@pytest.mark.parametrize("control", ["space", "tab", "soft_break", "column_break", "bookmark"])
def test_unnumbered_heading_does_not_cross_authored_empty_looking_content(tmp_path, mode, side, control):
    doc = Document()
    doc.add_paragraph("公共服务工作情况报告")
    doc.add_paragraph("一、以往工作开展情况")
    prose = "各项工作按计划推进，已梳理相关任务、明确责任分工并完成阶段性评估，还将持续跟踪后续办理情况。"
    doc.add_paragraph(prose)

    def insert_control():
        paragraph = doc.add_paragraph()
        if control == "space":
            paragraph.add_run("  ")
        elif control == "tab":
            paragraph.add_run().add_tab()
        elif control in {"soft_break", "column_break"}:
            kind = WD_BREAK.LINE if control == "soft_break" else WD_BREAK.COLUMN
            paragraph.add_run().add_break(kind)
        else:
            start, end = OxmlElement("w:bookmarkStart"), OxmlElement("w:bookmarkEnd")
            start.set(qn("w:id"), "8")
            start.set(qn("w:name"), "UserMark")
            end.set(qn("w:id"), "8")
            paragraph._p.extend((start, end))

    if side == "before":
        insert_control()
    doc.add_paragraph()
    target_index = len(doc.paragraphs)
    doc.add_paragraph("有关情况与说明")
    doc.add_paragraph()
    if side == "after":
        insert_control()
    doc.add_paragraph(prose)
    source = tmp_path / "headings-with-authored-boundary.docx"
    doc.save(source)
    data = DocxImporter().load(
        str(source), StyleRule.from_config(), features={"processing": {"strategy": mode}},
        recognition_mode="authoritative",
    )
    role = next(row.type_id for row in data.paragraphs if row.features is not None
                and row.features.source_physical_paragraph_index == target_index)
    assert role == "body"
