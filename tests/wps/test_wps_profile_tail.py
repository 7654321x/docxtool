"""WPS profile → temporary local store → Engine → native plan, without a WPS process."""

from copy import deepcopy
import json
import sqlite3

import pytest
from docx import Document

from apps.wps.control.format_current_document import format_current_document
from apps.wps.control.native_format_plan import NativeFormatPlanError, build_native_format_plan, verify_numbering_receipt
from apps.wps.format_profile_store import FormatProfileError, FormatProfileStore
from docxtool.document.configuration.validation import load_default_format_config, validate_format_config
from docxtool.document.engine.render_provenance import TRACE_KEY
from docxtool.wps_server.format_config import load_active_format_profile
from tests.wps.support.wps_app_support import _add_native_heading2_numbering
from tests.wps.test_wps_native_format_plan import _host


_TEXTS = (
    "关于开展社区公共服务专项核查的通知", "各社区服务站：", "请各社区按要求组织开展核查，并及时报送有关材料。",
    "附件：1. 公共服务核查清单", "      2. 问题整改记录表", "10. 工作计划",
    "社区公共服务中心", "2026年12月10日",
)


def _roundtrip(tmp_path, config, *, system=False):
    db = tmp_path / "profiles.db"
    store = FormatProfileStore(db)
    owner = "wusr_profile_tail"
    config = validate_format_config(config)
    if system:
        store.save_system_override(owner, config)
        restored = FormatProfileStore(db).system_override(owner)
    else:
        store.create(owner, "测试模板", config)
        restored = FormatProfileStore(db).active_profile(owner)
    assert restored["format_config"]["styles"] == config["styles"]
    return restored["format_config"]


def _plan(tmp_path, config):
    source, out = tmp_path / "input.docx", tmp_path / "result.docx"
    doc = Document()
    for text in _TEXTS:
        doc.add_paragraph(text)
    doc.save(source)
    snapshot = _host(_TEXTS)
    original = deepcopy(config)
    result = format_current_document(
        str(source), str(out), operation_id="tail", log_dir=tmp_path, request_id="tail-test",
        format_config=config, host_snapshot=snapshot, strict_source_trial=True,
        capture_native_provenance=True, recognition_relay=lambda doc, _kind: doc,
    )
    assert original == config
    assert [p.text for p in Document(out).paragraphs] == list(_TEXTS)
    plan = build_native_format_plan(
        source, out, result.export_stats, host_snapshot=snapshot, host_generation=1,
        document_identity=snapshot["document_identity"], document_revision="test-flat-opc",
        enable_native_grid=True, enable_verified_page_boxes=True,
    )
    rows = plan["paragraphs"]
    assert [row["style_id"] for row in rows[3:]] == [
        "DCT-AttachmentNote", "DCT-AttachmentNoteItem", "DCT-AttachmentNoteItem", "DCT-Signature", "DCT-Date",
    ]
    return [row["format"] for row in rows], result.export_stats[TRACE_KEY]


@pytest.mark.parametrize("source", ["background", "system", "personal"])
def test_default_automatic_layout_survives_profile_storage(tmp_path, source):
    web = load_default_format_config()
    config = load_active_format_profile()["format_config"]
    assert config["styles"][17]["spacing_before"] == web["styles"][17]["spacing_before"] == 1
    assert "indent" not in config["styles"][17] and "indent" not in config["styles"][18]
    assert "right_indent" not in config["styles"][22]
    assert web["styles"][22]["right_indent"] == 2
    restored = None if source == "background" else _roundtrip(tmp_path, config, system=source == "system")
    fmt, trace = _plan(tmp_path, restored)
    assert [t.get("attachment_text_before") for t in trace[3:6]] == [2, 2, 5]
    for row in fmt[3:5]:
        assert (row["CharacterUnitLeftIndent"], row["CharacterUnitFirstLineIndent"]) == (2, -2.5)
    assert fmt[2]["LineUnitAfter"] == 0
    assert [(row["LineUnitBefore"], row["LineUnitAfter"], row["LineSpacing"]) for row in fmt[3:6]] == [
        (1, 0, 28), (0, 0, 28), (0, 0, 28),
    ]
    assert fmt[6]["LineUnitBefore"] == 1
    assert [p["CharacterUnitRightIndent"] for p in fmt[6:]] == [3.5, 4]


