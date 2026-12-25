"""Mixed heading/body layout regressions, independent of private DOCX samples."""

from copy import deepcopy

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from docxtool.document.engine import export_doc
from docxtool.document.importer import DocumentData, ParagraphData, ParagraphFeatures
from docxtool.document.normalization.render_effects import prepare_render_effects
from docxtool.document.style_config import PageSettings, StyleRule
from docxtool.document.models.document import FormatScope


def _mixed(text, delimiter="。"):
    return ParagraphData(
        text, "heading2", text, ParagraphFeatures(),
        meta={f"numbered_heading2_{'period' if delimiter == '。' else 'colon'}_inline_body": True},
    )


def _export(tmp_path, paragraphs, *, strict=True, profile="wps_docxtool", settings=None, rules=None, doc_mode="", body_sect_pr=None):
    data = DocumentData(
        paragraphs=paragraphs,
        filepath="synthetic.docx",
        processing_strategy="strict" if strict else "structural",
        strict_preservation=strict,
        doc_mode=doc_mode,
    )
    data.body_sectPr = body_sect_pr
    prepare_render_effects(data, strict_preservation=strict)
    output = tmp_path / "out.docx"
    export_doc(
        data, rules or [StyleRule.default_for_row(i) for i in range(24)],
        settings or PageSettings(), str(output), style_profile=profile,
    )
    return Document(output)


def _spacing(run):
    props = run._r.rPr
    return [] if props is None else [int(item.get(qn("w:val"))) for item in props.findall(qn("w:spacing"))]


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("profile", ["docxtool", "wps_docxtool"])
@pytest.mark.parametrize("delimiter", ["。", "："])
def test_mixed_body_uses_body_alignment_and_fits_actual_grid(tmp_path, strict, profile, delimiter):
    text = f"（一）合作工作持续推进{delimiter}围绕数据分析、AIGC等方向开展交流，累计安排11名学生参加实践。"
    result = _export(tmp_path, [_mixed(text, delimiter)], strict=strict, profile=profile)
    paragraph = result.paragraphs[0]

    assert len(result.paragraphs) == 1
    assert paragraph.text == text
    assert paragraph.style.style_id == "DCT-Heading2"
    assert paragraph.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
    assert paragraph._p.pPr.ind.get(qn("w:firstLineChars")) == "200"
    assert paragraph._p.pPr.spacing.get(qn("w:line")) == "560"
    assert paragraph._p.pPr.find(qn("w:snapToGrid")).get(qn("w:val")) == "1"
    assert result.sections[0]._sectPr.find(qn("w:docGrid")).get(qn("w:charSpace")) == "-842"
    cursor = 0
    for run in paragraph.runs:
        if not run.text:
            continue
        cursor += len(run.text)
        is_heading = cursor <= text.index(delimiter) + 1
        fonts = run._r.rPr.rFonts
        assert run.font.size.pt == 16
        assert run.bold is is_heading
        assert fonts.get(qn("w:eastAsia")) == ("楷体_GB2312" if is_heading else "仿宋_GB2312")
        if run.text in {"AIGC", "11"}:
            assert fonts.get(qn("w:ascii")) == "Times New Roman"
            assert _spacing(run) == [0]
        else:
            assert _spacing(run) == [-5]


def test_standalone_heading_and_ordinary_body_are_not_condensed(tmp_path):
    paragraphs = [
        ParagraphData("（一）独立标题", "heading2", "（一）独立标题", ParagraphFeatures()),
        ParagraphData("普通正文保持自己的排版规则。", "body", "普通正文保持自己的排版规则。", ParagraphFeatures()),
    ]
    result = _export(tmp_path, paragraphs)
    assert [p.text for p in result.paragraphs] == [p.text for p in paragraphs]
    assert result.paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.LEFT
    assert result.paragraphs[1].alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
    assert all(not _spacing(run) or _spacing(run) == [0] for p in result.paragraphs for run in p.runs)


