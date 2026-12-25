"""Exercise key-value style selection using real profile, Engine and native plan data."""

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

from docxtool.document.configuration.validation import load_rules_and_settings, validate_format_config
from docxtool.document.engine import export_doc
from docxtool.document.errors import ConfigValidationError
from docxtool.document.importer import DocumentData, ParagraphData, ParagraphFeatures
from docxtool.document.normalization.render_effects import prepare_render_effects
from tests.wps.test_wps_profile_paragraphs import _plan, _profile
from tests.wps.test_wps_profile_tail import _roundtrip

_TEXTS = [
    "关于开展社区服务工作的通知", "各社区服务站：", "一、工作安排",
    "请各单位按要求报送相关资料。", "联系人：张三", "责任单位：社区服务中心",
    "一是提高认识。后续工作请尽快完成。",
]
_FORMAT = ("Alignment", "CharacterUnitFirstLineIndent", "CharacterUnitLeftIndent",
           "CharacterUnitRightIndent", "LineUnitBefore", "LineUnitAfter", "LineSpacing")


def _config(enabled):
    config = _profile()
    if enabled is not None:
        config.setdefault("features", {})["key_value_follow_body"] = enabled
    config["styles"][5].update(font="楷体_GB2312", size="四号", bold=False, align="右对齐",
                               indent=0.5, left_indent=1.5, right_indent=3,
                               spacing_before=0.75, spacing_after=1.5, line_spacing_pt=24.5)
    return config


def _layout(row):
    return tuple(row["format"][key] for key in _FORMAT)


@pytest.mark.parametrize("enabled", [None, False, True])
def test_real_recognition_preserves_text_and_honors_local_template(tmp_path, enabled):
    saved = _roundtrip(tmp_path, _config(enabled))
    rows = _plan(tmp_path, saved, _TEXTS)
    assert [row["style_id"] for row in rows[:4]] == ["DCT-Title", "DCT-Recipient", "Heading1", "Normal"]
    body = _layout(rows[3])
    assert body == (2, 0.5, 1.5, 3, 0.75, 1.5, 24.5)
    for row in rows[4:6]:
        assert _layout(row) == (body if enabled else (0, 2, 0, 3, 0, 0, 28))
        fonts = [run["font"] for run in row["runs"]]
        assert all(font["NameFarEast"] == "楷体_GB2312" for font in fonts)
        assert all(font["Size"] == (14 if enabled else 16) for font in fonts)
        assert fonts[0]["Bold"] is (not enabled)
        assert fonts[-1]["Bold"] is False
    assert rows[-1]["runs"][0]["font"]["Bold"] is True
    assert rows[-1]["runs"][-1]["font"]["Bold"] is False
    profile_logs = [line for log in (tmp_path / "logs").glob("*.log")
                    for line in log.read_text(encoding="utf-8").splitlines() if "键值行=跟随正文" in line]
    assert bool(profile_logs) == bool(enabled)
    assert not any(text in line for line in profile_logs for text in _TEXTS)


def test_key_value_setting_neither_relies_on_nor_reenables_special_bold(tmp_path):
    config = _config(True)
    config["features"]["numbered_bold_enabled"] = False
    rows = _plan(tmp_path, config, _TEXTS)
    assert _layout(rows[4]) == _layout(rows[3])
    assert all(not run["font"]["Bold"] for row in rows[4:] for run in row["runs"])


@pytest.mark.parametrize("profile", ["wps_builtin", "docxtool"])
def test_body_marker_and_repeated_responsibility_follow_profile_on_both_paths(tmp_path, profile):
    rules, settings, _ = load_rules_and_settings(_config(True))
    lines = ["联系人：张三", "责任单位：社区服务中心责任单位：办公室"]
    paragraphs = [
        ParagraphData(lines[0], "body", lines[0], ParagraphFeatures(text=lines[0]),
                      meta={"colon_bold": True, "no_indent": True}),
        ParagraphData(lines[1], "responsibility_line", lines[1], ParagraphFeatures(text=lines[1])),
    ]
    data = DocumentData(paragraphs=paragraphs, filepath="input.docx", strict_preservation=True)
    prepare_render_effects(data, strict_preservation=True)
    path = tmp_path / "rendered.docx"
    export_doc(data, rules, settings, str(path), style_profile=profile)
    out = Document(path)
    assert [p.text for p in out.paragraphs] == lines
    assert [p.type_id for p in paragraphs] == ["body", "responsibility_line"]
    assert out.paragraphs[-1].style.paragraph_format.alignment == WD_ALIGN_PARAGRAPH.RIGHT
    for p in out.paragraphs:
        assert p.alignment == WD_ALIGN_PARAGRAPH.RIGHT
        assert p.paragraph_format.line_spacing == Pt(24.5)
        assert not any(run.bold for run in p.runs)


@pytest.mark.parametrize("bold", [True, False])
def test_explicit_zero_and_weight_for_both_roles(tmp_path, bold):
    cfg = _config(True)
    cfg["styles"][5].update(indent=0, left_indent=0, right_indent=0,
                            spacing_before=0, spacing_after=0, bold=bold)
    rows = _plan(tmp_path, cfg, _TEXTS[3:6], fixed_roles=["body", "key_value_line", "responsibility_line"])
    assert [row["style_id"] for row in rows] == ["Normal", "Normal", "DCT-Responsibility"]
    for row in rows:
        assert _layout(row) == (2, 0, 0, 0, 0, 0, 24.5)
        assert all(run["font"]["Bold"] is bold and run["font"]["Size"] == 14 for run in row["runs"])
        assert row["format"]["FirstLineIndent"] == row["format"]["LeftIndent"] == row["format"]["RightIndent"] == 0


def test_feature_validates_as_boolean_and_defaults_to_legacy_layout():
    with pytest.raises(ConfigValidationError, match="key_value_follow_body"):
        validate_format_config(_config("false"))
    for enabled in (None, False, True):
        rules, _, features = load_rules_and_settings(_config(enabled))
        assert rules[5].key_value_follow_body is features["key_value_follow_body"] is bool(enabled)
