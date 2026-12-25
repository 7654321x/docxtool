"""Canonical WPS HostBridge request routing.

State, auth and transaction ownership remain with WpsControlApplication.
"""

from __future__ import annotations

import time
from typing import Any, Dict

from docxtool.wps_server.diagnostic_contract import VERSION
from docxtool.document.configuration.wps_profile import execution_profile


def _format_event(application, body, state):
    """Only a claimed interactive Word command can own a desktop toast.

    Terminal host state does not carry the command source. Always use the
    original authorization, not a last_request snapshot or a status string.
    """
    active = state.get("active_request")
    if not isinstance(active, dict) or active.get("command") != "apply":
        return None
    request_id = active.get("request_id")
    pending = application._authorized_requests.get(request_id) if isinstance(request_id, str) else None
    if (not pending or pending.get("source") != "ribbon" or pending.get("command") != "apply"
            or pending.get("host_generation") != body.get("host_generation")):
        return None
    status = active.get("request_status")
    if status == "CLAIMED":
        if "toast_window" in pending:
            return ("pulse", request_id, 0)
        handle = body.get("format_window")
        pending["toast_window"] = handle if type(handle) is int and 0 < handle <= 0xffffffff else 0
        return ("running", request_id, pending["toast_window"])
    if status in ("PASS", "FAIL", "CANCELLED", "UNKNOWN"):
        handle = body.get("format_repaint")
        repaint = (status == "PASS" and state.get("status") == "PASS" and state.get("stage") == "completed"
                   and pending.get("native_applied") is True and type(handle) is int
                   and handle > 0 and handle == pending.get("toast_window"))
        return ("repaint", request_id, handle) if repaint else ("hide", request_id, 0)
    return None


def _notify_format(application, event, result, log_event):
    notify = getattr(application.host_bridge, "on_format_feedback", None)
    if event is None or notify is None:
        return
    try:
        notify((result["host_generation"], result["state_revision"], *event))
    except Exception as exc:
        # Optional UI feedback must not change the receipt or trigger retries.
        log_event("WARNING", "bridge", "bridge.format_feedback.failed", "排版提示未送达，不影响排版", {
            "request_id": event[1], "error_type": type(exc).__name__, "stage": event[0],
        })


