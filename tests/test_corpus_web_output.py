"""The corpus adapter must emit real files and label the scope of each verdict."""
from types import SimpleNamespace

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from scripts import corpus_web_output as web
from docxtool.document.configuration.validation import load_default_format_config


def _case(path, **kw):
    return dict({"id": "example", "kind": "official", "group": "local", "source": path, "reference": None}, **kw)


def _doc(path, *, table=False):
    doc = Document()
    p = doc.add_paragraph()
    p.add_run("Alpha")
    p.add_run("Beta")
    if table:
        doc.add_table(1, 1)
    doc.save(path)
    return doc


def test_actual_web_output_respects_profile_without_touching_input(tmp_path):
    s, target = tmp_path / "source.docx", tmp_path / "out.docx"
    _doc(s)
    before = s.read_bytes()
    config = load_default_format_config()
    config["page"]["grid_alignment"] = "无网格"
    receipt = web.run_web(_case(s), target, config)
    assert receipt["status"] == "PASS" and receipt["output_valid"] is True
    assert not receipt["full_format_verified"]
    assert receipt["profile_format_status"] == "NOT_VERIFIED"
    assert receipt["effective_strategy"] == "structural"
    assert receipt["effective_numbering"]["mode"] == "safe"
    grid, = Document(target).sections[0]._sectPr.findall(qn("w:docGrid"))
    assert grid.get(qn("w:type")) == "default"
    assert before == s.read_bytes()
    for output in (s, target):
        original = output.read_bytes()
        repeat = web.run_web(_case(s), output, config)
        assert (repeat["status"], repeat["error_code"]) == ("FAIL", "NEW_ISOLATED_DOCX_REQUIRED")
        assert output.read_bytes() == original


def test_document_state_is_checked_on_the_emitted_file_not_the_engine_return(tmp_path, monkeypatch):
    source, target = tmp_path / "input.docx", tmp_path / "out.docx"
    _doc(source, table=True)

    def emit(*args, **kwargs):
        _doc(target)
        return SimpleNamespace(output_path=target, recognition=SimpleNamespace(features={}))
    monkeypatch.setattr(web.benchmark, "format_official_document", emit)
    received = web.run_web(_case(source), target, load_default_format_config())
    assert received["output_valid"] and received["status"] == "REVIEW"
    assert "POSSIBLE_TABLE_LOSS" in received["observations"]


def test_unsupported_kind_and_broken_output_fail_closed(tmp_path, monkeypatch):
    s, target = tmp_path / "source.docx", tmp_path / "bad.docx"
    _doc(s)
    config = load_default_format_config()
    assert web.run_web(_case(s, kind="paper"), target, config)["error_code"] == "UNSUPPORTED_CORPUS_KIND"
    assert not target.exists()

    def bad(*args, **kwargs):
        target.write_bytes(b"not a docx")
        return SimpleNamespace(output_path=target, recognition=SimpleNamespace(features={}))
    monkeypatch.setattr(web.benchmark, "format_official_document", bad)
    received = web.run_web(_case(s), target, config)
    assert received["status"] == "FAIL" and not received["output_valid"] and received["error_code"]


@pytest.mark.parametrize("change", ["none", "middle", "inherited", "duplicate", "complex", "unbound"])
def test_reference_override_requires_all_runs_and_styles_in_reported_span(tmp_path, change):
    ref, out = tmp_path / "ref.docx", tmp_path / "out.docx"
    doc = _doc(ref)
    p = doc.paragraphs[0]
    for run in p.runs:
        run.bold = False
    if change == "middle":
        p.runs[-1].bold = True
    elif change == "inherited":
        p.style.font.bold = True
    elif change == "duplicate":
        p.runs[-1]._r.rPr.append(OxmlElement("w:b"))
    elif change == "complex":
        p.runs[-1]._r.rPr.append(OxmlElement("w:rtl"))
    elif change == "unbound":
        p.runs[-1].text = "X"
    doc.save(out)
    proof = web._legacy_bold_equivalence(ref, out, [0])
    if change == "none":
        assert proof["covered_utf16"] == 9
    else:
        assert proof is None


def test_byte_identical_final_is_not_counted_as_independent_style_evidence(tmp_path):
    s, r, o = [tmp_path / name for name in ("source.docx", "ref.docx", "out.docx")]
    _doc(s)
    r.write_bytes(s.read_bytes())
    receipt = web.run_web(_case(s, reference=r), o, load_default_format_config())
    assert receipt["reference_status"] == "SOURCE_COPY" and not receipt["reference_style_audit_eligible"]
