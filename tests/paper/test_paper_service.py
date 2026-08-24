from __future__ import annotations

from pathlib import Path

from docx import Document

from apps.paper import PaperNodeKind, PaperService
from apps.paper.core.models import DocumentData, ParagraphData
from apps.paper.templates import list_templates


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
