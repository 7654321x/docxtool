import http.client
import json
from pathlib import Path
import threading
import time
from typing import Tuple

import pytest
from docx import Document

from apps.wps.control.host_bridge import HostBridge, HostBridgeError
from apps.wps.control import document_transaction as transaction_module
from apps.wps.control import server as server_module
from apps.wps.control.format_current_document import FormatResult
from apps.wps.public_api import PublicApiError
from tests.wps.support import historical_replacement


def test_reader_service_lazy_initialization_is_singleton_across_threads(tmp_path, monkeypatch):
    import apps.reader as reader_module

    created = []
    results = []
    release = threading.Event()
    start = threading.Barrier(9)

    class FakeReaderService:
        def __init__(self):
            created.append(self)
            release.wait(timeout=2)

    monkeypatch.setattr(reader_module, "ReaderService", FakeReaderService)
    application = server_module.WpsControlApplication(
        tmp_path, "test-token", format_profile_store=object(), paper_profile_store=object()
    )

    def get_service():
        start.wait()
        results.append(application._get_reader_service())

    threads = [threading.Thread(target=get_service) for _ in range(8)]
    for thread in threads:
        thread.start()
    start.wait()
    deadline = time.monotonic() + 0.2
    while time.monotonic() < deadline and len(created) < len(threads):
        time.sleep(0.005)
    release.set()
    for thread in threads:
        thread.join(timeout=2)

    assert all(not thread.is_alive() for thread in threads)
    assert len(created) == 1
    assert len(results) == len(threads)
    assert all(result is created[0] for result in results)


def _ready_bridge() -> Tuple[HostBridge, int]:
    bridge = HostBridge()
    registration = bridge.register_host("host-context-a")
    generation = registration["host_generation"]
    bridge.publish_state(
        "host-context-a",
        generation,
        {"host_ready": True, "status": "READY", "active_request": None},
    )
    return bridge, generation


def test_command_wait_blocks_until_taskpane_submits_command():
    bridge, generation = _ready_bridge()
    entered = threading.Event()
    completed = threading.Event()
    result = {}

    def wait_for_command() -> None:
        entered.set()
        result.update(
            bridge.wait_command("host-context-a", generation, timeout_seconds=2)
        )
        completed.set()

    thread = threading.Thread(target=wait_for_command)
    thread.start()
    assert entered.wait(timeout=1)
    assert not completed.wait(timeout=0.05)

    queued = bridge.enqueue_command(
        request_id="request-1",
        command="health",
        pane_instance_id="pane-1",
        host_generation=generation,
    )

    assert completed.wait(timeout=1)
    thread.join(timeout=1)
    assert queued == {
        "request_id": "request-1",
        "command_sequence": 1,
        "state_revision": 4,
    }
    assert result == {
        "timed_out": False,
        "command": {
            "schema_version": "wps-command-v2",
            "request_id": "request-1",
            "command": "health",
                "source": "taskpane",
            "pane_instance_id": "pane-1",
            "command_sequence": 1,
            "host_generation": generation,
        },
    }


def test_quick_styles_command_is_allowed_only_with_format_configuration():
    bridge, generation = _ready_bridge()
    with pytest.raises(HostBridgeError, match="WPS_QUICK_STYLES_CONFIG_INVALID"):
        bridge.enqueue_command("missing-config", "sync_quick_styles", "pane-1", generation)
    config = {"styles": [{"name": "正文", "font": "仿宋_GB2312"}], "page": {"line_spacing_pt": 28}}
    bridge.enqueue_command(
        "quick-styles", "sync_quick_styles", "pane-1", generation,
        format_config=config,
    )
    command = bridge.wait_command("host-context-a", generation, timeout_seconds=0)["command"]
    assert command["command"] == "sync_quick_styles"
    assert command["format_config"] == config


def test_panel_ready_is_allowed_and_unknown_commands_remain_rejected():
    bridge, generation = _ready_bridge()

    queued = bridge.enqueue_command(
        "request-panel-ready", "panel_ready", "pane-1", generation
    )

    assert queued["request_id"] == "request-panel-ready"
    command = bridge.wait_command(
        "host-context-a", generation, timeout_seconds=0
    )["command"]
    assert command["command"] == "panel_ready"

    with pytest.raises(HostBridgeError, match="WPS_REQUEST_COMMAND_INVALID"):
        bridge.enqueue_command(
            "request-invalid", "unknown", "pane-1", generation
        )


def test_ribbon_command_accepts_an_empty_pane_and_preserves_document_identity():
    bridge, generation = _ready_bridge()
    queued = bridge.enqueue_command(
        "ribbon-preview",
        "preview",
        "",
        generation,
        source="ribbon",
        document_path_hash="a" * 64,
    )
    assert queued["request_id"] == "ribbon-preview"
    command = bridge.wait_command("host-context-a", generation, timeout_seconds=0)["command"]
    assert command["source"] == "ribbon"
    assert command["pane_instance_id"] == ""
    assert command["document_path_hash"] == "a" * 64


def test_ribbon_source_and_document_hash_are_validated_before_enqueue():
    bridge, generation = _ready_bridge()
    with pytest.raises(HostBridgeError, match="WPS_REQUEST_SOURCE_INVALID"):
        bridge.enqueue_command(
            "ribbon-invalid-source", "preview", "", generation, source="sidebar"
        )
    with pytest.raises(HostBridgeError, match="WPS_DOCUMENT_PATH_HASH_INVALID"):
        bridge.enqueue_command(
            "ribbon-invalid-hash", "preview", "", generation,
            source="ribbon", document_path_hash="not-a-sha256",
        )


def test_add_letterhead_command_carries_only_the_validated_form():
    bridge, generation = _ready_bridge()
    form = {
        "mark_text": "测试机关文件",
        "document_number": "测发〔2026〕1号",
        "signer": "张三",
        "separator_style": "star",
        "replace_existing": True,
    }
    bridge.enqueue_command(
        "request-letterhead",
        "add_letterhead",
        "pane-1",
        generation,
        letterhead=form,
    )
    delivered = bridge.wait_command(
        "host-context-a", generation, timeout_seconds=0
    )["command"]
    assert delivered["letterhead"] == form

    bridge.publish_state(
        "host-context-a",
        generation,
        {
            "host_ready": True,
            "status": "PASS",
            "active_request": {
                "request_id": "request-letterhead",
                "request_status": "PASS",
            },
        },
    )
    with pytest.raises(HostBridgeError, match="WPS_LETTERHEAD_FORM_INVALID"):
        bridge.enqueue_command(
            "request-invalid-letterhead",
            "add_letterhead",
            "pane-1",
            generation,
            letterhead={**form, "unexpected": "value"},
        )


def test_command_submission_wakes_only_one_host_waiter():
    bridge, generation = _ready_bridge()
    results = []
    results_lock = threading.Lock()

    def wait_for_command() -> None:
        result = bridge.wait_command(
            "host-context-a", generation, timeout_seconds=0.2
        )
        with results_lock:
            results.append(result)

    threads = [threading.Thread(target=wait_for_command) for _ in range(2)]
    for thread in threads:
        thread.start()
    time.sleep(0.05)

    bridge.enqueue_command("request-1", "health", "pane-1", generation)

    for thread in threads:
        thread.join(timeout=1)
        assert not thread.is_alive()
    delivered = [result for result in results if result["timed_out"] is False]
    timed_out = [result for result in results if result["timed_out"] is True]
    assert len(delivered) == 1
    assert delivered[0]["command"]["request_id"] == "request-1"
    assert timed_out == [{"timed_out": True, "command": None}]


def test_ribbon_apply_command_has_no_per_character_cadence_setting():
    bridge, generation = _ready_bridge()
    auth = {"request_id": "format", "config_version": "p1"}
    bridge.enqueue_command("format", "apply", "", generation, auth, source="ribbon")
    claimed = bridge.wait_command("host-context-a", generation, timeout_seconds=0)["command"]
    assert claimed["source"] == "ribbon"
    assert "animation_interval_ms" not in claimed
    bridge.publish_state("host-context-a", generation, {"host_ready": True, "status": "READY",
                         "active_request": {"request_id": "format", "command": "apply", "source": "ribbon",
                                            "request_status": "CANCELLED"}})
    assert bridge.enqueue_command("next", "health", "pane", generation)["request_id"] == "next"


