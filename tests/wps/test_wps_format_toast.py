"""Local Ribbon feedback. Do not attach to, inspect, or open WPS."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from apps.wps.control.server import WpsControlApplication
from tests.wps.test_host_bridge import _MachineRuntime


def _bridge(tmp_path, source="ribbon", *, command="apply"):
    app = WpsControlApplication(tmp_path, "test-token", _MachineRuntime())
    events = []
    app.host_bridge.on_format_feedback = events.append
    ctx = {"host_context_id": "test-toast"}
    ctx["host_generation"] = app.dispatch_bridge("/v1/bridge/host/register", ctx)["host_generation"]

    def publish(active, **more):
        repaint = more.pop("repaint", 0)
        state = dict(host_ready=True, status="READY", active_request=active)
        state.update(more)
        return app.dispatch_bridge("/v1/bridge/state", {**ctx, "state": state, "format_window": 44,
                                                        "format_repaint": repaint})

    publish(None)
    req = {"command": command, "request_id": "ribbon-toast", "source": source}
    app.dispatch_bridge("/v1/bridge/command", {**ctx, **req, "pane_instance_id": "test-pane" if source != "ribbon" else "",
                                               "format_config": app.default_format_config()["format_config"]})
    app.host_bridge.wait_command(ctx["host_context_id"], ctx["host_generation"], 0)
    # Mirrors Host.contextDetails(): terminal results need not declare the source.
    req.pop("source")
    return app, req, events, publish


@pytest.mark.parametrize("status,receipt,repaint,expected", [
    ("PASS", True, 44, "repaint"), ("PASS", True, 0, "hide"), ("PASS", True, 43, "hide"),
    ("PASS", False, 44, "hide"), ("UNKNOWN", False, 44, "hide"),
    ("FAIL", False, 44, "hide"), ("CANCELLED", False, 44, "hide"),
])
def test_bridge_toast_requires_a_matching_applied_receipt(tmp_path, status, receipt, repaint, expected):
    app, req, events, publish = _bridge(tmp_path)
    claim = dict(req, request_status="CLAIMED")
    publish(claim)
    publish(claim, stage="format_prepare", status="RUNNING")
    assert [item[2:] for item in events] == [("running", "ribbon-toast", 44), ("pulse", "ribbon-toast", 0)]
    if receipt:
        app._authorized_requests[req["request_id"]]["native_applied"] = True
    end = dict(req, request_status=status, source="ribbon")
    publish(end, status=status, stage="completed", repaint=repaint)
    assert events[-1][2:] == (expected, "ribbon-toast", repaint if expected == "repaint" else 0)
    publish(None, last_request=end)
    assert len(events) == 3


@pytest.mark.parametrize("source,command", [("taskpane", "apply"), ("ribbon", "preview")])
def test_no_feedback_for_other_commands_or_surfaces(tmp_path, source, command):
    _, req, events, publish = _bridge(tmp_path, source, command=command)
    publish(dict(req, request_status="CLAIMED"))
    publish(dict(req, request_status="PASS"), status="PASS", stage="completed")
    assert events == []


def test_replacing_host_clears_toast_and_listener_fault_is_optional(tmp_path):
    app, req, events, publish = _bridge(tmp_path)
    publish(dict(req, request_status="CLAIMED"))
    app.dispatch_bridge("/v1/bridge/host/register", {"host_context_id": "new-host"})
    assert events[-1][2:] == ("reset", "", 0)
    app.host_bridge.on_format_feedback = lambda _event: (_ for _ in ()).throw(RuntimeError())
    assert app.dispatch_bridge("/v1/bridge/host/register", {"host_context_id": "third-host"})["replaced"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop add-in")
def test_real_qt_toast_offscreen():
    # A separate process forces the offscreen plugin even if the test runner
    # or another test has already created a QApplication.
    result = subprocess.run(
        [sys.executable, "-c", "import sys; sys.path.insert(0, 'src'); from tests.wps.test_wps_format_toast import _exercise_qt; _exercise_qt()"],
        cwd=Path(__file__).resolve().parents[2], env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def _exercise_qt():
    from threading import Event, Thread
    from PySide2.QtCore import QEventLoop, Qt, QTimer
    from PySide2.QtGui import QFontDatabase
    from PySide2.QtWidgets import QApplication
    from apps.wps import format_toast
    from apps.wps.format_toast import FormatToast, _placement

    logs = []
    format_toast.log_event = lambda level, component, event, message, details: logs.append((level, event, details))

    def stages(request):
        return [fields["stage"] for _, event, fields in logs
                if event == "launcher.format_toast.repaint" and fields.get("request_id") == request]

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)

    def wait_for_tick():
        loop = QEventLoop()
        QTimer.singleShot(140, loop.quit)
        loop.exec_()

    # The Qt 5 Windows offscreen plugin starts with an empty font database.
    fonts = Path(os.environ["WINDIR"]) / "Fonts" / "msyh.ttc"
    if fonts.exists():
        QFontDatabase.addApplicationFont(str(fonts))

    class Window:
        active = True
        owner = None
        started = Event()
        paint_release = Event()
        paint_ok = True

        def bind(self, handle):
            self.owner = handle
            return handle

        def foreground(self, owner):
            return self.active and owner == self.owner

        def place(self, owner, widget):
            assert widget.thread() == app.thread()
            return self.foreground(owner)

        def repaint(self, owner, handle):
            assert owner == handle
            self.started.set()
            assert self.paint_release.wait(3)
            return self.paint_ok

    window = Window()
    now = [0.0]
    ui = FormatToast(window=window, clock=lambda: now[0])
    worker = Thread(target=ui.posted.emit, args=((1, 1, "running", "A", 42),))
    worker.start()
    worker.join()
    assert ui.bubble is None
    app.processEvents()
    bubble = ui.bubble
    assert bubble.isVisible() and not bubble.done and ui.timer.isActive()
    assert bubble.testAttribute(Qt.WA_ShowWithoutActivating)
    assert bubble.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert bubble.windowFlags() & Qt.WindowDoesNotAcceptFocus
    assert bubble.windowFlags() & Qt.WindowTransparentForInput
    image = bubble.grab().toImage()
    assert image.pixelColor(0, 0).alpha() == 0 and 0 < image.pixelColor(12, 20).alpha() < 255
    if fonts.exists():
        assert any(image.pixelColor(x, y).red() > 200 for x in range(45, 108) for y in range(10, 33))
    for scale in (1, 1.25, 1.5, 2):
        size = (round(bubble.width() * scale), round(bubble.height() * scale))
        x, y = _placement((-1920, -240, 1600, 900), size)
        assert abs(x + size[0] / 2 - (-1120)) <= .5
        assert abs(y + size[1] / 2 - 138) <= .5
    window.active = False
    ui.refresh()
    assert not bubble.isVisible()
    window.active = True
    ui.refresh()
    assert bubble.isVisible()
    ui.receive((1, 2, "repaint", "A", 42))
    assert window.started.wait(1)
    assert bubble.phase == "refreshing" and bubble.label == "格式已应用，刷新中…"
    assert bubble.fontMetrics().horizontalAdvance(bubble.label) <= bubble.width() - 43
    now[0] = 3
    wait_for_tick()
    assert not bubble.done and bubble.isVisible()
    # Release native paint only now. The portal's whole completion hold
    # follows the acknowledgement, not the earlier business receipt.
    window.paint_release.set()
    wait_for_tick()
    assert bubble.done and bubble.isVisible()
    assert stages("A") == ["paint_requested", "paint_messages_processed"]
    assert bubble.phase == "done" and bubble.width() == 134
    assert ui.deadline == 3 + ui.DONE_SECONDS
    ui.receive((1, 3, "running", "B", 43))
    ui.receive((1, 2, "repaint", "A", 42))
    now[0] = 5
    wait_for_tick()
    assert bubble.isVisible() and not bubble.done
    ui.receive((1, 4, "hide", "B", 0))
    assert not bubble.isVisible() and not ui.timer.isActive()
    ui.receive((1, 5, "running", "C", 45))
    ui.receive((1, 6, "repaint", "C", 45))
    wait_for_tick()
    assert bubble.done
    now[0] += ui.DONE_SECONDS + .1
    wait_for_tick()
    assert not bubble.isVisible() and not ui.timer.isActive()
    ui.receive((1, 7, "running", "D", 46))
    now[0] += ui.LEASE_SECONDS - 1
    ui.receive((1, 8, "pulse", "D", 0))
    now[0] += 2
    ui.refresh()
    assert bubble.isVisible()
    now[0] += ui.LEASE_SECONDS
    ui.refresh()
    assert not bubble.isVisible()
    ui.receive((1, 9, "running", "E", 47))
    ui.receive((2, 10, "reset", "", 0))
    assert not bubble.isVisible()
    # Failed repaint, missing native acknowledgement, and stale success
    # from a prior generation never publish completion.
    window.paint_ok = False
    ui.receive((2, 11, "running", "F", 48))
    ui.receive((2, 12, "repaint", "F", 48))
    wait_for_tick()
    assert not bubble.done and not bubble.isVisible()
    window.paint_ok = True
    window.paint_release.clear()
    window.started.clear()
    ui.receive((2, 13, "running", "G", 49))
    ui.receive((2, 14, "repaint", "G", 49))
    assert window.started.wait(1)
    now[0] += ui.PAINT_TIMEOUT + .1
    wait_for_tick()
    assert not bubble.isVisible() and not bubble.done
    assert stages("G") == ["paint_requested", "paint_timeout"]
    timeout, = [details for level, _, details in logs if level == "WARNING" and details["stage"] == "paint_timeout"]
    assert timeout["request_id"] == "G" and timeout["duration_ms"] >= 5000
    ui.receive((3, 15, "running", "H", 50))
    window.paint_release.set()
    wait_for_tick()
    assert bubble.isVisible() and not bubble.done
    assert stages("G")[-1] == "paint_late_return"
    assert bubble.phase == "running"

    # A background/minimized target never acquires a later foreground window.
    window.started.clear()
    window.active = False
    ui.receive((3, 16, "repaint", "H", 50))
    assert not window.started.is_set() and not bubble.isVisible() and ui.key is None
    assert stages("H") == ["paint_not_foreground"]
    window.active = True
    ui.refresh()
    assert not bubble.isVisible()

    window.paint_release.clear()
    ui.receive((3, 17, "running", "I", 51))
    ui.receive((3, 18, "repaint", "I", 51))
    assert window.started.wait(1)
    token, deadline = ui.issued_paint, ui.deadline
    now[0] += 1
    ui.receive((3, 19, "pulse", "I", 0))
    ui.receive((3, 20, "repaint", "I", 51))
    assert ui.issued_paint == token and ui.deadline == deadline
    window.active = False
    ui.refresh()
    assert not bubble.isVisible() and stages("I") == ["paint_requested", "paint_not_foreground"]
    window.active = True
    ui.receive((3, 21, "running", "J", 52))
    ui.receive((3, 22, "repaint", "J", 52))
    assert not bubble.isVisible() and stages("J") == ["paint_worker_busy"]
    window.paint_release.set()
    wait_for_tick()
    assert not bubble.isVisible() and stages("I")[-1] == "paint_late_return"
    assert not any(k in fields for _, _, fields in logs for k in ("hwnd", "owner", "handle", "source_path"))
    ui.receive((3, 23, "running", "K", 53))
    ui.receive((3, 24, "repaint", "K", 53))
    wait_for_tick()
    assert bubble.done and bubble.isVisible()
    assert stages("K") == ["paint_requested", "paint_messages_processed"]
    ui.dismiss()


@pytest.mark.skipif(sys.platform != "win32", reason="Requires native Windows widget flags")
def test_windows_noactivate_and_negative_monitor_coordinates():
    # Create two *hidden* Qt windows. Only these handles are used; synthetic
    # foreground/visibility never reads or activates another application.
    result = subprocess.run(
        [sys.executable, "-c", "import sys; sys.path.insert(0, 'src'); from tests.wps.test_wps_format_toast import _exercise_hidden_windows; "
         "_exercise_hidden_windows()"],
        cwd=Path(__file__).resolve().parents[2], env={**os.environ, "QT_QPA_PLATFORM": "windows"},
        capture_output=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def _exercise_hidden_windows():
    import ctypes
    from ctypes import wintypes
    from PySide2.QtWidgets import QApplication, QWidget
    from PySide2.QtCore import Qt
    from apps.wps.format_toast import _WriterWindow, _Bubble

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    app = QApplication([])
    target = QWidget(None, Qt.FramelessWindowHint)
    target.setGeometry(42, 68, 940, 546)
    bubble, window = _Bubble(), _WriterWindow()
    api, owner = window.user, int(target.winId())
    hwnd = wintypes.HWND(int(bubble.winId()))

    class Synthetic:
        def GetForegroundWindow(self):
            return owner

        def IsWindowVisible(self, handle):
            return handle.value == owner

        def __getattr__(self, attr):
            return getattr(api, attr)

    window.user = Synthetic()
    assert window.bind(owner) == owner
    # A dialog may be foreground at claim; do not show above a different root.
    assert window.bind(hwnd.value) == hwnd.value
    assert not window.place(hwnd.value, bubble)
    origin = wintypes.POINT()
    client, box = wintypes.RECT(), wintypes.RECT()
    for x, y in ((42, 68), (-1560, -123), (77, 154)):
        handle = wintypes.HWND(owner)
        assert api.SetWindowPos(handle, None, x, y, 0, 0, 0x15)
        assert window.place(owner, bubble)
        assert api.GetClientRect(handle, ctypes.byref(client))
        origin.x = origin.y = 0
        assert api.ClientToScreen(handle, ctypes.byref(origin))
        assert api.GetWindowRect(hwnd, ctypes.byref(box))
        assert abs(origin.x + client.right / 2 - (box.left + box.right) / 2) <= .5
        assert abs(origin.y + client.bottom * .42 - (box.top + box.bottom) / 2) <= .5
        assert not api.IsWindowVisible(handle) and not api.IsWindowVisible(hwnd)
        assert api.GetWindowLongW(hwnd, -20) & 0x08000020 == 0x08000020
    assert app.activeWindow() is None

@pytest.mark.skipif(sys.platform != "win32", reason="Requires native Windows paint dispatch")
def test_redraw_waits_for_native_paint_dispatch():
    # A private offscreen test HWND, never WPS or another app.
    result = subprocess.run(
        [sys.executable, "-c", "import sys; sys.path.insert(0, 'src'); "
         "from tests.wps.test_wps_format_toast import _exercise_native_paint; _exercise_native_paint()"],
        cwd=Path(__file__).resolve().parents[2], env={**os.environ, "QT_QPA_PLATFORM": "windows"},
        capture_output=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def _exercise_native_paint():
    from ctypes import wintypes
    from threading import Thread

    from PySide2.QtCore import QTimer, Qt
    from PySide2.QtWidgets import QApplication, QWidget

    from apps.wps.format_toast import _WriterWindow

    app = QApplication([])
    order = []

    class Probe(QWidget):
        def nativeEvent(self, event_type, message):
            native = wintypes.MSG.from_address(int(message))
            if native.message == 0x000f:  # WM_PAINT
                order.append("wm_paint")
            return super().nativeEvent(event_type, message)

    target = Probe(None, Qt.Tool | Qt.FramelessWindowHint)
    target.setAttribute(Qt.WA_ShowWithoutActivating)
    target.resize(100, 100)
    win = _WriterWindow()
    api, owner = win.user, int(target.winId())
    hwnd = wintypes.HWND(owner)
    before = api.GetForegroundWindow()
    # A private offscreen native window, shown without activation. GDI
    # intentionally will not paint a hidden HWND.
    assert api.SetWindowPos(hwnd, None, -30000, -30000, 0, 0, 0x15)
    api.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
    assert api.IsWindowVisible(hwnd)
    assert api.GetForegroundWindow() == before

    class Synthetic:
        def GetForegroundWindow(self):
            return owner

        def __getattr__(self, attr):
            return getattr(api, attr)

    win.user = Synthetic()

    def repaint():
        order.append("requested")
        order.append(win.repaint(owner, owner))

    def run_repaint():
        order.clear()
        Thread(target=repaint, daemon=True).start()

    def finish():
        if any(item is True or item is False for item in order):
            app.quit()

    timer = QTimer()
    timer.timeout.connect(finish)
    timer.start(10)
    QTimer.singleShot(0, run_repaint)
    QTimer.singleShot(3000, app.quit)
    app.exec_()
    api.ShowWindow(hwnd, 0)
    request, returned = order.index("requested"), order.index(True)
    assert "wm_paint" in order[request + 1:returned], order
