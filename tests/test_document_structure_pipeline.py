from __future__ import annotations

import logging

import pytest
from docx import Document

from docxtool.document.importer import DocxImporter
from docxtool.document.style_config import load_rules_and_settings


@pytest.mark.parametrize("mode", ["strict", "structural", "normalize"])
def test_pipeline_builds_structure_tree_for_every_processing_mode(tmp_path, mode):
    source = tmp_path / f"structure-{mode}.docx"
    document = Document()
    document.add_paragraph("测试标题")
    document.add_paragraph("一、工作要求")
    document.add_paragraph("正文内容。")
    document.save(source)
    rules, _settings, features = load_rules_and_settings({"mode": mode})

    data = DocxImporter().load(str(source), rules, features=features)

    assert data.recognition_structure is not None
    assert data.recognition_structure.root is not None
    assert data.recognition_diagnostics["structure_tree"] == "built"


def test_structure_lifecycle_log_contains_only_safe_summary_fields(tmp_path, caplog):
    source = tmp_path / "structure-log.docx"
    source_text = "不应进入结构日志的正文内容"
    document = Document()
    document.add_paragraph("测试标题")
    document.add_paragraph(source_text)
    document.save(source)
    rules, _settings, features = load_rules_and_settings({"mode": "structural"})
    caplog.set_level(logging.INFO, logger="docx_tool")

    DocxImporter().load(str(source), rules, features=features)

    record = next(
        item
        for item in caplog.records
        if getattr(item, "event", "") == "structure.analysis.complete"
    )
    assert isinstance(record.structure_node_count, int)
    assert isinstance(record.heading_count, int)
    assert isinstance(record.attachment_count, int)
    assert isinstance(record.structure_issue_count, int)
    assert source_text not in caplog.text
