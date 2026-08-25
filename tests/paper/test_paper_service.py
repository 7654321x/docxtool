from __future__ import annotations

from pathlib import Path

from docx import Document

from apps.paper import PaperNodeKind, PaperService
from apps.paper.core.models import DocumentData, ParagraphData
from apps.paper.templates import list_templates, template_details


def _make_paper(path: Path) -> None:
    document = Document()
    for text in (
        "某某大学本科毕业论文",
        "摘 要",
        "本文研究一个示例问题。",
        "关键词：示例；排版",
        "第一章 绪论",
        "这是正文。",
        "一、研究背景",
        "这是第二段正文。",
        "参考文献",
        "[1] 示例文献。",
    ):
        document.add_paragraph(text)
    document.save(path)


def test_builtin_paper_templates_are_discoverable() -> None:
    templates = list_templates()
    assert {item["template_id"] for item in templates} == {"xizheng", "science_general"}
    assert all(item["version"] for item in templates)


def test_paper_analysis_uses_independent_structure(tmp_path: Path) -> None:
    source = tmp_path / "paper.docx"
    _make_paper(source)

    analysis = PaperService().analyze(source, "xizheng")

    assert analysis.paragraph_count == 10
    assert any(node.kind is PaperNodeKind.ABSTRACT for node in analysis.nodes)
    assert any(node.kind is PaperNodeKind.HEADING and node.level == 1 for node in analysis.nodes)
    assert any(node.kind is PaperNodeKind.REFERENCES for node in analysis.nodes)
    assert [node.paragraph_index for node in analysis.nodes] == list(range(10))


def test_paper_format_writes_a_valid_docx(tmp_path: Path) -> None:
    source = tmp_path / "paper.docx"
    target = tmp_path / "paper-formatted.docx"
    _make_paper(source)

    result = PaperService().format(source, target, "science_general")

    assert result["output_path"] == target.resolve()
    assert target.is_file()
    output = Document(target)
    visible_text = "\n".join(paragraph.text for paragraph in output.paragraphs)
    assert "第一章 绪论" in visible_text or "第1章 绪论" in visible_text
    assert "参考文献" in visible_text
    assert result["paragraph_count"] >= 10


def test_unknown_paragraph_types_remain_visible_as_unknown() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(id="p1", text="未分类内容", type_id="mystery"),
        ]
    )

    nodes = PaperService._build_nodes(document)
    warnings = PaperService._structure_warnings(nodes, document)

    assert nodes[0].kind is PaperNodeKind.UNKNOWN
    assert nodes[0].confidence == 0.0
    assert "PAPER_UNKNOWN_CONTENT_PRESENT" in warnings


def test_conclusion_is_not_projected_to_paper_title() -> None:
    document = DocumentData(
        paragraphs=[ParagraphData(id="p1", text="结语", type_id="conclusion")]
    )

    nodes = PaperService._build_nodes(document)

    assert nodes[0].kind is PaperNodeKind.CONCLUSION
    assert nodes[0].kind is not PaperNodeKind.TITLE


def test_table_node_does_not_get_a_fallback_host_binding_anchor() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(
                id="tbl1",
                text="表格内容",
                type_id="table_body",
                meta={"block_type": "table", "source_paragraph_index": None},
            ),
            ParagraphData(
                id="p2",
                text="普通正文",
                type_id="body",
                meta={"source_paragraph_index": 2},
            ),
        ]
    )

    nodes = PaperService._build_nodes(document)

    assert nodes[0].paragraph_index == 0
    assert nodes[0].source_paragraph_index is None
    assert nodes[1].source_paragraph_index == 2


def test_xizheng_template_details_expose_the_authoritative_paper_settings() -> None:
    details = template_details("xizheng")

    assert details["global_settings"]["page_size"] == "A4"
    assert details["global_settings"]["margin_top"] == "2.54cm"
    assert details["global_settings"]["header"]["even_odd"] is True
    assert details["style_rules"]["正文_段落"]["properties"]["font_size"] == "小四"
    assert details["style_rules"]["参考文献_条目"]["extra"]["hanging_indent"] == "22.1磅"
    assert any(rule["start_node"] == "一级标题" for rule in details["flow_rules"])
    assert details["heading_rules"][2]["toc_level"] == 3
