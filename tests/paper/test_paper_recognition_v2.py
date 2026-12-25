from __future__ import annotations

from copy import deepcopy
from dataclasses import replace

from docx import Document as DocxDocument
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
import pytest

from apps.paper.core.models import DocumentData, ParagraphData
from apps.paper.recognition.candidates import _merge_candidates
from apps.paper.recognition.decoder import decode_document
from apps.paper.engine.classifier import classify_document
from apps.paper.engine.docx_reader import read_docx
from apps.paper.recognition import (
    PaperRecognitionV2Error,
    PaperPhysicalFacts,
    PaperCandidate,
    build_document_context,
    extract_features,
    generate_candidates,
    recognize_shadow,
    review_shadow,
)
from apps.paper.service import PaperNodeKind, PaperService
from apps.paper.templates import load_template


def _document(*items: str | tuple[str, dict]) -> DocumentData:
    paragraphs = []
    for index, item in enumerate(items):
        if isinstance(item, tuple):
            text, extra = item
        else:
            text, extra = item, {}
        paragraphs.append(
            ParagraphData(
                id=f"p{index}",
                text=text,
                type_id="body",
                meta={"raw_text": text, **extra},
            )
        )
    return DocumentData(paragraphs=paragraphs)


def test_features_preserve_facts_and_use_template_heading_rules() -> None:
    document = _document(
        "第一章 绪论",
        "1.1 研究背景",
        "1.1.1 研究目的",
        "1.1.1.1 研究方法",
        "[12] 张三……",
        ("目录项\t7", {"container_kind": "toc", "toc_level": 2}),
        "普通正文。",
    )
    before = deepcopy(document)

    features = extract_features(document, load_template("science_general"))

    assert features[0].heading_number_prefix == "第一章 "
    assert features[0].numeric_heading_level == 1
    assert features[1].heading_number_prefix == "1.1 "
    assert features[1].numeric_heading_level == 2
    assert features[2].numeric_heading_level == 3
    assert features[3].numeric_heading_level == 4
    assert features[4].reference_number_prefix == "[12]"
    assert features[5].is_in_toc_container is True
    assert features[5].toc_level == 2
    assert features[6].ends_with_sentence_punctuation is True
    assert document == before


def test_candidates_keep_competing_heading_toc_and_body_evidence() -> None:
    document = _document(("1.1 研究背景", {"container_kind": "toc", "toc_level": 2}))
    features = extract_features(document, load_template("science_general"))

    candidates = generate_candidates(features, load_template("science_general"))[0]
    candidate_types = {candidate.type_id for candidate in candidates}

    assert {"heading2", "toc2", "body"} <= candidate_types
    assert all(candidate.source and candidate.evidence for candidate in candidates)
    assert document.paragraphs[0].type_id == "body"


@pytest.mark.parametrize(
    ("raw_text", "metadata", "expected_type"),
    [
        ("西南政法大学", {}, "cover"),
        ("器官捐献机制研究示例", {}, "title"),
        ("关键词：器官捐献", {}, "chinese_abstract_key"),
        ("Keywords: organ donation", {}, "english_abstract_key"),
        ("Abstract: English abstract body", {}, "english_abstract_body"),
        ("附录 A", {}, "appendix_subheading"),
        ("图1 研究流程", {}, "figure"),
        ("表1 样本信息", {}, "table"),
        ("(1)", {}, "equation"),
        ("作者签名：", {}, "signature"),
        ("2026年8月31日", {}, "date"),
        ("中文著作", {}, "references_category"),
    ],
)
def test_candidates_express_directly_identifiable_paper_types(
    raw_text: str, metadata: dict, expected_type: str
) -> None:
    document = _document((raw_text, metadata))
    features = extract_features(document, load_template("science_general"))

    candidates = generate_candidates(features, load_template("science_general"))[0]

    candidate = next(
        candidate for candidate in candidates if candidate.type_id == expected_type
    )
    assert candidate.source
    assert candidate.evidence


def test_toc_container_infers_numbering_level_without_rendered_layout() -> None:
    document = _document(("1.1 研究背景", {"container_kind": "toc"}))

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[0].type_id == "toc2"


