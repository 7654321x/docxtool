from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from docxtool.document.engine.typography import (
    apply_digit_latin_font,
    apply_superscript_split,
    apply_universal_superscript,
    fit_mixed_runs_to_grid,
    predict_universal_superscript_text,
    set_run_fonts,
)
from docxtool.document.style_config import StyleRule


def _run_fonts(run):
    """读取 run 字体 XML，返回 rFonts 元素用于断言。"""
    return run._element.get_or_add_rPr().find(qn("w:rFonts"))



def test_special_run_character_spacing_writer_preserves_legacy_policies() -> None:
    from docxtool.document.engine.typography import apply_run_character_spacing

    paragraph = Document().add_paragraph("压缩日期")
    run = paragraph.runs[0]
    rpr = run._element.get_or_add_rPr()
    old = OxmlElement("w:spacing")
    old.set(qn("w:val"), "-25")
    rpr.append(old)

    apply_run_character_spacing(run, -10, mode="tighten")
    assert [x.get(qn("w:val")) for x in rpr.findall(qn("w:spacing"))] == ["-25"]
    apply_run_character_spacing(run, -15, mode="replace")
    assert [x.get(qn("w:val")) for x in rpr.findall(qn("w:spacing"))] == ["-15"]
    apply_run_character_spacing(run, 0, mode="append")
    assert [x.get(qn("w:val")) for x in rpr.findall(qn("w:spacing"))] == ["-15", "0"]
    assert paragraph.text == "压缩日期"


def test_apply_run_style_sets_mixed_font_size_and_explicit_weight() -> None:
    from docxtool.document.engine.typography import apply_run_style

    run = Document().add_paragraph().add_run("标题ABC")
    apply_run_style(run, cn_font="楷体_GB2312", size_pt=16, bold=False, italic=True)
    fonts = _run_fonts(run)
    assert fonts.get(qn("w:eastAsia")) == "楷体_GB2312"
    assert fonts.get(qn("w:ascii")) == "楷体_GB2312"
    assert fonts.get(qn("w:hAnsi")) == "楷体_GB2312"
    assert fonts.get(qn("w:hint")) == "eastAsia"
    assert run.font.size == Pt(16)
    assert run.font.bold is False
    assert run.font.italic is True


def test_apply_run_style_none_preserves_source_direct_format() -> None:
    from docxtool.document.engine.typography import apply_run_style

    run = Document().add_paragraph().add_run("原稿")
    set_run_fonts(run, cn_font="黑体")
    run.font.size = Pt(12)
    run.font.bold = True
    run.font.italic = True
    run.font.superscript = True
    before_fonts = dict(_run_fonts(run).attrib)
    apply_run_style(run, cn_font=None, size_pt=None, bold=None, italic=None)
    assert _run_fonts(run).attrib == before_fonts
    assert run.font.size == Pt(12)
    assert run.font.bold is True
    assert run.font.italic is True
    assert run.font.superscript is True
    apply_run_style(run, bold=False, italic=False)
    assert run.font.bold is False
    assert run.font.italic is False
    assert run.font.superscript is True


def test_apply_run_style_uses_caller_font_callback_without_changing_other_properties() -> None:
    from docxtool.document.engine.typography import apply_run_style

    run = Document().add_paragraph().add_run("片段")
    calls = []

    def write_fonts(target, *, cn_font, en_font):
        calls.append((target is run, cn_font, en_font))
        set_run_fonts(target, cn_font=cn_font, en_font=en_font)

    apply_run_style(run, cn_font="仿宋_GB2312", size_pt=14, font_writer=write_fonts)
    assert calls == [(True, "仿宋_GB2312", "Times New Roman")]
    assert run.font.size == Pt(14)
    assert run.font.bold is None
    assert run.font.italic is None


def test_apply_run_style_can_explicitly_clear_direct_weight_and_slant() -> None:
    from docxtool.document.engine.typography import apply_run_style

    run = Document().add_paragraph().add_run("保留字体与上标")
    run.font.bold = True
    run.font.italic = True
    run.font.superscript = True
    apply_run_style(run, clear_bold=True, clear_italic=True)
    assert run.font.bold is None
    assert run.font.italic is None
    assert run.font.superscript is True