@pytest.mark.parametrize("settings,mode", [(PageSettings(chars_per_line=0), ""), (PageSettings(lines_per_page=0), ""), (PageSettings(), "SCHEME")])
def test_no_grid_does_not_apply_fixed_condensation(tmp_path, settings, mode):
    result = _export(tmp_path, [_mixed("（一）工作安排。正文文字不应被强制压缩。")], settings=settings, doc_mode=mode)
    assert all(not _spacing(run) or _spacing(run) == [0] for run in result.paragraphs[0].runs)


def test_mixed_body_respects_custom_alignment_and_font_sizes(tmp_path):
    rules = [StyleRule.default_for_row(i) for i in range(24)]
    rules[5].alignment = "右对齐"
    rules[2].font_size_pt = 18
    rules[5].font_size_pt = 14
    result = _export(tmp_path, [_mixed("（一）工作安排。正文使用自定义字号和对齐。")], rules=rules)
    paragraph = result.paragraphs[0]
    assert paragraph.alignment == WD_ALIGN_PARAGRAPH.RIGHT
    assert [run.font.size.pt for run in paragraph.runs if run.text] == [18, 14]
    assert all(_spacing(run) == [0] for run in paragraph.runs if run.text)


def test_grid_pitch_comes_from_each_final_section(tmp_path):
    first = _mixed("（一）纵向工作安排。这里是纵向分节中的正文内容。")
    first.meta["sectPr"] = OxmlElement("w:sectPr")
    second = _mixed("（二）横向工作安排。这里是横向分节中的正文内容。")
    landscape = OxmlElement("w:sectPr")
    size = OxmlElement("w:pgSz")
    size.set(qn("w:w"), "16840")
    size.set(qn("w:h"), "11907")
    size.set(qn("w:orient"), "landscape")
    landscape.append(size)
    result = _export(tmp_path, [first, second], body_sect_pr=deepcopy(landscape))
    assert len(result.sections) == 2
    assert all(_spacing(run) == [-5] for run in result.paragraphs[0].runs if run.text)
    # Wider section: preserve natural widths rather than expanding to fill a cell.
    assert all(_spacing(run) == [0] for run in result.paragraphs[1].runs if run.text)


def test_nondefault_character_count_does_not_reuse_sample_spacing(tmp_path):
    result = _export(tmp_path, [_mixed("（一）网格工作安排。这里是按三十字配置输出的正文。")], settings=PageSettings(chars_per_line=30))
    assert all(_spacing(run) == [-26] for run in result.paragraphs[0].runs if run.text)


def test_preserve_layout_does_not_receive_mixed_grid_correction(tmp_path):
    item = _mixed("（一）固定栏位。这里保留原有布局方式。")
    item.meta["layout_policy"] = "preserve_layout"
    result = _export(tmp_path, [item])
    assert result.paragraphs[0].text == item.text
    assert result.paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.LEFT
    assert all(_spacing(run) == [0] for run in result.paragraphs[0].runs if run.text)


