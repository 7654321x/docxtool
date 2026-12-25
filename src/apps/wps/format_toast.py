"""Non-activating, window-bound feedback for a confirmed WPS Ribbon format."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import PureWindowsPath
import sys
from threading import Thread
from time import monotonic

from PySide2.QtCore import QObject, QRectF, Qt, QTimer, Signal, Slot
from PySide2.QtGui import QColor, QFont, QPainter, QPen
from PySide2.QtWidgets import QWidget

from .control.logging_adapter import log_event


def _placement(client, size):
    # Both rectangles come from the same Windows coordinate space. Do not
    # scale virtual-screen origins (including negative monitor coordinates).
    x, y, width, height = client
    w, h = size
    return x + (width - w) // 2, y + round(height * .42 - h / 2)


class _WriterWindow:
    """Read only the active WPS root; move only our own Qt window."""

    def __init__(self):
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.user.GetAncestor.restype = wintypes.HWND

    def bind(self, handle):
        if handle:
            # The scope dialog may still own focus on the first signal.
            # Bind once, but never show until place() confirms foreground.
            return self.user.GetAncestor(wintypes.HWND(handle), 2) or 0
        foreground = self.user.GetForegroundWindow()
        if not foreground:
            return 0
        # Older hosts may not return ActiveWindow.Hwnd. Never guess with
        # screen 0, enumerate documents, or attach to an unrelated app.
        pid = wintypes.DWORD()
        self.user.GetWindowThreadProcessId(wintypes.HWND(foreground), ctypes.byref(pid))
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        process = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not process:
            return 0
        try:
            path = ctypes.create_unicode_buffer(32768)
            length = wintypes.DWORD(len(path))
            if kernel.QueryFullProcessImageNameW(wintypes.HANDLE(process), 0, path, ctypes.byref(length)):
                if PureWindowsPath(path.value).name.casefold() == "wps.exe":
                    return foreground
        finally:
            kernel.CloseHandle(wintypes.HANDLE(process))
        return 0

    def foreground(self, owner):
        target = wintypes.HWND(owner)
        return (owner == self.user.GetForegroundWindow() and not self.user.IsIconic(target)
                and bool(self.user.IsWindowVisible(target)))

    def repaint(self, owner, handle):
        target = wintypes.HWND(handle)
        user = self.user
        if (not self.foreground(owner) or user.GetAncestor(target, 2) != owner
                or not user.IsWindowVisible(target)):
            return False
        # INVALIDATE | ALLCHILDREN | UPDATENOW. Win32 delivers necessary
        # native paint messages before returning. It does not certify pixels.
        return bool(user.RedrawWindow(target, None, None, 0x0181)) and self.foreground(owner)

    def place(self, owner, widget):
        user = self.user
        target = wintypes.HWND(owner)
        if not self.foreground(owner):
            return False
        client, origin, popup = wintypes.RECT(), wintypes.POINT(), wintypes.RECT()
        hwnd = wintypes.HWND(int(widget.winId()))
        # Qt 5 on Windows can omit WS_EX_NOACTIVATE despite the Qt flag.
        # Touch only the helper's own popup, never the WPS window.
        extra = user.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
        passive = 0x08000000 | 0x20  # WS_EX_NOACTIVATE | WS_EX_TRANSPARENT
        if extra & passive != passive:
            user.SetWindowLongW(hwnd, -20, extra | passive)
            if user.GetWindowLongW(hwnd, -20) & passive != passive:
                raise ctypes.WinError(ctypes.get_last_error())
        if not (user.GetClientRect(target, ctypes.byref(client)) and user.ClientToScreen(target, ctypes.byref(origin))
                and user.GetWindowRect(hwnd, ctypes.byref(popup))):
            return False
        width, height = popup.right - popup.left, popup.bottom - popup.top
        if client.right < width or client.bottom < height:
            return False
        x, y = _placement((origin.x, origin.y, client.right, client.bottom), (width, height))
        if (x, y) != (popup.left, popup.top):
            # NOSIZE | NOZORDER | NOACTIVATE. Use the measured popup size,
            # not logical Qt pixels, also after a per-monitor DPI change.
            if not user.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0015):
                raise ctypes.WinError(ctypes.get_last_error())
        return True


class _Bubble(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(15)
        font.setWeight(QFont.Medium)
        self.setFont(font)
        self.set_phase("running")

    def set_phase(self, phase):
        self.phase = phase
        self.done = phase == "done"
        self.label = {"running": "正在排版…", "refreshing": "格式已应用，刷新中…", "done": "排版完成"}[phase]
        self.setFixedSize(198 if phase == "refreshing" else 134, 44)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(24, 35, 44, 205))
        painter.drawRoundedRect(QRectF(self.rect()), 13, 13)
        painter.setPen(QPen(QColor("#9EF1D7" if self.done else "#FFFFFF"), 2, Qt.SolidLine, Qt.RoundCap))
        if self.done:
            painter.drawLine(25, 22, 30, 27)
            painter.drawLine(30, 27, 39, 17)
        else:
            painter.drawArc(20, 15, 14, 14, -int(monotonic() * 300 % 360) * 16, 255 * 16)
        painter.setPen(Qt.white)
        left = 48 if self.done else 43
        painter.drawText(left, 0, self.width() - left, 44, Qt.AlignLeft | Qt.AlignVCenter, self.label)
        painter.end()


class FormatToast(QObject):
    """Queued from HTTP workers, displayed only on the existing Qt UI thread."""

    posted = Signal(object)
    repainted = Signal(object)
    DONE_SECONDS = 1.35
    PAINT_TIMEOUT = 5  # Liveness only, never an acknowledgement of paint.
    # A disconnected host cannot send a terminal receipt. Renew the lease
    # on every state update for the same command; never infer success.
    LEASE_SECONDS = 120

    def __init__(self, parent=None, *, window=None, clock=monotonic):
        super().__init__(parent)
        self.window = window
        self.clock = clock
        self.bubble = None
        self.key = None
        self.latest = (0, 0)
        self.issued_paint = None
        self.paint_job = None
        self.timer = QTimer(self)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self.refresh)
        self.posted.connect(self.receive, Qt.QueuedConnection)
        self.repainted.connect(self._paint_finished, Qt.QueuedConnection)

    def dismiss(self):
        self.timer.stop()
        self.key = None
        self.issued_paint = None
        if self.bubble:
            self.bubble.hide()

    def _failed(self, exc):
        self.dismiss()
        log_event("WARNING", "launcher", "launcher.format_toast.failed", "排版提示不可用，不影响排版",
                  {"error_type": type(exc).__name__, "stage": "desktop_feedback"})

    @Slot(object)
    def receive(self, event):
        generation, revision, status, request, handle = event
        if (generation, revision) <= self.latest:
            return
        self.latest = (generation, revision)
        if status == "reset":
            self.dismiss()
            return
        key = (generation, request)
        try:
            if status == "pulse":
                if key == self.key and self.bubble.phase == "running":
                    self.deadline = self.clock() + self.LEASE_SECONDS
                return
            if status == "running":
                self.deadline = self.clock() + self.LEASE_SECONDS
                self.dismiss()
                if self.window is None:
                    if sys.platform != "win32":
                        return
                    self.window = _WriterWindow()
                self.owner = self.window.bind(handle)
                if not self.owner:
                    log_event("DEBUG", "launcher", "launcher.format_toast.unbound",
                              "前台窗口与排版请求未绑定，跳过提示", {"request_id": request})
                    return
                self.key = key
                if self.bubble is None:
                    self.bubble = _Bubble()
                self.bubble.set_phase("running")
            elif key != self.key:
                return
            elif status == "repaint":
                # A duplicate terminal publication cannot renew the deadline
                # or replace the token of an in-flight paint.
                if self.bubble.phase != "running":
                    return
                self.paint_requested_at = self.clock()
                self.issued_paint = (key, revision, handle)
                self.deadline = self.paint_requested_at + self.PAINT_TIMEOUT
                if self.paint_job is not None:
                    self._skip_paint("paint_worker_busy", "前一窗口的重绘调用仍未返回，本次不重复调用")
                    return
                self.bubble.set_phase("refreshing")
            else:
                self.dismiss()
                return
            self.timer.start()
            self.refresh()
            if self.key and self.bubble.isVisible():
                self._log_shown(request, self.bubble.phase)
        except Exception as exc:
            self._failed(exc)

    @staticmethod
    def _log_shown(request, stage):
        log_event("DEBUG", "launcher", "launcher.format_toast.shown", "已显示本机排版提示",
                  {"request_id": request, "stage": stage})

    def _skip_paint(self, stage, message, level="DEBUG"):
        log_event(level, "launcher", "launcher.format_toast.repaint", message, {
            "request_id": self.key[1], "stage": stage,
            "duration_ms": round(1000 * (self.clock() - self.paint_requested_at), 1),
        })
        self.dismiss()

    def _start_paint(self):
        token, owner = self.issued_paint, self.owner
        self.paint_job = token
        window, done = self.window, self.repainted.emit

        def repaint():
            started = monotonic()
            try:
                processed, error = window.repaint(owner, token[2]), ""
            except Exception as exc:
                processed, error = False, type(exc).__name__
            done((token, processed, error, round(1000 * (monotonic() - started), 1)))

        # Only one native call may be in flight across requests. Never
        # block Qt or the bridge on another process's window thread.
        worker = Thread(target=repaint, name="wps-format-repaint", daemon=True)
        try:
            worker.start()
        except RuntimeError:
            self.paint_job = None
            raise
        log_event("DEBUG", "launcher", "launcher.format_toast.repaint", "已向排版目标窗口发起重绘检查",
                  {"request_id": token[0][1], "stage": "paint_requested"})

    @Slot(object)
    def _paint_finished(self, event):
        token, processed, error, elapsed = event
        if token != self.paint_job:
            return
        self.paint_job = None
        if token != self.issued_paint or self.key != token[0]:
            log_event("DEBUG", "launcher", "launcher.format_toast.repaint", "先前窗口的重绘已返回，不再更新提示",
                      {"request_id": token[0][1], "stage": "paint_late_return", "duration_ms": elapsed,
                       "error_type": error})
            return
        request = self.key[1]
        try:
            if not self.window.foreground(self.owner):
                self._skip_paint("paint_not_foreground", "目标窗口已离开前台，结束本次刷新提示")
                return
            if self.clock() >= self.deadline:
                self._skip_paint("paint_timeout", "格式已应用，目标窗口的重绘确认超过时限", "WARNING")
                return
            self.issued_paint = None
            painted = bool(processed)
            log_event("DEBUG" if painted else "WARNING", "launcher", "launcher.format_toast.repaint",
                      "目标窗口已处理绘制消息" if painted else "格式已应用，未能确认目标窗口处理绘制消息",
                      {"request_id": request, "stage": "paint_messages_processed" if painted else "paint_unconfirmed",
                       "duration_ms": elapsed, "error_type": error})
            if not painted:
                self.dismiss()
                return
            self.bubble.set_phase("done")
            self.deadline = self.clock() + self.DONE_SECONDS
            self.refresh()
            if self.key and self.bubble.isVisible():
                self._log_shown(request, "done")
        except Exception as exc:
            self._failed(exc)

    @Slot()
    def refresh(self):
        if self.key is None:
            return
        try:
            if self.issued_paint and not self.window.foreground(self.owner):
                self._skip_paint("paint_not_foreground", "目标窗口已离开前台，结束本次刷新提示")
                return
            if self.clock() >= self.deadline:
                if self.issued_paint:
                    self._skip_paint("paint_timeout", "格式已应用，目标窗口的原生重绘尚未返回", "WARNING")
                    return
                self.dismiss()
                return
            if self.window.place(self.owner, self.bubble):
                if self.issued_paint and self.paint_job is None:
                    self._start_paint()
                self.bubble.update()
                if not self.bubble.isVisible():
                    self.bubble.show()
            elif self.issued_paint:
                self._skip_paint("paint_target_unavailable", "无法定位原排版窗口，跳过本次刷新提示")
            elif self.bubble.done:
                self.dismiss()
            else:
                self.bubble.hide()
        except Exception as exc:
            self._failed(exc)
