"""Focused unit tests for physical format context and damaged numbering recovery."""

from __future__ import annotations

from types import SimpleNamespace
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
import pytest

from docxtool.document.models.paragraph import ParagraphFeatures as LogicalParagraphFeatures
from docxtool.document.recognition import (
    ParagraphType,
    apply_recognition,
)
from docxtool.document.recognition.context.analyzer import (
    _sibling_indent_conflict,
    analyze_document_context,
)
from docxtool.document.recognition.context.numbering import parse_damaged_heading_ordinal
from docxtool.document.recognition.features import (
    DocumentBlock,
    extract_blocks,
    extract_features,
)
from docxtool.document.recognition.providers.numbering import (
    HeadingRecoveryCandidateProvider,
)
from docxtool.document.text.source_locator import (
    build_segment_features,
    build_unresolved_empty_segment_features,
)
from tests.support.recognition_helpers import (
    _document,
    _paragraph,
    _rules,
)

PT_28_CM = 28 * 12700 / 360000  # Pt(28) in centimeters (≈ 0.9878 cm)


def test_first_line_indent_transfers_from_physical_to_segment_and_recognition() -> None:
    parent = LogicalParagraphFeatures(
        font_name="仿宋",
        font_size_pt=16.0,
        bold=False,
        alignment="left",
        style_name="Normal",
        first_line_indent=PT_28_CM,
        first_line_indent_known=True,
        source_physical_text="推进各项工作任务落地见效。",
    )
    child = build_segment_features(parent, 0, len(parent.source_physical_text), paragraph_index=0)
    assert child.first_line_indent == PT_28_CM
    assert child.first_line_indent_known is True

    empty_child = build_unresolved_empty_segment_features(parent, paragraph_index=1)
    assert empty_child.first_line_indent == PT_28_CM
    assert empty_child.first_line_indent_known is True

    block = DocumentBlock(
        index=0,
        kind="paragraph",
        text="推进各项工作任务落地见效。",
        first_line_indent=PT_28_CM,
        first_line_indent_known=True,
        alignment="left",
        dominant_font_name="仿宋",
        font_size_pt=16.0,
    )
    feature = extract_features(block)
    assert feature.first_line_indent == PT_28_CM
    assert feature.first_line_indent_known is True


def test_raw_alignment_is_preserved_in_recognition_features() -> None:
    center_block = DocumentBlock(
        index=0,
        kind="paragraph",
        text="关于深化改革的指导意见",
        alignment="center",
    )
    center_feature = extract_features(center_block)
    assert center_feature.alignment == "center"
    assert center_feature.is_centered is True

    right_block = DocumentBlock(
        index=1,
        kind="paragraph",
        text="办公厅",
        alignment="right",
    )
    right_feature = extract_features(right_block)
    assert right_feature.alignment == "right"
    assert right_feature.is_centered is False


