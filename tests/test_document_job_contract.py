"""Validation and compatibility tests for internal DocumentJob v1."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from docxtool.application.document_job import (
    DOCUMENT_JOB_SCHEMA_VERSION,
    DocumentJobContractError,
    from_legacy_upload,
    normalize_document_job,
)


def _request(document_type="official"):
    return {
        "schema_version": DOCUMENT_JOB_SCHEMA_VERSION,
        "job_id": "task-123",
        "document_type": document_type,
        "source": {"original_format": "DOCX", "artifact_ref": "artifact-123"},
        "processing": {"strategy": "smart", "recognition_mode": "authoritative"},
        "template": {
            "id": "science_general" if document_type == "paper" else "",
            "configuration": {
                "representation": "sparse_overlay" if document_type == "paper" else "full_config",
                "value": {"styles": {"body": {"font": "宋体"}}},
            },
        },
        "output": {"format": "docx"},
    }


def test_normalizes_internal_envelope_and_isolates_nested_overrides():
    raw = _request()
    normalized = normalize_document_job(raw)

    assert normalized["source"]["original_format"] == "docx"
    assert normalized["processing"]["strategy"] == "structural"
    assert normalized["processing"]["scope"] == {"type": "whole_document"}
    raw["template"]["configuration"]["value"]["styles"]["body"]["font"] = "黑体"
    assert normalized["template"]["configuration"]["value"]["styles"]["body"]["font"] == "宋体"
    json.dumps(normalized, ensure_ascii=False)


def test_legacy_upload_maps_both_domains_without_public_contract_changes():
    official = from_legacy_upload(
        "task-001",
        request_meta={"processing_mode": "smart", "format_mode": "official"},
        format_config={"styles": {"0": {"font": "宋体"}}, "page": {}},
    )
    paper = from_legacy_upload(
        "task-002",
        request_meta={"format_mode": "paper", "paper_template_id": "xizheng", "paper_format_config": {"style_rules": {"body": {"size": 16}}}},
        format_config=None,
    )
    assert official["processing"]["strategy"] == "structural"
    assert official["document_type"] == "official"
    assert official["template"]["configuration"]["representation"] == "full_config"
    assert official["template"]["configuration"]["value"]["page"] == {}
    assert paper["template"]["id"] == "xizheng"
    assert paper["template"]["configuration"]["representation"] == "sparse_overlay"
    assert paper["template"]["configuration"]["value"]["style_rules"]["body"]["size"] == 16


@pytest.mark.parametrize(("field", "value", "code"), [
    ("schema_version", "document-job-v2", "JOB_SCHEMA_UNSUPPORTED"),
    ("document_type", "contract", "JOB_DOCUMENT_TYPE_INVALID"),
    ("output", {"format": "pdf"}, "JOB_OUTPUT_UNSUPPORTED"),
    ("source", {"original_format": "pdf", "artifact_ref": "x"}, "JOB_SOURCE_FORMAT_INVALID"),
    ("source", {"original_format": "docx", "artifact_ref": "../secret"}, "JOB_SOURCE_REF_INVALID"),
])
def test_invalid_envelopes_fail_closed(field, value, code):
    payload = _request()
    payload[field] = value
    with pytest.raises(DocumentJobContractError) as exc:
        normalize_document_job(payload)
    assert exc.value.code == code


def test_scope_only_allows_distinct_nonnegative_source_indexes():
    payload = _request()
    payload["processing"]["scope"] = {"type": "source_paragraphs", "indexes": [0, 3]}
    assert normalize_document_job(payload)["processing"]["scope"]["indexes"] == [0, 3]
    payload["processing"]["scope"]["indexes"] = [True, 3]
    with pytest.raises(DocumentJobContractError, match="JOB_SCOPE_INVALID"):
        normalize_document_job(payload)


def test_paper_template_and_json_safe_overrides_required():
    payload = _request("paper")
    payload["template"]["id"] = ""
    with pytest.raises(DocumentJobContractError, match="JOB_TEMPLATE_REQUIRED"):
        normalize_document_job(payload)
    payload["template"]["id"] = "xizheng"
    payload["template"]["configuration"]["value"] = {"nan": float("nan")}
    with pytest.raises(DocumentJobContractError, match="JOB_CONFIGURATION_INVALID"):
        normalize_document_job(payload)


def test_schema_is_versioned_and_declares_internal_types():
    path = Path(__file__).resolve().parents[1] / "src/docxtool/resources/schemas/document-job-v1.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    assert schema["properties"]["schema_version"]["const"] == DOCUMENT_JOB_SCHEMA_VERSION
    assert schema["properties"]["document_type"]["enum"] == ["official", "paper"]
    assert schema["properties"]["output"]["properties"]["format"]["const"] == "docx"
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(schema)
    validator.check_schema(schema)
    assert validator.is_valid(normalize_document_job(_request()))
    assert validator.is_valid(normalize_document_job(_request("paper")))

    invalid_paper = normalize_document_job(_request("paper"))
    invalid_paper["template"]["configuration"]["representation"] = "full_config"
    assert not validator.is_valid(invalid_paper)
    invalid_official = normalize_document_job(_request())
    invalid_official["template"]["configuration"]["representation"] = "sparse_overlay"
    assert not validator.is_valid(invalid_official)
