"""Safety and pairing tests for the opt-in local WPS corpus verifier."""
from pathlib import Path

import pytest
from docx import Document
from docx.enum.section import WD_SECTION
from docx.shared import Pt

from scripts.wps_paired_corpus_verify import (
    compare_reference,
    paired_files,
    run,
    simulate_host_snapshot,
    structure,
)


def test_pairing_rejects_missing_duplicate_and_unrecognized_ids(tmp_path: Path):
    drafts, finals = tmp_path / "初稿", tmp_path / "排版终稿"
    drafts.mkdir()
    finals.mkdir()
    source = drafts / "01-private.docx"
    final = finals / "01-private_final.docx"
    source.touch()
    final.touch()
    assert paired_files(tmp_path) == {"T2-01": (source, final)}
    (finals / "02-unpaired.docx").touch()
    with pytest.raises(ValueError, match="CORPUS_UNPAIRED"):
        paired_files(tmp_path)
    (drafts / "01-also-duplicate.docx").touch()
    with pytest.raises(ValueError, match="CORPUS_AMBIGUOUS_ID"):
        paired_files(tmp_path)


def test_snapshot_models_authored_page_feed_at_section_end_without_inventing_identity():
    from docx.enum.text import WD_BREAK
    from docx.oxml import OxmlElement
    from apps.wps.control.native_format_plan import _host_rows

    doc = Document()
    p = doc.add_paragraph("甲🙂")
    p.add_run().add_break(WD_BREAK.PAGE)
    p._p.get_or_add_pPr().append(OxmlElement("w:sectPr"))
    doc.add_paragraph("乙")
    snapshot = simulate_host_snapshot(doc, "compound")
    rows = _host_rows(snapshot, doc, retained=set())
    assert rows[0]["raw_text"] == "甲🙂\f"
    assert rows[0]["range_end"] == rows[1]["range_start"] == 5
    assert "native_para_id" not in rows[0]


def test_host_snapshot_models_utf16_table_and_section_markers():
    doc = Document()
    doc.add_paragraph("A😀")
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "B"
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.add_paragraph("C")
    rows = simulate_host_snapshot(doc, "T2-01")["paragraphs"]
    assert [(r["raw_text"], r["range_start"], r["range_end"], r["is_in_table"]) for r in rows] == [
        ("A😀", 0, 4, False), ("B", 4, 6, True), ("\f", 6, 7, False), ("C", 7, 9, False),
    ]


def test_comparison_reports_only_content_alignment_and_format_counts():
    original, old = Document(), Document()
    original.add_paragraph("same text").add_run(" token").font.size = Pt(12)
    old.add_paragraph().add_run("same text token").font.size = Pt(16)
    actual = compare_reference(original, old)
    assert actual["normalized_text_sequence_equal"]
    assert actual["matched_nonblank_paragraphs"] == 1
    assert actual["format_difference_counts"]["font_size_pt"] == 1
    assert "token" not in repr(actual)


def test_offline_plan_does_not_call_network_or_change_either_input(tmp_path, monkeypatch):
    import socket

    def forbidden(*_args, **_kwargs):
        raise AssertionError("offline verifier must not open sockets")

    monkeypatch.setattr(socket, "socket", forbidden)
    drafts, finals = tmp_path / "初稿", tmp_path / "排版终稿"
    drafts.mkdir()
    finals.mkdir()
    source, final = drafts / "01-private.docx", finals / "01-private_final.docx"
    doc = Document()
    doc.add_paragraph("离线合成验收标题")
    doc.add_paragraph("这是一份离线合成验收正文。")
    doc.save(source)
    doc.paragraphs[1].runs[0].font.size = Pt(19)
    doc.save(final)
    before = source.read_bytes(), final.read_bytes()
    summary = run(tmp_path, "T2-01")
    assert summary["real_wps"] == "NOT_RUN"
    assert summary["status_counts"] == {"PLAN_PASS": 1}, summary
    assert (source.read_bytes(), final.read_bytes()) == before
    assert "private" not in repr(summary)
    assert "合成验收" not in repr(summary)


def test_footer_reference_metrics_do_not_leak_text_or_treat_total_pages_as_page():
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document()
    footer = doc.sections[0].footer.paragraphs[0]
    footer.add_run("private footer")
    for instruction in ("PAGE \\* MERGEFORMAT", "NUMPAGES", "PAGEREF category-private"):
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), instruction)
        footer._p.append(field)
    bookmark = OxmlElement("w:bookmarkStart")
    bookmark.set(qn("w:id"), "9")
    bookmark.set(qn("w:name"), "DctWpsPN1_TestOnly")
    footer._p.insert(0, bookmark)
    actual = structure(doc)
    assert actual["footer_refs"] == actual["footer_parts"] == 1
    assert actual["page_field_occurrences"] == actual["plugin_page_marker_candidates"] == 1
    assert "private" not in repr(actual)
