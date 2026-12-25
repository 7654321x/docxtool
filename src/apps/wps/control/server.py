"""Loopback-only WPS control server.

The server exposes lifecycle orchestration only. Recognition and formatting are
executed by the existing Python package in the same process.
"""

from __future__ import annotations

# Legacy server namespace remains intentionally patchable by external callers.
# ruff: noqa: F401
import sys
from uuid import uuid4

from collections import OrderedDict
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlsplit

from docxtool.sdk import RecognitionPlan
from docxtool.document.configuration.validation import validate_format_config
from docxtool.document.errors import ConfigValidationError
from docxtool.version import package_version
from docxtool.document.configuration.wps_profile import load_active_format_profile
from docxtool.wps_server.diagnostic_contract import (
    ERROR_PHASES, ERROR_TYPES, PHASES, RECOVERIES, SOURCE_FORMATS, TRANSACTION_STATES,
)
from docxtool.logging_evidence import exception_chain
from docxtool.document.official_service import OfficialDocumentStageError
from docxtool.document.diagnostics.logging import failure_diagnostic_logged
from docxtool.document.importing.preflight import DocumentPhysicalPreflightError

from .document_transaction import DocumentTransactionError, DocumentTransactionManager
from .add_letterhead import inspect_letterhead, normalize_letterhead_request
from ..format_profile_store import FormatProfileError, FormatProfileStore
from .host_bridge import HostBridge, HostBridgeError
from .logging_adapter import (
    configure_wps_logging,
    log_event,
    log_failure_diagnostics,
)
from .monitor import CommandMonitor
from .native_letterhead import LETTERHEAD_ROUTES, NativeLetterhead
from .native_transport import NATIVE_ROUTES, PREVIEW_SNAPSHOT_ROUTES, discard_native_snapshot
from .routes.dispatch import dispatch_bridge_request, dispatch_business
from .recognize_document import bind_preview, recognize_document
from .reader_routes import (
    READER_GET_ROUTES,
    READER_IMPORT_MAX_BYTES,
    READER_POST_ROUTES,
    dispatch_reader_get,
    dispatch_reader_post,
)
from .paper_routes import (
    PAPER_GET_ROUTES,
    PAPER_POST_ROUTES,
    PAPER_PROFILE_POST_ROUTES,
    dispatch_paper_get,
    dispatch_paper_post,
    resolve_paper_profile,
)
from apps.paper.profile_store import PaperProfileStore
from .transport.protocol import (
    ControlClientDisconnected as _ControlClientDisconnected,
    client_disconnected as _client_disconnected,
    error_code as _error_code,
    request_failure_event as _request_failure_event,
    safe_log_details as _safe_log_details,
    safe_warnings as _safe_warnings,
)

HOST = "127.0.0.1"
DEFAULT_PORT = 0
# HostSnapshot intentionally carries the current document's raw paragraph text
# to the local Binder. Keep a hard cap, but size it for large office documents.
MAX_BODY_BYTES = 16 * 1024 * 1024
MAX_RECOGNITION_PLANS = 8
BUSINESS_ROUTES = frozenset(
    {
        "/v1/recognize",
        "/v1/recognize/bind",
        "/v1/format/upgrade/reserve",
        "/v1/format/upgrade/prepare",
        "/v1/format/upgrade/prepare-converted",
        "/v1/format/prepare",
        "/v1/format/commit",
        "/v1/format/finalize",
        "/v1/format/rollback",
        "/v1/letterhead/inspect",
        "/v1/letterhead/prepare",
        "/v1/paper/analyze",
        "/v1/paper/bind",
        "/v1/paper/prepare",
    }
) | NATIVE_ROUTES | PREVIEW_SNAPSHOT_ROUTES | LETTERHEAD_ROUTES
FORMAT_CONFIG_ROUTE = "/v1/format/default"
FORMAT_PROFILES_ROUTE = "/v1/format/profiles"
FORMAT_PROFILES_ACTIVE_ROUTE = "/v1/format/profiles/active"
FORMAT_PROFILES_DETAIL_ROUTE = "/v1/format/profiles/detail"
FORMAT_PROFILE_POST_ROUTES = frozenset(
    {
        "/v1/format/profiles/initialize",
        "/v1/format/profiles/create",
        "/v1/format/profiles/update",
        "/v1/format/profiles/delete",
        "/v1/format/profiles/select",
        "/v1/format/profiles/system-letterhead/save",
        "/v1/format/profiles/system-letterhead/reset",
        "/v1/format/profiles/system/reset",
    }
)
BRIDGE_ROUTES = frozenset(
    {
        "/v1/bridge/host/register",
        "/v1/bridge/host/wait",
        "/v1/bridge/command",
        "/v1/bridge/state",
        "/v1/bridge/state/wait",
    }
)
BRIDGE_WAIT_ROUTES = frozenset(
    {"/v1/bridge/host/wait", "/v1/bridge/state/wait"}
)


def _log_unexpected_request_failure(
    error: Exception,
    *,
    method: str,
    request_id: str,
) -> None:
    code = _error_code(error)
    if code != "WPS_CONTROL_ERROR" or failure_diagnostic_logged(error):
        return
    log_failure_diagnostics(
        "control",
        _request_failure_event(code) + ".diagnostic",
        error,
        {"method": method, "request_id": request_id, "stage": "http_request"},
    )


class WpsControlHttpServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler: type,
        monitor: CommandMonitor,
        host_bridge: HostBridge,
        check_preflight,
        close_live_session,
    ) -> None:
        self.close_live_session = close_live_session
        self._check_preflight = check_preflight
        self.command_monitor = monitor
        self.host_bridge = host_bridge
        super().__init__(server_address, handler)

    def service_actions(self) -> None:
        # The existing HTTP loop keeps running when WPS is inside a synchronous COM call.
        super().service_actions()
        self._check_preflight()

    def handle_error(self, request, client_address) -> None:
        error = sys.exc_info()[1]
        if not isinstance(error, Exception):
            return
        if isinstance(error, _ControlClientDisconnected) or (
            isinstance(error, OSError) and _client_disconnected(error)
        ) or failure_diagnostic_logged(error):
            return
        log_failure_diagnostics(
            "control",
            "control.request.thread.failed.diagnostic",
            error,
            {"stage": "request_thread"},
        )
        log_event(
            "ERROR",
            "control",
            "control.request.thread.failed",
            "WPS Control 请求线程发生未预期异常，连接将关闭",
            {"stage": "request_thread", "error_type": type(error).__name__},
        )

    def server_close(self) -> None:
        self.host_bridge.close()
        self.close_live_session()
        log_event(
            "INFO",
            "bridge",
            "bridge.waiters.closed",
            "WPS 通信桥等待请求已关闭",
        )
        self.command_monitor.stop()
        super().server_close()


