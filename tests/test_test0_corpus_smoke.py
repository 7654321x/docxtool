"""Local first-stage corpus integrity guard; no outputs are written to the fixtures."""

import json
import zipfile
from collections import Counter
from pathlib import Path

import pytest
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "test_docx" / "test0"
MAPPING = CORPUS / "样本映射.json"


def _case_params():
    if not MAPPING.is_file():
        return []
    return json.loads(MAPPING.read_text(encoding="utf-8"))


def test_test0_manifest_is_complete():
    if not MAPPING.is_file():
        pytest.skip("Optional local test0 corpus not installed")
    cases = _case_params()
    assert len(cases) == 35
    count = Counter(c["group"] for c in cases)
    assert count == {
        "01_公文文种": 15,
        "02_真实文稿": 5,
        "03_随机格式": 5,
        "04_WPS边界": 8,
        "05_论文": 2,
    }
    expected = {Path(c["group"]) / Path(c["selected"]).name for c in cases}
    assert len(expected) == len(cases)
    assert {p.relative_to(CORPUS) for p in CORPUS.rglob("*.docx")} == expected


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(case, id=case["group"] + "/" + Path(case["selected"]).name)
        for case in _case_params()
    ],
)
def test_test0_docx_is_readable_and_unchanged(case):
    path = CORPUS / case["group"] / Path(case["selected"]).name
    import hashlib

    assert hashlib.sha256(path.read_bytes()).hexdigest() == case["sha256"]
    with zipfile.ZipFile(path) as archive:
        assert "word/document.xml" in archive.namelist()
        assert archive.testzip() is None
    Document(path)


@pytest.mark.parametrize(
    "sample",
    (
        "01-basic-heading-body.docx",
        "02-inline-mixed-segments.docx",
    ),
)
def test_test0_real_pipeline_produces_openable_docx(sample, tmp_path):
    """Small real-document formatting smoke test, not a visual/golden assertion."""
    from docxtool.document.engine import export_doc
    from docxtool.document.importer import DocxImporter
    from docxtool.document.style_config import PageSettings, StyleRule

    source = CORPUS / "04_WPS边界" / sample
    if not source.exists():
        pytest.skip("Optional local test0 corpus not installed")
    settings = PageSettings.from_config()
    rules = StyleRule.from_config()
    features = {
        "processing": {"strategy": "structural"},
        "numbering": {"enabled": True, "mode": "safe"},
    }
    document = DocxImporter().load(str(source), rules, features=features)
    output = tmp_path / sample
    export_doc(document, rules, settings, str(output))
    assert output.exists()
    with zipfile.ZipFile(output) as package:
        assert package.testzip() is None
    formatted = Document(output)
    assert formatted.paragraphs
    source_text = "".join(p.text for p in Document(source).paragraphs)
    output_text = "".join(p.text for p in formatted.paragraphs)
    if sample == "02-inline-mixed-segments.docx":
        # The inline title is promoted to a standalone heading, whose terminal
        # period is intentionally removed by the established heading policy.
        assert source_text.startswith("一、同段标题。")
        expected_text = source_text.replace("一、同段标题。", "一、同段标题", 1)
    else:
        expected_text = source_text
    assert output_text == expected_text, "Unexpected visible-text loss in formatting"
