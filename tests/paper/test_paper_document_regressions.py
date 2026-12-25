from __future__ import annotations

import logging
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.oxml import OxmlElement
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from lxml import etree
import pytest

from apps.paper import PaperNodeKind, PaperService
from apps.paper.core.models import DocumentData, ParagraphData
from apps.paper.engine.classifier import classify_document
from apps.paper.engine.config_loader import load_template_config
from apps.paper.engine.docx_reader import read_docx
from apps.paper.engine.layout_planner import plan_layout
from apps.paper.engine.docx_writer import (
    _page_number_rule,
    _sanitize_disallowed_chart_external_relationships,
    apply_paragraph_format,
    build_toc_format_contract,
    write_docx,
)
from apps.paper.engine.footnotes import FootnoteManager
from apps.paper.engine.formatter import apply_styles
from apps.paper.infra.logging_utils import log_event
from apps.paper.templates import load_template


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}


def test_disallowed_linked_chart_data_is_removed_without_removing_chart(tmp_path: Path) -> None:
    package = tmp_path / "linked-chart.docx"
    chart_xml = b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <c:chart/><c:externalData r:id="rId1"/>
</c:chartSpace>'''
    rels_xml = b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject"
   Target="file:///linked-data.xlsx" TargetMode="External"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
   Target="https://example.invalid" TargetMode="External"/>
</Relationships>'''
    with ZipFile(package, "w", ZIP_DEFLATED) as archive:
        archive.writestr("word/charts/chart1.xml", chart_xml)
        archive.writestr("word/charts/_rels/chart1.xml.rels", rels_xml)

    assert _sanitize_disallowed_chart_external_relationships(package) == 1

    with ZipFile(package) as archive:
        chart_root = etree.fromstring(archive.read("word/charts/chart1.xml"))
        rels_root = etree.fromstring(
            archive.read("word/charts/_rels/chart1.xml.rels")
        )
    assert chart_root.xpath("count(.//*[local-name()='chart'])") == 1.0
    assert chart_root.xpath("count(.//*[local-name()='externalData'])") == 0.0
    relationships = rels_root.xpath(".//*[local-name()='Relationship']")
    assert [item.get("Id") for item in relationships] == ["rId2"]


def _wrap_toc_paragraphs(source: Path, target: Path) -> None:
    with ZipFile(source) as source_zip:
        root = etree.fromstring(source_zip.read("word/document.xml"))
        body = root.find("w:body", NS)
        assert body is not None
        selected = []
        for child in list(body):
            if child.tag != qn("w:p"):
                continue
            text = "".join(child.xpath(".//w:t/text()", namespaces=NS)).strip()
            if text in {"目录", "第一章 示例"}:
                selected.append(child)
        assert len(selected) == 2
        insert_at = list(body).index(selected[0])
        for child in selected:
            body.remove(child)

        sdt = etree.Element(qn("w:sdt"), nsmap=root.nsmap)
        sdt_pr = etree.SubElement(sdt, qn("w:sdtPr"))
        etree.SubElement(sdt_pr, qn("w:id"), {qn("w:val"): "101"})
        doc_part_obj = etree.SubElement(sdt_pr, qn("w:docPartObj"))
        etree.SubElement(doc_part_obj, qn("w:docPartGallery"), {qn("w:val"): "Table of Contents"})
        content = etree.SubElement(sdt, qn("w:sdtContent"))
        for child in selected:
            content.append(child)
        body.insert(insert_at, sdt)
        document_xml = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

        with ZipFile(target, "w", ZIP_DEFLATED) as target_zip:
            for info in source_zip.infolist():
                data = document_xml if info.filename == "word/document.xml" else source_zip.read(info.filename)
                target_zip.writestr(info, data)