def test_body_baseline_not_contaminated_by_heading_front_tail() -> None:
    blocks = [
        DocumentBlock(
            index=0,
            kind="paragraph",
            text="关于印发工作方案的通知",
            dominant_font_name="方正小标宋简体",
            font_size_pt=22.0,
            alignment="center",
        ),
        DocumentBlock(
            index=1,
            kind="paragraph",
            text="2026年9月19日",
            dominant_font_name="黑体",
            font_size_pt=16.0,
            alignment="center",
        ),
        DocumentBlock(
            index=2,
            kind="paragraph",
            text="各省、自治区、直辖市人民政府：",
            dominant_font_name="仿宋",
            font_size_pt=16.0,
            alignment="left",
            first_line_indent=0.0,
        ),
        DocumentBlock(
            index=3,
            kind="paragraph",
            text="一、总体要求",
            dominant_font_name="黑体",
            font_size_pt=16.0,
            bold_char_ratio=1.0,
            alignment="left",
            first_line_indent=0.0,
        ),
        DocumentBlock(
            index=4,
            kind="paragraph",
            text="为深入贯彻党中央决策部署，各地区要提高政治站位，强化责任担当，扎实推进各项工作任务落地见效。",
            dominant_font_name="仿宋",
            font_size_pt=16.0,
            first_line_indent=PT_28_CM,
            first_line_indent_known=True,
            alignment="left",
        ),
        DocumentBlock(
            index=5,
            kind="paragraph",
            text="各有关部门要密切配合协同推进，坚持统筹兼顾，确保各项政策措施落到实处取得实效。",
            dominant_font_name="仿宋",
            font_size_pt=16.0,
            first_line_indent=PT_28_CM,
            first_line_indent_known=True,
            alignment="left",
        ),
        DocumentBlock(
            index=6,
            kind="paragraph",
            text="要建立健全长效机制，加强跟踪问效和督促检查，坚决防止形式主义官僚主义，务求取得实效。",
            dominant_font_name="仿宋",
            font_size_pt=16.0,
            first_line_indent=PT_28_CM,
            first_line_indent_known=True,
            alignment="left",
        ),
        DocumentBlock(
            index=7,
            kind="paragraph",
            text="办公厅",
            dominant_font_name="仿宋",
            font_size_pt=16.0,
            alignment="right",
        ),
        DocumentBlock(
            index=8,
            kind="paragraph",
            text="2026年9月19日",
            dominant_font_name="仿宋",
            font_size_pt=16.0,
            alignment="right",
        ),
    ]
    features = [extract_features(b) for b in blocks]
    ctx = analyze_document_context(features)

    assert ctx.format_baseline is not None
    assert ctx.format_baseline.status == "normal"
    assert ctx.format_baseline.body_font == "仿宋"
    assert ctx.format_baseline.body_size_pt == 16.0
    assert ctx.format_baseline.body_indent == pytest.approx(PT_28_CM, rel=1e-3)
    assert ctx.format_baseline.body_indent_known is True
    assert ctx.format_baseline.body_indent_sample_count == 3
    assert ctx.format_baseline.sample_count == 3

    # Heading block (index 3) should exhibit font and bold contrast
    ev3 = ctx.format_evidence(3)
    assert "font-differs-from-body" in ev3
    assert "bold-contrast-high" in ev3


def test_unknown_baseline_indent_does_not_produce_false_indent_evidence() -> None:
    blocks = [
        DocumentBlock(
            index=0,
            kind="paragraph",
            text="为深入贯彻党中央决策部署，各地区要提高政治站位，强化责任担当，扎实推进各项工作任务落地见效。",
            dominant_font_name="仿宋",
            font_size_pt=16.0,
            first_line_indent=0.0,
            first_line_indent_known=False,
            alignment="left",
        ),
        DocumentBlock(
            index=1,
            kind="paragraph",
            text="各有关部门要密切配合协同推进，坚持统筹兼顾，确保各项政策措施落到实处取得实效。",
            dominant_font_name="仿宋",
            font_size_pt=16.0,
            first_line_indent=0.0,
            first_line_indent_known=False,
            alignment="left",
        ),
        DocumentBlock(
            index=2,
            kind="paragraph",
            text="要建立健全长效机制，加强跟踪问效和督促检查，坚决防止形式主义官僚主义，务求取得实效。",
            dominant_font_name="仿宋",
            font_size_pt=16.0,
            first_line_indent=0.0,
            first_line_indent_known=False,
            alignment="left",
        ),
        DocumentBlock(
            index=3,
            kind="paragraph",
            text="一、工作安排",
            dominant_font_name="黑体",
            font_size_pt=16.0,
            first_line_indent=PT_28_CM,
            first_line_indent_known=True,
            alignment="left",
        ),
    ]
    features = [extract_features(b) for b in blocks]
    ctx = analyze_document_context(features)

    # 1. Baseline exists and status is normal
    assert ctx.format_baseline is not None
    assert ctx.format_baseline.status == "normal"
    assert ctx.format_baseline.sample_count == 3

    # 2. Body indent must be marked unknown
    assert ctx.format_baseline.body_indent_known is False
    assert ctx.format_baseline.body_indent_sample_count == 0

    # 3. Known indent paragraph (index 3) must NOT produce false indent evidence
    ev3 = ctx.format_evidence(3)
    assert "indent-differs-from-body" not in ev3
    assert "zero-indent-contrast" not in ev3


def test_weak_body_baseline_when_insufficient_samples() -> None:
    blocks = [
        DocumentBlock(index=0, kind="paragraph", text="关于印发工作方案的通知", alignment="center"),
        DocumentBlock(index=1, kind="paragraph", text="短句一行。", alignment="left"),
    ]
    features = [extract_features(b) for b in blocks]
    ctx = analyze_document_context(features)

    assert ctx.format_baseline is not None
    assert ctx.format_baseline.status == "weak"
    assert ctx.format_baseline.sample_count < 3
    assert "format-baseline-weak" in ctx.format_evidence(0)


