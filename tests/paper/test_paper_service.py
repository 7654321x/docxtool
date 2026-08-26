from __future__ import annotations

from pathlib import Path
from zipfile import ZipFile

from docx import Document
from lxml import etree
import pytest

from apps.paper import PaperNodeKind, PaperService
from apps.paper.core.models import DocumentData, ParagraphData
from apps.paper.engine.config_loader import load_template_config_from_mapping
from apps.paper.engine.docx_reader import read_docx
from apps.paper.errors import PaperRenderError
from apps.paper.profile_store import PaperProfileStore
from apps.paper.templates import list_templates, load_template, template_details, template_mapping


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}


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


def test_xizheng_header_uses_school_style_evidence_after_cover_title(tmp_path: Path) -> None:
    source = tmp_path / "cover-order.docx"
    target = tmp_path / "cover-order-formatted.docx"
    document = Document()
    for text in (
        "本科毕业论文",
        "西南政法大学",
        "论文题目：结构证据",
        "摘 要",
        "这是摘要正文。",
        "第一章 正文",
        "正文内容。",
    ):
        document.add_paragraph(text)
    document.save(source)

    config = load_template("xizheng")
    read_document = read_docx(source, config)
    school_nodes = [
        paragraph
        for paragraph in read_document.paragraphs
        if paragraph.meta.get("style_node") == "学校名称"
    ]
    assert [paragraph.text for paragraph in school_nodes] == ["西南政法大学"]

    PaperService().format(source, target, "xizheng")

    with ZipFile(target) as archive:
        header_text = "\n".join(
            "".join(
                etree.fromstring(archive.read(name)).xpath(
                    ".//w:t/text()", namespaces=NS
                )
            )
            for name in archive.namelist()
            if name.startswith("word/header")
        )
    assert "西南政法大学" in header_text
    assert "本科毕业论文" not in header_text


def test_custom_profile_format_value_reaches_output_ooxml(tmp_path: Path) -> None:
    source = tmp_path / "profile-input.docx"
    target = tmp_path / "profile-output.docx"
    document = Document()
    document.add_paragraph("第一章 研究背景")
    document.add_paragraph("正文内容。")
    document.save(source)

    config_mapping = template_mapping("xizheng")
    config_mapping["style_rules"]["正文_段落"]["properties"]["line_spacing"] = 2.0
    saved = PaperProfileStore(tmp_path / "profiles.db").create(
        "paper-user", "行距回归", config_mapping
    )
    config = load_template_config_from_mapping(saved["format_config"])

    PaperService().format(source, target, "xizheng", config=config)

    with ZipFile(target) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    body_paragraph = next(
        paragraph
        for paragraph in root.xpath(".//w:p", namespaces=NS)
        if "正文内容。" in "".join(paragraph.xpath(".//w:t/text()", namespaces=NS))
    )
    spacing = body_paragraph.find("w:pPr/w:spacing", NS)
    assert spacing is not None
    assert spacing.get("{" + W_NS + "}line") == "480"
    assert spacing.get("{" + W_NS + "}lineRule") == "auto"


@pytest.mark.parametrize(
    ("key", "value"),
    [("page_size", "B5"), ("orientation", "斜向"), ("margin_top", "2字符"), ("margin_top", 2)],
)
def test_invalid_page_settings_fail_before_silent_engine_downgrade(
    tmp_path: Path, key: str, value: object
) -> None:
    source = tmp_path / "invalid-page-input.docx"
    target = tmp_path / "invalid-page-output.docx"
    Document().save(source)

    config_mapping = template_mapping("xizheng")
    config_mapping["global_settings"][key] = value
    config = load_template_config_from_mapping(config_mapping)

    with pytest.raises(PaperRenderError, match="PAPER_RENDER_FAILED"):
        PaperService().format(source, target, "xizheng", config=config)
    assert not target.exists()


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
    assert not {
        "default_line_spacing",
        "default_space_before",
        "default_space_after",
    } & details["global_settings"].keys()
    assert details["global_settings"]["margin_top"] == "2.54cm"
    assert details["global_settings"]["header"]["even_odd"] is True
    assert details["style_rules"]["正文_段落"]["properties"]["font_size"] == "小四"
    assert details["style_rules"]["参考文献_条目"]["extra"]["hanging_indent"] == "22.1磅"
    assert any(rule["start_node"] == "一级标题" for rule in details["flow_rules"])
    assert details["heading_rules"][2]["toc_level"] == 3
