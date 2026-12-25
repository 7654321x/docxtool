from __future__ import annotations

import logging
import os
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.oxml import OxmlElement
from lxml import etree
import pytest

from apps.paper import PaperNodeKind, PaperService
from apps.paper.core.models import DocumentData, ParagraphData
from apps.paper.engine.config_loader import load_template_config_from_mapping
from apps.paper.engine.docx_writer import build_toc_format_contract
from apps.paper.engine.docx_reader import read_docx
from apps.paper.errors import PaperDocumentError, PaperRenderError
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
    assert [item["template_id"] for item in templates] == ["xizheng", "science_general"]
    assert all(item["version"] for item in templates)
    assert {item["template_id"]: item["name"] for item in templates} == {
        "xizheng": "文科类通用格式",
        "science_general": "理工类通用格式",
    }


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


def test_paper_format_rejects_invalid_output_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "paper.docx"
    target = tmp_path / "paper-formatted.docx"
    _make_paper(source)

    def reject_output(_path: Path) -> None:
        raise ValueError("invalid package")

    monkeypatch.setattr("apps.paper.service.validate_docx_integrity", reject_output)

    with pytest.raises(PaperRenderError, match="PAPER_RENDER_FAILED"):
        PaperService().format(source, target, "science_general")
    assert not target.exists()


@pytest.mark.parametrize("phase", ["write", "verify", "publish"])
def test_paper_failed_rerender_preserves_previous_result(tmp_path, monkeypatch, phase):
    source, target = tmp_path / "source.docx", tmp_path / "previous.docx"
    _make_paper(source)
    Document().save(target)
    previous = target.read_bytes()

    def fail(*args):
        raise OSError("simulated failure")

    if phase == "write":
        monkeypatch.setattr("apps.paper.service.write_docx", fail)
    elif phase == "verify":
        monkeypatch.setattr("apps.paper.service.validate_docx_integrity", fail)
    else:
        original = Path.replace

        def refuse_publish(path, destination):
            if destination == target:
                fail()
            return original(path, destination)

        monkeypatch.setattr(Path, "replace", refuse_publish)
    with pytest.raises(PaperRenderError, match="PAPER_RENDER_FAILED"):
        PaperService().format(source, target, "science_general")
    assert target.read_bytes() == previous
    assert not list(tmp_path.glob(".paper-*"))


def test_paper_refuses_same_source_and_hard_link(tmp_path):
    source = tmp_path / "source.docx"
    _make_paper(source)
    with pytest.raises(PaperDocumentError, match="PAPER_OUTPUT_INVALID"):
        PaperService().format(source, source, "science_general")
    alias = tmp_path / "alias.docx"
    os.link(source, alias)
    with pytest.raises(PaperDocumentError, match="PAPER_OUTPUT_INVALID"):
        PaperService().format(source, alias, "science_general")
    assert alias.samefile(source)


def test_math_loss_detected_before_publication(tmp_path, monkeypatch, caplog):
    source, target = tmp_path / "source.docx", tmp_path / "previous.docx"
    _make_paper(source)
    doc = Document(source)
    equation = OxmlElement("m:oMath")
    run = OxmlElement("m:r")
    token = OxmlElement("m:t")
    token.text = "private-equation"
    run.append(token)
    equation.append(run)
    doc.paragraphs[5]._p.append(equation)
    doc.save(source)
    Document().save(target)
    previous = target.read_bytes()

    def drop_math(path, _config):
        Document().save(path)

    monkeypatch.setattr("apps.paper.service.apply_template_toc_styles", drop_math)
    with pytest.raises(PaperRenderError, match="PAPER_RENDER_FAILED"):
        PaperService().format(source, target, "science_general")
    assert target.read_bytes() == previous
    assert not list(tmp_path.glob(".paper-*"))
    event = next(
        r.paper_event for r in caplog.records
        if getattr(r, "paper_event", {}).get("event") == "paper.math.verify"
    )
    assert (event["source_math_count"], event["output_math_count"], event["result"]) == (1, 0, "FAIL")
    assert "private-equation" not in caplog.text


