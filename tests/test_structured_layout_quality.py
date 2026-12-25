from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from docx import Document
from docx.oxml.ns import qn

from docxtool.document.configuration.validation import load_default_format_config, load_rules_and_settings
from docxtool.document.engine import export_doc
from docxtool.document.importer import DocxImporter, DocumentData, ParagraphData, ParagraphFeatures
from docxtool.document.normalization.render_effects import prepare_render_effects
from docxtool.document.style_config import PageSettings, StyleRule
from docxtool.security.docx_integrity import validate_docx_integrity

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}


def _rules() -> list[StyleRule]:
    return [StyleRule.default_for_row(index) for index in range(24)]


def _document_xml(path: Path) -> ET.Element:
    with zipfile.ZipFile(path) as archive:
        return ET.fromstring(archive.read("word/document.xml"))


def _styles_xml(path: Path) -> ET.Element:
    with zipfile.ZipFile(path) as archive:
        return ET.fromstring(archive.read("word/styles.xml"))


def _footer_xmls(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as archive:
        return [
            archive.read(name).decode("utf-8")
            for name in archive.namelist()
            if name.startswith("word/footer") and name.endswith(".xml")
        ]


def _paragraphs(root: ET.Element) -> list[ET.Element]:
    return root.findall(".//w:body/w:p", NS)


def _pstyle(paragraph: ET.Element) -> str:
    p_style = paragraph.find("w:pPr/w:pStyle", NS)
    return p_style.get(qn("w:val")) if p_style is not None else ""


def _cm_twips(value: str | None) -> float:
    return int(value or 0) / 567


def _text(paragraph: ET.Element) -> str:
    return "".join(element.text or "" for element in paragraph.findall(".//w:t", NS))


def _run_text_and_bold(paragraph: ET.Element) -> list[tuple[str, bool]]:
    result = []
    for run in paragraph.findall("w:r", NS):
        text = "".join(element.text or "" for element in run.findall("w:t", NS))
        bold = run.find("w:rPr/w:b", NS)
        bold_value = bold.get(qn("w:val")) if bold is not None else None
        result.append((text, bold is not None and bold_value not in {"0", "false", "False"}))
    return result


def _run_east_asia_font(paragraph: ET.Element, text: str) -> str | None:
    for run in paragraph.findall("w:r", NS):
        run_text = "".join(element.text or "" for element in run.findall("w:t", NS))
        if run_text == text:
            fonts = run.find("w:rPr/w:rFonts", NS)
            return fonts.get(qn("w:eastAsia")) if fonts is not None else None
    return None


def _run_fonts_by_text(paragraph: ET.Element) -> dict[str, ET.Element]:
    result = {}
    for run in paragraph.findall("w:r", NS):
        run_text = "".join(element.text or "" for element in run.findall("w:t", NS))
        fonts = run.find("w:rPr/w:rFonts", NS)
        if run_text and fonts is not None:
            result[run_text] = fonts
    return result


def _spacing_after_lines(paragraph: ET.Element) -> str | None:
    spacing = paragraph.find("w:pPr/w:spacing", NS)
    return spacing.get(qn("w:afterLines")) if spacing is not None else None


def _style(root: ET.Element, style_id: str) -> ET.Element:
    for style in root.findall("w:style", NS):
        if style.get(qn("w:styleId")) == style_id:
            return style
    raise AssertionError(f"missing style {style_id}")


def _export_sample(output: Path) -> None:
    data = DocumentData(
        paragraphs=[
            ParagraphData("主标题", "title", "主标题", ParagraphFeatures()),
            ParagraphData("一级标题", "heading1", "一、一级标题", ParagraphFeatures()),
            ParagraphData("正文内容", "body", "正文内容", ParagraphFeatures()),
            ParagraphData("责任单位：区政府\n责任单位：商务局", "responsibility_line", "责 任 单 位：区政府\n责任单位：商务局", ParagraphFeatures(), meta={"colon_bold": True}),
            ParagraphData("附件：测试材料", "attachment_note", "附件：测试材料", ParagraphFeatures()),
            ParagraphData("附件 1", "attachment_page_mark", "附件 1", ParagraphFeatures()),
            ParagraphData("附件标题", "attachment_title", "附件标题", ParagraphFeatures()),
            ParagraphData("附件正文", "attachment_body", "附件正文", ParagraphFeatures()),
        ],
        filepath="generated.docx",
    )
    export_doc(data, _rules(), PageSettings(), str(output))


def test_exported_nonempty_paragraphs_have_structural_pstyle_and_no_numpr(tmp_path: Path) -> None:
    output = tmp_path / "structured.docx"
    _export_sample(output)

    assert validate_docx_integrity(output).ok is True
    root = _document_xml(output)
    paragraphs = [paragraph for paragraph in _paragraphs(root) if _text(paragraph).strip()]

    assert paragraphs
    assert all(_pstyle(paragraph).startswith("DCT-") for paragraph in paragraphs)
    assert root.findall(".//w:numPr", NS) == []
    assert _pstyle(paragraphs[1]) == "DCT-Heading1"
    assert _pstyle(paragraphs[2]) == "DCT-Body"


def test_front_date_line_uses_bold_kaiti_gb2312(tmp_path: Path) -> None:
    output = tmp_path / "front-date.docx"
    date_text = "（2026年8月24日在会议上）"
    data = DocumentData(
        paragraphs=[
            ParagraphData(date_text, "date_line", date_text, ParagraphFeatures()),
        ],
        filepath="generated.docx",
    )

    export_doc(data, _rules(), PageSettings(), str(output))
    assert validate_docx_integrity(output).ok is True
    paragraph = _paragraphs(_document_xml(output))[0]
    visible_runs = [run for run in paragraph.findall("w:r", NS) if _text(run)]

    assert _pstyle(paragraph) == "DCT-Date"
    assert _text(paragraph) == date_text
    assert {
        run.find("w:rPr/w:rFonts", NS).get(qn("w:eastAsia"))
        for run in visible_runs
    } == {"楷体_GB2312"}
    assert all(bold for text, bold in _run_text_and_bold(paragraph) if text)


def test_heading_body_responsibility_and_attachment_styles_are_applied(tmp_path: Path) -> None:
    output = tmp_path / "structured.docx"
    _export_sample(output)
    doc_root = _document_xml(output)
    style_root = _styles_xml(output)

    heading = next(paragraph for paragraph in _paragraphs(doc_root) if _text(paragraph) == "一级标题")
    assert heading.find("w:pPr/w:keepNext", NS) is None
    assert heading.find("w:pPr/w:keepLines", NS) is None

    body_style = _style(style_root, "DCT-Body")
    body_indent = body_style.find("w:pPr/w:ind", NS)
    assert body_indent.get(qn("w:firstLineChars")) == "200"

    responsibility = next(paragraph for paragraph in _paragraphs(doc_root) if "责任单位" in _text(paragraph))
    assert _pstyle(responsibility) == "DCT-Responsibility"
    assert _text(responsibility).startswith("责任单位：区政府")
    assert responsibility.find("w:pPr/w:jc", NS).get(qn("w:val")) == "left"
    assert responsibility.find("w:pPr/w:jc", NS).get(qn("w:val")) not in {"both", "distribute"}
    responsibility_indent = responsibility.find("w:pPr/w:ind", NS)
    assert responsibility_indent.get(qn("w:leftChars")) == "200"
    assert responsibility_indent.get(qn("w:firstLineChars")) == "0"
    assert responsibility.findall(".//w:br", NS)

    style_by_text = {_text(paragraph): _pstyle(paragraph) for paragraph in _paragraphs(doc_root)}
    assert style_by_text["附件 1"] == "DCT-AttachmentMark"
    assert style_by_text["附件标题"] == "DCT-AttachmentTitle"
    assert style_by_text["附件正文"] == "DCT-AttachmentBody"
    attachment_title = next(
        paragraph for paragraph in _paragraphs(doc_root) if _text(paragraph) == "附件标题"
    )
    title_spacing = attachment_title.find("w:pPr/w:spacing", NS)
    assert title_spacing.get(qn("w:beforeLines")) == "100"
    assert title_spacing.get(qn("w:afterLines")) == "100"
    attachment_title_style = _style(style_root, "DCT-AttachmentTitle")
    style_spacing = attachment_title_style.find("w:pPr/w:spacing", NS)
    assert style_spacing.get(qn("w:beforeLines")) == "100"
    assert style_spacing.get(qn("w:afterLines")) == "100"
    paragraph_texts = [_text(paragraph) for paragraph in _paragraphs(doc_root)]
    title_index = paragraph_texts.index("附件标题")
    assert paragraph_texts[title_index + 1] == "附件正文"
    for text in ("附件 1", "附件标题"):
        paragraph = next(paragraph for paragraph in _paragraphs(doc_root) if _text(paragraph) == text)
        assert paragraph.find("w:pPr/w:keepNext", NS) is not None
        assert paragraph.find("w:pPr/w:keepLines", NS) is not None


def test_structural_styles_have_heading_outline_levels(tmp_path: Path) -> None:
    output = tmp_path / "structured.docx"
    _export_sample(output)
    style_root = _styles_xml(output)

    for index, style_id in enumerate(("DCT-Heading1", "DCT-Heading2", "DCT-Heading3", "DCT-Heading4")):
        outline = _style(style_root, style_id).find("w:pPr/w:outlineLvl", NS)
        assert outline.get(qn("w:val")) == str(index)


def test_wps_builtin_profile_assigns_gallery_styles_without_changing_special_styles(
    tmp_path: Path,
) -> None:
    output = tmp_path / "wps-gallery.docx"
    rules = _rules()
    rules[1].font = "黑体"
    rules[1].font_size_pt = 18
    rules[1].bold = True
    rules[5].font = "宋体"
    rules[5].font_size_pt = 14
    data = DocumentData(
        paragraphs=[
            ParagraphData("主标题", "title", "主标题", ParagraphFeatures()),
            ParagraphData("一级标题", "heading1", "一级标题", ParagraphFeatures()),
            ParagraphData("二级标题", "heading2", "二级标题", ParagraphFeatures()),
            ParagraphData("三级标题", "heading3", "三级标题", ParagraphFeatures()),
            ParagraphData("四级标题", "heading4", "四级标题", ParagraphFeatures()),
            ParagraphData("正文内容", "body", "正文内容", ParagraphFeatures()),
            ParagraphData(
                "附件：测试材料",
                "attachment_note",
                "附件：测试材料",
                ParagraphFeatures(),
            ),
        ],
        filepath="generated.docx",
    )

    export_doc(
        data,
        rules,
        PageSettings(),
        str(output),
        page_number_enabled=False,
        style_profile="wps_builtin",
    )

    document_root = _document_xml(output)
    style_root = _styles_xml(output)
    style_by_text = {
        _text(paragraph): _pstyle(paragraph)
        for paragraph in _paragraphs(document_root)
        if _text(paragraph)
    }
    assert style_by_text == {
        "主标题": "DCT-Title",
        "一级标题": "Heading1",
        "二级标题": "Heading2",
        "三级标题": "Heading3",
        "四级标题": "Heading4",
        "正文内容": "Normal",
        "附件：测试材料": "DCT-AttachmentNote",
    }

    normal = _style(style_root, "Normal")
    assert normal.find("w:qFormat", NS) is not None
    assert normal.find("w:rPr/w:rFonts", NS).get(qn("w:eastAsia")) == "宋体"
    assert normal.find("w:rPr/w:sz", NS).get(qn("w:val")) == "28"
    heading1 = _style(style_root, "Heading1")
    assert heading1.find("w:qFormat", NS) is not None
    assert heading1.find("w:rPr/w:rFonts", NS).get(qn("w:eastAsia")) == "黑体"
    assert heading1.find("w:rPr/w:sz", NS).get(qn("w:val")) == "36"
    assert heading1.find("w:rPr/w:b", NS).get(qn("w:val")) == "1"


def test_page_margins_and_clean_footer_page_field(tmp_path: Path) -> None:
    output = tmp_path / "structured.docx"
    _export_sample(output)

    sect = _document_xml(output).find(".//w:body/w:sectPr", NS)
    margins = sect.find("w:pgMar", NS)
    assert abs(_cm_twips(margins.get(qn("w:top"))) - 3.7) < 0.01
    assert abs(_cm_twips(margins.get(qn("w:bottom"))) - 3.5) < 0.01
    assert abs(_cm_twips(margins.get(qn("w:left"))) - 2.8) < 0.01
    assert abs(_cm_twips(margins.get(qn("w:right"))) - 2.6) < 0.01

    footer_xmls = _footer_xmls(output)
    assert len(footer_xmls) == 3
    for footer_xml in footer_xmls:
        # DrawingML/WPS Choice and VML Fallback each carry one PAGE field.
        assert footer_xml.count("PAGE") == 2
        assert "NUMPAGES" not in footer_xml
        assert footer_xml.count("AlternateContent") == 2
        assert footer_xml.count("txbxContent") == 4
        assert "textbox" in footer_xml


def test_document_grid_char_space_uses_ooxml_4096_point_units(tmp_path: Path) -> None:
    output = tmp_path / "grid.docx"
    _export_sample(output)
    grid = _document_xml(output).find(".//w:body/w:sectPr/w:docGrid", NS)

    assert grid is not None
    assert grid.get(qn("w:charsPerLine")) == "28"
    assert int(grid.get(qn("w:charSpace"))) == -842


def test_import_export_keeps_input_sha256_unchanged(tmp_path: Path) -> None:
    source = tmp_path / "source.docx"
    output = tmp_path / "output.docx"
    document = Document()
    document.add_paragraph("一、一级标题")
    document.add_paragraph("正文内容")
    document.add_paragraph("责 任 单 位：区政府")
    document.save(source)
    before = hashlib.sha256(source.read_bytes()).hexdigest()

    data = DocxImporter().load(str(source), _rules(), strict_preservation=False)
    export_doc(data, _rules(), PageSettings(), str(output))

    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    assert validate_docx_integrity(output).ok is True
    grid = _document_xml(output).find(".//w:body/w:sectPr/w:docGrid", NS)
    assert grid is not None
    assert grid.get(qn("w:charsPerLine")) == "28"
    assert int(grid.get(qn("w:charSpace"))) == -842


def test_responsibility_line_normalizes_quotes_and_repeated_labels(tmp_path: Path) -> None:
    source = tmp_path / "source.docx"
    output = tmp_path / "output.docx"
    document = Document()
    document.add_paragraph("总题目")
    document.add_paragraph("一、一级标题")
    document.add_paragraph("正文内容正文内容正文内容。")
    document.add_paragraph("“责任单位：区政府责任单位：商务局”")
    document.save(source)

    data = DocxImporter().load(str(source), _rules(), strict_preservation=False)
    responsibility = next(paragraph for paragraph in data.paragraphs if paragraph.type_id == "responsibility_line")
    assert responsibility.text == "责任单位：区政府\n责任单位：商务局"

    export_doc(data, _rules(), PageSettings(), str(output))
    root = _document_xml(output)
    output_responsibility = next(paragraph for paragraph in _paragraphs(root) if "责任单位" in _text(paragraph))
    assert _pstyle(output_responsibility) == "DCT-Responsibility"
    assert output_responsibility.findall(".//w:br", NS)


def test_heading4_does_not_insert_blank_paragraph_after_it(tmp_path: Path) -> None:
    output = tmp_path / "output.docx"
    data = DocumentData(
        paragraphs=[
            ParagraphData("一级标题", "heading1", "一、一级标题", ParagraphFeatures(), meta={"numbering": "一、"}),
            ParagraphData("二级标题", "heading2", "（一）二级标题", ParagraphFeatures(), meta={"numbering": "（一）"}),
            ParagraphData("三级标题", "heading3", "1.三级标题", ParagraphFeatures(), meta={"numbering": "1."}),
            ParagraphData("四级标题", "heading4", "（1）四级标题", ParagraphFeatures(), meta={"numbering": "（1）"}),
            ParagraphData("正文内容", "body", "正文内容", ParagraphFeatures()),
        ],
        filepath="generated.docx",
    )

    export_doc(data, _rules(), PageSettings(), str(output))
    texts = [_text(paragraph) for paragraph in _paragraphs(_document_xml(output))]

    assert "（1）四级标题" in texts
    heading_index = texts.index("（1）四级标题")
    assert texts[heading_index + 1] == "正文内容"


def test_heading3_and_heading4_numbering_punctuation_follows_heading_font(tmp_path: Path) -> None:
    output = tmp_path / "heading-numbering-fonts.docx"
    data = DocumentData(
        paragraphs=[
            ParagraphData(
                "三级标题",
                "heading3",
                "1.三级标题",
                ParagraphFeatures(),
                meta={"numbering": "1."},
            ),
            ParagraphData(
                "四级标题",
                "heading4",
                "（1）四级标题",
                ParagraphFeatures(),
                meta={"numbering": "（1）"},
            ),
        ],
        filepath="generated.docx",
    )

    export_doc(data, _rules(), PageSettings(), str(output))

    paragraphs = _paragraphs(_document_xml(output))
    heading3_fonts = _run_fonts_by_text(paragraphs[0])
    heading4_fonts = _run_fonts_by_text(paragraphs[1])
    assert heading3_fonts["1"].get(qn("w:hint")) == "default"
    assert heading3_fonts["1"].get(qn("w:ascii")) == "Times New Roman"
    assert heading3_fonts["."].get(qn("w:hint")) == "eastAsia"
    assert heading3_fonts["."].get(qn("w:eastAsia")) == _rules()[3].font
    assert heading4_fonts["1"].get(qn("w:hint")) == "default"
    assert heading4_fonts["1"].get(qn("w:ascii")) == "Times New Roman"
    for punctuation in ("（", "）"):
        assert heading4_fonts[punctuation].get(qn("w:hint")) == "eastAsia"
        assert heading4_fonts[punctuation].get(qn("w:eastAsia")) == _rules()[4].font
    assert validate_docx_integrity(output).ok is True


def test_heading2_title_runs_stay_bold_when_inline_body_is_split(tmp_path: Path) -> None:
    output = tmp_path / "output.docx"
    data = DocumentData(
        paragraphs=[
            ParagraphData(
                "强化理论武装，筑牢思想政治根基。坚持学习提升履职能力和服务水平。",
                "heading2",
                "（一）强化理论武装，筑牢思想政治根基。坚持学习提升履职能力和服务水平。",
                ParagraphFeatures(),
                meta={"numbering": "（一）"},
            ),
        ],
        filepath="generated.docx",
    )

    prepare_render_effects(data, strict_preservation=False)
    export_doc(data, _rules(), PageSettings(), str(output))
    paragraph = _paragraphs(_document_xml(output))[0]

    assert _pstyle(paragraph) == "DCT-Heading2"
    assert _run_text_and_bold(paragraph) == [
        ("（一）", True),
        ("强化理论武装，筑牢思想政治根基。", True),
        ("坚持学习提升履职能力和服务水平。", False),
    ]


def test_strict_heading2_inline_body_uses_body_font_after_period(tmp_path: Path) -> None:
    output = tmp_path / "strict-heading2-inline-body-font.docx"
    rules = _rules()
    rules[2].font = "楷体_GB2312"
    rules[5].font = "仿宋_GB2312"
    data = DocumentData(
        paragraphs=[
            ParagraphData(
                "（一）标题内容。这里是正文内容",
                "heading2",
                "（一）标题内容。这里是正文内容",
                ParagraphFeatures(),
            ),
        ],
        filepath="generated.docx",
        strict_preservation=True,
        processing_strategy="structural",
    )

    prepare_render_effects(data, strict_preservation=True)
    export_doc(data, rules, PageSettings(), str(output))
    paragraph = _paragraphs(_document_xml(output))[0]
    fonts = _run_fonts_by_text(paragraph)

    assert fonts["（一）标题内容。"].get(qn("w:eastAsia")) == "楷体_GB2312"
    assert fonts["这里是正文内容"].get(qn("w:eastAsia")) == "仿宋_GB2312"
    assert validate_docx_integrity(output).ok is True


def test_heading2_inline_body_resolves_final_period_after_numbering(
    tmp_path: Path,
) -> None:
    """编号已存在于段落文本时，句号后的正文不得继承标题样式。"""
    source = "（一）标题内容。这里是正文内容"
    for strict in (False, True):
        output = tmp_path / f"heading2-numbered-period-{strict}.docx"
        rules = _rules()
        rules[2].font = "楷体_GB2312"
        rules[5].font = "仿宋_GB2312"
        data = DocumentData(
            paragraphs=[
                ParagraphData(
                    source,
                    "heading2",
                    source,
                    ParagraphFeatures(),
                    meta={
                        "numbering": "（一）",
                        "numbering_correction": not strict,
                    },
                ),
            ],
            filepath="generated.docx",
            strict_preservation=strict,
            processing_strategy="structural",
        )

        prepare_render_effects(data, strict_preservation=strict)
        export_doc(data, rules, PageSettings(), str(output))
        paragraph = _paragraphs(_document_xml(output))[0]

        assert _text(paragraph) == source
        runs = _run_text_and_bold(paragraph)
        assert "".join(text for text, _ in runs) == source
        assert "".join(text for text, bold in runs if bold) == "（一）标题内容。"
        assert "".join(text for text, bold in runs if not bold) == "这里是正文内容"
        assert _run_east_asia_font(paragraph, "这里是正文内容") == "仿宋_GB2312"
        assert validate_docx_integrity(output).ok is True


def test_short_inline_heading2_body_uses_the_body_rule(tmp_path: Path) -> None:
    output = tmp_path / "output.docx"
    data = DocumentData(
        paragraphs=[
            ParagraphData(
                "标题。短正文测试",
                "heading2",
                "（一）标题。短正文测试",
                ParagraphFeatures(),
                meta={"numbering": "（一）"},
            ),
        ],
        filepath="generated.docx",
    )

    prepare_render_effects(data, strict_preservation=False)
    export_doc(data, _rules(), PageSettings(), str(output))
    paragraph = _paragraphs(_document_xml(output))[0]

    assert _run_text_and_bold(paragraph) == [
        ("（一）", True),
        ("标题。", True),
        ("短正文测试", False),
    ]
    assert _run_east_asia_font(paragraph, "短正文测试") == "仿宋_GB2312"


def test_heading_rules_respect_configured_boldness(tmp_path: Path) -> None:
    output = tmp_path / "output.docx"
    rules = _rules()
    rules[2].bold = False
    rules[3].bold = False
    data = DocumentData(
        paragraphs=[
            ParagraphData("二级标题", "heading2", "（一）二级标题", ParagraphFeatures(), meta={"numbering": "（一）"}),
            ParagraphData("三级标题", "heading3", "1.三级标题", ParagraphFeatures(), meta={"numbering": "1."}),
        ],
        filepath="generated.docx",
    )

    export_doc(data, rules, PageSettings(), str(output))
    paragraphs = _paragraphs(_document_xml(output))

    assert all(not bold for _text_value, bold in _run_text_and_bold(paragraphs[0]))
    assert all(not bold for _text_value, bold in _run_text_and_bold(paragraphs[1]))


@pytest.mark.parametrize("style_profile", ["docxtool", "wps_builtin"])
@pytest.mark.parametrize(("override", "expected"), [
    (None, "0"),
    ({}, "0"),
    ({"spacing_after": 0}, "0"),
    ({"spacing_after": 1}, "100"),
    ({"spacing_after": 1.5}, "150"),
    ({"spacing_after": 1, "spacing_after_follow_global": True}, "200"),
])
def test_heading3_followed_by_body_has_no_blank_gap_and_respects_spacing(
    tmp_path: Path, style_profile: str, override: dict | None, expected: str,
) -> None:
    output = tmp_path / "output.docx"
    config = None
    if override is not None:
        config = load_default_format_config()
        config["page"]["space_after_line"] = 2
        # A missing heading field is contextual zero, not implicit global spacing.
        row = config["styles"][3]
        row.pop("spacing_after", None)
        row.pop("spacing_after_follow_global", None)
        row.update(override)
    rules, settings, _ = load_rules_and_settings(config)
    data = DocumentData(
        paragraphs=[
            ParagraphData("测试测试", "heading3", "1.测试测试", ParagraphFeatures(), meta={"numbering": "1."}),
            ParagraphData("正文内容正文内容正文内容。", "body", "正文内容正文内容正文内容。", ParagraphFeatures()),
        ],
        filepath="generated.docx",
    )

    export_doc(data, rules, settings, str(output), style_profile=style_profile)
    paragraphs = _paragraphs(_document_xml(output))
    texts = [_text(paragraph) for paragraph in paragraphs]

    assert texts == ["1.测试测试", "正文内容正文内容正文内容。"]
    assert _spacing_after_lines(paragraphs[0]) == expected


def test_heading1_before_nested_heading_does_not_create_keep_chain(tmp_path: Path) -> None:
    output = tmp_path / "output.docx"
    data = DocumentData(
        paragraphs=[
            ParagraphData("一级标题", "heading1", "一、一级标题", ParagraphFeatures(), meta={"numbering": "一、"}),
            ParagraphData("二级标题", "heading2", "（一）二级标题", ParagraphFeatures(), meta={"numbering": "（一）"}),
            ParagraphData("正文内容", "body", "正文内容", ParagraphFeatures()),
        ],
        filepath="generated.docx",
    )

    export_doc(data, _rules(), PageSettings(), str(output))
    heading1 = _paragraphs(_document_xml(output))[0]

    assert heading1.find("w:pPr/w:keepNext", NS) is None
    assert heading1.find("w:pPr/w:keepLines", NS) is None


def test_heading1_before_body_does_not_require_same_page(tmp_path: Path) -> None:
    output = tmp_path / "output.docx"
    data = DocumentData(
        paragraphs=[
            ParagraphData("一级标题", "heading1", "一、一级标题", ParagraphFeatures(), meta={"numbering": "一、"}),
            ParagraphData("正文内容", "body", "正文内容", ParagraphFeatures()),
        ],
        filepath="generated.docx",
    )

    export_doc(data, _rules(), PageSettings(), str(output))
    heading1 = _paragraphs(_document_xml(output))[0]

    assert heading1.find("w:pPr/w:keepNext", NS) is None
    assert heading1.find("w:pPr/w:keepLines", NS) is None


def test_imported_heading3_heading4_and_responsibility_are_exported_without_blank_gap(tmp_path: Path) -> None:
    source = tmp_path / "source.docx"
    output = tmp_path / "output.docx"
    document = Document()
    for text in (
        "总题目",
        "一、一级标题",
        "（一）二级标题",
        "1.测试",
        "（1）测试",
        "正文内容正文内容正文内容。",
        "责任单位：区政府责任单位：商务局",
    ):
        document.add_paragraph(text)
    document.save(source)

    data = DocxImporter().load(str(source), _rules(), strict_preservation=False)
    type_by_original = {paragraph.original_text: paragraph.type_id for paragraph in data.paragraphs}

    assert type_by_original["1.测试"] == "heading3"
    assert type_by_original["（1）测试"] == "heading4"
    responsibility = next(paragraph for paragraph in data.paragraphs if paragraph.type_id == "responsibility_line")
    assert responsibility.text == "责任单位：区政府\n责任单位：商务局"

    export_doc(data, _rules(), PageSettings(), str(output))
    texts = [_text(paragraph) for paragraph in _paragraphs(_document_xml(output))]

    heading4_index = texts.index("（1）测试")
    assert texts[heading4_index + 1] == "正文内容正文内容正文内容。"
