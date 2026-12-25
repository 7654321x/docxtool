"""Check zero indents and absolute weight preferences through WPS prepare."""

from io import BytesIO

import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.shared import Pt

from apps.wps.control.native_format_plan import _style_map, _style_record
from docxtool.document.configuration.validation import load_default_format_config, load_rules_and_settings
from docxtool.document.engine import export_doc
from docxtool.document.importer import DocumentData, ParagraphData, ParagraphFeatures
from docxtool.document.normalization.render_effects import prepare_render_effects
from tests.wps import test_wps_profile_paragraphs as prepared
from tests.wps.test_wps_profile_paragraphs import _plan, _profile

_INDENTS = ("FirstLineIndent", "LeftIndent", "RightIndent")


def _old_points(doc):
    for p in doc.paragraphs:
        p.paragraph_format.first_line_indent = Pt(42.5)
        p.paragraph_format.left_indent = Pt(36)
        p.paragraph_format.right_indent = Pt(18)


@pytest.mark.parametrize(("role", "index"), [("body", 5), ("attachment_body", 21)])
@pytest.mark.parametrize("dirty", [False, True])
def test_body_explicit_zero_clears_all_indents_even_on_existing_point_formatted_source(tmp_path, role, index, dirty):
    config = _profile()
    config["styles"][index].update(indent=0, left_indent=0, right_indent=0)
    [row] = _plan(tmp_path, config, ["按规定开展专项检查。"], fixed_roles=[role],
                  prepare_source=_old_points if dirty else None)
    assert row["style_id"] == ("Normal" if role == "body" else "DCT-AttachmentBody")
    for key in _INDENTS:
        assert row["format"]["CharacterUnit" + key] == row["format"][key] == 0


def test_mixed_zero_and_nonzero_fields_only_pin_points_for_zero_targets(tmp_path):
    config = _profile()
    roles = ("title", "heading1", "title2", "body", "attachment_body", "closing")
    for index in (0, 1, 14, 5, 21, 15):
        config["styles"][index].update(indent=0, left_indent=1.5, right_indent=0)
    rows = _plan(tmp_path, config, ["工作通知", "一、工作目标", "工作安排", "按要求办理。", "另行说明。", "特此通知。"],
                 fixed_roles=roles, prepare_source=_old_points)
    for row in rows:
        fmt = row["format"]
        assert fmt["CharacterUnitLeftIndent"] == 1.5 and "LeftIndent" not in fmt
        assert fmt["CharacterUnitFirstLineIndent"] == fmt["FirstLineIndent"] == 0
        assert fmt["CharacterUnitRightIndent"] == fmt["RightIndent"] == 0


def test_role_aliases_with_a_profile_row_can_clear_existing_points(tmp_path):
    config = _profile()
    for index in (0, 5):
        config["styles"][index].update(indent=0, left_indent=0, right_indent=0)
    roles = ("meeting_meta", "note", "quote", "list", "list_item", "annotation",
             "key_value_line", "responsibility_line", "embedded_document_title")
    rows = _plan(tmp_path, config, ["按要求开展专项记录。"] * len(roles),
                 fixed_roles=roles, prepare_source=_old_points)
    assert len(rows) == len(roles)
    for role, row in zip(roles, rows):
        fmt = row["format"]
        for key in _INDENTS:
            if role == "responsibility_line" and key == "FirstLineIndent":
                # Single-line A:B has its own layout; it still resets both side indents.
                assert fmt["CharacterUnit" + key] == 2 and key not in fmt
            else:
                assert fmt["CharacterUnit" + key] == fmt[key] == 0, (role, key)


@pytest.mark.parametrize("body_bold", [False, True])
def test_each_builtin_heading_weight_is_independent_of_body_weight(tmp_path, body_bold):
    config = _profile()
    config["styles"][5]["bold"] = body_bold
    weights = (True, False, True, False)
    for level, bold in enumerate(weights, 1):
        config["styles"][level]["bold"] = bold
    rows = _plan(tmp_path, config, ["关于开展社区公共服务专项核查的通知", "各社区服务站：", "一、工作目标",
                                    "（一）核查工作范围", "1.核查重点", "（1）登记核查结果", "正文内容详细完整。"])
    assert [row["style_id"] for row in rows[2:]] == ["Heading1", "Heading2", "Heading3", "Heading4", "Normal"]
    target = _style_map(Document(tmp_path / "rendered.docx"))
    source = _style_map(Document(tmp_path / "source.docx"))
    for row, expected in zip(rows[2:], (*weights, body_bold)):
        style = _style_record(row["style_id"], target, source)
        assert style["font"]["Bold"] == style["font"]["BoldBi"] == expected
        assert [(run["font"]["Bold"], run["font"]["BoldBi"]) for run in row["runs"]] == [
            (expected, expected)
        ] * len(row["runs"])


