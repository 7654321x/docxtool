"""Split regression tests from the former test_wps_app module (test_wps_diagnostics.py)."""

# ruff: noqa: F405



import subprocess
import logging
import pytest

from tests.wps.support.wps_app_support import *  # noqa: F401,F403,F405
from apps.wps.control.logging_adapter import log_failure_diagnostics
from apps.wps.control.server import (
    WpsControlApplication,
    WpsControlHttpServer,
    _log_unexpected_request_failure,
)



def test_ribbon_exposes_official_actions_and_gates_optional_tools():
    ribbon_path = (Path(__file__).resolve().parents[2] / "src" / "apps" / "wps") / "ribbon.xml"
    root = ElementTree.parse(ribbon_path).getroot()
    manifest = ElementTree.parse(ribbon_path.parent / "manifest.xml").getroot()
    assert manifest.findtext("Name") == "WPS一键排版工具"
    assert manifest.findtext("Description") == "WPS 公文一键排版插件，提供排版、格式设置、预览和版头功能"
    namespace = {"ui": "http://schemas.microsoft.com/office/2006/01/customui"}
    tabs = root.findall(".//ui:tab", namespace)
    groups = root.findall(".//ui:group", namespace)
    assert [(tab.get("id"), tab.get("label")) for tab in tabs] == [("docxtoolTab", "一键排版")]
    assert [(group.get("id"), group.get("label")) for group in groups] == [("docxtoolPanel", "一键排版")]
    buttons = root.findall(".//ui:button", namespace)
    assert [(button.get("id"), button.get("label")) for button in buttons] == [
        ("apply", None),
        ("cancel_apply", "取消排版"),
        ("format_settings", "格式设置"),
        ("preview", "预览格式"),
        ("clear_preview", "清除预览"),
        ("add_letterhead", "添加版头"),
        ("optional_tools", None),
    ]
    assert buttons[-1].get("getVisible") == "GetOptionalToolsVisible"
    assert buttons[-1].get("getLabel") == "GetOptionalToolsLabel"
    assert buttons[1].get("getVisible") == "GetCancelVisible"
    assert buttons[0].get("getLabel") == "GetApplyLabel"
    assert all(button.get("getEnabled") == "GetActionEnabled" for button in buttons)
    assert all(button.get("getImage") == "GetImage" for button in buttons)
    for name in ("ribbon-apply", "ribbon-cancel", "ribbon-settings", "ribbon-preview", "ribbon-clear-preview", "ribbon-letterhead", "taskpane"):
        icon_path = ribbon_path.parent / "images" / f"{name}.svg"
        icon_root = ElementTree.parse(icon_path).getroot()
        assert icon_root.tag == "{http://www.w3.org/2000/svg}svg"
        assert icon_root.get("viewBox") == "0 0 24 24"

def test_compatibility_warnings_are_json_safe_and_bounded():
    warnings = _safe_warnings([
        "plain warning",
        {"code": "TEST", "count": 2, "nested": {"hidden": True}},
        object(),
    ])
    assert warnings == ["plain warning", {"code": "TEST", "count": 2}]

def test_wps_production_code_does_not_contain_old_second_format_engine():
    root = (Path(__file__).resolve().parents[2] / "src" / "apps" / "wps")
    forbidden = (
        "LocalFormatCommandGenerator",
        "WpsApiDocumentExecutor",
        "paragraph.set_font",
        "paragraph.set_spacing",
        "section.set_page_setup",
    )
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".py", ".js"}:
            continue
        if "tests" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"old formatting engine token {token!r} found in {path}"

def test_wps_bootstrap_structure_is_explicit():
    root = (Path(__file__).resolve().parents[2] / "src" / "apps" / "wps")
    index_source = (root / "index.html").read_text(encoding="utf-8")
    assert './main.js' in index_source
    for token in (
        "runtime/runtime-config.js",
        "js/bootstrap-log.js",
        "js/ribbon.js",
        "host-runtime.js",
        "taskpane.js",
        "PluginStorage",
        "Application",
        "fetch(",
        "runPreview",
        "runFormat",
        "buildHostSnapshot",
        "OnAddinLoad",
        "OnAction",
    ):
        assert token not in index_source

    main_source = (root / "main.js").read_text(encoding="utf-8")
    for token in (
        "runPreview",
        "runFormat",
        "buildHostSnapshot",
        "applyPreviewComments",
        "pollTaskpaneRequests",
        "DocxImporter",
    ):
        assert token not in main_source
    expected_order = (
        "runtime/config",
        "js/bootstrap-log.js",
        "js/user-error-messages.js",
        "host-runtime.js",
        "js/ribbon.js",
        "js/bootstrap-complete.js",
    )
    for source in expected_order:
        assert source in main_source
    positions = [main_source.index(source) for source in expected_order]
    assert positions == sorted(positions)
    assert "document.write(" not in main_source
    assert "response.json()" in main_source
    assert "document.createElement(\"script\")" in main_source
    assert "?v=" not in main_source
    assert "async " in main_source

    ribbon_source = (root / "js" / "ribbon.js").read_text(encoding="utf-8")
    for callback in ("onAddinLoad", "onAction", "getActionEnabled", "getImage"):
        assert re.search(rf"^function {callback}\(", ribbon_source, re.MULTILINE)
    assert 'return "images/taskpane.svg"' in ribbon_source
    assert "window.DocxToolHostRuntime.start()" in ribbon_source