def test_damaged_ordinal_produces_recovery_candidate() -> None:
    blocks = [
        DocumentBlock(index=0, kind="paragraph", text="工作情况报告", alignment="center"),
        DocumentBlock(index=1, kind="paragraph", text="前言说明各项重点任务稳步推进，服务质量持续提升。"),
        DocumentBlock(index=2, kind="paragraph", text="一、总体要求", dominant_font_name="黑体", bold_char_ratio=1.0),
        DocumentBlock(index=3, kind="paragraph", text="总体要求的具体内容说明如下，请各单位严格遵照执行。"),
        DocumentBlock(index=4, kind="paragraph", text="二、重点任务", dominant_font_name="黑体", bold_char_ratio=1.0),
        DocumentBlock(index=5, kind="paragraph", text="重点任务的具体内容说明如下，各项措施紧抓落实。"),
        # Damaged numbering: missing pause mark, space delimiter
        DocumentBlock(index=6, kind="paragraph", text="三 保障措施", dominant_font_name="黑体", bold_char_ratio=1.0),
        DocumentBlock(index=7, kind="paragraph", text="保障措施的具体内容说明如下，明确组织领导和后勤保障。"),
        DocumentBlock(index=8, kind="paragraph", text="四、工作要求", dominant_font_name="黑体", bold_char_ratio=1.0),
        DocumentBlock(index=9, kind="paragraph", text="工作要求的具体内容说明如下，做好各项总结报告。"),
    ]
    features = [extract_features(b) for b in blocks]
    assert features[6].heading_shape_level is None

    ord_val, poss_level, damage_ev = parse_damaged_heading_ordinal(features[6])
    assert ord_val == 3
    assert poss_level == 1
    assert damage_ev == "damaged-numbering-space-delimiter"

    ctx = analyze_document_context(features)
    hint = ctx.heading_recovery_hint(6)
    assert hint is not None
    assert hint.level == 1
    assert hint.ordinal == 3
    assert hint.damage_evidence == "damaged-numbering-space-delimiter"

    provider = HeadingRecoveryCandidateProvider()
    context_obj = SimpleNamespace(index=6, document_context=ctx)
    candidates = provider.propose(blocks[6], features[6], context_obj)
    assert len(candidates) == 1
    assert candidates[0].paragraph_type == ParagraphType.HEADING_1
    assert candidates[0].score == 0.85
    assert "heading-family-recovery" in candidates[0].evidence


def test_damaged_heading_recovered_in_end_to_end_recognition() -> None:
    lines = [
        "工作情况报告",
        "各项重点任务稳步推进，服务质量持续提升。",
        "一、总体要求",
        "总体要求的具体内容说明如下，请各单位抓好落实。",
        "二、重点任务",
        "重点任务的具体内容说明如下，各项措施紧抓落实。",
        "三 保障措施",
        "保障措施的具体内容说明如下，明确组织领导和后勤保障。",
        "四、工作要求",
        "工作要求的具体内容说明如下，做好各项总结报告。",
    ]
    paras = [
        _paragraph(lines[0], type_id="title", index=0, alignment="center"),
        _paragraph(lines[1], type_id="body", index=1),
        _paragraph(lines[2], type_id="heading1", index=2, bold_char_ratio=1.0, numbering_prefix="一、"),
        _paragraph(lines[3], type_id="body", index=3),
        _paragraph(lines[4], type_id="heading1", index=4, bold_char_ratio=1.0, numbering_prefix="二、"),
        _paragraph(lines[5], type_id="body", index=5),
        # Damaged heading: initial type_id is explicitly "body", no numbering_prefix
        _paragraph(lines[6], type_id="body", index=6, bold_char_ratio=1.0, numbering_prefix=""),
        _paragraph(lines[7], type_id="body", index=7),
        _paragraph(lines[8], type_id="heading1", index=8, bold_char_ratio=1.0, numbering_prefix="四、"),
        _paragraph(lines[9], type_id="body", index=9),
    ]
    doc = _document(*paras)
    apply_recognition(doc)
    recognized_types = [p.type_id for p in doc.paragraphs]
    assert recognized_types[6] == "heading1"

    diagnostic = doc.recognition_diagnostics["paragraphs"][6]
    assert diagnostic["recognized_type"] == "heading1"
    assert diagnostic["provider"].startswith("heading-recovery")
    assert "heading-family-recovery" in diagnostic["evidence_summary"]

    trace = doc.recognition_diagnostics["candidate_trace"][6]
    assert trace["candidates"][0]["source"] == "heading-recovery"
    assert "heading-family-recovery" in trace["candidates"][0]["evidence"]