def _make_sdt_document(path: Path) -> None:
    document = Document()
    for text in (
        "器官捐献机制研究示例",
        "目录",
        "第一章 示例",
        "摘要",
        "摘要正文。",
        "正文",
        "正文内容。",
    ):
        document.add_paragraph(text)
    raw = path.with_name("raw.docx")
    document.save(raw)
    _wrap_toc_paragraphs(raw, path)


def test_top_level_toc_sdt_keeps_order_and_semantics(tmp_path: Path) -> None:
    source = tmp_path / "sdt-paper.docx"
    _make_sdt_document(source)
    config = load_template("xizheng")

    document = read_docx(source, config)
    assert [paragraph.text for paragraph in document.paragraphs] == [
        "器官捐献机制研究示例",
        "目录",
        "第一章 示例",
        "摘要",
        "摘要正文。",
        "正文",
        "正文内容。",
    ]
    assert document.paragraphs[1].type_id == "toc"
    assert document.paragraphs[2].type_id == "toc1"
    assert document.paragraphs[1].meta["container_type"] == "sdt"

    classified = classify_document(document, config)
    assert classified.paragraphs[0].type_id == "title"
    assert classified.paragraphs[0].meta["render_passthrough"] is True
    assert [paragraph.type_id for paragraph in classified.paragraphs[1:4]] == [
        "toc",
        "toc1",
        "chinese_abstract",
    ]


def test_statement_and_authorization_end_cover_passthrough_region() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(id=type_id, text="内容", type_id=type_id)
            for type_id in (
                "title",
                "originality_statement",
                "originality_statement_body",
                "authorization",
                "authorization_body",
                "chinese_abstract",
            )
        ]
    )

    classified = classify_document(document, load_template("xizheng"))

    assert classified.paragraphs[0].meta["render_passthrough"] is True
    for paragraph in classified.paragraphs[1:5]:
        assert "render_passthrough" not in paragraph.meta


@pytest.mark.parametrize("front_type", ["toc", "chinese_abstract"])
def test_title_passthrough_still_applies_at_existing_front_boundaries(front_type: str) -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(id="title", text="论文题目", type_id="title"),
            ParagraphData(id=front_type, text="前置部分", type_id=front_type),
        ]
    )

    classified = classify_document(document, load_template("xizheng"))

    assert classified.paragraphs[0].meta["render_passthrough"] is True
    assert "render_passthrough" not in classified.paragraphs[1].meta


def test_unknown_body_before_abstract_blocks_cover_passthrough() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(id="title", text="论文题目", type_id="title"),
            ParagraphData(id="unknown", text="未知正文", type_id="body"),
            ParagraphData(id="abstract", text="摘要", type_id="chinese_abstract"),
        ]
    )

    classified = classify_document(document, load_template("xizheng"))

    assert "render_passthrough" not in classified.paragraphs[0].meta


def test_supported_paper_types_are_not_projected_to_unknown() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(id=type_id, text="内容", type_id=type_id)
            for type_id in (
                "body",
                "passthrough",
                "conclusion",
                "conclusion_body",
                "table_body",
                "footnote",
            )
        ]
    )

    nodes = PaperService._build_nodes(document)

    assert [node.kind for node in nodes] == [
        PaperNodeKind.BODY,
        PaperNodeKind.COVER,
        PaperNodeKind.CONCLUSION,
        PaperNodeKind.BODY,
        PaperNodeKind.TABLE,
        PaperNodeKind.BODY,
    ]
    assert "PAPER_UNKNOWN_CONTENT_PRESENT" not in PaperService._structure_warnings(nodes, document)


def test_unknown_paper_type_still_generates_diagnostic() -> None:
    document = DocumentData(
        paragraphs=[ParagraphData(id="p1", text="未支持内容", type_id="mystery")]
    )

    nodes = PaperService._build_nodes(document)

    assert nodes[0].kind is PaperNodeKind.UNKNOWN
    assert "PAPER_UNKNOWN_CONTENT_PRESENT" in PaperService._structure_warnings(nodes, document)


