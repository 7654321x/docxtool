"""Strict HTTPS JSON client for the WPS public machine-registration service.

Public calls provide version information, untrusted machine registration,
recognition relay, and untrusted task-result reporting. No account session,
Bearer, device-secret or legacy formatting authorization is used.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from docxtool.document.diagnostics.logging import log_event, log_failure_evidence
from docxtool.logging_evidence import failure_description
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from docxtool.version import package_version
from docxtool.wps_server.relay_contract import SUMMARY_CAPABILITY, SUMMARY_SCHEMA

API_PREFIX = "/wps-api/v1"
API_VERSION = "wps-api-v1"
DEFAULT_TIMEOUT_SECONDS = 8
CLIENT_USER_AGENT = f"WPSOneClickFormat/{package_version()}"
_API_LOGGER = logging.getLogger("docx_tool.wps.public_api")
_OPERATION_NAMES = {
    "/device/identify": "机器登记",
    "/recognition/relay": "识别中转",
    "/machine/format-result": "排版结果上报",
    "/machine/format-diagnostic": "排版故障诊断上报",
    "/client/version": "版本信息查询",
}


def _api_step(level: int, event: str, message: str, **fields) -> None:
    log_event(_API_LOGGER, level, event, message,
              module="wps", component="public_api", fields=fields)


class PublicApiError(RuntimeError):
    """A public-service failure with an explicit degradability decision.

    ``degradable`` is true only for transport failures, HTTP 429 and a server
    that answered with a well-formed temporary-failure envelope. A malformed or
    truncated response remains a protocol error, including at status 5xx. The
    machine-registration caller can separately allow local startup for 5xx.
    """

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 0,
        *,
        network: bool = False,
        degradable: bool = False,
    ) -> None:
        self.code = code
        self.message = message
        self.status = status
        self.network = network
        self.degradable = degradable
        super().__init__(code)


def _cloudflare_client_blocked(raw: bytes, status: int) -> bool:
    """Recognize Cloudflare's non-JSON browser-signature denial page."""
    return status == 403 and b"error code: 1010" in raw.lower()


def _config_path() -> Path:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return root / "client-config.json"


def _validate_public_api_base_url(base_url: str) -> str:
    if not isinstance(base_url, str):
        raise RuntimeError("WPS_PUBLIC_API_BASE_URL_INVALID")
    parsed = urlparse(base_url)
    is_loopback = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}
    try:
        _ = parsed.port
    except ValueError as exc:
        raise RuntimeError("WPS_PUBLIC_API_BASE_URL_INVALID") from exc
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or (parsed.scheme != "https" and not is_loopback)
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError("WPS_PUBLIC_API_BASE_URL_INVALID")
    return base_url.rstrip("/")


def configured_public_api_base_url() -> str:
    value = json.loads(_config_path().read_text(encoding="utf-8"))
    if not isinstance(value, dict) or set(value) != {"public_api_base_url"}:
        raise RuntimeError("WPS_CLIENT_CONFIG_INVALID")
    return _validate_public_api_base_url(value["public_api_base_url"])