def test_cancelled_ribbon_control_cleans_request_without_failure_or_success_reporting(tmp_path):
    machine = _MachineRuntime()
    machine.report_format_result = lambda *_: pytest.fail("cancel is not a successful or failed format")
    machine.report_failure_diagnostic = lambda *_: pytest.fail("verified cancel is not a fault")
    app = server_module.WpsControlApplication(tmp_path, "test-token", machine)
    profile = app.default_format_config()["format_config"]
    ctx = {"host_context_id": "animation-host"}
    ctx["host_generation"] = app.dispatch_bridge("/v1/bridge/host/register", ctx)["host_generation"]
    app.dispatch_bridge("/v1/bridge/state", {**ctx, "state": {"host_ready": True, "status": "READY"}})
    app.dispatch_bridge("/v1/bridge/command", {**ctx, "request_id": "ribbon-stop", "command": "apply",
                        "source": "ribbon", "format_config": profile})
    cmd = app.host_bridge.wait_command(ctx["host_context_id"], ctx["host_generation"], 0)["command"]
    assert "animation_interval_ms" not in cmd
    assert "ribbon-stop" in app._authorized_requests
    app.dispatch_bridge("/v1/bridge/state", {**ctx, "state": {"host_ready": True, "status": "READY",
                        "active_request": {"command": "apply", "request_id": "ribbon-stop", "source": "ribbon",
                                           "request_status": "CANCELLED", "error_code": "WPS_NATIVE_FORMAT_CANCELLED"}}})
    assert "ribbon-stop" not in app._authorized_requests
    app.dispatch_bridge("/v1/bridge/command", {**ctx, "request_id": "new-command", "command": "health",
                        "source": "ribbon"})


def test_single_command_slot_remains_busy_until_terminal_state():
    bridge, generation = _ready_bridge()
    bridge.enqueue_command("request-1", "preview", "pane-1", generation)
    bridge.wait_command("host-context-a", generation, timeout_seconds=0)

    with pytest.raises(HostBridgeError, match="WPS_COMMAND_BUSY"):
        bridge.enqueue_command("request-2", "health", "pane-1", generation)

    bridge.publish_state(
        "host-context-a",
        generation,
        {
            "host_ready": True,
            "status": "PASS",
            "active_request": {
                "request_id": "request-1",
                "request_status": "PASS",
            },
        },
    )

    queued = bridge.enqueue_command("request-2", "health", "pane-1", generation)
    assert queued["request_id"] == "request-2"


def test_apply_command_requires_matching_authorized_config():
    bridge, generation = _ready_bridge()
    with pytest.raises(HostBridgeError, match="WPS_APPLY_AUTHORIZATION_REQUIRED"):
        bridge.enqueue_command("request-apply", "apply", "pane-1", generation)

    queued = bridge.enqueue_command(
        "request-apply",
        "apply",
        "pane-1",
        generation,
        {
            "request_id": "request-apply",
            "config_version": "config-1",
            "format_config": {"features": {}},
        },
    )
    delivered = bridge.wait_command("host-context-a", generation, timeout_seconds=0)

    assert queued["request_id"] == "request-apply"
    assert delivered["command"]["schema_version"] == "wps-command-v2"
    assert delivered["command"]["authorization"] == {
        "request_id": "request-apply",
        "config_version": "config-1",
    }


def test_preview_and_apply_commands_carry_the_same_format_config():
    format_config = {
        "styles": [{"name": "正文", "font": "测试字体"}],
        "page": {"margin_left_cm": 3.2},
    }
    preview_bridge, preview_generation = _ready_bridge()
    preview_bridge.enqueue_command(
        "request-preview-config",
        "preview",
        "pane-1",
        preview_generation,
        format_config=format_config,
    )
    preview = preview_bridge.wait_command(
        "host-context-a", preview_generation, timeout_seconds=0
    )["command"]

    apply_bridge, apply_generation = _ready_bridge()
    apply_bridge.enqueue_command(
        "request-apply-config",
        "apply",
        "pane-1",
        apply_generation,
        {"request_id": "request-apply-config", "config_version": "config-1"},
        format_config=format_config,
    )
    apply = apply_bridge.wait_command(
        "host-context-a", apply_generation, timeout_seconds=0
    )["command"]

    assert preview["format_config"] == format_config
    assert apply["format_config"] == format_config


def test_format_config_is_rejected_for_unrelated_commands():
    bridge, generation = _ready_bridge()
    with pytest.raises(HostBridgeError, match="WPS_FORMAT_CONFIG_INVALID"):
        bridge.enqueue_command(
            "request-health-config",
            "health",
            "pane-1",
            generation,
            format_config={"page": {}},
        )


def test_invalid_format_scope_does_not_occupy_command_slot():
    bridge, generation = _ready_bridge()
    authorization = {
        "request_id": "request-invalid-scope",
        "config_version": "config-1",
    }

    with pytest.raises(HostBridgeError, match="WPS_FORMAT_SCOPE_INVALID"):
        bridge.enqueue_command(
            "request-invalid-scope",
            "apply",
            "pane-1",
            generation,
            authorization,
            {"mode": "pre_format_pages", "page_spec": "   "},
        )

    queued = bridge.enqueue_command(
        "request-next",
        "health",
        "pane-1",
        generation,
    )
    assert queued["command_sequence"] == 1


def test_wrong_host_context_and_generation_are_rejected():
    bridge, generation = _ready_bridge()

    with pytest.raises(HostBridgeError, match="WPS_HOST_CONTEXT_MISMATCH"):
        bridge.wait_command("host-context-b", generation, timeout_seconds=0)
    with pytest.raises(HostBridgeError, match="WPS_HOST_GENERATION_MISMATCH"):
        bridge.enqueue_command("request-1", "health", "pane-1", generation + 1)


def test_state_wait_wakes_on_revision_change():
    bridge, generation = _ready_bridge()
    initial = bridge.wait_state(after_revision=0, host_generation=generation, timeout_seconds=0)
    revision = initial["state_revision"]
    result = {}
    completed = threading.Event()

    def wait_for_state() -> None:
        result.update(
            bridge.wait_state(
                after_revision=revision,
                host_generation=generation,
                timeout_seconds=2,
            )
        )
        completed.set()

    thread = threading.Thread(target=wait_for_state)
    thread.start()
    assert not completed.wait(timeout=0.05)
    bridge.publish_state(
        "host-context-a",
        generation,
        {"host_ready": True, "status": "RUNNING", "stage": "recognition"},
    )

    assert completed.wait(timeout=1)
    thread.join(timeout=1)
    assert result["timed_out"] is False
    assert result["state"]["status"] == "RUNNING"
    assert result["state_revision"] > revision


def test_command_submission_wakes_state_wait_for_ack_deadline():
    bridge, generation = _ready_bridge()
    revision = bridge.wait_state(0, generation, 0)["state_revision"]
    result = {}
    completed = threading.Event()

    def wait_for_state() -> None:
        result.update(bridge.wait_state(revision, generation, timeout_seconds=2))
        completed.set()

    thread = threading.Thread(target=wait_for_state)
    thread.start()
    assert not completed.wait(timeout=0.05)

    queued = bridge.enqueue_command(
        "request-ack", "health", "pane-1", generation
    )

    assert completed.wait(timeout=1)
    thread.join(timeout=1)
    assert result["timed_out"] is False
    assert result["state"]["status"] == "READY"
    assert result["state_revision"] == queued["state_revision"]
    assert result["state_revision"] > revision


def test_wait_timeout_is_a_normal_empty_result():
    bridge, generation = _ready_bridge()
    started = time.monotonic()

    result = bridge.wait_command(
        "host-context-a", generation, timeout_seconds=0.05
    )

    assert time.monotonic() - started >= 0.04
    assert result == {"timed_out": True, "command": None}


