"""WPS 客户端启动时的服务端版本检查。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from packaging.version import Version

from docxtool.version import package_version
from docxtool.wps_server.config import WPS_CLIENT_DOWNLOAD_PAGE

from .control.logging_adapter import log_event, log_failure_diagnostics
from .public_api import PublicApiError


@dataclass(frozen=True)
class UpdateInfo:
    """描述一次版本比较结果及受控的客户端下载页。"""

    current_version: str
    latest_version: str
    update_available: bool
    download_page: str


def _log_version_check_failure(stage: str, error: Exception) -> None:
    log_failure_diagnostics(
        "launcher",
        "launcher.version_check.failed",
        error,
        {"stage": stage, "error_code": "WPS_VERSION_CHECK_FAILED"},
    )
    log_event(
        "WARNING",
        "launcher",
        "launcher.version_check.failed",
        "WPS 启动版本检查未完成，继续启动当前版本",
        {"stage": stage, "error_code": "WPS_VERSION_CHECK_FAILED", "error_type": type(error).__name__},
    )


def check_for_update(api: Any, *, current_version: str | None = None) -> UpdateInfo | None:
    """查询公开版本接口并返回比较结果；失败时返回 ``None``。"""
    try:
        current = package_version() if current_version is None else current_version
    except Exception as exc:
        _log_version_check_failure("current_version", exc)
        return None

    # The public API owner records transport and HTTP failures. Avoid emitting
    # a duplicate event here when that request boundary already has evidence.
    try:
        data = api.client_version()
    except PublicApiError:
        return None
    except Exception as exc:
        _log_version_check_failure("request", exc)
        return None

    try:
        if not isinstance(data, dict):
            raise ValueError("WPS_CLIENT_VERSION_RESPONSE_INVALID")

        latest = data.get("latest_version")
        download_page = data.get("download_page")
        if not isinstance(latest, str) or not latest.strip():
            raise ValueError("WPS_CLIENT_VERSION_INVALID")
        if download_page != WPS_CLIENT_DOWNLOAD_PAGE:
            raise ValueError("WPS_CLIENT_DOWNLOAD_PAGE_INVALID")

        current_value = str(current).strip()
        latest_value = latest.strip()
        update_available = Version(latest_value) > Version(current_value)
    except Exception as exc:
        _log_version_check_failure("server_response", exc)
        return None

    return UpdateInfo(
        current_version=current_value,
        latest_version=latest_value,
        update_available=update_available,
        download_page=download_page,
    )


__all__ = ["UpdateInfo", "check_for_update"]
