"""Translate stable WPS failures into safe, action-oriented user messages."""

from __future__ import annotations

import re

from docxtool.wps_server.validation import WpsValidationError

from .public_api import PublicApiError


_ERROR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,127}$")

_MESSAGES = {
    "WPS_MACHINE_RUNTIME_REQUIRED": "本地机器运行服务未就绪，请重新启动 WPS一键排版工具。",
    "WPS_LOCAL_FORMAT_PREPARATION_REJECTED": "本地排版配置准备失败，请检查设置后重试。",
    "WPS_MACHINE_STATUS_INVALID": "机器码运行状态异常，请重启本地服务。",
    "WPS_MACHINE_ID_UNAVAILABLE": "无法读取本机设备标识，暂时无法启动 WPS 服务。",
    "WPS_DEVICE_MACHINE_CODE_MISMATCH": "设备身份校验失败，请更新客户端后重试。",
    "RATE_LIMITED": "请求过于频繁，请稍后再试。",
    "INTERNAL_ERROR": "服务器处理异常，请稍后重试。",
    "WPS_PUBLIC_SERVER_UNAVAILABLE": "无法连接服务器，请检查网络后重试。",
    "WPS_PUBLIC_CLIENT_BLOCKED": "客户端请求被访问规则拦截，请更新客户端或联系管理员。",
    "WPS_PUBLIC_RESPONSE_INVALID": "服务器响应异常，请稍后重试。",
    "WPS_RELAY_RESPONSE_INVALID": "服务器返回的识别结果异常，请稍后重试。",
    "WPS_RELAY_SERIALIZATION_FAILED": "识别结果无法处理，原文档未被修改。",
    "WPS_RELAY_TOO_LARGE": "识别结果超过服务器大小限制，原文档未被修改。",
    "WPS_RELAY_RATE_LIMITED": "请求过于频繁，请稍后再试。",
    "WPS_PUBLIC_REQUEST_ID_MISMATCH": "服务器响应校验失败，请重试。",
    "WPS_PUBLIC_API_BASE_URL_INVALID": "客户端公网服务地址配置无效，请更新或重新安装客户端。",
    "WPS_CLIENT_CONFIG_INVALID": "客户端服务配置无效，请更新或重新安装客户端。",
    "WPS_SINGLE_INSTANCE_LISTEN_FAILED": (
        "已有 WPS一键排版工具后台程序正在运行。"
        "请从任务栏或系统托盘打开它；若没有窗口，请退出旧程序后重试。"
    ),
    "WPS_SINGLE_INSTANCE_STOP_FAILED": (
        "检测到旧的 WPS一键排版工具进程，但无法自动结束。"
        "请从任务栏或系统托盘退出旧程序后重试。"
    ),
    "WPS_SYSTEM_TRAY_UNAVAILABLE": "系统托盘不可用，无法启动 WPS一键排版工具后台程序。",
    "WPS_WEB_SERVER_PORT_IN_USE": (
        "检测到已有 WPS一键排版工具本地服务正在运行。请从系统托盘退出旧服务后重新启动；"
        "为保护当前任务，程序未自动结束它。"
    ),
    "WPS_WEB_SERVER_OLD_SERVICE_STOP_FAILED": "旧的 WPS一键排版工具本地服务停止失败，请从系统托盘退出后重试。",
    "WPS_DESKTOP_SERVICE_FAILED": "WPS一键排版工具后台服务启动失败，请退出旧程序后重试。",
    "WPS_DESKTOP_START_FAILED": "WPS一键排版工具启动失败，请退出后重新打开客户端。",
    "WPS_DESKTOP_SERVICE_STOP_TIMEOUT": "WPS一键排版工具后台服务停止超时，请退出客户端后重试。",
    "WPS_STARTUP_PREFERENCE_FAILED": "无法保存开机自启设置，请检查 Windows 权限后重试。",
    "WPS_STARTUP_PYTHONW_MISSING": "本机启动组件不完整，无法启用开机自启。",
    "WPS_APPDATA_MISSING": "无法访问 Windows 用户数据目录，请检查当前用户配置后重试。",
    "WPS_PACKAGE_JSON_INVALID": "客户端安装文件不完整或损坏，请重新安装 WPS一键排版工具。",
    "WPS_APP_FILES_MISSING": "客户端安装文件不完整或损坏，请重新安装 WPS一键排版工具。",
    "WPSJS_VERSION_NOT_PINNED": "客户端组件版本异常，请更新或重新安装客户端。",
    "WPSJS_RPC_VERSION_NOT_PINNED": "客户端组件版本异常，请更新或重新安装客户端。",
    "WPS_PUBLISH_XML_INVALID": "无法更新 WPS 加载项注册，请关闭 WPS 后重试。",
    "WPS_PUBLISH_XML_SCHEMA_INVALID": "WPS 加载项注册信息异常，请关闭 WPS 后重试。",
    "WPS_UNPUBLISH_XML_INVALID": "无法更新 WPS 加载项注册，请关闭 WPS 后重试。",
    "WPS_UNPUBLISH_XML_SCHEMA_INVALID": "WPS 加载项注册信息异常，请关闭 WPS 后重试。",
    "WPS_UNPUBLISH_WRITE_FAILED": "无法写入 WPS 加载项注册，请检查权限后重试。",
}


def error_code_for(exc: BaseException) -> str:
    """Return a stable error code when an exception exposes one."""
    code = getattr(exc, "code", "")
    if isinstance(code, str) and _ERROR_CODE_RE.fullmatch(code):
        return code
    text = str(exc).strip()
    prefix = text.split(":", 1)[0]
    return prefix if _ERROR_CODE_RE.fullmatch(prefix) else ""


def _compact_message(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:160]


def user_message_for_error(exc: BaseException) -> str:
    """Return a machine-only WPS message, without account/session semantics."""
    code = error_code_for(exc)
    if code in _MESSAGES:
        return _MESSAGES[code]
    if isinstance(exc, WpsValidationError):
        return _compact_message(exc.message) or "输入内容不符合要求，请检查后重试。"
    if isinstance(exc, PublicApiError):
        if exc.status >= 500:
            return _MESSAGES["INTERNAL_ERROR"]
        return "服务器返回了无法识别的错误，请稍后重试。"
    if isinstance(exc, ValueError):
        return "输入内容不符合要求，请检查后重试。"
    return "客户端出现异常，请退出 WPS一键排版工具后重试。"
