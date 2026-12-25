from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from docxtool.document.engine.paragraph_format import (
    apply_first_line_indent_chars,
    apply_left_indent_chars,
    apply_right_indent,
    apply_rule_paragraph_format,
    apply_style,
    set_para_spacing,
    set_widow_control,
)
from docxtool.document.style_config import StyleRule


def _paragraph_properties(paragraph):
    return paragraph._element.get_or_add_pPr()


def test_apply_style_sets_body_snap_and_rule_format_owns_indents() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("正文")
    rule = StyleRule.default_for_row(5)

    apply_style(paragraph, rule)
    apply_rule_paragraph_format(paragraph, rule, 560)

    properties = _paragraph_properties(paragraph)
    snap = properties.find(qn("w:snapToGrid"))
    indent = properties.find(qn("w:ind"))
    assert snap is not None and snap.get(qn("w:val")) == "1"
    assert indent is not None
    assert indent.get(qn("w:firstLineChars")) == "200"
    assert indent.get(qn("w:leftChars")) == "0"
    assert indent.get(qn("w:rightChars")) == "0"
    assert paragraph.runs[0].font.size.pt == 16




def test_apply_style_keeps_source_bold_italic_when_rule_bold_unspecified() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("保留原稿字符格式")
    run = paragraph.runs[0]
    run.font.bold = True
    run.font.italic = True
    rule = StyleRule.default_for_row(5)
    rule.font = "楷体_GB2312"
    rule.font_size_pt = 14
    rule.bold = None
    apply_style(paragraph, rule)
    assert run.font.bold is True
    assert run.font.italic is True
    assert run.font.size.pt == 14
    fonts = run._element.get_or_add_rPr().find(qn("w:rFonts"))
    assert fonts.get(qn("w:eastAsia")) == "楷体_GB2312"

def test_apply_style_sets_heading_snap_and_widow_control_off() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("标题")
    rule = StyleRule.default_for_row(1)

    apply_style(paragraph, rule)

    properties = _paragraph_properties(paragraph)
    snap = properties.find(qn("w:snapToGrid"))
    widow = properties.find(qn("w:widowControl"))
    assert snap is not None and snap.get(qn("w:val")) == "0"
    assert widow is not None and widow.get(qn("w:val")) == "0"


def test_indent_helpers_preserve_independent_indent_axes() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("测试")

    apply_left_indent_chars(paragraph, 5)
    apply_first_line_indent_chars(paragraph, 2)
    apply_right_indent(paragraph, 1)

    indent = _paragraph_properties(paragraph).find(qn("w:ind"))
    assert indent is not None
    assert indent.get(qn("w:firstLineChars")) == "200"
    assert indent.get(qn("w:leftChars")) == "500"
    assert indent.get(qn("w:rightChars")) == "100"
    assert qn("w:hangingChars") not in indent.attrib


def test_right_indent_does_not_change_alignment_or_other_indents() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("落款")
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT

    apply_first_line_indent_chars(paragraph, 2)
    apply_left_indent_chars(paragraph, 1)
    apply_right_indent(paragraph, 4)

    indent = _paragraph_properties(paragraph).find(qn("w:ind"))
    assert paragraph.alignment == WD_ALIGN_PARAGRAPH.LEFT
    assert indent is not None
    assert indent.get(qn("w:rightChars")) == "400"
    assert indent.get(qn("w:leftChars")) == "100"
    assert indent.get(qn("w:firstLineChars")) == "200"


def test_rule_paragraph_format_composes_first_left_and_right_indent_with_zero_pin() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("正文")
    rule = StyleRule.default_for_row(5)
    rule.first_line_indent = 2
    rule.left_indent = 1.5
    rule.right_indent = 1

    apply_rule_paragraph_format(paragraph, rule, 560)

    indent = _paragraph_properties(paragraph).find(qn("w:ind"))
    assert indent is not None
    assert indent.get(qn("w:firstLineChars")) == "200"
    assert indent.get(qn("w:leftChars")) == "150"
    assert indent.get(qn("w:rightChars")) == "100"

    rule.first_line_indent = 0
    rule.left_indent = 0
    rule.right_indent = 0
    apply_rule_paragraph_format(paragraph, rule, 560)
    assert indent.get(qn("w:firstLineChars")) == "0"
    assert indent.get(qn("w:leftChars")) == "0"
    assert indent.get(qn("w:rightChars")) == "0"