def test_new_host_invalidates_old_waiter_and_pending_command():
    bridge, generation = _ready_bridge()
    bridge.enqueue_command("request-1", "health", "pane-1", generation)
    errors = []
    completed = threading.Event()

    def wait_on_old_host() -> None:
        try:
            bridge.wait_command("host-context-a", generation, timeout_seconds=2)
        except HostBridgeError as exc:
            errors.append(exc.code)
        finally:
            completed.set()

    first = bridge.wait_command("host-context-a", generation, timeout_seconds=0)
    assert first["command"]["request_id"] == "request-1"
    thread = threading.Thread(target=wait_on_old_host)
    thread.start()
    assert not completed.wait(timeout=0.05)

    replacement = bridge.register_host("host-context-b")

    assert completed.wait(timeout=1)
    thread.join(timeout=1)
    assert errors == ["WPS_HOST_CONTEXT_REPLACED"]
    assert replacement["host_generation"] == generation + 1
    assert replacement["displaced_command"]["delivered"] is True
    assert replacement["last_request"]["request_status"] == "UNKNOWN"
    assert replacement["last_request"]["error_code"] == "WPS_HOST_OUTCOME_UNKNOWN"
    snapshot = bridge.wait_state(
        after_revision=0,
        host_generation=generation,
        timeout_seconds=0,
    )
    assert snapshot["generation_changed"] is True
    assert snapshot["state"]["error_code"] == "WPS_HOST_CONTEXT_REPLACED"


def test_new_host_marks_an_undelivered_command_as_not_executed():
    bridge, generation = _ready_bridge()
    bridge.enqueue_command("request-not-delivered", "health", "pane-1", generation)

    replacement = bridge.register_host("host-context-b")

    assert replacement["displaced_command"]["delivered"] is False
    assert replacement["last_request"]["request_status"] == "FAIL"
    assert replacement["last_request"]["error_code"] == "WPS_HOST_CONTEXT_REPLACED"


def test_host_replacement_distinguishes_unknown_delivered_from_not_delivered_apply(tmp_path):
    class MachineRuntime(_MachineRuntime):
        def __init__(self):
            self.reports = []
            self.diagnostics = []

        def report_format_result(self, result):
            self.reports.append(result)

        def report_failure_diagnostic(self, result, evidence, identifier):
            self.diagnostics.append((result, evidence, identifier))
            return True

    account = MachineRuntime()
    application = server_module.WpsControlApplication(tmp_path, "test-token", account)

    registration = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-a", "wps_version": "12.1.0.1"}
    )
    generation = registration["host_generation"]
    application.dispatch_bridge(
        "/v1/bridge/state",
        {"host_context_id": "host-context-a", "host_generation": generation,
         "state": {"host_ready": True, "status": "READY"}},
    )
    application.dispatch_bridge(
        "/v1/bridge/command",
        {"request_id": "request-delivered", "command": "apply",
         "pane_instance_id": "pane-1", "host_generation": generation},
    )
    delivered = application.dispatch_bridge(
        "/v1/bridge/host/wait",
        {"host_context_id": "host-context-a", "host_generation": generation,
         "timeout_seconds": 0},
    )
    assert delivered["command"]["request_id"] == "request-delivered"

    replacement = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-b"}
    )

    assert replacement["last_request"]["request_status"] == "UNKNOWN"
    assert replacement["last_request"]["error_code"] == "WPS_HOST_OUTCOME_UNKNOWN"
    assert account.reports == []
    assert "request-delivered" not in application._authorized_requests

    next_generation = replacement["host_generation"]
    application.dispatch_bridge(
        "/v1/bridge/state",
        {"host_context_id": "host-context-b", "host_generation": next_generation,
         "state": {"host_ready": True, "status": "READY"}},
    )
    application.dispatch_bridge(
        "/v1/bridge/command",
        {"request_id": "request-not-delivered", "command": "apply",
         "pane_instance_id": "pane-1", "host_generation": next_generation},
    )
    final_registration = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-c"}
    )

    assert final_registration["last_request"]["request_status"] == "FAIL"
    assert final_registration["last_request"]["error_code"] == "WPS_HOST_CONTEXT_REPLACED"
    assert len(account.reports) == 1
    assert account.reports[0]["request_id"] == "request-not-delivered"
    assert account.reports[0]["request_status"] == "FAIL"
    assert [report["request_status"] for report, _, _ in account.diagnostics] == ["UNKNOWN", "FAIL"]
    assert account.diagnostics[0][1] == {
        "stage": "host_replaced", "wps_version": "12.1.0.1", "recovery": "no_transaction",
    }
    assert account.diagnostics[1][1] == {"stage": "host_replaced", "wps_version": ""}
    assert account.diagnostics[0][2] != account.diagnostics[1][2]


@pytest.mark.parametrize(("code", "stage", "error_type"), [
    ("WPS_FORMAT_BUSY", "prepare", None),
    ("WPS_FORMAT_IMPORT_FAILED", "import", "DocxIntegrityError"),
    ("WPS_FORMAT_EXPORT_FAILED", "engine_export", "PermissionError"),
])
def test_format_failures_project_observed_phase_once(tmp_path, monkeypatch, code, stage, error_type):
    from apps.wps.machine_identity_runtime import MachineIdentityRuntime
    from docxtool.application import official_document

    delivered = threading.Event()
    summaries = []

    class Api:
        def report_machine_diagnostic(self, report):
            summaries.append(report)
            delivered.set()
            return {"diagnostic_id": report["diagnostic_id"], "recorded": True}

    class Runtime(MachineIdentityRuntime):
        def relay_document(self, document, _kind):
            return document

    monkeypatch.setattr("apps.wps.platform_paths.wps_data_root", lambda: tmp_path)
    runtime = Runtime({"machine_code": "DCT-1234-ABCD-5678-90EF", "recorded": True}, Api())
    application = server_module.WpsControlApplication(tmp_path, "test-token", runtime)
    source = tmp_path / "private.docx"
    if code == "WPS_FORMAT_IMPORT_FAILED":
        source.write_text("synthetic corrupt archive", encoding="utf-8")
    else:
        document = Document()
        document.add_paragraph("仅供回归测试")
        document.save(source)
    if code == "WPS_FORMAT_BUSY":
        application.transactions._claim_prepare("already-preparing")
    elif code == "WPS_FORMAT_EXPORT_FAILED":
        def fail_export(*args, **kwargs):
            raise PermissionError("D:/private/user.docx")

        monkeypatch.setattr(official_document, "export_doc", fail_export)

    try:
        with pytest.raises(RuntimeError, match=code):
            _prepare_apply(application, "request-diagnostic", source)
        state = {"active_request": {"request_id": "request-diagnostic", "command": "apply",
                                    "request_status": "FAIL", "error_code": code, "duration_ms": 250,
                                    "document_name": source.name,
                                    "format_diagnostic": {"stage": "prepare", "error_type": "D:/private"}}}
        bridge_state = {"host_context_id": "host-context-a", "host_generation": 1, "state": state}
        application.dispatch_bridge("/v1/bridge/state", bridge_state)
        application.dispatch_bridge("/v1/bridge/state", bridge_state)
        assert delivered.wait(2)
        assert len(summaries) == 1
        [summary] = summaries
        assert summary["error_code"] == code and summary["stage"] == stage
        assert summary.get("error_type") == error_type and summary["source_format"] == "docx"
        if code == "WPS_FORMAT_BUSY":
            assert summary["transaction_state"] == "preparing"
        assert "private" not in json.dumps(summary) and "format_diagnostic" not in state["active_request"]
    finally:
        runtime.stop()