def test_toc_levels_survive_context_refinement(tmp_path: Path) -> None:
    source = tmp_path / "toc-levels.docx"
    document = Document()
    for style_name in ("TOC 1", "TOC 2", "TOC 3", "TOC 4"):
        try:
            document.styles[style_name]
        except KeyError:
            document.styles.add_style(style_name, WD_STYLE_TYPE.PARAGRAPH)
    document.add_paragraph("论文题目")
    document.add_paragraph("目录")
    for index, style_name in enumerate(("TOC 1", "TOC 2", "TOC 3", "TOC 4"), start=1):
        paragraph = document.add_paragraph(f"第{index}级目录条目\t{index}")
        paragraph.style = style_name
    document.add_paragraph("第一章 正文")
    document.save(source)

    config = load_template("xizheng")
    read_document = read_docx(source, config)
    toc_paragraphs = [paragraph for paragraph in read_document.paragraphs if paragraph.type_id.startswith("toc")]

    assert [paragraph.type_id for paragraph in toc_paragraphs] == ["toc", "toc1", "toc2", "toc3", "toc4"]
    assert [paragraph.meta.get("toc_level") for paragraph in toc_paragraphs[1:]] == [1, 2, 3, 4]

    nodes = PaperService._build_nodes(read_document)
    toc_nodes = [node for node in nodes if node.kind is PaperNodeKind.TOC]
    assert [node.level for node in toc_nodes] == [None, 1, 2, 3, 4]


def test_science_template_recognizes_numeric_heading_levels(tmp_path: Path) -> None:
    source = tmp_path / "science-headings.docx"
    document = Document()
    for text in ("1 绪论", "1.1 研究背景", "1.1.1 研究范围", "1.1.1.1 研究方法"):
        document.add_paragraph(text)
    document.save(source)

    read_document = read_docx(source, load_template("science_general"))

    assert [paragraph.type_id for paragraph in read_document.paragraphs] == [
        "heading1",
        "heading2",
        "heading3",
        "heading4",
    ]
    assert [paragraph.meta["number_prefix"] for paragraph in read_document.paragraphs] == [
        "1 ",
        "1.1 ",
        "1.1.1 ",
        "1.1.1.1 ",
    ]


def test_front_matter_roman_page_numbers_then_restart_decimal_body(tmp_path: Path) -> None:
    source = tmp_path / "page-number-input.docx"
    target = tmp_path / "page-number-output.docx"
    document = Document()
    for text in (
        "西南政法大学",
        "本科毕业论文",
        "论文题目：页码回归",
        "独创性声明",
        "声明正文",
        "摘要",
        "摘要正文",
        "Abstract",
        "Abstract: English body",
        "目录",
        "第一章 正文",
        "正文内容",
    ):
        document.add_paragraph(text)
    document.save(source)

    PaperService().format(source, target, "xizheng")

    with ZipFile(target) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    page_number_types = root.xpath(".//w:sectPr/w:pgNumType", namespaces=NS)
    assert [
        (item.get(qn("w:fmt")), item.get(qn("w:start")))
        for item in page_number_types
    ] == [
        ("upperRoman", "1"),
        ("upperRoman", None),
        ("decimal", "1"),
    ]