def test_document_context_diagnostics_contain_format_baseline_and_recovery_hints() -> None:
    lines = [
        "工作情况报告",
        "各项重点任务稳步推进，服务质量持续提升。",
        "一、总体要求",
        "总体要求的具体内容说明如下，请各单位抓好落实。",
        "二、重点任务",
        "重点任务的具体内容说明如下，各项措施紧抓落实。",
        "三 保障措施",
        "保障措施的具体内容说明如下，明确组织领导和后勤保障。",
        "四、工作要求",
        "工作要求的具体内容说明如下，做好各项总结报告。",
    ]
    paras = [
        _paragraph(lines[0], type_id="title", index=0, alignment="center"),
        _paragraph(lines[1], type_id="body", index=1),
        _paragraph(lines[2], type_id="heading1", index=2, bold_char_ratio=1.0, numbering_prefix="一、"),
        _paragraph(lines[3], type_id="body", index=3),
        _paragraph(lines[4], type_id="heading1", index=4, bold_char_ratio=1.0, numbering_prefix="二、"),
        _paragraph(lines[5], type_id="body", index=5),
        _paragraph(lines[6], type_id="body", index=6, bold_char_ratio=1.0, numbering_prefix=""),
        _paragraph(lines[7], type_id="body", index=7),
        _paragraph(lines[8], type_id="heading1", index=8, bold_char_ratio=1.0, numbering_prefix="四、"),
        _paragraph(lines[9], type_id="body", index=9),
    ]
    doc = _document(*paras)
    apply_recognition(doc)
    doc_context_diag = doc.recognition_diagnostics["document_context"]
    assert "format_baseline" in doc_context_diag
    assert doc_context_diag["format_baseline"] is not None
    assert doc_context_diag["format_baseline"]["status"] in {"normal", "weak"}
    assert "heading_recovery_hints" in doc_context_diag
    assert len(doc_context_diag["heading_recovery_hints"]) == 1
    hint_diag = doc_context_diag["heading_recovery_hints"][0]
    assert hint_diag["position"] == 6
    assert hint_diag["level"] == 1
    assert hint_diag["ordinal"] == 3
    assert hint_diag["damage_evidence"] == "damaged-numbering-space-delimiter"