class WpsPublicApi:
    def __init__(self, public_api_base_url: str = "", timeout: int = DEFAULT_TIMEOUT_SECONDS) -> None:
        self.public_api_base_url = (
            _validate_public_api_base_url(public_api_base_url)
            if public_api_base_url
            else configured_public_api_base_url()
        )
        self.timeout = timeout
        self.recognition_relay_schema = None

    def _request(self, method: str, path: str, payload=None) -> dict:
        operation = _OPERATION_NAMES.get(path, "其他公用服务请求")
        started = time.monotonic()
        _api_step(logging.DEBUG, "wps.public_api.request.start",
                  "开始 WPS 公网" + operation + "请求，已省略 URL、正文及请求头",
                  operation_kind=operation, timeout_seconds=self.timeout)
        body = None if payload is None else json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {
            "Accept": "application/json",
            # Cloudflare blocks the default Python-urllib signature before the
            # Pages Worker can process a request. Keep an explicit, stable
            # product identifier on every public WPS request instead.
            "User-Agent": CLIENT_USER_AGENT,
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            request = Request(self.public_api_base_url + API_PREFIX + path, data=body, headers=headers, method=method)
            response = urlopen(request, timeout=self.timeout)
            raw = response.read()
            status = int(response.status)
        except HTTPError as exc:
            raw = exc.read()
            status = int(exc.code)
            _api_step(logging.DEBUG, "wps.public_api.response.received",
                      "WPS 公网请求已收到 HTTP 非成功状态，继续按原协议解析响应",
                      operation_kind=operation, http_status=status,
                      duration_ms=int((time.monotonic() - started) * 1000))
        except (URLError, TimeoutError, OSError) as exc:
            log_failure_evidence(
                _API_LOGGER, "wps.public_api.transport.failed.diagnostic", exc,
                module="wps", component="public_api",
                fields={"stage": "transport", "operation_kind": operation,
                        "duration_ms": int((time.monotonic() - started) * 1000)},
            )
            _api_step(logging.ERROR, "wps.public_api.transport.failed",
                      "WPS 公网" + operation + "请求没有完成；" + failure_description(exc) +
                      "；请核对相邻 HTTP 现场记录", operation_kind=operation)
            raise PublicApiError(
                "WPS_PUBLIC_SERVER_UNAVAILABLE",
                "暂时无法连接 WPS 服务",
                network=True,
                degradable=True,
            ) from exc
        if _cloudflare_client_blocked(raw, status):
            _api_step(logging.ERROR, "wps.public_api.gateway.blocked",
                      "公网网关返回 HTTP 403 且响应包含访问规则拦截标识；请核对网关规则与客户端标识",
                      operation_kind=operation, http_status=status)
            raise PublicApiError(
                "WPS_PUBLIC_CLIENT_BLOCKED",
                "客户端请求被访问规则拦截，请更新客户端或联系管理员。",
                status,
            )
        try:
            envelope = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            # Protocol damage is never a temporary outage, whatever the status.
            log_failure_evidence(
                _API_LOGGER, "wps.public_api.response.decode.failed.diagnostic", exc,
                module="wps", component="public_api",
                fields={"stage": "response_decode", "operation_kind": operation,
                        "http_status": status},
            )
            _api_step(logging.ERROR, "wps.public_api.response.decode.failed",
                      "WPS 公网服务已返回响应，但 JSON 解码失败；" + failure_description(exc),
                      operation_kind=operation, http_status=status)
            raise PublicApiError("WPS_PUBLIC_RESPONSE_INVALID", "WPS 服务返回无效响应", status) from exc
        if not isinstance(envelope, dict) or envelope.get("api_version") != API_VERSION or not isinstance(envelope.get("ok"), bool):
            _api_step(logging.ERROR, "wps.public_api.response.schema.invalid",
                      "WPS 公网响应缺失预期协议版本或成功标志字段，不能按正常结果继续处理",
                      operation_kind=operation, http_status=status)
            raise PublicApiError("WPS_PUBLIC_RESPONSE_INVALID", "WPS 服务返回无效响应", status)
        if envelope["ok"] is not True:
            error = envelope.get("error")
            if not isinstance(error, dict) or not isinstance(error.get("code"), str) or not isinstance(error.get("message"), str):
                _api_step(logging.ERROR, "wps.public_api.response.error.invalid",
                          "WPS 公网服务返回了失败状态，但错误对象缺少协议必需字段",
                          operation_kind=operation, http_status=status)
                raise PublicApiError("WPS_PUBLIC_RESPONSE_INVALID", "WPS 服务返回无效错误", status)
            _api_step(logging.WARNING, "wps.public_api.response.business.failed",
                      "WPS 公网服务返回业务失败；请根据实际 HTTP 状态和安全诊断核实原因",
                      operation_kind=operation, http_status=status)
            raise PublicApiError(
                error["code"],
                error["message"],
                status,
                # Only an explicitly reported throttling or server-side failure
                # may degrade; 4xx client faults stay hard errors.
                degradable=status == 429 or status >= 500,
            )
        if status != 200:
            _api_step(logging.ERROR, "wps.public_api.response.status.invalid",
                      "WPS 公网响应含成功标志，但 HTTP 状态不是预期的 200",
                      operation_kind=operation, http_status=status)
            raise PublicApiError("WPS_PUBLIC_RESPONSE_INVALID", "WPS 服务返回无效响应", status)
        data = envelope.get("data")
        if not isinstance(data, dict):
            _api_step(logging.ERROR, "wps.public_api.response.data.invalid",
                      "WPS 公网成功响应未包含预期的数据对象",
                      operation_kind=operation, http_status=status)
            raise PublicApiError("WPS_PUBLIC_RESPONSE_INVALID", "WPS 服务返回无效数据", status)
        _api_step(logging.DEBUG, "wps.public_api.request.complete",
                  "WPS 公网" + operation + "请求及协议校验完成",
                  operation_kind=operation, http_status=status,
                  duration_ms=int((time.monotonic() - started) * 1000))
        return data

    def identify_machine(self, payload: dict) -> dict:
        """Register public machine metadata: no account/session credentials."""
        self.recognition_relay_schema = None
        data = self._request("POST", "/device/identify", payload)
        if (data.get("recorded") is True and data.get("machine_code") == payload.get("machine_code")
                and data.get(SUMMARY_CAPABILITY) == SUMMARY_SCHEMA):
            self.recognition_relay_schema = SUMMARY_SCHEMA
        return data

    def relay_recognition(self, payload: dict) -> dict:
        """Relay recognition data through the configured public service."""
        return self._request("POST", "/recognition/relay", payload)

    def report_machine_format(self, payload: dict) -> dict:
        return self._request("POST", "/machine/format-result", payload)

    def report_machine_diagnostic(self, payload: dict) -> dict:
        return self._request("POST", "/machine/format-diagnostic", payload)

    def client_version(self) -> dict:
        """Return the public WPS client version metadata."""
        return self._request("GET", "/client/version")
