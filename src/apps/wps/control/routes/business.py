"""Canonical WPS business request routing.

State, auth and transaction ownership remain with WpsControlApplication.
"""

from __future__ import annotations

import time
from typing import Any, Dict

from ..logging_adapter import NATIVE_LOG_BATCH_LIMIT
from ..native_format_routes import dispatch_native_format
from ..native_transport import NATIVE_ROUTES, PREVIEW_SNAPSHOT_ROUTES, preview_snapshot_request


def dispatch_business(
    self,
    path: str,
    body: Dict[str, Any],
    request_id: str = "",
    compat=None,
) -> Dict[str, Any]:
    DocumentTransactionError = compat.DocumentTransactionError
    PAPER_POST_ROUTES = compat.PAPER_POST_ROUTES
    _error_code = compat._error_code
    _safe_log_details = compat._safe_log_details
    _safe_warnings = compat._safe_warnings
    bind_preview = compat.bind_preview
    inspect_letterhead = compat.inspect_letterhead
    log_event = compat.log_event
    recognize_document = compat.recognize_document
    resolve_paper_profile = compat.resolve_paper_profile
    if path in compat.LETTERHEAD_ROUTES:
        with self._authorization_lock:
            return self.native_letterhead.dispatch(self.host_bridge, path, body, request_id)
    if path in NATIVE_ROUTES:
        return dispatch_native_format(self, path, body, request_id)
    if path in PAPER_POST_ROUTES:
        return self.dispatch_paper_post(path, body, request_id=request_id)
    if path == "/v1/paper/prepare":
        started_at = time.monotonic()
        template_id = str(body.get("template_id", "")).strip()
        profile_id = str(body.get("paper_profile_id", "")).strip()
        profile_revision = body.get("paper_profile_revision", 0)
        profile_config = None
        try:
            if profile_id:
                template_id, profile_config, profile_revision = resolve_paper_profile(
                    self.paper_profile_store,
                    self._format_profile_owner(),
                    profile_id,
                    profile_revision,
                )
            self._claim_apply_authorization(request_id, command="paper_apply")
            operation = self.transactions.prepare_paper(
                str(body.get("source_path", "")),
                template_id,
                request_id=request_id,
                config=profile_config,
                profile_id=profile_id,
                profile_revision=profile_revision,
            )
            try:
                self._bind_apply_operation(request_id, operation.operation_id)
            except Exception:
                self._discard_unbound_operation(
                    operation.operation_id, request_id
                )
                raise
        except Exception as exc:
            self._capture_format_diagnostic(request_id, exc, stage="prepare", source_path=str(body.get("source_path", "")))
            log_event(
                "ERROR",
                "paper",
                "paper.prepare.failed",
                "论文排版临时文档生成失败",
                {
                    "request_id": request_id,
                    "stage": "paper_prepare",
                    "duration_ms": int((time.monotonic() - started_at) * 1000),
                    "error_type": type(exc).__name__,
                    "error_code": _error_code(exc),
                },
            )
            raise
        result = operation.format_result
        if result is None:
            raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
        warnings = result.export_stats.get("compatibility_warnings", [])
        toc_styles = result.export_stats.get("paper_toc_styles", {})
        if not isinstance(toc_styles, dict):
            raise DocumentTransactionError("WPS_PAPER_TOC_FORMAT_CONTRACT_INVALID")
        return {
            "operation_id": operation.operation_id,
            "state": operation.state,
            "template_id": template_id,
            "paper_profile_id": profile_id or f"system:{template_id}",
            "paper_profile_revision": profile_revision,
            "paragraph_count": result.paragraph_count,
            "heading_count": result.heading_count,
            "body_count": result.body_count,
            "compatibility_warnings": _safe_warnings(warnings),
            "paper_toc_styles": toc_styles,
            "log_file": result.log_path.name,
        }
    if path == "/v1/letterhead/inspect":
        result = inspect_letterhead(str(body.get("source_path", "")))
        log_event(
            "INFO",
            "letterhead",
            "letterhead.inspect.completed",
            "当前文档版头检查完成",
            {
                "request_id": request_id,
                "status": result["status"],
                "replaceable": result["replaceable"],
            },
        )
        return result
    if path == "/v1/letterhead/prepare":
        started_at = time.monotonic()
        try:
            operation = self.transactions.prepare_letterhead(
                str(body.get("source_path", "")),
                body.get("letterhead"),
                request_id=request_id,
            )
        except Exception as exc:
            log_event(
                "ERROR",
                "letterhead",
                "letterhead.prepare.failed",
                "版头临时文档生成失败",
                {
                    "request_id": request_id,
                    "duration_ms": int((time.monotonic() - started_at) * 1000),
                    "error_type": type(exc).__name__,
                    "error_code": _error_code(exc),
                },
            )
            raise
        result = operation.format_result
        if result is None:
            raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
        return {
            "operation_id": operation.operation_id,
            "state": operation.state,
            "action": result.action,
        }
    if path in PREVIEW_SNAPSHOT_ROUTES:
        return preview_snapshot_request(self, path.rsplit("/", 1)[-1], body, request_id)
    if path == "/v1/recognize":
        started_at = time.monotonic()
        log_event(
            "INFO", "control", "recognize.request.start",
            "开始处理 WPS 识别请求", {"request_id": request_id},
        )
        try:
            format_config = body.get("format_config")
            if not isinstance(format_config, dict):
                # Standalone Control without a machine has no local template.
                format_config = (self.format_profiles_active()["active_profile"]["format_config"]
                                 if self.machine_runtime is not None else None)
            options = {
                "log_dir": self.log_dir,
                "format_config": format_config,
                "request_id": request_id,
            }
            if "snapshot_id" in body:
                from ..recognize_document import recognize_live_snapshot

                snapshot = preview_snapshot_request(self, "recognize", body, request_id)
                session = recognize_live_snapshot(snapshot, **options)
            else:
                session = recognize_document(str(body.get("source_path", "")), **options)
            self._remember_plan(session.plan)
            result = session.public_result
        except Exception as exc:
            log_event(
                "ERROR", "control", "recognize.request.failed",
                "WPS 识别请求失败",
                {
                    "request_id": request_id,
                    "duration_ms": int((time.monotonic() - started_at) * 1000),
                    "http_status": 400,
                    "error_code": _error_code(exc),
                    "error_type": type(exc).__name__,
                },
            )
            raise
        log_event(
            "INFO", "control", "recognize.request.completed",
            "WPS 识别请求完成",
            {
                "request_id": request_id,
                "duration_ms": int((time.monotonic() - started_at) * 1000),
                "http_status": 200,
                "block_count": int(result.get("block_count", 0)),
            },
        )
        return result
    if path == "/v1/recognize/bind":
        started_at = time.monotonic()
        log_event(
            "INFO", "control", "bind.request.start",
            "开始处理 WPS 绑定请求", {"request_id": request_id},
        )
        try:
            plan_id = str(body.get("plan_id", ""))
            host_snapshot = body.get("host_snapshot")
            if not isinstance(host_snapshot, dict):
                raise DocumentTransactionError("WPS_HOST_SNAPSHOT_REQUIRED")
            result = bind_preview(
                self._get_plan(plan_id), host_snapshot, request_id=request_id
            )
        except Exception as exc:
            log_event(
                "ERROR", "control", "bind.request.failed",
                "WPS 绑定请求失败",
                {
                    "request_id": request_id,
                    "duration_ms": int((time.monotonic() - started_at) * 1000),
                    "http_status": 400,
                    "error_code": _error_code(exc),
                    "error_type": type(exc).__name__,
                },
            )
            raise
        log_event(
            "INFO", "control", "bind.request.completed",
            "WPS 绑定请求完成",
            {
                "request_id": request_id,
                "duration_ms": int((time.monotonic() - started_at) * 1000),
                "http_status": 200,
                "confirmed_count": int(result.get("confirmed_count", 0)),
                "review_count": int(result.get("binding_review_count", 0)),
                "preview_eligible_count": int(result.get("preview_eligible_count", 0)),
                "skipped_count": int(result.get("unresolved_count", 0)),
            },
        )
        return result
    if path == "/v1/format/upgrade/reserve":
        started_at = time.monotonic()
        command = str(body.get("command", ""))
        log_event("INFO", "control", "format.upgrade.reserve.request.start", "开始预留旧格式升级事务", {"request_id": request_id, "stage": "format_upgrade_reserve"})
        try:
            if command == "apply":
                raise DocumentTransactionError("WPS_FORMAT_REPLACEMENT_RETIRED")
            operation = self.transactions.reserve_upgrade(
                str(body.get("source_path", "")),
                command=command,
                request_id=request_id,
            )
        except Exception as exc:
            self._capture_format_diagnostic(request_id, exc, stage="legacy_conversion", source_path=str(body.get("source_path", "")))
            log_event("ERROR", "control", "format.upgrade.reserve.request.failed", "旧格式升级事务预留失败", {"request_id": request_id, "stage": "format_upgrade_reserve", "duration_ms": int((time.monotonic() - started_at) * 1000), "error_type": type(exc).__name__, "error_code": _error_code(exc)})
            raise
        log_event("INFO", "control", "format.upgrade.reserve.request.completed", "旧格式升级事务预留完成", {"request_id": request_id, "stage": "format_upgrade_reserve", "operation_id_short": operation.operation_id[:12], "duration_ms": int((time.monotonic() - started_at) * 1000)})
        return {
            "operation_id": operation.operation_id,
            "state": operation.state,
            "conversion_path": str(operation.conversion_path),
            "target_path": str(operation.target_path),
            "source_format": operation.source_path.suffix.lower().lstrip("."),
        }
    if path == "/v1/format/upgrade/prepare":
        started_at = time.monotonic()
        operation_id = str(body.get("operation_id", ""))
        log_event("INFO", "control", "format.upgrade.prepare.request.start", "开始处理旧格式升级版头请求", {"request_id": request_id, "stage": "format_upgrade_prepare", "operation_id_short": operation_id[:12]})
        try:
            existing = self.transactions.get(operation_id, request_id)
            if existing.command == "apply":
                raise DocumentTransactionError("WPS_FORMAT_REPLACEMENT_RETIRED")
            if existing.command != "add_letterhead":
                raise DocumentTransactionError(
                    "WPS_TRANSACTION_COMMAND_MISMATCH"
                )
            operation = self.transactions.prepare_upgrade(
                operation_id,
                body.get("letterhead"),
                request_id=request_id,
            )
        except Exception as exc:
            self._capture_format_diagnostic(request_id, exc, stage="prepare")
            log_event("ERROR", "control", "format.upgrade.prepare.request.failed", "旧格式升级版头请求失败", {"request_id": request_id, "stage": "format_upgrade_prepare", "operation_id_short": operation_id[:12], "duration_ms": int((time.monotonic() - started_at) * 1000), "error_type": type(exc).__name__, "error_code": _error_code(exc)})
            raise
        result = operation.format_result
        if result is None:
            raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
        log_event("INFO", "control", "format.upgrade.prepare.request.completed", "旧格式升级版头请求完成", {"request_id": request_id, "stage": "format_upgrade_prepare", "operation_id_short": operation.operation_id[:12], "log_file": result.log_path.name, "duration_ms": int((time.monotonic() - started_at) * 1000)})
        return {
            "operation_id": operation.operation_id,
            "state": operation.state,
            "log_file": result.log_path.name,
            "action": result.action,
        }
    if path == "/v1/format/upgrade/prepare-converted":
        started_at = time.monotonic()
        operation_id = str(body.get("operation_id", ""))
        log_event(
            "INFO",
            "control",
            "format.upgrade.prepare_converted.request.start",
            "开始准备原样发布 WPS 转换结果",
            {
                "request_id": request_id,
                "stage": "format_upgrade_prepare_converted",
                "operation_id_short": operation_id[:12],
            },
        )
        try:
            operation = self.transactions.prepare_converted_upgrade(
                operation_id,
                request_id=request_id,
            )
        except Exception as exc:
            self._capture_format_diagnostic(request_id, exc, stage="legacy_conversion")
            log_event(
                "ERROR",
                "control",
                "format.upgrade.prepare_converted.request.failed",
                "WPS 转换结果发布准备失败",
                {
                    "request_id": request_id,
                    "stage": "format_upgrade_prepare_converted",
                    "operation_id_short": operation_id[:12],
                    "duration_ms": int(
                        (time.monotonic() - started_at) * 1000
                    ),
                    "error_type": type(exc).__name__,
                    "error_code": _error_code(exc),
                },
            )
            raise
        log_event(
            "INFO",
            "control",
            "format.upgrade.prepare_converted.request.completed",
            "WPS 转换结果发布准备完成",
            {
                "request_id": request_id,
                "stage": "format_upgrade_prepare_converted",
                "operation_id_short": operation.operation_id[:12],
                "duration_ms": int((time.monotonic() - started_at) * 1000),
            },
        )
        return {
            "operation_id": operation.operation_id,
            "state": operation.state,
        }

    if path == "/v1/format/prepare":
        # Cached clients can receive a stable refusal, but cannot create a replacement.
        log_event("WARNING", "control", "format.replacement.retired", "WPS 公文文件替换入口已停用",
                  {"request_id": request_id, "error_code": "WPS_FORMAT_REPLACEMENT_RETIRED"})
        raise DocumentTransactionError("WPS_FORMAT_REPLACEMENT_RETIRED")
    if path == "/v1/format/commit":
        started_at = time.monotonic()
        operation_id = str(body.get("operation_id", ""))
        log_event("INFO", "control", "format.commit.request.start", "开始处理 WPS 排版提交请求", {"request_id": request_id, "stage": "format_commit", "operation_id_short": operation_id[:12]})
        try:
            existing = self.transactions.get(operation_id, request_id)
            if existing.command == "apply":
                raise DocumentTransactionError("WPS_FORMAT_REPLACEMENT_RETIRED")
            if existing.command == "paper_apply":
                self._require_apply_operation(request_id, operation_id)
            operation = self.transactions.commit(operation_id, request_id=request_id)
        except Exception as exc:
            self._capture_format_diagnostic(request_id, exc, stage="commit")
            log_event("ERROR", "control", "format.commit.request.failed", "WPS 排版提交请求失败", {"request_id": request_id, "stage": "format_commit", "operation_id_short": operation_id[:12], "duration_ms": int((time.monotonic() - started_at) * 1000), "error_type": type(exc).__name__, "error_code": _error_code(exc)})
            raise
        log_event("INFO", "control", "format.commit.request.completed", "WPS 排版提交请求完成", {"request_id": request_id, "stage": "format_commit", "operation_id_short": operation_id[:12], "duration_ms": int((time.monotonic() - started_at) * 1000)})
        return {"operation_id": operation.operation_id, "state": operation.state}
    if path == "/v1/format/finalize":
        operation_id = str(body.get("operation_id", ""))
        started_at = time.monotonic()
        log_event("INFO", "control", "format.finalize.request.start", "开始处理 WPS 排版完成请求", {"request_id": request_id, "stage": "format_finalize", "operation_id_short": operation_id[:12]})
        try:
            existing = self.transactions.get(operation_id, request_id)
            if existing.command in {"apply", "paper_apply"}:
                self._require_apply_operation(request_id, operation_id)
            self.transactions.finalize(operation_id, request_id=request_id)
        except Exception as exc:
            self._capture_format_diagnostic(request_id, exc, stage="finalize")
            log_event("ERROR", "control", "format.finalize.request.failed", "WPS 排版完成请求失败", {"request_id": request_id, "stage": "format_finalize", "operation_id_short": operation_id[:12], "duration_ms": int((time.monotonic() - started_at) * 1000), "error_type": type(exc).__name__, "error_code": _error_code(exc)})
            raise
        log_event("INFO", "control", "format.finalize.request.completed", "WPS 排版完成请求完成", {"request_id": request_id, "stage": "format_finalize", "operation_id_short": operation_id[:12], "duration_ms": int((time.monotonic() - started_at) * 1000)})
        return {"operation_id": operation_id, "state": "finalized"}
    if path == "/v1/format/rollback":
        operation_id = str(body.get("operation_id", ""))
        started_at = time.monotonic()
        log_event("WARNING", "control", "format.rollback.request.start", "开始处理 WPS 排版回滚请求", {"request_id": request_id, "stage": "format_rollback", "operation_id_short": operation_id[:12]})
        try:
            existing = self.transactions.get(operation_id, request_id)
            if existing.command in {"apply", "paper_apply"}:
                self._require_apply_operation(request_id, operation_id)
            self.transactions.rollback(
                operation_id,
                request_id=request_id,
                preserve_conversion=bool(body.get("preserve_conversion")),
            )
        except Exception as exc:
            self._capture_format_diagnostic(request_id, exc, stage="rollback")
            log_event("ERROR", "control", "format.rollback.request.failed", "WPS 排版回滚请求失败", {"request_id": request_id, "stage": "format_rollback", "operation_id_short": operation_id[:12], "duration_ms": int((time.monotonic() - started_at) * 1000), "error_type": type(exc).__name__, "error_code": _error_code(exc)})
            raise
        log_event("WARNING", "control", "format.rollback.request.completed", "WPS 排版回滚请求完成", {"request_id": request_id, "stage": "format_rollback", "operation_id_short": operation_id[:12], "duration_ms": int((time.monotonic() - started_at) * 1000)})
        return {"operation_id": operation_id, "state": "rolled_back"}
    if path == "/v1/log":
        entries = body.get("entries", [body])
        if (not isinstance(entries, list) or not 1 <= len(entries) <= NATIVE_LOG_BATCH_LIMIT
                or not all(isinstance(entry, dict) for entry in entries)):
            raise DocumentTransactionError("WPS_CONTROL_JSON_OBJECT_REQUIRED")
        for entry in entries:
            details = _safe_log_details(entry.get("details"))
            if entry.get("event") == "format.native.checkpoint" and details.get("host_phase") == "preflight":
                self.observe_preflight(request_id, details)
            log_event(
                str(entry.get("level", "INFO")),
                str(entry.get("component", "host")),
                str(entry.get("event", "runtime.event")),
                str(entry.get("message", "")),
                details,
            )
        return {"status": "logged"}
    raise DocumentTransactionError("WPS_CONTROL_ROUTE_NOT_FOUND")
