"""Read-only admission and pre-open proof for the Windows test harness (not the Ribbon)."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess


MAX_INSTANCES = 5
_EMPTY_PROXY_BUILD = (12, 1, 0, 30321)
EMPTY_PROXY_PROOF = {
    "build": ".".join(map(str, _EMPTY_PROXY_BUILD)), "frame": "unique_hidden",
    "size": "1x1", "identity": "transient_view_and_document",
    "windows_error": "0x800A01A8", "application": "same",
}


class BackgroundBlocked(RuntimeError):
    pass


@contextmanager
def activation_slot(*, batch=False):
    """Use distinct session locks for the whole corpus and for COM activation."""
    import win32event
    name = r"Local\DocxTool_WpsAcceptanceBatch" if batch else r"Local\DocxTool_WpsAcceptanceActivation"
    mutex = win32event.CreateMutex(None, False, name)
    acquired = False
    try:
        wait = win32event.WaitForSingleObject(mutex, 0)
        acquired = wait in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED)
        if not acquired:
            raise BackgroundBlocked("background_activation_in_progress")
        yield
    finally:
        if acquired:
            win32event.ReleaseMutex(mutex)
        mutex.Close()


def _count_instances(pids):
    """A verified WPS automation launcher and its worker form one instance."""
    if len(pids) < MAX_INSTANCES:
        return len(pids)
    try:
        import win32com.client

        service = win32com.client.GetObject("winmgmts:")
        records = {int(proc.ProcessId): (int(proc.ParentProcessId), os.path.normcase(str(proc.ExecutablePath)),
                                         str(proc.CreationDate))
                   for proc in service.ExecQuery(
                       "SELECT ProcessId, ParentProcessId, ExecutablePath, CreationDate "
                       "FROM Win32_Process WHERE Name='wps.exe'")
                   if int(proc.ProcessId) in pids and proc.ExecutablePath and proc.CreationDate}
        count = len(pids)
        for pid, (parent, image, born) in records.items():
            if (parent in records and records[parent][0] not in pids and records[parent][1] == image
                    and records[parent][2] <= born and automation_tree({parent, pid}, records)):
                count -= 1
        return count
    except Exception:
        # Unknown processes still take one slot each; never grant capacity on a failed query.
        return len(pids)


def admission(pids):
    """Every unverified process counts as a possible Writer; no PID allowlist."""
    if not pids:
        return set()
    # The probe inspects OS process metadata only. Unknown/probe-unavailable is
    # not "safe helper": a new host then needs independent window evidence.
    script = Path(__file__).with_name("wps_background_helpers.ps1")
    helpers = set()
    try:
        reply = subprocess.run(
            [shutil.which("pwsh") or "powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script)],
            capture_output=True, timeout=15, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        data = json.loads(reply.stdout.decode("utf-8-sig").strip())
        if (isinstance(data, dict) and isinstance(data.get("helpers"), list)
                and all(type(pid) is int and pid > 0 for pid in data["helpers"])):
            helpers = set(data["helpers"]) & pids
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # Still count every possible Writer and require a direct witness.
    possible_writers = pids - helpers
    if _count_instances(possible_writers) >= MAX_INSTANCES:
        raise BackgroundBlocked("writer_instance_limit")
    return possible_writers


def _ole_window_owner(obj):
    """Query this object's optional IOleWindow only. Never use a focused window as a fallback."""
    import pythoncom
    import win32gui
    import win32process

    try:
        handle = int(obj._oleobj_.QueryInterface(pythoncom.IID_IOleWindow).GetWindow())
    except (AttributeError, TypeError, ValueError, pythoncom.com_error):
        return None
    if not handle or not win32gui.IsWindow(handle):
        return None
    return handle, int(win32process.GetWindowThreadProcessId(handle)[1])


def application_window_pid(app):
    owner = _ole_window_owner(app)
    return owner[1] if owner else None


def editor_frames(possible_writers):
    """Snapshot only HWND and owner PID, never titles or documents of other windows."""
    if not possible_writers:
        return {}
    import win32gui
    import win32process

    frames = {}

    def visit(hwnd, _):
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if pid in possible_writers and win32gui.GetClassName(hwnd) == "OpusApp":
            frames[hwnd] = pid
        return True

    try:
        win32gui.EnumWindows(visit, None)
    except Exception as exc:
        raise BackgroundBlocked("writer_frame_inventory_unverified") from exc
    return frames