def test_individual_run_writers_keep_unrelated_format_and_superscript() -> None:
    from docxtool.document.engine.typography import (
        apply_font_size, apply_font_slant, apply_font_weight,
    )

    run = Document().add_paragraph().add_run("正文")
    run.font.superscript = True
    apply_font_size(run, 15.5)
    assert run.font.bold is None and run.font.italic is None
    apply_font_weight(run, True)
    apply_font_slant(run, False)
    assert run.font.size == Pt(15.5)
    assert run.font.bold is True and run.font.italic is False
    apply_font_weight(run, None)
    assert run.font.bold is True
    apply_font_weight(run, None, clear=True)
    assert run.font.bold is None
    assert run.font.superscript is True


def test_set_run_fonts_uses_style_font_until_latin_split() -> None:
    """基础 run 字体应先统一跟随段落样式。"""
    document = Document()
    run = document.add_paragraph().add_run("测试ABC")

    set_run_fonts(run, cn_font="黑体", en_font="Times New Roman")

    fonts = _run_fonts(run)
    assert fonts.get(qn("w:eastAsia")) == "黑体"
    assert fonts.get(qn("w:ascii")) == "黑体"
    assert fonts.get(qn("w:hAnsi")) == "黑体"
    assert fonts.get(qn("w:hint")) == "eastAsia"


def test_apply_superscript_split_converts_bracket_markers() -> None:
    """上标拆分应把 [n]/〔n〕 拆成上标 run，并统一为 [n]。"""
    document = Document()
    paragraph = document.add_paragraph("正文[1]继续〔2〕")

    apply_superscript_split(paragraph)

    assert paragraph.text == "正文[1]继续[2]"
    superscripts = [run.text for run in paragraph.runs if run.font.superscript]
    assert superscripts == ["[1]", "[2]"]


def test_references_cross_run_edges_but_never_manual_breaks_or_bookmarks():
    p = Document().add_paragraph()
    for value in ("原文[", "1", "2]后文〔", "3〕", "[4\n5]", "[", "6]"):
        p.add_run(value)
    p.runs[-1]._r.addprevious(OxmlElement("w:bookmarkStart"))
    before = p.text
    apply_superscript_split(p, preserve_text=True)
    apply_universal_superscript(p)
    assert p.text == before
    assert [r.text for r in p.runs if r.font.superscript] == ["[12]", "〔3〕"]
    assert len(p._p.xpath("./w:r/w:br")) == len(p._p.xpath("./w:bookmarkStart")) == 1


def test_apply_superscript_split_preserves_direct_chinese_font() -> None:
    """拆分脚注标记时不得丢失正文 run 的中文字体。"""
    document = Document()
    paragraph = document.add_paragraph("正文[1]继续")
    set_run_fonts(paragraph.runs[0], cn_font="仿宋_GB2312")

    apply_superscript_split(paragraph)

    fonts = _run_fonts(paragraph.runs[0])
    assert fonts.get(qn("w:eastAsia")) == "仿宋_GB2312"
    assert paragraph.text == "正文[1]继续"


def test_superscript_split_does_not_emit_run_or_paragraph_keep_next() -> None:
    document = Document()
    paragraph = document.add_paragraph("正文[1]继续〔1〕")
    set_run_fonts(paragraph.runs[0], cn_font="仿宋_GB2312")
    paragraph.runs[0].font.size = Pt(16)
    apply_superscript_split(paragraph)
    assert paragraph.text == "正文[1]继续[1]"
    assert [run.text for run in paragraph.runs if run.font.superscript] == ["[1]", "[1]"]
    assert not paragraph._p.findall(".//" + qn("w:keepNext"))
    for run in paragraph.runs:
        assert run.font.size == Pt(16)
        assert _run_fonts(run).get(qn("w:eastAsia")) == "仿宋_GB2312"
        if run.font.superscript:
            assert run.font.name == "Times New Roman"


def test_apply_digit_latin_font_splits_digits_and_letters_only() -> None:
    """数字和拉丁字母应拆成独立 run 并使用 Times New Roman。"""
    document = Document()
    paragraph = document.add_paragraph("第2026年ABC测试")

    apply_digit_latin_font(paragraph)

    texts = [run.text for run in paragraph.runs]
    assert texts == ["第", "2026", "年", "ABC", "测试"]
    latin_runs = [run for run in paragraph.runs if run.text in {"2026", "ABC"}]
    assert all(_run_fonts(run).get(qn("w:ascii")) == "Times New Roman" for run in latin_runs)


