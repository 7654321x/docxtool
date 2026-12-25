"""Pipeline stage ownership, fail-closed capability and host JSON compatibility."""

from __future__ import annotations

import pytest

from docxtool.application.document_pipeline import (
    DocumentPipeline, DocumentPipelineError,
)
from docxtool.application.document_job import normalize_document_job


def _job(domain="official", source_format="docx"):
    return normalize_document_job({
        "schema_version": "document-job-v1", "job_id": "job-1",
        "document_type": domain,
        "source": {"original_format": source_format, "artifact_ref": "artifact-1"},
        "processing": {"strategy": "structural", "recognition_mode": "authoritative"},
        "template": {
            "id": "science_general" if domain == "paper" else "",
            "configuration": {"representation": "default", "value": {}},
        },
        "output": {"format": "docx"},
    })


def test_pipeline_stage_order_safe_diagnostics_and_result():
    pipeline = DocumentPipeline.from_job(_job(), "format")
    assert pipeline.run_stage("config", lambda: {"ok": True}) == {"ok": True}
    assert pipeline.run_stage("recognize", lambda: 2) == 2
    assert pipeline.run_stage("render", lambda: 3) == 3
    assert pipeline.run_stage("verify", lambda: "verified") == "verified"
    assert [item["stage"] for item in pipeline.diagnostics()] == [
        "config", "recognize", "render", "verify"
    ]
    assert all(item["status"] == "passed" for item in pipeline.diagnostics())
    assert all(item["elapsed_ms"] >= 0 for item in pipeline.diagnostics())
    assert not hasattr(pipeline, "source_path")
    with pytest.raises(DocumentPipelineError, match="PIPELINE_STAGE_ORDER_INVALID"):
        pipeline.run_stage("render", lambda: None)


def test_pipeline_preserves_original_domain_exception_and_failed_status():
    pipeline = DocumentPipeline("paper", "format")
    error = RuntimeError("DOMAIN_PRIVATE_EXCEPTION")
    def fail():
        raise error
    with pytest.raises(RuntimeError) as caught:
        pipeline.run_stage("render", fail)
    assert caught.value is error
    assert pipeline.timings[0].status == "failed"
    assert pipeline.diagnostics()[0].keys() == {
        "stage", "elapsed_ms", "status"
    }
    with pytest.raises(DocumentPipelineError, match="PIPELINE_TERMINATED"):
        pipeline.run_stage("verify", lambda: None)
    with pytest.raises(DocumentPipelineError, match="PIPELINE_TERMINATED"):
        pipeline.run_stage("import", lambda: None)


@pytest.mark.parametrize(("domain", "operation"), [
    ("paper", "unsupported"), ("contract", "recognize"),
    ("official", "bind"),
])
def test_pipeline_rejects_unsupported_capability(domain, operation):
    with pytest.raises(DocumentPipelineError):
        DocumentPipeline(domain, operation)


def test_failure_terminal_state_never_invokes_later_callback():
    pipeline = DocumentPipeline("paper", "format")
    touched = []

    def bad_stage():
        raise ArithmeticError("private error details")

    with pytest.raises(ArithmeticError):
        pipeline.run_stage("import", bad_stage)
    with pytest.raises(DocumentPipelineError, match="PIPELINE_TERMINATED"):
        pipeline.run_stage("recognize", lambda: touched.append(True))
    assert touched == []
    assert [t.stage for t in pipeline.timings] == ["import"]


def test_broken_diagnostic_logger_does_not_override_stage_result(monkeypatch):
    class BrokenLogger:
        def info(self, *_args, **_kwargs):
            raise RuntimeError("logging backend down")

    monkeypatch.setattr(
        "docxtool.application.document_pipeline._PIPELINE_LOGGER",
        BrokenLogger(),
    )
    pipeline = DocumentPipeline("official", "recognize")
    assert pipeline.run_stage("recognize", lambda: 42) == 42
    assert pipeline.timings[0].status == "passed"


def test_legacy_formats_do_not_become_web_capabilities_through_json():
    with pytest.raises(DocumentPipelineError, match="PIPELINE_INPUT_CONVERSION_REQUIRED"):
        DocumentPipeline.from_job(_job(source_format="doc"), "format")
    assert DocumentPipeline.from_job(_job("paper"), "recognize").document_type == "paper"
