"""Local-only pilot corpus preparation and span-aligned recognition evaluation.

Original DOCX files are read-only. Generated annotation tables contain source
text and belong in an ignored local sample directory, never in published data.
Only fully human-confirmed documents contribute to accuracy metrics.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import json
import logging
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docx import Document  # noqa: E402
from docxtool.document.recognition.compatibility import TYPE_ID_MAP  # noqa: E402
from docxtool.document.source_tape import SourceTape, utf16_length  # noqa: E402
from docxtool.document.text.source_locator import is_structurally_invisible_character  # noqa: E402
from docxtool.paths import default_format_config_path  # noqa: E402
from docxtool.sdk import recognize_docx  # noqa: E402


CSV_FIELDS = (
    "document_id", "physical_index", "start_utf16", "end_utf16",
    "source_text_json", "suggested_type", "suggested_review", "suggested_confidence",
    "gold_type", "status", "notes",
)
GOLD_TYPES = frozenset(TYPE_ID_MAP.values()) | {"unknown"}
REVIEW_LEVELS = frozenset({"review", "critical_review"})


def _visible(text: str) -> bool:
    return any(not is_structurally_invisible_character(char) for char in text)


def _write_json(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _predict_one(source: Path, document_id: str, format_config: dict) -> dict:
    plan = recognize_docx(
        source, processing_mode="structural", recognition_mode="authoritative",
        format_config=format_config, include_text=True, include_raw_text=True,
    )
    return {
        "document_id": document_id,
        "source_sha256": plan.source_sha256,
        "engine_version": plan.engine_version,
        "package_version": plan.package_version,
        "document_mode": plan.document_mode,
        "blocks": [
            {
                "physical_index": block.physical_paragraph_index,
                "start_utf16": block.raw_start_utf16,
                "end_utf16": block.raw_end_utf16,
                "type": block.type_id,
                "review_level": block.review_level,
                "confidence": block.classification_confidence,
                "review_reasons": list(block.review_reasons),
            }
            for block in plan.blocks
            if block.text_length_utf16 > 0
        ],
    }


def prepare(source_dir: Path, output_dir: Path) -> dict:
    """Create a new local pilot dataset; never overwrite annotations or originals."""
    if output_dir.exists():
        raise FileExistsError("评测目录已存在；请保留已有标注并指定新目录")
    sources = sorted(
        path for path in source_dir.iterdir()
        if path.is_file() and path.suffix.lower() in {".docx", ".doc", ".wps"}
        and not path.name.startswith("~$")
    )
    if not sources:
        raise ValueError("没有找到 DOCX/DOC/WPS 样本")
    format_config = _read_json(default_format_config_path())
    documents, predictions, rows = [], [], []
    for index, source in enumerate(sources, 1):
        document_id = f"doc{index:02d}"
        document = {
            "document_id": document_id, "source_file": source.name,
            "status": "ready" if source.suffix.lower() == ".docx" else "needs_conversion",
        }
        documents.append(document)
        if document["status"] != "ready":
            continue
        prediction = _predict_one(source, document_id, format_config)
        predictions.append(prediction)
        physical = [
            {"physical_index": position, "text": paragraph.text}
            for position, paragraph in enumerate(Document(source).paragraphs)
            if _visible(paragraph.text)
        ]
        document.update(source_sha256=prediction["source_sha256"], paragraphs=physical)
        by_physical = defaultdict(list)
        for block in prediction["blocks"]:
            if block["physical_index"] is not None and block["start_utf16"] is not None:
                by_physical[block["physical_index"]].append(block)
        for paragraph in physical:
            proposals = by_physical[paragraph["physical_index"]] or [{
                "start_utf16": 0, "end_utf16": utf16_length(paragraph["text"]),
                "type": "", "review_level": "", "confidence": "",
            }]
            for block in sorted(proposals, key=lambda item: item["start_utf16"]):
                rows.append({
                    "document_id": document_id,
                    "physical_index": paragraph["physical_index"],
                    "start_utf16": block["start_utf16"], "end_utf16": block["end_utf16"],
                    # JSON quoting also keeps source text from becoming an Excel formula.
                    "source_text_json": json.dumps(paragraph["text"], ensure_ascii=False),
                    "suggested_type": block["type"], "suggested_review": block["review_level"],
                    "suggested_confidence": block["confidence"],
                    "gold_type": "", "status": "pending", "notes": "",
                })
    corpus = {
        "version": 1, "purpose": "pilot_not_holdout",
        "source_dir": os.path.relpath(source_dir.resolve(), output_dir.resolve()),
        "processing_mode": "structural", "recognition_mode": "authoritative",
        "format_config": format_config, "documents": documents,
    }
    output_dir.mkdir(parents=True)
    _write_json(output_dir / "corpus.json", corpus)
    _write_json(output_dir / "baseline.json", {"version": 1, "documents": predictions})
    with (output_dir / "annotations.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    summary = {
        "registered_documents": len(documents), "recognized_documents": len(predictions),
        "needs_conversion": len(documents) - len(predictions), "annotation_rows": len(rows),
        "predicted_blocks": sum(len(item["blocks"]) for item in predictions),
        "predicted_review_blocks": sum(
            block["review_level"] in REVIEW_LEVELS
            for item in predictions for block in item["blocks"]
        ),
        "predicted_type_counts": dict(sorted(Counter(
            block["type"] for item in predictions for block in item["blocks"]
        ).items())),
        "confirmed_documents": 0, "metrics": None, "status": "pending_annotation",
    }
    _write_json(output_dir / "evaluation.json", summary)
    _write_guide(output_dir / "README.md", documents, predictions, summary)
    return summary


def _write_guide(path: Path, documents: list[dict], predictions: list[dict], summary: dict) -> None:
    counts = {item["document_id"]: len(item["blocks"]) for item in predictions}
    lines = [
        "# 公文识别起步标注集", "",
        f"登记 {summary['registered_documents']} 份，已识别 {summary['recognized_documents']} 份，"
        f"待转换 {summary['needs_conversion']} 份。当前尚未人工确认，不提供准确率。", "",
        "这是起步集，不是未见过的独立测试集；同稿不同版本不能拆到训练和测试两边。", "",
        "## 如何标注", "",
        "打开 annotations.csv，逐段对照原文。suggested_* 仅是模型建议，gold_type 默认留空。",
        "在 gold_type 填正确类别，核对范围后把 status 改为 confirmed；有疑问保持 pending。",
        "分段错误时可增删行，调整同一 physical_index 内的 start_utf16/end_utf16；"
        "范围为左闭右开、UTF-16 单位，必须完整覆盖可见文字且不能重叠。",
        "source_text_json 保留整个物理段，包含换行转义，可与原 DOCX 对照；不要修改原文。",
        "常用类别：title 主标题、title_cont 续行、heading1–heading4 标题层级、body 正文、"
        "title2 无编号小标题、addressing 称呼、role_name 职务姓名、date_line 文首日期、"
        "sign_org 落款单位、sign_date 成文日期、attachment_note 附件说明、"
        "attachment_page_mark 附件页标记、attachment_title 附件标题、attachment_body 附件正文。",
        "完整可用类别：" + ", ".join(sorted(GOLD_TYPES)), "",
        "只有整份文档的标注都 confirmed 且范围覆盖正确，才会计入评测。"
        "待转换、未标注文档单独计数，不能把导入成功率当识别准确率。", "",
        "表格和纯图片不在本轮文字类型评测内；有文字但未定位的预测不会被当作正确匹配。",
        "使用项目 scripts/evaluate_recognition.py 的 evaluate 命令比较人工标注和 baseline.json；"
        "之后可用 predict 命令生成新预测，不覆盖标注。详细命令见项目 DOCX_REGRESSION_CHECKLIST。", "",
        "## 样本清单", "", "| 编号 | 源文件 | 状态 | 预测文字块 |", "|---|---|---|---:|",
    ]
    for document in documents:
        status = "待人工标注" if document["status"] == "ready" else "待转换为 DOCX 副本"
        lines.append(
            f"| {document['document_id']} | {document['source_file'].replace('|', '/')} | "
            f"{status} | {counts.get(document['document_id'], '—')} |"
        )
    with path.open("x", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")


def predict(corpus_path: Path, output_path: Path) -> dict:
    """Rerun current production recognition with the pilot's frozen format config."""
    if output_path.exists():
        raise FileExistsError("预测输出已存在；请指定新文件")
    corpus = _read_json(corpus_path)
    source_dir = (corpus_path.parent / corpus["source_dir"]).resolve()
    predictions = []
    for document in corpus["documents"]:
        if document["status"] != "ready":
            continue
        source_file = document["source_file"]
        if Path(source_file).name != source_file:
            raise ValueError("source_file 必须是样本目录内的文件名")
        current = _predict_one(source_dir / source_file, document["document_id"], corpus["format_config"])
        if current["source_sha256"] != document["source_sha256"]:
            raise ValueError(f"SOURCE_CHANGED: {document['document_id']}")
        predictions.append(current)
    result = {"version": 1, "documents": predictions}
    _write_json(output_path, result)
    return {"predicted_documents": len(predictions)}


