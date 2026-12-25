"""Repeatable, data-free Paper binding and Official decoder A/B benchmarks.

Uses *current checkout* src before imports to avoid accidentally measuring the
outdated installed site-packages. All generated DOCX files live in local_recycle.
No user documents, network, server, WPS host or production writes.
"""
from __future__ import annotations

import argparse
import gc
import json
import logging
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from docx import Document  # noqa: E402

from apps.paper.engine.docx_reader import read_docx  # noqa: E402
from apps.paper.service import PaperService  # noqa: E402
from benchmark_recognition import _document  # noqa: E402
from docxtool.document.recognition.candidates import DEFAULT_PROVIDERS  # noqa: E402
from docxtool.document.recognition.config import RecognitionConfig  # noqa: E402
from docxtool.document.recognition.decoding.pipeline import apply_recognition  # noqa: E402


def _measure(callback, repeats: int):
    values = []
    result = None
    for _ in range(repeats):
        gc.collect()
        before = perf_counter()
        result = callback()
        values.append((perf_counter() - before) * 1000)
    return round(median(values), 3), result


def _paper_fixture(path: Path, count: int) -> None:
    document = Document()
    document.add_paragraph("论文题目")
    document.add_paragraph("摘 要")
    for index in range(count):
        document.add_paragraph(
            "" if index % 40 == 0 else "研究背景与改进方法。" * 10
        )
        if index % 120 == 60:
            document.add_table(rows=1, cols=1).cell(0, 0).text = "表格数据"
    document.save(path)


def _legacy_anchors(path):
    document = read_docx(path)
    return tuple(
        (p.meta["source_paragraph_index"], p.meta["binding_raw_text"])
        for p in document.paragraphs
        if p.meta.get("block_type") != "table"
        and isinstance(p.meta.get("source_paragraph_index"), int)
    )


def benchmark(repeats: int = 3) -> dict:
    if not 2 <= repeats <= 20:
        raise ValueError("repeats must be 2..20")
    source_path = (ROOT / "src").resolve()
    # Catch the earlier benchmark error: importing the previously installed
    # apps.paper.service from site-packages instead of the checkout.
    import apps.paper.service as paper_module

    if source_path not in Path(paper_module.__file__).resolve().parents:
        raise RuntimeError("BENCHMARK_SOURCE_MISMATCH")
    work_dir = ROOT / "local_recycle" / "test-runs" / "bench-p123"
    work_dir.mkdir(parents=True, exist_ok=True)
    logging.disable(logging.CRITICAL)
    paper = []
    for count in (150, 750):
        path = work_dir / f"official-paper-{count}.docx"
        _paper_fixture(path, count)
        baseline_ms, expected = _measure(lambda: _legacy_anchors(path), repeats)
        optimized_ms, actual = _measure(
            lambda: PaperService().source_physical_paragraphs(path), repeats
        )
        if expected != actual:
            raise RuntimeError("PAPER_BINDING_NOT_EQUIVALENT")
        paper.append({
            "paragraphs": count, "legacy_ms": baseline_ms,
            "optimized_ms": optimized_ms, "equivalent": True,
        })
    official = []
    for count in (200, 800):
        timings = {}
        for name, provider_set in (
            ("cached", DEFAULT_PROVIDERS),
            ("uncached", list(DEFAULT_PROVIDERS)),
        ):
            timings[name], _ = _measure(
                lambda: apply_recognition(
                    _document(count),
                    RecognitionConfig(enable_diagnostics=True),
                    providers=provider_set,
                ),
                repeats,
            )
        official.append({
            "paragraphs": count,
            "cached_ms": timings["cached"],
            "uncached_ms": timings["uncached"],
        })
    return {"paper_binding": paper, "official_recognition": official,
            "repeats": repeats, "synthetic_only": True,
            "current_checkout_verified": True}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.repeats), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
