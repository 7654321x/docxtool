"""Offline evaluation contracts, independent of the user's local document corpus."""

from __future__ import annotations

import copy
import csv
import json

from docx import Document
import pytest

from scripts.evaluate_recognition import evaluate, main, predict, prepare


def _fixture():
    corpus = {
        "purpose": "pilot_not_holdout",
        "documents": [{
            "document_id": "doc01", "status": "ready", "source_sha256": "same-source",
            "paragraphs": [
                {"physical_index": 0, "text": "标题"},
                {"physical_index": 1, "text": "正文"},
            ],
        }],
    }
    rows = [
        {"document_id": "doc01", "physical_index": index, "start_utf16": 0,
         "end_utf16": 2, "gold_type": kind, "status": "confirmed"}
        for index, kind in enumerate(("title", "body"))
    ]
    predictions = {"documents": [{
        "document_id": "doc01", "source_sha256": "same-source",
        "blocks": [
            {"physical_index": index, "start_utf16": 0, "end_utf16": 2,
             "type": kind, "review_level": "confirmed", "confidence": 0.95}
            for index, kind in enumerate(("title", "body"))
        ],
    }]}
    return corpus, predictions, rows


def test_prepare_creates_pending_annotations_and_registers_legacy_formats(tmp_path):
    source = tmp_path / "sources"
    source.mkdir()
    document = Document()
    document.add_paragraph("工作情况报告").alignment = 1
    document.add_paragraph("各项重点任务稳步推进，服务质量持续提升。")
    docx = source / "sample.docx"
    document.save(docx)
    original = docx.read_bytes()
    (source / "legacy.doc").write_bytes(b"legacy-doc-fixture")
    (source / "legacy.wps").write_bytes(b"legacy-wps-fixture")
    output = tmp_path / "pilot"

    summary = prepare(source, output)

    assert summary["registered_documents"] == 3
    assert summary["recognized_documents"] == 1
    assert summary["needs_conversion"] == 2
    assert summary["metrics"] is None
    assert docx.read_bytes() == original
    with (output / "annotations.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2
    assert all(row["status"] == "pending" and row["gold_type"] == "" for row in rows)
    assert json.loads(rows[0]["source_text_json"]) == "工作情况报告"
    corpus = json.loads((output / "corpus.json").read_text(encoding="utf-8"))
    baseline = json.loads((output / "baseline.json").read_text(encoding="utf-8"))
    assert evaluate(corpus, baseline, rows)["metrics"] is None
    with pytest.raises(FileExistsError):
        prepare(source, output)

    next_prediction = output / "next.json"
    assert predict(output / "corpus.json", next_prediction) == {"predicted_documents": 1}
    assert json.loads(next_prediction.read_text(encoding="utf-8")) == baseline
    with pytest.raises(FileExistsError):
        predict(output / "corpus.json", next_prediction)

    pending_report = output / "pending.json"
    assert main([
        "evaluate", str(output / "corpus.json"), str(output / "annotations.csv"),
        str(output / "baseline.json"), str(pending_report),
    ]) == 2
    assert json.loads(pending_report.read_text(encoding="utf-8"))["status"] == "pending_annotation"


def test_evaluation_aligns_source_spans_not_row_order():
    corpus, predictions, rows = _fixture()
    predictions["documents"][0]["blocks"].reverse()

    report = evaluate(corpus, predictions, rows)

    assert report["confirmed_documents"] == 1
    assert report["metrics"]["typed_span_detection"]["f1"] == 1.0
    assert report["metrics"]["exact_document_rate"] == 1.0
    assert report["metrics"]["prediction_errors"] == 0


def test_pending_document_is_not_scored_even_when_some_rows_are_confirmed():
    corpus, predictions, rows = _fixture()
    rows[1]["status"] = "pending"

    report = evaluate(corpus, predictions, rows)

    assert report["confirmed_documents"] == 0
    assert report["pending_documents"] == 1
    assert report["metrics"] is None


def test_partial_report_exposes_unconverted_document_denominator():
    corpus, predictions, rows = _fixture()
    corpus["documents"].append({"document_id": "doc02", "status": "needs_conversion"})

    report = evaluate(corpus, predictions, rows)

    assert report["status"] == "partial"
    assert report["registered_documents"] == 2
    assert report["confirmed_documents"] == 1
    assert report["needs_conversion"] == 1


def test_type_errors_and_review_metrics_use_independent_gold():
    corpus, predictions, rows = _fixture()
    blocks = predictions["documents"][0]["blocks"]
    blocks[0]["type"] = "body"
    blocks[1].update(type="heading1", review_level="review", confidence=0.5)

    report = evaluate(corpus, predictions, rows)
    metrics = report["metrics"]

    assert metrics["span_detection"]["f1"] == 1.0
    assert metrics["typed_span_detection"]["f1"] == 0.0
    assert metrics["macro_f1"] == 0.0
    assert metrics["matched_span_type_accuracy"] == 0.0
    assert metrics["high_confidence_errors"] == 1
    assert metrics["prediction_errors"] == 2
    assert metrics["review_error_capture"] == 0.5
    assert metrics["review_precision"] == 1.0
    assert {item["gold"] for item in metrics["confusion"]} == {"title", "body"}


def test_wrong_segmentation_is_not_counted_as_correct_type_recognition():
    corpus, predictions, rows = _fixture()
    blocks = predictions["documents"][0]["blocks"]
    body = blocks.pop()
    blocks.extend([
        dict(body, start_utf16=0, end_utf16=1),
        dict(body, start_utf16=1, end_utf16=2),
    ])

    metrics = evaluate(corpus, predictions, rows)["metrics"]

    assert metrics["span_detection"] == {
        "true_positive": 1, "predicted": 3, "gold": 2,
        "precision": 0.333333, "recall": 0.5, "f1": 0.4,
    }
    assert metrics["typed_span_detection"]["f1"] == 0.4
    assert metrics["missed_gold_spans"] == 1
    assert metrics["prediction_errors"] == 2
    assert metrics["exact_document_rate"] == 0.0


@pytest.mark.parametrize("fault", ("overlap", "missing", "invalid-type", "source-changed"))
def test_bad_gold_or_changed_source_cannot_produce_an_accuracy_score(fault):
    corpus, predictions, rows = _fixture()
    if fault == "overlap":
        rows.append(copy.deepcopy(rows[-1]))
    elif fault == "missing":
        rows.pop()
    elif fault == "invalid-type":
        rows[0]["gold_type"] = "not-a-type"
    else:
        predictions["documents"][0]["source_sha256"] = "changed-source"

    with pytest.raises(ValueError):
        evaluate(corpus, predictions, rows)


def test_invalid_utf16_boundary_is_rejected():
    corpus, predictions, rows = _fixture()
    corpus["documents"][0]["paragraphs"][0]["text"] = "甲😀乙"
    rows[0]["end_utf16"] = 2

    with pytest.raises(ValueError, match="INVALID_GOLD_SPAN"):
        evaluate(corpus, predictions, rows)


def test_unlocated_prediction_counts_as_unmatched_not_a_success():
    corpus, predictions, rows = _fixture()
    predictions["documents"][0]["blocks"][1]["start_utf16"] = None

    metrics = evaluate(corpus, predictions, rows)["metrics"]

    assert metrics["span_detection"]["recall"] == 0.5
    assert metrics["missed_gold_spans"] == 1
    assert metrics["prediction_errors"] == 1