def test_wps_logging_uses_ten_mib_rotating_file(tmp_path):
    logging_adapter.configure_wps_logging(tmp_path)
    handler = logging_adapter._WPS_FILE_HANDLER
    try:
        assert isinstance(handler, RotatingFileHandler)
        assert handler.maxBytes == 10 * 1024 * 1024
        assert handler.backupCount == 5
        assert handler.encoding.lower().replace("-", "") == "utf8"
        logging_adapter.log_event("INFO", "test", "log.info", "normal-message")
        logging_adapter.log_event("WARNING", "test", "log.warning", "warning-message")
        logging_adapter.log_event("ERROR", "test", "log.error", "error-message")
        handler.flush()
        content = Path(handler.baseFilename).read_text(encoding="utf-8")
        assert "normal-message" in content
        assert "warning-message" in content
        assert "error-message" in content
        assert "\x1b[" not in content
    finally:
        logging_adapter._close_wps_handlers(logging_adapter.LOGGER)

def test_wps_windows_rotation_sharing_error_defers_without_losing_log(tmp_path, monkeypatch):
    handler = logging_adapter._SharingSafeRotatingFileHandler(
        tmp_path / "runtime.log", maxBytes=1, backupCount=1, encoding="utf-8"
    )
    try:
        attempts = []

        def blocked_rotation(_source, _target):
            attempts.append(1)
            error = PermissionError("another process holds the log")
            error.winerror = 32
            raise error

        monkeypatch.setattr(handler, "rotate", blocked_rotation)
        for message in ("first", "second", "third"):
            record = logging.LogRecord(
                "test", logging.INFO, __file__, 1, message, (), None
            )
            handler.emit(record)
        handler.flush()
        assert len(attempts) == 1
        assert all(
            value in (tmp_path / "runtime.log").read_text(encoding="utf-8")
            for value in ("first", "second", "third")
        )
        monkeypatch.setattr(handler, "rotate", lambda source, target: Path(source).rename(target))
        handler._retry_after = 0
        handler.emit(logging.LogRecord("test", logging.INFO, __file__, 1, "fourth", (), None))
        assert (tmp_path / "runtime.log.1").exists()
        assert "fourth" in (tmp_path / "runtime.log").read_text(encoding="utf-8")
    finally:
        handler.close()


def test_wps_rotation_other_os_errors_are_not_suppressed(tmp_path, monkeypatch):
    handler = logging_adapter._SharingSafeRotatingFileHandler(
        tmp_path / "runtime.log", maxBytes=1, backupCount=1, encoding="utf-8"
    )
    try:
        def other_error(_source, _target):
            raise OSError("disk or permission error unrelated to WinError 32")

        monkeypatch.setattr(handler, "rotate", other_error)
        with pytest.raises(OSError, match="unrelated"):
            handler.doRollover()
        assert handler._retry_after == 0
    finally:
        handler.close()