def dispatch_bridge_request(
    self,
    path: str,
    body: Dict[str, Any],
    request_id: str = "",
    compat=None,
) -> Dict[str, Any]:
    # Keep the patchable legacy server namespace as dependency owner.
    # No module import back to server is needed, so routes remain acyclic.
    DocumentTransactionError = compat.DocumentTransactionError
    HostBridgeError = compat.HostBridgeError
    _error_code = compat._error_code
    log_event = compat.log_event
    normalize_letterhead_request = compat.normalize_letterhead_request
    if path == "/v1/bridge/host/register":
        with self._authorization_lock:
            result = self.host_bridge.register_host(body.get("host_context_id"))
            if self.native_letterhead.generation != result["host_generation"]:
                self.native_letterhead.close()
            host_version = body.get("wps_version")
            self._host_version = host_version if isinstance(host_version, str) and VERSION.fullmatch(host_version) else ""
            displaced = result.get("displaced_command")
            if result["replaced"]:
                _notify_format(self, ("reset", "", 0), result, log_event)
            if isinstance(displaced, dict) and displaced.get("request_id"):
                displaced_id = str(displaced["request_id"])
                compat.discard_native_snapshot(self, displaced_id)
                delivered = bool(displaced.get("delivered"))
                if delivered:
                    try:
                        recovery = self.transactions.rollback_request_if_uncommitted(displaced_id)
                    except Exception as exc:
                        recovery = "recovery_required"
                        log_event(
                            "ERROR", "transaction", "transaction.host_replaced.cleanup.failed",
                            "Host 更换后未提交事务回滚失败，保留恢复现场",
                            {
                                "request_id": displaced_id,
                                "error_code": _error_code(exc),
                                "error_type": type(exc).__name__,
                            },
                        )
                    if recovery == "recovery_required":
                        last_request = result.get("last_request")
                        if isinstance(last_request, dict):
                            last_request["error_code"] = "WPS_TRANSACTION_RECOVERY_REQUIRED"
                        log_event(
                            "ERROR", "transaction", "transaction.host_replaced.recovery_required",
                            "Host 断连时事务结果不确定，已阻止后续文档写入",
                            {"request_id": displaced_id,
                             "error_code": "WPS_TRANSACTION_RECOVERY_REQUIRED"},
                        )
                    elif recovery == "archived":
                        log_event("INFO", "transaction", "transaction.host_replaced.archived",
                                  "旧宿主前台排版已停止，保留原记录，不重放", {"request_id": displaced_id})
                    elif recovery == "rolled_back":
                        log_event(
                            "WARNING", "transaction", "transaction.host_replaced.rolled_back",
                            "Host 断连时尚未提交的文档事务已安全回滚",
                            {"request_id": displaced_id},
                        )
                    else:
                        log_event(
                            "WARNING", "transaction", "transaction.host_replaced.outcome_unknown",
                            "Host 断连时没有可核验的活动事务，保留请求结果不确定状态",
                            {"request_id": displaced_id},
                        )
                if displaced.get("command") in {"apply", "paper_apply"}:
                    pending = self._authorized_requests.pop(displaced_id, None)
                    if pending is not None:
                        terminal = result["last_request"]
                        diagnostic = {"not_found": "no_transaction", "archived": "recovery_required"}.get(recovery, recovery) if delivered else None
                        observed_recovery = {"recovery": diagnostic} if delivered else {}
                        self._queue_format_diagnostic(
                            {
                                "request_id": displaced_id,
                                "command": pending["command"],
                                "request_status": terminal["request_status"],
                                "error_code": terminal["error_code"],
                                "duration_ms": int((time.monotonic() - pending["started_at"]) * 1000),
                            },
                            pending, stage="host_replaced", **observed_recovery,
                        )
                    if pending is not None and not delivered:
                        report = getattr(self.machine_runtime, "report_format_result", None)
                        if callable(report):
                            try:
                                report({"request_id": displaced_id, "command": pending["command"],
                                        "request_status": "FAIL", "error_code": "WPS_HOST_CONTEXT_REPLACED",
                                        "duration_ms": int((time.monotonic() - pending["started_at"]) * 1000)})
                            except Exception as exc:
                                log_event("ERROR", "format", "format.result.queue.failed", "排版结果暂存失败",
                                          {"request_id": displaced_id, "error_type": type(exc).__name__,
                                           "error_code": "WPS_RESULT_QUEUE_FAILED"})
                    if pending is not None and delivered:
                        log_event(
                            "WARNING", "local", "local.format.host_replaced.outcome_unknown",
                            "已投递的排版请求未收到终态确认，不上报失败也不自动重放",
                            {"request_id": displaced_id, "error_code": "WPS_HOST_OUTCOME_UNKNOWN"},
                        )
                    elif pending is not None:
                        log_event(
                            "WARNING", "local", "local.format.host_replaced.not_delivered",
                            "排版命令尚未投递，已安全终止请求",
                            {"request_id": displaced_id, "error_code": "WPS_HOST_CONTEXT_REPLACED"},
                        )
            elif isinstance(result.get("last_request"), dict):
                last_request = result["last_request"]
                if last_request.get("request_status") == "UNKNOWN" and last_request.get("request_id"):
                    try:
                        recovery = self.transactions.rollback_request_if_uncommitted(
                            str(last_request["request_id"])
                        )
                    except Exception as exc:
                        recovery = "recovery_required"
                        log_event(
                            "ERROR", "transaction", "transaction.host_replaced.recheck.failed",
                            "重新连接时无法确认旧事务恢复状态，保留恢复现场",
                            {"request_id": str(last_request["request_id"]),
                             "error_code": _error_code(exc),
                             "error_type": type(exc).__name__},
                        )
                    if recovery == "recovery_required":
                        last_request["error_code"] = "WPS_TRANSACTION_RECOVERY_REQUIRED"
        log_event(
            "INFO",
            "bridge",
            (
                "bridge.host.replaced"
                if result["replaced"]
                else "bridge.host.registered"
            ),
            "WPS Host 通信上下文已注册",
            {
                "request_id": request_id,
                "host_generation": result["host_generation"],
                "state_revision": result["state_revision"],
                "replaced": result["replaced"],
            },
        )
        return result
    if path == "/v1/bridge/host/wait":
        result = self.host_bridge.wait_command(
            body.get("host_context_id"),
            body.get("host_generation"),
            body.get("timeout_seconds"),
        )
        command = result.get("command")
        if isinstance(command, dict):
            log_event(
                "INFO",
                "bridge",
                "bridge.command.delivered",
                "WPS Host 已领取通信桥命令",
                {
                    "request_id": str(command.get("request_id", "")),
                    "command": str(command.get("command", "")),
                    "command_sequence": int(
                        command.get("command_sequence", 0)
                    ),
                    "host_generation": int(
                        command.get("host_generation", 0)
                    ),
                    **(
                        {"profile_revision": command["paper_profile_revision"]}
                        if "paper_profile_revision" in command else {}
                    ),
                },
            )
        return result
    if path == "/v1/bridge/command":
        command_name = body.get("command")
        authorization = None
        letterhead_payload = None
        if command_name == "add_letterhead":
            normalized_letterhead = normalize_letterhead_request(
                body.get("letterhead")
            )
            letterhead_payload = {
                key: normalized_letterhead[key]
                for key in (
                    "mark_text",
                    "document_number",
                    "signer",
                    "separator_style",
                    "replace_existing",
                )
            }
        with self._authorization_lock:
            if body.get("host_context_id") is not None:
                self.host_bridge.validate_host(body.get("host_context_id"), body.get("host_generation"))
            self.host_bridge.ensure_command_available(body.get("host_generation"))
            command_format_config = body.get("format_config")
            if command_name == "add_letterhead":
                # The dialog provides only its confirmed fields. The host gets settings from Control.
                command_format_config = (self.format_profiles_active()["active_profile"]["format_config"]
                                         if self.machine_runtime is not None else None)
            if command_name == "sync_quick_styles" and isinstance(command_format_config, dict):
                command_format_config = execution_profile(command_format_config)
            if command_name in {"apply", "paper_apply"}:
                authorization = self._prepare_local_apply(
                    str(body.get("request_id", "")),
                    body.get("format_config")
                    if isinstance(body.get("format_config"), dict)
                    else None,
                    command=command_name,
                )
                log_event(
                    "INFO",
                    "local",
                    "local.format.prepared",
                    "WPS 本地排版配置已准备就绪",
                    {
                        "request_id": authorization["request_id"],
                        "config_version": authorization["config_version"],
                        "config_source": authorization["config_source"],
                        "profile_revision": authorization["profile_revision"],
                    },
                )
            try:
                host_authorization = None
                if authorization is not None:
                    host_authorization = {
                        "request_id": authorization["request_id"],
                        "config_version": authorization["config_version"],
                    }
                    self._authorized_requests[authorization["request_id"]] = {
                        "started_at": time.monotonic(),
                        "config_version": authorization["config_version"],
                        "format_config": authorization["format_config"],
                        "command": command_name,
                        "source": body.get("source", "taskpane"),
                        "host_generation": int(body.get("host_generation", 0)),
                        "state": "authorized",
                        "operation_id": "",
                        "wps_version": self._host_version,
                    }
                result = self.host_bridge.enqueue_command(
                    body.get("request_id"),
                    command_name,
                    body.get("pane_instance_id"),
                    body.get("host_generation"),
                    host_authorization,
                    (
                        body.get("format_scope")
                        if isinstance(body.get("format_scope"), dict)
                        else None
                    ),
                    letterhead_payload,
                    (
                        command_format_config
                        if isinstance(command_format_config, dict)
                        else None
                    ),
                    body.get("paper_template_id"),
                    body.get("source", "taskpane"),
                    body.get("document_path_hash"),
                    paper_profile_id=body.get("paper_profile_id"),
                    paper_profile_revision=body.get("paper_profile_revision"),
                )
            except HostBridgeError as exc:
                if authorization is not None:
                    self._authorized_requests.pop(authorization["request_id"], None)
                    log_event(
                        "WARNING", "local", "local.format.enqueue.failed",
                        "WPS 本地排版命令入槽失败",
                        {"request_id": authorization["request_id"], "error_code": _error_code(exc)},
                    )
                raise
        log_event(
            "INFO",
            "bridge",
            "bridge.command.enqueued",
            "WPS 命令已进入通信桥",
            {
                "request_id": result["request_id"],
                "command": str(body.get("command", "")),
                "command_sequence": result["command_sequence"],
                "host_generation": int(body.get("host_generation", 0)),
                "state_revision": result["state_revision"],
            },
        )
        return result
    if path == "/v1/bridge/state":
        state = body.get("state")
        with self._authorization_lock:
            self.host_bridge.validate_host(
                body.get("host_context_id"), body.get("host_generation")
            )
            event = _format_event(self, body, state) if isinstance(state, dict) else None
            if isinstance(state, dict):
                self._complete_local_request(state)
            result = self.host_bridge.publish_state(
                body.get("host_context_id"),
                body.get("host_generation"),
                state,
            )
        _notify_format(self, event, result, log_event)
        log_event(
            "INFO",
            "bridge",
            "bridge.state.published",
            "WPS Host 状态已发布到通信桥",
            {
                "request_id": request_id,
                "host_generation": result["host_generation"],
                "state_revision": result["state_revision"],
                "current_status": (
                    str(state.get("status", ""))
                    if isinstance(state, dict)
                    else ""
                ),
                "stage": (
                    str(state.get("stage", ""))
                    if isinstance(state, dict)
                    else ""
                ),
            },
        )
        return result
    if path == "/v1/bridge/state/wait":
        result = self.host_bridge.wait_state(
            body.get("after_revision"),
            body.get("host_generation"),
            body.get("timeout_seconds"),
        )
        result["machine"] = self.machine_summary()
        return result
    raise DocumentTransactionError("WPS_CONTROL_ROUTE_NOT_FOUND")