def test_paper_render_cleanup_failure_preserves_primary_error(tmp_path: Path, monkeypatch, caplog) -> None:
    source = tmp_path / "paper.docx"
    target = tmp_path / "paper-formatted.docx"
    _make_paper(source)

    def fail_render(_document, _layout, _config, output_path):
        Path(output_path).write_bytes(b"partial output")
        raise RuntimeError("private render failure")

    real_unlink = Path.unlink

    def fail_target_cleanup(path, *args, **kwargs):
        if path.parent == target.parent and path.name.startswith(".paper-"):
            raise PermissionError("private output path")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr("apps.paper.service.write_docx", fail_render)
    monkeypatch.setattr(Path, "unlink", fail_target_cleanup)

    with caplog.at_level(logging.DEBUG, logger="docx_tool.paper"):
        with pytest.raises(PaperRenderError) as raised:
            PaperService().format(source, target, "science_general")

    assert raised.value.code == "PAPER_RENDER_FAILED"
    assert not target.exists()
    assert [p.read_bytes() for p in tmp_path.glob(".paper-*")] == [b"partial output"]
    cleanup = next(
        record.paper_event for record in caplog.records
        if getattr(record, "paper_event", {}).get("event") == "paper.render.cleanup.failed"
    )
    assert cleanup["error_type"] == "PermissionError"
    assert "private render failure" not in caplog.text
    assert "private output path" not in caplog.text
    assert str(target) not in caplog.text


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


def test_custom_profile_toc_values_reach_the_host_format_contract() -> None:
    config_mapping = template_mapping("xizheng")
    config_mapping["style_rules"]["目录_一级标题"]["properties"]["font"] = "仿宋"
    config_mapping["style_rules"]["目录_二级标题"]["properties"]["font_size"] = "四号"
    config_mapping["style_rules"]["目录_三级标题"]["properties"]["left_indent"] = "6字符"
    config = load_template_config_from_mapping(config_mapping)

    contract = build_toc_format_contract(config)

    assert contract["levels"]["1"]["east_asia_font"] == "仿宋"
    assert contract["levels"]["2"]["font_size_pt"] == 14
    assert contract["levels"]["3"]["left_indent_chars"] == 6
    assert contract["levels"]["3"]["left_indent_pt"] == 72


@pytest.mark.parametrize("template_id", ["xizheng", "science_general"])
def test_builtin_toc_contract_resolves_zero_first_line_indent(template_id: str) -> None:
    contract = build_toc_format_contract(load_template(template_id))

    assert contract["levels"]["1"]["left_indent_chars"] in (None, 0)
    for level, expected_left in (("1", None), ("2", 2), ("3", 4)):
        resolved = contract["levels"][level]
        assert resolved["left_indent_chars"] in (
            expected_left,
            0 if expected_left is None else expected_left,
        )
        assert resolved["first_line_indent_chars"] == 0
        assert resolved["first_line_indent_pt"] == 0


def test_custom_toc_title_text_and_style_are_written_to_the_toc_title_style(
    tmp_path: Path,
) -> None:
    source = tmp_path / "custom-toc-title-source.docx"
    target = tmp_path / "custom-toc-title-output.docx"
    document = Document()
    document.add_paragraph("论文题目")
    document.add_paragraph("第一章 绪论")
    document.save(source)

    config_mapping = template_mapping("xizheng")
    config_mapping["style_rules"]["目录_总标题"]["text"] = "目 录"
    config_mapping["style_rules"]["目录_总标题"]["properties"]["font"] = "仿宋"
    config = load_template_config_from_mapping(config_mapping)

    PaperService().format(source, target, "xizheng", config=config)

    with ZipFile(target) as archive:
        document_root = etree.fromstring(archive.read("word/document.xml"))
    title = next(
        paragraph
        for paragraph in document_root.xpath(".//w:body/w:p", namespaces=NS)
        if "".join(paragraph.xpath(".//w:t/text()", namespaces=NS)).strip() == "目 录"
    )
    assert title.find("w:pPr/w:pStyle", NS).get("{" + W_NS + "}val") == "TOCTitle"
    assert title.find("w:r/w:rPr/w:rFonts", NS).get("{" + W_NS + "}eastAsia") == "仿宋"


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