def test_control_request_id_header_reaches_dispatch(monkeypatch, tmp_path):
    observed = []

    def fake_dispatch(self, path, body, request_id=""):
        observed.append((path, body, request_id))
        return {"status": "ok"}

    monkeypatch.setattr(server_module.WpsControlApplication, "dispatch", fake_dispatch)
    server = server_module.create_server(tmp_path, "test-token", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    try:
        connection.request(
            "POST",
            "/v1/recognize",
            body=json.dumps({"source_path": "ignored"}),
            headers={
                "Authorization": "Bearer test-token",
                "Content-Type": "application/json",
                "X-DocxTool-Request-Id": "pane-request-123",
            },
        )
        response = connection.getresponse()
        response.read()
        assert response.status == 200
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
    assert observed == [
        ("/v1/recognize", {"source_path": "ignored"}, "pane-request-123")
    ]

@pytest.mark.parametrize(
    ("case", "path", "body", "token", "headers", "expected_status", "expected_code", "expected_event"),
    [
        (
            "unauthorized",
            "/v1/recognize",
            b"{}",
            "wrong-token",
            {},
            401,
            "WPS_CONTROL_UNAUTHORIZED",
            "control.auth.rejected",
        ),
        (
            "invalid-content-length",
            "/v1/recognize",
            b"",
            "test-token",
            {"Content-Length": "invalid"},
            400,
            "WPS_CONTROL_INVALID_CONTENT_LENGTH",
            "control.body.length_invalid",
        ),
        (
            "negative-content-length",
            "/v1/recognize",
            b"",
            "test-token",
            {"Content-Length": "-1"},
            400,
            "WPS_CONTROL_NEGATIVE_CONTENT_LENGTH",
            "control.body.length_negative",
        ),
        (
            "body-too-large",
            "/v1/recognize",
            b"",
            "test-token",
            {"Content-Length": str(server_module.MAX_BODY_BYTES + 1)},
            400,
            "WPS_CONTROL_REQUEST_TOO_LARGE",
            "control.body.too_large",
        ),
        (
            "invalid-json",
            "/v1/recognize",
            b"{",
            "test-token",
            {},
            400,
            "WPS_CONTROL_JSON_INVALID",
            "control.body.json_invalid",
        ),
        (
            "json-object-required",
            "/v1/recognize",
            b"[]",
            "test-token",
            {},
            400,
            "WPS_CONTROL_JSON_OBJECT_REQUIRED",
            "control.body.object_required",
        ),
        (
            "route-not-found",
            "/v1/missing",
            b"{}",
            "test-token",
            {},
            404,
            "WPS_CONTROL_ROUTE_NOT_FOUND",
            "control.route.not_found",
        ),
    ],
)
def test_control_boundaries_have_distinct_events(
    monkeypatch,
    tmp_path,
    case,
    path,
    body,
    token,
    headers,
    expected_status,
    expected_code,
    expected_event,
):
    events = []
    monkeypatch.setattr(
        server_module,
        "log_event",
        lambda _level, _component, event, _message, fields=None: events.append(
            (event, fields or {})
        ),
    )
    server = server_module.create_server(tmp_path / case, "test-token", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, payload = _control_post(
            server, path, body=body, token=token, headers=headers
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    assert status == expected_status
    assert payload == {"ok": False, "error_code": expected_code}
    matching = [fields for event, fields in events if event == expected_event]
    assert len(matching) == 1
    assert matching[0]["error_code"] == expected_code
    assert not any(
        event == "control.request.execution_failed" for event, _fields in events
    )

@pytest.mark.parametrize(
    ("monitor_state", "expected_code", "expected_event"),
    [
        ("busy", "WPS_COMMAND_BUSY", "control.command.busy"),
        ("stopped", "WPS_MONITOR_NOT_RUNNING", "control.monitor.unavailable"),
    ],
)
def test_control_monitor_boundaries_have_distinct_events(
    monkeypatch, tmp_path, monitor_state, expected_code, expected_event
):
    events = []
    monkeypatch.setattr(
        server_module,
        "log_event",
        lambda _level, _component, event, _message, fields=None: events.append(
            (event, fields or {})
        ),
    )
    server = server_module.create_server(tmp_path / monitor_state, "test-token", 0)
    if monitor_state == "busy":
        with server.command_monitor._lock:
            server.command_monitor._occupied = True
    else:
        server.command_monitor.stop()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, payload = _control_post(server, "/v1/recognize")
    finally:
        if monitor_state == "busy":
            with server.command_monitor._lock:
                server.command_monitor._occupied = False
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    assert status == 400
    assert payload == {"ok": False, "error_code": expected_code}
    matching = [fields for event, fields in events if event == expected_event]
    assert len(matching) == 1
    assert matching[0]["error_code"] == expected_code

def test_log_route_emits_only_the_submitted_diagnostic_event(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(
        server_module,
        "log_event",
        lambda _level, component, event, _message, fields=None: events.append(
            (component, event, fields or {})
        ),
    )
    server = server_module.create_server(tmp_path, "test-token", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.server_address[1], timeout=5
    )
    try:
        body = json.dumps(
            {
                "level": "WARNING",
                "component": "taskpane",
                "event": "taskpane.request.blocked",
                "message": "blocked",
                "details": {
                    "request_id": "request-42",
                    "reason": "context_not_ready",
                },
            }
        )
        connection.request(
            "POST",
            "/v1/log",
            body=body,
            headers={
                "Authorization": "Bearer test-token",
                "Content-Type": "application/json",
            },
        )
        response = connection.getresponse()
        response.read()
        assert response.status == 200
        submitted_events = list(events)
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    assert submitted_events == [
        (
            "taskpane",
            "taskpane.request.blocked",
            {"request_id": "request-42", "reason": "context_not_ready"},
        )
    ]

def test_native_log_batches_keep_order_filter_each_entry_and_reject_invalid_envelopes(monkeypatch):
    from apps.wps.control.logging_adapter import NATIVE_LOG_BATCH_LIMIT
    from apps.wps.control.routes.business import dispatch_business

    events = []
    monkeypatch.setattr(server_module, "log_event", lambda *args: events.append(args))
    entries = [
        {"level": "DEBUG", "event": "format.native.checkpoint",
         "details": {"grapheme_index": i, "paragraph_text": "private", "file_path": "private"}}
        for i in range(NATIVE_LOG_BATCH_LIMIT)
    ]
    result = dispatch_business(None, "/v1/log", {"entries": entries}, compat=server_module)
    assert result == {"status": "logged"}
    assert [record[-1] for record in events] == [{"grapheme_index": i} for i in range(len(entries))]
    for invalid in [[], entries + entries[:1], [entries[0], None], {}]:
        with pytest.raises(server_module.DocumentTransactionError, match="WPS_CONTROL_JSON_OBJECT_REQUIRED"):
            dispatch_business(None, "/v1/log", {"entries": invalid}, compat=server_module)
    assert len(events) == NATIVE_LOG_BATCH_LIMIT


def test_log_detail_contract_keeps_diagnostics_and_rejects_sensitive_fields():
    details = server_module._safe_log_details(
        {
            "request_id": "request-42",
            "event_sequence": 9,
            "reason": "context_not_ready",
            "request_status": "BLOCKED",
            "host_ready": True,
            "host_instance_id_short": "host-1234abcd",
            "physical_paragraph_index": 12,
            "physical_occurrence_index": 1,
            "physical_text_length_utf16": 48,
            "segment_index": 0,
            "segment_count": 2,
            "locator_verified": True,
            "locator_status": "confirmed",
            "document_id_short": "doc-1234",
            "operation_id_short": "operation-12",
            "plan_id_short": "plan-1234",
            "characters_count": 85,
            "first_ordinal": 0,
            "end_ordinal": 86,
            "first_boundary_present": True,
            "last_boundary_present": False,
            "set_range_available": True,
            "body": "private body",
            "source_path": "C:/private/document.docx",
            "raw_text": "private body",
            "session_token": "secret",
            "sha256": "f" * 64,
            "traceback": "private traceback",
        }
    )

    assert details == {
        "request_id": "request-42",
        "event_sequence": 9,
        "reason": "context_not_ready",
        "request_status": "BLOCKED",
        "host_ready": True,
        "host_instance_id_short": "host-1234abcd",
        "physical_paragraph_index": 12,
        "physical_occurrence_index": 1,
        "physical_text_length_utf16": 48,
        "segment_index": 0,
        "segment_count": 2,
        "locator_verified": True,
        "locator_status": "confirmed",
        "document_id_short": "doc-1234",
        "operation_id_short": "operation-12",
        "plan_id_short": "plan-1234",
        "characters_count": 85,
        "first_ordinal": 0,
        "end_ordinal": 86,
        "first_boundary_present": True,
        "last_boundary_present": False,
        "set_range_available": True,
    }
    assert server_module._safe_log_details({"path": "/v1/health"}) == {
        "path": "/v1/health"
    }
    assert server_module._safe_log_details(
        {"path": "C:/private/document.docx"}
    ) == {}

def test_python_log_field_contract_rejects_sensitive_values():
    fields = logging_adapter._fields_text(
        {
            "request_id": "request-42",
            "error_code": "WPS_TEST_FAILED",
            "body": "private body",
            "source_path": "C:/private/document.docx",
            "raw_text": "private body",
            "session_token": "secret",
            "sha256": "f" * 64,
            "traceback": "private traceback",
        }
    )

    assert "request_id=request-42" in fields
    assert "error_code=WPS_TEST_FAILED" in fields
    assert "private" not in fields
    assert "secret" not in fields
    assert "traceback" not in fields

def test_quick_style_diagnostics_retain_style_metadata_without_leaking_document_content():
    fields = sanitize_wps_log_fields(
        {
            "source": "startup",
            "style_key": "body",
            "lookup_mode": "builtin_id",
            "builtin_id": -1,
            "lookup_success": True,
            "expected_font": "仿宋_GB2312",
            "observed_font": "中文正文",
            "expected_size_pt": 16,
            "observed_size_pt": 16,
            "readback_ok": False,
            "failure_reason": "readback_mismatch",
            "field_name": "NameFarEast",
            "rollback_count": 2,
            "reference_matches": False,
            "target_identity_readable": True,
            "active_identity_readable": True,
            "document_matches_expected": True,
            "matched_style_count": 3,
            "hidden_style_count": 2,
            "failed_style_count": 1,
            "expected_value": False,
            "observed_value": True,
            "target_identity": "C:/private/secret.docx",
            "active_identity": "C:/private/secret.docx",
            "document_name": "secret.docx",
            "source_path": "C:/private/secret.docx",
            "paragraph_text": "保密正文",
        }
    )
    assert fields["style_key"] == "body"
    assert fields["observed_font"] == "中文正文"
    assert fields["failure_reason"] == "readback_mismatch"
    assert fields["rollback_count"] == 2
    assert fields["reference_matches"] is False
    assert fields["target_identity_readable"] is True
    assert fields["active_identity_readable"] is True
    assert fields["document_matches_expected"] is True
    assert fields["matched_style_count"] == 3
    assert fields["hidden_style_count"] == 2
    assert fields["failed_style_count"] == 1
    assert fields["expected_value"] is False
    assert fields["observed_value"] is True
    assert "target_identity" not in fields
    assert "active_identity" not in fields
    assert "document_name" not in fields
    assert "source_path" not in fields
    assert "paragraph_text" not in fields


def test_python_log_field_contract_keeps_safe_sdk_validation_details():
    fields = sanitize_wps_log_fields(
        {
            "sdk_error_code": "INVALID_RECOGNITION_PLAN",
            "sdk_error_path": "$.blocks[1].block_id",
            "sdk_error_reason": "duplicate_id",
            "raw_text": "private body",
        }
    )

    assert fields == {
        "sdk_error_code": "INVALID_RECOGNITION_PLAN",
        "sdk_error_path": "$.blocks[1].block_id",
        "sdk_error_reason": "duplicate_id",
    }
    assert "C:/private" not in logging_adapter._fields_text(
        {"path": "C:/private/document.docx"}
    )
    assert "path=/v1/health" in logging_adapter._fields_text({"path": "/v1/health"})


def test_native_style_identity_evidence_survives_both_js_and_python_log_filters():
    diagnostic_path = Path(__file__).resolve().parents[2] / "src/apps/wps/host_runtime/diagnostics.js"
    safe = {
        "source": "panel_ready",
        "stage": "item_read",
        "field_name": "Item",
        "style_index": 26,
        "style_count": 125,
        "duration_ms": 37,
        "reference_matches": False,
        "target_identity_readable": True,
        "active_identity_readable": True,
        "document_matches_expected": True,
        "matched_style_count": 3,
        "hidden_style_count": 2,
        "failed_style_count": 1,
        "expected_value": False,
        "observed_value": True,
        "readback_ok": False,
        "expected_color_index": 1,
        "unit": "characters",
        "observed_indent_pt": 31.600000381469727,
        "observed_color_index": 2,
        "scanned_paragraph_count": 20,
        "matched_paragraph_count": 5,
        "migrated_paragraph_count": 5,
    }
    private = {
        "target_identity": "C:/private/secret.docx",
        "active_identity": "C:/private/secret.docx",
        "document_name": "secret.docx",
        "paragraph_text": "保密正文",
    }
    result = subprocess.run(
        [
            "node", "-e",
            "const fs=require('node:fs'),vm=require('node:vm');"
            "const context={};context.window=context;"
            "vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),context);"
            "process.stdout.write(JSON.stringify(context.DocxToolHostDiagnostics.safeDetails(JSON.parse(process.argv[2]))));",
            str(diagnostic_path), json.dumps({**safe, **private}),
        ],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    js_fields = json.loads(result.stdout)
    assert js_fields == safe
    assert sanitize_wps_log_fields(js_fields) == safe

def test_grapheme_animation_diagnostics_survive_js_and_python_log_filters():
    safe = {
        "previous_request_id": "ribbon-old",
        "font_range_count": 3, "font_property_op_count": 12, "font_write_count": 6, "paragraph_batch_count": 2,
        "write_mode": "unicode_grapheme", "batch_kind": "grapheme", "grapheme_index": 12,
        "animation_unit": 24, "grapheme_count": 11, "grapheme_range_start": 24, "grapheme_range_end": 27,
        "grapheme_start_utf16": 24, "grapheme_end_utf16": 27, "grapheme_utf16_length": 3,
        "grapheme_source_run_count": 2, "grapheme_range_count": 11,
        "planned_grapheme_range_count": 11, "grapheme_property_op_count": 52,
        "grapheme_batch_count": 11, "changed_grapheme_batch_count": 9,
        "unchanged_grapheme_batch_count": 2, "grapheme_refresh_count": 9,
        "property_op_count": 4, "refresh_count": 9, "refresh_attempt_count": 9,
        "refresh_trace_count": 9, "setup_batch_count": 1, "write_duration_ms": 4,
        "refresh_duration_ms": 3, "yield_mode": "event_loop", "event_loop_yield_ms": 0, "snapshot_before_ms": 1,
        "snapshot_after_ms": 2, "snapshot_duration_ms": 3, "safety_check_ms": 5,
        "snapshot_read_count": 2, "snapshot_mode": "events", "readback_duration_ms": 15,
        "host_check_performed": True, "host_check_count": 1, "host_check_ms": 1500,
        "host_check_interval": 0, "host_check_policy": "every_yield",
        "grapheme_write_count": 21, "changed_grapheme_count": 7, "paragraph_duration_ms": 1550,
        "yield_method": "scheduler", "last_refresh_state": "api_returned",
        "total_yield_ms": 38, "property_range_start": 24, "property_range_end": 27,
        "paragraph_count": 1, "block_count": 11,
        "observed_delay_ms": 38, "host_paragraph_index": 3, "change_count": 1,
        "stage": "grapheme_refresh_trace", "state": "api_returned",
    }
    _check_batch_log_filters(safe)


def test_document_batch_diagnostics_survive_js_and_python_log_filters():
    _check_batch_log_filters({
        "checkpoint": "direct_format_cleanup", "block_count": 42, "eligible_count": 5,
        "unchanged_count": 2, "protected_count": 1, "unavailable_count": 1,
        "applied_count": 3, "skipped_count": 39, "unresolved_count": 0, "duration_ms": 12,
    })
    _check_batch_log_filters({
        "write_mode": "document_batch", "merged_write_count": 3, "merged_target_count": 21,
        "native_batch_proven_property_count": 8, "native_batch_range_count": 2,
        "native_batch_getter_count": 2, "native_readback_property_count": 17,
    })


def _check_batch_log_filters(safe):
    diagnostic_path = Path(__file__).resolve().parents[2] / "src/apps/wps/host_runtime/diagnostics.js"
    private = {"paragraph_text": "private text", "document_xml": "private XML", "file_path": "C:/private/document.docx",
               "timer_wait_ms": 150}
    result = subprocess.run(
        [
            "node", "-e",
            "const fs=require('node:fs'),vm=require('node:vm');"
            "const context={};context.window=context;"
            "vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),context);"
            "process.stdout.write(JSON.stringify(context.DocxToolHostDiagnostics.safeDetails(JSON.parse(process.argv[2]))));",
            str(diagnostic_path), json.dumps({**safe, **private}),
        ],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    js_fields = json.loads(result.stdout)
    assert js_fields == safe
    assert sanitize_wps_log_fields(js_fields) == safe


def test_paper_toc_diagnostics_survive_javascript_and_python_log_filters():
    diagnostic_path = Path(__file__).resolve().parents[2] / "src/apps/wps/host_runtime/diagnostics.js"
    safe = {
        "toc_title_count": 1,
        "toc1_count": 3,
        "toc2_count": 2,
        "toc3_count": 1,
        "toc_page_number_count": 3,
        "format_failed_count": 0,
        "collection_read_failure_count": 2,
        "range_read_failure_count": 1,
        "toc_present": True,
        "contract_available": True,
        "toc_result_located": True,
        "formatted_entry_count": 4,
        "unrecognized_entry_count": 0,
        "complete": False,
    }
    result = subprocess.run(
        [
            "node", "-e",
            "const fs=require('node:fs'),vm=require('node:vm');"
            "const context={};context.window=context;"
            "vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),context);"
            "process.stdout.write(JSON.stringify(context.DocxToolHostDiagnostics.safeDetails(JSON.parse(process.argv[2]))));",
            str(diagnostic_path), json.dumps(safe),
        ],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    js_fields = json.loads(result.stdout)
    assert js_fields == safe
    assert sanitize_wps_log_fields(js_fields) == safe


@pytest.mark.parametrize("has_profile", (False, True))
def test_control_recognize_and_bind_logs_keep_request_id(monkeypatch, tmp_path, has_profile):
    application = object.__new__(server_module.WpsControlApplication)
    application.machine_runtime = object() if has_profile else None
    config = {"page": {"margin_left_cm": 3.5}} if has_profile else None
    application.format_profiles_active = lambda: {"active_profile": {"format_config": config}}
    application.log_dir = tmp_path
    application._remember_plan = lambda _plan: None
    application._get_plan = lambda _plan_id: object()
    events = []
    monkeypatch.setattr(
        server_module,
        "log_event",
        lambda _level, _component, event, _message, fields=None: events.append((event, fields)),
    )
    def recognize(*_args, **options):
        assert options["format_config"] == config
        return SimpleNamespace(plan=object(), public_result={"block_count": 3})

    monkeypatch.setattr(server_module, "recognize_document", recognize)
    monkeypatch.setattr(
        server_module,
        "bind_preview",
        lambda _plan, _snapshot, request_id="": {
            "confirmed_count": 2,
            "unresolved_count": 1,
        },
    )

    application.dispatch("/v1/recognize", {}, request_id="request-42")
    application.dispatch(
        "/v1/recognize/bind",
        {"plan_id": "plan", "host_snapshot": {}},
        request_id="request-42",
    )

    assert [event for event, _fields in events] == [
        "recognize.request.start",
        "recognize.request.completed",
        "bind.request.start",
        "bind.request.completed",
    ]
    assert all(fields["request_id"] == "request-42" for _event, fields in events)

def test_wps_request_context_and_preview_safety_contracts_are_present():
    root = (Path(__file__).resolve().parents[2] / "src" / "apps" / "wps")
    host = (root / "host-runtime.js").read_text(encoding="utf-8")
    taskpane = (root / "taskpane.js").read_text(encoding="utf-8")

    assert "currentRequestId" not in host
    for token in (
        'schema_version !== "wps-command-v2"',
        "/v1/bridge/host/register",
        "/v1/bridge/host/wait",
        "/v1/bridge/state",
        "hostContextId",
    ):
        assert token in host
    for token in (
        "/v1/bridge/command",
        "/v1/bridge/state/wait",
        "hostGeneration",
        "stateRevision",
        "pendingRequestId",
        "REQUEST_ACK_TIMEOUT",
    ):
        assert token in taskpane
    for token in (
        "host.bridge.command.schema_invalid",
        "host.bridge.command.request_id_missing",
        "host.bridge.command.command_missing",
        "host.bridge.request.completed",
        "ribbon.command.submit.completed",
        "host.start.rollback",
        "PREVIEW_DOCUMENT_CHANGED",
        "preview.range.revalidate.failed",
        "document.context.changed",
        "taskpane.rebuild.failed",
    ):
        assert token in host
    assert "config.sessionId" not in host
    assert "config.sessionId" not in taskpane
    for obsolete in (
        "wps-request-v2",
        "docxtool_wps_state_v1",
        "docxtool_wps_request_v1",
        "setInterval(",
    ):
        assert obsolete not in host
        assert obsolete not in taskpane
    assert host.index("range = await previewRange(document, item)") < host.index("comment = comments.Add(")

def test_wps_entry_registers_ribbon_bridges_before_loading_children():
    root = (Path(__file__).resolve().parents[2] / "src" / "apps" / "wps")
    main_source = (root / "main.js").read_text(encoding="utf-8")
    ribbon_source = (root / "js" / "ribbon.js").read_text(encoding="utf-8")

    first_child_load = main_source.index('loadScript("js/bootstrap-log.js"')
    for callback in ("OnAddinLoad", "OnAction", "GetActionEnabled", "GetImage", "GetApplyLabel", "GetCancelVisible", "GetOptionalToolsVisible", "GetOptionalToolsLabel"):
        declaration = main_source.index(f"function {callback}(")
        assert declaration < first_child_load
    assert "DocxToolRibbonCallbacks" in main_source
    assert "window.DocxToolRibbonCallbacks" in ribbon_source

def test_wps_diagnostic_event_contract_is_present():
    root = (Path(__file__).resolve().parents[2] / "src" / "apps" / "wps")
    sources = {
        "main": (root / "main.js").read_text(encoding="utf-8"),
        "ribbon": (root / "js" / "ribbon.js").read_text(encoding="utf-8"),
        "host": (root / "host-runtime.js").read_text(encoding="utf-8"),
        "taskpane": (root / "taskpane.js").read_text(encoding="utf-8"),
    }
    expected = {
        "main": (
            "bootstrap.main.loaded",
            '"bootstrap." + label + ".load.start"',
            '"bootstrap." + label + ".loaded"',
            '"bootstrap." + label + ".failed"',
            '"bootstrap_log"',
                "bootstrap.runtime_config.load.start",
                "bootstrap.runtime_config.loaded",
            '"ribbon"',
            '"host_runtime"',
        ),
        "ribbon": (
            "ribbon.addin.load.enter",
            "ribbon.addin.host_start.call",
            "ribbon.addin.host_start.returned",
            "ribbon.addin.load.completed",
            "ribbon.addin.load.failed",
        ),
        "host": (
            "host.start.enter",
            "host.start.lazy.enter",
            "host.start.lazy.scheduled",
            "host.start.lazy.failed",
            "host.start.failed",
            "host.bridge.register.start",
            "host.bridge.register.completed",
            "host.bridge.wait.started",
            "host.bridge.wait.failed",
            "host.bridge.reconnect.scheduled",
            "host_recovery_notice",
            "host.bridge.command.received",
            "host.bridge.state.published",
            "host.bridge.state.publish_failed",
            "host.bridge.state.flush_failed",
            "taskpane.storage_id.read_failed",
            "taskpane.storage_id.write_failed",
            "taskpane.create_call.failed",
            "taskpane.show.failed",
            "taskpane.width.failed",
            "document.format.detected",
            "document.upgrade.start",
            "document.upgrade.save_as.failed",
            "document.upgrade.verify.failed",
            "document.upgrade.publish.start",
            "document.upgrade.reopen.failed",
            "document.upgrade.completed",
            "document.upgrade.rollback.failed",
            "document.upgrade.rollback.completed",
            "preview.start",
            "preview.document_path.wait.start",
            "preview.document_path.wait.completed",
            "preview.document_path.wait.failed",
            "preview.range_selection.start",
            "preview.range_selection.completed",
            "preview.range.binding_unconfirmed",
            "preview.range.paragraph_unresolved",
            "preview.range.offset_invalid",
            "preview.range.paragraph_lookup_failed",
            "preview.range.paragraph_missing",
            "preview.range.paragraph_text_failed",
            "preview.range.paragraph_changed",
            "preview.range.fragment_mismatch",
            "preview.range.characters_unsupported",
            "preview.range.utf16_boundary_invalid",
            "preview.range.character_lookup_failed",
            "preview.range.boundary_invalid",
            "preview.range.set_failed",
            "preview.range.readback_failed",
            "preview.range.readback_mismatch",
            "preview.comment.create_call.failed",
            "preview.comment.create_result.empty",
            "preview.comment.metadata.failed",
            "preview.session.write_failed",
            "preview.comment_cleanup.item.failed",
            "preview.comments.rollback.completed",
            "preview.comments.rollback.failed",
            "preview.completed",
            "preview.failed",
            "format.native.apply.start",
            "format.native.completed",
            "format.native.failed",
            "rollback_started",
            "rollback_passed",
            "rollback_unconfirmed",
            "host.command.failure_state.failed",
            "host.command.failure_panel_open.failed",
            "ribbon.invalidate.failed",
            "log.transport.unavailable",
        ),
        "taskpane": (
            "taskpane.request.prepare",
            "taskpane.request.blocked.busy",
            "taskpane.request.blocked.host_not_ready",
            "taskpane.request.claimed",
            "taskpane.request.completed",
            "taskpane.request.outcome_unknown",
            "WPS_HOST_OUTCOME_UNKNOWN",
            "taskpane.bridge.command.submit.start",
            "taskpane.bridge.command.submit.completed",
            "taskpane.bridge.command.submit.failed",
            "taskpane.bridge.state.wait.started",
            "taskpane.bridge.state.received",
            "taskpane.bridge.state.wait.failed",
            "taskpane.bridge.state.wait.stopped",
            "taskpane.bridge.host_generation.changed",
            "taskpane.load.failed",
            "log.transport.unavailable",
        ),
    }
    for source_name, events in expected.items():
        for event in events:
            assert event in sources[source_name], f"missing {event} in {source_name}"
def test_wps_python_diagnostic_event_contract_is_present():
    root = (Path(__file__).resolve().parents[2] / "src" / "apps" / "wps")
    sources = {
        "monitor": (root / "control" / "monitor.py").read_text(encoding="utf-8"),
        "server": (
            (root / "control" / "server.py").read_text(encoding="utf-8")
            + (root / "control" / "transport" / "protocol.py").read_text(
                encoding="utf-8"
            )
            + (root / "control" / "routes" / "dispatch.py").read_text(
                encoding="utf-8"
            )
            + (root / "control" / "routes" / "bridge.py").read_text(
                encoding="utf-8"
            )
            + (root / "control" / "routes" / "business.py").read_text(
                encoding="utf-8"
            )
        ),
        "recognition": (root / "control" / "recognize_document.py").read_text(
            encoding="utf-8"
        ),
        "format": (root / "control" / "format_current_document.py").read_text(
            encoding="utf-8"
        ),
        "transaction": (
            (root / "control" / "document_transaction.py").read_text(encoding="utf-8")
            + (root / "control" / "transactions" / "recovery.py").read_text(
                encoding="utf-8"
            )
        ),
        "launcher": (root / "main.py").read_text(encoding="utf-8"),
    }
    expected = {
        "monitor": (
            "monitor.thread.started",
            "monitor.thread.crashed",
            "monitor.command.received",
            "monitor.command.queued",
            "monitor.command.started",
            "monitor.command.completed",
            "monitor.command.failed",
            "monitor.command.busy",
            "monitor.command.unavailable",
        ),
        "server": (
            "bridge.host.registered",
            "bridge.host.replaced",
            "bridge.command.enqueued",
            "bridge.command.delivered",
            "bridge.state.published",
            "bridge.waiters.closed",
            "control.auth.rejected",
            "control.body.length_invalid",
            "control.body.length_negative",
            "control.body.too_large",
            "control.body.truncated",
            "control.body.json_invalid",
            "control.body.object_required",
            "control.route.not_found",
            "control.response.write_failed",
            "format.upgrade.prepare_converted.request.start",
            "format.upgrade.prepare_converted.request.failed",
            "format.upgrade.prepare_converted.request.completed",
        ),
        "recognition": (
            "recognition.input.invalid",
            "recognition.start",
            "recognition.pipeline.failed",
            "recognition.completed",
            "binding.start",
            "binding.sdk.failed",
            "binding.block_missing",
            "binding.item",
            "binding.item.warning",
            "binding.completed",
        ),
        "format": (
            "input.source.invalid",
            "input.output.invalid",
            "input.path_collision",
            "config.load.failed",
            "import.failed",
            "engine.export.failed",
            "integrity.validate.failed",
            "pipeline.completed",
        ),
        "transaction": (
            "prepare.rejected.busy",
            "prepare.source_hash.failed",
            "prepare.output_hash.failed",
            "prepare.source_changed",
            "upgrade.prepare_converted.start",
            "upgrade.prepare_converted.copy.failed",
            "upgrade.prepare_converted.completed",
            "commit.source.missing",
            "commit.source.changed",
            "commit.output.missing",
            "backup.copy.failed",
            "backup.verify.failed",
            "source.replace.failed",
            "source.replace.verify_failed",
            "finalize.cleanup.failed",
            "rollback.backup.missing",
            "rollback.backup.mismatch",
            "rollback.source.ambiguous",
            "rollback.temporary_cleanup.failed",
            "rollback.source_replace.failed",
            "rollback.backup_cleanup.failed",
            "rollback.journal_clear.failed",
            "transaction.journal.read.failed",
            "transaction.journal.parse.failed",
            "transaction.journal.schema.invalid",
            "transaction.journal.paths.invalid",
            "transaction.journal.hashes.invalid",
            "transaction.recovery.source_state.failed",
            "transaction.recovery.temporary_state.failed",
            "transaction.recovery.backup_state.failed",
            "transaction.recovery.prepared_state.invalid",
            "transaction.recovery.committed_state.invalid",
            "transaction.recovery.state.invalid",
            "transaction.recovery.temporary_cleanup.failed",
            "transaction.recovery.source_restore.failed",
            "transaction.recovery.backup_cleanup.failed",
            "transaction.recovery.journal_clear.failed",
            "transaction.recovery.failed",
        ),
        "launcher": (
            "launcher.control.create.failed",
            "launcher.runtime_config.publish.start",
            "launcher.runtime_config.publish.completed",
            "launcher.publish.parse.failed",
            "launcher.publish.schema.failed",
            "launcher.publish.write.failed",
            "launcher.web.create.failed",
            "launcher.web.previous_service.detected",
            "launcher.web.previous_service.stop.failed",
            "launcher.web.previous_service.stop.completed",
            "launcher.web.serve.failed",
            "launcher.control.thread.failed",
            "launcher.machine_runtime.stop.failed",
            "launcher.web.close.failed",
            "launcher.control.shutdown.failed",
            "launcher.control.close.failed",
            "launcher.control.thread.join.failed",
            "launcher.control.thread.state_check.failed",
            "launcher.control.thread.stop_timeout",
            "launcher.runtime_config.cleanup.failed",
        ),
    }
    for source_name, events in expected.items():
        for event in events:
            assert event in sources[source_name], f"missing {event} in {source_name}"


def test_wps_control_server_error_boundary_logs_redacted_diagnostics_without_traceback(caplog, capsys):
    error = RuntimeError("private request body and local path")

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        try:
            raise error
        except RuntimeError:
            WpsControlHttpServer.handle_error(None, None, None)

    diagnostic = next(
        record for record in caplog.records
        if getattr(record, "wps_event", "") == "control.request.thread.failed.diagnostic"
    )
    assert diagnostic.wps_fields["stage"] == "request_thread"
    assert diagnostic.wps_fields["exception_chain"] == "RuntimeError"
    assert any(
        getattr(record, "wps_event", "") == "control.request.thread.failed"
        for record in caplog.records
    )
    assert "private request body and local path" not in caplog.text
    assert capsys.readouterr().err == ""


def test_wps_control_server_error_boundary_deduplicates_owner_diagnostics(caplog):
    error = RuntimeError("private lower-level detail")

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        log_failure_diagnostics(
            "transaction",
            "transaction.owner.failed.diagnostic",
            error,
            {"stage": "commit"},
        )
        try:
            raise error
        except RuntimeError:
            WpsControlHttpServer.handle_error(None, None, None)

    events = [getattr(record, "wps_event", "") for record in caplog.records]
    assert "transaction.owner.failed.diagnostic" in events
    assert "control.request.thread.failed.diagnostic" not in events
    assert "control.request.thread.failed" not in events
    assert "private lower-level detail" not in caplog.text


def test_wps_control_server_error_boundary_ignores_client_disconnect(caplog, capsys):
    error = BrokenPipeError("private client detail")

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        try:
            raise error
        except BrokenPipeError:
            WpsControlHttpServer.handle_error(None, None, None)

    assert not any(
        getattr(record, "wps_event", "") == "control.request.thread.failed"
        for record in caplog.records
    )
    assert capsys.readouterr().err == ""


def test_unbound_transaction_cleanup_failure_records_cause_chain(caplog):
    from types import SimpleNamespace

    app = object.__new__(WpsControlApplication)

    def fail_rollback(*_args, **_kwargs):
        raise PermissionError("private transaction directory")

    app.transactions = SimpleNamespace(rollback=fail_rollback)
    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        app._discard_unbound_operation("operation-123456789", "request-1")

    diagnostic = next(
        record for record in caplog.records
        if getattr(record, "wps_event", "") == "transaction.unbound.cleanup.failed.diagnostic"
    )
    assert diagnostic.wps_fields["stage"] == "unbound_transaction_cleanup"
    assert diagnostic.wps_fields["exception_chain"] == "PermissionError"
    assert "private transaction directory" not in caplog.text


def test_unclaimed_ribbon_failure_does_not_reprocess_previous_terminal_receipt():
    from types import SimpleNamespace

    app = object.__new__(WpsControlApplication)
    calls = []
    app.transactions = SimpleNamespace(rollback_request=lambda request: calls.append(request))
    app._authorized_requests = {"old-request": {"command": "apply"}}
    app._native_snapshots = {}
    app._complete_local_request({
        "stage": "ribbon_action_failed",
        "active_request": None,
        "last_request": {"request_id": "old-request", "command": "apply", "request_status": "FAIL"},
    })
    assert calls == []
    assert "old-request" in app._authorized_requests


def test_format_result_queue_failure_records_cause_chain(caplog):
    from types import SimpleNamespace

    app = object.__new__(WpsControlApplication)
    app.transactions = SimpleNamespace(rollback_request=lambda _request_id: None)
    app._authorized_requests = {"request-2": {"command": "apply"}}
    app._native_snapshots = {}

    def fail_report(_result):
        raise OSError("private outbox database")

    app.machine_runtime = SimpleNamespace(report_format_result=fail_report)
    state = {
        "active_request": {
            "request_id": "request-2",
            "command": "apply",
            "request_status": "PASS",
        }
    }

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        app._complete_local_request(state)

    diagnostic = next(
        record for record in caplog.records
        if getattr(record, "wps_event", "") == "format.result.queue.failed.diagnostic"
    )
    assert diagnostic.wps_fields["stage"] == "result_outbox_enqueue"
    assert diagnostic.wps_fields["exception_chain"] == "OSError"
    assert "private outbox database" not in caplog.text


def test_unexpected_wps_request_failure_records_safe_cause_chain(caplog):
    error = RuntimeError("private request body")

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        _log_unexpected_request_failure(
            error,
            method="POST",
            request_id="request-3",
        )

    diagnostic = next(
        record for record in caplog.records
        if getattr(record, "wps_event", "") == "control.request.execution_failed.diagnostic"
    )
    assert diagnostic.wps_fields["method"] == "POST"
    assert diagnostic.wps_fields["request_id"] == "request-3"
    assert diagnostic.wps_fields["stage"] == "http_request"
    assert diagnostic.wps_fields["exception_chain"] == "RuntimeError"
    assert "private request body" not in caplog.text


def test_unexpected_wps_request_failure_skips_already_diagnosed_exception(caplog):
    error = RuntimeError("private nested error")

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        log_failure_diagnostics(
            "transaction",
            "transaction.owner.failed.diagnostic",
            error,
            {"stage": "format_commit"},
        )
        _log_unexpected_request_failure(
            error,
            method="POST",
            request_id="request-4",
        )

    events = [getattr(record, "wps_event", "") for record in caplog.records]
    assert "transaction.owner.failed.diagnostic" in events
    assert "control.request.execution_failed.diagnostic" not in events
    assert "private nested error" not in caplog.text