def test_explicit_word_toc_field_keeps_structural_type_in_shadow() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(
                id="p0",
                text="目录",
                type_id="toc_field",
                meta={
                    "raw_text": "目录",
                    "container_kind": "toc",
                    "field_instructions": 'TOC \\o "1-3"',
                },
            )
        ]
    )

    features = extract_features(document, load_template("science_general"))
    result = recognize_shadow(document, load_template("science_general"))

    field_candidates = result.candidates[0]
    field_candidate = next(candidate for candidate in field_candidates if candidate.type_id == "toc_field")
    assert field_candidate.hard is True
    assert field_candidate.source == "toc-field"
    assert features[0].field_instructions.upper().startswith("TOC")
    assert features[0].is_in_toc_container is True
    assert result.nodes[0].type_id == "toc_field"
    assert result.comparison[0].shadow_type == "toc_field"
    assert result.comparison[0].same is True


@pytest.mark.parametrize(
    ("raw_text", "expected_type"),
    [("1.1 研究背景", "toc2"), ("1.1.1 研究目的", "toc3")],
)
def test_toc_numbering_fact_overrides_stale_legacy_level(
    raw_text: str, expected_type: str
) -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(
                id="p0",
                text=raw_text,
                type_id="toc1",
                meta={
                    "raw_text": raw_text,
                    "container_kind": "toc",
                    "toc_level": 1,
                },
            )
        ]
    )

    features = extract_features(document, load_template("science_general"))
    result = recognize_shadow(document, load_template("science_general"))

    assert features[0].numeric_heading_level == int(expected_type[-1])
    assert result.nodes[0].type_id == expected_type


