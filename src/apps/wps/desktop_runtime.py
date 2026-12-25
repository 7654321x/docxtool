"""Qt desktop lifetime, tray menu, and single-instance routing."""

from __future__ import annotations

import csv
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import webbrowser

from PySide2.QtCore import QObject, Qt, Signal
from PySide2.QtNetwork import QLocalServer, QLocalSocket
from PySide2.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from . import windows_startup
from .format_toast import FormatToast
from .control.logging_adapter import log_event, log_failure_diagnostics
from docxtool.document.diagnostics.logging import failure_diagnostic_logged
from .ui_assets import app_icon, configure_high_dpi, show_machine_info
from .user_messages import error_code_for, user_message_for_error
from .version_check import UpdateInfo, check_for_update


INSTANCE_NAME = "DocxToolWps-5.2"
_FROZEN_EXECUTABLE_NAME = "docxtoolwps.exe"
_OLD_INSTANCE_STOP_TIMEOUT_SECONDS = 3
_STARTUP_NOTICE = "WPS一键排版工具已启动，如有正在运行的 WPS 窗口，请关闭后重新打开。"


def _version_label(version: str) -> str:
    """Return a display version with one leading ``v``."""
    value = str(version).strip()
    return value if value.lower().startswith("v") else f"v{value}"


def _show_startup_notice(update_info: UpdateInfo | None) -> None:
    """Show the single startup notice and optionally open the download page."""
    if update_info is None or not update_info.update_available:
        QMessageBox.information(None, "WPS一键排版工具", _STARTUP_NOTICE)
        return

    message = (
        f"{_STARTUP_NOTICE}\n\n"
        f"发现新版本 {_version_label(update_info.latest_version)}，"
        f"当前版本 {_version_label(update_info.current_version)}。"
    )
    message_box = QMessageBox(QMessageBox.Information, "WPS一键排版工具", message)
    close_button = message_box.addButton("关闭", QMessageBox.RejectRole)
    update_button = message_box.addButton("立即更新", QMessageBox.AcceptRole)
    message_box.setDefaultButton(close_button)
    message_box.exec_()
    if message_box.clickedButton() is update_button:
        webbrowser.open(update_info.download_page)


def ensure_application() -> QApplication:
    configure_high_dpi()
    application = QApplication.instance() or QApplication([])
    application.setWindowIcon(app_icon())
    application.setQuitOnLastWindowClosed(False)
    return application


def _is_frozen_wps_executable() -> bool:
    """Limit automatic process termination to the packaged WPS client."""
    return (
        bool(getattr(sys, "frozen", False))
        and sys.platform == "win32"
        and Path(sys.executable).name.casefold() == _FROZEN_EXECUTABLE_NAME
    )


def _other_frozen_wps_process_ids() -> list[int]:
    """Return older WPS一键排版工具 process IDs, excluding this PyInstaller chain."""
    if not _is_frozen_wps_executable():
        return []
    try:
        result = subprocess.run(
            [
                "tasklist",
                "/FI",
                f"IMAGENAME eq {Path(sys.executable).name}",
                "/FO",
                "CSV",
                "/NH",
            ],
            capture_output=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            text=True,
        )
    except OSError as exc:
        log_failure_diagnostics(
            "launcher",
            "launcher.desktop.process_list.failed",
            exc,
            {"stage": "tasklist"},
        )
        log_event(
            "WARNING",
            "launcher",
            "launcher.desktop.process_list.failed",
            "无法读取旧版 WPS 进程列表",
            {"stage": "tasklist", "error_type": type(exc).__name__},
        )
        return []
    if result.returncode != 0:
        log_event(
            "WARNING",
            "launcher",
            "launcher.desktop.process_list.failed",
            "旧版 WPS 进程列表命令未成功完成",
            {"stage": "tasklist", "return_code": result.returncode},
        )
        return []

    protected = {os.getpid(), os.getppid()}
    process_ids: list[int] = []
    for row in csv.reader(StringIO(result.stdout)):
        if len(row) < 2 or row[0].casefold() != Path(sys.executable).name.casefold():
            continue
        try:
            process_id = int(row[1])
        except ValueError:
            continue
        if process_id not in protected:
            process_ids.append(process_id)
    return sorted(set(process_ids))


def _running_single_instance() -> bool:
    """Return whether another process currently owns our local instance channel."""
    probe = QLocalSocket()
    probe.connectToServer(INSTANCE_NAME)
    connected = probe.waitForConnected(250)
    if connected:
        probe.disconnectFromServer()
    return connected


