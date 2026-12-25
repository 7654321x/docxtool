from __future__ import annotations

import base64
import json

import pytest

from docxtool.paths import default_format_config_path
from docxtool.web import app as server
from docxtool.web.format_request import (
    FormatConfigRequestError,
    decode_format_config,
    processing_strategy_from_mode,
    upload_request_meta,
    validate_requested_processing_mode,
)


def _format_config_headers(config: dict) -> dict[str, str]:
    raw = json.dumps(config, ensure_ascii=False).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return {
        "X-Format-Config": encoded,
        "X-Format-Config-Encoding": "base64url-json",
    }


def test_format_request_decodes_default_config_and_matches_app_facade():
    data = json.loads(default_format_config_path().read_text(encoding="utf-8"))
    headers = _format_config_headers(data)

    decoded = decode_format_config(headers, max_header_bytes=96 * 1024, max_json_bytes=64 * 1024)

    assert decoded == data
    assert server._decode_format_config(headers) == decoded


def test_format_request_rejects_invalid_config_with_stable_error():
    headers = _format_config_headers({"styles": [], "page": {"width_cm": "NaN"}})

    with pytest.raises(FormatConfigRequestError) as error:
        decode_format_config(headers, max_header_bytes=96 * 1024, max_json_bytes=64 * 1024)

    assert error.value.code == "FORMAT_CONFIG_INVALID"
    assert error.value.field == "page.width_cm"
    assert error.value.status == 400


def test_format_request_upload_meta_and_processing_mode_validation():
    meta = upload_request_meta(
        {
            "X-Processing-Mode": "smart",
            "X-Preset-Id": "preset-1",
            "X-Preset-Name": "%E6%A0%87%E5%87%86",
            "X-Template-Type": "official",
        }
    )

    assert meta["processing_mode"] == "smart"
    assert meta["preset_name"] == "标准"
    assert processing_strategy_from_mode("smart") == "structural"
    validate_requested_processing_mode({"processing": {"strategy": "structural"}}, meta)
    assert meta["processing_strategy"] == "structural"

    with pytest.raises(FormatConfigRequestError) as error:
        validate_requested_processing_mode({"processing": {"strategy": "strict"}}, {"processing_mode": "smart"})
    assert error.value.code == "PROCESSING_MODE_CONFLICT"


@pytest.mark.parametrize(("header", "fields", "expected"), [
    (None, {}, "structural"),
    (None, {"processing": {"strategy": "strict"}}, "strict"),
    (None, {"processing": {"mode": "strict"}}, "strict"),
    (None, {"processing_mode": "normalize"}, "normalize"),
    (None, {"mode": "strict"}, "strict"),
    ("strict", {}, "strict"),
    ("smart", {"processing": {"strategy": "smart"}}, "structural"),
    ("structural", {"processing": {"mode": " SMART "}}, "structural"),
    ("strict", {"processing": {"strategy": "STRICT", "mode": "smart"}}, "strict"),
])
def test_web_processing_mode_uses_the_same_aliases_as_the_official_service(header, fields, expected):
    from docxtool.application.document_job import from_legacy_upload
    from docxtool.document.configuration.validation import load_rules_and_settings

    headers = _format_config_headers({"page": {}, "styles": [], **fields})
    if header is not None:
        headers["X-Processing-Mode"] = header
    config = server._decode_format_config(headers)
    meta = upload_request_meta(headers)
    server._validate_requested_processing_mode(config, meta)
    job = from_legacy_upload("scope-test", request_meta=meta, format_config=config)
    assert meta["processing_strategy"] == job["processing"]["strategy"] == expected
    if fields:
        assert load_rules_and_settings(config)[2]["processing"]["strategy"] == expected
    if header is None and fields:
        assert meta["processing_mode"] == expected


@pytest.mark.parametrize(("header", "fields", "code"), [
    ("normalize", {"processing": {"strategy": "strict"}}, "PROCESSING_MODE_CONFLICT"),
    ("smart", {"processing": {"mode": "strict"}}, "PROCESSING_MODE_CONFLICT"),
    ("strict", {"mode": "smart"}, "PROCESSING_MODE_CONFLICT"),
    ("smart", {"processing_mode": "normalize"}, "PROCESSING_MODE_CONFLICT"),
    ("unsafe", {}, "PROCESSING_MODE_INVALID"),
])
def test_web_processing_conflicts_keep_the_transport_error(header, fields, code):
    headers = _format_config_headers({"page": {}, "styles": [], **fields})
    headers["X-Processing-Mode"] = header
    with pytest.raises(FormatConfigRequestError) as error:
        server._validate_requested_processing_mode(server._decode_format_config(headers), upload_request_meta(headers))
    assert (error.value.status, error.value.code, error.value.field) == (400, code, "X-Processing-Mode")


def test_web_transport_keeps_stored_values_and_resolves_global_spacing_for_rendering():
    from docxtool.document.configuration.validation import load_rules_and_settings

    encoded = json.loads(default_format_config_path().read_text(encoding="utf-8"))
    encoded["page"].update(space_before_line=2.5, space_after_line=1.5)
    encoded["styles"][2].update(spacing_before=0, spacing_after=0, spacing_after_follow_global=True)
    encoded["styles"][5]["align"] = "奇右偶左"
    encoded["styles"][16]["glossary_label_font"] = "宋体"
    decoded = decode_format_config(
        _format_config_headers(encoded), max_header_bytes=96*1024, max_json_bytes=64*1024,
    )
    rules, _, _ = load_rules_and_settings(decoded)
    assert decoded["styles"][2]["spacing_after"] == 0
    assert rules[2].spacing_before == 0
    assert rules[2].spacing_after == 1.5
    assert rules[2].spacing_before_explicit and rules[2].spacing_after_explicit
    assert rules[5].alignment == "左对齐"
    assert rules[8].alignment == "奇右|偶左"
    assert rules[16].glossary_label_font == "宋体"
