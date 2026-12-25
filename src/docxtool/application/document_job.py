"""Versioned internal document-job JSON contract and legacy-host adapter.

This module is an application boundary, not a new public HTTP/SDK protocol.
Original document bytes, local filesystem paths, and raw OOXML stay outside
the JSON envelope. Callers store them behind opaque artifact references.
"""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any, Mapping


DOCUMENT_JOB_SCHEMA_VERSION = "document-job-v1"
_DOCUMENT_TYPES = frozenset({"official", "paper"})
_SOURCE_FORMATS = frozenset({"docx", "doc", "wps"})
_PROCESSING_MODES = frozenset({"strict", "structural", "normalize"})
_RECOGNITION_MODES = frozenset({"legacy", "shadow", "authoritative"})
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class DocumentJobContractError(ValueError):
    """Stable internal validation error without user document content."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _object(value: object, code: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or not all(isinstance(k, str) for k in value):
        raise DocumentJobContractError(code)
    return value


def _string(value: object, code: str, *, required: bool = True) -> str:
    if not isinstance(value, str) or (required and not value.strip()):
        raise DocumentJobContractError(code)
    return value


def _json_mapping(value: object, code: str) -> dict:
    """Copy JSON-safe overlay data; no custom object or nonfinite numbers."""

    _object(value, code)
    import json

    try:
        encoded = json.dumps(value, allow_nan=False, ensure_ascii=False)
        parsed = json.loads(encoded)
    except (ValueError, TypeError, OverflowError) as exc:
        raise DocumentJobContractError(code) from exc
    if not isinstance(parsed, dict):
        raise DocumentJobContractError(code)
    return parsed


def normalize_document_job(payload: object) -> dict[str, Any]:
    """Return a validated, isolated v1 envelope for application dispatch.

    Config details remain domain-owned; this validates only their shared
    transport envelope, never the actual paper/official template semantics.
    """

    data = _object(payload, "JOB_INVALID")
    if data.get("schema_version") != DOCUMENT_JOB_SCHEMA_VERSION:
        raise DocumentJobContractError("JOB_SCHEMA_UNSUPPORTED")
    job_id = _string(data.get("job_id"), "JOB_ID_INVALID")
    if len(job_id) > 128:
        raise DocumentJobContractError("JOB_ID_INVALID")
    document_type = _string(data.get("document_type"), "JOB_DOCUMENT_TYPE_INVALID")
    if document_type not in _DOCUMENT_TYPES:
        raise DocumentJobContractError("JOB_DOCUMENT_TYPE_INVALID")

    source = _object(data.get("source"), "JOB_SOURCE_INVALID")
    original_format = _string(source.get("original_format"), "JOB_SOURCE_FORMAT_INVALID").lower()
    if original_format not in _SOURCE_FORMATS:
        raise DocumentJobContractError("JOB_SOURCE_FORMAT_INVALID")
    artifact_ref = _string(source.get("artifact_ref"), "JOB_SOURCE_REF_INVALID")
    if len(artifact_ref) > 256 or "/" in artifact_ref or "\\" in artifact_ref:
        raise DocumentJobContractError("JOB_SOURCE_REF_INVALID")
    source_hash = source.get("sha256", "")
    if not isinstance(source_hash, str) or (source_hash and not _SHA256_RE.fullmatch(source_hash)):
        raise DocumentJobContractError("JOB_SOURCE_HASH_INVALID")

    processing = _object(data.get("processing"), "JOB_PROCESSING_INVALID")
    strategy = _string(processing.get("strategy"), "JOB_STRATEGY_INVALID").lower()
    if strategy == "smart":
        strategy = "structural"
    if strategy not in _PROCESSING_MODES:
        raise DocumentJobContractError("JOB_STRATEGY_INVALID")
    recognition_mode = processing.get("recognition_mode", "authoritative")
    if not isinstance(recognition_mode, str) or recognition_mode not in _RECOGNITION_MODES:
        raise DocumentJobContractError("JOB_RECOGNITION_MODE_INVALID")
    scope = _object(processing.get("scope", {"type": "whole_document"}), "JOB_SCOPE_INVALID")
    if scope.get("type") == "whole_document":
        if set(scope) != {"type"}:
            raise DocumentJobContractError("JOB_SCOPE_INVALID")
        normalized_scope: dict[str, Any] = {"type": "whole_document"}
    elif scope.get("type") == "source_paragraphs":
        indexes = scope.get("indexes")
        if set(scope) != {"type", "indexes"} or not isinstance(indexes, list) or not indexes:
            raise DocumentJobContractError("JOB_SCOPE_INVALID")
        if any(type(index) is not int or index < 0 for index in indexes) or len(set(indexes)) != len(indexes):
            raise DocumentJobContractError("JOB_SCOPE_INVALID")
        normalized_scope = {"type": "source_paragraphs", "indexes": list(indexes)}
    else:
        raise DocumentJobContractError("JOB_SCOPE_INVALID")

    template = _object(data.get("template"), "JOB_TEMPLATE_INVALID")
    template_id = _string(template.get("id", ""), "JOB_TEMPLATE_INVALID", required=False)
    if document_type == "paper" and not template_id.strip():
        raise DocumentJobContractError("JOB_TEMPLATE_REQUIRED")
    if len(template_id) > 128:
        raise DocumentJobContractError("JOB_TEMPLATE_INVALID")
    configuration = _object(template.get("configuration"), "JOB_CONFIGURATION_INVALID")
    representation = configuration.get("representation")
    if representation not in {"default", "full_config", "sparse_overlay"}:
        raise DocumentJobContractError("JOB_CONFIGURATION_INVALID")
    if document_type == "paper" and representation == "full_config":
        raise DocumentJobContractError("JOB_CONFIGURATION_INVALID")
    if document_type == "official" and representation == "sparse_overlay":
        raise DocumentJobContractError("JOB_CONFIGURATION_INVALID")
    values = _json_mapping(configuration.get("value", {}), "JOB_CONFIGURATION_INVALID")
    if representation == "default" and values:
        raise DocumentJobContractError("JOB_CONFIGURATION_INVALID")

    output = _object(data.get("output"), "JOB_OUTPUT_INVALID")
    if output.get("format") != "docx":
        raise DocumentJobContractError("JOB_OUTPUT_UNSUPPORTED")

    return {
        "schema_version": DOCUMENT_JOB_SCHEMA_VERSION,
        "job_id": job_id,
        "document_type": document_type,
        "source": {
            "original_format": original_format,
            "artifact_ref": artifact_ref,
            **({"sha256": source_hash.lower()} if source_hash else {}),
        },
        "processing": {
            "strategy": strategy,
            "recognition_mode": recognition_mode,
            "scope": normalized_scope,
        },
        "template": {
            "id": template_id,
            "configuration": {"representation": representation, "value": values},
        },
        "output": {"format": "docx"},
    }


def from_legacy_upload(
    task_id: str,
    *,
    request_meta: Mapping[str, Any] | None,
    format_config: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Build internal JSON from the existing Web upload metadata (DOCX only).

    The existing request validator must run first. This adapter does not
    accept old-format Web uploads or replace domain-specific config checks.
    """
    meta = dict(request_meta or {})
    document_type = str(meta.get("format_mode", "official") or "official").strip().lower()
    strategy = meta.get("processing_strategy") or meta.get("processing_mode") or "structural"
    supplied_config = (
        meta.get("paper_format_config")
        if document_type == "paper" else format_config
    )
    representation = (
        "default" if supplied_config is None
        else "sparse_overlay" if document_type == "paper"
        else "full_config"
    )
    return normalize_document_job({
        "schema_version": DOCUMENT_JOB_SCHEMA_VERSION,
        "job_id": task_id,
        "document_type": document_type,
        "source": {"original_format": "docx", "artifact_ref": task_id},
        "processing": {"strategy": str(strategy), "recognition_mode": str(meta.get("recognition_mode") or "authoritative")},
        "template": {
            "id": str(meta.get("paper_template_id") or "") if document_type == "paper" else str(meta.get("preset_id") or ""),
            "configuration": {
                "representation": representation,
                "value": deepcopy(supplied_config) if supplied_config is not None else {},
            },
        },
        "output": {"format": "docx"},
    })


__all__ = [
    "DOCUMENT_JOB_SCHEMA_VERSION",
    "DocumentJobContractError",
    "from_legacy_upload",
    "normalize_document_job",
]
