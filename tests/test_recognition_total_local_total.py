"""Regression guards for the Official whole/local/whole recognition audit."""

from __future__ import annotations

from types import SimpleNamespace

from docxtool.document.recognition.candidates import Candidate
from docxtool.document.recognition.decoding.candidate_selection import _candidates
from docxtool.document.recognition.model import ParagraphType
from docxtool.document.recognition.validators import reconcile_sequence_reviews

from tests.support.recognition_helpers import _document, _paragraph
from docxtool.document.recognition import RecognitionConfig
from docxtool.document.recognition.decoding.pipeline import apply_recognition


class _SequenceConflictProvider:
    """Inject a conflicting type to exercise final audit independently of shape rules."""

    name = "sequence-conflict"

    def propose(self, block, features, context):
        kind = ParagraphType.BODY if context.index == 0 else ParagraphType.DISPATCH_NUMBER
        return [Candidate(kind, 1.0, self.name, hard=True)]


def test_same_type_provider_evidence_is_preserved_without_changing_winner() -> None:
    class Provider:
        def __init__(self, name, candidate):
            self.name = name
            self.candidate = candidate

        def propose(self, block, features, context):
            return [self.candidate]

    strong = Candidate(ParagraphType.BODY, 0.91, "structural", ("strong-shape",))
    weak = Candidate(ParagraphType.BODY, 0.55, "legacy", ("legacy-agrees",))
    veto = Candidate(
        ParagraphType.BODY, 0.46, "other", ("negative:conflicting-shape",),
        vetoes=frozenset({ParagraphType.HEADING_1}),
    )
    features = SimpleNamespace(compact_text="正常正文。", source_note_match=False)
    context = SimpleNamespace(document_context=None, index=0)
    candidates = _candidates(
        None, features, context, None,
        providers=[Provider("one", weak), Provider("two", strong),
                   Provider("three", veto), Provider("four", weak)],
    )
    assert len(candidates) == 1
    chosen = candidates[0]
    assert (chosen.source, chosen.score, chosen.evidence) == (
        "structural", 0.91, ("strong-shape",)
    )
    assert {(item.source, item.score) for item in chosen.contributions} == {
        ("legacy", 0.55), ("structural", 0.91), ("other", 0.46)
    }
    negative = next(item for item in chosen.contributions if item.source == "other")
    assert negative.evidence == ("negative:conflicting-shape",)
    assert negative.vetoes == frozenset({ParagraphType.HEADING_1})


def test_global_sequence_review_escalates_only_flagged_paragraph() -> None:
    paragraphs = [
        {"recognized_type": "body", "review_level": "confirmed",
         "review_reasons": [], "needs_review": False},
        {"recognized_type": "dispatch_number", "review_level": "info",
         "review_reasons": ["OTHER"], "needs_review": False},
        {"recognized_type": "body", "review_level": "critical_review",
         "review_reasons": ["OTHER"], "needs_review": True},
    ]
    issues = [{"code": "HEAD_AFTER_BODY", "index": 1, "type": "dispatch_number"}]
    changed = reconcile_sequence_reviews(paragraphs, issues)
    assert changed == (1,)
    assert paragraphs[0]["review_level"] == "confirmed"
    assert paragraphs[1]["review_level"] == "review"
    assert paragraphs[1]["review_reasons"] == ["OTHER", "GLOBAL_SEQUENCE_HEAD_AFTER_BODY"]
    assert paragraphs[1]["needs_review"] is True
    assert paragraphs[1]["recognized_type"] == "dispatch_number"
    assert paragraphs[2]["review_level"] == "critical_review"
    assert reconcile_sequence_reviews(paragraphs, issues) == ()


def test_full_document_validator_findings_reach_per_paragraph_review() -> None:
    doc = _document(
        _paragraph("围绕当前重点任务推进情况开展调研，各项工作已进入常态化实施阶段。", "body", 0),
        _paragraph("引用文件编号", "body", 1),
    )
    apply_recognition(doc, providers=[_SequenceConflictProvider()])
    report = doc.recognition_diagnostics
    issues = [item for item in report["validation"]["issues"]
              if item["code"] == "HEAD_AFTER_BODY"]
    assert issues, report["validation"]
    index = issues[0]["index"]
    diag = report["paragraphs"][index]
    assert diag["recognized_type"] == "dispatch_number"
    assert diag["review_level"] in {"review", "critical_review"}
    assert "GLOBAL_SEQUENCE_HEAD_AFTER_BODY" in diag["review_reasons"]
    assert diag["needs_review"]
    para = doc.paragraphs[diag["paragraph_index"]]
    assert para.type_id == "dispatch_number"
    assert para.meta["review_level"] == diag["review_level"]
    assert "GLOBAL_SEQUENCE_HEAD_AFTER_BODY" in para.meta["review_reasons"]
    assert report["summary"]["needs_review_count"] >= 1


def test_candidate_trace_lists_all_unique_sources_without_changing_score() -> None:
    from docxtool.document.recognition.decoding.pipeline import apply_recognition as recognize

    class Provider:
        def __init__(self, name, score, marker):
            self.name, self.score, self.marker = name, score, marker

        def propose(self, block, features, context):
            return [Candidate(ParagraphType.BODY, self.score, self.name, (self.marker,))]

    doc = _document(_paragraph("围绕相关领域重点工作深入开展分析与调研，扎实做好各项工作。", "body", 0))
    recognize(doc, providers=[
        Provider("a", 0.65, "evidence-a"),
        Provider("b", 0.95, "evidence-b"),
    ])
    candidate = doc.recognition_diagnostics["candidate_trace"][0]["candidates"][0]
    assert candidate["source"] == "b"
    assert candidate["score"] == 0.95
    assert {(item["source"], item["evidence"][0]) for item in candidate["contributions"]} == {
        ("a", "evidence-a"), ("b", "evidence-b")
    }


def test_shadow_global_review_never_mutates_original_type() -> None:
    doc = _document(
        _paragraph("围绕当前重点任务推进情况开展调研，各项工作已进入常态化实施阶段。", "body", 0),
        _paragraph("引用文件编号", "body", 1),
    )
    apply_recognition(
        doc, RecognitionConfig(mode="shadow", enable_diagnostics=False),
        providers=[_SequenceConflictProvider()],
    )
    assert [para.type_id for para in doc.paragraphs] == ["body", "body"]
    report = doc.recognition_diagnostics
    assert report["result_applied"] is False
    assert report["candidate_trace"] == []
    assert report["validation"]["issues"]
    diagnostic = report["paragraphs"][1]
    assert "GLOBAL_SEQUENCE_HEAD_AFTER_BODY" in diagnostic["review_reasons"]
    assert diagnostic["needs_review"] is True
    assert doc.paragraphs[1].meta["review_level"] == diagnostic["review_level"]