def test_apply_digit_latin_font_uses_independent_digit_and_letter_rules() -> None:
    document = Document()
    paragraph = document.add_paragraph("第2026年ABC测试")
    paragraph.runs[0].font.size = Pt(16)
    digit_rule = StyleRule.default_for_row(6)
    digit_rule.font = "Arial"
    digit_rule.font_size_pt = 10
    digit_rule.font_size_explicit = True
    letter_rule = StyleRule.default_for_row(7)
    letter_rule.font = "Courier New"
    letter_rule.font_size_pt = 12
    letter_rule.font_size_explicit = True

    apply_digit_latin_font(paragraph, digit_rule, letter_rule)

    digit_run = next(run for run in paragraph.runs if run.text == "2026")
    letter_run = next(run for run in paragraph.runs if run.text == "ABC")
    assert _run_fonts(digit_run).get(qn("w:ascii")) == "Arial"
    assert digit_run.font.size == Pt(10)
    assert _run_fonts(letter_run).get(qn("w:ascii")) == "Courier New"
    assert letter_run.font.size == Pt(12)


def test_optional_digit_and_letter_size_preserves_source_run_size() -> None:
    document = Document()
    paragraph = document.add_paragraph("2026ABC")
    paragraph.runs[0].font.size = Pt(15)
    digit_rule = StyleRule.default_for_row(6)
    letter_rule = StyleRule.default_for_row(7)
    assert digit_rule.font_size_explicit is False
    assert letter_rule.font_size_explicit is False

    apply_digit_latin_font(paragraph, digit_rule, letter_rule)

    assert [run.font.size for run in paragraph.runs] == [Pt(15), Pt(15)]


def test_apply_digit_latin_font_keeps_punctuation_on_the_chinese_style_font() -> None:
    """中西文拆分后，标点跟随段落样式，数字和字母仍使用西文字体。"""
    document = Document()
    paragraph = document.add_paragraph("“正文”——……·1.标题（2）ABC")
    set_run_fonts(paragraph.runs[0], cn_font="仿宋_GB2312")

    apply_digit_latin_font(paragraph)

    latin_runs = [run for run in paragraph.runs if run.text in {"1", "2", "ABC"}]
    punctuation_runs = [run for run in paragraph.runs if run.text not in {"1", "2", "ABC"}]
    assert all(_run_fonts(run).get(qn("w:hint")) == "default" for run in latin_runs)
    assert all(_run_fonts(run).get(qn("w:ascii")) == "Times New Roman" for run in latin_runs)
    assert all(_run_fonts(run).get(qn("w:hint")) == "eastAsia" for run in punctuation_runs)
    assert all(_run_fonts(run).get(qn("w:eastAsia")) == "仿宋_GB2312" for run in punctuation_runs)
    assert all(_run_fonts(run).get(qn("w:ascii")) == "仿宋_GB2312" for run in punctuation_runs)
    assert all(_run_fonts(run).get(qn("w:hAnsi")) == "仿宋_GB2312" for run in punctuation_runs)


def test_apply_digit_latin_font_normalizes_punctuation_only_run() -> None:
    """不含数字和字母的标点 run 也必须沿用当前东亚字体。"""
    document = Document()
    paragraph = document.add_paragraph("《正文》：，。")
    set_run_fonts(paragraph.runs[0], cn_font="仿宋_GB2312")

    apply_digit_latin_font(paragraph)

    fonts = _run_fonts(paragraph.runs[0])
    assert fonts.get(qn("w:eastAsia")) == "仿宋_GB2312"
    assert fonts.get(qn("w:ascii")) == "仿宋_GB2312"
    assert fonts.get(qn("w:hAnsi")) == "仿宋_GB2312"
    assert fonts.get(qn("w:hint")) == "eastAsia"


def test_apply_digit_latin_font_skips_paragraph_with_line_break() -> None:
    """含软换行的 run 应跳过拆分，避免破坏换行结构。"""
    document = Document()
    paragraph = document.add_paragraph()
    run = paragraph.add_run("第2026年")
    run._element.append(OxmlElement("w:br"))

    apply_digit_latin_font(paragraph)

    assert len(paragraph.runs) == 1
    assert paragraph.runs[0].text == "第2026年\n"