def test_reconnect_rechecks_persistent_transaction_recovery_state(tmp_path):
    application = server_module.WpsControlApplication(tmp_path, "test-token", _MachineRuntime())
    application.transactions.recovery_required_error = "WPS_TRANSACTION_RECOVERY_REQUIRED"

    first = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-a"}
    )
    generation = first["host_generation"]
    application.dispatch_bridge(
        "/v1/bridge/state",
        {"host_context_id": "host-context-a", "host_generation": generation,
         "state": {"host_ready": True, "status": "READY"}},
    )
    application.dispatch_bridge(
        "/v1/bridge/command",
        {"request_id": "request-recovery", "command": "apply",
         "pane_instance_id": "pane-1", "host_generation": generation},
    )
    application.dispatch_bridge(
        "/v1/bridge/host/wait",
        {"host_context_id": "host-context-a", "host_generation": generation,
         "timeout_seconds": 0},
    )

    replacement = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-b"}
    )
    assert replacement["last_request"]["error_code"] == "WPS_TRANSACTION_RECOVERY_REQUIRED"

    # Simulate the replacement Host losing the response before it can publish state.
    retry = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-c"}
    )
    assert retry["displaced_command"] is None
    assert retry["last_request"]["request_status"] == "UNKNOWN"
    assert retry["last_request"]["error_code"] == "WPS_TRANSACTION_RECOVERY_REQUIRED"


def test_close_releases_command_and_state_waiters():
    bridge, generation = _ready_bridge()
    revision = bridge.wait_state(0, generation, 0)["state_revision"]
    errors = []
    command_completed = threading.Event()
    state_completed = threading.Event()

    def wait_for_command() -> None:
        try:
            bridge.wait_command("host-context-a", generation, timeout_seconds=2)
        except HostBridgeError as exc:
            errors.append(exc.code)
        finally:
            command_completed.set()

    def wait_for_state() -> None:
        try:
            bridge.wait_state(revision, generation, timeout_seconds=2)
        except HostBridgeError as exc:
            errors.append(exc.code)
        finally:
            state_completed.set()

    command_thread = threading.Thread(target=wait_for_command)
    state_thread = threading.Thread(target=wait_for_state)
    command_thread.start()
    state_thread.start()
    assert not command_completed.wait(timeout=0.05)
    assert not state_completed.is_set()

    bridge.close()

    assert command_completed.wait(timeout=1)
    assert state_completed.wait(timeout=1)
    command_thread.join(timeout=1)
    state_thread.join(timeout=1)
    assert errors == ["WPS_BRIDGE_CLOSED", "WPS_BRIDGE_CLOSED"]
    with pytest.raises(HostBridgeError, match="WPS_BRIDGE_CLOSED"):
        bridge.wait_state(revision, generation, timeout_seconds=0)


def _post(server, path, payload, token="test-token", origin=""):
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.server_address[1], timeout=2
    )
    try:
        headers = {
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "X-DocxTool-Request-Id": "bridge-request-1",
        }
        if origin:
            headers["Origin"] = origin
        connection.request(
            "POST",
            path,
            body=json.dumps(payload),
            headers=headers,
        )
        response = connection.getresponse()
        body = json.loads(response.read().decode("utf-8"))
        assert response.getheader("X-DocxTool-Request-Id") == "bridge-request-1"
        return response.status, body
    finally:
        connection.close()


def _get(server, path, token="test-token"):
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.server_address[1], timeout=2
    )
    try:
        connection.request(
            "GET",
            path,
            headers={"Authorization": "Bearer " + token},
        )
        response = connection.getresponse()
        return response.status, json.loads(response.read().decode("utf-8"))
    finally:
        connection.close()


def test_retired_local_notification_route_is_not_available(tmp_path):
    """An old account-notification path must not reach a private history store."""
    server = server_module.create_server(tmp_path, "test-token", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, response = _post(
            server, "/v1/account/notifications/read", {"notification_ids": ["old"]},
        )
        assert status == 404
        assert response["error_code"] == "WPS_CONTROL_ROUTE_NOT_FOUND"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def _install_fake_formatter(monkeypatch):
    def fake_format(
        source_path,
        output_path,
        *,
        operation_id,
        log_dir,
        format_config=None,
        request_id="",
        recognition_relay=None,
    ):
        target = Path(output_path)
        target.write_bytes(b"formatted")
        log_path = Path(log_dir) / "test.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("", encoding="utf-8")
        return FormatResult(
            output_path=target,
            log_path=log_path,
            document_mode="NORMAL",
            paragraph_count=1,
            heading_count=0,
            body_count=1,
            export_stats={},
        )

    monkeypatch.setattr(historical_replacement, "format_current_document", fake_format)


class _MachineRuntime:
    def profile_owner(self):
        return "machine:test-bridge"

    def prepare_local_format(self, request_id, command="apply"):
        return {
            "allowed": True,
            "request_id": request_id,
            "config_version": "config-1",
            "format_config": {"features": {}},
        }

    def summary(self):
        return {"machine_code": "DCT-1234-ABCD-5678-90EF",
                "registration_status": "recorded", "local_apply_available": True}


def _prepare_apply(application, request_id, source_path):
    # Inject an old journal explicitly to verify its existing reconciliation.
    from tests.wps.support.historical_replacement import prepare_historical_replacement
    registration = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-a"}
    )
    generation = registration["host_generation"]
    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-a",
            "host_generation": generation,
            "state": {"host_ready": True, "status": "READY"},
        },
    )
    application.dispatch_bridge(
        "/v1/bridge/command",
        {
            "request_id": request_id,
            "command": "apply",
            "pane_instance_id": "pane-1",
            "host_generation": generation,
        },
    )
    try:
        config = application._claim_apply_authorization(request_id)
        operation = prepare_historical_replacement(application.transactions, str(source_path),
                                                   config, request_id=request_id)
        application._bind_apply_operation(request_id, operation.operation_id)
        return generation, operation.operation_id
    except Exception as exc:
        application._capture_format_diagnostic(request_id, exc, stage="prepare", source_path=str(source_path))
        raise


def test_apply_binds_taskpane_config_after_public_authorization(tmp_path):
    account = _MachineRuntime()
    application = server_module.WpsControlApplication(tmp_path, "test-token", account)
    profile = application.default_format_config()["format_config"]
    profile["page"]["margin_left_cm"] = 3.2
    registration = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-a"}
    )
    generation = registration["host_generation"]
    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-a",
            "host_generation": generation,
            "state": {"host_ready": True, "status": "READY"},
        },
    )
    application.dispatch_bridge(
        "/v1/bridge/command",
        {
            "request_id": "request-custom-config",
            "command": "apply",
            "pane_instance_id": "pane-1",
            "host_generation": generation,
            "format_config": profile,
        },
    )
    assert application._authorized_requests["request-custom-config"]["format_config"] == profile
    command = application.host_bridge.wait_command(
        "host-context-a", generation, timeout_seconds=0
    )["command"]
    assert command["format_config"] == profile


def _live_preview_app(tmp_path):
    app = server_module.WpsControlApplication(
        tmp_path, "test-token", format_profile_store=object(), paper_profile_store=object()
    )
    app.host_bridge, generation = _ready_bridge()
    proof = {"host_context_id": "host-context-a", "host_generation": generation}
    app.dispatch_bridge("/v1/bridge/command", {
        **proof, "request_id": "ribbon-preview", "source": "ribbon",
        "command": "preview", "document_path_hash": "a" * 64,
    })
    app.host_bridge.wait_command("host-context-a", generation, 0)
    return app, proof