def _stop_previous_frozen_instance() -> None:
    """Force-stop a confirmed older packaged instance before a new one takes over."""
    process_ids = _other_frozen_wps_process_ids()
    if not process_ids:
        raise RuntimeError("WPS_SINGLE_INSTANCE_STOP_FAILED")
    log_event(
        "WARNING",
        "launcher",
        "launcher.desktop.previous_instance.detected",
        "检测到旧的 WPS一键排版工具实例，准备自动结束后重新启动",
        {"error_code": "WPS_SINGLE_INSTANCE_PREVIOUS", "instance_count": len(process_ids)},
    )
    stop_errors: list[str] = []
    for process_id in process_ids:
        try:
            result = subprocess.run(
                ["taskkill", "/PID", str(process_id), "/T", "/F"],
                capture_output=True,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                text=True,
            )
        except OSError as exc:
            stop_errors.append(type(exc).__name__)
            continue
        if result.returncode != 0:
            stop_errors.append("TASKKILL_FAILED")

    deadline = time.monotonic() + _OLD_INSTANCE_STOP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if not _running_single_instance():
            log_event(
                "INFO",
                "launcher",
                "launcher.desktop.previous_instance.stop.completed",
                "旧的 WPS一键排版工具实例已结束，继续启动新实例",
                {"instance_count": len(process_ids)},
            )
            return
        time.sleep(0.05)

    error = RuntimeError("WPS_SINGLE_INSTANCE_STOP_FAILED")
    log_event(
        "ERROR",
        "launcher",
        "launcher.desktop.previous_instance.stop.failed",
        "旧的 WPS一键排版工具实例自动结束失败",
        {
            "error_code": "WPS_SINGLE_INSTANCE_STOP_FAILED",
            "error_type": type(error).__name__,
            "instance_count": len(process_ids),
            "taskkill_error_count": len(stop_errors),
            "taskkill_error_types": ",".join(sorted(set(stop_errors))),
        },
    )
    raise error


class SingleInstance(QObject):
    show_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._read_messages)

    def acquire(self) -> bool:
        if _running_single_instance():
            if _is_frozen_wps_executable():
                _stop_previous_frozen_instance()
            else:
                probe = QLocalSocket()
                probe.connectToServer(INSTANCE_NAME)
                if probe.waitForConnected(300):
                    probe.write(b"show-settings")
                    probe.waitForBytesWritten(300)
                    probe.disconnectFromServer()
                return False
        QLocalServer.removeServer(INSTANCE_NAME)
        if not self._server.listen(INSTANCE_NAME):
            # A simultaneous launch may have acquired the channel after its
            # stale-instance cleanup. Leave that live instance alone.
            if _running_single_instance():
                return False
            raise RuntimeError("WPS_SINGLE_INSTANCE_LISTEN_FAILED")
        return True

    def _read_messages(self) -> None:
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            socket.waitForReadyRead(300)
            if bytes(socket.readAll()) == b"show-settings":
                self.show_requested.emit()
            socket.disconnectFromServer()

    def close(self) -> None:
        self._server.close()
        QLocalServer.removeServer(INSTANCE_NAME)


def show_startup_error(exc: BaseException) -> None:
    """Log and present a safe explanation for a desktop startup failure."""
    error_code = error_code_for(exc) or "WPS_DESKTOP_START_FAILED"
    if not failure_diagnostic_logged(exc):
        log_failure_diagnostics(
            "launcher",
            "launcher.desktop.startup.failed.diagnostic",
            exc,
            {"stage": "desktop_startup", "error_code": error_code},
        )
    log_event(
        "ERROR",
        "launcher",
        "launcher.desktop.startup.failed",
        "WPS一键排版工具启动失败",
        {"error_code": error_code, "error_type": type(exc).__name__},
    )
    QMessageBox.critical(None, "WPS一键排版工具", user_message_for_error(exc))