def test_spacing_and_rule_paragraph_format_write_expected_values() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("附件标题")
    rule = StyleRule.default_for_row(20)

    apply_rule_paragraph_format(paragraph, rule, 560)
    set_para_spacing(paragraph, before_lines=0, after_lines=0, line_twips=560)
    set_widow_control(paragraph, True)

    properties = _paragraph_properties(paragraph)
    spacing = properties.find(qn("w:spacing"))
    widow = properties.find(qn("w:widowControl"))
    assert spacing is not None
    assert spacing.get(qn("w:before")) == "0"
    assert spacing.get(qn("w:after")) == "0"
    assert spacing.get(qn("w:beforeLines")) == "0"
    assert spacing.get(qn("w:afterLines")) == "0"
    assert spacing.get(qn("w:beforeAutospacing")) == "0"
    assert spacing.get(qn("w:afterAutospacing")) == "0"
    assert spacing.get(qn("w:line")) == "560"
    assert widow is not None and widow.get(qn("w:val")) == "1"


def test_rule_paragraph_format_replaces_old_spacing_with_explicit_zero_baseline() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("正文")
    properties = _paragraph_properties(paragraph)
    old_spacing = OxmlElement("w:spacing")
    old_spacing.set(qn("w:before"), "240")
    old_spacing.set(qn("w:after"), "120")
    old_spacing.set(qn("w:beforeLines"), "100")
    old_spacing.set(qn("w:afterLines"), "50")
    old_spacing.set(qn("w:beforeAutospacing"), "1")
    old_spacing.set(qn("w:afterAutospacing"), "1")
    properties.append(old_spacing)

    apply_rule_paragraph_format(paragraph, StyleRule.default_for_row(5), 560)

    spacing = properties.find(qn("w:spacing"))
    assert spacing is not None and spacing is not old_spacing
    assert spacing.get(qn("w:before")) == "0"
    assert spacing.get(qn("w:after")) == "0"
    assert spacing.get(qn("w:beforeLines")) == "0"
    assert spacing.get(qn("w:afterLines")) == "0"
    assert spacing.get(qn("w:beforeAutospacing")) == "0"
    assert spacing.get(qn("w:afterAutospacing")) == "0"
    assert spacing.get(qn("w:line")) == "560"
    assert spacing.get(qn("w:lineRule")) == "exact"


def test_effective_spacing_preserves_context_for_automatic_sides() -> None:
    """Only omitted sides should inherit the context-specific layout."""
    from docxtool.document.engine.paragraph_format import resolve_effective_paragraph_spacing

    rule = StyleRule.default_for_row(5)
    rule.spacing_before = 2
    rule.spacing_after = 1
    cases = (
        ("body", "", "", False, (2.0, 1.0), "style_rule"),
        ("role_name", "title", "body", False, (1.0, 1.0), "head_metadata"),
        ("role_name", "title", "date_line", False, (1.0, 0.0), "head_metadata"),
        ("author_line", "", "body", False, (0.0, 0.0), "head_metadata"),
        ("meeting_title_meta", "", "body", False, (0.0, 0.0), "head_metadata"),
        ("date_line", "", "body", False, (0.0, 0.0), "date_line"),
        ("addressing", "", "body", True, (0.0, 0.0), "repeated_addressing"),
        ("addressing", "", "body", False, (2.0, 1.0), "style_rule"),
        ("heading2", "", "", False, (0.0, 0.0), "subheading"),
        ("heading3", "", "", False, (0.0, 0.0), "subheading"),
        ("heading4", "", "", False, (0.0, 0.0), "subheading"),
        ("sign_org", "attachment_note", "", False, (3.0, 0.0), "attachment_signature"),
        ("sign_org", "attachment_note_item", "", False, (3.0, 0.0), "attachment_signature"),
        ("sign_org", "body", "", False, (2.0, 1.0), "style_rule"),
    )
    for type_id, previous, following, body_started, expected, source in cases:
        rule.spacing_before_explicit = rule.spacing_after_explicit = source == "style_rule"
        result = resolve_effective_paragraph_spacing(
            rule, paragraph_type=type_id, previous_type=previous,
            next_type=following, body_flow_started=body_started,
            default_before=0.25, default_after=0.5,
        )
        assert (result.before_lines, result.after_lines, result.source) == (*expected, source)