def test_live_preview_recognizes_the_in_memory_docx_and_discards_scratch_files(tmp_path, monkeypatch):
    from hashlib import sha256
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from apps.wps.control import recognize_document as recognition
    from tests.wps.test_flat_opc import flat_opc_fixture
    from tests.wps.test_wps_native_format_plan import _host

    app, proof = _live_preview_app(tmp_path)
    disk = tmp_path / "old.docx"
    previous = Document()
    previous.add_paragraph("旧稿")
    previous.save(disk)
    before = disk.read_bytes()
    live = Document()
    paragraph = live.add_paragraph("这是在窗口中新补充的正文内容。")
    for tag in ("commentRangeStart", "commentRangeEnd"):
        marker = OxmlElement("w:" + tag)
        marker.set(qn("w:id"), "1")
        if tag == "commentRangeStart":
            paragraph._p.insert(0, marker)
        else:
            paragraph._p.append(marker)
    live.add_paragraph("第二段还有新的修改。")
    xml, _ = flat_opc_fixture(live)
    scratch = []
    recognize = recognition.recognize_docx

    def inspect_source(source, **kwargs):
        scratch.append(Path(source))
        assert [p.text for p in Document(source).paragraphs] == [p.text for p in live.paragraphs]
        return recognize(source, **kwargs)

    monkeypatch.setattr(recognition, "recognize_docx", inspect_source)
    def send(route, **fields):
        assert route in server_module.BUSINESS_ROUTES
        return app.dispatch(route, {**proof, **fields}, request_id="ribbon-preview")

    ref = send("/v1/recognize/snapshot-start", document_identity="a" * 64, document_revision=sha256(xml).hexdigest())
    text = xml.decode("utf-8")
    for i, chunk in enumerate((text[:3000], text[3000:])):
        assert send("/v1/recognize/snapshot-chunk", **ref, index=i, text=chunk)["received_chunks"] == i + 1
    spool = app._native_snapshots["ribbon-preview"].stream
    result = send("/v1/recognize", **ref, chunk_count=2, source_path=str(disk))
    assert spool.closed and not app._native_snapshots and not app._authorized_requests
    assert len(scratch) == 1 and not scratch[0].parent.exists()
    assert disk.read_bytes() == before
    host = _host([p.text for p in live.paragraphs])
    host["document_identity"] = "a" * 64
    bound = send("/v1/recognize/bind", plan_id=result["plan_id"], host_snapshot=host)
    assert bound["preview_eligible_count"] == 2 and bound["unresolved_count"] == 0
    assert [item["host_paragraph_index"] for item in bound["items"]] == [0, 1]
    assert paragraph.text not in str(result) + str(bound)


def test_live_preview_rejects_wrong_request_document_and_invalid_chunks_and_releases_stream(tmp_path):
    from apps.wps.control.document_transaction import DocumentTransactionError

    app, proof = _live_preview_app(tmp_path)
    start = "/v1/recognize/snapshot-start"
    ref = {**proof, "document_identity": "a" * 64, "document_revision": "b" * 64}
    with pytest.raises(HostBridgeError, match="WPS_REQUEST_COMMAND_INVALID"):
        app.dispatch(start, ref, request_id="other")
    with pytest.raises(HostBridgeError, match="WPS_HOST_GENERATION_MISMATCH"):
        app.dispatch(start, {**ref, "host_generation": 9}, request_id="ribbon-preview")
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_DOCUMENT_IDENTITY_INVALID"):
        app.dispatch(start, {**ref, "document_identity": "c" * 64}, request_id="ribbon-preview")
    assert not app._native_snapshots
    token = app.dispatch(start, ref, request_id="ribbon-preview")
    spool = app._native_snapshots["ribbon-preview"].stream
    chunk = {**proof, **token, "index": 0, "text": "changed"}
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_SNAPSHOT_CHUNK_INVALID"):
        app.dispatch("/v1/recognize/snapshot-chunk", {**chunk, "index": 1}, request_id="ribbon-preview")
    app.dispatch("/v1/recognize/snapshot-chunk", chunk, request_id="ribbon-preview")
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_SNAPSHOT_REVISION_MISMATCH"):
        app.dispatch("/v1/recognize", {**proof, **token, "chunk_count": 1}, request_id="ribbon-preview")
    assert spool.closed and not app._native_snapshots and not app._authorized_requests


@pytest.mark.parametrize("replaced", [True, False])
def test_partial_live_preview_is_released_on_terminal_state_or_host_replacement(tmp_path, replaced):
    app, proof = _live_preview_app(tmp_path)
    app.dispatch("/v1/recognize/snapshot-start", {
        **proof, "document_identity": "a" * 64, "document_revision": "b" * 64,
    }, request_id="ribbon-preview")
    stream = app._native_snapshots["ribbon-preview"].stream
    if replaced:
        app.dispatch_bridge("/v1/bridge/host/register", {"host_context_id": "host-context-b"})
    else:
        app.dispatch_bridge("/v1/bridge/state", {**proof, "state": {
            "host_ready": True, "status": "READY", "active_request": {
                "command": "preview", "request_id": "ribbon-preview", "request_status": "FAIL",
            }
        }})
    assert stream.closed and not app._native_snapshots


def test_ribbon_apply_keeps_server_authorization_and_reports_terminal_result(
    tmp_path, monkeypatch
):
    _install_fake_formatter(monkeypatch)
    source = tmp_path / "ribbon-sample.docx"
    source.write_bytes(b"original")
    account = _MachineRuntime()
    reported = []
    account.report_format_result = lambda state: reported.append(dict(state))
    application = server_module.WpsControlApplication(tmp_path, "test-token", account)
    profile = application.default_format_config()["format_config"]
    registration = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-ribbon"}
    )
    generation = registration["host_generation"]
    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-ribbon",
            "host_generation": generation,
            "state": {"host_ready": True, "status": "READY"},
        },
    )
    request_id = "ribbon-authorized-result"
    # Even if generation is reused after a server restart, an old dialog
    # must not enqueue a new command with a different host context.
    with pytest.raises(HostBridgeError, match="WPS_HOST_CONTEXT_MISMATCH"):
        application.dispatch_bridge(
            "/v1/bridge/command",
            {
                "request_id": request_id,
                "command": "apply",
                "source": "ribbon",
                "pane_instance_id": "",
                "host_generation": generation,
                "host_context_id": "old-dialog-context",
                "document_path_hash": "a" * 64,
                "format_config": profile,
            },
        )
    application.dispatch_bridge(
        "/v1/bridge/command",
        {
            "request_id": request_id,
            "command": "apply",
            "source": "ribbon",
            "pane_instance_id": "",
            "host_generation": generation,
            "host_context_id": "host-context-ribbon",
            "document_path_hash": "a" * 64,
            "format_config": profile,
        },
    )
    command = application.host_bridge.wait_command(
        "host-context-ribbon", generation, timeout_seconds=0
    )["command"]
    assert command["source"] == "ribbon"
    assert command["pane_instance_id"] == ""
    assert command["document_path_hash"] == "a" * 64
    assert command["authorization"]["request_id"] == request_id

    from hashlib import sha256

    from apps.wps.control.native_transport import native_document_identity
    from tests.wps.test_flat_opc import flat_opc_fixture
    from tests.wps.test_wps_native_format_plan import _host

    live = Document()
    live.add_paragraph("普通正文内容。")
    live.add_paragraph("这是本次测试的第二段正文。")
    account.relay_document = lambda document, _kind: document
    xml, _ = flat_opc_fixture(live)
    identity = native_document_identity(source)
    ref = {"source_path": str(source), "document_identity": identity,
           "document_revision": sha256(xml).hexdigest()}
    proof = {"host_context_id": "host-context-ribbon", "host_generation": generation}
    host = _host([p.text for p in live.paragraphs])
    host["document_identity"] = identity
    def send(action, **body):
        return application.dispatch("/v1/format/native/" + action, {**proof, **body}, request_id=request_id)
    upload = send("snapshot-start", **ref)
    send("snapshot-chunk", **ref, **upload, index=0, text=xml.decode("utf-8"))
    prepared = send("prepare", **upload, chunk_count=1, host_snapshot=host, selected_host_paragraph_indexes=[1])
    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-ribbon",
            "host_generation": generation,
            "state": {
                "host_ready": True,
                "status": "PASS",
                "active_request": {
                    "request_id": request_id,
                    "command": "apply",
                    "request_status": "PASS",
                    "paragraph_count": 1,
                },
            },
        },
    )
    assert prepared["operation_id"]
    assert reported == [{
        "request_id": request_id,
        "command": "apply",
        "request_status": "PASS",
        "paragraph_count": 1,
    }]