def test_sibling_format_guards_veto_conflicting_recovery() -> None:
    # 1. Direct unit checks for _sibling_indent_conflict
    # Unknown vs known: do NOT veto
    assert _sibling_indent_conflict(0.0, False, PT_28_CM, True) is False
    assert _sibling_indent_conflict(0.0, True, PT_28_CM, False) is False
    assert _sibling_indent_conflict(0.0, False, PT_28_CM, False) is False
    # Explicit zero vs real body indent Pt(28) ≈ 0.99cm: VETO
    assert _sibling_indent_conflict(0.0, True, PT_28_CM, True) is True
    assert _sibling_indent_conflict(PT_28_CM, True, 0.0, True) is True
    # Two close heading indents (e.g. 0.0 vs 0.08 cm): do NOT veto
    assert _sibling_indent_conflict(0.0, True, 0.08, True) is False
    assert _sibling_indent_conflict(PT_28_CM, True, PT_28_CM + 0.1, True) is False

    # 2. Context integration checks
    base_blocks = [
        DocumentBlock(index=0, kind="paragraph", text="工作情况报告", alignment="center"),
        DocumentBlock(index=1, kind="paragraph", text="前言说明各项重点任务稳步推进。"),
        DocumentBlock(index=2, kind="paragraph", text="一、总体要求", dominant_font_name="黑体", alignment="left", first_line_indent=0.0, first_line_indent_known=True, bold_char_ratio=1.0),
        DocumentBlock(index=3, kind="paragraph", text="总体要求的具体内容说明如下，请各单位严格执行。"),
        DocumentBlock(index=4, kind="paragraph", text="二、重点任务", dominant_font_name="黑体", alignment="left", first_line_indent=0.0, first_line_indent_known=True, bold_char_ratio=1.0),
        DocumentBlock(index=5, kind="paragraph", text="重点任务的具体内容说明如下，各项措施抓好落实。"),
        DocumentBlock(index=6, kind="paragraph", text="三 保障措施", dominant_font_name="黑体", alignment="left", first_line_indent=0.0, first_line_indent_known=True, bold_char_ratio=1.0),
        DocumentBlock(index=7, kind="paragraph", text="保障措施的具体内容说明如下，明确责任推进落实。"),
        DocumentBlock(index=8, kind="paragraph", text="四、工作要求", dominant_font_name="黑体", alignment="left", first_line_indent=0.0, first_line_indent_known=True, bold_char_ratio=1.0),
        DocumentBlock(index=9, kind="paragraph", text="工作要求的具体内容说明如下，做好各项总结报告。"),
    ]

    # Case A: Font conflict (sibling is 黑体, candidate is 仿宋)
    blocks_font_conflict = list(base_blocks)
    blocks_font_conflict[6] = DocumentBlock(
        index=6, kind="paragraph", text="三 保障措施", dominant_font_name="仿宋", alignment="left", first_line_indent=0.0, first_line_indent_known=True, bold_char_ratio=1.0
    )
    ctx_a = analyze_document_context([extract_features(b) for b in blocks_font_conflict])
    assert ctx_a.heading_recovery_hint(6) is None

    # Case B: Alignment conflict (sibling is left, candidate is center)
    blocks_align_conflict = list(base_blocks)
    blocks_align_conflict[6] = DocumentBlock(
        index=6, kind="paragraph", text="三 保障措施", dominant_font_name="黑体", alignment="center", first_line_indent=0.0, first_line_indent_known=True, bold_char_ratio=1.0
    )
    ctx_b = analyze_document_context([extract_features(b) for b in blocks_align_conflict])
    assert ctx_b.heading_recovery_hint(6) is None

    # Case C1: Indent conflict with known real body indent Pt(28) ≈ 0.99cm -> veto!
    blocks_indent_conflict = list(base_blocks)
    blocks_indent_conflict[6] = DocumentBlock(
        index=6, kind="paragraph", text="三 保障措施", dominant_font_name="黑体", alignment="left", first_line_indent=PT_28_CM, first_line_indent_known=True, bold_char_ratio=1.0
    )
    ctx_c1 = analyze_document_context([extract_features(b) for b in blocks_indent_conflict])
    assert ctx_c1.heading_recovery_hint(6) is None

    # Case C2: Candidate indent is unknown -> do NOT veto!
    blocks_indent_unknown = list(base_blocks)
    blocks_indent_unknown[6] = DocumentBlock(
        index=6, kind="paragraph", text="三 保障措施", dominant_font_name="黑体", alignment="left", first_line_indent=PT_28_CM, first_line_indent_known=False, bold_char_ratio=1.0
    )
    ctx_c2 = analyze_document_context([extract_features(b) for b in blocks_indent_unknown])
    assert ctx_c2.heading_recovery_hint(6) is not None

    # Case C3: Sibling has close heading indent (0.05 cm) -> do NOT veto!
    blocks_close_indent = list(base_blocks)
    blocks_close_indent[6] = DocumentBlock(
        index=6, kind="paragraph", text="三 保障措施", dominant_font_name="黑体", alignment="left", first_line_indent=0.05, first_line_indent_known=True, bold_char_ratio=1.0
    )
    ctx_c3 = analyze_document_context([extract_features(b) for b in blocks_close_indent])
    assert ctx_c3.heading_recovery_hint(6) is not None

def test_real_docx_format_transfer(tmp_path) -> None:
    from docx.shared import Pt
    from docxtool.document.importer import DocxImporter

    doc = Document()
    p_title = doc.add_paragraph("关于深化改革的指导意见")
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    p_body = doc.add_paragraph("为进一步深化各项重点领域改革，各地区各部门要坚持求真务实，扎实推进各项任务落实落地。")
    p_body.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p_body.paragraph_format.first_line_indent = Pt(28)

    p_sign = doc.add_paragraph("国务院办公厅")
    p_sign.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    file_path = tmp_path / "test_format_transfer.docx"
    doc.save(str(file_path))

    imported = DocxImporter().load(
        str(file_path),
        _rules(),
        features={"processing": {"strategy": "structural"}},
        recognition_mode="authoritative",
    )

    assert len(imported.paragraphs) == 3
    title_para = imported.paragraphs[0]
    body_para = imported.paragraphs[1]
    sign_para = imported.paragraphs[2]

    assert "center" in title_para.features.alignment.lower()
    assert "justify" in body_para.features.alignment.lower() or "both" in body_para.features.alignment.lower()
    assert body_para.features.first_line_indent > 0.0
    body_indent = body_para.features.first_line_indent
    assert "right" in sign_para.features.alignment.lower()

    blocks = extract_blocks(imported)
    assert len(blocks) == 3
    assert "center" in blocks[0].alignment.lower()
    assert "justify" in blocks[1].alignment.lower() or "both" in blocks[1].alignment.lower()
    assert blocks[1].first_line_indent == body_indent
    assert "right" in blocks[2].alignment.lower()

    recog_features = [extract_features(b) for b in blocks]
    assert "center" in recog_features[0].alignment.lower()
    assert recog_features[0].is_centered is True
    assert "justify" in recog_features[1].alignment.lower() or "both" in recog_features[1].alignment.lower()
    assert recog_features[1].first_line_indent == body_indent
    assert recog_features[1].is_centered is False
    assert "right" in recog_features[2].alignment.lower()
    assert recog_features[2].is_centered is False