def test_export_preserves_manual_break_nodes_between_mixed_text():
    p = Document().add_paragraph()
    p.style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "仿宋")
    run = p.add_run("甲A2.1%\n乙-3")
    page = OxmlElement("w:br")
    page.set(qn("w:type"), "page")
    run._r.append(page)
    before = p._p.xpath("./w:r/w:br")
    apply_digit_latin_font(p, inherit_symbols=True, isolate_break_text=True)
    assert p._p.xpath("./w:r/w:br") == before
    assert p.text == "甲A2.1%\n乙-3"
    assert [r.font.name for r in p.runs for c in r.text if c in "A2.1%-3"] == [
        "Times New Roman", "Times New Roman", "仿宋", "Times New Roman", "仿宋", "仿宋", "Times New Roman",
    ]


def test_apply_universal_superscript_formats_existing_superscript_run() -> None:
    """已有纯数字上标应格式化为 [n]，并设置三号 Times New Roman。"""
    document = Document()
    run = document.add_paragraph().add_run("3")
    run.font.superscript = True

    apply_universal_superscript(document.paragraphs[0])

    assert run.text == "[3]"
    assert run.font.name == "Times New Roman"
    assert run.font.size == Pt(16)
    assert _run_fonts(run).get(qn("w:hint")) == "default"


def test_superscript_rule_controls_font_and_size() -> None:
    document = Document()
    run = document.add_paragraph().add_run("8")
    run.font.superscript = True
    rule = StyleRule.default_for_row(9)
    rule.font = "Arial"
    rule.font_size_pt = 12

    apply_universal_superscript(document.paragraphs[0], rule)

    assert run.text == "[8]"
    assert run.font.name == "Arial"
    assert run.font.size == Pt(12)


def test_predict_universal_superscript_text_matches_actual_normalization() -> None:
    document = Document()
    paragraph = document.add_paragraph()
    paragraph.add_run("正文")
    superscript = paragraph.add_run("12")
    superscript.font.superscript = True
    paragraph.add_run("继续")
    non_numeric = paragraph.add_run("a")
    non_numeric.font.superscript = True

    predicted = predict_universal_superscript_text(paragraph)
    apply_universal_superscript(paragraph)

    assert predicted == "正文[12]继续a"
    assert paragraph.text == predicted


def test_mixed_grid_spacing_is_idempotent_and_preserves_controls_and_other_formats():
    document = Document()
    paragraph = document.add_paragraph()
    run = paragraph.add_run("中文\t继续\n正文")
    set_run_fonts(run, cn_font="楷体_GB2312")
    run.font.size = Pt(16)
    run.bold = True
    drawing = OxmlElement("w:drawing")
    run._r.append(drawing)
    original_text = paragraph.text
    fit_mixed_runs_to_grid(paragraph, 16 - 842 / 4096, 16)
    once = paragraph._p.xml
    fit_mixed_runs_to_grid(paragraph, 16 - 842 / 4096, 16)
    assert paragraph._p.xml == once
    assert paragraph.text == original_text
    assert run.font.size == Pt(16)
    assert run.bold is True
    assert _run_fonts(run).get(qn("w:eastAsia")) == "楷体_GB2312"
    assert run._r.find(qn("w:drawing")) is drawing
    assert len(run._r.findall(qn("w:br"))) == 1
    assert len(run._r.findall(qn("w:tab"))) == 1
    assert run._r.rPr.find(qn("w:spacing")).get(qn("w:val")) == "-5"


def test_mixed_grid_spacing_excludes_explicit_nongrid_and_custom_runs():
    document = Document()
    paragraph = document.add_paragraph()
    for tag, value in [("snapToGrid", "0"), ("w", "90"), ("vertAlign", "superscript")]:
        run = paragraph.add_run("正文")
        set_run_fonts(run, cn_font="仿宋_GB2312")
        run.font.size = Pt(16)
        setting = OxmlElement("w:" + tag)
        setting.set(qn("w:val"), value)
        run._r.get_or_add_rPr().append(setting)
    ascii_run = paragraph.add_run("AIGC 200")
    set_run_fonts(ascii_run, cn_font="仿宋_GB2312")
    ascii_run.font.size = Pt(16)
    before = paragraph._p.xml
    fit_mixed_runs_to_grid(paragraph, 16 - 842 / 4096, 16)
    assert paragraph._p.xml == before