@pytest.mark.parametrize(
    ("template_id", "chapter_text"),
    [("xizheng", "第一章 正文"), ("science_general", "1 正文")],
)
def test_introduction_starts_body_section_before_first_chapter(
    tmp_path: Path, template_id: str, chapter_text: str
) -> None:
    target = tmp_path / f"{template_id}-introduction-output.docx"
    config = load_template(template_id)
    document = DocumentData(
        paragraphs=[
            ParagraphData(id="p1", text="前置内容", type_id="body"),
            ParagraphData(id="p2", text="引言", type_id="introduction"),
            ParagraphData(id="p3", text="引言正文", type_id="introduction_body"),
            ParagraphData(id="p4", text=chapter_text, type_id="heading1"),
            ParagraphData(id="p5", text="正文内容", type_id="body"),
        ]
    )
    apply_styles(document, config)
    layout = plan_layout(document, config)

    body_step = next(step for step in layout.steps if step.start_node == "一级标题")
    assert body_step.alternate_start_nodes == ("引言_标题",)

    write_docx(document, layout, config, target)

    with ZipFile(target) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    body = root.find("w:body", NS)
    assert body is not None
    body_children = list(body)
    boundary_indices = [
        index
        for index, child in enumerate(body_children)
        if child.tag == qn("w:p") and child.find("w:pPr/w:sectPr", NS) is not None
    ]
    introduction_index = next(
        index
        for index, child in enumerate(body_children)
        if child.tag == qn("w:p")
        and "".join(child.xpath(".//w:t/text()", namespaces=NS)) == "引言"
    )
    assert len(boundary_indices) == 1
    assert boundary_indices[0] < introduction_index

    final_section = body.find("w:sectPr", NS)
    assert final_section is not None
    page_number_type = final_section.find("w:pgNumType", NS)
    assert page_number_type is not None
    assert page_number_type.get(qn("w:fmt")) == "decimal"
    assert page_number_type.get(qn("w:start")) == "1"


def test_footnote_output_uses_template_style_and_continuous_numbering(tmp_path: Path) -> None:
    target = tmp_path / "footnote-output.docx"
    document = Document()
    paragraph = document.add_paragraph("正文")
    manager = FootnoteManager(load_template("xizheng").style_rules["脚注"])
    manager.add_footnote(paragraph.runs[0], "脚注内容")
    manager.apply_references()
    manager.build_footnotes_part(document)
    document.save(target)

    with ZipFile(target) as archive:
        footnotes = etree.fromstring(archive.read("word/footnotes.xml"))
        settings = etree.fromstring(archive.read("word/settings.xml"))

    assert footnotes.xpath("string(.//w:numRestart/@w:val)", namespaces=NS) == "continuous"
    assert settings.xpath("string(.//w:numRestart/@w:val)", namespaces=NS) == "continuous"
    footnote_paragraph = footnotes.xpath(".//w:footnote[@w:id='1']/w:p", namespaces=NS)[0]
    spacing = footnote_paragraph.find("w:pPr/w:spacing", NS)
    assert spacing is not None
    assert spacing.get(qn("w:line")) == "240"
    assert spacing.get(qn("w:lineRule")) == "exact"
    assert spacing.get(qn("w:beforeLines")) == "0"
    assert spacing.get(qn("w:afterLines")) == "0"
    indent = footnote_paragraph.find("w:pPr/w:ind", NS)
    assert indent is not None
    assert indent.get(qn("w:firstLineChars")) == "200"
    text_run = footnote_paragraph.xpath("./w:r[last()]", namespaces=NS)[0]
    assert text_run.find("w:rPr/w:rFonts", NS).get(qn("w:eastAsia")) == "宋体"
    assert text_run.find("w:rPr/w:sz", NS).get(qn("w:val")) == "18"


@pytest.mark.parametrize(
    ("type_id", "expected_outline"),
    [("heading1", "0"), ("heading2", "1"), ("heading3", "2"), ("heading4", "3")],
)
def test_writer_maps_one_based_outline_levels_to_ooxml(
    type_id: str, expected_outline: str
) -> None:
    config = load_template("xizheng")
    document = DocumentData(
        paragraphs=[ParagraphData(id="p0", text="标题", type_id=type_id)]
    )
    apply_styles(document, config)
    output = Document()
    paragraph = output.add_paragraph()

    apply_paragraph_format(paragraph, document.paragraphs[0])

    outline = paragraph._p.find("w:pPr/w:outlineLvl", NS)
    assert outline is not None
    assert outline.get(qn("w:val")) == expected_outline