def test_local_scope_preserves_source_grid_and_unselected_paragraph(tmp_path):
    source = Document()
    selected = source.add_paragraph("（一）工作安排。正文文字只调整本段格式。")
    untouched = source.add_paragraph("未选中正文维持原样。")
    untouched.runs[0].bold = True
    grid = source.sections[0]._sectPr.find(qn("w:docGrid"))
    grid.set(qn("w:type"), "linesAndChars")
    grid.set(qn("w:charSpace"), "19638")
    item = _mixed(selected.text)
    item.features.source_physical_paragraph_index = 0
    data = DocumentData(
        paragraphs=[item], filepath="synthetic.docx", strict_preservation=True,
        processing_strategy="strict", body_sectPr=deepcopy(source.sections[0]._sectPr),
        format_scope=FormatScope("selection", frozenset({0})),
        source_body_blocks=[
            ("paragraph", index, paragraph, ParagraphFeatures())
            for index, paragraph in enumerate(source.paragraphs)
        ],
    )
    prepare_render_effects(data, strict_preservation=True)
    output = tmp_path / "local.docx"
    export_doc(data, [StyleRule.default_for_row(i) for i in range(24)], PageSettings(), str(output), style_profile="wps_docxtool")
    result = Document(output)
    assert result.sections[0]._sectPr.xml == source.sections[0]._sectPr.xml
    # The existing preservation owner isolates source Normal under a copied
    # style ID. Apart from that required reference, the source XML is intact.
    preserved = result.paragraphs[1]
    assert preserved.style.style_id.startswith("DCT-Preserved-Normal-")
    expected = deepcopy(untouched._p)
    expected.get_or_add_pPr().get_or_add_pStyle().val = preserved.style.style_id
    assert etree.tostring(preserved._p, method="c14n", exclusive=True) == etree.tostring(
        expected, method="c14n", exclusive=True,
    )
    assert result.paragraphs[0].text == item.text
    assert result.paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
    assert all(_spacing(run) == [0] for run in result.paragraphs[0].runs if run.text)


def test_repeated_export_keeps_content_and_does_not_accumulate_spacing(tmp_path):
    paragraphs = [_mixed("（一）工作安排。较长的正文包含AIGC和200等内容，重复导出应保持一致。")]
    before = deepcopy(paragraphs)
    first = _export(tmp_path, paragraphs)
    second = _export(tmp_path, paragraphs)
    assert first.paragraphs[0]._p.xml == second.paragraphs[0]._p.xml
    assert [p.text for p in paragraphs] == [p.text for p in before]
    assert paragraphs[0].features == before[0].features


def test_body_inline_lead_uses_the_same_grid_correction(tmp_path):
    text = "统筹推进重点工作。这里是首句强调后的正常正文内容。"
    item = ParagraphData(text, "body", text, ParagraphFeatures(), meta={"inline_lead_bold": True})
    result = _export(tmp_path, [item])
    assert result.paragraphs[0].text == text
    assert result.paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
    assert all(_spacing(run) == [-5] for run in result.paragraphs[0].runs if run.text)


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
def test_lead_and_special_emphasis_form_a_union(tmp_path, strict, enabled):
    parts = ("统筹推进重点工作。", "后面的文字保持常规。", "一是加强协调。", "正文继续保持常规。")
    text = "".join(parts)
    item = ParagraphData(text, "body", text, ParagraphFeatures(),
                         meta={"inline_lead_bold": True, "numbered_bold": True})
    data = DocumentData(paragraphs=[item], filepath="synthetic.docx", strict_preservation=strict,
                        processing_strategy="strict" if strict else "structural")
    prepare_render_effects(data, strict_preservation=strict)
    out = tmp_path / "combined.docx"
    export_doc(data, [StyleRule.default_for_row(i) for i in range(24)], PageSettings(), str(out),
               numbered_bold_enabled=enabled)
    p, = Document(out).paragraphs
    assert p.text == text
    assert [r.bold for r in p.runs for _ in r.text] == [
        bold for part, bold in zip(parts, (True, False, enabled, False)) for _ in part
    ]