class WpsControlApplication:
    def __init__(
        self,
        app_root: Path,
        session_token: str,
        machine_runtime=None,
        reader_service=None,
        paper_service=None,
        format_profile_store=None,
        paper_profile_store=None,
    ) -> None:
        self.app_root = Path(app_root)
        self.session_token = session_token
        self.log_dir = configure_wps_logging(self.app_root)
        self._paper_service = paper_service
        self.transactions = DocumentTransactionManager(
            self.log_dir, new_session=True, paper_service_provider=self._get_paper_service,
            recognition_relay=(
                lambda document, kind: machine_runtime.relay_document(document, kind)
            ) if machine_runtime else None,
        )
        self.host_bridge = HostBridge()
        self.machine_runtime = machine_runtime
        self._reader_service = reader_service
        self._reader_service_lock = threading.Lock()
        self.format_profile_store = format_profile_store or FormatProfileStore()
        self.paper_profile_store = paper_profile_store or PaperProfileStore()
        self._authorization_lock = threading.RLock()
        self._authorized_requests: Dict[str, Dict[str, Any]] = {}
        self._native_snapshots = {}
        self.native_letterhead = NativeLetterhead()
        self._host_version = ""
        self._plans: "OrderedDict[str, RecognitionPlan]" = OrderedDict()
        self._plans_lock = threading.RLock()

    def close_live_session(self):
        with self._authorization_lock:
            for request_id in list(self._native_snapshots):
                discard_native_snapshot(self, request_id)
            self.native_letterhead.close()
            self.transactions.close_live_session()

    def observe_preflight(self, request_id, details):
        checkpoint = details.get("checkpoint")
        if checkpoint not in ("preflight_step", "preflight_progress", "preflight_passed", "write_started"):
            return
        seq = details.get("event_sequence")
        with self._authorization_lock:
            pending = self._authorized_requests.get(request_id)
            if (not pending or not pending.get("native_in_place") or pending.get("state") != "executing"
                    or pending.get("operation_id", "")[:12] != details.get("operation_id_short")
                    or type(seq) is not int or seq <= pending.get("preflight_sequence", -1)):
                return
            pending["preflight_sequence"] = seq
            if checkpoint in ("preflight_passed", "write_started"):
                pending.pop("preflight_watch", None)
                return
            stage = details.get("stage")
            if stage in ("range_binding", "layout_binding", "original_readback", "host_generation", "source_snapshot"):
                pending["preflight_watch"] = (time.monotonic(), stage)

    def check_preflight_progress(self):
        # Logging is observational: never block the accept loop on business work
        # or infer that a missing callback means a safe rollback.
        if not self._authorization_lock.acquire(blocking=False):
            return
        try:
            for request_id, pending in self._authorized_requests.items():
                watch = pending.get("preflight_watch")
                if not watch:
                    continue
                elapsed = time.monotonic() - watch[0]
                if elapsed >= 15:
                    pending.pop("preflight_watch")
                    log_event("WARNING", "control", "native.preflight.stalled",
                              "写入前核验长时间未收到进度，请核查最近的宿主步骤和文档状态，未重放或撤销", {
                                  "request_id": request_id, "operation_id_short": pending["operation_id"][:12],
                                  "duration_ms": int(elapsed * 1000), "stage": watch[1],
                              })
        finally:
            self._authorization_lock.release()

    def _remember_plan(self, plan: RecognitionPlan) -> None:
        with self._plans_lock:
            self._plans[plan.plan_id] = plan
            self._plans.move_to_end(plan.plan_id)
            while len(self._plans) > MAX_RECOGNITION_PLANS:
                self._plans.popitem(last=False)

    def _get_plan(self, plan_id: str) -> RecognitionPlan:
        with self._plans_lock:
            plan = self._plans.get(plan_id)
            if plan is None:
                raise DocumentTransactionError("WPS_RECOGNITION_PLAN_NOT_FOUND")
            return plan

    def health(self) -> Dict[str, Any]:
        recovery_error = str(self.transactions.recovery_error or "")
        return {
            "status": "ready",
            "service": "docxtool-wps-control",
            "docxtool_version": package_version(),
            "host": HOST,
            "transaction_recovery_required": bool(recovery_error),
            "transaction_recovery_error_code": recovery_error,
        }

    def default_format_config(self) -> Dict[str, Any]:
        """Return the validated repository default used by the WPS settings view."""
        profile = load_active_format_profile()
        return {
            "config_version": str(profile["config_version"]),
            "format_config": deepcopy(profile["format_config"]),
        }

    def _format_profile_owner(self) -> str:
        if self.machine_runtime is None:
            raise FormatProfileError("WPS_MACHINE_RUNTIME_REQUIRED")
        owner = self.machine_runtime.profile_owner()
        if not owner:
            raise FormatProfileError("WPS_MACHINE_RUNTIME_REQUIRED")
        return owner

    def _system_format_profile(self, owner: str) -> Dict[str, Any]:
        profile = self.default_format_config()
        override = self.format_profile_store.system_override(owner)
        if override is not None:
            config = deepcopy(override["format_config"])
            revision = int(override["revision"])
            updated_at = int(override["updated_at"])
        else:
            config = deepcopy(profile["format_config"])
            letterhead = self.format_profile_store.system_letterhead(owner)
            if letterhead is not None:
                config["letterhead"] = letterhead
            revision = 0
            updated_at = 0
        return {
            "profile_id": "system:default",
            "name": "系统默认",
            "is_system": True,
            "schema_version": int(config.get("schema_version", 1)),
            "revision": revision,
            "updated_at": updated_at,
            "config_version": profile["config_version"],
            "format_config": config,
        }

    def _format_profile_response(self, owner: str) -> Dict[str, Any]:
        active = self.format_profile_store.active_profile(owner)
        system = self._system_format_profile(owner)
        active_profile = (
            {**active, "config_version": system["config_version"]}
            if active
            else system
        )
        profiles = [system, *self.format_profile_store.list_profiles(owner)]
        return {
            "profiles": profiles,
            "active_profile_id": active["profile_id"] if active else system["profile_id"],
            "active_profile": active_profile,
        }

    def format_profiles_initialize(self, body: Dict[str, Any]) -> Dict[str, Any]:
        started_at = time.monotonic()
        log_event("INFO", "format_profile", "wps.format_profile.initialize.server.start", "服务端开始初始化格式模板", {"duration_ms": 0})
        owner = self._format_profile_owner()
        log_event("INFO", "format_profile", "wps.format_profile.initialize.owner.ready", "格式模板账号范围已确认", {"duration_ms": int((time.monotonic()-started_at)*1000)})
        legacy_config = body.get("legacy_format_config")
        if legacy_config is not None and not isinstance(legacy_config, dict):
            raise FormatProfileError("WPS_FORMAT_PROFILE_MIGRATION_FAILED")
        log_event("INFO", "format_profile", "wps.format_profile.initialize.store.start", "开始访问格式模板存储", {"duration_ms": int((time.monotonic()-started_at)*1000)})
        result = self.format_profile_store.initialize(owner, legacy_config)
        log_event("INFO", "format_profile", "wps.format_profile.initialize.store.completed", "格式模板存储初始化完成", {"duration_ms": int((time.monotonic()-started_at)*1000)})
        response = self._format_profile_response(owner)
        response["legacy_imported"] = bool(result["legacy_imported"])
        log_event("INFO", "format_profile", "wps.format_profile.initialize.server.completed", "服务端格式模板初始化完成", {"duration_ms": int((time.monotonic()-started_at)*1000)})
        return response

    def format_profiles_list(self) -> Dict[str, Any]:
        return self._format_profile_response(self._format_profile_owner())

    def format_profiles_active(self) -> Dict[str, Any]:
        owner = self._format_profile_owner()
        response = self._format_profile_response(owner)
        return {
            "active_profile_id": response["active_profile_id"],
            "active_profile": response["active_profile"],
        }

    def format_profiles_detail(self, profile_id: str) -> Dict[str, Any]:
        owner = self._format_profile_owner()
        if profile_id == "system:default":
            return {"profile": self._system_format_profile(owner)}
        profile = self.format_profile_store.get(owner, profile_id)
        profile["config_version"] = self.default_format_config()["config_version"]
        return {"profile": profile}

    def format_profiles_create(self, body: Dict[str, Any]) -> Dict[str, Any]:
        owner = self._format_profile_owner()
        profile = self.format_profile_store.create(
            owner, body.get("name", ""), body.get("format_config")
        )
        return {**self._format_profile_response(owner), "saved_profile": profile}

    def format_profiles_update(self, body: Dict[str, Any]) -> Dict[str, Any]:
        owner = self._format_profile_owner()
        profile_id = str(body.get("profile_id", ""))
        if profile_id == "system:default":
            self.format_profile_store.save_system_override(
                owner, body.get("format_config")
            )
            profile = self._system_format_profile(owner)
        else:
            profile = self.format_profile_store.update(
                owner, profile_id, body.get("name", ""), body.get("format_config")
            )
        return {**self._format_profile_response(owner), "saved_profile": profile}

    def format_profiles_delete(self, body: Dict[str, Any]) -> Dict[str, Any]:
        owner = self._format_profile_owner()
        profile_id = str(body.get("profile_id", ""))
        if profile_id == "system:default":
            raise FormatProfileError("WPS_FORMAT_PROFILE_SYSTEM_LOCKED")
        self.format_profile_store.delete(owner, profile_id)
        return self._format_profile_response(owner)

    def format_profiles_select(self, body: Dict[str, Any]) -> Dict[str, Any]:
        owner = self._format_profile_owner()
        profile_id = str(body.get("profile_id", ""))
        if profile_id == "system:default":
            profile_id = ""
        self.format_profile_store.select(owner, profile_id)
        return self._format_profile_response(owner)

    def format_system_letterhead_save(self, body: Dict[str, Any]) -> Dict[str, Any]:
        owner = self._format_profile_owner()
        if set(body) != {"letterhead"}:
            raise FormatProfileError("WPS_FORMAT_PROFILE_CONFIG_INVALID")
        current_override = self.format_profile_store.system_override(owner)
        if current_override is not None:
            config = deepcopy(current_override["format_config"])
            config["letterhead"] = body["letterhead"]
            self.format_profile_store.save_system_override(owner, config)
        else:
            self.format_profile_store.save_system_letterhead(
                owner, body["letterhead"], self.default_format_config()["format_config"]
            )
        return self._format_profile_response(owner)

    def format_system_letterhead_reset(self, body: Dict[str, Any]) -> Dict[str, Any]:
        owner = self._format_profile_owner()
        if body:
            raise FormatProfileError("WPS_FORMAT_PROFILE_CONFIG_INVALID")
        current_override = self.format_profile_store.system_override(owner)
        if current_override is not None:
            config = deepcopy(current_override["format_config"])
            config["letterhead"] = deepcopy(
                self.default_format_config()["format_config"]["letterhead"]
            )
            self.format_profile_store.save_system_override(
                owner, config, activate=False
            )
        else:
            self.format_profile_store.reset_system_letterhead(owner)
        return {"profile": self._system_format_profile(owner)}

    def format_system_reset(self, body: Dict[str, Any]) -> Dict[str, Any]:
        owner = self._format_profile_owner()
        if body:
            raise FormatProfileError("WPS_FORMAT_PROFILE_CONFIG_INVALID")
        self.format_profile_store.reset_system_override(owner)
        return {"profile": self._system_format_profile(owner)}

    def dispatch_format_profiles_post(
        self, path: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        if path == "/v1/format/profiles/initialize":
            return self.format_profiles_initialize(body)
        if path == "/v1/format/profiles/create":
            return self.format_profiles_create(body)
        if path == "/v1/format/profiles/update":
            return self.format_profiles_update(body)
        if path == "/v1/format/profiles/delete":
            return self.format_profiles_delete(body)
        if path == "/v1/format/profiles/select":
            return self.format_profiles_select(body)
        if path == "/v1/format/profiles/system-letterhead/save":
            return self.format_system_letterhead_save(body)
        if path == "/v1/format/profiles/system-letterhead/reset":
            return self.format_system_letterhead_reset(body)
        if path == "/v1/format/profiles/system/reset":
            return self.format_system_reset(body)
        raise DocumentTransactionError("WPS_CONTROL_ROUTE_NOT_FOUND")

    def machine_summary(self) -> Dict[str, Any]:
        if self.machine_runtime is None:
            raise DocumentTransactionError("WPS_MACHINE_RUNTIME_REQUIRED")
        return self.machine_runtime.summary()

    def dispatch_reader_get(
        self,
        path: str,
        query: Dict[str, str],
    ) -> Dict[str, Any]:
        return dispatch_reader_get(self._get_reader_service(), path, query)

    def dispatch_reader_post(
        self,
        path: str,
        body: Dict[str, Any],
        *,
        raw_import: Optional[bytes] = None,
        import_filename: str = "",
        request_id: str = "",
    ) -> Dict[str, Any]:
        return dispatch_reader_post(
            self._get_reader_service(),
            path,
            body,
            raw_import=raw_import,
            import_filename=import_filename,
            request_id=request_id,
        )

    def dispatch_paper_get(
        self, path: str, query: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        return dispatch_paper_get(
            path,
            query,
            profile_store=self.paper_profile_store,
            owner_id=self._format_profile_owner(),
        )

    def dispatch_paper_post(
        self, path: str, body: Dict[str, Any], *, request_id: str = ""
    ) -> Dict[str, Any]:
        return dispatch_paper_post(
            self._get_paper_service(),
            path,
            body,
            request_id=request_id,
            profile_store=self.paper_profile_store,
            owner_id=self._format_profile_owner(),
        )

    def dispatch_paper_profile_post(
        self, path: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        return dispatch_paper_post(
            self._get_paper_service(),
            path,
            body,
            profile_store=self.paper_profile_store,
            owner_id=self._format_profile_owner(),
        )

    def _get_reader_service(self):
        if self._reader_service is None:
            with self._reader_service_lock:
                if self._reader_service is None:
                    from apps.reader import ReaderService

                    self._reader_service = ReaderService()
        return self._reader_service

    def _get_paper_service(self):
        if self._paper_service is None:
            from apps.paper import PaperService

            self._paper_service = PaperService()
        return self._paper_service

    def _prepare_local_apply(
        self,
        request_id: str,
        requested_format_config: Optional[dict] = None,
        *,
        command: str = "apply",
    ) -> Dict[str, Any]:
        if self.machine_runtime is None:
            raise DocumentTransactionError("WPS_MACHINE_RUNTIME_REQUIRED")
        result = self.machine_runtime.prepare_local_format(request_id, command=command)
        if result.get("allowed") is not True:
            raise DocumentTransactionError("WPS_LOCAL_FORMAT_PREPARATION_REJECTED")
        config = result.get("format_config")
        if not isinstance(config, dict):
            raise DocumentTransactionError("WPS_APPLY_FORMAT_CONFIG_REQUIRED")
        profile = None
        if command == "apply" and requested_format_config is None:
            profile = self.format_profiles_active()["active_profile"]
            config_to_use = profile["format_config"]
        else:
            config_to_use = requested_format_config if isinstance(requested_format_config, dict) else config
        try:
            validated = validate_format_config(config_to_use)
        except ConfigValidationError as exc:
            log_event(
                "ERROR",
                "local",
                "local.format.config.validation_failed",
                "本地排版配置校验失败",
                {"request_id": request_id, "error_code": exc.code},
            )
            raise
        return {
            "request_id": request_id,
            "command": command,
            "config_version": str(result.get("config_version", "")),
            "format_config": validated,
            "config_source": "active_profile" if profile else (
                "request_snapshot" if requested_format_config is not None else "paper_default"
            ),
            "profile_revision": profile["revision"] if profile else None,
        }

    def _claim_apply_authorization(
        self, request_id: str, *, command: str = "apply"
    ) -> Dict[str, Any]:
        with self._authorization_lock:
            pending = self._authorized_requests.get(request_id)
            if pending is None:
                raise DocumentTransactionError("WPS_APPLY_AUTHORIZATION_REQUIRED")
            if pending.get("command", "apply") != command:
                raise DocumentTransactionError("WPS_APPLY_AUTHORIZATION_MISMATCH")
            if pending["state"] != "authorized":
                raise DocumentTransactionError("WPS_APPLY_AUTHORIZATION_CONSUMED")
            pending["state"] = "starting"
            return deepcopy(pending["format_config"])

    def _bind_apply_operation(self, request_id: str, operation_id: str) -> None:
        with self._authorization_lock:
            pending = self._authorized_requests.get(request_id)
            if pending is None:
                raise DocumentTransactionError("WPS_APPLY_AUTHORIZATION_REQUIRED")
            if pending["state"] != "starting":
                raise DocumentTransactionError("WPS_APPLY_AUTHORIZATION_CONSUMED")
            pending["state"] = "executing"
            pending["operation_id"] = operation_id

    def _require_apply_operation(
        self, request_id: str, operation_id: str, *, command: Optional[str] = None
    ) -> Dict[str, Any]:
        with self._authorization_lock:
            pending = self._authorized_requests.get(request_id)
            if pending is None:
                raise DocumentTransactionError("WPS_APPLY_AUTHORIZATION_REQUIRED")
            if command is not None and pending.get("command", "apply") != command:
                raise DocumentTransactionError("WPS_APPLY_AUTHORIZATION_MISMATCH")
            if (
                pending["state"] != "executing"
                or pending["operation_id"] != operation_id
            ):
                raise DocumentTransactionError("WPS_APPLY_OPERATION_MISMATCH")
            return deepcopy(pending["format_config"])

    def _discard_unbound_operation(
        self, operation_id: str, request_id: str
    ) -> None:
        try:
            self.transactions.rollback(operation_id, request_id=request_id)
        except Exception as exc:
            log_failure_diagnostics(
                "transaction",
                "transaction.unbound.cleanup.failed.diagnostic",
                exc,
                {
                    "operation_id_short": operation_id[:12],
                    "request_id": request_id,
                    "stage": "unbound_transaction_cleanup",
                },
            )
            log_event(
                "ERROR",
                "transaction",
                "transaction.unbound.cleanup.failed",
                "授权上下文失效后清理未绑定事务失败",
                {
                    "operation_id_short": operation_id[:12],
                    "request_id": request_id,
                    "error_code": _error_code(exc),
                    "error_type": type(exc).__name__,
                },
            )

    def _capture_format_diagnostic(
        self, request_id: str, error: Exception, *, stage: str, source_path: str = "",
    ) -> None:
        """Retain only observed public evidence until the same request completes."""
        code = _error_code(error)
        chain = exception_chain(error)
        stages = (
            "import" if isinstance(item, DocumentPhysicalPreflightError) else
            item.stage if isinstance(item, OfficialDocumentStageError) else
            getattr(item, "wps_diagnostic_stage", "") for item in reversed(chain)
        )
        observed_stage = next((value for value in stages if value in PHASES), None)
        types = (type(item).__name__ for item in reversed(chain))
        error_type = next((name for name in types if name in ERROR_TYPES), None)
        transaction_state = getattr(error, "observed_transaction_state", "")
        suffix = Path(source_path).suffix.lower().lstrip(".")
        with self._authorization_lock:
            pending = self._authorized_requests.get(request_id)
            if pending is None:
                return
            evidence = pending.setdefault("diagnostic_evidence", {})
            if stage == "rollback":
                evidence["recovery"] = "recovery_required"
                evidence.setdefault("error_type", error_type)
            else:
                mapped_stage = ERROR_PHASES.get(code, stage)
                evidence.update(stage=observed_stage or (stage if mapped_stage == "unknown" else mapped_stage),
                                error_type=error_type)
            if transaction_state in TRANSACTION_STATES:
                evidence["transaction_state"] = transaction_state
            if suffix in SOURCE_FORMATS:
                evidence["source_format"] = suffix

    def _queue_format_diagnostic(self, completed: dict, pending: dict, *, host_evidence=None, **observations) -> None:
        report = getattr(self.machine_runtime, "report_failure_diagnostic", None)
        if not callable(report) or pending.get("diagnostic_queued"):
            return
        code = completed.get("error_code")
        evidence = {"stage": ERROR_PHASES.get(code, "unknown") if isinstance(code, str) else "unknown",
                    "wps_version": pending.get("wps_version", "")}
        if isinstance(host_evidence, dict):
            for field, allowed in (("stage", PHASES), ("error_type", ERROR_TYPES),
                                   ("recovery", RECOVERIES), ("source_format", SOURCE_FORMATS)):
                value = host_evidence.get(field)
                if isinstance(value, str) and value in allowed:
                    evidence[field] = value
        evidence.update(pending.get("diagnostic_evidence", {}))
        evidence.update(observations)
        if "diagnostic_id" not in pending:
            pending["diagnostic_id"] = uuid4().hex
        try:
            pending["diagnostic_queued"] = report(completed, evidence, pending["diagnostic_id"])
        except Exception as exc:
            fields = {"request_id": completed["request_id"], "stage": "diagnostic_outbox",
                      "error_type": type(exc).__name__}
            log_failure_diagnostics("format", "diagnostic.enqueue.failed.diagnostic", exc, fields)
            log_event("ERROR", "format", "diagnostic.enqueue.failed", "WPS 排版诊断摘要暂存失败", fields)

    def _complete_local_request(self, state: Dict[str, Any]) -> None:
        # An unclaimed Ribbon action failure publishes UI feedback, not a new
        # command result. Its last_request is the previous consumer's receipt.
        if state.get("stage") == "ribbon_action_failed" and state.get("active_request") is None:
            return
        completed = None
        for key in ("active_request", "last_request"):
            candidate = state.get(key)
            if isinstance(candidate, dict) and (
                candidate.get("request_status") in {"PASS", "FAIL", "UNKNOWN"}
                or (candidate.get("request_status") == "CANCELLED" and candidate.get("command") == "apply"
                    and candidate.get("source") == "ribbon")
            ):
                completed = candidate
                break
        if completed is None:
            return None
        host_evidence = completed.pop("format_diagnostic", None)
        request_id = str(completed.get("request_id", ""))
        command = completed.get("command")
        discard_native_snapshot(self, request_id)
        if command == "add_letterhead":
            self.native_letterhead.close(request_id)
        if completed["request_status"] == "UNKNOWN":
            pending = self._authorized_requests.pop(request_id, None)
            if pending is not None and pending.get("command") == command:
                if pending.get("native_in_place"):
                    self.transactions.mark_native_host_unknown(request_id)
                self._queue_format_diagnostic(completed, pending, host_evidence=host_evidence, recovery="recovery_required")
            return
        rolled_back = False
        if completed["request_status"] in {"FAIL", "CANCELLED"} and command in {
            "apply",
            "paper_apply",
            "add_letterhead",
        }:
            try:
                rolled_back = self.transactions.rollback_request(request_id)
            except Exception as exc:
                self._capture_format_diagnostic(request_id, exc, stage="rollback")
                pending = self._authorized_requests.get(request_id)
                if pending is not None and pending.get("command") == command:
                    self._queue_format_diagnostic(completed, pending, host_evidence=host_evidence, recovery="recovery_required")
                raise
        if command in {"apply", "paper_apply"}:
            pending = self._authorized_requests.get(request_id)
            if pending is None or pending.get("command") != command:
                return None
            if completed["request_status"] == "CANCELLED":
                # A verified Ribbon cancellation is neither a successful format nor a failure diagnostic.
                self._authorized_requests.pop(request_id, None)
                return
            if completed["request_status"] == "FAIL":
                recovery = {"recovery": "rolled_back"} if rolled_back else {}
                self._queue_format_diagnostic(completed, pending, host_evidence=host_evidence, **recovery)
            report = getattr(self.machine_runtime, "report_format_result", None)
            if callable(report):
                try:
                    report(completed)
                except Exception as exc:
                    log_failure_diagnostics(
                        "format",
                        "format.result.queue.failed.diagnostic",
                        exc,
                        {"request_id": request_id, "stage": "result_outbox_enqueue"},
                    )
                    log_event("ERROR", "format", "format.result.queue.failed", "排版结果暂存失败",
                              {"request_id": request_id, "error_type": type(exc).__name__,
                               "error_code": "WPS_RESULT_QUEUE_FAILED"})
                    return None
            self._authorized_requests.pop(request_id, None)

    def dispatch_bridge(
        self,
        path: str,
        body: Dict[str, Any],
        request_id: str = "",
    ) -> Dict[str, Any]:
        """Compatibility facade; canonical logic in control.routes.dispatch."""
        return dispatch_bridge_request(self, path, body, request_id, sys.modules[__name__])


    def dispatch(
        self,
        path: str,
        body: Dict[str, Any],
        request_id: str = "",
    ) -> Dict[str, Any]:
        """Compatibility facade; canonical logic in control.routes.dispatch."""
        return dispatch_business(self, path, body, request_id, sys.modules[__name__])



def create_server(
    app_root: Path,
    session_token: str,
    port: int = DEFAULT_PORT,
    *,
    machine_runtime=None,
    reader_service=None,
    paper_service=None,
    format_profile_store=None,
    allowed_origin: str = "",
) -> WpsControlHttpServer:
    application = WpsControlApplication(
        app_root,
        session_token,
        machine_runtime,
        reader_service=reader_service,
        paper_service=paper_service,
        format_profile_store=format_profile_store,
    )
    monitor = CommandMonitor(application.dispatch)

    class Handler(BaseHTTPRequestHandler):
        server_version = "WPSOneClickFormat/1"

        def _origin_allowed(self) -> bool:
            origin = self.headers.get("Origin", "")
            return not origin or (bool(allowed_origin) and origin == allowed_origin)

        def _route_path(self) -> str:
            return urlsplit(self.path).path

        def _safe_path(self) -> str:
            return self._route_path()

        def _query(self) -> Dict[str, str]:
            return {
                key: values[-1]
                for key, values in parse_qs(
                    urlsplit(self.path).query,
                    keep_blank_values=True,
                    strict_parsing=False,
                ).items()
                if values
            }

        def _cors(self) -> None:
            origin = self.headers.get("Origin", "")
            if origin and origin == allowed_origin:
                self.send_header("Access-Control-Allow-Origin", allowed_origin)
                self.send_header("Vary", "Origin")
            self.send_header(
                "Access-Control-Allow-Headers",
                "Authorization, Content-Type, X-DocxTool-Request-Id, X-DocxTool-Reader-Filename",
            )
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def _reject_origin(self) -> None:
            log_event(
                "WARNING", "control", "control.origin.rejected",
                "Control Server 已拒绝非授权浏览器来源",
                {"method": self.command, "path": self._safe_path(), "error_code": "WPS_CONTROL_ORIGIN_REJECTED"},
            )
            self._json(403, {"ok": False, "error_code": "WPS_CONTROL_ORIGIN_REJECTED"})

        def _json(self, status: int, payload: Dict[str, Any]) -> None:
            data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self._response_write_failed = False
            try:
                self.send_response(status)
                self._cors()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                request_id = self._request_id()
                if request_id:
                    self.send_header("X-DocxTool-Request-Id", request_id)
                self.end_headers()
                self.wfile.write(data)
            except OSError as exc:
                if _client_disconnected(exc):
                    log_event(
                        "INFO",
                        "control",
                        "control.client.disconnected",
                        "WPS 任务窗格连接已断开",
                        {
                            "path": self._safe_path(),
                            "http_status": status,
                            "error_code": "WPS_CONTROL_CLIENT_DISCONNECTED",
                            "error_type": type(exc).__name__,
                        },
                    )
                    raise _ControlClientDisconnected() from None
                log_event(
                    "ERROR",
                    "control",
                    "control.response.write_failed",
                    "WPS Control 响应写入失败",
                    {
                        "path": self._safe_path(),
                        "http_status": status,
                        "error_code": "WPS_CONTROL_RESPONSE_WRITE_FAILED",
                        "error_type": type(exc).__name__,
                    },
                )
                self._response_write_failed = True
                raise

        def _authorized(self) -> bool:
            return self.headers.get("Authorization", "") == f"Bearer {application.session_token}"

        def _request_id(self) -> str:
            return self.headers.get("X-DocxTool-Request-Id", "")[:120]

        def _read_request_bytes(self, length: int) -> bytes:
            try:
                return self.rfile.read(length)
            except OSError as exc:
                if _client_disconnected(exc):
                    raise _ControlClientDisconnected() from None
                raise

        def _read_body(self) -> Dict[str, Any]:
            raw_length = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_length)
            except ValueError as exc:
                raise DocumentTransactionError("WPS_CONTROL_INVALID_CONTENT_LENGTH") from exc
            if length < 0:
                raise DocumentTransactionError("WPS_CONTROL_NEGATIVE_CONTENT_LENGTH")
            if length > MAX_BODY_BYTES:
                raise DocumentTransactionError("WPS_CONTROL_REQUEST_TOO_LARGE")
            raw = self._read_request_bytes(length)
            if len(raw) != length:
                raise DocumentTransactionError("WPS_CONTROL_BODY_TRUNCATED")
            if not raw:
                return {}
            try:
                value = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise DocumentTransactionError("WPS_CONTROL_JSON_INVALID") from exc
            if not isinstance(value, dict):
                raise DocumentTransactionError("WPS_CONTROL_JSON_OBJECT_REQUIRED")
            return value

        def _read_reader_import(self) -> bytes:
            raw_length = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_length)
            except ValueError as exc:
                raise DocumentTransactionError("WPS_CONTROL_INVALID_CONTENT_LENGTH") from exc
            if length < 0:
                raise DocumentTransactionError("WPS_CONTROL_NEGATIVE_CONTENT_LENGTH")
            if length > READER_IMPORT_MAX_BYTES:
                from apps.reader import ReaderError

                raise ReaderError("READER_FILE_TOO_LARGE")
            raw = self._read_request_bytes(length)
            if len(raw) != length:
                raise DocumentTransactionError("WPS_CONTROL_BODY_TRUNCATED")
            return raw

        def do_OPTIONS(self) -> None:  # noqa: N802
            if not self._origin_allowed():
                self._reject_origin()
                return
            route_path = self._route_path()
            is_quiet_route = route_path == "/v1/log" or route_path in BRIDGE_ROUTES
            if not is_quiet_route:
                log_event("DEBUG", "control", "request.start", "WPS Control 预检请求开始", {"method": "OPTIONS", "path": route_path})
            self.send_response(204)
            self._cors()
            self.end_headers()
            if not is_quiet_route:
                log_event("DEBUG", "control", "request.completed", "WPS Control 预检请求完成", {"method": "OPTIONS", "path": route_path, "http_status": 204})

        def do_GET(self) -> None:  # noqa: N802
            try:
                if not self._origin_allowed():
                    self._reject_origin()
                    return
                started_at = time.monotonic()
                request_id = self._request_id()
                route_path = self._route_path()
                log_event("INFO", "control", "request.start", "WPS Control 请求开始", {"method": "GET", "path": route_path, "request_id": request_id})
                if route_path not in {
                    "/v1/health",
                    "/v1/machine",
                    FORMAT_CONFIG_ROUTE,
                    FORMAT_PROFILES_ROUTE,
                    FORMAT_PROFILES_ACTIVE_ROUTE,
                    FORMAT_PROFILES_DETAIL_ROUTE,
                    *READER_GET_ROUTES,
                    *PAPER_GET_ROUTES,
                }:
                    self._json(404, {"ok": False, "error_code": "WPS_CONTROL_ROUTE_NOT_FOUND"})
                    log_event("ERROR", "control", "control.route.not_found", "WPS Control 路由不存在", {"method": "GET", "path": self._safe_path(), "request_id": request_id, "http_status": 404, "error_code": "WPS_CONTROL_ROUTE_NOT_FOUND"})
                    return
                if not self._authorized():
                    self._json(401, {"ok": False, "error_code": "WPS_CONTROL_UNAUTHORIZED"})
                    log_event("ERROR", "control", "control.auth.rejected", "WPS Control 请求鉴权失败", {"method": "GET", "path": self._safe_path(), "request_id": request_id, "http_status": 401, "error_code": "WPS_CONTROL_UNAUTHORIZED"})
                    return
                if route_path == "/v1/health":
                    data = application.health()
                elif route_path == "/v1/machine":
                    data = application.machine_summary()
                elif route_path == FORMAT_CONFIG_ROUTE:
                    data = application.default_format_config()
                elif route_path == FORMAT_PROFILES_ROUTE:
                    data = application.format_profiles_list()
                elif route_path == FORMAT_PROFILES_ACTIVE_ROUTE:
                    data = application.format_profiles_active()
                elif route_path == FORMAT_PROFILES_DETAIL_ROUTE:
                    data = application.format_profiles_detail(
                        self._query().get("profile_id", "")
                    )
                elif route_path in PAPER_GET_ROUTES:
                    data = application.dispatch_paper_get(route_path, self._query())
                else:
                    data = application.dispatch_reader_get(route_path, self._query())
                self._json(200, {"ok": True, "data": data})
                log_event(
                    "INFO", "control", "request.completed", "WPS Control 请求完成",
                    {"method": "GET", "path": route_path, "request_id": request_id, "http_status": 200, "duration_ms": int((time.monotonic() - started_at) * 1000)},
                )
            except _ControlClientDisconnected:
                return
            except Exception as exc:
                if getattr(self, "_response_write_failed", False):
                    raise
                code = _error_code(exc)
                _log_unexpected_request_failure(
                    exc,
                    method="GET",
                    request_id=locals().get("request_id", ""),
                )
                status = 404 if code == "WPS_CONTROL_ROUTE_NOT_FOUND" else 400
                if code == "READER_PROGRESS_CONFLICT":
                    status = 409
                log_event(
                    "ERROR",
                    "control",
                    _request_failure_event(code),
                    "WPS Control 请求执行失败",
                    {
                        "method": "GET",
                        "path": self._route_path(),
                        "request_id": self._request_id(),
                        "error_code": code,
                        "error_type": type(exc).__name__,
                        "http_status": status,
                    },
                )
                self._json(status, {"ok": False, "error_code": code})

        def do_POST(self) -> None:  # noqa: N802
            if not self._origin_allowed():
                self._reject_origin()
                return
            started_at = time.monotonic()
            request_id = self._request_id()
            route_path = self._route_path()
            is_log_route = route_path == "/v1/log"
            is_bridge_route = route_path in BRIDGE_ROUTES
            is_reader_route = route_path in READER_POST_ROUTES
            is_format_profile_route = route_path in FORMAT_PROFILE_POST_ROUTES
            is_paper_profile_route = route_path in PAPER_PROFILE_POST_ROUTES
            is_quiet_route = is_log_route or is_bridge_route or route_path in {
                "/v1/format/native/snapshot-chunk", "/v1/recognize/snapshot-chunk",
                "/v1/format/native/packet-chunk",
            }
            if not is_quiet_route:
                log_event("INFO", "control", "request.start", "WPS Control 请求开始", {"method": "POST", "path": self._safe_path(), "request_id": request_id})
            if not self._authorized():
                try:
                    self._json(401, {"ok": False, "error_code": "WPS_CONTROL_UNAUTHORIZED"})
                except _ControlClientDisconnected:
                    return
                event = "log.ingest.failed" if is_log_route else "request.failed"
                if not is_log_route:
                    event = "control.auth.rejected"
                log_event("ERROR", "control", event, "WPS Control 请求鉴权失败", {"method": "POST", "path": self._safe_path(), "request_id": request_id, "http_status": 401, "error_code": "WPS_CONTROL_UNAUTHORIZED"})
                return
            try:
                body = {} if route_path == "/v1/reader/import" else self._read_body()
                if is_log_route:
                    data = application.dispatch(route_path, body, request_id=request_id)
                elif is_bridge_route:
                    data = application.dispatch_bridge(
                        route_path, body, request_id=request_id
                    )
                elif is_reader_route:
                    data = application.dispatch_reader_post(
                        route_path,
                        body,
                        raw_import=(
                            self._read_reader_import()
                            if route_path == "/v1/reader/import"
                            else None
                        ),
                        import_filename=self.headers.get("X-DocxTool-Reader-Filename", ""),
                        request_id=request_id,
                    )
                elif is_format_profile_route:
                    data = application.dispatch_format_profiles_post(route_path, body)
                elif is_paper_profile_route:
                    data = application.dispatch_paper_profile_post(route_path, body)
                elif route_path in BUSINESS_ROUTES:
                    data = monitor.submit(route_path, body, request_id=request_id)
                else:
                    raise DocumentTransactionError("WPS_CONTROL_ROUTE_NOT_FOUND")
                self._json(200, {"ok": True, "data": data})
                if not is_quiet_route:
                    log_event(
                        "INFO", "control", "request.completed", "WPS Control 请求完成",
                        {"method": "POST", "path": self._safe_path(), "request_id": request_id, "http_status": 200, "duration_ms": int((time.monotonic() - started_at) * 1000)},
                    )
            except Exception as exc:
                if isinstance(exc, _ControlClientDisconnected):
                    return
                if getattr(self, "_response_write_failed", False):
                    raise
                request_error = exc if isinstance(exc, Exception) else Exception(str(exc))
                code = _error_code(request_error)
                _log_unexpected_request_failure(
                    request_error,
                    method="POST",
                    request_id=request_id,
                )
                status = 404 if code == "WPS_CONTROL_ROUTE_NOT_FOUND" else 400
                if code == "READER_PROGRESS_CONFLICT":
                    status = 409
                log_event(
                    "ERROR",
                    "control",
                    "log.ingest.failed" if is_log_route else _request_failure_event(code),
                    "WPS Control 请求执行失败",
                    {
                        "method": "POST", "path": route_path, "request_id": request_id, "error_code": code,
                        "cause_event": code,
                        "error_type": type(exc).__name__, "http_status": status,
                        "duration_ms": int((time.monotonic() - started_at) * 1000),
                    },
                )
                self._json(status, {"ok": False, "error_code": code})

        def handle_one_request(self) -> None:
            try:
                super().handle_one_request()
            except _ControlClientDisconnected:
                return

        def log_message(self, format: str, *args: object) -> None:
            route_path = self._route_path()
            if route_path == "/v1/log" or route_path in BRIDGE_ROUTES or route_path in READER_GET_ROUTES or route_path in READER_POST_ROUTES:
                return
            log_event("DEBUG", "http", "access", format % args)

    server = WpsControlHttpServer(
        (HOST, int(port)), Handler, monitor, application.host_bridge, application.check_preflight_progress,
        application.close_live_session,
    )
    try:
        monitor.start()
    except Exception:
        ThreadingHTTPServer.server_close(server)
        raise
    return server


def run_server(app_root: Path, session_token: str, port: int = DEFAULT_PORT) -> None:
    server = create_server(app_root, session_token, port)
    actual_port = int(server.server_address[1])
    log_event(
        "INFO",
        "control",
        "server.start",
        "WPS Control Server 已启动",
        {"host": HOST, "port": actual_port, "docxtool_version": package_version()},
    )
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()
        log_event("INFO", "control", "server.stop", "WPS Control Server 已停止")