def test_xizheng_written_output_matches_reference_layout_contract(tmp_path: Path) -> None:
    """Keep the Xizheng renderer aligned with the approved local reference layout."""
    source = tmp_path / "paper-source.docx"
    target = tmp_path / "paper-output.docx"
    document = Document()
    for text in (
        "某大学本科毕业论文",
        "论文排版回归题目",
        "目录",
        "第一章 研究背景",
        "一、研究内容",
        "（一）研究范围",
        "1. 具体事项",
        "这是用于验证格式的正文。",
        "结语",
        "这是结语正文。",
        "参考文献",
        "[1] 示例文献条目。",
    ):
        document.add_paragraph(text)
    document.save(source)

    PaperService().format(source, target, "xizheng")

    with ZipFile(target) as archive:
        document_root = etree.fromstring(archive.read("word/document.xml"))
        styles_root = etree.fromstring(archive.read("word/styles.xml"))

    def paragraph_with_prefix(prefix: str):
        for paragraph in document_root.xpath(".//w:p", namespaces=NS):
            text = "".join(paragraph.xpath(".//w:t/text()", namespaces=NS))
            if text.startswith(prefix):
                return paragraph
        raise AssertionError(f"paragraph not found: {prefix}")

    def paragraph_property(paragraph, tag: str):
        properties = paragraph.find("w:pPr", NS)
        assert properties is not None
        return properties.find(f"w:{tag}", NS)

    def run_property(paragraph, tag: str):
        run_properties = paragraph.find("w:r/w:rPr", NS)
        assert run_properties is not None
        return run_properties.find(f"w:{tag}", NS)

    section_margins = document_root.xpath(".//w:sectPr/w:pgMar", namespaces=NS)
    assert section_margins
    for margins in section_margins:
        assert margins.get(qn("w:top")) == "1984"
        assert margins.get(qn("w:bottom")) == "1417"
        assert margins.get(qn("w:left")) == "1417"
        assert margins.get(qn("w:right")) == "1417"

    heading1 = paragraph_with_prefix("第一章")
    heading1_spacing = paragraph_property(heading1, "spacing")
    assert heading1_spacing is not None
    assert heading1_spacing.get(qn("w:before")) is None
    assert heading1_spacing.get(qn("w:after")) is None
    assert heading1_spacing.get(qn("w:beforeLines")) == "150"
    assert heading1_spacing.get(qn("w:afterLines")) == "150"
    assert paragraph_property(heading1, "jc").get(qn("w:val")) == "center"
    assert run_property(heading1, "sz").get(qn("w:val")) == "32"
    assert paragraph_property(heading1, "outlineLvl").get(qn("w:val")) == "0"

    heading2 = paragraph_with_prefix("一、")
    assert paragraph_property(heading2, "ind").get(qn("w:firstLine")) == "600"
    assert paragraph_property(heading2, "outlineLvl").get(qn("w:val")) == "1"
    heading3 = paragraph_with_prefix("（一）")
    assert paragraph_property(heading3, "ind").get(qn("w:firstLine")) == "560"
    assert paragraph_property(heading3, "outlineLvl").get(qn("w:val")) == "2"
    heading4 = paragraph_with_prefix("1. ")
    assert paragraph_property(heading4, "ind").get(qn("w:firstLine")) == "480"

    references = paragraph_with_prefix("参考文献")
    reference_spacing = paragraph_property(references, "spacing")
    assert reference_spacing is not None
    assert reference_spacing.get(qn("w:beforeLines")) == "150"
    assert reference_spacing.get(qn("w:afterLines")) == "150"
    reference_entries = document_root.xpath(".//w:p[w:pPr/w:numPr]", namespaces=NS)
    assert len(reference_entries) == 1
    reference_entry = reference_entries[0]
    reference_indent = paragraph_property(reference_entry, "ind")
    assert reference_indent is not None
    assert reference_indent.get(qn("w:left")) == "0"
    assert reference_indent.get(qn("w:hanging")) == "396"
    assert run_property(reference_entry, "sz").get(qn("w:val")) == "18"

    field_codes = "".join(document_root.xpath(".//w:instrText/text()", namespaces=NS))
    assert 'TOC \\o "1-3"' in field_codes
    for style_id in ("TOC1", "TOC2", "TOC3"):
        style = styles_root.xpath(f'.//w:style[@w:styleId="{style_id}"]', namespaces=NS)[0]
        size = style.find("w:rPr/w:sz", NS)
        assert size is not None
        assert size.get(qn("w:val")) == "24"