def test_effective_spacing_respects_explicit_zero_and_page_defaults() -> None:
    from docxtool.document.engine.paragraph_format import resolve_effective_paragraph_spacing

    rule = StyleRule.default_for_row(5)
    rule.spacing_before = 0.0
    rule.spacing_after = 0.0
    rule.spacing_before_explicit = True
    rule.spacing_after_explicit = True
    fixed = resolve_effective_paragraph_spacing(
        rule, paragraph_type="body", previous_type="", next_type="",
        body_flow_started=False, default_before=1.5, default_after=2.5,
    )
    assert (fixed.before_lines, fixed.after_lines) == (0.0, 0.0)
    rule.spacing_before_explicit = False
    rule.spacing_after_explicit = False
    inherited = resolve_effective_paragraph_spacing(
        rule, paragraph_type="body", previous_type="", next_type="",
        body_flow_started=False, default_before=1.5, default_after=2.5,
    )
    assert (inherited.before_lines, inherited.after_lines) == (1.5, 2.5)


def test_resolved_spacing_is_single_final_ooxml_write() -> None:
    from docxtool.document.engine.paragraph_format import resolve_effective_paragraph_spacing

    rule = StyleRule.default_for_row(2)
    rule.spacing_before = 3.0
    rule.spacing_after = 2.0
    planned = resolve_effective_paragraph_spacing(
        rule, paragraph_type="heading2", previous_type="", next_type="",
        body_flow_started=False, default_before=1.0, default_after=1.0,
    )
    paragraph = Document().add_paragraph("（一）优化治理")
    apply_rule_paragraph_format(paragraph, rule, 560, spacing=planned)
    properties = _paragraph_properties(paragraph)
    items = properties.findall(qn("w:spacing"))
    assert len(items) == 1
    assert items[0].get(qn("w:before")) == "1680"
    assert items[0].get(qn("w:after")) == "1120"
    assert items[0].get(qn("w:lineRule")) == "exact"


def test_dispatch_alignment_and_indent_are_resolved_before_render() -> None:
    from types import SimpleNamespace
    from docxtool.document.engine.normal import resolve

    rule = StyleRule.default_for_row(5)
    rule.alignment = "左对齐"
    rule.first_line_indent = 2.0
    paragraph = SimpleNamespace(type_id="dispatch_number", meta={}, text="内政发〔2026〕1号")
    final_rule = resolve(paragraph, rule, [rule])
    assert final_rule is not rule
    assert final_rule.alignment == "居中"
    assert final_rule.first_line_indent == 0
    assert rule.alignment == "左对齐"
    assert rule.first_line_indent == 2.0


def test_pinned_zero_indent_does_not_reappear_from_inherited_style() -> None:
    doc = Document()
    paragraph = doc.add_paragraph("居中小标题")
    rule = StyleRule.default_for_row(5)
    rule.first_line_indent = 0.0
    rule.left_indent = 0.0
    rule.right_indent = 0.0
    apply_rule_paragraph_format(paragraph, rule, 560, pin_zero_indent=True)
    indent = paragraph._element.get_or_add_pPr().find(qn("w:ind"))
    assert indent is not None
    assert indent.get(qn("w:firstLine")) == "0"
    assert indent.get(qn("w:firstLineChars")) == "0"
    assert indent.get(qn("w:leftChars")) == "0"


def test_effective_style_plan_snapshots_config_and_renders_through_one_entry() -> None:
    from docxtool.document.engine.paragraph_format import (
        apply_effective_style, resolve_effective_style,
    )

    rule = StyleRule.default_for_row(2)
    rule.font = "黑体"
    rule.font_size_pt = 16
    # heading2 keeps its explicit StyleRule indentation.
    rule.first_line_indent = 1
    rule.spacing_before = 3
    rule.spacing_after = 2
    rule.page_break_before = True
    plan = resolve_effective_style(
        rule, paragraph_type="heading2", previous_type="",
        next_type="body", body_flow_started=False,
        default_before=0.5, default_after=0.5, line_twips=560,
    )
    rule.font = "宋体"
    rule.spacing_before = 8
    assert plan.rule.font == "黑体"
    assert (plan.spacing.before_lines, plan.spacing.after_lines) == (3, 2)
    assert plan.spacing.source == "style_rule"

    paragraph = Document().add_paragraph("二级标题")
    assert apply_effective_style(paragraph, plan) is True
    assert paragraph.text == "二级标题"
    ppr = _paragraph_properties(paragraph)
    for name in ("spacing", "ind", "pageBreakBefore", "contextualSpacing", "widowControl", "snapToGrid"):
        assert len(ppr.findall(qn("w:" + name))) == 1, name
    assert ppr.find(qn("w:spacing")).get(qn("w:before")) == "1680"
    assert ppr.find(qn("w:spacing")).get(qn("w:after")) == "1120"
    assert ppr.find(qn("w:ind")).get(qn("w:firstLineChars")) == "100"
    assert paragraph.runs[0].font.size.pt == 16