@pytest.mark.parametrize("system", [True, False])
@pytest.mark.parametrize(("spacing", "expected"), [(None, 1), (0, 0), (1.5, 1.5)])
def test_attachment_spacing_defaults_only_when_absent(tmp_path, system, spacing, expected):
    config = load_active_format_profile()["format_config"]
    note = config["styles"][17]
    if spacing is None:
        note.pop("spacing_before")
    else:
        note["spacing_before"] = spacing
    fmt, _ = _plan(tmp_path, _roundtrip(tmp_path, config, system=system))
    assert [row["LineUnitBefore"] for row in fmt[3:6]] == [expected, 0, 0]
    assert [row["LineUnitAfter"] for row in fmt[3:6]] == [0, 0, 0]


@pytest.mark.parametrize("mode", ["with_seal", "without_seal", "preserve"])
@pytest.mark.parametrize("value", [0, 1.5])
def test_explicit_indents_and_alignment_survive_signature_postpass(tmp_path, mode, value):
    config = load_active_format_profile()["format_config"]
    config["signature_block"]["mode"] = mode
    for i in (17, 18, 22, 23):
        config["styles"][i].update(indent=value, left_indent=value, right_indent=value, align="左对齐",
                                   spacing_before=1, spacing_after=0.5, line_spacing_pt=31)
    fmt, trace = _plan(tmp_path, _roundtrip(tmp_path, config, system=value == 0))
    assert not any("attachment_text_before" in row for row in trace)
    for row in fmt[3:]:
        assert row["Alignment"] == 0
        assert (row["LineUnitBefore"], row["LineUnitAfter"], row["LineSpacing"]) == (1, 0.5, 31)
        assert row["CharacterUnitLeftIndent"] == row["CharacterUnitFirstLineIndent"] == value
        assert row["CharacterUnitRightIndent"] == value


def test_existing_numeric_template_is_not_treated_as_automatic(tmp_path):
    config = load_default_format_config()
    fmt, trace = _plan(tmp_path, _roundtrip(tmp_path, config))
    assert fmt[3]["LineUnitBefore"] == 1
    assert [p["CharacterUnitFirstLineIndent"] for p in fmt[3:5]] == [0, 0]
    assert [p["CharacterUnitLeftIndent"] for p in fmt[3:5]] == [2, 5]
    assert [p["CharacterUnitRightIndent"] for p in fmt[6:]] == [2, 4]
    assert not any("attachment_text_before" in row for row in trace)


def test_automatic_seal_uses_configured_date_without_erasing_other_indents(tmp_path):
    config = load_active_format_profile()["format_config"]
    config["styles"][22].update(left_indent=1.5, indent=1, spacing_before=0)
    config["styles"][23].update(right_indent=6, indent=0.5)
    fmt, _ = _plan(tmp_path, _roundtrip(tmp_path, config))
    assert [p["CharacterUnitRightIndent"] for p in fmt[6:]] == [5.5, 6]
    assert (fmt[6]["CharacterUnitLeftIndent"], fmt[6]["CharacterUnitFirstLineIndent"]) == (1.5, 1)
    assert fmt[6]["LineUnitBefore"] == 0
    assert fmt[7]["CharacterUnitFirstLineIndent"] == 0.5


def test_automatic_attachment_uses_custom_anchor_and_spacing(tmp_path):
    config = load_active_format_profile()["format_config"]
    config["styles"][17].update(left_indent=3.5, right_indent=0.5, spacing_before=1, spacing_after=0.5)
    config["styles"][18].update(left_indent=6.5)
    fmt, trace = _plan(tmp_path, _roundtrip(tmp_path, config))
    assert [t.get("attachment_text_before") for t in trace[3:6]] == [3.5, 3.5, 6.5]
    assert [p["CharacterUnitFirstLineIndent"] for p in fmt[3:6]] == [-2.5, -2.5, -2]
    assert fmt[3]["CharacterUnitRightIndent"] == 0.5
    assert (fmt[3]["LineUnitBefore"], fmt[3]["LineUnitAfter"]) == (1, 0.5)


