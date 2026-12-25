"""Minimal Qt assets for the WPS desktop shell.

The retired login window used to own the application icon, the Windows
AppUserModelID and the high-DPI bootstrap. Those three concerns are all the
desktop shell still needs, so they live here instead of in a login module.
"""

from __future__ import annotations

import ctypes
from pathlib import Path
import sys

from PySide2.QtCore import Qt
from PySide2.QtGui import QIcon
from PySide2.QtWidgets import QApplication, QMessageBox

APPLICATION_USER_MODEL_ID = "DocxTool.WPS.5.2"
_app_user_model_id_configured = False


def resource_path(relative: str) -> Path:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return root / relative


def app_icon() -> QIcon:
    """Return the product icon; the shared asset keeps its window safe area."""
    return QIcon(str(resource_path("images/login-window.png")))


def configure_windows_application_identity() -> None:
    global _app_user_model_id_configured
    if sys.platform != "win32" or _app_user_model_id_configured:
        return
    result = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
        APPLICATION_USER_MODEL_ID
    )
    if result != 0:
        raise OSError(result, "WPS_APP_USER_MODEL_ID_FAILED")
    _app_user_model_id_configured = True


def configure_high_dpi() -> None:
    configure_windows_application_identity()
    if QApplication.instance() is not None:
        return
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)


def show_machine_info(machine_code: str, *, recorded: bool) -> None:
    """Show the local machine label and its honest registration state."""
    state = "已登记" if recorded else "登记待同步"
    box = QMessageBox(QMessageBox.Information, "WPS一键排版工具", "")
    box.setText("本机设备标识")
    box.setInformativeText(f"机器码：{machine_code}\n登记状态：{state}")
    box.setTextInteractionFlags(Qt.TextSelectableByMouse)
    box.exec_()


__all__ = [
    "APPLICATION_USER_MODEL_ID",
    "app_icon",
    "configure_high_dpi",
    "configure_windows_application_identity",
    "resource_path",
    "show_machine_info",
]