def _span(item: dict) -> tuple:
    return item["physical_index"], item["start_utf16"], item["end_utf16"]


def _validate_gold(document: dict, rows: list[dict]) -> None:
    """Validate complete human labels against independent source paragraph text."""
    paragraphs = {item["physical_index"]: item["text"] for item in document["paragraphs"]}
    grouped = defaultdict(list)
    for row in rows:
        if row["gold_type"] not in GOLD_TYPES or row["physical_index"] not in paragraphs:
            raise ValueError(f"INVALID_GOLD_LABEL: {document['document_id']}")
        grouped[row["physical_index"]].append(row)
    for physical_index, text in paragraphs.items():
        tape = SourceTape.from_text(text)
        cursor = 0
        for row in sorted(grouped[physical_index], key=lambda item: item["start_utf16"]):
            start, end = row["start_utf16"], row["end_utf16"]
            gap = "" if cursor == start else tape.raw_slice_utf16(cursor, start)
            fragment = tape.raw_slice_utf16(start, end)
            if start < cursor or start >= end or gap is None or fragment is None or _visible(gap):
                raise ValueError(f"INVALID_GOLD_SPAN: {document['document_id']}:{physical_index}")
            cursor = end
        end_of_text = utf16_length(text)
        trailing = "" if cursor == end_of_text else tape.raw_slice_utf16(cursor, end_of_text)
        if trailing is None or _visible(trailing):
            raise ValueError(f"INCOMPLETE_GOLD_COVERAGE: {document['document_id']}:{physical_index}")