def test_xizheng_toc_styles_and_title_match_the_final_format_contract(tmp_path: Path) -> None:
    source = tmp_path / "toc-contract-source.docx"
    target = tmp_path / "toc-contract-output.docx"
    document = Document()
    for text in ("论文题目", "目录", "第一章 绪论", "一、研究背景", "（一）研究目的"):
        document.add_paragraph(text)
    document.save(source)

    PaperService().format(source, target, "xizheng")

    with ZipFile(target) as archive:
        document_root = etree.fromstring(archive.read("word/document.xml"))
        styles_root = etree.fromstring(archive.read("word/styles.xml"))

    expected_fonts = {
        "TOC1": "黑体",
        "TOC2": "宋体",
        "TOC3": "宋体",
    }
    for style_id, east_asia in expected_fonts.items():
        style = styles_root.xpath(
            f'.//w:style[@w:styleId="{style_id}"]', namespaces=NS
        )[0]
        fonts = style.find("w:rPr/w:rFonts", NS)
        assert fonts is not None
        assert fonts.get(qn("w:eastAsia")) == east_asia
        assert fonts.get(qn("w:ascii")) == "Times New Roman"
        assert fonts.get(qn("w:hAnsi")) == "Times New Roman"
        assert style.find("w:rPr/w:sz", NS).get(qn("w:val")) == "24"
        paragraph_properties = style.find("w:pPr", NS)
        assert paragraph_properties.find("w:jc", NS).get(qn("w:val")) == "left"
        spacing = paragraph_properties.find("w:spacing", NS)
        assert spacing.get(qn("w:line")) == "360"
        assert spacing.get(qn("w:lineRule")) == "auto"
        assert spacing.get(qn("w:beforeLines")) == "0"
        assert spacing.get(qn("w:afterLines")) == "0"
        indent = paragraph_properties.find("w:ind", NS)
        assert indent is not None
        assert indent.get(qn("w:firstLineChars")) == "0"
        assert indent.get(qn("w:firstLine")) == "0"
        if style_id == "TOC1":
            assert indent.get(qn("w:leftChars")) in (None, "0")
            assert indent.get(qn("w:left")) in (None, "0")
        elif style_id == "TOC2":
            assert indent.get(qn("w:leftChars")) == "200"
        else:
            assert indent.get(qn("w:leftChars")) == "400"

    toc_title = next(
        paragraph
        for paragraph in document_root.xpath(".//w:body/w:p", namespaces=NS)
        if "".join(paragraph.xpath(".//w:t/text()", namespaces=NS)).strip() == "目录"
    )
    assert toc_title.find("w:pPr/w:pStyle", NS).get(qn("w:val")) == "TOCTitle"
    assert toc_title.find("w:pPr/w:jc", NS).get(qn("w:val")) == "center"
    title_fonts = toc_title.find("w:r/w:rPr/w:rFonts", NS)
    assert title_fonts.get(qn("w:eastAsia")) == "黑体"
    assert title_fonts.get(qn("w:ascii")) == "Times New Roman"
    assert toc_title.find("w:r/w:rPr/w:sz", NS).get(qn("w:val")) == "32"
    assert toc_title.find("w:r/w:rPr/w:b", NS) is None
    assert styles_root.xpath(
        './/w:style[@w:styleId="TOCTitle"]/w:rPr/w:b', namespaces=NS
    ) == []
    assert build_toc_format_contract(load_template("xizheng"))["levels"]["2"]["left_indent_chars"] == 2