def test_centered_subtitle_direct_weight_still_overrides_heading_two(tmp_path):
    config = _profile()
    config["styles"][5]["bold"] = config["styles"][2]["bold"] = True
    config["styles"][14]["bold"] = False
    [row] = _plan(tmp_path, config, ["工作安排"], fixed_roles=["title2"])
    assert row["style_id"] == "Heading2"
    assert row["runs"][0]["font"]["Bold"] is False
    assert Document(tmp_path / "rendered.docx").paragraphs[0].runs[0].bold is False


@pytest.mark.parametrize(("front", "tail"), [(0, 4), (1.5, 2)])
def test_date_line_and_signature_date_use_independent_native_style_defaults(tmp_path, front, tail):
    config = _profile()
    config["styles"][11].update(right_indent=front, spacing_before=1, align="居中")
    config["styles"][23].update(right_indent=tail, spacing_before=0, align="右对齐")
    texts = ["（2026年12月16日）", "请认真贯彻执行。", "服务中心", "2026年12月17日"]
    rows = _plan(tmp_path, config, texts, fixed_roles=["date_line", "body", "sign_org", "sign_date"],
                 prepare_source=_old_points)
    target = _style_map(Document(tmp_path / "rendered.docx"))
    source = _style_map(Document(tmp_path / "source.docx"))
    for row, indent, alignment, before in [(rows[0], front, 1, 1), (rows[-1], tail, 2, 0)]:
        style = _style_record(row["style_id"], target, source)
        assert style["create_native"] and style["based_on"] == "Normal"
        assert not style["gallery"]["Visibility"]
        for fmt in (row["format"], style["format"]):
            assert fmt["CharacterUnitRightIndent"] == indent
            assert fmt["Alignment"] == alignment
            assert fmt["LineUnitBefore"] == before
        if not indent:
            assert row["format"]["RightIndent"] == 0
    assert (rows[0]["style_id"], rows[-1]["style_id"]) == ("DCT-DateLine", "DCT-Date")


@pytest.mark.parametrize(("selected", "has_front", "expected"), [
    (None, False, "DCT-DateLine"),
    ([0], False, "DCT-Date"),
    ([0], True, "DCT-DateLine"),
])
def test_date_line_upgrades_on_full_format_and_reuses_available_style_in_local_scope(
        tmp_path, selected, has_front, expected):
    def prepare(doc):
        # Writer serializes local custom styles under numeric IDs.
        old = doc.styles.add_style("Docxtool Date", WD_STYLE_TYPE.PARAGRAPH)
        old.element.set(qn("w:styleId"), "52")
        old.base_style = doc.styles["Normal"]
        old.paragraph_format.right_indent = Pt(42)
        doc.paragraphs[0].style = old
        if has_front:
            new = doc.styles.add_style("Docxtool Date Line", WD_STYLE_TYPE.PARAGRAPH)
            new.element.set(qn("w:styleId"), "53")
            new.base_style = doc.styles["Normal"]

    config = _profile()
    config["styles"][11].update(right_indent=0)
    rows = _plan(tmp_path, config, ["（2026年12月16日）", "请认真贯彻执行。"], selected=selected,
                 fixed_roles=["date_line"] if selected else ["date_line", "body"], prepare_source=prepare)
    assert rows[0]["style_id"] == expected
    assert rows[0]["format"]["CharacterUnitRightIndent"] == rows[0]["format"]["RightIndent"] == 0
    if selected:
        assert len(rows) == 1
    logs = "".join(log.read_text(encoding="utf-8") for log in (tmp_path / "logs").glob("*.log"))
    assert f"日期样式={expected}" in logs and "2026年12月16日" not in logs


