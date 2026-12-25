"""Live WPS is not used: verify generated native targets and no-write boundaries."""
import pytest

from docxtool.document.configuration.validation import load_default_format_config
from tests.test_engine_semantic_fidelity import _check_semantics, semantic_document
from tests.wps.test_wps_attachment_page_mark import _HEAD, _TAIL, _format, _sample


def test_complex_paragraphs_are_protected_while_other_rows_are_formatted(tmp_path):
    doc = semantic_document()
    _, out, rows = _format(tmp_path, doc)
    _check_semantics(out)
    assert set(rows) == {0, 1, 2, 3, 8}
    assert rows[8]["runs"]


def test_native_script_and_citation_runs_keep_the_exact_original_text(tmp_path):
    doc = _sample(_HEAD)
    p = doc.add_paragraph("请查阅文件〔1〕〔12〕[2]，面积100m")
    p.add_run("2").font.superscript = True
    p.add_run("，CO")
    p.add_run("2").font.subscript = True
    p.add_run("统计值2。")
    for text in _TAIL:
        doc.add_paragraph(text)
    _, out, rows = _format(tmp_path, doc)
    assert out.paragraphs[4].text == p.text
    scripts = [
        (p.text[r["start_utf16"]:r["end_utf16"]], r["font"].get("Superscript", False))
        for r in rows[4]["runs"] if r["font"].get("Superscript") or r["font"].get("Subscript")
    ]
    assert scripts == [("〔1〕", True), ("〔12〕", True), ("[2]", True), ("2", True), ("2", False)]


@pytest.mark.parametrize("pieces", [("e\u0301",), ("e", "\u0301"), ("1\ufe0f\u20e3",), ("1", "\ufe0f", "\u20e3")])
def test_different_digit_letter_and_body_profiles_keep_whole_graphemes(tmp_path, pieces):
    profile = load_default_format_config()
    profile["styles"][6].update(font="Arial", size="小四")
    profile["styles"][7].update(font="Calibri", size="四号")
    doc = _sample(_HEAD)
    p = doc.add_paragraph("请核对")
    for piece in pieces:
        p.add_run(piece)
    p.add_run("。")
    for text in _TAIL:
        doc.add_paragraph(text)
    _, out, rows = _format(tmp_path, doc, profile)
    cluster = "".join(pieces)
    expected = ("Arial", 12.0) if cluster.startswith("1") else ("Calibri", 14.0)
    target, = [r for r in rows[4]["runs"] if r["start_utf16"] == 3]
    assert target["end_utf16"] == 3 + len(cluster)
    assert (target["font"]["NameAscii"], target["font"]["Size"]) == expected
    assert out.paragraphs[4].text == p.text
