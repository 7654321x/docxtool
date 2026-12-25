"""Paper physical reader/recognizer boundaries and Legacy semantic equivalence."""

from __future__ import annotations

import logging

from docx import Document
from docx.oxml import OxmlElement

from apps.paper.engine.docx_reader import _footnote_texts, read_physical_docx, read_docx
from apps.paper.engine.classifier import classify_document
from apps.paper.recognition.legacy import recognize_authoritative_document
from apps.paper.templates import load_template


def _fixture(path):
    doc = Document()
    doc.add_paragraph("某某大学")
    doc.add_paragraph("论文题目：技术与应用")
    doc.add_paragraph("")
    doc.add_paragraph("摘要")
    doc.add_paragraph("这里是摘要。")
    doc.add_paragraph("关键词：技术")
    doc.add_paragraph("目 录")
    doc.add_paragraph("第一章 绪论")
    doc.add_paragraph("研究背景。")
    doc.add_table(rows=1, cols=1)
    doc.add_paragraph("参考文献")
    doc.add_paragraph("[1] 示例文献")
    doc.save(path)


def _result_facts(document):
    return tuple(
        (paragraph.id, paragraph.type_id, paragraph.text,
         paragraph.meta.get("source_paragraph_index"),
         paragraph.meta.get("number_prefix"),
         paragraph.meta.get("container_kind"))
        for paragraph in document.paragraphs
    )


def test_physical_reader_does_not_guess_semantics_or_drop_blank(tmp_path):
    path = tmp_path / "paper.docx"
    _fixture(path)
    imported = read_physical_docx(path)
    assert len(imported.paragraphs) == 12
    assert all(paragraph.type_id == "body" for paragraph in imported.paragraphs)
    assert any(p.meta.get("is_blank") for p in imported.paragraphs)
    assert any(p.meta.get("block_type") == "table" for p in imported.paragraphs)
    assert imported.paragraphs[3].text == "摘要"
    assert imported.paragraphs[3].meta.get("source_paragraph_index") == 3


def test_recognition_authority_matches_legacy_two_step_facade(tmp_path):
    path = tmp_path / "paper.docx"
    _fixture(path)
    config = load_template("science_general")
    legacy = classify_document(read_docx(path, config), config)
    physical = read_physical_docx(path)
    authoritative = recognize_authoritative_document(physical, config)
    assert _result_facts(authoritative) == _result_facts(legacy)
    assert authoritative.footnotes == legacy.footnotes


def test_toc_field_classification_owned_by_recognition_not_reader(tmp_path):
    path = tmp_path / "toc.docx"
    doc = Document()
    p = doc.add_paragraph("目录")
    run = p.add_run()
    instr = OxmlElement("w:instrText")
    instr.text = ' TOC \\o "1-3" '
    run._r.append(instr)
    doc.save(path)
    imported = read_physical_docx(path)
    assert imported.paragraphs[0].type_id == "body"
    assert imported.paragraphs[0].meta.get("field_instructions")
    recognized = read_docx(path)
    assert recognized.paragraphs[0].meta.get("toc_field") is True


def test_footnote_read_failure_logs_safe_evidence_without_warning_for_absent_part(tmp_path, caplog):
    valid = tmp_path / "normal.docx"
    _fixture(valid)
    missing = tmp_path / "private-missing.docx"
    damaged = tmp_path / "private-damaged.docx"
    damaged.write_bytes(b"invalid archive")
    with caplog.at_level(logging.DEBUG, logger="docx_tool.paper"):
        assert _footnote_texts(valid) == {}
        assert not caplog.records
        assert _footnote_texts(missing) == {}
        assert _footnote_texts(damaged) == {}
    diagnostics = [r.paper_event for r in caplog.records
                   if getattr(r, "paper_event", {}).get("event") == "paper.import.footnotes.read.failed.diagnostic"]
    assert {item["exception_chain"] for item in diagnostics} == {"FileNotFoundError", "BadZipFile"}
    assert "private-missing" not in caplog.text
    assert "private-damaged" not in caplog.text