def test_owned_title_and_recipient_style_zeros_match_both_engine_exports():
    config = load_default_format_config()
    config["styles"][0].update(left_indent=1.5)
    config["styles"][0].pop("right_indent")
    rows = (("title", "关于开展专项核查的通知"), ("addressing", "各社区服务站："), ("body", "请核查。"))

    def render(profile):
        rules, settings, _ = load_rules_and_settings(config)
        data = DocumentData(
            paragraphs=[ParagraphData(text, role, text, ParagraphFeatures()) for role, text in rows],
            filepath="synthetic.docx", processing_strategy="strict", strict_preservation=True,
        )
        prepare_render_effects(data, strict_preservation=True)
        buffer = BytesIO()
        stats = export_doc(data, rules, settings, buffer, style_profile=profile)
        assert not stats["fallback_count"]
        result = Document(buffer)
        assert [p.text for p in result.paragraphs] == [text for _, text in rows]
        return _style_map(result)

    web, wps = render("docxtool"), render("wps_builtin")
    for sid in ("DCT-Title", "DCT-Recipient"):
        indent = wps[sid].pPr.ind
        assert dict(indent.attrib) == dict(web[sid].pPr.ind.attrib)
        for source in (_style_map(Document()), wps):
            style = _style_record(sid, wps, source)
            assert style.get("create_native", False) is (sid not in source)
            fmt = style["format"]
            for xml, key in zip(("firstLine", "left", "right"), _INDENTS):
                if sid == "DCT-Title" and xml != "firstLine":
                    assert key not in fmt
                    continue
                assert indent.get(qn("w:" + xml)) == indent.get(qn("w:" + xml + "Chars")) == "0"
                assert fmt[key] == fmt["CharacterUnit" + key] == 0
            if sid == "DCT-Title":
                assert fmt["CharacterUnitLeftIndent"] == 1.5
                assert indent.get(qn("w:right")) is None and indent.get(qn("w:rightChars")) is None


def test_native_gallery_and_existing_paragraphs_share_explicit_side_indents(tmp_path, monkeypatch):
    config = _profile()
    for i in range(1, 6):
        config["styles"][i].update(left_indent=i / 2, right_indent=0 if i % 2 else 1.5)
    builder = prepared.build_native_format_plan
    captured = {}

    def collect(*args, **kwargs):
        plan = builder(*args, **kwargs)
        captured.update({item["style_id"]: item["format"] for item in plan["styles"]})
        return plan

    monkeypatch.setattr(prepared, "build_native_format_plan", collect)
    rows = _plan(tmp_path, config, ["一、工作目标", "（一）核查工作范围", "1.核查重点", "（1）登记核查结果", "正文内容详细完整。"],
                 fixed_roles=["heading1", "heading2", "heading3", "heading4", "body"])
    for i, row in enumerate(rows, 1):
        for fmt in (captured[row["style_id"]], row["format"]):
            assert fmt["CharacterUnitLeftIndent"] == i / 2 and "LeftIndent" not in fmt
            if i % 2:
                assert fmt["CharacterUnitRightIndent"] == fmt["RightIndent"] == 0
            else:
                assert fmt["CharacterUnitRightIndent"] == 1.5 and "RightIndent" not in fmt


def test_omitted_builtin_side_indents_are_not_synthesized(tmp_path):
    config = _profile()
    for i in range(1, 6):
        config["styles"][i].pop("left_indent")
        config["styles"][i].pop("right_indent")
    _plan(tmp_path, config, ["一、工作目标", "按时开展检查。"], fixed_roles=["heading1", "body"])
    target = _style_map(Document(tmp_path / "rendered.docx"))
    source = _style_map(Document(tmp_path / "source.docx"))
    for sid in ("Normal", "Heading1", "Heading2", "Heading3", "Heading4"):
        fmt = _style_record(sid, target, source)["format"]
        assert not any(key.endswith(("LeftIndent", "RightIndent")) for key in fmt)


def test_spacing_inheritance_and_explicit_zero_drive_wps_plan_and_gallery(tmp_path, monkeypatch):
    config = _profile()
    config["page"].update(space_before_line=3, space_after_line=1.5)
    config["styles"][5].update(spacing_before_follow_global=True, spacing_after=0, page_break_before=True)
    config["styles"][1].update(spacing_before=0, spacing_after_follow_global=True)
    captured = {}
    builder = prepared.build_native_format_plan

    def collect(*args, **kwargs):
        plan = builder(*args, **kwargs)
        captured.update({item["style_id"]: item["format"] for item in plan["styles"]})
        return plan

    monkeypatch.setattr(prepared, "build_native_format_plan", collect)
    rows = _plan(tmp_path, config, ["一、工作目标", "正文按计划办理。"], fixed_roles=["heading1", "body"])
    for name, row, expected in zip(("Heading1", "Normal"), rows, ((0, 1.5), (3, 0))):
        for fmt in (row["format"], captured[name]):
            assert (fmt["LineUnitBefore"], fmt["LineUnitAfter"]) == expected
    assert rows[1]["format"]["PageBreakBefore"] is True
