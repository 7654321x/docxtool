"""DocumentJobResult internal schema: no user text or local paths exposed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from docxtool.application.document_result import from_web_task_result, VERSION


def _schema():
    path = Path(__file__).resolve().parents[1] / "src/docxtool/resources/schemas/document-job-result-v1.schema.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_success_projection_is_versioned_without_sensitive_legacy_fields():
    original = {
        "status": "done", "doc_mode": "UNKNOWN", "paragraphs": 5,
        "headings": 2, "body": 3, "duration_ms": 123,
        "output_path": r"C:\\private\\sensitive.docx",
        "output_filename": "secret.docx",
        "error_message": "private document content",
    }
    result = from_web_task_result("job-1", "paper", original)
    assert result["schema_version"] == VERSION
    assert result["output"]["created"] is True
    assert result["counts"]["paragraphs"] == 5
    assert "private" not in json.dumps(result)
    assert "secret" not in json.dumps(result)
    validator = Draft202012Validator(_schema())
    validator.check_schema(_schema())
    assert validator.is_valid(result)
    assert original["status"] == "done"


def test_error_projection_preserves_stable_error_code_not_raw_message():
    result = from_web_task_result("job-2", "official", {
        "status": "error", "error_code": "OUTPUT_DOCX_INVALID",
        "error_message": "private/path/error", "duration_ms": 10
    })
    assert result["error"]["code"] == "OUTPUT_DOCX_INVALID"
    assert not result["output"]["created"]
    assert Draft202012Validator(_schema()).is_valid(result)


@pytest.mark.parametrize("update", [
    {"status": "queued"}, {"duration_ms": -1}, {"paragraphs": True},
    {"error_code": "invalid/path"}, {"headings": -2},
])
def test_invalid_legacy_result_is_not_pretended_valid(update):
    payload = {"status": "done", "duration_ms": 1, "paragraphs": 0, "headings": 0, "body": 0}
    payload.update(update)
    with pytest.raises(ValueError):
        from_web_task_result("job-3", "official", payload)
