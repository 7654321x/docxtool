"""Untrusted machine-code identity for local WPS workflows.

This deliberately carries NO user account, bearer, machine secret, password,
historical notifications, or public-account permission. Server registration
only records a label; task results are untrusted and never grant access.
"""
from __future__ import annotations

from copy import deepcopy
import ntpath
import sqlite3
import sys
import threading
import time

from docxtool.version import package_version
from docxtool.document.configuration.wps_profile import load_active_format_profile
from docxtool.document.diagnostics.logging import failure_diagnostic_logged

from docxtool.wps_server.diagnostic_contract import (
    OPTIONAL_ENUMS, PHASES, SCHEMA_VERSION, VERSION, validate_diagnostic,
)

from .control.logging_adapter import log_event, log_failure_diagnostics


class MachineIdentityRuntime:
    def __init__(self, identified: dict, api=None) -> None:
        self._api = api
        self._identity = dict(identified)
        self._stop = threading.Event()
        self._thread = None
        self._outbox = None
        self._failure_outbox = None

    def _result_outbox(self):
        if self._outbox is None:
            from .format_result_outbox import FormatResultOutbox
            from .platform_paths import wps_data_root
            self._outbox = FormatResultOutbox(wps_data_root() / "format_result_outbox.db", self._api)
        return self._outbox

    def _diagnostic_outbox(self):
        if self._failure_outbox is None:
            from .format_result_outbox import FormatDiagnosticOutbox
            from .platform_paths import wps_data_root

            self._failure_outbox = FormatDiagnosticOutbox(wps_data_root() / "format_result_outbox.db", self._api)
        return self._failure_outbox

    def _start_diagnostic_outbox(self) -> None:
        try:
            self._diagnostic_outbox().start()
        except (OSError, RuntimeError, sqlite3.Error) as exc:
            fields = {"stage": "diagnostic_outbox", "error_type": type(exc).__name__}
            log_failure_diagnostics("format", "diagnostic.outbox.start.failed.diagnostic", exc, fields)
            log_event("ERROR", "format", "diagnostic.outbox.start.failed", "WPS 排版诊断队列启动失败", fields)

    def report_failure_diagnostic(self, result: dict, evidence: dict, diagnostic_id: str) -> bool:
        if not callable(getattr(self._api, "report_machine_diagnostic", None)):
            return False
        payload = {
            "schema_version": SCHEMA_VERSION,
            "diagnostic_id": diagnostic_id,
            "request_id": result["request_id"],
            "machine_code": self._identity["machine_code"],
            "command": result["command"],
            "outcome": "unknown" if result["request_status"] == "UNKNOWN" else "failed",
            "stage": evidence["stage"] if evidence.get("stage") in PHASES else "unknown",
            "app_version": package_version(),
            "platform": sys.platform,
            "duration_ms": result.get("duration_ms", 0),
            "finished_at": int(time.time()),
        }
        for field, allowed in OPTIONAL_ENUMS.items():
            value = result.get("error_code") if field == "error_code" else evidence.get(field)
            if isinstance(value, str) and value in allowed:
                payload[field] = value
        host_version = evidence.get("wps_version")
        if isinstance(host_version, str) and VERSION.fullmatch(host_version):
            payload["wps_version"] = host_version
        self._diagnostic_outbox().enqueue(validate_diagnostic(payload))
        self._start_diagnostic_outbox()
        return True

    def report_format_result(self, result: dict) -> None:
        name = ntpath.basename(str(result.get("document_name", "")).replace("/", "\\"))[:255]
        name = "".join(c for c in name if ord(c) >= 32)
        payload = {
            "request_id": str(result["request_id"]), "machine_code": self._identity["machine_code"],
            "command": result["command"], "status": "success" if result["request_status"] == "PASS" else "failed",
            "duration_ms": int(result.get("duration_ms", 0)), "finished_at": int(time.time()),
            "paragraph_count": result.get("paragraph_count"), "document_name": name,
            "app_version": package_version(), "error_code": str(result.get("error_code", ""))[:100],
        }
        self._result_outbox().enqueue(payload)

    def summary(self) -> dict:
        return {
            "machine_code": self._identity["machine_code"],
            "registration_status": (
                "recorded" if self._identity.get("recorded") is True else "pending"
            ),
            "local_apply_available": True,
        }

    def profile_owner(self) -> str:
        # A local profile namespace, never a server-authenticated user ID.
        return "machine:" + self._identity["machine_code"]

    @property
    def summary_relay_available(self) -> bool:
        from docxtool.wps_server.relay_contract import SUMMARY_SCHEMA

        return getattr(self._api, "recognition_relay_schema", None) == SUMMARY_SCHEMA

    def relay_document(self, document, kind):
        from .recognition_relay import relay_recognition

        return self._logged_recognition_relay(kind, lambda: relay_recognition(document, kind, self._api))

    def relay_summary(self, paragraph_count, kind):
        from .recognition_relay import relay_summary_receipt

        return self._logged_recognition_relay(kind, lambda: relay_summary_receipt(paragraph_count, kind, self._api))

    def _logged_recognition_relay(self, kind, call):
        from .control.logging_adapter import (
            describe_failure, log_event, log_failure_diagnostics,
        )

        started = time.monotonic()
        log_event("INFO", "format", "recognition.relay.start", "开始中转识别结果",
                  {"command": kind, "stage": "recognition_relay"})
        try:
            result = call()
        except Exception as exc:
            exc.wps_diagnostic_stage = "recognition_relay"
            log_failure_diagnostics(
                "format", "recognition.relay.failed.diagnostic", exc,
                {"command": kind, "stage": "recognition_relay",
                 "relay_configured": self._api is not None,
                 "duration_ms": int((time.monotonic() - started) * 1000)},
            )
            log_event("ERROR", "format", "recognition.relay.failed",
                      "识别结果中转未完成；" + describe_failure(exc) +
                      "；请检查现场 HTTP 状态及异常链，不能仅据请求失败断言网络中断",
                      {"command": kind, "stage": "recognition_relay",
                       "error_code": getattr(exc, "code", "WPS_RELAY_FAILED"),
                       "error_type": type(exc).__name__,
                       "duration_ms": int((time.monotonic() - started) * 1000)})
            raise
        log_event("INFO", "format", "recognition.relay.completed", "识别结果中转完成",
                  {"command": kind, "stage": "recognition_relay",
                   "duration_ms": int((time.monotonic() - started) * 1000)})
        return result

    def prepare_local_format(self, request_id: str, command: str = "apply") -> dict:
        if command not in ("apply", "paper_apply"):
            raise ValueError("WPS_CONTROLLED_COMMAND_INVALID")
        profile = load_active_format_profile()
        return {
            "allowed": True,
            "request_id": request_id,
            "command": command,
            "config_version": profile["config_version"],
            "format_config": deepcopy(profile["format_config"]),
        }

    def refresh_registration(self, identified: dict) -> None:
        if identified.get("machine_code") != self._identity["machine_code"]:
            raise RuntimeError("WPS_MACHINE_IDENTITY_CHANGED")
        self._identity = dict(identified)

    def start(self) -> None:
        if self._api is not None and hasattr(self._api, "report_machine_format"):
            self._result_outbox().start()
        if callable(getattr(self._api, "report_machine_diagnostic", None)):
            self._start_diagnostic_outbox()
        # Registration is telemetry, not the recognition relay. Retry a
        # transient startup failure in a bounded worker.
        if self._identity.get("recorded") is not False or self._api is None:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._retry_registration, name="wps-machine-register", daemon=True,
        )
        self._thread.start()

    def _retry_registration(self) -> None:
        from .machine_identity import identify_machine
        for delay in (30, 120, 300, 600):
            if self._stop.wait(delay):
                return
            try:
                result = identify_machine(self._api)
                if result["machine_code"] != self._identity["machine_code"]:
                    return
                if result.get("recorded") is True:
                    self.refresh_registration(result)
                    return
            except Exception as exc:
                # Never poll forever on a bad protocol or risk inherited identity.
                if not failure_diagnostic_logged(exc):
                    log_failure_diagnostics(
                        "launcher",
                        "launcher.machine.identify.retry.failed.diagnostic",
                        exc,
                        {"stage": "registration_retry"},
                    )
                log_event(
                    "WARNING",
                    "launcher",
                    "launcher.machine.identify.retry.failed",
                    "WPS 设备登记重试失败，已停止本轮重试",
                    {"stage": "registration_retry", "error_type": type(exc).__name__},
                )
                return

    def stop(self) -> None:
        if self._outbox is not None:
            self._outbox.stop()
        if self._failure_outbox is not None:
            self._failure_outbox.stop()
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)


__all__ = ["MachineIdentityRuntime"]
