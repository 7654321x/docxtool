from __future__ import annotations

import logging
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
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
        PaperNodeKind.TITLE,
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
    ]
    assert all(step.break_action.value == "分节符_下一页" for step in layout.steps)


def test_xizheng_continuation_page_rules_do_not_restart_numbering() -> None:
    config = load_template("xizheng")

    plans = {rule.start_node: _page_number_rule(rule.page_number_rule) for rule in config.flow_rules}

    assert plans["中文摘要_标题"]["start"] == 1
    assert plans["中文摘要_标题"]["continue_previous"] is False
    assert plans["英文摘要_标题"]["continue_previous"] is True
    assert plans["英文摘要_标题"]["start"] is None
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