def test_apply_fail_rolls_back_prepared_transaction_by_request_id(
    tmp_path, monkeypatch
):
    _install_fake_formatter(monkeypatch)
    first = tmp_path / "first.docx"
    second = tmp_path / "second.docx"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    account = _MachineRuntime()
    application = server_module.WpsControlApplication(
        tmp_path, "test-token", account
    )
    generation, operation_id = _prepare_apply(
        application, "request-failed", first
    )

    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-a",
            "host_generation": generation,
            "state": {
                "host_ready": True,
                "status": "FAIL",
                "active_request": {
                    "request_id": "request-failed",
                    "command": "apply",
                    "request_status": "FAIL",
                    "error_code": "WPS_FORMAT_RESPONSE_FAILED",
                },
            },
        },
    )

    with pytest.raises(
        transaction_module.DocumentTransactionError,
        match="WPS_TRANSACTION_NOT_FOUND",
    ):
        application.transactions.get(operation_id, "request-failed")
    _next_generation, next_operation_id = _prepare_apply(
        application, "request-next", second
    )
    application.transactions.rollback(
        next_operation_id, request_id="request-next"
    )


def test_apply_pass_does_not_roll_back_prepared_transaction(tmp_path, monkeypatch):
    _install_fake_formatter(monkeypatch)
    source = tmp_path / "sample.docx"
    source.write_bytes(b"original")
    account = _MachineRuntime()
    application = server_module.WpsControlApplication(
        tmp_path, "test-token", account
    )
    generation, operation_id = _prepare_apply(
        application, "request-passed", source
    )

    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-a",
            "host_generation": generation,
            "state": {
                "host_ready": True,
                "status": "PASS",
                "active_request": {
                    "request_id": "request-passed",
                    "command": "apply",
                    "request_status": "PASS",
                },
            },
        },
    )

    assert application.transactions.get(
        operation_id, "request-passed"
    ).state == "prepared"
    application.transactions.rollback(operation_id, request_id="request-passed")


def test_add_letterhead_fail_rolls_back_prepared_transaction_by_request_id(
    tmp_path,
):
    source = tmp_path / "source.docx"
    document = Document()
    document.add_paragraph("公文标题")
    document.save(source)
    application = server_module.WpsControlApplication(tmp_path, "test-token")
    registration = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-letterhead"}
    )
    generation = registration["host_generation"]
    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-letterhead",
            "host_generation": generation,
            "state": {"host_ready": True, "status": "READY"},
        },
    )
    letterhead = {
        "mark_text": "测试机关文件",
        "document_number": "测发〔2026〕1号",
        "signer": "",
        "separator_style": "straight",
        "replace_existing": False,
    }
    application.dispatch_bridge(
        "/v1/bridge/command",
        {
            "request_id": "request-letterhead-failed",
            "command": "add_letterhead",
            "pane_instance_id": "pane-1",
            "host_generation": generation,
            "letterhead": letterhead,
        },
    )
    prepared = application.dispatch(
        "/v1/letterhead/prepare",
        {"source_path": str(source), "letterhead": letterhead},
        request_id="request-letterhead-failed",
    )

    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-letterhead",
            "host_generation": generation,
            "state": {
                "host_ready": True,
                "status": "FAIL",
                "active_request": {
                    "request_id": "request-letterhead-failed",
                    "command": "add_letterhead",
                    "request_status": "FAIL",
                    "error_code": "WPS_LETTERHEAD_RESPONSE_FAILED",
                },
            },
        },
    )

    with pytest.raises(
        transaction_module.DocumentTransactionError,
        match="WPS_TRANSACTION_NOT_FOUND",
    ):
        application.transactions.get(
            prepared["operation_id"], "request-letterhead-failed"
        )
    next_operation = application.transactions.prepare_letterhead(
        str(source), letterhead, request_id="request-letterhead-next"
    )
    application.transactions.rollback(
        next_operation.operation_id, request_id="request-letterhead-next"
    )


def test_apply_is_authorized_before_host_delivery_and_result_is_reported(tmp_path):
    class MachineRuntime:
        def __init__(self):
            self.reports = []

        def summary(self):
            return {"machine_code": "DCT-1234-ABCD-5678-90EF", "registration_status": "recorded", "local_apply_available": True}

        def profile_owner(self):
            return "machine:test-bridge"

        def prepare_local_format(self, request_id, command="apply"):
            return {
                "allowed": True,
                "request_id": request_id,
                "config_version": "config-1",
                "format_config": {"features": {}},
            }

        def report_format_result(self, *args):
            self.reports.append(args)

    account = MachineRuntime()
    server = server_module.create_server(
        tmp_path, "test-token", 0, machine_runtime=account
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, account_status = _get(server, "/v1/machine")
        assert status == 200
        assert account_status["data"]["local_apply_available"] is True

        _, registered = _post(
            server,
            "/v1/bridge/host/register",
            {"host_context_id": "host-context-http"},
        )
        generation = registered["data"]["host_generation"]
        _post(
            server,
            "/v1/bridge/state",
            {
                "host_context_id": "host-context-http",
                "host_generation": generation,
                "state": {"host_ready": True, "status": "READY"},
            },
        )
        status, _queued = _post(
            server,
            "/v1/bridge/command",
            {
                "request_id": "request-http-apply",
                "command": "apply",
                "pane_instance_id": "pane-http-1",
                "host_generation": generation,
            },
        )
        assert status == 200
        _, delivered = _post(
            server,
            "/v1/bridge/host/wait",
            {
                "host_context_id": "host-context-http",
                "host_generation": generation,
                "timeout_seconds": 0,
            },
        )
        command = delivered["data"]["command"]
        assert command["schema_version"] == "wps-command-v2"
        assert command["authorization"]["config_version"] == "config-1"

        _post(
            server,
            "/v1/bridge/state",
            {
                "host_context_id": "host-context-http",
                "host_generation": generation,
                "state": {
                    "host_ready": True,
                    "status": "PASS",
                    "active_request": {
                        "request_id": "request-http-apply",
                        "command": "apply",
                        "request_status": "PASS",
                        "error_code": "",
                        "duration_ms": 321,
                        "document_name": "会议纪要.docx",
                    },
                },
            },
        )
        assert status == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_public_authorization_network_failure_does_not_enqueue_host_command(tmp_path):
    class OfflineMachineRuntime:
        def prepare_local_format(self, _request_id, command="apply"):
            raise PublicApiError(
                "WPS_PUBLIC_SERVER_UNAVAILABLE",
                "服务器无法连接",
                network=True,
            )

    application = server_module.WpsControlApplication(
        tmp_path,
        "test-token",
        OfflineMachineRuntime(),
    )
    registration = application.dispatch_bridge(
        "/v1/bridge/host/register",
        {"host_context_id": "host-context-offline"},
    )
    generation = registration["host_generation"]
    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-offline",
            "host_generation": generation,
            "state": {"host_ready": True, "status": "READY"},
        },
    )

    with pytest.raises(
        PublicApiError,
        match="WPS_PUBLIC_SERVER_UNAVAILABLE",
    ):
        application.dispatch_bridge(
            "/v1/bridge/command",
            {
                "request_id": "request-offline-apply",
                "command": "apply",
                "pane_instance_id": "pane-offline",
                "host_generation": generation,
            },
        )

    assert application.host_bridge.wait_command(
        "host-context-offline",
        generation,
        timeout_seconds=0,
    ) == {"timed_out": True, "command": None}


def test_enqueue_error_is_not_replaced_when_public_result_reporting_fails(monkeypatch, tmp_path):
    class MachineRuntime:
        def profile_owner(self):
            return "machine:test-bridge"

        def prepare_local_format(self, request_id, command="apply"):
            return {
                "allowed": True,
                "request_id": request_id,
                "config_version": "config-1",
                "format_config": {"features": {}},
            }

        def report_format_result(self, *args):
            raise PublicApiError("WPS_PUBLIC_SERVER_UNAVAILABLE", "offline", network=True)

    application = server_module.WpsControlApplication(tmp_path, "test-token", MachineRuntime())
    registration = application.host_bridge.register_host("host-context-http")
    generation = registration["host_generation"]
    application.host_bridge.publish_state(
        "host-context-http", generation, {"host_ready": True, "status": "READY"}
    )
    monkeypatch.setattr(
        application.host_bridge,
        "enqueue_command",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(HostBridgeError("WPS_COMMAND_BUSY")),
    )

    with pytest.raises(HostBridgeError, match="WPS_COMMAND_BUSY"):
        application.dispatch_bridge(
            "/v1/bridge/command",
            {
                "request_id": "request-http-apply",
                "command": "apply",
                "pane_instance_id": "pane-http-1",
                "host_generation": generation,
            },
        )


