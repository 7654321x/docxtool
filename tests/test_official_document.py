from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import docxtool.application.official_document as official_document
from docxtool.application.official_document import (
    OfficialDocumentStageError,
    OfficialRecognitionResult,
)


def test_legacy_official_imports_share_one_patchable_implementation(monkeypatch):
    from docxtool.document import official_service
    from docxtool.document.configuration import wps_profile
    from docxtool.wps_server import format_config

    assert official_document is official_service
    assert OfficialDocumentStageError is official_service.OfficialDocumentStageError
    assert format_config is wps_profile
    marker = object()
    monkeypatch.setattr(official_document, "export_doc", marker)
    assert official_service.export_doc is marker
    monkeypatch.setattr(format_config, "load_active_format_profile", lambda: {"format_config": {}})
    assert wps_profile.execution_profile(None) == {}


def test_recognize_official_document_loads_config_and_merges_feature_overrides(
    monkeypatch,
):
    calls = {}
    rules = [SimpleNamespace(name="rule")]
    settings = SimpleNamespace(name="settings")

    def fake_load_rules_and_settings(config):
        calls["config"] = config
        return rules, settings, {
            "processing": {"strategy": "strict", "configured": True},
            "nested": {"keep": "yes", "replace": "old"},
        }

    class FakeImporter:
        def load(self, filepath, loaded_rules, **kwargs):
            calls["import"] = (filepath, loaded_rules, kwargs)
            return SimpleNamespace(doc_mode="NORMAL", paragraphs=[])

    monkeypatch.setattr(
        official_document, "load_rules_and_settings", fake_load_rules_and_settings
    )
    monkeypatch.setattr(official_document, "DocxImporter", FakeImporter)

    result = official_document.recognize_official_document(
        Path("source.docx"),
        format_config={"profile": "official"},
        processing_strategy="smart",
        recognition_mode="review",
        strict_preservation=False,
        feature_overrides={
            "processing": {"override": True},
            "nested": {"replace": "new", "added": 1},
        },
    )

    assert calls["config"] == {"profile": "official"}
    assert calls["import"][0] == "source.docx"
    assert calls["import"][1] is rules
    assert calls["import"][2] == {
        "features": {
            "processing": {
                "strategy": "structural",
                "configured": True,
                "override": True,
            },
            "nested": {"keep": "yes", "replace": "new", "added": 1},
            "recognition": {"mode": "review"},
        },
        "strict_preservation": False,
        "recognition_mode": "review",
        "format_scope": None,
        "format_scope_resolver": None,
    }
    assert result.document.doc_mode == "NORMAL"
    assert result.rules == tuple(rules)
    assert result.settings is settings
    assert result.features["processing"]["strategy"] == "structural"


def test_recognize_official_document_defaults_processing_to_structural(monkeypatch):
    captured = {}

    monkeypatch.setattr(
        official_document,
        "load_rules_and_settings",
        lambda _config: ((), SimpleNamespace(), {}),
    )

    class FakeImporter:
        def load(self, _filepath, _rules, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(doc_mode="NORMAL", paragraphs=[])

    monkeypatch.setattr(official_document, "DocxImporter", FakeImporter)

    result = official_document.recognize_official_document("source.docx")

    assert result.features["processing"] == {"strategy": "structural"}
    assert captured["recognition_mode"] == "authoritative"


def test_format_recognized_official_document_reuses_result_and_forwards_engine_options(
    tmp_path: Path, monkeypatch
):
    recognition = OfficialRecognitionResult(
        document=SimpleNamespace(),
        rules=("rule",),
        settings=SimpleNamespace(),
        features={
            "numbered_bold_enabled": False,
            "page_number_enabled": True,
            "numbering": {"enabled": False},
            "page_number": {"format": "roman"},
            "signature_block": {"enabled": True},
            "table_format": {"enabled": True},
            "cleanup": {"enabled": True},
            "letterhead": {"enabled": False},
        },
    )
    calls = {}

    def fake_export(document, rules, settings, output_path, **kwargs):
        calls["export"] = (document, rules, settings, output_path, kwargs)
        return {"compatibility_warnings": ["warning"]}

    def fake_validate(output_path):
        calls["validate"] = output_path

    monkeypatch.setattr(official_document, "export_doc", fake_export)
    monkeypatch.setattr(official_document, "validate_docx_integrity", fake_validate)

    target = tmp_path / "formatted.docx"
    result = official_document.format_recognized_official_document(
        recognition,
        target,
        numbered_bold_enabled=True,
        page_number_enabled=False,
        numbering_options={"enabled": True},
        page_number_options={"format": "arabic"},
        signature_block_options={"enabled": False},
        table_format_options={"enabled": False},
        cleanup_options={"enabled": False},
        letterhead_options={"enabled": True},
        style_profile="wps_docxtool",
    )

    assert calls["export"] == (
        recognition.document,
        recognition.rules,
        recognition.settings,
        str(target),
        {
            "numbered_bold_enabled": True,
            "page_number_enabled": False,
            "numbering_options": {"enabled": True},
            "page_number_options": {"format": "arabic"},
            "signature_block_options": {"enabled": False},
            "table_format_options": {"enabled": False},
            "cleanup_options": {"enabled": False},
            "letterhead_options": {"enabled": True},
            "style_profile": "wps_docxtool",
        },
    )
    assert calls["validate"] == str(target)
    assert result.recognition is recognition
    assert result.export_stats == {"compatibility_warnings": ["warning"]}


def test_format_official_document_calls_recognize_then_format(monkeypatch):
    events = []
    recognition = object()
    formatted = object()

    def fake_recognize(filepath, **kwargs):
        events.append(("recognize", filepath, kwargs))
        return recognition

    def fake_format(value, output_path, **kwargs):
        events.append(("format", value, output_path, kwargs))
        return formatted

    monkeypatch.setattr(official_document, "recognize_official_document", fake_recognize)
    monkeypatch.setattr(
        official_document,
        "format_recognized_official_document",
        fake_format,
    )

    assert official_document.format_official_document(
        "source.docx",
        "target.docx",
        processing_strategy="smart",
        style_profile="docxtool",
    ) is formatted
    assert [event[0] for event in events] == ["recognize", "format"]
    assert events[1][1] is recognition


def test_stage_error_preserves_original_cause(monkeypatch):
    cause = ValueError("config is invalid")

    def fail(_config):
        raise cause

    monkeypatch.setattr(official_document, "load_rules_and_settings", fail)

    with pytest.raises(OfficialDocumentStageError) as exc_info:
        official_document.recognize_official_document("source.docx")

    assert exc_info.value.stage == "config_load"
    assert exc_info.value.__cause__ is cause


def test_wps_scope_errors_are_passed_through(monkeypatch):
    monkeypatch.setattr(
        official_document,
        "load_rules_and_settings",
        lambda _config: ((), SimpleNamespace(), {}),
    )

    class FakeImporter:
        def load(self, *_args, **_kwargs):
            raise ValueError("WPS_FORMAT_SCOPE_BIND_FAILED")

    monkeypatch.setattr(official_document, "DocxImporter", FakeImporter)

    with pytest.raises(ValueError, match="WPS_FORMAT_SCOPE_BIND_FAILED") as exc_info:
        official_document.recognize_official_document("source.docx")

    assert not isinstance(exc_info.value, OfficialDocumentStageError)