def test_science_toc_styles_are_not_replaced_by_xizheng_values(tmp_path: Path) -> None:
    source = tmp_path / "science-toc-source.docx"
    target = tmp_path / "science-toc-output.docx"
    document = Document()
    for text in ("论文题目", "目录", "1 绪论", "1.1 研究背景", "1.1.1 研究目的"):
        document.add_paragraph(text)
    document.save(source)

    PaperService().format(source, target, "science_general")

    with ZipFile(target) as archive:
        styles_root = etree.fromstring(archive.read("word/styles.xml"))
    expected_fonts = {"TOC1": "黑体", "TOC2": "宋体", "TOC3": "宋体"}
    for style_id, east_asia in expected_fonts.items():
        style = styles_root.xpath(
            f'.//w:style[@w:styleId="{style_id}"]', namespaces=NS
        )[0]
        assert style.find("w:rPr/w:rFonts", NS).get(qn("w:eastAsia")) == east_asia
        assert style.find("w:rPr/w:rFonts", NS).get(qn("w:ascii")) == "Times New Roman"


@pytest.mark.parametrize(
    ("template_id", "heading_texts"),
    [
        ("science_general", ("1 绪论", "1.1 研究背景", "1.1.1 研究范围")),
        ("xizheng", ("第一章 绪论", "一、研究背景", "（一）研究范围")),
    ],
)
def test_toc_title_is_not_in_word_outline_but_headings_are(
    tmp_path: Path, template_id: str, heading_texts: tuple[str, ...]
) -> None:
    source = tmp_path / f"{template_id}-toc-source.docx"
    target = tmp_path / f"{template_id}-toc-output.docx"
    document = Document()
    document.add_paragraph("论文题目")
    document.add_paragraph("目录")
    for text in heading_texts:
        document.add_paragraph(text)
    document.add_paragraph("正文内容。")
    document.save(source)

    PaperService().format(source, target, template_id)

    with ZipFile(target) as archive:
        document_root = etree.fromstring(archive.read("word/document.xml"))

    toc_titles = [
        paragraph
        for paragraph in document_root.xpath(".//w:p", namespaces=NS)
        if "".join(paragraph.xpath(".//w:t/text()", namespaces=NS)).strip() == "目录"
    ]
    assert len(toc_titles) == 1
    assert toc_titles[0].find("w:pPr/w:outlineLvl", NS) is None

    expected_outlines = ["0", "1", "2"]
    for text, expected in zip(heading_texts, expected_outlines):
        paragraph = next(
            paragraph
            for paragraph in document_root.xpath(".//w:p", namespaces=NS)
            if "".join(paragraph.xpath(".//w:t/text()", namespaces=NS)).startswith(text)
        )
        outline = paragraph.find("w:pPr/w:outlineLvl", NS)
        assert outline is not None
        assert outline.get(qn("w:val")) == expected

    field_codes = "".join(document_root.xpath(".//w:instrText/text()", namespaces=NS))
    assert 'TOC \\o "1-3"' in field_codes