def test_shadow_toc_level_does_not_use_stale_legacy_toc_metadata() -> None:
    document = _document(
        ("未编号目录项", {"container_kind": "toc", "toc_level": 3}),
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[0].type_id == "toc1"


@pytest.mark.parametrize(
    ("template_id", "headings"),
    [
        (
            "xizheng",
            ("第一章 绪论", "一、研究背景", "（一）研究目的", "1. 研究方法"),
        ),
        (
            "science_general",
            ("第1章 绪论", "1.1 研究背景", "1.1.1 研究目的", "1.1.1.1 研究方法"),
        ),
    ],
)
def test_shadow_decoder_recognizes_template_heading_family(
    template_id: str, headings: tuple[str, ...]
) -> None:
    document = _document(*headings)

    result = recognize_shadow(document, load_template(template_id))

    assert [node.type_id for node in result.nodes] == [
        "heading1",
        "heading2",
        "heading3",
        "heading4",
    ]


def test_case_a_toc_and_body_same_text_decode_differently() -> None:
    document = _document(
        "目录",
        "1 绪论 ........ 1",
        "1.1 研究背景 ... 2",
        "1.2 研究意义 ... 4",
        "1 绪论",
        "正文内容。",
        "1.1 研究背景",
        "正文内容。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.context.toc_positions == (0, 1, 2, 3)
    assert result.nodes[2].type_id == "toc2"
    assert result.nodes[6].type_id == "heading2"
    assert result.nodes[2].type_id != result.nodes[6].type_id


def test_case_b_unnumbered_heading_is_candidate_but_not_forced() -> None:
    document = _document(
        "第一章 绪论",
        ("研究方法", {"style_name": "Heading 2"}),
    )

    result = recognize_shadow(document, load_template("science_general"))
    second_candidates = result.candidates[1]

    assert any(candidate.type_id == "heading2" for candidate in second_candidates)
    assert result.nodes[1].type_id == "body"


def test_case_c_reference_sequence_stops_at_acknowledgments() -> None:
    document = _document(
        "参考文献",
        "[1] 第一条文献。",
        "[2] 第二条文献。",
        "[3] 第三条文献。",
        "致谢",
        "致谢正文。",
    )

    result = recognize_shadow(document, load_template("xizheng"))

    assert [node.type_id for node in result.nodes] == [
        "references",
        "references_entry",
        "references_entry",
        "references_entry",
        "acknowledgments",
        "acknowledgments_body",
    ]


def test_conclusion_anchor_ends_reference_range_before_conclusion() -> None:
    document = _document(
        "参考文献",
        "[1] 文献",
        "结论",
        "1. 编号正文",
        "[2] 结论后的文本",
    )

    result = recognize_shadow(document, load_template("xizheng"))

    assert result.context.anchor("conclusion") == 2
    assert result.context.reference_positions == (0, 1)


def test_case_d_inline_citation_is_not_a_reference_entry() -> None:
    document = _document("第一章 绪论", "已有研究表明[1]该方法有效。")

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[1].type_id == "body"
    assert not any(candidate.type_id == "references_entry" for candidate in result.candidates[1])


def test_case_e_abstract_requires_exact_front_matter_title() -> None:
    document = _document(
        "摘要",
        "中文摘要正文。",
        "Abstract",
        "English abstract body.",
        "第一章 绪论",
        "Abstract Factory",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[2].type_id == "english_abstract"
    assert result.nodes[5].type_id == "body"


def test_case_f_introduction_is_distinct_from_toc_and_main_heading() -> None:
    document = _document(
        "目录",
        "引言",
        "引言正文。",
        "第一章 绪论",
        "正文内容。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[1].type_id == "introduction"
    assert result.nodes[2].type_id in {"introduction_body", "body"}
    assert result.nodes[3].type_id == "heading1"
    assert result.nodes[1].type_id != "toc1"


def test_front_matter_without_main_heading_does_not_invent_body_anchor() -> None:
    document = _document(
        "学校名称",
        "论文题目",
        "摘要",
        "中文摘要正文。",
        "Abstract",
        "English abstract body.",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.context.body_anchor is None
    assert result.nodes[2].type_id == "chinese_abstract"
    assert result.nodes[4].type_id == "english_abstract"


def test_main_heading_provides_body_anchor_after_front_matter() -> None:
    document = _document("摘要", "Abstract", "第一章 绪论", "正文内容。")

    result = recognize_shadow(document, load_template("xizheng"))

    assert result.context.body_anchor == 2
    assert result.nodes[2].type_id == "heading1"


def test_shadow_pipeline_does_not_mutate_official_document_data() -> None:
    document = _document("第一章 绪论", "1.1 研究背景", "正文内容。")
    before = deepcopy(document)

    recognize_shadow(document, load_template("science_general"))

    assert document == before


def test_shadow_failure_does_not_change_official_service_result(tmp_path, monkeypatch) -> None:
    source = tmp_path / "paper.docx"
    document = DocxDocument()
    document.add_paragraph("第一章 绪论")
    document.add_paragraph("正文内容。")
    document.save(source)

    def fail_shadow(*_args, **_kwargs):
        raise PaperRecognitionV2Error("TEST_SHADOW_FAILURE")

    monkeypatch.setattr("apps.paper.service.recognize_shadow", fail_shadow)

    analysis = PaperService().analyze(source, "science_general")

    assert [node.kind for node in analysis.nodes] == [
        PaperNodeKind.HEADING,
        PaperNodeKind.BODY,
    ]


def _authoritative_nodes(source, template_id: str):
    config = load_template(template_id)
    document = classify_document(read_docx(source, config), config)
    return tuple(PaperService._build_nodes(document))


def test_shadow_runtime_error_isolated_from_authoritative_nodes(tmp_path, monkeypatch) -> None:
    source = tmp_path / "paper.docx"
    document = DocxDocument()
    document.add_paragraph("第一章 绪论")
    document.add_paragraph("正文内容。")
    document.save(source)

    def fail_shadow(*_args, **_kwargs):
        raise RuntimeError("shadow crashed")

    monkeypatch.setattr("apps.paper.service.recognize_shadow", fail_shadow)

    analysis = PaperService().analyze(source, "xizheng")

    assert analysis.nodes == _authoritative_nodes(source, "xizheng")


def test_shadow_logging_error_isolated_from_authoritative_nodes(tmp_path, monkeypatch) -> None:
    source = tmp_path / "paper.docx"
    document = DocxDocument()
    document.add_paragraph("第一章 绪论")
    document.add_paragraph("正文内容。")
    document.save(source)

    def fail_logging(_shadow):
        raise RuntimeError("shadow logging crashed")

    monkeypatch.setattr(PaperService, "_log_shadow_result", fail_logging)

    analysis = PaperService().analyze(source, "xizheng")

    assert analysis.nodes == _authoritative_nodes(source, "xizheng")


def test_shadow_heading_decision_ignores_legacy_type_observation() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(
                id="p0",
                text="1.1 研究背景",
                type_id="body",
                meta={"raw_text": "1.1 研究背景"},
            )
        ]
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[0].type_id == "heading2"


def test_physical_word_facts_drive_shadow_heading_without_legacy_or_style_regex(
    tmp_path,
) -> None:
    source = tmp_path / "physical-heading.docx"
    document = DocxDocument()
    document.styles.add_style("Custom Paper Style", WD_STYLE_TYPE.PARAGRAPH)
    custom_style = document.styles["Custom Paper Style"]
    custom_style.font.size = Pt(14)
    custom_style.font.bold = True
    paragraph = document.add_paragraph("自定义结构标题")
    paragraph.style = "Custom Paper Style"
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    outline = OxmlElement("w:outlineLvl")
    outline.set(qn("w:val"), "1")
    paragraph._p.get_or_add_pPr().append(outline)
    document.save(source)

    config = load_template("science_general")
    read_document = read_docx(source, config)
    facts = read_document.paragraphs[0].meta["physical_facts"]
    assert isinstance(facts, PaperPhysicalFacts)
    assert facts.style_name == "Custom Paper Style"
    assert facts.alignment == "center"
    assert facts.font_size == 14.0
    assert facts.bold is True
    assert facts.outline_level == 2

    features = extract_features(read_document, config)
    assert features[0].outline_level == 2
    result = recognize_shadow(read_document, config)

    assert read_document.paragraphs[0].type_id == "body"
    assert result.nodes[0].type_id == "heading2"
    outline_candidate = next(
        candidate
        for candidate in result.candidates[0]
        if candidate.source == "word-outline-level"
    )
    assert "word-outline-level" in outline_candidate.evidence


def test_shadow_body_decision_ignores_legacy_heading_type() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(
                id="p0",
                text="普通正文。",
                type_id="heading2",
                meta={"raw_text": "普通正文。"},
            )
        ]
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[0].type_id == "body"
    assert not any(candidate.type_id == "heading2" for candidate in result.candidates[0])


def test_shadow_toc_context_uses_physical_facts_when_legacy_type_is_wrong() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(
                id="p0",
                text="目录",
                type_id="body",
                meta={"raw_text": "目录"},
            ),
            ParagraphData(
                id="p1",
                text="1.1 研究背景",
                type_id="heading4",
                meta={"raw_text": "1.1 研究背景", "container_kind": "toc"},
            ),
        ]
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[1].type_id == "toc2"
    assert result.context.toc_positions == (0, 1)


def test_shadow_reference_range_uses_title_and_prefix_facts_when_legacy_is_wrong() -> None:
    document = DocumentData(
        paragraphs=[
            ParagraphData(
                id="p0",
                text="参考文献",
                type_id="body",
                meta={"raw_text": "参考文献"},
            ),
            ParagraphData(
                id="p1",
                text="[1] 第一条文献。",
                type_id="heading2",
                meta={"raw_text": "[1] 第一条文献。"},
            ),
        ]
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.context.reference_positions == (0, 1)
    assert [node.type_id for node in result.nodes] == ["references", "references_entry"]


def test_stateful_decoder_propagates_abstract_bodies_and_closes_on_keywords() -> None:
    document = _document(
        "摘要",
        "中文摘要正文。",
        "关键词：器官捐献",
        "Abstract",
        "English abstract body.",
        "Keywords: organ donation",
        "第一章 绪论",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "chinese_abstract",
        "chinese_abstract_body",
        "chinese_abstract_key",
        "english_abstract",
        "english_abstract_body",
        "english_abstract_key",
        "heading1",
    ]


def test_declaration_and_authorization_do_not_block_following_abstract() -> None:
    document = _document(
        "独创性声明",
        "本人郑重声明……",
        "版权授权书",
        "本人同意学校使用……",
        "摘要",
        "中文摘要正文。",
        "关键词：器官捐献",
        "Abstract",
        "English abstract body.",
        "Keywords: organ donation",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "originality_statement",
        "originality_statement_body",
        "authorization",
        "authorization_body",
        "chinese_abstract",
        "chinese_abstract_body",
        "chinese_abstract_key",
        "english_abstract",
        "english_abstract_body",
        "english_abstract_key",
    ]


def test_complete_typical_paper_skeleton_decodes_all_major_sections() -> None:
    document = _document(
        "某某大学",
        "器官捐献机制研究示例",
        "摘要",
        "中文摘要正文",
        "关键词：器官捐献",
        "Abstract",
        "English abstract body",
        "Keywords: organ donation",
        "目录",
        "1 绪论 ........ 1",
        "1.1 研究背景 ...... 2",
        "引言",
        "引言正文",
        "第一章 绪论",
        "正文内容",
        "结论",
        "结论正文",
        "参考文献",
        "中文著作",
        "[1] 第一条文献",
        "致谢",
        "致谢正文",
        "附录",
        "附录 A",
        "附录正文",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "cover",
        "title",
        "chinese_abstract",
        "chinese_abstract_body",
        "chinese_abstract_key",
        "english_abstract",
        "english_abstract_body",
        "english_abstract_key",
        "toc",
        "toc1",
        "toc2",
        "introduction",
        "introduction_body",
        "heading1",
        "body",
        "conclusion",
        "conclusion_body",
        "references",
        "references_category",
        "references_entry",
        "acknowledgments",
        "acknowledgments_body",
        "appendix",
        "appendix_subheading",
        "appendix_body",
    ]


def test_stateful_decoder_propagates_main_section_bodies() -> None:
    document = _document(
        "引言",
        "引言正文。",
        "第一章 绪论",
        "正文内容。",
        "结论",
        "结论正文。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "introduction",
        "introduction_body",
        "heading1",
        "body",
        "conclusion",
        "conclusion_body",
    ]


def test_stateful_decoder_keeps_references_active_across_unmarked_entries() -> None:
    document = _document(
        "参考文献",
        "中文著作",
        "普通文献文本",
        "普通文献文本",
        "致谢",
        "致谢正文。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "references",
        "references_category",
        "references_entry",
        "references_entry",
        "acknowledgments",
        "acknowledgments_body",
    ]


def test_stateful_decoder_keeps_appendix_active_across_subheading() -> None:
    document = _document("附录", "附录正文。", "附录 A", "子项正文。")

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "appendix",
        "appendix_body",
        "appendix_subheading",
        "appendix_body",
    ]


def test_stateful_decoder_propagates_statement_and_afterword_bodies() -> None:
    document = _document(
        "独创性声明",
        "声明正文。",
        "版权授权书",
        "授权正文。",
        "后记",
        "后记正文。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "originality_statement",
        "originality_statement_body",
        "authorization",
        "authorization_body",
        "afterword",
        "afterword_body",
    ]


def test_stateful_decoder_prevents_front_matter_reactivation_after_main_body() -> None:
    document = _document(
        "第一章 绪论",
        "正文内容。",
        "Abstract",
        "摘要",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "heading1",
        "body",
        "body",
        "body",
    ]


def test_review_reports_decode_inconsistency_without_rewriting_node_types() -> None:
    document = _document(
        "目录",
        "1 绪论 ........ 1",
        "参考文献",
        "[1] 第一条文献",
    )
    result = recognize_shadow(document, load_template("science_general"))
    malformed = tuple(
        replace(node, type_id="body") if node.paragraph_index in {1, 3} else node
        for node in result.nodes
    )

    reviewed = review_shadow(result.features, malformed, result.context)

    assert reviewed.nodes == malformed
    assert {diagnostic.code for diagnostic in reviewed.diagnostics} >= {
        "TOC_POSITION_VETO",
        "REFERENCE_RANGE_CONSISTENCY",
    }


def test_review_reports_toc_body_duplicate_for_the_matching_body_node() -> None:
    document = _document(
        "目录",
        "1 绪论 ........ 1",
        "第一章 绪论",
        "正文内容。",
    )
    result = recognize_shadow(document, load_template("science_general"))
    malformed = tuple(
        replace(node, type_id="toc1") if node.paragraph_index == 2 else node
        for node in result.nodes
    )

    reviewed = review_shadow(result.features, malformed, result.context)

    duplicate = next(
        diagnostic
        for diagnostic in reviewed.diagnostics
        if diagnostic.code == "TOC_BODY_DUPLICATE"
    )
    assert duplicate.paragraph_id == "p2"
    assert duplicate.before == "toc1"


def test_same_type_evidence_gets_bounded_order_independent_corroboration() -> None:
    single = _merge_candidates(
        [PaperCandidate("heading2", 0.88, "template", ("template-rule",))]
    )
    multiple = _merge_candidates(
        [
            PaperCandidate("heading2", 0.88, "template", ("template-rule",)),
            PaperCandidate("heading2", 0.70, "outline", ("word-outline",)),
            PaperCandidate("heading2", 0.66, "style", ("stable-style",)),
        ]
    )
    reversed_multiple = _merge_candidates(
        [
            PaperCandidate("heading2", 0.66, "style", ("stable-style",)),
            PaperCandidate("heading2", 0.70, "outline", ("word-outline",)),
            PaperCandidate("heading2", 0.88, "template", ("template-rule",)),
        ]
    )
    conflicting = _merge_candidates(
        [
            PaperCandidate("heading2", 0.88, "template", ("template-rule",)),
            PaperCandidate("heading2", 0.70, "outline", ("conflict: outline disagrees",)),
        ]
    )

    assert multiple[0].score > single[0].score
    assert multiple[0].score <= 0.99
    assert multiple == reversed_multiple
    assert conflicting[0].score == single[0].score


def test_shadow_node_exposes_decision_score_runner_up_and_margin() -> None:
    document = _document("plain paragraph")
    features = extract_features(document, load_template("science_general"))
    candidates = (
        (
            PaperCandidate("heading2", 0.88, "strong", ("strong-heading",)),
            PaperCandidate("body", 0.22, "weak", ("weak-body",)),
        ),
    )
    context = build_document_context(features, candidates)

    node = decode_document(features, candidates, context)[0]

    assert node.type_id == "heading2"
    assert node.decision_score >= node.selected_score
    assert node.runner_up_score is not None
    assert node.decision_margin is not None
    assert node.decision_margin > 0
    assert 0.0 <= node.confidence <= 1.0


def test_decision_margin_reflects_candidate_ambiguity() -> None:
    document = _document("plain paragraph")
    features = extract_features(document, load_template("science_general"))
    strong_candidates = (
        (
            PaperCandidate("heading2", 0.88, "strong", ("strong-heading",)),
            PaperCandidate("body", 0.22, "weak", ("weak-body",)),
        ),
    )
    ambiguous_candidates = (
        (
            PaperCandidate("heading2", 0.51, "near", ("near-heading",)),
            PaperCandidate("body", 0.50, "near", ("near-body",)),
        ),
    )

    strong = decode_document(
        features,
        strong_candidates,
        build_document_context(features, strong_candidates),
    )[0]
    ambiguous = decode_document(
        features,
        ambiguous_candidates,
        build_document_context(features, ambiguous_candidates),
    )[0]

    assert strong.decision_margin is not None
    assert ambiguous.decision_margin is not None
    assert strong.decision_margin > ambiguous.decision_margin


def test_physical_heading_corroboration_uses_repeated_style_and_run_facts() -> None:
    document = _document(
        (
            "自定义结构标题",
            {
                "style_name": "Custom Paper Heading",
                "outline_level": 2,
                "font_size": 14.0,
                "bold": True,
                "alignment": "center",
            },
        ),
        (
            "另一个结构标题",
            {
                "style_name": "Custom Paper Heading",
                "outline_level": 2,
                "font_size": 14.0,
                "bold": True,
                "alignment": "center",
            },
        ),
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == ["heading2", "heading2"]
    heading_candidate = next(
        candidate
        for candidate in result.candidates[0]
        if candidate.type_id == "heading2"
    )
    assert {
        "word-outline-level",
        "bold-run",
        "font-size:14.0",
        "alignment:center",
    } <= set(heading_candidate.evidence)
    assert "stable-heading-physical-context" in result.nodes[0].reason


def test_bold_body_without_structural_context_is_not_a_heading() -> None:
    document = _document(
        (
            "普通正文仅加粗",
            {"bold": True, "font_size": 10.0, "alignment": "left"},
        )
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[0].type_id == "body"
    assert not any(
        candidate.type_id.startswith("heading")
        for candidate in result.candidates[0]
    )


def test_front_title_and_structural_prefixes_use_explicit_shadow_candidates() -> None:
    document = _document(
        ("某某大学", {"alignment": "center", "bold": True, "font_size": 16.0}),
        ("器官捐献机制研究示例", {"alignment": "center", "bold": True, "font_size": 18.0}),
        "摘要",
        "图1 研究流程",
        "表1 样本信息",
        "(1)",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "cover",
        "title",
        "chinese_abstract",
        "figure",
        "table",
        "equation",
    ]


@pytest.mark.parametrize(
    ("raw_text", "expected_type"),
    [
        ("(1)", "equation"),
        ("（1）研究方法", "heading4"),
        ("(1) Research Method", "heading4"),
    ],
)
def test_parenthesized_number_distinguishes_equation_from_heading4(
    raw_text: str, expected_type: str
) -> None:
    document = _document(raw_text)

    result = recognize_shadow(document, load_template("xizheng"))

    assert result.nodes[0].type_id == expected_type


def test_title_is_not_limited_to_first_five_paragraphs() -> None:
    document = _document(
        "某某大学",
        "本科毕业论文",
        "学生姓名：张三",
        "学号：20260001",
        "专业：法学",
        "指导教师：李老师",
        "器官捐献法律机制研究",
        "摘要",
        "中文摘要正文。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[6].type_id == "title"
    assert result.nodes[7].type_id == "chinese_abstract"


def test_title_shape_inside_main_body_is_not_title() -> None:
    document = _document(
        "第一章 绪论",
        "器官捐献法律机制研究",
        "正文内容。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.nodes[1].type_id != "title"


def test_exact_reference_title_does_not_get_duplicate_evidence_bonus() -> None:
    document = _document("参考文献")
    features = extract_features(document, load_template("science_general"))

    candidates = generate_candidates(features, load_template("science_general"))[0]
    reference = next(candidate for candidate in candidates if candidate.type_id == "references")

    assert reference.score == pytest.approx(0.96)
    assert reference.source == "section-title"
    assert reference.evidence == ("exact-section-title",)


def test_introduction_body_uses_one_canonical_propagation_path() -> None:
    document = _document("引言", "引言正文。", "第一章 正文")

    result = recognize_shadow(document, load_template("xizheng"))

    node = result.nodes[1]
    assert node.type_id == "introduction_body"
    assert node.selected_score == pytest.approx(0.58)
    assert "section-body-propagation" in node.evidence
    assert "after-introduction-before-main-heading" not in node.evidence


def test_exact_declaration_title_is_not_stolen_by_front_title_shape() -> None:
    document = _document(
        "独创性声明",
        "摘要",
        "中文摘要正文。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "originality_statement",
        "chinese_abstract",
        "chinese_abstract_body",
    ]
    assert result.context.anchor("originality_statement") == 0


def test_authorization_is_a_front_boundary_not_a_paper_title() -> None:
    document = _document(
        "版权授权书",
        "授权正文。",
        "摘要",
        "中文摘要正文。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert [node.type_id for node in result.nodes] == [
        "authorization",
        "authorization_body",
        "chinese_abstract",
        "chinese_abstract_body",
    ]
    assert result.context.anchor("authorization") == 0


@pytest.mark.parametrize(
    "text",
    ["中文著作", "中文论文", "外文著作", "外文论文"],
)
def test_reference_category_has_one_canonical_evidence_source(text: str) -> None:
    document = _document(text)
    config = load_template("science_general")
    features = extract_features(document, config)

    candidates = generate_candidates(features, config)[0]
    candidate = next(
        candidate
        for candidate in candidates
        if candidate.type_id == "references_category"
    )

    assert candidate.source == "reference-category-title"
    assert candidate.score == pytest.approx(0.88)
    assert candidate.evidence == ("reference-category-title",)


def test_toc_phase_exits_to_first_main_heading() -> None:
    document = _document(
        "目录",
        "1 绪论 ........ 1",
        "1.1 研究背景 ...... 2",
        "第1章 绪论",
        "正文内容。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.context.toc_positions == (0, 1, 2)
    assert [node.type_id for node in result.nodes] == [
        "toc",
        "toc1",
        "toc2",
        "heading1",
        "body",
    ]


def test_toc_phase_can_exit_to_introduction() -> None:
    document = _document(
        "目录",
        "1 绪论 ........ 1",
        "引言",
        "引言正文。",
        "第一章 正文",
    )

    result = recognize_shadow(document, load_template("xizheng"))

    assert result.nodes[2].type_id == "introduction"
    assert result.nodes[3].type_id == "introduction_body"
    assert result.nodes[4].type_id == "heading1"


def test_layout_only_toc_requires_and_recognizes_a_contiguous_block() -> None:
    document = _document(
        "1 绪论 ........ 1",
        "1.1 研究背景 ...... 2",
        "1.2 研究方法 ...... 5",
        "正文内容。",
    )

    result = recognize_shadow(document, load_template("science_general"))

    assert result.context.toc_positions == (0, 1, 2)
    assert [node.type_id for node in result.nodes] == [
        "toc1",
        "toc2",
        "toc2",
        "body",
    ]


def test_single_toc_like_layout_line_does_not_activate_a_toc_block() -> None:
    document = _document("说明\t1", "正文内容。")

    result = recognize_shadow(document, load_template("science_general"))

    assert result.context.toc_positions == ()
    assert [node.type_id for node in result.nodes] == ["body", "body"]