def test_effective_style_entry_preserves_legacy_injected_writers() -> None:
    from docxtool.document.engine.paragraph_format import (
        apply_effective_style, resolve_effective_style,
    )

    rule = StyleRule.default_for_row(5)
    plan = resolve_effective_style(
        rule, paragraph_type="body", previous_type="", next_type="",
        body_flow_started=False, default_before=0, default_after=0,
        line_twips=560,
    )
    calls = []

    def fail_style(para, current):
        calls.append(("style", current))
        return False

    def fallback(para, first, following):
        calls.append(("fallback", first, following))

    def paragraph_writer(para, current, line_twips, **kwargs):
        calls.append(("paragraph", current, line_twips, kwargs["spacing"]))

    assert apply_effective_style(
        Document().add_paragraph("测试"), plan,
        style_writer=fail_style, paragraph_writer=paragraph_writer,
        fallback_indent=fallback,
    ) is False
    assert [x[0] for x in calls] == ["style", "fallback", "paragraph"]
    assert calls[-1][3] is plan.spacing


def test_paragraph_property_writers_do_not_overwrite_other_properties() -> None:
    from docxtool.document.engine.paragraph_format import (
        apply_paragraph_alignment, apply_paragraph_indentation,
        apply_paragraph_grid_policy, apply_paragraph_page_break,
    )

    paragraph = Document().add_paragraph("保留其他格式")
    rule = StyleRule.default_for_row(5)
    rule.first_line_indent = 2
    rule.left_indent = 1
    rule.right_indent = 0.5
    apply_paragraph_indentation(paragraph, rule)
    indent = _paragraph_properties(paragraph).find(qn("w:ind"))
    before = dict(indent.attrib)
    apply_paragraph_alignment(paragraph, "居中")
    apply_paragraph_grid_policy(paragraph, rule.row_index)
    apply_paragraph_page_break(paragraph, True)
    ppr = _paragraph_properties(paragraph)
    assert dict(indent.attrib) == before
    assert paragraph.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert ppr.find(qn("w:pageBreakBefore")) is not None
    assert ppr.find(qn("w:snapToGrid")).get(qn("w:val")) == "1"


def test_attachment_layout_keeps_web_custom_columns_and_attachment_body(tmp_path) -> None:
    from docxtool.document.engine import export_doc
    from docxtool.document.importer import DocumentData, ParagraphData, ParagraphFeatures
    from docxtool.document.style_config import PageSettings

    texts = [("附件： 1. 清单", "attachment_note"), ("  2. 表格", "attachment_note_item"),
             ("附件1", "attachment_page_mark"), ("  2. 附件内部编号", "attachment_body")]

    def render(profile, item_left):
        paragraphs = [ParagraphData(text, kind, text, ParagraphFeatures()) for text, kind in texts]
        data = DocumentData(paragraphs=paragraphs, filepath="input.docx", strict_preservation=True)
        rules = StyleRule.from_config()
        next(rule for rule in rules if rule.level_name == "附件说明续项").left_indent = item_left
        out = tmp_path / (profile + ".docx")
        export_doc(data, rules, PageSettings(), str(out), style_profile=profile)
        rows = Document(out).paragraphs
        assert [p.text for p in rows] == [text for text, _ in texts]
        return [p._p.pPr.find(qn("w:ind")) for p in rows]

    web = render("docxtool", 5)
    assert [p.get(qn("w:leftChars")) for p in web[:2]] == ["200", "500"]
    assert all(qn("w:hangingChars") not in p.attrib for p in web[:2])
    for item_left, expected in [(5, 550), (7, 700)]:
        note, item, _, body = render("wps_builtin", item_left)
        assert (note.get(qn("w:leftChars")), note.get(qn("w:hangingChars"))) == ("450", "250")
        assert int(item.get(qn("w:leftChars"))) - int(item.get(qn("w:hangingChars"))) + 100 == expected
        assert qn("w:hangingChars") not in body.attrib