class DesktopController(QObject):
    service_failed = Signal(object)
    service_ready = Signal()
    version_check_finished = Signal(object)

    def __init__(self, *, application, machine_runtime, start_service, port: int, api=None) -> None:
        super().__init__()
        self._application = application
        self._machine_runtime = machine_runtime
        self._start_service = start_service
        self._port = port
        self._api = api
        self._stop = threading.Event()
        self._service_error = None
        self._service_failure_reported = False
        self._service_ready_notified = False
        self._startup_notice_shown = False
        self._version_check_thread = None
        self._settings_open = False
        self._format_toast = FormatToast(self)
        self._service_thread = threading.Thread(target=self._run_service, daemon=True)
        self.service_failed.connect(self._handle_service_failure)
        self.service_ready.connect(self._handle_service_ready, Qt.QueuedConnection)
        self.version_check_finished.connect(
            self._handle_version_check_finished, Qt.QueuedConnection
        )
        self._tray = QSystemTrayIcon(app_icon(), self)
        self._tray.setToolTip("WPS一键排版工具")
        menu = QMenu()
        settings_action = menu.addAction("本机设备信息")
        settings_action.triggered.connect(self.show_settings)
        menu.addSeparator()
        self._startup_action = menu.addAction("开机自启")
        self._startup_action.setCheckable(True)
        self._startup_action.setChecked(windows_startup.is_enabled())
        self._startup_action.toggled.connect(self._set_startup)
        menu.addSeparator()
        quit_action = menu.addAction("退出 WPS一键排版工具")
        quit_action.triggered.connect(application.quit)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._tray_activated)

    def start(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            raise RuntimeError("WPS_SYSTEM_TRAY_UNAVAILABLE")
        self._service_thread.start()
        self._tray.show()

    def _run_service(self) -> None:
        try:
            self._start_service(
                self._port,
                self._machine_runtime,
                stop_event=self._stop,
                on_ready=self.service_ready.emit,
                on_format_feedback=self._format_toast.posted.emit,
            )
        except BaseException as exc:
            self._service_error = exc
            self.service_failed.emit(exc)

    def _handle_service_ready(self) -> None:
        if self._service_failure_reported or self._service_ready_notified:
            return
        self._service_ready_notified = True
        log_event(
            "INFO",
            "launcher",
            "launcher.desktop.service.ready",
            "WPS一键排版工具服务已启动",
        )
        if self._api is None:
            self._show_startup_notice_once(None)
            return
        self._version_check_thread = threading.Thread(
            target=self._run_version_check,
            name="docxtool-wps-version-check",
            daemon=True,
        )
        self._version_check_thread.start()

    def _run_version_check(self) -> None:
        try:
            update_info = check_for_update(self._api)
        except Exception as exc:
            if not failure_diagnostic_logged(exc):
                log_failure_diagnostics(
                    "launcher",
                    "launcher.client_version.check.failed.diagnostic",
                    exc,
                    {"stage": "client_version_check"},
                )
            log_event(
                "WARNING",
                "launcher",
                "launcher.client_version.check.failed",
                "WPS 客户端版本检查失败",
                {"error_type": type(exc).__name__},
            )
            update_info = None
        if not self._stop.is_set():
            self.version_check_finished.emit(update_info)

    def _handle_version_check_finished(self, update_info: object) -> None:
        if self._service_failure_reported:
            return
        self._show_startup_notice_once(
            update_info if isinstance(update_info, UpdateInfo) else None
        )

    def _show_startup_notice_once(self, update_info: UpdateInfo | None) -> None:
        if self._startup_notice_shown:
            return
        self._startup_notice_shown = True
        _show_startup_notice(update_info)

    def _handle_service_failure(self, exc: BaseException) -> None:
        error_code = error_code_for(exc)
        if error_code not in {
            "WPS_WEB_SERVER_PORT_IN_USE",
            "WPS_WEB_SERVER_OLD_SERVICE_STOP_FAILED",
        }:
            error_code = "WPS_DESKTOP_SERVICE_FAILED"
        message = user_message_for_error(RuntimeError(error_code))
        if not failure_diagnostic_logged(exc):
            log_failure_diagnostics(
                "launcher",
                "launcher.desktop.service.failed.diagnostic",
                exc,
                {"stage": "desktop_service", "error_code": error_code},
            )
        log_event(
            "ERROR",
            "launcher",
            "launcher.desktop.service.failed",
            "WPS一键排版工具后台服务异常退出",
            {"error_code": error_code, "error_type": type(exc).__name__},
        )
        self._service_failure_reported = True
        QMessageBox.critical(None, "WPS一键排版工具", message)
        self._application.quit()

    @property
    def service_failure_reported(self) -> bool:
        return self._service_failure_reported

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.DoubleClick:
            self.show_settings()

    def show_settings(self) -> None:
        """Machine information is local and requires no account login."""
        if self._settings_open:
            return
        self._settings_open = True
        try:
            summary = self._machine_runtime.summary()
            show_machine_info(
                str(summary.get("machine_code") or ""),
                recorded=bool(summary.get("network_available")),
            )
        finally:
            self._settings_open = False

    def _set_startup(self, checked: bool) -> None:
        try:
            windows_startup.set_enabled(checked)
        except OSError as exc:
            if not failure_diagnostic_logged(exc):
                log_failure_diagnostics(
                    "launcher",
                    "launcher.startup.preference.failed.diagnostic",
                    exc,
                    {"stage": "startup_preference"},
                )
            self._startup_action.blockSignals(True)
            self._startup_action.setChecked(not checked)
            self._startup_action.blockSignals(False)
            QMessageBox.warning(
                None,
                "WPS一键排版工具",
                user_message_for_error(RuntimeError("WPS_STARTUP_PREFERENCE_FAILED")),
            )
            log_event(
                "WARNING",
                "launcher",
                "launcher.startup.preference.failed",
                "Windows 启动偏好保存失败",
                {"error_code": "WPS_STARTUP_PREFERENCE_FAILED", "error_type": type(exc).__name__},
            )

    def shutdown(self) -> None:
        self._format_toast.dismiss()
        self._tray.hide()
        self._stop.set()
        self._service_thread.join(timeout=8)
        if self._service_thread.is_alive():
            raise RuntimeError("WPS_DESKTOP_SERVICE_STOP_TIMEOUT")
        if self._service_error is not None:
            raise self._service_error
