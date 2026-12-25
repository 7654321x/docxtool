"""Profile → public Web DOCX output; re-open the file, not just the rule model."""

import base64
import json

import pytest
from docx import Document
from docx.oxml.ns import qn

from docxtool.application.official_document import format_official_document
from docxtool.document.configuration.validation import load_default_format_config
from docxtool.web.format_request import decode_format_config


_NOTICE = [
    "关于开展社区公共服务专项核查的通知", "各社区服务站：", "一、工作目标", "（一）核查工作范围",
    "1. 核查重点", "（1）登记核查结果", "第1项核查记录。各单位应对照登记材料逐项复核，及时补充缺失信息。",
    "附件：1. 公共服务核查清单", "2. 问题整改记录表", "社区公共服务中心", "2026年12月10日",
]


def _export(tmp_path, config, lines=_NOTICE):
    source, output = tmp_path / "source.docx", tmp_path / "output.docx"
    document = Document()
    for line in lines:
        document.add_paragraph(line)
    document.save(source)
    header = base64.urlsafe_b64encode(json.dumps(config, ensure_ascii=False).encode()).decode().rstrip("=")
    profile = decode_format_config(
        {"X-Format-Config": header, "X-Format-Config-Encoding": "base64url-json"},
        max_header_bytes=96 * 1024, max_json_bytes=64 * 1024,
    )
    format_official_document(source, output, format_config=profile, processing_strategy="strict")
    result = Document(output)
    assert [p.text for p in result.paragraphs] == lines
    return result


@pytest.mark.parametrize(("choice", "kind"), [
    ("文字对齐字符网络", "linesAndChars"), ("只指定行网格", "lines"),
    ("只指定字符网格", "snapToChars"), ("无网格", "default"),
])
def test_web_grid_uses_the_requested_mode(tmp_path, choice, kind):
    config = load_default_format_config()
    config["page"]["grid_alignment"] = choice
    section = _export(tmp_path, config).sections[0]._sectPr
    grid, = section.findall(qn("w:docGrid"))
    assert grid.get(qn("w:type")) == kind
    assert (grid.get(qn("w:charSpace")) is not None) == (kind in {"linesAndChars", "snapToChars"})
    assert (grid.get(qn("w:linePitch")) is not None) == (kind != "default")


def _spacing(p):
    spacing = p._p.pPr.spacing
    return (spacing.get(qn("w:beforeLines")), spacing.get(qn("w:afterLines")))


def test_web_indents_spacing_and_signature_take_explicit_values_before_automatic_rules(tmp_path):
    config = load_default_format_config()
    config["page"].update(space_before_line=1.5, space_after_line=1)
    config["signature_block"] = {"mode": "with_seal"}
    rows = config["styles"]
    rows[10].update(align="右对齐", indent=1.5, left_indent=1)
    rows[2].update(spacing_before=0, spacing_after=0.5)
    rows[3].update(spacing_before_follow_global=True, spacing_after_follow_global=True)
    rows[4].pop("spacing_before", None)
    rows[4].update(spacing_after=0.75)
    rows[22].update(right_indent=0, spacing_before=1.25, spacing_after=0)
    rows[23].update(right_indent=1.5)
    doc = _export(tmp_path, config)
    ps = doc.paragraphs
    assert ps[1].style.style_id == "DCT-Recipient"
    for ppr in (ps[1]._p.pPr, ps[1].style.element.pPr):
        assert ppr.find(qn("w:jc")).get(qn("w:val")) == "right"
        assert ppr.ind.get(qn("w:firstLineChars")) == "150"
        assert ppr.ind.get(qn("w:leftChars")) == "100"
    assert [_spacing(ps[i]) for i in (3, 4, 5, 9)] == [
        ("0", "50"), ("150", "100"), ("0", "75"), ("125", "0"),
    ]
    assert [p._p.pPr.ind.get(qn("w:rightChars")) for p in ps[-2:]] == ["0", "150"]


def test_web_glossary_uses_title_then_keyword_and_explanation_from_profile(tmp_path):
    config = load_default_format_config()
    config["styles"][0].update(font="宋体", size="小三", bold=True, spacing_before=0.5)
    config["styles"][16].update(glossary_label_font="幼圆", font="微软雅黑", size="四号", bold=True,
                                spacing_before=1.5, spacing_after=1, line_spacing_pt=26)
    lines = _NOTICE[:7] + ["名词解释", "登记：记录服务信息。", "核查：信用核查。"]
    ps = _export(tmp_path, config, lines).paragraphs
    assert ps[-3].style.style_id == "DCT-Title"
    assert ps[-3].paragraph_format.page_break_before
    assert _spacing(ps[-3]) == _spacing(ps[0])
    assert (ps[-3].runs[0].font.name, ps[-3].runs[0].font.size.pt) == ("宋体", 15)
    for p in ps[-2:]:
        assert _spacing(p) == ("150", "100")
        assert p.paragraph_format.line_spacing.pt == 26
        assert [(r.font.name, r.font.size.pt, r.bold) for r in p.runs if r.text] == [
            ("幼圆", 14, True), ("微软雅黑", 14, True),
        ]


def test_web_applies_global_fonts_once_after_structure_and_style_cleanup(tmp_path, monkeypatch):
    from docxtool.document.engine import core

    events = []

    def track(name):
        original = getattr(core, name)

        def traced(*args, **kwargs):
            events.append((name, args[0]._p if name == "_apply_digit_latin_font" else None))
            return original(*args, **kwargs)

        monkeypatch.setattr(core, name, traced)

    structural_steps = ("apply_letterhead", "apply_signature_block", "apply_page_number",
                        "_enforce_body_paragraph_invariants")
    for name in (*structural_steps, "_apply_digit_latin_font"):
        track(name)
    config = load_default_format_config()
    config["styles"][6].update(font="Arial", size="四号")
    config["styles"][7].update(font="Calibri", size="五号")
    config["styles"][8].update(font="宋体")
    body = "第29项核查记录，系统代号ABC，中文保持原样。"
    result = _export(tmp_path, config, _NOTICE[:6] + [body, *_NOTICE[7:]])
    font_targets = [target for stage, target in events if stage == "_apply_digit_latin_font"]
    assert len(font_targets) == len(set(font_targets)) == len(result.paragraphs)
    first_font = next(i for i, (stage, _) in enumerate(events) if stage == "_apply_digit_latin_font")
    assert all(events.index((step, None)) < first_font for step in structural_steps)
    runs = next(p.runs for p in result.paragraphs if p.text == body)
    overrides = {
        r.text: (r._r.rPr.rFonts.get(qn("w:ascii")), r.font.size.pt)
        for r in runs if r.text in {"29", "ABC"}
    }
    assert overrides == {"29": ("Arial", 14), "ABC": ("Calibri", 10.5)}