def _ratio(numerator: int, denominator: int):
    return round(numerator / denominator, 6) if denominator else None


def _prf(tp: int, predicted: int, expected: int) -> dict:
    return {
        "true_positive": tp, "predicted": predicted, "gold": expected,
        "precision": _ratio(tp, predicted), "recall": _ratio(tp, expected),
        "f1": _ratio(2 * tp, predicted + expected),
    }


def evaluate(corpus: dict, predictions: dict, rows: list[dict]) -> dict:
    """Score complete confirmed documents, aligning by source span rather than row order."""
    documents = {item["document_id"]: item for item in corpus["documents"]}
    predicted = {item["document_id"]: item for item in predictions["documents"]}
    if len(predicted) != len(predictions["documents"]):
        raise ValueError("DUPLICATE_PREDICTION_DOCUMENT")
    if predicted.keys() - documents.keys():
        raise ValueError("UNKNOWN_PREDICTION_DOCUMENT")
    grouped = defaultdict(list)
    for supplied in rows:
        row = dict(supplied)
        if row["document_id"] not in documents or row["status"] not in {"pending", "confirmed"}:
            raise ValueError("INVALID_ANNOTATION_DOCUMENT_OR_STATUS")
        for key in ("physical_index", "start_utf16", "end_utf16"):
            row[key] = int(row[key])
        grouped[row["document_id"]].append(row)
    gold_types, pred_types, true_types, confusion = Counter(), Counter(), Counter(), Counter()
    totals = Counter()
    confirmed = []
    for document_id, document in documents.items():
        if document["status"] != "ready":
            continue
        labels = grouped[document_id]
        if not labels or any(row["status"] != "confirmed" for row in labels):
            continue
        _validate_gold(document, labels)
        if document_id not in predicted:
            raise ValueError(f"MISSING_PREDICTION_DOCUMENT: {document_id}")
        current = predicted[document_id]
        if current["source_sha256"] != document["source_sha256"]:
            raise ValueError(f"SOURCE_CHANGED: {document_id}")
        expected = {_span(row): row["gold_type"] for row in labels}
        actual = {}
        for index, block in enumerate(current["blocks"]):
            span = _span(block)
            if any(value is None for value in span):
                span = ("unlocated", index)
            if span in actual:
                raise ValueError(f"DUPLICATE_PREDICTION_SPAN: {document_id}")
            actual[span] = block
        confirmed.append(document_id)
        totals["gold"] += len(expected)
        totals["predicted"] += len(actual)
        matched = expected.keys() & actual.keys()
        totals["matched"] += len(matched)
        exact = len(expected) == len(actual) == len(matched)
        for span, gold_type in expected.items():
            gold_types[gold_type] += 1
            block = actual.get(span)
            predicted_type = block["type"] if block else "__missed__"
            confusion[(gold_type, predicted_type)] += 1
            correct = predicted_type == gold_type
            totals["correct"] += correct
            true_types[gold_type] += correct
            exact = exact and correct
            if gold_type in {"heading1", "heading2", "heading3", "heading4"}:
                totals["gold_headings"] += 1
                totals["correct_headings"] += correct
        totals["exact_documents"] += exact
        for span, block in actual.items():
            pred_types[block["type"]] += 1
            wrong = expected.get(span) != block["type"]
            reviewed = block["review_level"] in REVIEW_LEVELS
            totals["errors"] += wrong
            totals["reviewed"] += reviewed
            totals["reviewed_errors"] += wrong and reviewed
            totals["high_confidence_errors"] += wrong and block["confidence"] >= 0.9
            if span not in expected:
                confusion[("__extra__", block["type"])] += 1
    ready = sum(document["status"] == "ready" for document in documents.values())
    report = {
        "status": "pending_annotation" if not confirmed else "partial" if len(confirmed) < len(documents) else "complete",
        "purpose": corpus["purpose"], "registered_documents": len(documents),
        "ready_documents": ready, "needs_conversion": len(documents) - ready,
        "confirmed_documents": len(confirmed), "pending_documents": ready - len(confirmed),
        "evaluated_document_ids": confirmed, "metrics": None,
    }
    if confirmed:
        per_type = {
            kind: _prf(true_types[kind], pred_types[kind], gold_types[kind])
            for kind in sorted(gold_types.keys() | pred_types.keys())
        }
        report["metrics"] = {
            "span_detection": _prf(totals["matched"], totals["predicted"], totals["gold"]),
            "typed_span_detection": _prf(totals["correct"], totals["predicted"], totals["gold"]),
            "matched_span_type_accuracy": _ratio(totals["correct"], totals["matched"]),
            "gold_heading_recall": _ratio(totals["correct_headings"], totals["gold_headings"]),
            "exact_document_rate": _ratio(totals["exact_documents"], len(confirmed)),
            "per_type": per_type,
            "macro_f1": round(sum(item["f1"] for item in per_type.values()) / len(per_type), 6),
            "high_confidence_threshold": 0.9,
            "high_confidence_errors": totals["high_confidence_errors"],
            "prediction_errors": totals["errors"],
            "reviewed_predictions": totals["reviewed"],
            "review_error_capture": _ratio(totals["reviewed_errors"], totals["errors"]),
            "review_precision": _ratio(totals["reviewed_errors"], totals["reviewed"]),
            "missed_gold_spans": totals["gold"] - totals["matched"],
            "confusion": [
                {"gold": gold, "predicted": pred, "count": count}
                for (gold, pred), count in sorted(confusion.items())
            ],
        }
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument("source_dir", type=Path)
    prepare_parser.add_argument("output_dir", type=Path)
    predict_parser = commands.add_parser("predict")
    predict_parser.add_argument("corpus", type=Path)
    predict_parser.add_argument("output", type=Path)
    evaluate_parser = commands.add_parser("evaluate")
    evaluate_parser.add_argument("corpus", type=Path)
    evaluate_parser.add_argument("annotations", type=Path)
    evaluate_parser.add_argument("predictions", type=Path)
    evaluate_parser.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    if args.command == "prepare":
        report = prepare(args.source_dir, args.output_dir)
    elif args.command == "predict":
        report = predict(args.corpus, args.output)
    else:
        with args.annotations.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        report = evaluate(_read_json(args.corpus), _read_json(args.predictions), rows)
        _write_json(args.output, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if args.command == "evaluate" and report["metrics"] is None else 0


if __name__ == "__main__":
    # The CLI owns this process; imported helpers do not change global logging.
    logging.disable(logging.CRITICAL)
    raise SystemExit(main())