def test_public_result_is_queued_without_changing_command_pass(tmp_path):
    class MachineRuntime:
        def __init__(self):
            self.reports = []

        def summary(self):
            return {
                "machine_code": "DCT-1234-ABCD-5678-90EF",
                "registration_status": "recorded",
                "local_apply_available": True,
            }

        def profile_owner(self):
            return "machine:test-bridge"

        def prepare_local_format(self, request_id, command="apply"):
            return {
                "allowed": True,
                "request_id": request_id,
                "config_version": "config-1",
                "format_config": {"features": {}},
            }

        def report_format_result(self, *args):
            self.reports.append(args)
            return {"queued": True}

    account = MachineRuntime()
    server = server_module.create_server(tmp_path, "test-token", 0, machine_runtime=account)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _, registered = _post(server, "/v1/bridge/host/register", {"host_context_id": "host-context-http"})
        generation = registered["data"]["host_generation"]
        _post(
            server,
            "/v1/bridge/state",
            {
                "host_context_id": "host-context-http",
                "host_generation": generation,
                "state": {"host_ready": True, "status": "READY"},
            },
        )
        _post(
            server,
            "/v1/bridge/command",
            {
                "request_id": "request-http-apply",
                "command": "apply",
                "pane_instance_id": "pane-http-1",
                "host_generation": generation,
            },
        )
        status, published = _post(
            server,
            "/v1/bridge/state",
            {
                "host_context_id": "host-context-http",
                "host_generation": generation,
                "state": {
                    "host_ready": True,
                    "status": "PASS",
                    "active_request": {
                        "request_id": "request-http-apply",
                        "command": "apply",
                        "request_status": "PASS",
                        "duration_ms": 321,
                    },
                },
            },
        )
        assert status == 200
        status, state = _post(
            server,
            "/v1/bridge/state/wait",
            {"after_revision": 0, "host_generation": generation, "timeout_seconds": 0},
        )
        assert status == 200
        assert published["data"]["state_revision"] == state["data"]["state_revision"]
        assert state["data"]["state"]["status"] == "PASS"
        assert "result_sync_status" not in state["data"]["state"]
        assert state["data"]["machine"]["registration_status"] == "recorded"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_stale_host_terminal_state_cannot_consume_apply_authorization(tmp_path):
    class MachineRuntime:
        def __init__(self):
            self.reports = []

        def profile_owner(self):
            return "machine:test-bridge"

        def prepare_local_format(self, request_id, command="apply"):
            return {
                "allowed": True,
                "request_id": request_id,
                "config_version": "config-1",
                "format_config": {"features": {}},
            }

        def report_format_result(self, *args):
            self.reports.append(args)

    account = MachineRuntime()
    application = server_module.WpsControlApplication(
        tmp_path, "test-token", account
    )
    registration = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-a"}
    )
    generation = registration["host_generation"]
    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-a",
            "host_generation": generation,
            "state": {"host_ready": True, "status": "READY"},
        },
    )
    application.dispatch_bridge(
        "/v1/bridge/command",
        {
            "request_id": "request-stale-host",
            "command": "apply",
            "pane_instance_id": "pane-1",
            "host_generation": generation,
        },
    )

    with pytest.raises(HostBridgeError, match="WPS_HOST_GENERATION_MISMATCH"):
        application.dispatch_bridge(
            "/v1/bridge/state",
            {
                "host_context_id": "host-context-a",
                "host_generation": generation + 1,
                "state": {
                    "host_ready": True,
                    "status": "PASS",
                    "active_request": {
                        "request_id": "request-stale-host",
                        "command": "apply",
                        "request_status": "PASS",
                    },
                },
            },
        )

    assert account.reports == []
    assert "request-stale-host" in application._authorized_requests


def test_host_replacement_queues_one_failure_for_the_displaced_apply(tmp_path):
    class MachineRuntime:
        def __init__(self):
            self.reports = []

        def profile_owner(self):
            return "machine:test-bridge"

        def prepare_local_format(self, request_id, command="apply"):
            return {
                "allowed": True,
                "request_id": request_id,
                "config_version": "config-1",
                "format_config": {"features": {}},
            }

        def report_format_result(self, *args):
            self.reports.append(args)

    account = MachineRuntime()
    application = server_module.WpsControlApplication(
        tmp_path, "test-token", account
    )
    registration = application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-a"}
    )
    generation = registration["host_generation"]
    application.dispatch_bridge(
        "/v1/bridge/state",
        {
            "host_context_id": "host-context-a",
            "host_generation": generation,
            "state": {"host_ready": True, "status": "READY"},
        },
    )
    application.dispatch_bridge(
        "/v1/bridge/command",
        {
            "request_id": "request-replaced-host",
            "command": "apply",
            "pane_instance_id": "pane-1",
            "host_generation": generation,
        },
    )

    application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-b"}
    )
    application.dispatch_bridge(
        "/v1/bridge/host/register", {"host_context_id": "host-context-c"}
    )

    assert "request-replaced-host" not in application._authorized_requests


