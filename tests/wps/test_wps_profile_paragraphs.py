"""Check WPS paragraph configuration at the Engine → native-plan boundary."""

from copy import deepcopy

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from apps.wps.control.format_current_document import format_current_document
from apps.wps.control.native_format_plan import NativeFormatPlanError, _paragraph_values, build_native_format_plan
from apps.wps.control.recognize_document import bind_preview
from docxtool.application.official_document import format_official_document
from docxtool.document.configuration.models import StyleRule
from docxtool.document.engine.paragraph_format import resolve_effective_paragraph_spacing, resolve_effective_style
from docxtool.document.source_tape import utf16_length
from docxtool.sdk import recognize_docx
from docxtool.wps_server.format_config import load_active_format_profile
from tests.wps.support.wps_app_support import _multi_paragraph_snapshot


def _plan(tmp_path, config, texts, *, fixed_roles=None, prepare_source=None, selected=None):
    source, output = tmp_path / "source.docx", tmp_path / "rendered.docx"
    doc = Document()
    for text in texts:
        doc.add_paragraph(text)
    if prepare_source:
        prepare_source(doc)
    doc.save(source)
    snapshot = _multi_paragraph_snapshot(texts)
    offset = 0
    for row in snapshot["paragraphs"]:
        end = offset + utf16_length(row["raw_text"]) + 1
        row.update(range_start=offset, range_end=end)
        offset = end

    def relay(data, kind):
        assert kind == "official"
        # Isolate the renderer for rare roles; ordinary title, recipient and
        # numbered headings use the real recognition result without changes.
        if fixed_roles:
            assert len(data.paragraphs) == len(fixed_roles)
            for pd, role in zip(data.paragraphs, fixed_roles):
                pd.type_id = role
                pd.meta = {"glossary_item": True} if role == "glossary_item" else {}
        return data

    result = format_current_document(
        str(source), str(output), format_config=config, recognition_relay=relay, operation_id="profile-test",
        log_dir=tmp_path / "logs", host_snapshot=snapshot, strict_source_trial=True,
        capture_native_provenance=True, request_id="profile-test", selected_host_paragraph_indexes=selected,
    )
    assert [p.text for p in Document(output).paragraphs] == texts
    plan = build_native_format_plan(
        source, output, result.export_stats, host_snapshot=snapshot, document_identity=snapshot["document_identity"],
        document_revision=snapshot["document_revision"], host_generation=1, enable_verified_page_boxes=True,
        enable_native_grid=True, selected_host_paragraph_indexes=selected,
    )
    if selected is not None:
        assert not plan["styles"] and not plan["sections"] and not plan.get("tables") and not plan.get("page_boxes")
    return plan["paragraphs"]


def _profile():
    return deepcopy(load_active_format_profile()["format_config"])


@pytest.mark.parametrize(("enabled", "body"), [(False, True), (True, False), (True, True)])
def test_line_breaks_only_override_selected_paragraphs_and_keep_existing_direct_and_style_flags(
        tmp_path, enabled, body):
    config = _profile()
    config["chinese_line_break"] = {"enabled": enabled, "scope": {"body": body}}
    texts = ["关于开展社区公共服务专项核查的通知", "各社区服务站：", "一、工作目标", "请按要求办理。", "请按时办结。"]

    def prepare_source(doc):
        inherited = doc.styles["Body Text"]
        doc.paragraphs[-1].style = doc.paragraphs[-2].style = inherited
        for name, val in (("kinsoku", "0"), ("overflowPunct", "1")):
            flag = OxmlElement("w:" + name)
            flag.set(qn("w:val"), val)
            inherited.element.get_or_add_pPr().append(flag)
        doc.paragraphs[-1]._p.get_or_add_pPr().append(OxmlElement("w:kinsoku"))
        off = OxmlElement("w:overflowPunct")
        off.set(qn("w:val"), "false")
        doc.paragraphs[1]._p.get_or_add_pPr().append(off)

    rows = _plan(tmp_path, config, texts, prepare_source=prepare_source)
    on = {"FarEastLineBreakControl": True, "HangingPunctuation": False}
    actual = [{k: value for k, value in row["format"].items() if k in on} for row in rows]
    if enabled and body:
        assert actual == [on] * len(rows)
    else:
        assert actual == [{}, {"HangingPunctuation": False}, {},
                          {"FarEastLineBreakControl": False, "HangingPunctuation": True},
                          {"FarEastLineBreakControl": True, "HangingPunctuation": True}]


