"""Internal safe result envelope for all document modes."""

from __future__ import annotations

VERSION = "document-job-result-v1"


def from_web_task_result(task_id: str, domain: str, result: dict) -> dict:
    """Translate one completed Web result without exposing filenames or text."""
    if not isinstance(task_id, str) or not task_id or len(task_id) > 128:
        raise ValueError("JOB_RESULT_ID_INVALID")
    if domain not in {"official", "paper"}:
        raise ValueError("JOB_RESULT_DOMAIN_INVALID")
    status = result.get("status")
    if status not in {"done", "error"}:
        raise ValueError("JOB_RESULT_STATUS_INVALID")
    counts = {key: result.get(key, 0) for key in ("paragraphs", "headings", "body")}
    if any(type(value) is not int or value < 0 for value in counts.values()):
        raise ValueError("JOB_RESULT_COUNT_INVALID")
    duration = result.get("duration_ms", 0)
    if type(duration) is not int or duration < 0:
        raise ValueError("JOB_RESULT_DURATION_INVALID")
    error_code = result.get("error_code") or ""
    if not isinstance(error_code, str) or len(error_code) > 128 or any(
        not (char.isascii() and (char.isalnum() or char == "_"))
        for char in error_code
    ):
        raise ValueError("JOB_RESULT_ERROR_INVALID")
    if status == "done" and error_code:
        raise ValueError("JOB_RESULT_ERROR_INVALID")
    return {
        "schema_version": VERSION,
        "job_id": task_id,
        "document_type": domain,
        "status": "succeeded" if status == "done" else "failed",
        "output": {"created": status == "done"},
        "counts": counts,
        "timing": {"duration_ms": duration},
        "error": {"code": error_code},
    }