def test_ordinary_short_body_does_not_produce_recovery() -> None:
    blocks = [
        DocumentBlock(index=0, kind="paragraph", text="工作情况报告", alignment="center"),
        DocumentBlock(index=1, kind="paragraph", text="前言说明各项重点任务稳步推进。"),
        DocumentBlock(index=2, kind="paragraph", text="一、总体要求", bold_char_ratio=1.0),
        DocumentBlock(index=3, kind="paragraph", text="总体要求正文。"),
        DocumentBlock(index=4, kind="paragraph", text="二、重点任务", bold_char_ratio=1.0),
        DocumentBlock(index=5, kind="paragraph", text="重点任务正文。"),
        # Plain short body without numbering
        DocumentBlock(index=6, kind="paragraph", text="各部门要认真做好相关配合工作。"),
        DocumentBlock(index=7, kind="paragraph", text="后续补充说明。"),
        DocumentBlock(index=8, kind="paragraph", text="三、工作要求", bold_char_ratio=1.0),
        DocumentBlock(index=9, kind="paragraph", text="工作要求正文。"),
    ]
    features = [extract_features(b) for b in blocks]
    ctx = analyze_document_context(features)
    assert ctx.heading_recovery_hint(6) is None


def test_unnumbered_short_heading_in_v1_does_not_produce_recovery() -> None:
    blocks = [
        DocumentBlock(index=0, kind="paragraph", text="工作情况报告", alignment="center"),
        DocumentBlock(index=1, kind="paragraph", text="前言说明各项重点任务稳步推进。"),
        DocumentBlock(index=2, kind="paragraph", text="一、总体要求", bold_char_ratio=1.0),
        DocumentBlock(index=3, kind="paragraph", text="总体要求正文。"),
        DocumentBlock(index=4, kind="paragraph", text="二、重点任务", bold_char_ratio=1.0),
        DocumentBlock(index=5, kind="paragraph", text="重点任务正文。"),
        # Unnumbered title-like line: v1 strictly skips this
        DocumentBlock(index=6, kind="paragraph", text="保障措施", bold_char_ratio=1.0),
        DocumentBlock(index=7, kind="paragraph", text="保障措施说明正文。"),
        DocumentBlock(index=8, kind="paragraph", text="三、工作要求", bold_char_ratio=1.0),
        DocumentBlock(index=9, kind="paragraph", text="工作要求正文。"),
    ]
    features = [extract_features(b) for b in blocks]
    ctx = analyze_document_context(features)
    assert ctx.heading_recovery_hint(6) is None


def test_negative_evidence_paragraphs_do_not_produce_recovery() -> None:
    candidates = [
        "三、2026年9月19日",
        "三、各部门：",
        "三 办公厅",
        "三、附件：关于有关事项的说明",
        "三 会议时间：下午两点",
        "三 保障措施。",
    ]
    for text in candidates:
        blocks = [
            DocumentBlock(index=0, kind="paragraph", text="工作情况报告", alignment="center"),
            DocumentBlock(index=1, kind="paragraph", text="前言说明。"),
            DocumentBlock(index=2, kind="paragraph", text="二、重点任务", bold_char_ratio=1.0),
            DocumentBlock(index=3, kind="paragraph", text="重点任务正文。"),
            DocumentBlock(index=4, kind="paragraph", text=text, bold_char_ratio=1.0),
            DocumentBlock(index=5, kind="paragraph", text="后续正文说明。"),
            DocumentBlock(index=6, kind="paragraph", text="四、工作要求", bold_char_ratio=1.0),
            DocumentBlock(index=7, kind="paragraph", text="工作要求正文。"),
        ]
        features = [extract_features(b) for b in blocks]
        ctx = analyze_document_context(features)
        assert ctx.heading_recovery_hint(4) is None, f"Failed for {text}"