@pytest.mark.parametrize(("enabled", "body"), [(True, True), (False, True), (True, False)])
def test_page_selection_only_sets_breaks_inside_the_bound_interval(tmp_path, enabled, body):
    config = _profile()
    config["chinese_line_break"] = {
        "enabled": enabled, "scope": {"body": body, "tables": True, "headers": True, "footers": True},
    }
    texts = ["本段文字不应影响其他页。", "本段文字不应影响其他页。", "本段包含数字123。", "本段包含数字123。"]
    rows = _plan(tmp_path, config, texts, selected=[1, 2])
    assert [row["host_paragraph_index"] for row in rows] == [1, 2]
    flags = {"FarEastLineBreakControl": True, "HangingPunctuation": False}
    for row in rows:
        assert {k: v for k, v in row["format"].items() if k in flags} == (flags if enabled and body else {})
    doc = Document(tmp_path / "rendered.docx")
    for index, para in enumerate(doc.paragraphs):
        expected = enabled and body and index in {1, 2}
        for name in ("w:kinsoku", "w:overflowPunct"):
            assert (para._p.find(".//" + qn(name)) is not None) == expected


@pytest.mark.parametrize("name", ["kinsoku", "overflowPunct"])
@pytest.mark.parametrize("case", ["duplicate", "attribute", "nested", "malformed", "wrong_namespace"])
def test_line_break_flags_remain_strict_on_unrepresentable_xml(name, case):
    ppr = OxmlElement("w:pPr")
    flag = OxmlElement(("w14:" if case == "wrong_namespace" else "w:") + name)
    ppr.append(flag)
    if case == "duplicate":
        ppr.append(OxmlElement("w:" + name))
    elif case == "attribute":
        flag.set(qn("w:other"), "1")
    elif case == "nested":
        flag.append(OxmlElement("w:b"))
    elif case == "malformed":
        flag.set(qn("w:val"), "2")
    with pytest.raises(NativeFormatPlanError) as exc:
        _paragraph_values(ppr)
    if case != "wrong_namespace":
        assert exc.value.evidence["property_name"] == name
        assert exc.value.evidence["property_action"] == "read_line_break"


def test_recipient_and_subheading_customization_reaches_wps_without_changing_recognition(tmp_path):
    texts = ["关于开展社区公共服务专项核查的通知", "各社区服务站：", "一、工作目标",
             "（一）核查工作范围", "1.核查重点", "（1）登记核查结果", "正文内容详细完整。"]
    config = _profile()
    default = _plan(tmp_path, config, texts)
    config["styles"][10].update(align="右对齐", indent=1, left_indent=1.5, right_indent=1)
    for i in [2, 3, 4]:
        config["styles"][i].update(spacing_before=i / 2, spacing_after=0.5, line_spacing_pt=26,
                                   align="右对齐", font="宋体", size="四号", bold=False, indent=1.5)
    changed = _plan(tmp_path, config, texts)
    assert [p["style_id"] for p in default] == [p["style_id"] for p in changed] == [
        "DCT-Title", "DCT-Recipient", "Heading1", "Heading2", "Heading3", "Heading4", "Normal",
    ]
    for key in ["FirstLineIndent", "LeftIndent", "RightIndent"]:
        assert default[1]["format"][key] == default[1]["format"]["CharacterUnit" + key] == 0
        assert key not in changed[1]["format"]
    recipient = changed[1]["format"]
    assert recipient["Alignment"] == 2
    assert [recipient["CharacterUnit" + side + "Indent"] for side in ("FirstLine", "Left", "Right")] == [1, 1.5, 1]
    for i in [2, 3, 4]:
        fmt = changed[i + 1]["format"]
        assert (fmt["LineUnitBefore"], fmt["LineUnitAfter"]) == (i / 2, 0.5)
        assert (fmt["LineSpacing"], fmt["Alignment"], fmt["CharacterUnitFirstLineIndent"]) == (26, 2, 1.5)
        actual = changed[i + 1]["runs"][-1]["font"]
        assert (actual["NameFarEast"], actual["Size"], actual["Bold"]) == ("宋体", 14, False)
    assert default[-1] == changed[-1]
    events = [line for path in (tmp_path / "logs").glob("*.log")
              for line in path.read_text(encoding="utf-8").splitlines() if "render.paragraph.profile" in line]
    assert any("paragraph_index=3" in line and "段前后=1/0.5行" in line and "规则索引=2" in line for line in events)
    assert not any(text in line for text in texts for line in events)