@pytest.mark.parametrize("change", ["match", "pitch", "margin", "count", "kind", "ambiguous"])
def test_retained_section_requires_proven_character_pitch(change):
    from docxtool.document.engine.sections import NativePageSettings, fit_mixed_body_paragraphs_to_grid
    from docxtool.document.engine.typography import set_run_fonts
    from docx.shared import Pt

    doc = Document()
    p = doc.add_paragraph("混排正文")
    run = p.runs[0]
    set_run_fonts(run)
    run.font.size = Pt(16)
    section = doc.sections[0]._sectPr
    section.find(qn("w:pgSz")).set(qn("w:w"), "11905")
    margins = section.find(qn("w:pgMar"))
    margins.set(qn("w:left"), "1500")
    margins.set(qn("w:right"), "bad" if change == "margin" else "1560")
    grid = section.find(qn("w:docGrid"))
    grid.set(qn("w:type"), "lines" if change == "kind" else "linesAndChars")
    grid.set(qn("w:charSpace"), "-841" if change == "pitch" else "-842")
    if change == "count":
        grid.set(qn("w:charsPerLine"), "29")
    if change == "ambiguous":
        section.append(deepcopy(grid))
    fit_mixed_body_paragraphs_to_grid(doc, {p._p}, settings=NativePageSettings(chars_per_line=28), retained=True)
    assert _spacing(run) == ([-5] if change == "match" else [])


def test_symbol_font_can_come_from_the_native_style_without_changing_digits():
    from docxtool.document.engine.typography import apply_digit_latin_font

    doc = Document()
    p = doc.add_paragraph()
    p.style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "仿宋")
    p.add_run("占比+")
    p.add_run("A20%")
    p.add_run("!").font.superscript = True
    apply_digit_latin_font(p, inherit_symbols=True)
    assert p.text == "占比+A20%!"
    assert [r.font.name for r in p.runs for _ in r.text] == (
        ["仿宋"] * 3 + ["Times New Roman"] * 3 + ["仿宋", None]
    )

@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("delimiter", ["。", "："])
@pytest.mark.parametrize("enabled", [False, True])
def test_mixed_body_special_emphasis_respects_switch(tmp_path, strict, delimiter, enabled):
    heading = f"（一）加强服务保障{delimiter}"
    body = "一是完善机制。后续正文保持普通。二是强化协同。第一要务继续推进。正文 一要加强管理。"
    text = heading + body
    data = DocumentData(paragraphs=[_mixed(text, delimiter)], filepath="synthetic.docx",
                        strict_preservation=strict,
                        processing_strategy="strict" if strict else "structural")
    prepare_render_effects(data, strict_preservation=strict)
    rules = [StyleRule.default_for_row(i) for i in range(24)]
    out = tmp_path / "mixed-emphasis.docx"
    export_doc(data, rules, PageSettings(), str(out), numbered_bold_enabled=enabled)
    document = Document(out)
    assert len(document.paragraphs) == 1
    paragraph = document.paragraphs[0]
    assert paragraph.text == text
    actual = [(run.bold, run._r.rPr.rFonts.get(qn("w:eastAsia")))
              for run in paragraph.runs for _ in run.text]
    expected = [rules[2].bold] * len(heading) + [rules[5].bold] * len(body)
    for lead in ("一是完善机制。", "二是强化协同。"):
        start = text.index(lead)
        expected[start:start + len(lead)] = [enabled] * len(lead)
    assert [bold for bold, _ in actual] == expected
    assert [font for _, font in actual] == [rules[2].font] * len(heading) + [rules[5].font] * len(body)


@pytest.mark.parametrize("kind", ["指定行和字符网格", "只指定字符网格"])
def test_native_grid_uses_final_normal_size_for_the_delta_and_the_run(tmp_path, kind):
    from docxtool.document.engine.sections import NativePageSettings

    rules = [StyleRule.default_for_row(i) for i in range(24)]
    rules[5].font_size_pt = 18
    settings = NativePageSettings.from_profile(PageSettings(grid_alignment=kind), rules)
    result = _export(tmp_path, [_mixed("（一）工作安排。正文使用自定义字号和对齐。")],
                     profile="wps_builtin", rules=rules, settings=settings)
    assert result.sections[0]._sectPr.xpath("./w:docGrid/@w:charSpace") == ["-9034"]
    assert [(run.font.size.pt, _spacing(run)) for run in result.paragraphs[0].runs if run.text] == [
        (16, [0]), (18, [-45]),
    ]