def test_paper_passthrough_drops_unowned_comment_markers(tmp_path: Path) -> None:
    source = tmp_path / "commented-paper.docx"
    target = tmp_path / "formatted-paper.docx"
    document = Document()
    document.add_paragraph("某大学本科毕业论文")
    commented = document.add_paragraph("论文题目")
    comment_start = OxmlElement("w:commentRangeStart")
    comment_start.set(qn("w:id"), "0")
    commented._p.insert(0, comment_start)
    comment_reference_run = commented.add_run()
    comment_reference = OxmlElement("w:commentReference")
    comment_reference.set(qn("w:id"), "0")
    comment_reference_run._r.append(comment_reference)
    comment_end = OxmlElement("w:commentRangeEnd")
    comment_end.set(qn("w:id"), "0")
    commented._p.append(comment_end)
    document.add_paragraph("目录")
    document.add_paragraph("第一章 示例")
    document.add_paragraph("这是正文。")
    document.save(source)

    PaperService().format(source, target, "xizheng")

    with ZipFile(target) as archive:
        output_xml = etree.fromstring(archive.read("word/document.xml"))

    assert not output_xml.xpath(
        ".//w:commentRangeStart | .//w:commentRangeEnd | .//w:commentReference",
        namespaces=NS,
    )


def test_xizheng_declares_complete_paper_flow() -> None:
    config = load_template("xizheng")
    layout = plan_layout(DocumentData(paragraphs=[]), config)

    assert [step.start_node for step in layout.steps] == [
        "学校名称",
        "独创性声明_标题",
        "中文摘要_标题",
        "英文摘要_标题",
        "目录_总标题",
        "一级标题",
        "结论_标题",
        "参考文献_标题",
        "附录_标题",
        "致谢_标题",
    ]
    assert [step.break_action.value for step in layout.steps] == [
        "无",
        "分节符_下一页",
        "分节符_下一页",
        "分节符_下一页",
        "分页符",
        "分节符_下一页",
        "分页符",
        "分页符",
        "分页符",
        "分页符",
    ]
    assert layout.steps[5].header_rule == "启用"


def test_xizheng_continuation_page_rules_do_not_restart_numbering() -> None:
    config = load_template("xizheng")

    plans = {rule.start_node: _page_number_rule(rule.page_number_rule) for rule in config.flow_rules}

    assert plans["中文摘要_标题"]["start"] == 1
    assert plans["中文摘要_标题"]["continue_previous"] is False
    assert plans["中文摘要_标题"]["format"] == "upperRoman"
    assert plans["英文摘要_标题"]["show"] is True
    assert plans["英文摘要_标题"]["continue_previous"] is True
    assert plans["英文摘要_标题"]["start"] is None
    assert plans["英文摘要_标题"]["format"] == "upperRoman"
    assert plans["目录_总标题"]["continue_previous"] is True
    assert plans["目录_总标题"]["format"] == "upperRoman"
    assert plans["一级标题"]["start"] == 1
    assert plans["一级标题"]["continue_previous"] is False
    assert plans["一级标题"]["format"] == "decimal"
    assert plans["结论_标题"]["continue_previous"] is True
    assert plans["参考文献_标题"]["continue_previous"] is True


def test_template_loader_keeps_flow_rules_sorted(tmp_path: Path) -> None:
    source = tmp_path / "template.json"
    source.write_text(
        '{"name":"测试","version":"1","flow_rules":['
        '{"order":2,"module":"正文","start_node":"正文","break_action":"无"},'
        '{"order":1,"module":"目录","start_node":"目录","break_action":"分页符"}],'
        '"style_rules":{"正文_段落":{}}}',
        encoding="utf-8",
    )

    config = load_template_config(source)

    assert [rule.order for rule in config.flow_rules] == [1, 2]


def test_paper_logs_redact_nested_text_and_paths(caplog) -> None:
    caplog.set_level(logging.INFO, logger="docx_tool.paper")

    log_event(
        "paper.test.redaction",
        title="论文标题不应进入日志",
        source_path=Path("C:/private/source.docx"),
        before={"text": "正文内容不应进入日志"},
        after={"text": "规范化后的正文不应进入日志"},
    )

    rendered = repr([record.paper_event for record in caplog.records if record.name == "docx_tool.paper"])
    assert "论文标题不应进入日志" not in rendered
    assert "正文内容不应进入日志" not in rendered
    assert "C:/private/source.docx" not in rendered
    assert "[REDACTED]" in rendered
