"""Read-only real-DOCX corpus regression; artifacts remain under local_recycle.

No document text, original filename, absolute paths or raw exception text in
console/report. This is a smoke and evidence audit, NOT a human-labeled F1 test.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import logging
from math import ceil
from pathlib import Path
import re
import sys
import unicodedata
from time import perf_counter
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apps.paper.service import PaperService  # noqa: E402
from docxtool.application.official_document import format_official_document  # noqa: E402
from docxtool.document.importing.binding_view import build_binding_view  # noqa: E402
from docxtool.document.importing.physical_document import load_physical_document  # noqa: E402
from docxtool.security import validate_docx_integrity  # noqa: E402
from docxtool.ooxml import parse_xml  # noqa: E402

GROUPS = (
    "01_公文文种", "02_真实文稿", "03_随机格式",
    "04_WPS边界", "05_论文",
)
REPORT_ROOT = ROOT / "local_recycle" / "test-runs" / "real-docx-corpus-20261011"


def sha(path: Path) -> str:
    hash_value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hash_value.update(chunk)
    return hash_value.hexdigest()


def signature(path: Path) -> dict:
    with ZipFile(path) as archive:
        names = archive.namelist()
        if archive.testzip() is not None:
            raise ValueError("DOCX_ZIP_CRC")
        content = archive.read("word/document.xml")
        root = parse_xml(content)
        text = "".join(node.text or "" for node in root.iter(qn("w:t")))
        return {
            "_normalized": re.sub(r"\s+", "", text),
            "paragraphs": sum(1 for _ in root.iter(qn("w:p"))),
            "tables": sum(1 for _ in root.iter(qn("w:tbl"))),
            "sections": sum(1 for _ in root.iter(qn("w:sectPr"))),
            "media": sum(1 for name in names if name.startswith("word/media/") and not name.endswith("/")),
            "footnotes": int("word/footnotes.xml" in names),
            "endnotes": int("word/endnotes.xml" in names),
        }


def safe_error(exc: BaseException) -> str:
    current = exc
    visited = set()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        code = getattr(current, "code", None)
        if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{3,80}", code):
            return code
        current = current.__cause__
    return type(exc).__name__


def case_list(subset: str):
    if subset in ("official", "paper"):
        for group_no, group in enumerate(GROUPS, 1):
            if (group_no == 5) != (subset == "paper"):
                continue
            paths = sorted((ROOT / "test_docx" / "test0" / group).glob("*.docx"))
            for seq, path in enumerate(paths, 1):
                yield {"id": "T0-{0:02d}-{1:02d}".format(group_no, seq),
                       "group": group, "kind": subset, "source": path, "reference": None}
    elif subset == "paired":
        source_dir = ROOT / "test_docx" / "test2" / "初稿"
        ref_dir = ROOT / "test_docx" / "test2" / "排版终稿"
        refs = {path.name[:2]: path for path in ref_dir.glob("*.docx")}
        for path in sorted(source_dir.glob("*.docx")):
            case_id = path.name[:2]
            yield {"id": "T2-" + case_id, "group": "test2", "kind": "official",
                   "source": path, "reference": refs.get(case_id)}


def _nearest_rank(values: list[float], percentile: float):
    if not values:
        return None
    numbers = sorted(values)
    return round(numbers[max(0, ceil(len(numbers) * percentile) - 1)], 1)


def audit_output(case, source: Path, target: Path, before: dict, subset: str, record: dict):
    """Audit one emitted package; mutates the record without modifying documents."""
    validate_docx_integrity(target)
    Document(target)
    after = signature(target)
    src = before.pop("_normalized")
    dst = after.pop("_normalized")
    missing = Counter(src) - Counter(dst)
    extra = Counter(dst) - Counter(src)
    removed = sum(missing.values())
    added = sum(extra.values())
    record["content"] = {
        "source_chars": len(src), "output_chars": len(dst),
        "normalized_exact": src == dst, "missing_chars_multiset": removed,
        "added_chars_multiset": added,
    }
    record["source_structure"] = before
    record["output_structure"] = after
    if removed > max(10, int(len(src) * 0.01)):
        only_punctuation = all(
            unicodedata.category(char)[0] in {"P", "Z"}
            for char in set(missing) | set(extra)
        )
        record["observations"].append(
            "PUNCTUATION_NORMALIZATION_EXPECTED" if only_punctuation
            else "TEXT_DIFFERENCE_REVIEW"
        )
    for feature in ("media", "footnotes", "endnotes"):
        if after[feature] < before[feature]:
            record["observations"].append("POSSIBLE_" + feature.upper() + "_LOSS")
    if before["tables"] > after["tables"]:
        record["observations"].append("POSSIBLE_TABLE_LOSS")
    if subset == "official" and case["group"] == "04_WPS边界":
        physical = load_physical_document(Document(source), expand_sdt=True)
        binding = build_binding_view(physical)
        anchors = binding.legacy_source_paragraphs()
        record["binding_anchors"] = len(anchors)
        record["binding_safe"] = len(anchors) == len(binding.entries)
    reference = case["reference"]
    if subset == "paired":
        if reference is None:
            record["reference_status"] = "MISSING"
            record["observations"].append("MISSING_REFERENCE")
        else:
            ref = signature(reference)
            reference_text = ref.pop("_normalized")
            record["reference_status"] = (
                "SOURCE_COPY" if (case.get("source_sha256") or sha(source)) == sha(reference)
                else "INDEPENDENT_TEXT_EQUAL" if src == reference_text
                else "REFERENCE_TEXT_DIFFERENT"
            )
            eligible = record["reference_status"] == "INDEPENDENT_TEXT_EQUAL"
            record["reference_style_audit_eligible"] = eligible
            if eligible:
                expected_paragraphs = Document(reference).paragraphs
                actual_paragraphs = Document(target).paragraphs
                identical_sequence = (
                    len(expected_paragraphs) == len(actual_paragraphs)
                    and all(
                        "".join(p.text.split()) == "".join(q.text.split())
                        for p, q in zip(expected_paragraphs, actual_paragraphs)
                    )
                )
                if identical_sequence:
                    bold_difference_indexes = []
                    for index, (expected_p, actual_p) in enumerate(
                        zip(expected_paragraphs, actual_paragraphs)
                    ):
                        expected_run = next((r for r in expected_p.runs if r.text.strip()), None)
                        actual_run = next((r for r in actual_p.runs if r.text.strip()), None)
                        if (expected_run is not None and actual_run is not None
                                and expected_run.bold != actual_run.bold):
                            bold_difference_indexes.append(index)
                    record["reference_style_comparison"] = {
                        "aligned_paragraphs": len(actual_paragraphs),
                        "same_style_count": sum(
                            p.style.name == q.style.name
                            for p, q in zip(expected_paragraphs, actual_paragraphs)
                        ),
                        "same_alignment_count": sum(
                            p.alignment == q.alignment
                            for p, q in zip(expected_paragraphs, actual_paragraphs)
                        ),
                        "explicit_bold_difference_indexes": bold_difference_indexes,
                    }
                    if bold_difference_indexes:
                        record["observations"].append("REFERENCE_DIRECT_BOLD_DIFF_REVIEW")
                else:
                    record["observations"].append("REFERENCE_PARAGRAPH_ALIGNMENT_UNRESOLVED")
    record["status"] = (
        "REVIEW" if any(
            item != "PUNCTUATION_NORMALIZATION_EXPECTED"
            for item in record["observations"]
        ) else "PASS"
    )


def run(subset: str, root: Path):
    try:
        root.resolve().relative_to((ROOT / "local_recycle" / "test-runs").resolve())
    except ValueError as exc:
        raise ValueError("OUTPUT_ROOT_OUTSIDE_LOCAL_RECYCLE") from exc
    output_dir = root / subset
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError("OUTPUT_DIRECTORY_NOT_EMPTY")
    output_dir.mkdir(parents=True, exist_ok=True)
    cases = list(case_list(subset))
    summary = {"subset": subset, "case_count": len(cases), "rows": [], "gold_status": {},
               "disclaimer": "structural audit, not independent semantic accuracy or visual QA"}
    logging.disable(logging.CRITICAL)
    for i, case in enumerate(cases, 1):
        source = case["source"]
        target = output_dir / (case["id"] + ".docx")
        record = {"id": case["id"], "status": "ERROR", "error_code": None,
                  "size_bytes": source.stat().st_size, "elapsed_ms": None,
                  "observations": [], "source_unchanged": False}
        baseline = sha(source)
        start = perf_counter()
        try:
            before = signature(source)
            if subset == "paper":
                # Keep the Paper domain authoritative and independent.
                PaperService().format(source, target, "science_general")
            else:
                result = format_official_document(
                    source, target, processing_strategy="structural",
                    feature_overrides={"numbering": {"enabled": True, "mode": "safe"}},
                )
                recognized = getattr(result.recognition.document, "paragraphs", ())
                types = Counter(str(getattr(p, "type_id", "")) for p in recognized)
                record["type_counts"] = dict(sorted(types.items()))
                diagnostics = getattr(result.recognition.document, "recognition_diagnostics", {}) or {}
                if isinstance(diagnostics, dict):
                    diag_summary = diagnostics.get("summary", {}) or {}
                    record["needs_review"] = diag_summary.get("needs_review_count")
                    record["critical_review"] = diag_summary.get("critical_review_count")
            audit_output(case, source, target, before, subset, record)
        except Exception as exc:
            record["error_code"] = safe_error(exc)
            record["status"] = "ERROR"
        finally:
            record["elapsed_ms"] = round((perf_counter() - start) * 1000, 1)
            record["source_unchanged"] = sha(source) == baseline
            if not record["source_unchanged"]:
                record["status"] = "ERROR"
                record["error_code"] = "SOURCE_CHANGED"
            summary["rows"].append(record)
            print("{}/{} {} {} {:.1f}ms".format(
                i, len(cases), record["id"], record["status"], record["elapsed_ms"]),
                flush=True,
            )
    timings = [row["elapsed_ms"] for row in summary["rows"] if row["status"] != "ERROR"]
    summary["status_counts"] = dict(Counter(row["status"] for row in summary["rows"]))
    summary["p50_ms"] = _nearest_rank(timings, .50)
    summary["p95_ms"] = _nearest_rank(timings, .95)
    summary["all_sources_unchanged"] = all(row["source_unchanged"] for row in summary["rows"])
    summary["review_cases"] = [
        {"id": row["id"], "observations": row["observations"], "error_code": row["error_code"]}
        for row in summary["rows"] if row["status"] != "PASS"
    ]
    (output_dir / "report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--subset", choices=("official", "paper", "paired"), required=True)
    parser.add_argument("--output-root", type=Path, default=REPORT_ROOT)
    args = parser.parse_args()
    result = run(args.subset, args.output_root)
    print("SUMMARY " + json.dumps({
        key: result[key] for key in (
            "subset", "case_count", "status_counts", "p50_ms", "p95_ms",
            "all_sources_unchanged", "review_cases",
        )}, ensure_ascii=False))
    return 0 if result["all_sources_unchanged"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