def automation_tree(pids, lineage):
    """Compare fresh birth/path/parent records and actual dedicated COM activation switches."""
    import winreg
    import win32com.client
    import ctypes
    from ctypes import wintypes as W

    access = winreg.KEY_READ | winreg.KEY_WOW64_32KEY
    def default(key):
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, key, 0, access) as reg:
            return winreg.QueryValueEx(reg, "")[0]

    parser = ctypes.windll.shell32.CommandLineToArgvW
    parser.argtypes = [W.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    parser.restype = ctypes.POINTER(W.LPWSTR)
    def argv(value):
        if not value:
            return []
        count = ctypes.c_int()
        result = parser(value, ctypes.byref(count))
        if not result:
            return []
        try:
            return [s.casefold() for s in result[:count.value]]
        finally:
            ctypes.windll.kernel32.LocalFree(ctypes.cast(result, W.HLOCAL))

    clsid = default(r"Kwps.Application\CLSID")
    registered = argv(default(r"CLSID\{}\LocalServer32".format(clsid)))
    if not registered or not os.path.isabs(registered[0]):
        return False
    executable = os.path.normcase(os.path.realpath(registered[0]))
    if os.path.basename(executable) != "wps.exe":
        return False
    service = win32com.client.GetObject("winmgmts:")
    seen = set()
    for proc in service.ExecQuery(
        "SELECT ProcessId,ParentProcessId,CreationDate,ExecutablePath,CommandLine "
        "FROM Win32_Process WHERE Name='wps.exe'"
    ):
        pid = int(proc.ProcessId)
        if pid not in pids:
            continue
        parent, image, born = lineage[pid]
        tokens = argv(proc.CommandLine)
        if (pid in seen or proc.ExecutablePath is None or not tokens or
                (int(proc.ParentProcessId), os.path.normcase(str(proc.ExecutablePath)), str(proc.CreationDate))
                != (parent, image, born) or os.path.normcase(os.path.realpath(image)) != executable
                or os.path.normcase(os.path.realpath(tokens[0])) != executable):
            return False
        kind = "/prometheus" if parent not in pids else "/from_prome"
        if not {kind, "/automation", "-embedding"}.issubset(tokens[1:]):
            return False
        seen.add(pid)
    return seen == pids


def protected_view_count(app):
    try:
        count = app.ProtectedViewWindows.Count
        if type(count) is not int or count < 0:
            raise ValueError("invalid protected view count")
        return count
    except Exception as exc:
        raise BackgroundBlocked("protected_view_inventory_unverified") from exc


def _file_version(image):
    import win32api

    version = win32api.GetFileVersionInfo(image, "\\")
    ms, ls = version["FileVersionMS"], version["FileVersionLS"]
    return ms >> 16, ms & 65535, ls >> 16, ls & 65535


def _com_identity(obj):
    import pythoncom

    return obj._oleobj_.QueryInterface(pythoncom.IID_IUnknown)


def _missing_window_object(proxy):
    import pythoncom

    # Only test whether the window interface exists. Never inspect a document's
    # name, contents or source, or accept a generic COM failure as an empty host.
    try:
        getattr(proxy, "Windows")
    except pythoncom.com_error as exc:
        return (exc.hresult == -2147352567 and bool(exc.excepinfo)
                and exc.excepinfo[-1] == -2146827864)
    return False


def empty_proxy_frame(app, processes, *, documents, expected_frame=None):
    """Identify the 30321 automation stub. Any missing or conflicting witness blocks."""
    import win32gui

    try:
        frames = editor_frames(set(processes))
        if len(frames) != 1:
            return None
        hwnd, pid = next(iter(frames.items()))
        ordinary = (app.Documents.Count, app.Windows.Count)
        if (not hwnd or (expected_frame is not None and hwnd != expected_frame)
                or win32gui.IsWindowVisible(hwnd) or win32gui.GetForegroundWindow() == hwnd
                or app.Visible is not False or app.ActiveProtectedViewWindow is not None
                or any(type(count) is not int or count != documents for count in ordinary)):
            return None
        if expected_frame is None and _file_version(processes[pid][1]) != _EMPTY_PROXY_BUILD:
            return None
        views = app.ProtectedViewWindows
        count = views.Count
        if type(count) is not int or count != 1:
            return None
        view = views.Item(1)
        if (view.Visible is not False or view.Active is not False or view.Index != 1
                or view.Width != 1 or view.Height != 1 or _ole_window_owner(view) is not None
                or _com_identity(view.Application) != _com_identity(app)
                or _com_identity(app.Documents) != _com_identity(app.Documents)
                or _com_identity(views) == _com_identity(app.ProtectedViewWindows)
                or _com_identity(view) == _com_identity(views.Item(1))):
            return None
        first, second = view.Document, view.Document
        if (_com_identity(first) == _com_identity(second)
                or not _missing_window_object(first) or not _missing_window_object(second)):
            return None
        return hwnd
    except Exception:
        return None


def verified_preopen(preopen):
    """Validate persisted evidence without treating a raw positive count as zero."""
    docs, views = preopen.get("ordinary_documents"), preopen.get("protected_views")
    if type(docs) is not int or docs != 0 or type(views) is not int:
        return False
    if views == 0:
        return not {"empty_proxy", "empty_proxy_binding", "first_view"}.intersection(preopen)
    if not (views == 1 and preopen.get("empty_proxy") == EMPTY_PROXY_PROOF
            and preopen.get("first_view") == {
                "ordinary_windows": 0, "active_protected_view": False, "item_present": True,
                "window_owner": "unknown", "active": False, "visible": False,
            }):
        return False
    if preopen.get("method") == "unique_new_automation_tree":
        return "empty_proxy_binding" not in preopen
    if preopen.get("method") != "new_hidden_frame":
        return False
    binding = preopen.get("empty_proxy_binding")
    if not isinstance(binding, dict) or set(binding) != {
        "frame_hwnd", "frame_pid", "prior_hwnds", "candidate_births",
    }:
        return False
    frame, pid, prior, births = (binding[k] for k in (
        "frame_hwnd", "frame_pid", "prior_hwnds", "candidate_births"))
    return (all(type(v) is int and v > 0 for v in (frame, pid))
            and isinstance(prior, list) and bool(prior)
            and all(type(v) is int and v > 0 for v in prior)
            and len(set(prior)) == len(prior) and frame not in prior
            and isinstance(births, dict) and str(pid) in births
            and all(isinstance(k, str) and k.isascii() and k.isdecimal() and int(k) > 0
                    and isinstance(v, str) and bool(v.strip()) for k, v in births.items()))


def protected_view_evidence(app, candidates, prior_frames):
    """Bounded, read-only diagnostics on a rejected host. Never enumerate WPS views."""
    evidence = {}
    for key, getter in (
        ("ordinary_windows", lambda: int(app.Windows.Count)),
        ("active_protected_view", lambda: app.ActiveProtectedViewWindow is not None),
    ):
        try:
            evidence[key] = getter()
        except Exception as exc:
            evidence[key + "_error"] = type(exc).__name__
    try:
        view = app.ProtectedViewWindows.Item(1)
        evidence["item_present"] = view is not None
        if view is not None:
            # WPS 3.0 ProtectedViewWindow has no Window/Hwnd member. Do not
            # dereference a protected Document or its name to guess ownership.
            owner = _ole_window_owner(view)
            evidence["window_owner"] = "unknown"
            if owner:
                hwnd, pid = owner
                if pid in candidates:
                    evidence["window_owner"] = "candidate"
                elif prior_frames.get(hwnd) == pid:
                    evidence["window_owner"] = "existing"
            for field in ("Active", "Visible"):
                try:
                    value = getattr(view, field)
                    evidence[field.lower()] = value if isinstance(value, bool) else None
                except Exception as exc:
                    evidence[field.lower() + "_error"] = type(exc).__name__
    except Exception as exc:
        evidence["item_error"] = type(exc).__name__
    return evidence


def bind_before_open(app, candidates, possible_writers, prior_frames):
    """Admit only a hidden copy open. No mutation or Quit until its own HWND is verified."""
    witness = application_window_pid(app)
    if witness is not None:
        if witness not in candidates:
            raise BackgroundBlocked("activation_bound_to_different_writer")
        return "application_window_pid"
    if possible_writers:
        import win32gui

        # Empty WPS automation applications may expose no IOleWindow. Only
        # one new hidden editor frame in the verified server tree qualifies.
        # An old frame, visible application or ambiguous tree never qualifies.
        fresh = editor_frames(candidates)
        if (len(fresh) != 1 or set(fresh).intersection(prior_frames)
                or win32gui.IsWindowVisible(next(iter(fresh))) or app.Visible not in (False, 0)):
            raise BackgroundBlocked("fresh_com_host_not_bound_before_open")
        return "new_hidden_frame"
    # No other possible Writer before activation, and caller verified the sole
    # new, registered local COM server tree. Copy HWND is checked again afterwards.
    return "unique_new_automation_tree"