def test_exact_paper_title_types_get_full_confidence_without_promoting_body_context() -> None:
    type_ids = (
        "introduction",
        "originality_statement",
        "authorization",
        "introduction_body",
        "originality_statement_body",
        "authorization_body",
    )
    document = DocumentData(
        paragraphs=[
            ParagraphData(id=type_id, text=type_id, type_id=type_id)
            for type_id in type_ids
        ]
    )

    nodes = PaperService._build_nodes(document)

    assert [(node.kind, node.type_id, node.confidence) for node in nodes] == [
        (PaperNodeKind.BODY, "introduction", 1.0),
        (PaperNodeKind.BODY, "originality_statement", 1.0),
        (PaperNodeKind.BODY, "authorization", 1.0),
        (PaperNodeKind.BODY, "introduction_body", 0.75),
        (PaperNodeKind.BODY, "originality_statement_body", 0.75),
        (PaperNodeKind.BODY, "authorization_body", 0.75),
    ]


def test_xizheng_template_details_expose_the_authoritative_paper_settings() -> None:
    details = template_details("xizheng")

    assert details["global_settings"]["page_size"] == "A4"
    assert not {
        "default_line_spacing",
        "default_space_before",
        "default_space_after",
    } & details["global_settings"].keys()
    assert details["global_settings"]["margin_top"] == "3.5cm"
    assert details["global_settings"]["header"]["even_odd"] is True
    assert details["style_rules"]["正文_段落"]["properties"]["font_size"] == "小四"
    assert details["style_rules"]["参考文献_条目"]["extra"]["hanging_indent"] == "2.2字符"
    body_rule = next(rule for rule in details["flow_rules"] if rule["start_node"] == "一级标题")
    assert body_rule["alternate_start_nodes"] == ["引言_标题"]
    assert details["heading_rules"][2]["toc_level"] == 3


def test_builtin_template_contract_matches_calibrated_spec() -> None:
    expected = {
        "xizheng": {"footer_distance": "2cm", "heading2_font_size": "小三", "heading1_alignment": "居中"},
        "science_general": {
            "footer_distance": "1.75cm",
            "heading2_font_size": "小三",
            "heading1_alignment": "居中",
        },
    }

    for template_id, values in expected.items():
        details = template_details(template_id)
        settings = details["global_settings"]
        assert {
            key: settings[key]
            for key in (
                "page_size",
                "orientation",
                "margin_top",
                "margin_bottom",
                "margin_left",
                "margin_right",
                "header_distance",
                "footer_distance",
                "page_number_font",
                "page_number_font_size",
                "page_number_alignment",
            )
        } == {
            "page_size": "A4",
            "orientation": "纵向",
            "margin_top": "3.5cm",
            "margin_bottom": "2.5cm",
            "margin_left": "2.5cm",
            "margin_right": "2.5cm",
            "header_distance": "2.5cm",
            "footer_distance": values["footer_distance"],
            "page_number_font": "Times New Roman",
            "page_number_font_size": "小五",
            "page_number_alignment": "居中",
        }
        style_rules = details["style_rules"]
        assert style_rules["正文_段落"]["properties"]["font_size"] == "小四"
        assert style_rules["一级标题"]["properties"]["font_size"] == "三号"
        assert style_rules["一级标题"]["properties"]["alignment"] == values["heading1_alignment"]
        assert style_rules["二级标题"]["properties"]["font_size"] == values["heading2_font_size"]
        assert style_rules["三级标题"]["properties"]["font_size"] == "四号"
        assert style_rules["四级标题"]["properties"]["font"] == "Times New Roman"
        assert style_rules["脚注"]["properties"]["font_size"] == "小五"
        assert [rule["start_node"] for rule in details["flow_rules"]] == [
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