def test_bridge_http_routes_bypass_command_monitor(tmp_path):
    server = server_module.create_server(tmp_path, "test-token", 0, machine_runtime=_MachineRuntime())
    monitor_calls = []
    server.command_monitor.submit = lambda *args, **kwargs: monitor_calls.append(
        (args, kwargs)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, registered = _post(
            server,
            "/v1/bridge/host/register",
            {"host_context_id": "host-context-http"},
        )
        assert status == 200
        generation = registered["data"]["host_generation"]

        status, published = _post(
            server,
            "/v1/bridge/state",
            {
                "host_context_id": "host-context-http",
                "host_generation": generation,
                "state": {"host_ready": True, "status": "READY"},
            },
        )
        assert status == 200

        status, state = _post(
            server,
            "/v1/bridge/state/wait",
            {
                "after_revision": 0,
                "host_generation": generation,
                "timeout_seconds": 0,
            },
        )
        assert status == 200
        assert state["data"]["state"]["status"] == "READY"
        assert state["data"]["machine"]["registration_status"] == "recorded"

        status, queued = _post(
            server,
            "/v1/bridge/command",
            {
                "request_id": "request-http-1",
                "command": "health",
                "pane_instance_id": "pane-http-1",
                "host_generation": generation,
            },
        )
        assert status == 200
        assert queued["data"]["request_id"] == "request-http-1"
        assert queued["data"]["state_revision"] > published["data"][
            "state_revision"
        ]

        status, command = _post(
            server,
            "/v1/bridge/host/wait",
            {
                "host_context_id": "host-context-http",
                "host_generation": generation,
                "timeout_seconds": 0,
            },
        )
        assert status == 200
        assert command["data"]["command"]["command"] == "health"
        assert published["data"]["state_revision"] > registered["data"][
            "state_revision"
        ]
        assert monitor_calls == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_control_client_disconnect_is_logged_once_without_second_response(
    tmp_path, monkeypatch
):
    events = []
    server = server_module.create_server(tmp_path, "test-token", 0)
    handler_type = server.RequestHandlerClass
    handler = object.__new__(handler_type)
    handler.path = "/v1/bridge/state/wait"
    handler.command = "POST"
    handler.headers = {}
    handler.send_response = lambda _status: None
    handler.send_header = lambda *_args: None
    handler.end_headers = lambda: None

    class AbortedWriter:
        def write(self, _data):
            error = ConnectionAbortedError("client left")
            error.winerror = 10053
            raise error

    handler.wfile = AbortedWriter()
    monkeypatch.setattr(
        server_module,
        "log_event",
        lambda _level, _component, event, _message, fields=None: events.append(
            (event, fields or {})
        ),
    )
    try:
        with pytest.raises(Exception) as raised:
            handler._json(200, {"ok": True})
        assert getattr(raised.value, "code", "") == "WPS_CONTROL_CLIENT_DISCONNECTED"
        assert [event for event, _fields in events] == ["control.client.disconnected"]
        assert events[0][1]["error_code"] == "WPS_CONTROL_CLIENT_DISCONNECTED"
        assert server_module._client_disconnected(OSError("disk failed")) is False
    finally:
        server.server_close()


def test_control_client_disconnect_during_headers_is_handled_for_get(
    tmp_path, monkeypatch
):
    events = []
    server = server_module.create_server(tmp_path, "test-token", 0)
    handler_type = server.RequestHandlerClass
    handler = object.__new__(handler_type)
    handler.path = "/v1/health"
    handler.command = "GET"
    handler.headers = {"Authorization": "Bearer test-token"}
    handler.request_version = "HTTP/1.1"
    handler.close_connection = False
    handler._origin_allowed = lambda: True
    handler.log_request = lambda *_args: None

    def abort_response(_status):
        error = ConnectionResetError("client left")
        error.winerror = 10054
        raise error

    handler.send_response = abort_response
    monkeypatch.setattr(
        server_module,
        "log_event",
        lambda _level, _component, event, _message, fields=None: events.append(
            (event, fields or {})
        ),
    )
    try:
        handler.do_GET()
        assert [event for event, _fields in events].count(
            "control.client.disconnected"
        ) == 1
        assert "control.response.write_failed" not in {
            event for event, _fields in events
        }
    finally:
        server.server_close()


@pytest.mark.parametrize("method,path,owner", [
    ("GET", "/v1/health", "health"),
    ("POST", "/v1/bridge/state/wait", "dispatch_bridge"),
])
def test_control_business_connection_reset_still_returns_error(tmp_path, monkeypatch, method, path, owner):
    server = server_module.create_server(tmp_path, "test-token", 0)
    handler = object.__new__(server.RequestHandlerClass)
    handler.path = path
    handler.command = method
    handler.headers = {"Authorization": "Bearer test-token"}
    handler._origin_allowed = lambda: True
    handler._read_body = lambda: {}
    responses = []
    handler._json = lambda status, payload: responses.append((status, payload))

    def fail_owner(*_args, **_kwargs):
        raise ConnectionResetError("private upstream connection")

    monkeypatch.setattr(server_module.WpsControlApplication, owner, fail_owner)
    try:
        getattr(handler, "do_" + method)()
        assert responses == [(400, {"ok": False, "error_code": "WPS_CONTROL_ERROR"})]
    finally:
        server.server_close()


def test_control_socket_read_reset_is_treated_as_client_disconnect(tmp_path):
    server = server_module.create_server(tmp_path, "test-token", 0)
    handler = object.__new__(server.RequestHandlerClass)
    handler.path = "/v1/bridge/state/wait"
    handler.command = "POST"
    handler.headers = {"Authorization": "Bearer test-token", "Content-Length": "1"}
    handler._origin_allowed = lambda: True
    handler._json = lambda *_args: pytest.fail("Disconnected client must not receive a response")

    class DisconnectedReader:
        def read(self, _length):
            raise ConnectionResetError("client left")

    handler.rfile = DisconnectedReader()
    try:
        handler.do_POST()
    finally:
        server.server_close()


def test_control_response_write_failure_is_not_retried(tmp_path, monkeypatch):
    events = []
    writes = 0
    server = server_module.create_server(tmp_path, "test-token", 0)
    handler_type = server.RequestHandlerClass
    handler = object.__new__(handler_type)
    handler.path = "/v1/bridge/state/wait"
    handler.command = "POST"
    handler.headers = {"Authorization": "Bearer test-token"}
    handler.rfile = object()
    handler.send_response = lambda _status: None
    handler.send_header = lambda *_args: None
    handler.end_headers = lambda: None
    handler._origin_allowed = lambda: True
    handler._read_body = lambda: {}

    class FailingWriter:
        def write(self, _data):
            nonlocal writes
            writes += 1
            raise OSError("disk failed")

    handler.wfile = FailingWriter()
    monkeypatch.setattr(
        server_module,
        "log_event",
        lambda _level, _component, event, _message, fields=None: events.append(
            (event, fields or {})
        ),
    )
    try:
        with pytest.raises(OSError, match="disk failed"):
            handler.do_POST()
        assert writes == 1
        assert [event for event, _fields in events].count(
            "control.response.write_failed"
        ) == 1
    finally:
        server.server_close()


def test_bridge_http_rejects_auth_and_stale_generation(tmp_path):
    server = server_module.create_server(tmp_path, "test-token", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, unauthorized = _post(
            server,
            "/v1/bridge/command",
            {
                "request_id": "request-http-1",
                "command": "health",
                "pane_instance_id": "pane-http-1",
                "host_generation": 1,
            },
            token="wrong-token",
        )
        assert status == 401
        assert unauthorized["error_code"] == "WPS_CONTROL_UNAUTHORIZED"

        _, registered = _post(
            server,
            "/v1/bridge/host/register",
            {"host_context_id": "host-context-http"},
        )
        generation = registered["data"]["host_generation"]
        _post(
            server,
            "/v1/bridge/state",
            {
                "host_context_id": "host-context-http",
                "host_generation": generation,
                "state": {"host_ready": True, "status": "READY"},
            },
        )
        status, stale = _post(
            server,
            "/v1/bridge/command",
            {
                "request_id": "request-http-1",
                "command": "health",
                "pane_instance_id": "pane-http-1",
                "host_generation": generation + 1,
            },
        )
        assert status == 400
        assert stale["error_code"] == "WPS_HOST_GENERATION_MISMATCH"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_control_browser_origin_is_exactly_scoped(tmp_path):
    allowed = "http://127.0.0.1:3889"
    server = server_module.create_server(
        tmp_path, "test-token", 0, allowed_origin=allowed
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connection = http.client.HTTPConnection(
            "127.0.0.1", server.server_address[1], timeout=2
        )
        connection.request(
            "OPTIONS",
            "/v1/log",
            headers={
                "Origin": allowed,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        response = connection.getresponse()
        assert response.status == 204
        assert response.getheader("Access-Control-Allow-Origin") == allowed
        response.read()
        connection.close()

        status, body = _post(
            server,
            "/v1/log",
            {"level": "INFO", "component": "test", "event": "origin.allowed", "message": "ok", "fields": {}},
            origin=allowed,
        )
        assert status == 200
        assert body["ok"] is True

        status, body = _post(
            server,
            "/v1/log",
            {"level": "INFO", "component": "test", "event": "origin.external", "message": "bad", "fields": {}},
            origin="https://external.example",
        )
        assert status == 403
        assert body["error_code"] == "WPS_CONTROL_ORIGIN_REJECTED"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_bridge_wait_timeout_does_not_emit_request_lifecycle_logs(
    monkeypatch, tmp_path
):
    events = []
    monkeypatch.setattr(
        server_module,
        "log_event",
        lambda _level, _component, event, _message, fields=None: events.append(
            (event, fields or {})
        ),
    )
    server = server_module.create_server(tmp_path, "test-token", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _, registered = _post(
            server,
            "/v1/bridge/host/register",
            {"host_context_id": "host-context-http"},
        )
        generation = registered["data"]["host_generation"]
        events.clear()
        status, result = _post(
            server,
            "/v1/bridge/host/wait",
            {
                "host_context_id": "host-context-http",
                "host_generation": generation,
                "timeout_seconds": 0.02,
            },
        )
        assert status == 200
        assert result["data"] == {"timed_out": True, "command": None}
        assert not any(
            event in {"request.start", "request.completed", "access"}
            for event, _fields in events
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_control_health_exposes_transaction_recovery_required(tmp_path):
    application = server_module.WpsControlApplication(tmp_path, "test-token")
    application.transactions.recovery_required_error = "WPS_TRANSACTION_RECOVERY_REQUIRED"

    health = application.health()

    assert health["status"] == "ready"
    assert health["transaction_recovery_required"] is True
    assert health["transaction_recovery_error_code"] == "WPS_TRANSACTION_RECOVERY_REQUIRED"