def test_wps_metadata_explicit_zero_and_missing_fields_have_distinct_precedence(tmp_path):
    roles = ["title", "role_name", "author_line", "date_line", "body"]
    config = _profile()
    config["styles"][13].update(spacing_before=0, spacing_after=0.5)
    config["styles"][12].update(spacing_before=0.5, spacing_after=1.5)
    items = _plan(tmp_path, config, ["测试标题", "办公室主任", "张某某", "（2026年1月1日）", "正文。"],
                  fixed_roles=roles)
    assert [(p["format"]["LineUnitBefore"], p["format"]["LineUnitAfter"]) for p in items[1:4]] == [
        (0, 0.5), (0.5, 1.5), (1, 0),
    ]
    rule = StyleRule.default_for_row(13)
    rule.spacing_before_explicit = False
    rule.spacing_after = 0
    args = dict(paragraph_type="role_name", previous_type="title", next_type="body",
                body_flow_started=False, default_before=0, default_after=0)
    wps = resolve_effective_paragraph_spacing(rule, style_profile="wps_builtin", **args)
    web = resolve_effective_paragraph_spacing(rule, **args)
    assert (wps.before_lines, wps.after_lines) == (1, 0)
    assert (web.before_lines, web.after_lines) == (1, 0)


def test_shared_official_profile_sends_strict_text_and_spacing_to_web_and_native_plan(tmp_path):
    from docxtool.document import official_service
    from docxtool.document.configuration.wps_profile import execution_profile

    texts = ["关于开展社区公共服务专项核查的通知", "各社区服务站：", "一、工作目标", "请按 A01, B02: 2026 核对。"]
    config = _profile()
    config["processing"] = {"mode": "strict"}
    config["page"]["space_after_line"] = 1.5
    config["styles"][5].update(
        font="宋体", size="四号", indent=0, spacing_after=0, spacing_after_follow_global=True,
    )
    saved = deepcopy(config)
    rows = _plan(tmp_path, config, texts)
    native = rows[-1]
    source, target = tmp_path / "source.docx", tmp_path / "web.docx"
    result = official_service.format_official_document(source, target, format_config=config)
    web = Document(target).paragraphs
    assert result.recognition.features["processing"]["strategy"] == "strict"
    assert [p.text for p in web] == texts
    assert config == saved
    assert execution_profile(config)["styles"][5]["spacing_after"] == 1.5
    assert web[-1]._p.pPr.spacing.get(qn("w:afterLines")) == "150"
    assert native["format"]["LineUnitAfter"] == 1.5
    assert web[-1]._p.pPr.ind.get(qn("w:firstLineChars")) == "0"
    assert native["format"]["CharacterUnitFirstLineIndent"] == 0
    assert web[-1].runs[0].font.name == native["runs"][0]["font"]["NameFarEast"] == "宋体"
    assert web[-1].runs[0].font.size.pt == native["runs"][0]["font"]["Size"] == 14


def test_wps_closing_explicit_zero_stays_distinct_from_an_omitted_indent():
    args = dict(paragraph_type="closing", previous_type="body", next_type="",
                body_flow_started=True, default_before=0, default_after=0, line_twips=560)
    profile = _profile()
    profile["styles"][15].update(indent=0, left_indent=0, right_indent=0)
    rule = StyleRule.from_config_dict(profile)[15]
    assert resolve_effective_style(rule, style_profile="wps_builtin", **args).pin_zero_indent
    assert resolve_effective_style(rule, **args).pin_zero_indent
    for key in ("left_indent", "right_indent", "indent"):
        profile["styles"][15].pop(key)
    omitted = StyleRule.from_config_dict(profile)[15]
    assert not resolve_effective_style(omitted, style_profile="wps_builtin", **args).pin_zero_indent


@pytest.mark.parametrize(("threshold", "role"), [(0.85, "closing"), (0.95, "body")])
def test_wps_confirmed_whole_closing_only_is_a_format_alias_in_preview_and_apply(tmp_path, threshold, role):
    texts = [
        "关于开展社区公共服务专项核查的通知", "各社区服务站：", "一、工作目标", "请认真学习贯彻落实。",
        "特此通知事项包括分工与进度。", "特此通知。", "名词解释", "登记：记录服务信息。",
    ]
    config = _profile()
    config["classification"]["minimum_auto_format_confidence"] = threshold
    config["styles"][15].update(font="宋体", size="四号", bold=True, spacing_before=1.5)
    paragraphs = _plan(tmp_path, config, texts)
    source = tmp_path / "source.docx"
    sdk = recognize_docx(source, processing_mode="structural", recognition_mode="authoritative", format_config=config)
    preview = bind_preview(sdk, _multi_paragraph_snapshot(texts))["items"]
    assert [p.type_id for p in sdk.blocks[4:6]] == ["body", "body"]
    assert [p["type_id"] for p in preview[4:6]] == ["body", role]
    assert preview[5]["format_role"] == role
    assert paragraphs[4]["runs"][0]["font"]["NameFarEast"] == "仿宋_GB2312"
    font = paragraphs[5]["runs"][0]["font"]
    expected = ("宋体", 14, True) if role == "closing" else ("仿宋_GB2312", 16, False)
    assert (font["NameFarEast"], font["Size"], font["Bold"]) == expected
    assert paragraphs[5]["format"]["LineUnitBefore"] == (1.5 if role == "closing" else 0)
    output = tmp_path / "web.docx"
    format_official_document(source, output, format_config=config, processing_strategy="strict")
    closing = next(p for p in Document(output).paragraphs if p.text == "特此通知。")
    assert (closing.style.style_id, closing.runs[0].font.name, closing.runs[0].font.size.pt) == (
        # Keep the Web structure and recognition type, project the same row as WPS.
        "DCT-Body", expected[0], expected[1],
    )


