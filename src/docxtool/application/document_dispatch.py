"""Internal Web domain dispatch based on the versioned DocumentJob envelope.

The HTTP and WPS transports keep their existing contracts. Legacy validation
remains upstream; a paper request lacking its template still follows the
existing Paper error handler so the public error code is unchanged.
"""

from __future__ import annotations

from typing import Any, Mapping

from .document_job import DocumentJobContractError, from_legacy_upload
from .document_pipeline import DocumentPipeline


def select_web_document_type(
    task_id: str,
    format_config: Mapping[str, Any] | None,
    request_meta: Mapping[str, Any] | None,
) -> str:
    """Select the domain from one normalized internal contract.

    Only incomplete paper-template requests use the existing error path.
    Domain configuration validation is not moved out of its canonical owner.
    """
    meta = request_meta or {}
    raw_mode = str(meta.get("format_mode", "official") or "official").strip().lower()
    try:
        envelope = from_legacy_upload(
            task_id, request_meta=meta, format_config=format_config
        )
    except DocumentJobContractError as exc:
        if raw_mode == "paper" and exc.code == "JOB_TEMPLATE_REQUIRED":
            return "paper"
        raise
    return DocumentPipeline.from_job(envelope, "format").document_type


__all__ = ["select_web_document_type"]
