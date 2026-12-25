"""Synthetic benchmark for Paper physical binding and legacy source parsing.

No real user documents are read. Reports contain only counts, durations and
equivalence; generated fixtures live in local_recycle/test-runs.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))


def legacy_bind(path: Path) -> tuple[tuple[int, str], ...]:
    from apps.paper.engine.docx_reader import read_docx

    document = read_docx(path)
    return tuple(
        (paragraph.meta["source_paragraph_index"], paragraph.meta["binding_raw_text"])
        for paragraph in document.paragraphs
        if paragraph.meta.get("block_type") != "table"
        and isinstance(paragraph.meta.get("source_paragraph_index"), int)
    )


def create_fixture(path: Path, count: int, *, include_blanks: bool) -> None:
    doc = Document()
    for index in range(count):
        if include_blanks and index % 40 == 0:
            doc.add_paragraph("")
        else:
            doc.add_paragraph(
                f"段落{index:05d} " + "研究背景与分析方法。" * 12
            )
        if index % 120 == 60:
            table = doc.add_table(rows=1, cols=1)
            table.cell(0, 0).text = "表格项"
    doc.save(path)


def measure(fn, path: Path, *, repeats: int) -> tuple[float, tuple]:
    timings = []
    result = None
    for _ in range(repeats):
        started = perf_counter()
        result = fn(path)
        timings.append((perf_counter() - started) * 1000)
    return round(median(timings), 3), result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", default="local_recycle/test-runs/bench-document")
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 20:
        parser.error("repeats must be 1..20")
    work = Path(args.work_dir)
    work.mkdir(parents=True, exist_ok=True)
    logging.disable(logging.CRITICAL)
    from apps.paper.service import PaperService

    samples = []
    for count, blanks in ((150, False), (150, True), (750, False), (750, True)):
        path = work / f"sample-{count}-{int(blanks)}.docx"
        create_fixture(path, count, include_blanks=blanks)
        baseline_ms, baseline = measure(legacy_bind, path, repeats=args.repeats)
        current_ms, current = measure(
            PaperService().source_physical_paragraphs,
            path,
            repeats=args.repeats,
        )
        equivalent = baseline == current
        samples.append({
            "physical_paragraphs": count,
            "includes_blanks": blanks,
            "binding_count": len(current),
            "legacy_ms": baseline_ms,
            "shared_physical_ms": current_ms,
            "equivalent": equivalent,
        })
        if not equivalent:
            print(json.dumps({"status": "FAIL", "samples": samples}, ensure_ascii=False))
            return 1
    print(json.dumps({"status": "PASS", "samples": samples}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