@pytest.mark.parametrize(("kind", "row", "style", "text"), [
    ("title2", 14, "Heading2", "工作安排"),
    ("closing", 15, "Normal", "特此通知。"),
    ("glossary_item", 16, "Normal", "登记：记录居民信息"),
    ("glossary_item", 16, "Normal", "无冒号的解释内容"),
    ("glossary_title", 0, "DCT-Title", "名词解释"),
])
def test_wps_alias_uses_its_own_typography_without_redefining_shared_style(tmp_path, kind, row, style, text):
    config = _profile()
    config["styles"][row].update(font="宋体", size="四号", bold=True, indent=0,
                                 spacing_before=0.5, spacing_after=1)
    alias, other = _plan(tmp_path, config, [text, "正文内容不变。"], fixed_roles=[kind, "body"])
    assert alias["style_id"] == style
    font = alias["runs"][-1]["font"]
    assert (font["NameFarEast"], font["Size"], font["Bold"]) == ("宋体", 14, True)
    assert alias["format"]["CharacterUnitFirstLineIndent"] == 0
    assert (alias["format"]["LineUnitBefore"], alias["format"]["LineUnitAfter"]) == (0.5, 1)
    if kind == "glossary_title":
        assert alias["format"]["PageBreakBefore"] is True
    if kind == "glossary_item" and "：" in text:
        assert alias["runs"][0]["font"]["NameFarEast"] == "黑体"
        assert alias["runs"][0]["font"]["Size"] == 14
        assert alias["runs"][0]["font"]["Bold"] is True
    body = other["runs"][0]["font"]
    assert (body["NameFarEast"], body["Size"], body["Bold"]) == ("仿宋_GB2312", 16, False)


def test_heading_breaks_are_explicit_without_paginating_normal_or_subtitle(tmp_path):
    config = _profile()
    config["styles"][2]["page_break_before"] = True
    config["styles"][5]["page_break_before"] = True
    config["styles"][14]["page_break_before"] = False
    texts = ["关于开展社区公共服务专项核查的通知", "各社区服务站：", "（一）工作安排", "方案目标", "请认真学习贯彻落实。"]
    rows = _plan(tmp_path, config, texts, fixed_roles=["title", "addressing", "heading2", "title2", "body"])
    assert [p["format"]["PageBreakBefore"] for p in rows[2:]] == [True, False, True]
    out = Document(tmp_path / "rendered.docx")
    assert out.styles["Normal"].paragraph_format.page_break_before is None
    assert [out.styles[f"Heading {i}"].paragraph_format.page_break_before for i in range(1, 5)] == [
        False, True, False, False,
    ]


def test_glossary_label_and_explanation_obey_single_row_without_legacy_field_spacing(tmp_path):
    config = _profile()
    config["styles"][16].update(glossary_label_font="幼圆", font="宋体", size="四号", bold=True,
                                spacing_before=1.5, spacing_after=1, line_spacing_pt=26)
    texts = ["关于开展社区公共服务专项核查的通知", "各社区服务站：", "一、工作目标", "请认真学习贯彻落实。",
             "名词解释", "登记：记录服务信息。", "核查：信用核查。"]
    rows = _plan(tmp_path, config, texts)
    for row in rows[-2:]:
        fmt = row["format"]
        assert (fmt["LineUnitBefore"], fmt["LineUnitAfter"], fmt["LineSpacing"]) == (1.5, 1, 26)
        assert [(r["font"]["NameFarEast"], r["font"]["Size"], r["font"]["Bold"]) for r in row["runs"]] == [
            ("幼圆", 14, True), ("宋体", 14, True),
        ]
