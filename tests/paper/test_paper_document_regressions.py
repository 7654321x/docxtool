from __future__ import annotations

import logging
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.oxml import OxmlElement
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from lxml import etree

from apps.paper import PaperNodeKind, PaperService
from apps.paper.core.models import DocumentData, ParagraphData
from apps.paper.engine.classifier import classify_document
from apps.paper.engine.config_loader import load_template_config
from apps.paper.engine.docx_reader import read_docx
from apps.paper.engine.layout_planner import plan_layout
from apps.paper.engine.docx_writer import _page_number_rule
from apps.paper.infra.logging_utils import log_event
from apps.paper.templates import load_template


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}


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
        assert margins.get(qn("w:top")) == "1440"
        assert margins.get(qn("w:bottom")) == "1440"
        assert margins.get(qn("w:left")) == "1800"
        assert margins.get(qn("w:right")) == "1800"

    heading1 = paragraph_with_prefix("第一章")
    heading1_spacing = paragraph_property(heading1, "spacing")
    assert heading1_spacing is not None
    assert heading1_spacing.get(qn("w:before")) == "120"
    assert heading1_spacing.get(qn("w:after")) == "120"
    assert heading1_spacing.get(qn("w:beforeLines")) is None
    assert heading1_spacing.get(qn("w:afterLines")) is None
    assert paragraph_property(heading1, "jc").get(qn("w:val")) == "center"
    assert run_property(heading1, "sz").get(qn("w:val")) == "32"

    assert paragraph_property(paragraph_with_prefix("一、"), "ind").get(qn("w:firstLine")) == "560"
    heading3 = paragraph_with_prefix("（一）")
    assert paragraph_property(heading3, "ind").get(qn("w:firstLine")) == "480"
    assert paragraph_property(heading3, "outlineLvl").get(qn("w:val")) == "2"
    assert paragraph_property(paragraph_with_prefix("1. "), "ind").get(qn("w:firstLine")) == "480"

    references = paragraph_with_prefix("参考文献")
    reference_spacing = paragraph_property(references, "spacing")
    assert reference_spacing is not None
    assert reference_spacing.get(qn("w:before")) == "489"
    assert reference_spacing.get(qn("w:after")) == "489"
    reference_entries = document_root.xpath(".//w:p[w:pPr/w:numPr]", namespaces=NS)
    assert len(reference_entries) == 1
    reference_entry = reference_entries[0]
    reference_indent = paragraph_property(reference_entry, "ind")
    assert reference_indent is not None
    assert reference_indent.get(qn("w:left")) == "442"
    assert reference_indent.get(qn("w:hanging")) == "442"
    assert run_property(reference_entry, "sz").get(qn("w:val")) == "21"

    field_codes = "".join(document_root.xpath(".//w:instrText/text()", namespaces=NS))
    assert 'TOC \\o "1-3"' in field_codes
    for style_id in ("TOC1", "TOC2", "TOC3"):
        style = styles_root.xpath(f'.//w:style[@w:styleId="{style_id}"]', namespaces=NS)[0]
        size = style.find("w:rPr/w:sz", NS)
        assert size is not None
        assert size.get(qn("w:val")) == "22"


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
        "目录_总标题",
        "中文摘要_标题",
        "英文摘要_标题",
        "一级标题",
        "结论_标题",
        "参考文献_标题",
        "附录_标题",
        "致谢_标题",
        "后记_标题",
    ]
    assert [step.break_action.value for step in layout.steps] == [
        "分页符",
        "分页符",
        "分页符",
        "分节符_下一页",
        "分页符",
        "分页符",
        "分页符",
        "分页符",
        "分页符",
    ]
    assert layout.steps[3].header_rule == "启用"


def test_xizheng_continuation_page_rules_do_not_restart_numbering() -> None:
    config = load_template("xizheng")

    plans = {rule.start_node: _page_number_rule(rule.page_number_rule) for rule in config.flow_rules}

    assert plans["中文摘要_标题"]["start"] is None
    assert plans["中文摘要_标题"]["continue_previous"] is False
    assert plans["中文摘要_标题"]["format"] is None
    assert plans["英文摘要_标题"]["show"] is False
    assert plans["英文摘要_标题"]["continue_previous"] is False
    assert plans["英文摘要_标题"]["start"] is None
    assert plans["英文摘要_标题"]["format"] is None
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
