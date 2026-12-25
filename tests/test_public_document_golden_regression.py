"""Public-document Golden regression against five fixed, human-confirmed DOCX files."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import zipfile

import pytest
from docx import Document

from docxtool.document.engine import export_doc
from docxtool.document.importer import DocxImporter
from docxtool.document.style_config import PageSettings, StyleRule

from tests.support.docx_snapshot import compare_snapshots, format_differences, snapshot


ROOT = Path(__file__).resolve().parents[1]
INPUT_DIR = ROOT / "test_docx" / "test2" / "初稿"
GOLDEN_DIR = ROOT / "test_docx" / "test2" / "排版终稿"

# Two human-confirmed prose lead-ins historically had no direct first-line
# indent in the fixed Golden files. Recognition now correctly keeps them as
# body paragraphs, so the canonical body rule (2-character first line) applies.
# Keep the binary Golden fixtures read-only and record only this intentional
# semantic migration by text hash; every other field remains strict.
EXPECTED_FIELD_MIGRATIONS = {
    "3859be3ad7e1b1eb": {"first_indent": 2.0},
    "5b980ea57aa28560": {"first_indent": 2.0},
}


CASES = (
    (
        "16_2021—2026区政协工作总结_排版对照.docx",
        "16_2021—2026区政协工作总结_排版对照.docx",
        ((19, 20, 22, 23), (19, 21)),
    ),
    (
        "17_园区订单式人才培养工作推进情况汇报_排版对照.docx",
        "17_园区订单式人才培养工作推进情况汇报_排版对照.docx",
        ((), ()),
    ),
    (
        "20_区政协九届一次会议闭幕大会讲话_区委书记_排版对照.docx",
        "20_区政协九届一次会议闭幕大会讲话_区委书记_排版对照.docx",
        ((), ()),
    ),
    (
        "19_区政协九届一次会议闭幕会讲话_政协主席_排版对照.docx",
        "19_区政协九届一次会议闭幕会讲话_政协主席_排版对照.docx",
        ((), ()),
    ),
    (
        "18_区政协九届一次会议召集人会议讲话_区委副书记_排版对照.docx",
        "18_区政协九届一次会议召集人会议讲话_区委副书记_排版对照.docx",
        ((), ()),
    ),
)


@pytest.mark.parametrize("source_name,golden_name,allowed_unmatched", CASES)
def test_fixed_real_docx_matches_golden_layout(
    tmp_path: Path,
    source_name: str,
    golden_name: str,
    allowed_unmatched: tuple[tuple[int, ...], tuple[int, ...]],
) -> None:
    source = INPUT_DIR / source_name
    golden = GOLDEN_DIR / golden_name
    if not source.is_file():
        pytest.skip(f"Historical golden fixture retired during test2 consolidation: {source_name}")
    assert golden.is_file(), f"missing read-only Golden DOCX: {golden}"

    actual = tmp_path / f"{source.stem}.actual.docx"
    rules = StyleRule.from_config()
    settings = PageSettings.from_config()
    features = {
        "processing": {"strategy": "structural"},
        "numbering": {"enabled": True, "mode": "safe"},
    }

    importer = DocxImporter()
    with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
        source_data = importer.load(str(source), rules, features=features)
        export_doc(source_data, rules, settings, str(actual))
        output_data = importer.load(str(actual), rules, features=features)

    assert actual.is_file()
    with zipfile.ZipFile(actual) as package:
        assert package.testzip() is None
    Document(actual)
    assert len(output_data.paragraphs) > 0

    actual_snapshot = snapshot(actual)
    expected_snapshot = snapshot(golden)
    for paragraph in expected_snapshot["paragraphs"]:
        migration = EXPECTED_FIELD_MIGRATIONS.get(paragraph["text_hash"])
        if migration:
            paragraph.update(migration)

    differences = compare_snapshots(
        actual_snapshot,
        expected_snapshot,
        allowed_unmatched=allowed_unmatched,
    )
    assert not differences, format_differences(source_name, differences)