def test_one_click_reserves_configured_letterhead_for_separate_action(tmp_path, monkeypatch):
    from importlib import import_module

    config = load_active_format_profile()["format_config"]
    config["letterhead"]["enabled"] = True
    config["letterhead"]["agencies"][0]["name"] = "示例服务中心"
    config["letterhead"]["document_number"].update(agency_code="示例", year=2026, sequence=1)
    events = []
    module = import_module("apps.wps.control.format_current_document")
    monkeypatch.setattr(module, "log_event", lambda *args: events.append(args))
    fmt, _ = _plan(tmp_path, _roundtrip(tmp_path, config))
    assert len(fmt) == len(_TEXTS)
    notice = [e for e in events if e[2] == "config.letterhead.separate_action"]
    assert len(notice) == 1 and "示例服务中心" not in str(notice)


@pytest.mark.parametrize("canonical", [True, False])
def test_wps_legacy_profile_aliases_do_not_override_explicit_values(tmp_path, canonical):
    from docxtool.document.configuration.validation import load_rules_and_settings
    from docxtool.document.engine.sections import NativePageSettings

    config = load_active_format_profile()["format_config"]
    config["global"] = {"number": {"font": "Arial", "size": "五号"}, "letter": {"font": "Calibri", "size": "五号"}}
    config["features"] = {"special_bold": True}
    page = config["page"]
    page.update(grid_align="只指定行网格", line_spacing="28.5磅", margin_top="3.5cm",
                space_before="0.5行", space_after="1行", paper_size="A3")
    styles = config["styles"]
    styles[17].update(leftIndent="3.5字符", rightIndent="1字符", first_line_indent="1.5字符",
                      spacingBefore="0.5行", spacingAfter="1行", alignment="右对齐")
    styles[1].update(numbering_pattern="第一章", language="中文数字")
    if canonical:
        config["features"]["numbered_bold_enabled"] = False
        page.update(grid_alignment=False, space_before_line=0, space_after_line=0, line_spacing_pt=28)
        styles[17].update(indent=0, left_indent=0, right_indent=0, spacing_before=0, spacing_after=0, align="左对齐")
        styles[6].update(font="Times New Roman", size=13)
    else:
        for key in ("grid_alignment", "line_spacing_pt", "margin_top_cm", "space_before_line", "space_after_line",
                    "width_cm", "height_cm"):
            page.pop(key, None)
        for key in ("left_indent", "right_indent", "spacing_before", "spacing_after", "align"):
            styles[17].pop(key, None)
        styles[1].pop("pattern", None)
        styles[1].pop("lang", None)
        styles[6].pop("font", None)
        styles[7].pop("font", None)
        config["style_rules"] = config.pop("styles")
    original = deepcopy(config)
    store = FormatProfileStore(tmp_path / "profiles.db")
    store.create("wusr_profile_tail", "别名", config)
    raw = store.active_profile("wusr_profile_tail")["format_config"]
    with sqlite3.connect(tmp_path / "profiles.db") as db:
        stored = json.loads(db.execute("SELECT config_json FROM format_profiles").fetchone()[0])
    assert config == original == stored
    assert raw["page"]["grid_align"] == "只指定行网格"
    assert raw["global"] == original["global"]
    assert "style_rules" in raw or canonical
    rules, settings, features = load_rules_and_settings(raw)
    assert NativePageSettings.from_profile(settings, rules).grid_type == ("default" if canonical else "lines")
    assert (settings.space_before_line, settings.space_after_line) == ((0, 0) if canonical else (0.5, 1))
    assert (settings.page_width_cm, settings.page_height_cm) == ((21, 29.7) if canonical else (29.7, 42))
    assert settings.line_spacing_value == (28 if canonical else 28.5)
    assert settings.margin_top_cm == (3.7 if canonical else 3.5)
    assert features["numbered_bold_enabled"] is not canonical
    assert rules[6].font == ("Times New Roman" if canonical else "Arial")
    assert rules[6].font_size_explicit is canonical
    assert not rules[7].font_size_explicit
    assert rules[17].alignment == ("左对齐" if canonical else "右对齐")
    if not canonical:
        assert rules[1].numbering_pattern == "第一章"
        assert rules[1].language == "中文数字"
    # Raw read-only background data takes the same path, even without UI save.
    fmt, _ = _plan(tmp_path, original)
    assert fmt[3]["CharacterUnitFirstLineIndent"] == (0 if canonical else 1.5)
    assert fmt[3]["CharacterUnitLeftIndent"] == (0 if canonical else 3.5)
    assert fmt[3]["CharacterUnitRightIndent"] == (0 if canonical else 1)
    assert fmt[3]["LineUnitBefore"] == (0 if canonical else 0.5)
    assert fmt[3]["LineUnitAfter"] == (0 if canonical else 1)


def test_legacy_aliases_validate_before_save_and_null_is_not_a_default(tmp_path):
    store = FormatProfileStore(tmp_path / "profiles.db")
    owner = "wusr_profile_tail"
    with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_CONFIG_INVALID"):
        store.create(owner, "旧格式", {"page": {"line_spacing": "28.01磅"}})
    assert store.active_profile(owner) is None
    store.save_system_override(owner, {"global": {"number": {"font": "Arial", "size": "五号"}}})
    assert store.system_override(owner)["format_config"]["styles"][6] == {"font": "Arial", "size": "五号"}
    with sqlite3.connect(tmp_path / "profiles.db") as db:
        db.execute("UPDATE format_system_override SET config_json='null'")
    with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_DATABASE_FAILED"):
        store.system_override(owner)


@pytest.mark.parametrize("mode", ["default", "off", "custom"])
@pytest.mark.parametrize("native_list", [False, True])
def test_strict_heading_and_punctuation_never_authorize_text_replacement(tmp_path, mode, native_list):
    config = load_active_format_profile()["format_config"]
    if mode == "off":
        config["numbering"]["enabled"] = config["punctuation"]["enabled"] = False
    if mode == "custom":
        for i, pattern in enumerate(("第一章", "一、", "（一）", "1."), 1):
            config["styles"][i]["pattern"] = pattern
    source, out = tmp_path / "input.docx", tmp_path / "reference.docx"
    doc = Document()
    for text in (*_TEXTS[:2], "一、工作安排"):
        doc.add_paragraph(text)
    if native_list:
        _add_native_heading2_numbering(doc, "自动编号二级标题")
    else:
        doc.add_paragraph("（一）工作内容")
    for text in ("1.具体内容", "（1）工作事项", "请各单位认真核对:内容是否完整?", *_TEXTS[3:]):
        doc.add_paragraph(text)
    doc.save(source)
    before = source.read_bytes()
    texts = [p.text for p in doc.paragraphs]
    snapshot = _host(texts)
    result = format_current_document(
        str(source), str(out), operation_id="numbers", log_dir=tmp_path, request_id="numbers-test",
        format_config=config, host_snapshot=snapshot, strict_source_trial=True,
        capture_native_provenance=True, recognition_relay=lambda doc, _kind: doc,
    )

    def plan():
        return build_native_format_plan(
            source, out, result.export_stats, host_snapshot=snapshot, host_generation=1,
            document_identity=snapshot["document_identity"], document_revision="test-flat-opc",
            enable_native_grid=True, enable_verified_page_boxes=True,
        )

    if native_list:
        # No live list witness: retain the native glyph, text and inherited
        # styles, while the other source paragraphs remain format candidates.
        original = Document(source)
        assert original.paragraphs[3]._p.xpath("./w:pPr/w:numPr")
        native_plan = plan()
        assert native_plan["sections"] == []
        assert native_plan["page_boxes"]
        assert not native_plan.get("preserve_section_layout")
        assert native_plan["numbering"] == {"groups": [], "held": [3]}
        assert {row["source_index"] for row in native_plan["paragraphs"]} == set(range(len(texts))) - {3}
        assert original.paragraphs[3].style.style_id not in {s["style_id"] for s in native_plan["styles"]}
        assert verify_numbering_receipt(Document(source), original, native_plan["numbering"]) == {}
        changed = Document(source)
        changed.paragraphs[3].add_run("unexpected")
        with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
            verify_numbering_receipt(Document(source), changed, native_plan["numbering"])
    else:
        assert [p.text for p in Document(out).paragraphs] == texts
        assert [row["style_id"] for row in plan()["paragraphs"][2:6]] == [
            "Heading1", "Heading2", "Heading3", "Heading4",
        ]
    assert source.read_bytes() == before
