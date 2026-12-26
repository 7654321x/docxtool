"""Developer-only Windows WPS verification, using the production native writer.

Never attaches to an existing WPS session. A live test uses a fresh DOCX copy,
a separately verified WPS process, the real Engine plan and native journal.
The Node worker translates COM access; it does not implement formatting rules.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
import csv
from hashlib import sha256
from io import BytesIO
import json
from math import isfinite
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
METHODS = frozenset({
    "ScreenRefresh", "Delete", "ConvertNumbersToText", "InsertBefore",
    "Item", "Range", "Save", "Undo", "Collapse", "SetRange", "Add",
    "AddTextbox", "StartCustomRecord", "EndCustomRecord", "Reset",
})


if __package__:
    from . import wps_background_isolation as isolation
else:  # direct command, or imported by the neighboring trial script
    import wps_background_isolation as isolation

BackgroundBlocked = isolation.BackgroundBlocked


def session_wps_pids(rows, own_pid):
    """A missing or ambiguous session is not evidence that WPS is absent."""
    own = [row for row in rows if len(row) == 5 and row[1] == str(own_pid)]
    if len(own) != 1 or not own[0][3].isdigit():
        raise BackgroundBlocked("process_session_unverified")
    session = own[0][3]
    if any(len(row) != 5 or not row[1].isdigit() or not row[3].isdigit() for row in rows):
        raise BackgroundBlocked("process_list_unverified")
    return {int(row[1]) for row in rows
            if row[0].casefold() == "wps.exe" and row[3] == session}


def live_wps_pids():
    if os.name != "nt":
        raise BackgroundBlocked("windows_required")
    result = subprocess.run(
        ["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
        encoding="mbcs", check=True, timeout=10,
    )
    return session_wps_pids(list(csv.reader(result.stdout.splitlines())), os.getpid())


def wps_process_lineage(pids):
    import win32com.client

    if not pids:
        raise BackgroundBlocked("new_application_ownership_unverified")
    records = {}
    service = win32com.client.GetObject("winmgmts:")
    for proc in service.ExecQuery(
        "SELECT ProcessId, ParentProcessId, ExecutablePath, CreationDate FROM Win32_Process WHERE Name='wps.exe'"
    ):
        pid = int(proc.ProcessId)
        if pid not in pids:
            continue
        if not proc.ExecutablePath or not proc.CreationDate or pid in records:
            raise BackgroundBlocked("new_application_ownership_unverified")
        executable = os.path.normcase(str(proc.ExecutablePath))
        records[pid] = (int(proc.ParentProcessId), executable, str(proc.CreationDate))
    if set(records) != pids or len({row[1] for row in records.values()}) != 1:
        raise BackgroundBlocked("new_application_ownership_unverified")
    roots = {pid for pid, (parent, _, _) in records.items() if parent not in records}
    if len(roots) != 1:
        raise BackgroundBlocked("new_application_ownership_unverified")
    for pid in records:
        ancestors = set()
        while pid not in roots:
            parent, _, created = records[pid]
            if pid in ancestors or records[parent][2] > created:
                raise BackgroundBlocked("new_application_ownership_unverified")
            ancestors.add(pid)
            pid = parent
    return records


class OwnedWps:
    """No global application setter or quit until the copy's HWND proves ownership."""

    def __init__(self, path):
        self.path = path
        self.app = self.doc = None
        self.pid = self.hwnd = None
        self.owned = False
        self.processes = {}
        self.baseline_pids = set()
        self.candidate_count = 0
        self.activation_inventory = []
        self.original_flags = {}
        self.binding_proof = None
        self.possible_writer_count = None
        self.existing_editor_frames = None
        self.prior_frames = {}
        self.preopen = {}
        self.proxy_frame = None
        self.target_checks = 0
        self.window_verified = False

    def open(self):
        with isolation.activation_slot():
            return self._open_isolated()

    def _activation_candidates(self):
        """A third launch process may exit before WMI reads the new tree."""
        import win32gui

        candidates = live_wps_pids() - self.baseline_pids
        self.candidate_count = len(candidates)
        self.activation_inventory = [len(candidates)]
        if len(candidates) != 3 or self.possible_writer_count != 0 or self.prior_frames:
            return candidates
        frames = isolation.editor_frames(candidates)
        if len(frames) != 1 or win32gui.IsWindowVisible(next(iter(frames))):
            return candidates
        # Never drop a live PID or accept a replacement. The normal checks below
        # still require the same hidden frame, dedicated automation tree and HWND.
        for _ in range(3):
            current = live_wps_pids()
            fresh = current - self.baseline_pids
            self.activation_inventory.append(len(fresh))
            if (not self.baseline_pids <= current or not fresh <= candidates
                    or isolation.editor_frames(fresh) != frames):
                raise BackgroundBlocked("writer_inventory_changed_before_open")
            if len(fresh) == 2:
                if live_wps_pids() != current:
                    raise BackgroundBlocked("writer_inventory_changed_before_open")
                self.candidate_count = len(fresh)
                return fresh
            if len(fresh) < 2:
                raise BackgroundBlocked("new_application_ownership_unverified")
        return candidates

    def _admit_before_activation(self):
        # Creating a COM server has not begun. If the OS process set moves
        # during observation, discard all evidence and admit from scratch once.
        for _ in range(2):
            self.baseline_pids = live_wps_pids()
            possible_writers = isolation.admission(self.baseline_pids)
            self.possible_writer_count = len(possible_writers)
            self.prior_frames = isolation.editor_frames(self.baseline_pids)
            self.existing_editor_frames = len(self.prior_frames)
            if live_wps_pids() == self.baseline_pids:
                return possible_writers
        raise BackgroundBlocked("writer_inventory_changed_during_admission")

    def _open_isolated(self):
        import pythoncom
        import win32com.client
        import win32gui
        import win32process

        possible_writers = self._admit_before_activation()
        self.app = win32com.client.DispatchEx(
            "Kwps.Application", clsctx=pythoncom.CLSCTX_LOCAL_SERVER
        )
        candidates = self._activation_candidates()
        if not candidates:
            raise BackgroundBlocked("activation_returned_no_new_writer")
        self.processes = wps_process_lineage(candidates)
        if (any(parent in self.baseline_pids for parent, _, _ in self.processes.values())
                or not isolation.automation_tree(candidates, self.processes)):
            raise BackgroundBlocked("new_application_ownership_unverified")
        admission = isolation.bind_before_open(self.app, candidates, possible_writers, self.prior_frames)
        self.preopen["method"] = admission
        self.preopen["ordinary_documents"] = int(self.app.Documents.Count)
        self.preopen["protected_views"] = isolation.protected_view_count(self.app)
        if self.preopen["protected_views"]:
            self.preopen["first_view"] = isolation.protected_view_evidence(self.app, candidates, self.prior_frames)
        if self.preopen["protected_views"] == 1 and self.preopen["ordinary_documents"] == 0:
            if admission == "unique_new_automation_tree" and not self.prior_frames and not possible_writers:
                self.proxy_frame = isolation.empty_proxy_frame(self.app, self.processes, documents=0)
            elif admission == "new_hidden_frame" and self.prior_frames and possible_writers:
                # The same 30321 transient proxy exists beside a user's visible Writer.
                # Require the independently admitted fresh hidden frame, with the
                # old frame inventory disjoint; do not infer emptiness from Count.
                frames = isolation.editor_frames(candidates)
                if len(frames) == 1 and not set(frames).intersection(self.prior_frames):
                    hwnd, pid = next(iter(frames.items()))
                    if isolation.empty_proxy_frame(self.app, self.processes, documents=0) == hwnd:
                        self.proxy_frame = hwnd
                        self.preopen["empty_proxy_binding"] = {
                            "frame_hwnd": hwnd, "frame_pid": pid,
                            "prior_hwnds": sorted(self.prior_frames),
                            "candidate_births": {str(p): row[2] for p, row in self.processes.items()},
                        }
            if self.proxy_frame:
                self.preopen["empty_proxy"] = dict(isolation.EMPTY_PROXY_PROOF)
        if not isolation.verified_preopen(self.preopen):
            raise BackgroundBlocked("returned_writer_not_empty")
        if live_wps_pids() - self.baseline_pids != candidates or not self.same_processes():
            raise BackgroundBlocked("writer_inventory_changed_before_open")

        # The type library exposes Visible on Documents.Open and Hwnd on Window,
        # not Application. Open only our copy, without a visible window or MRU.
        self.doc = self.app.Documents.Open(
            FileName=str(self.path), ConfirmConversions=False, ReadOnly=False,
            AddToRecentFiles=False, Visible=False, NoEncodingDialog=True,
        )
        if int(self.doc.Windows.Count) != 1:
            raise BackgroundBlocked("copy_window_unverified")
        self.hwnd = int(self.doc.Windows.Item(1).Hwnd)
        if not self.hwnd or self.hwnd in self.prior_frames or not win32gui.IsWindow(self.hwnd):
            raise BackgroundBlocked("copy_window_unverified")
        self.pid = win32process.GetWindowThreadProcessId(self.hwnd)[1]
        if self.pid not in candidates or not self.same_processes():
            raise BackgroundBlocked("copy_process_unverified")
        self.check_target()
        self.binding_proof = admission
        self.owned = True
        for name, target in (("Visible", False), ("ScreenUpdating", False), ("DisplayAlerts", 0)):
            self.original_flags[name] = getattr(self.app, name)
            setattr(self.app, name, target)
            if getattr(self.app, name) != target:
                raise BackgroundBlocked("silent_property_unverified")
        self.check_target()
        if win32gui.IsWindowVisible(self.hwnd):
            raise BackgroundBlocked("copy_window_not_hidden")
        self.window_verified = True
        return self.doc

    def same_processes(self):
        # After binding, track this tree by PID, parent, path and birth. An
        # unrelated user's Writer appearing elsewhere is not loss of ownership.
        pids = set(self.processes)
        return bool(pids) and pids <= live_wps_pids() and wps_process_lineage(pids) == self.processes

    def check_window(self):
        """Cheap OS-only guard for individual writes, without rebinding COM objects."""
        import win32gui
        import win32process

        if (not win32gui.IsWindow(self.hwnd) or win32gui.GetForegroundWindow() == self.hwnd
                or (self.window_verified and win32gui.IsWindowVisible(self.hwnd))
                or win32process.GetWindowThreadProcessId(self.hwnd)[1] != self.pid):
            raise BackgroundBlocked("copy_ownership_lost")

    def no_protected_window(self, documents):
        if self.proxy_frame is None:
            return isolation.protected_view_count(self.app) == 0
        return isolation.empty_proxy_frame(
            self.app, self.processes, documents=documents, expected_frame=self.proxy_frame,
        ) == self.proxy_frame

    def check(self):
        self.check_window()
        if (not self.same_processes() or self.doc is None or Path(str(self.doc.FullName)).resolve() != self.path
                or int(self.app.Documents.Count) != 1 or not self.no_protected_window(1)
                or int(self.doc.Windows.Count) != 1
                or int(self.doc.Windows.Item(1).Hwnd) != self.hwnd):
            raise BackgroundBlocked("copy_ownership_lost")
        return True

    def check_target(self):
        """The returned document owns the binding. Never select a target by focus."""
        self.check()
        # A hidden application may have no active window. If it does expose
        # one, it must refer to our exact target, even within the same process.
        active_window = getattr(self.app, "ActiveWindow", None)
        if active_window is not None and int(active_window.Hwnd) != self.hwnd:
            raise BackgroundBlocked("active_test_copy_changed")
        active = self.app.ActiveDocument
        if (active is None or int(active.Windows.Count) != 1 or int(active.Windows.Item(1).Hwnd) != self.hwnd
                or Path(str(active.FullName)).resolve() != self.path):
            raise BackgroundBlocked("active_test_copy_changed")
        self.target_checks += 1

    def close(self):
        if not self.owned:
            return
        self.check_target()
        # A test copy is never a user's source. Do not implicitly save on close.
        self.doc.Close(0)
        if (int(self.app.Documents.Count) != 0 or not self.no_protected_window(0)
                or not self.same_processes()):
            raise BackgroundBlocked("cleanup_ownership_unverified")
        for name, value in reversed(list(self.original_flags.items())):
            # An empty, private host is about to quit. Never flash it onscreen.
            if name != "Visible" or not value:
                setattr(self.app, name, value)
        self.app.Quit()
        self.owned = False


def normalize_known_wps_row_margins(xml):
    """Mirror the isolated Ribbon trial's exact redundant-row comparison."""
    from lxml import etree

    from apps.wps.control.native_row_margins import strip_redundant_wps_row_margins

    root = etree.fromstring(xml.encode("utf-8"), etree.XMLParser(resolve_entities=False, no_network=True))
    pkg = "{http://schemas.microsoft.com/office/2006/xmlPackage}"
    for part in root.findall(pkg + "part"):
        if part.get(pkg + "name") == "/word/document.xml":
            main = part.find(pkg + "xmlData")
            if main is not None and len(main) == 1:
                strip_redundant_wps_row_margins(main[0])
    return etree.tostring(root, encoding="unicode")


def _document_diff_is_redundant_row_margin(left, right):
    """Prove only whole-document XML equality modulo the exact same inherited four row margins."""

    from lxml import etree

    from apps.wps.control.native_row_margins import strip_redundant_wps_row_margins

    def without_repeated_margins(data):
        root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
        strip_redundant_wps_row_margins(root)
        return etree.tostring(root)

    return (left != right and (b"tblPrEx" in left or b"tblPrEx" in right)
            and without_repeated_margins(left) == without_repeated_margins(right))


def binding_diff_is_redundant_row_margin(expected_package, actual_package):
    """Classify the measured WPS drift for diagnostics, never authorize Save."""
    main = "word/document.xml"
    with ZipFile(BytesIO(expected_package)) as before, ZipFile(BytesIO(actual_package)) as after:
        names = set(before.namelist())
        if names != set(after.namelist()) or main not in names:
            return False
        if any(before.read(name) != after.read(name) for name in names - {main}):
            return False
        return _document_diff_is_redundant_row_margin(before.read(main), after.read(main))


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _numbering_witness(rng):
    try:
        fmt = rng.ListFormat
        kind = fmt.ListType
        if kind not in (3, 4):
            return {}
        level = fmt.ListLevelNumber
        members = fmt.List.ListParagraphs
        if any(getattr(rng, k).Count != 0 for k in (
                "Tables", "Fields", "Bookmarks", "InlineShapes", "Comments", "ContentControls", "Revisions")):
            return {"numbering_witness": {"protected": True}}
        return {"numbering_witness": {
            "list_type": kind, "level": level, "label": fmt.ListString,
            "trailing": fmt.ListTemplate.ListLevels.Item(level).TrailingCharacter,
            "member_starts": [members.Item(i + 1).Range.Start for i in range(members.Count)],
        }}
    except Exception:
        # Unsupported hosts get no conversion authority from this optional witness.
        return {}


def snapshot_rows(doc, identity):
    rows = []
    can_read_id = True
    for i in range(int(doc.Paragraphs.Count)):
        paragraph = doc.Paragraphs.Item(i + 1)
        rng = paragraph.Range
        raw = str(rng.Text)
        start, end = int(rng.Start), int(rng.End)
        is_in_table = int(rng.Tables.Count) > 0
        # The production Ribbon captures Paragraph.ParaID independently of
        # Flat OPC. Do not synthesize an ID from XML or the paragraph index.
        native_id = None
        if can_read_id and not is_in_table:
            try:
                value = paragraph.ParaID
                if type(value) is int and 0 < value <= 0x7fffffff:
                    native_id = value
            except AttributeError:
                can_read_id = False
            except Exception as error:
                # A missing COM member grants no identity evidence. Do not
                # mistake other transport or document failures for absence.
                if getattr(error, "hresult", None) not in (-2147352573, -2147352570):
                    raise
                can_read_id = False
        row_end = is_in_table and raw == "\r\x07" and end - start == 1 and (
            bool(doc.Range(start, start).IsEndOfRowMark)
        )
        if raw.endswith("\r\f"):
            raw = raw[:-2]
        if raw.endswith("\x07"):
            raw = raw[:-1]
        if raw.endswith("\r"):
            raw = raw[:-1]
        pictures = []
        if not is_in_table and "/" in raw:
            for j in range(int(rng.InlineShapes.Count)):
                picture = rng.InlineShapes.Item(j + 1)
                span = picture.Range
                if (int(picture.Type) == 3 and start <= span.Start < span.End <= end
                        and span.End - span.Start == 1 and span.Text == "/"):
                    pictures.append(span.Start - start)
        rows.append({
            **({"native_para_id": native_id} if native_id is not None else {}),
            "host_paragraph_id": f"main:{i:06d}", "host_paragraph_index": i,
            "story_id": "main", "story_type": "main", "story_paragraph_index": i,
            "section_index": None, "is_in_table": is_in_table,
            "range_start": start, "range_end": end, "raw_text": raw,
            **({"is_table_row_end": True} if row_end else {}),
            **(_numbering_witness(rng) if not is_in_table else {}),
            **({"inline_picture_offsets": sorted(pictures)} if pictures else {}),
        })
    return {
        "schema_version": "host-snapshot-v1",
        "integration_contract_version": "integration-contract-v1",
        "snapshot_id": f"wps-background-{uuid.uuid4().hex}",
        "document_identity": identity,
        "document_revision": digest("\u241e".join(row["raw_text"] for row in rows)),
        "host": {"kind": "wps", "platform": "windows"}, "host_type": "wps",
        "text_contract_version": "host-text-v1", "offset_encoding": "utf16_code_unit",
        "paragraphs": rows,
    }


class WriteCoverage:
    """Separate live readback coverage from observed direct Range.Font setters."""

    def __init__(self, rows, plan, preservation):
        body = [row for row in rows["paragraphs"] if not row["is_in_table"]]
        nonempty = {i for i, row in enumerate(body) if row["raw_text"].strip()}
        self.protected = {r["source_index"]: r["property_action"] for r in preservation
                          if r.get("source_index") in nonempty and r["property_action"].startswith("preserve_")}
        self.eligible = nonempty - self.protected.keys()
        self.planned = {p["source_index"] for p in plan["paragraphs"]
                        if p["source_index"] in self.eligible
                        and self._covers_text(p["runs"], body[p["source_index"]]["raw_text"],
                                              terminal_section=p.get("terminal_section_break") is True)}
        self.count = len(plan["paragraphs"])
        self.starts = [row["range_start"] for row in body]
        self.ends = [row["range_end"] for row in body]
        self.setter_count = 0
        self.touched = set()
        self.stable = True

    @staticmethod
    def _covers_text(runs, text, *, terminal_section=False):
        # Only a bound sectPr may consume Writer's paragraph terminator.
        # Authored page feeds remain in the span sequence, including at EOF.
        if terminal_section:
            if not text.endswith("\f"):
                return False
            text = text[:-1]
        encoded = text.encode("utf-16-le")
        cursor = 0
        for run in runs:
            end = run["end_utf16"]
            if run["start_utf16"] != cursor or not cursor < end <= len(encoded) // 2:
                return False
            if not run["font"] and encoded[2 * cursor:2 * end] not in (b"\n\0", b"\v\0", b"\f\0"):
                return False
            cursor = end
        return 2 * cursor == len(encoded)

    def font_set(self, start, end):
        self.setter_count += 1
        if self.stable and start < end:
            first = max(0, bisect_right(self.starts, start) - 1)
            for index in range(first, len(self.starts)):
                if self.starts[index] >= end:
                    break
                if self.ends[index] > start and index in self.planned:
                    self.touched.add(index)

    def report(self, result):
        reply = result.get("result", {})
        readback = result.get("readback", {})
        verified = (result.get("status") == "PASS" and reply.get("applied") is True and reply.get("saved") is False
                    and result.get("structure_verified") is True and reply.get("paragraph_count") == self.count
                    and type(reply.get("change_count")) is int and reply["change_count"] == readback.get("change_count")
                    and type(readback.get("property_op_count")) is int and readback["property_op_count"] > 0)
        return {"live_verified": verified, "eligible_count": len(self.eligible), "planned_count": len(self.planned),
                "verified_count": len(self.planned) if verified else None,
                "verified_percent": (round(100 * len(self.planned) / len(self.eligible), 2)
                                     if verified and self.eligible else None),
                "missing_source_indexes": sorted(self.eligible - self.planned),
                "protected_by_reason": dict(Counter(self.protected.values())),
                "protected_source_indexes": {str(i): reason for i, reason in self.protected.items()},
                "direct_font_setter_count": self.setter_count, "direct_font_source_indexes": sorted(self.touched),
                "direct_font_percent": (round(100 * len(self.touched) / len(self.eligible), 2)
                                        if verified and self.stable and self.eligible else None),
                "direct_font_mapping_complete": self.stable}


def observe_final_checks(result, details):
    """Collect only the Writer's completed structure and final readback checkpoints."""
    if details.get("checkpoint") == "structure_passed":
        result["structure_verified"] = True
    elif details.get("checkpoint") == "live_readback_passed" and "readback_duration_ms" in details:
        result["timings_ms"]["final_readback"] = details["readback_duration_ms"]
        result["readback"] = {k: v for k, v in details.items() if k.endswith("_count")}


class ComBridge:
    """Synchronous calls on the owning Python thread; opaque object handles."""

    def __init__(self, document, is_object, callbacks, coverage=None):
        self.objects = [document]
        self.is_object = is_object
        self.callbacks = callbacks
        self.save_requested = False
        self.post_save_snapshots = []
        self.snapshot_count = 0
        self.snapshot_ms = 0.0
        self.calls = {"get": 0, "set": 0, "call": 0}
        self.coverage = coverage
        self.ranges = {}
        self.range_fonts = {}

    def encode(self, value):
        if self.is_object(value):
            self.objects.append(value)
            return {"kind": "object", "id": len(self.objects) - 1}
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        raise TypeError("unsupported COM return type")

    def decode(self, value):
        if isinstance(value, dict):
            if set(value) != {"handle"}:
                raise ValueError("invalid COM handle")
            return self.objects[value["handle"]]
        return value

    def dispatch(self, message):
        op = message["op"]
        if op in self.callbacks:
            return self.callbacks[op](message["details"])
        if op in self.calls:
            self.calls[op] += 1
        obj = self.objects[message["id"]]
        name = message["name"]
        if not isinstance(name, str) or not name.isidentifier() or name.startswith("_"):
            raise ValueError("invalid COM member")
        if op == "get":
            snapshot = message["id"] == 0 and name == "WordOpenXML"
            if snapshot:
                tick = time.monotonic()
            try:
                value = getattr(obj, name)
            except AttributeError:
                return {"kind": "undefined"}
            if name in METHODS and callable(value) and not self.is_object(value):
                return {"kind": "method"}
            if message["id"] == 0 and name == "WordOpenXML" and isinstance(value, str):
                self.snapshot_count += 1
                self.snapshot_ms += (time.monotonic() - tick) * 1000
                normalize = self.callbacks.get("normalize_snapshot")
                if normalize:
                    value = normalize(value)
                observe = self.callbacks.get("observe_snapshot")
                if observe and not self.save_requested:
                    observe(value)
                if self.save_requested and len(self.post_save_snapshots) < 2:
                    self.post_save_snapshots.append(value)
            encoded = self.encode(value)
            if name == "Font" and message["id"] in self.ranges and isinstance(encoded, dict):
                self.range_fonts[encoded["id"]] = self.ranges[message["id"]]
            return encoded
        if op == "set" and name not in METHODS:
            if "check_window" in self.callbacks:
                self.callbacks["check_window"]()
            setattr(obj, name, self.decode(message["value"]))
            if message["id"] in self.range_fonts:
                self.coverage.font_set(*self.range_fonts[message["id"]])
            if "grid_probe" in self.callbacks and name in (*_PAGE_FIELDS, "Orientation", "Gutter",
                                                          "LayoutMode", "CharsLine", "LinesPage"):
                self.callbacks["grid_probe"](name)
            return None
        if op == "call" and name in METHODS:
            if name in {"StartCustomRecord", "EndCustomRecord", "Undo", "Save"} and "check_target" in self.callbacks:
                self.callbacks["check_target"]()
            elif name not in {"Range", "Item"} and "check_window" in self.callbacks:
                self.callbacks["check_window"]()
            if message["id"] == 0 and name == "Save":
                self.save_requested = True
            encoded = self.encode(getattr(obj, name)(*(self.decode(v) for v in message["args"])))
            if self.coverage is not None:
                if (name == "Range" and message["id"] == 0 and isinstance(encoded, dict)
                        and len(message["args"]) == 2):
                    self.ranges[encoded["id"]] = tuple(message["args"])
                elif name in {"ConvertNumbersToText", "InsertBefore", "Delete"}:
                    # Subsequent absolute positions may belong to different rows.
                    self.coverage.stable = False
            return encoded
        raise ValueError("unsupported COM operation")


def same_live_snapshot(a, b):
    """Only the known WPS row-margin XML may differ, never another part/byte."""
    if a == b:
        return True
    if "<w:tblPrEx>" not in a and "<w:tblPrEx>" not in b:
        return False
    edges = "".join('<w:' + edge + r' w:w="\d+" w:type="dxa"/>' for edge in ("top", "left", "bottom", "right"))
    margins = r"<w:tblCellMar>" + edges + r"</w:tblCellMar>"
    exact = r"<w:tblPrEx>" + margins + r"</w:tblPrEx>"
    # A real WPS row can retain its entire border subtree while serializing a
    # redundant margin. Keep every border byte in this fast lexical comparison.
    side = r'<w:[a-zA-Z]+(?: w:[a-zA-Z]+="[^"<>]*")*/>'
    bordered = r"(<w:tblPrEx><w:tblBorders>(?:" + side + r")*</w:tblBorders>)" + margins + r"(</w:tblPrEx>)"

    def lexical(xml):
        return re.sub(bordered, r"\1\2", re.sub(exact, "", xml))

    if lexical(a) != lexical(b):
        return False
    # Structural proof in addition to the lexical guard: direct row exception,
    # same table defaults, unchanged border, no unrelated edits or true overrides.
    return normalize_known_wps_row_margins(a) == normalize_known_wps_row_margins(b)


def _flat_opc_dom(xml):
    """Expose XML nodes to the test-only Node VM without an npm dependency."""
    from lxml import etree

    if not isinstance(xml, str):
        raise ValueError("invalid Flat OPC snapshot")
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(xml.encode("utf-8"), parser)
    if root.getroottree().docinfo.doctype:
        raise ValueError("unsupported Flat OPC doctype")

    def node_record(node):
        if isinstance(node, etree._Comment):
            return {"nodeType": 8, "nodeValue": node.text}
        if isinstance(node, etree._ProcessingInstruction):
            return {"nodeType": 7, "nodeValue": node.text}
        name = etree.QName(node)
        children = []
        if node.text:
            children.append({"nodeType": 3, "nodeValue": node.text})
        for child in node:
            children.append(node_record(child))
            if child.tail:
                children.append({"nodeType": 3, "nodeValue": child.tail})
        return {
            "nodeType": 1, "namespaceURI": name.namespace, "localName": name.localname,
            "attributes": [
                {"namespaceURI": tag.namespace, "localName": tag.localname, "value": value}
                for tag, value in ((etree.QName(key), value) for key, value in node.attrib.items())
            ],
            "childNodes": children,
        }

    package = "{http://schemas.microsoft.com/office/2006/xmlPackage}"
    word_styles = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}styles"
    name_key, type_key = package + "name", package + "contentType"
    styles_name = "/word/styles.xml"
    styles_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"
    candidates = [child for child in root if child.tag == package + "part" and child.get(name_key) == styles_name]
    styles = None
    if len(candidates) == 1:
        candidate = candidates[0]
        if (set(candidate.attrib) == {name_key, type_key} and candidate.get(type_key) == styles_type
                and not (candidate.text or "").strip() and len(candidate) == 1):
            wrapper = candidate[0]
            if (wrapper.tag == package + "xmlData" and not wrapper.attrib
                    and not (wrapper.text or "").strip() and not (wrapper.tail or "").strip()
                    and len(wrapper) == 1 and wrapper[0].tag == word_styles
                    and not (wrapper[0].tail or "").strip()):
                styles = candidate
    # Only the main story and a unique, unambiguous styles part are sent to
    # the developer VM. Omitting an unsupported style part requires native
    # readback; the original Flat OPC for structural proof remains intact.
    for child in tuple(root):
        if child is not styles and (child.tag != package + "part" or child.get(name_key) != "/word/document.xml"):
            root.remove(child)
    return node_record(root)



def run_writer(plan, bridge, code_for_error, *, save_to_disk=True, refresh_paragraphs=False,
               bound_snapshot=None, mixed_readback=False, trusted_build=None, write_fast_path=False,
               wide_body_groups=False, paragraph_delta_mode=None):
    worker = ROOT / "tests/wps/support/native-com-runner.mjs"
    with subprocess.Popen(
        ["node", str(worker)], cwd=str(ROOT), stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        try:
            def send(message):
                proc.stdin.write(json.dumps(message, ensure_ascii=True) + "\n")
                proc.stdin.flush()

            send({"plan": plan, "save_to_disk": save_to_disk, "refresh_paragraphs": refresh_paragraphs,
                  "bound_snapshot": bound_snapshot, "mixed_readback": mixed_readback, "trusted_build": trusted_build,
                  "write_fast_path": write_fast_path, "wide_body_groups": wide_body_groups,
                  "paragraph_delta_mode": paragraph_delta_mode})
            for line in proc.stdout:
                message = json.loads(line)
                if message.get("op") == "result":
                    if proc.wait(timeout=10) != 0:
                        raise RuntimeError("native worker failed")
                    return message
                try:
                    value = (_flat_opc_dom(message["xml"]) if message.get("op") == "parse_flat_opc"
                             else bridge.dispatch(message))
                    response = {"ok": True, "value": value}
                except Exception as exc:
                    response = {"ok": False, "code": code_for_error(exc)}
                send(response)
            raise RuntimeError("native worker stopped without receipt")
        finally:
            if proc.poll() is None:
                proc.kill()  # Only our own Node subprocess, never a WPS process.
                proc.wait()


def undo_evidence(expected, actual):
    """Report the strict comparison without disclosing arbitrary part names or text."""
    public_parts = {"word/document.xml", "word/styles.xml", "word/settings.xml", "word/fontTable.xml",
                    "word/numbering.xml", "word/_rels/document.xml.rels"}
    with ZipFile(BytesIO(expected)) as before, ZipFile(BytesIO(actual)) as after:
        left = {name for name in before.namelist() if name.startswith("word/")}
        right = {name for name in after.namelist() if name.startswith("word/")}
        changed = (left ^ right) | {name for name in left & right if before.read(name) != after.read(name)}
    margins_only = changed == {"word/document.xml"} and binding_diff_is_redundant_row_margin(expected, actual)
    return {
        "word_parts_match": not changed,
        "changed_parts": sorted(changed & public_parts),
        "other_changed_part_count": len(changed - public_parts),
        "redundant_table_row_margin_only": margins_only,
    }


def equivalent_undo_packages(expected, actual):
    return undo_evidence(expected, actual)["word_parts_match"]


def undo_font_registration_only(expected, actual, allowed_names, *, added_count=None):
    """Developer-only semantic evidence; never changes recovery transactions."""
    from docx import Document
    from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
    from docx.oxml.ns import qn
    from lxml.etree import QName, XMLParser, fromstring

    from apps.wps.control.native_format_plan import _font_table_growth_only

    name = "word/fontTable.xml"
    with ZipFile(BytesIO(expected)) as before, ZipFile(BytesIO(actual)) as after:
        package_names = set(before.namelist())
        if (name not in package_names or package_names != set(after.namelist())
                or len(package_names) != len(before.namelist()) or len(package_names) != len(after.namelist())
                or before.read(name) == after.read(name)
                or any(before.read(part) != after.read(part) for part in package_names - {name})):
            return False
    tables = []
    for data in (expected, actual):
        doc = Document(BytesIO(data))
        rels = [rel for rel in doc.part.rels.values() if rel.reltype == RT.FONT_TABLE]
        if (len(rels) != 1 or rels[0].is_external or rels[0].target_ref != "fontTable.xml"
                or rels[0].target_part.content_type != CT.WML_FONT_TABLE):
            return False
        tables.append(rels[0].target_part)
    before, after = tables
    if not _font_table_growth_only(before, after, allowed_names):
        return False
    parser = XMLParser(resolve_entities=False, no_network=True)
    old, new = (fromstring(t.blob, parser=parser) for t in tables)
    if len(new) <= len(old) or (new.text or "").strip():
        return False
    single_value = {qn("w:" + key) for key in ("panose1", "charset", "family", "pitch", "altName")}
    signature_attrs = {qn("w:" + key) for key in ("usb0", "usb1", "usb2", "usb3", "csb0", "csb1")}
    for record in list(new)[len(old):]:
        if (len({node.tag for node in record}) != len(record)
                or any((node.text or "").strip() or (node.tail or "").strip() for node in record.iter())
                or any(set(node.attrib) != ({qn("w:val")} if node.tag in single_value else signature_attrs)
                       for node in record)):
            return False
    new_fonts = {record.get(qn("w:name")).casefold() for record in list(new)[len(old):]}
    if added_count is not None and (
            len(new) - len(old) != added_count or len(new_fonts) != added_count
            or new_fonts.intersection(record.get(qn("w:name"), "").casefold() for record in old)):
        return False
    with ZipFile(BytesIO(expected)) as archive:
        for part in package_names - {name}:
            if not (part.startswith("word/") and part.endswith(".xml")):
                continue
            story = fromstring(archive.read(part), parser=parser)
            if any(value.casefold() in new_fonts
                   for node in story.iter() if isinstance(node.tag, str)
                   and QName(node).localname in {"rFonts", "sym", "latin", "ea", "cs", "font", "altName"}
                   for value in node.attrib.values()):
                return False
    return True


def undo_row_margin_and_font_registration_only(expected, actual, allowed_fonts):
    """Developer-only proof: verify the complete body, then all remaining package bytes/relationships."""
    main = "word/document.xml"
    with ZipFile(BytesIO(expected)) as before, ZipFile(BytesIO(actual)) as after:
        names = set(before.namelist())
        if (main not in names or names != set(after.namelist())
                or len(names) != len(before.namelist()) or len(names) != len(after.namelist())
                or not _document_diff_is_redundant_row_margin(before.read(main), after.read(main))):
            return False
        return _undo_font_registration_after_body_proof(expected, before, after, allowed_fonts)


def _undo_font_registration_after_body_proof(expected, before, after, allowed_fonts, *, added_count=None):
    # Replace only the independently proven body in a private comparison package.
    # The existing font proof rejects any third part, unplanned/referenced font or unknown metadata.
    isolated = BytesIO()
    with ZipFile(isolated, "w") as projected:
        for item in after.infolist():
            projected.writestr(item.filename, (before if item.filename == "word/document.xml" else after).read(item.filename))
    return undo_font_registration_only(expected, isolated.getvalue(), allowed_fonts, added_count=added_count)


def _undo_inline_picture(archive, body):
    """One embedded inline image, its location, and its exact relationship-resolved markup."""
    from copy import deepcopy
    from docx.oxml.ns import qn
    from lxml import etree

    shapes = [*body.iter(qn("wp:inline")), *body.iter(qn("wp:anchor"))]
    if len(shapes) != 1 or shapes[0].tag != qn("wp:inline"):
        return None
    inline = shapes[0]
    parents = list(inline.iterancestors(qn("w:p")))
    if len(parents) != 1 or parents[0].getparent().tag != qn("w:body") or not parents[0].get(qn("w14:paraId")):
        return None
    location = (parents[0].get(qn("w14:paraId")), body.getroottree().getelementpath(inline))
    copy = deepcopy(inline)
    blips = list(copy.iter(qn("a:blip")))
    if len(blips) != 1 or not blips[0].get(qn("r:embed")) or blips[0].get(qn("r:link")) is not None:
        return None
    rels = etree.fromstring(archive.read("word/_rels/document.xml.rels"),
                            etree.XMLParser(resolve_entities=False, no_network=True))
    matches = [rel for rel in rels if rel.get("Id") == blips[0].get(qn("r:embed"))]
    if len(matches) != 1:
        return None
    rel = matches[0]
    target = rel.get("Target", "")
    if (rel.get("Type") != "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
            or rel.get("TargetMode", "Internal") != "Internal" or not target.startswith("media/")
            or any(piece in ("", ".", "..") for piece in target.split("/"))
            or "word/" + target not in archive.namelist()):
        return None
    blips[0].set(qn("r:embed"), target)
    # Only the application may renumber rIds; the target, media and all other
    # relationship and inline properties must survive. Undo is raw-exact below.
    font_rels = [item for item in rels if item.get("Type") ==
                 "http://schemas.openxmlformats.org/officeDocument/2006/relationships/fontTable"]
    if (len(font_rels) != 1 or font_rels[0].get("Target") != "fontTable.xml"
            or font_rels[0].get("TargetMode", "Internal") != "Internal"
            or "word/_rels/fontTable.xml.rels" in archive.namelist()):
        return None
    rel_attrs = tuple(tuple(sorted((k, v) for k, v in item.attrib.items() if k != "Id"))
                      for item in (rel, font_rels[0]))
    return location, rel_attrs, archive.read("word/" + target), etree.tostring(copy, method="c14n", exclusive=True)


def undo_picture_extent_and_font_registration_only(expected, applied, actual, allowed_fonts):
    """Developer-only evidence for the measured two-attribute picture/registration residue."""
    from docx.oxml.ns import qn
    from lxml import etree

    main, fonts = "word/document.xml", "word/fontTable.xml"
    with ZipFile(BytesIO(expected)) as before, ZipFile(BytesIO(applied)) as written, ZipFile(BytesIO(actual)) as after:
        if (any(not {main, fonts} <= set(archive.namelist()) for archive in (before, written, after))
                or len(written.namelist()) != len(set(written.namelist()))
                or written.read(fonts) != after.read(fonts)):
            return False
        left, live, right = (archive.read(main) for archive in (before, written, after))
        roots = [etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, strip_cdata=False))
                 for data in (left, live, right)]
        # No hidden XML normalization: these are the exact WPS Flat OPC-derived bytes.
        if any(etree.tostring(root, encoding="UTF-8") != data for root, data in zip(roots, (left, live, right))):
            return False
        old, formatted, restored = roots
        original_picture = _undo_inline_picture(before, old)
        if original_picture is None or original_picture != _undo_inline_picture(written, formatted):
            return False
        effects = [root.findall(".//" + qn("wp:inline") + "/" + qn("wp:effectExtent"))
                   for root in (old, restored)]
        if any(len(items) != 1 for items in effects):
            return False
        a, b = effects[0][0], effects[1][0]
        if (dict(a.attrib) != {"l": "0", "t": "0", "r": "12700", "b": "12700"}
                or dict(b.attrib) != {"l": "0", "t": "0", "r": "0", "b": "0"}):
            return False
        b.set("r", "12700")
        b.set("b", "12700")
        if etree.tostring(restored, encoding="UTF-8") != left:
            return False
        return _undo_font_registration_after_body_proof(expected, before, after, allowed_fonts, added_count=2)


_DRAWING_GRID_NUMBERS = ("GridDistanceHorizontal", "GridDistanceVertical", "GridOriginHorizontal",
                         "GridOriginVertical", "GridSpaceBetweenHorizontalLines", "GridSpaceBetweenVerticalLines")
_DRAWING_GRID_FLAGS = ("GridOriginFromMargin", "SnapToGrid")
_DRAWING_GRID_FIELDS = (*_DRAWING_GRID_NUMBERS, *_DRAWING_GRID_FLAGS)


def valid_drawing_grid_snapshot(values):
    from math import isfinite

    return (isinstance(values, dict) and set(values) == set(_DRAWING_GRID_FIELDS)
            and all(type(values[key]) in (int, float) and isfinite(values[key]) for key in _DRAWING_GRID_NUMBERS)
            and all(type(values[key]) in (bool, int) and values[key] in (-1, 0, 1) for key in _DRAWING_GRID_FLAGS))


def drawing_grid_snapshot(doc):
    """Read the same drawing-grid fields the native Writer preserves."""
    from pywintypes import com_error

    try:
        values = {name: getattr(doc, name) for name in _DRAWING_GRID_FIELDS}
    except (AttributeError, com_error):
        return None
    return values if valid_drawing_grid_snapshot(values) else None


def drawing_grid_undo_evidence(before, immediately_after, after_snapshot):
    """Separate a live grid change from details that merely serialize differently."""
    if not all(valid_drawing_grid_snapshot(item) for item in (before, immediately_after, after_snapshot)):
        return {"undo_drawing_grid_readback_matches": False, "undo_drawing_grid_status": "unavailable"}
    different = [name for name in _DRAWING_GRID_FIELDS
                 if before[name] != immediately_after[name] or before[name] != after_snapshot[name]]
    return {"undo_drawing_grid_readback_matches": not different,
            "undo_drawing_grid_status": "changed" if different else "verified",
            "undo_drawing_grid_changed_properties": different}


def undo_drawing_grid_serialization_only(expected, actual, allowed_fonts, before, after):
    """Verify observed WPS semantics, not ISO/Word's implicit grid defaults.

    The original and actual Undo artifacts are never changed. This is not
    authorization to weaken the production recovery snapshot comparison.
    """
    if (not valid_drawing_grid_snapshot(before) or not valid_drawing_grid_snapshot(after) or before != after
            or any(before.get("GridSpaceBetween" + direction + "Lines") != 1
                   for direction in ("Horizontal", "Vertical"))):
        return False
    return _display_defaults_only(expected, actual, allowed_fonts)


def _display_defaults_only(expected, actual, allowed_fonts):
    """Package-only proof. The caller checks the independent live grid."""
    from docx import Document
    from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
    from docx.oxml.ns import qn
    from lxml.etree import XMLParser, fromstring, tostring

    settings = "word/settings.xml"
    font_table = "word/fontTable.xml"
    for data in (expected, actual):
        document = Document(BytesIO(data))
        rels = [rel for rel in document.part.rels.values() if rel.reltype == RT.SETTINGS]
        if (len(rels) != 1 or rels[0].is_external or rels[0].target_ref != "settings.xml"
                or rels[0].target_part.rels or rels[0].target_part.content_type != CT.WML_SETTINGS):
            return False
    with ZipFile(BytesIO(expected)) as a, ZipFile(BytesIO(actual)) as b:
        names = set(a.namelist())
        if (settings not in names or names != set(b.namelist())
                or len(names) != len(a.namelist()) or len(names) != len(b.namelist())
                or any(a.read(part) != b.read(part) for part in names - {settings, font_table})):
            return False
        parser = XMLParser(resolve_entities=False, no_network=True)
        left, right = (fromstring(z.read(settings), parser=parser) for z in (a, b))
        if any(root.tag != qn("w:settings") or root.getroottree().docinfo.doctype for root in (left, right)):
            return False
        for name in ("displayHorizontalDrawingGridEvery", "displayVerticalDrawingGridEvery"):
            tag = qn("w:" + name)
            nodes = right.findall(tag)
            if (list(left.iter(tag)) or len(nodes) != 1 or len(list(right.iter(tag))) != 1
                    or len(nodes[0]) or nodes[0].text or nodes[0].tail
                    or dict(nodes[0].attrib) != {qn("w:val"): "1"}):
                return False
            right.remove(nodes[0])
        if tostring(left) != tostring(right):
            return False
        if font_table not in names or a.read(font_table) == b.read(font_table):
            return True
        comparison = BytesIO()
        with ZipFile(comparison, "w") as archive:
            for name in b.namelist():
                archive.writestr(name, a.read(settings) if name == settings else b.read(name))
    return undo_font_registration_only(expected, comparison.getvalue(), allowed_fonts)


_PAGE_FIELDS = ("LeftMargin", "TopMargin", "RightMargin", "BottomMargin", "PageWidth", "PageHeight")
_GRID_ORIGINS = {"GridOriginHorizontal": "LeftMargin", "GridOriginVertical": "TopMargin"}
_MOMENTS = ("before_write", "after_write", "at_undo", "after_snapshot")
GRID_FACTORS = ("paper", "margins", "text_grid", "styles")


def grid_factor_plan(plan, factor):
    """A test-only subset of the captured Engine plan. Never accepted as a full document run."""
    if (factor not in GRID_FACTORS or plan.get("scope_mode") != "whole" or len(plan["sections"]) != 1
            or not plan["sections"][0].get("text_grid") or plan["sections"][0]["section_index"] != 0):
        raise BackgroundBlocked("grid_probe_requires_single_planned_grid")
    section = plan["sections"][0]
    fields = {"paper": {"PageWidth", "PageHeight", "Orientation"},
              "margins": {"TopMargin", "BottomMargin", "LeftMargin", "RightMargin"}}
    subset = {k: plan[k] for k in ("kind", "schema_version", "document_identity", "document_revision",
                                   "host_generation", "scope_mode")}
    target = {"section_index": 0, "format": {k: v for k, v in section["format"].items()
                                            if k in fields.get(factor, ())}}
    styles = []
    if factor == "styles":
        styles = plan["styles"]
    elif factor == "text_grid":
        normal = next((s for s in plan["styles"] if s["style_id"] == "Normal" and s["source_exists"]), None)
        if normal is None:
            raise BackgroundBlocked("grid_probe_requires_existing_normal")
        # Resolving Normal is required by the Writer. No style property is writable in this probe.
        styles = [dict({k: v for k, v in normal.items() if k != "source_alignment"}, font={}, format={}, gallery={})]
        target["text_grid"] = section["text_grid"]
    return dict(subset, styles=styles, paragraphs=[], sections=[target])


def complete_grid_state(state):
    if not isinstance(state, dict) or not valid_drawing_grid_snapshot(state.get("grid")):
        return False
    page, objects = state.get("page"), state.get("objects")
    return (isinstance(page, dict) and set(page) == set(_PAGE_FIELDS)
            and all(type(v) in (float, int) and isfinite(v) for v in page.values())
            and isinstance(objects, list) and len(objects) == 2 and all(type(v) is int and v >= 0 for v in objects))


def grid_state(doc):
    """Only primitive, local diagnostic values. Never keep a COM proxy across Undo."""
    from pywintypes import com_error

    state = {"grid": drawing_grid_snapshot(doc), "page": None, "objects": None}
    try:
        page = doc.Sections.Item(1).PageSetup
        state["page"] = {key: getattr(page, key) for key in _PAGE_FIELDS}
        state["objects"] = [int(doc.Shapes.Count), int(doc.InlineShapes.Count)]
    except (AttributeError, TypeError, ValueError, com_error):
        pass  # Missing evidence is never eligible for an origin exception.
    return state


def _derived_origin_only(states, changes, original, *, wps_build=None):
    """Only a stale margin-derived coordinate may survive on the test host."""
    if not changes or not set(changes) <= _GRID_ORIGINS.keys():
        return False
    from docx.oxml.ns import qn
    from lxml.etree import XMLParser, fromstring

    with ZipFile(BytesIO(original)) as archive:
        settings = fromstring(archive.read("word/settings.xml"), XMLParser(resolve_entities=False, no_network=True))
        if any(next(settings.iter(qn("w:" + name)), None) is not None for name in (
                "drawingGridHorizontalOrigin", "drawingGridVerticalOrigin", "doNotUseMarginsForDrawingGridOrigin")):
            return False
    samples = [states.get(when) for when in _MOMENTS]
    for sample in samples:
        if not complete_grid_state(sample) or not sample["grid"]["GridOriginFromMargin"]:
            return False
    before, written, immediate, final = samples
    # On this build, fresh hidden hosts open even custom-margin files at
    # 90/72 pt. Reopening both the original and the restored package reproduces
    # that pair. Require the full observed transition, never an arbitrary offset.
    cached_default = (
        wps_build == "12.1.0.30321"
        and set(changes) == {k for k, axis in _GRID_ORIGINS.items()
                             if before["page"][axis] != written["page"][axis]}
        and all(s["objects"] == [0, 0] for s in samples)
        and before["grid"] == dict(GridOriginHorizontal=90, GridOriginVertical=72,
                                   GridDistanceHorizontal=9, GridDistanceVertical=9,
                                   GridSpaceBetweenHorizontalLines=1, GridSpaceBetweenVerticalLines=1,
                                   GridOriginFromMargin=True, SnapToGrid=True)
        and all(written["grid"][k] == immediate["grid"][k] == final["grid"][k]
                == (written["page"][axis] if k in changes else before["grid"][k])
                for k, axis in _GRID_ORIGINS.items())
    )
    if set(changes) != {k for k in _GRID_ORIGINS if any(s["grid"][k] != before["grid"][k]
                                                       for s in (immediate, final))} or any(
            s["page"] != before["page"] or s.get("objects") != before["objects"] for s in (immediate, final)):
        return False
    for key in _DRAWING_GRID_FIELDS:
        if key not in _GRID_ORIGINS:
            if any(s["grid"][key] != before["grid"][key] for s in samples[1:]):
                return False
            continue
        axis = _GRID_ORIGINS[key]
        if not cached_default and any(abs(s["grid"][key] - s["page"][axis]) >= 0.011 for s in (before, written)):
            return False
        if key in changes and before["page"][axis] == written["page"][axis]:
            return False
        if any(s["grid"][key] not in (before["grid"][key], written["grid"][key]) for s in (immediate, final)):
            return False
    return True


def audit_undo(result, original, restored, allowed_fonts, *, grid_planned, corpus, applied_package=None):
    """Evaluate all independent observations before deciding whether to retain the copy."""
    evidence = result["undo_evidence"] = undo_evidence(original, restored)
    states = result.get("grid_states", {})
    before, _, immediate, final = [states.get(k, {}).get("grid") for k in _MOMENTS]
    if grid_planned:
        result.update(drawing_grid_undo_evidence(before, immediate, final))
    grid_ok = not grid_planned or result["undo_drawing_grid_readback_matches"]
    with ZipFile(BytesIO(original)) as a, ZipFile(BytesIO(restored)) as b:
        names = set(a.namelist())
        outside_ok = (names == set(b.namelist()) and len(names) == len(a.namelist()) == len(b.namelist())
                      and all(a.read(n) == b.read(n) for n in names if not n.startswith("word/")))
    method = None
    if outside_ok and evidence["word_parts_match"]:
        method = "word_parts_exact"
    elif outside_ok and evidence["redundant_table_row_margin_only"]:
        method = "redundant_row_margin_only"
    elif allowed_fonts and undo_font_registration_only(original, restored, allowed_fonts):
        method = "planned_font_registration_only"
    elif (outside_ok and allowed_fonts and evidence["other_changed_part_count"] == 0
          and evidence["changed_parts"] == ["word/document.xml", "word/fontTable.xml"]
          and undo_row_margin_and_font_registration_only(original, restored, allowed_fonts)):
        method = "redundant_row_margin_and_planned_font_registration"
    elif (outside_ok and allowed_fonts and applied_package is not None and result.get("window_hidden_and_bound") is True
          and result.get("structure_verified") is True and result.get("live_artifact_phase") == "after_apply_before_undo"
          and result.get("live_artifact_sha256") == sha256(applied_package).hexdigest()
          and evidence["other_changed_part_count"] == 0
          and evidence["changed_parts"] == ["word/document.xml", "word/fontTable.xml"]
          and undo_picture_extent_and_font_registration_only(original, applied_package, restored, allowed_fonts)):
        method = "verified_picture_effect_extent_and_planned_font_registration"
    elif (grid_planned and valid_drawing_grid_snapshot(before)
          and all(before["GridSpaceBetween" + axis + "Lines"] == 1 for axis in ("Horizontal", "Vertical"))
          and _display_defaults_only(original, restored, allowed_fonts)):
        method = "verified_wps_drawing_grid_defaults"
    result.update(undo_verification_method=method, undo_package_restored=bool(method),
                  undo_content_and_format_restored=bool(method), single_undo_restored=False)
    if not result["undo_disk_copy_unchanged"] or not result["undo_call_succeeded"] or not method:
        result["reason"] = ("undo_disk_changed" if not result["undo_disk_copy_unchanged"]
                            else "undo_call_failed" if not result["undo_call_succeeded"] else "undo_package_changed")
        return False
    if grid_planned:
        baseline = states.get("before_write", {})
        if not all(complete_grid_state(states.get(k)) for k in _MOMENTS) or any(
                states.get(k, {}).get("page") != baseline["page"] or
                states.get(k, {}).get("objects") != baseline.get("objects") for k in _MOMENTS[2:]):
            result["reason"] = "undo_page_or_objects_changed"
            return False
    flag_ok = result["undo_saved_flag_matches"]
    if not grid_ok:
        result["reason"] = "undo_drawing_grid_" + result["undo_drawing_grid_status"]
        result["strict_undo_status"] = "UNKNOWN"
        if (not corpus or not flag_ok or
                not _derived_origin_only(states, result.get("undo_drawing_grid_changed_properties"), original,
                                         wps_build=result.get("wps_build"))):
            return False
        result.update(status="PASS_WITH_WARNING", accepted_warning="margin_derived_grid_origin")
        return True
    record_verified_undo(result)
    result["strict_undo_status"] = (
        "NOT_EXACT" if flag_ok and method == "verified_picture_effect_extent_and_planned_font_registration"
        else "PASS" if flag_ok else "PARTIAL"
    )
    if corpus and not flag_ok:
        if result.get("undo_saved_flag_before_write") is not True or result.get("undo_saved_flag_after_undo") is not False:
            return False
        result.update(status="PASS_WITH_WARNING", accepted_warning="wps_saved_flag_changed")
    return True


def record_verified_undo(result):
    """Separate document restoration from the application's dirty marker."""
    result["undo_content_and_format_restored"] = True
    result["single_undo_restored"] = result["undo_saved_flag_matches"]
    if not result["single_undo_restored"]:
        result.update(status="PARTIAL", phase="verify_undo_saved_flag", reason="wps_saved_flag_changed")


def retryable_formal_snapshot(reply):
    evidence = reply.get("evidence", {})
    return (reply.get("status") == "FAIL"
            and reply.get("phase") in {"preflight", "before_write"}
            and reply.get("error_code") in {"WPS_DOCUMENT_CHANGED_DURING_FORMAT", "WPS_NATIVE_DOCUMENT_CHANGED"}
            and evidence.get("write_attempted") is False
            and evidence.get("save_called") is False
            and evidence.get("ownership_lost") is False)


def read_verification_profile(path):
    """Use an explicit data-only profile, never a user database or production service."""
    from docxtool.document.configuration.validation import validate_format_config
    from docxtool.wps_server.format_config import execution_profile

    if path is None:
        return execution_profile(None)
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("invalid verification profile")
    return validate_format_config(execution_profile(raw))


def verify_background_structure(source, target, plan, *, preservation_records=()):
    """Compatibility entry for direct diagnostics with already parsed fixtures."""
    from apps.wps.control.native_structure_receipt import freeze_native_structure, verify_native_structure

    if not isinstance(source, bytes):
        buffer = BytesIO()
        source.save(buffer)
        source = buffer.getvalue()
    expected = freeze_native_structure(plan, preservation_records=preservation_records)
    verify_native_structure(source, target, expected)
    return expected.preserve_section_layout


def run(input_path, selected, page_box_trial, pdf, *, strict_source_trial=False, live_only=False, refresh_probe=False,
        formal_route=False, format_config=None, corpus_scope=None, mixed_readback=False, grid_factor=None,
        write_fast_path=False, wide_body_groups=False, paragraph_delta_mode=None):
    if grid_factor is not None and (not formal_route or grid_factor not in GRID_FACTORS or
                                    corpus_scope is not None or selected is not None or pdf or refresh_probe or mixed_readback):
        raise ValueError("grid probe requires a separate, live-only whole-document test")
    if formal_route:
        strict_source_trial = True
        live_only = True
    original = input_path.resolve(strict=True)
    suffix = original.suffix.casefold()
    if not original.is_file() or suffix not in ((".docx", ".doc", ".wps") if live_only else (".docx",)):
        raise ValueError("unsupported input format")
    sys.path.insert(0, str(ROOT / "src"))
    from docx import Document
    from win32com.client import DispatchBaseClass
    from win32com.client.dynamic import CDispatch
    from apps.wps.control.document_transaction import DocumentTransactionManager
    from apps.wps.control.flat_opc import flat_opc_to_docx
    from apps.wps.control.format_current_document import format_current_document
    from apps.wps.control.logging_adapter import configure_wps_logging, log_event
    from apps.wps.control.native_format_routes import log_cleanup_decisions
    from apps.wps.control.native_format_plan import NativeFormatPlanError, build_native_format_plan, native_planned_font_names
    from apps.wps.control.native_structure_receipt import freeze_native_structure, verify_native_structure
    from apps.wps.control.transactions.models import DocumentTransactionError, sha256_file
    from apps.wps.control.transactions.native import native_document_identity

    from docxtool.document.verification.web_output import web_profile_fingerprint

    profile = read_verification_profile(format_config)
    source_hash = sha256_file(original)
    base = ROOT / "local_recycle/test-runs/wps-native-background"
    base.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix="run-", dir=str(base))).resolve()
    copy = workspace / ("candidate" + suffix)
    shutil.copyfile(original, copy)
    if sha256_file(copy) != source_hash or sha256_file(original) != source_hash:
        raise BackgroundBlocked("input_changed_during_copy")
    log_dir = configure_wps_logging(workspace)
    request_id = "background-" + uuid.uuid4().hex
    result = {"status": "FAIL", "mode": "background", "run_id": workspace.name,
              "request_id": request_id, "recognition_relay": "local_test_double", "plugin_acceptance": False,
              "execution_input_sha256": source_hash, "profile_sha256": web_profile_fingerprint(profile),
              "format_profile_source": "explicit_override" if format_config is not None else "wps_system_default"}
    if corpus_scope is not None:
        from scripts.document_corpus_identity import candidate_identity

        result.update(candidate_identity(), corpus_scope=dict(corpus_scope))
    if grid_factor:
        result["grid_factor"] = grid_factor
    session = OwnedWps(copy)
    operation = None
    settled = False
    keep_open = False
    started = time.monotonic()

    def code_for_error(exc):
        if isinstance(exc, (DocumentTransactionError, NativeFormatPlanError)):
            return exc.code
        if isinstance(exc, BackgroundBlocked):
            return "WPS_DOCUMENT_CHANGED_DURING_FORMAT"
        return "WPS_NATIVE_HOST_FAILURE"

    try:
        result["phase"] = "host_ownership"
        doc = session.open()
        session.check_target()
        result["window_hidden_and_bound"] = True
        import win32api
        info = win32api.GetFileVersionInfo(session.processes[session.pid][1], "\\")
        result["wps_build"] = ".".join(str(part) for key in ("FileVersionMS", "FileVersionLS")
                                       for part in (info[key] >> 16, info[key] & 65535))
        result["phase"] = "prepare"
        durations = result["timings_ms"] = {"snapshot": 0}
        result["snapshot_count"] = 0

        def elapsed(tick):
            return round((time.monotonic() - tick) * 1000, 3)

        def read_xml():
            tick = time.monotonic()
            try:
                return doc.WordOpenXML
            finally:
                result["snapshot_count"] += 1
                durations["snapshot"] += elapsed(tick)

        preparation_start = time.monotonic()
        identity = native_document_identity(copy)
        baseline = sha256_file(copy)
        normalize = normalize_known_wps_row_margins if live_only and strict_source_trial and not formal_route else lambda text: text
        transactions = DocumentTransactionManager(log_dir)

        coverage = None

        def prepare():
            nonlocal coverage
            saved_before_capture = doc.Saved is True
            rows = snapshot_rows(doc, identity)
            previous_xml = normalize(read_xml())
            for _ in range(4):
                xml = normalize(read_xml())
                if xml == previous_xml or (formal_route and live_only and same_live_snapshot(xml, previous_xml)):
                    break
                previous_xml = xml
            else:
                raise BackgroundBlocked("snapshot_unstable")
            revision = digest(xml)
            snapshot = workspace / "snapshot.docx"
            snapshot.write_bytes(flat_opc_to_docx(xml))
            session.check_target()
            rendered = format_current_document(
                str(snapshot), str(workspace / "engine-reference.docx"), operation_id=uuid.uuid4().hex,
                log_dir=log_dir, request_id=request_id, host_snapshot=rows,
                selected_host_paragraph_indexes=selected, capture_native_provenance=True,
                strict_source_trial=strict_source_trial, format_config=profile,
                recognition_relay=lambda document, _kind: document,
            )
            preservation = []
            decisions = Counter()
            plan = build_native_format_plan(
                snapshot, rendered.output_path, rendered.export_stats, host_snapshot=rows,
                normal_language_provenance={"config":profile,"saved": saved_before_capture and doc.Saved is True,
                    "filename":copy,"digest":baseline} if formal_route else None,
                document_identity=identity, host_generation=1, document_revision=revision,
                selected_host_paragraph_indexes=selected,
                enable_verified_page_boxes=(selected is None if formal_route else page_box_trial),
                enable_native_grid=(page_box_trial or formal_route) and selected is None,
                enable_direct_cleanup=bool(formal_route and live_only and not refresh_probe and not grid_factor),
                template_cleanup=True,  # Only effective when the formal batch cleanup above is enabled.
                soft_break_format=formal_route,  # Real hidden harness loads the matching source Writer.
                cleanup_decisions=decisions,
                table_format=profile.get("table_format"), chinese_line_break=profile.get("chinese_line_break"),
                preservation_log=preservation,
            )
            log_cleanup_decisions(decisions, request_id)
            if grid_factor:
                plan = grid_factor_plan(plan, grid_factor)
                preservation = []
            expected = freeze_native_structure(plan, preservation_records=preservation)
            if formal_route and live_only and selected is None and not grid_factor:
                coverage = WriteCoverage(rows, plan, preservation)
            result["default_language_coverage"] = {"contract": plan.get("normal_language"), "saved_before": saved_before_capture, "decision": [x for x in preservation if x.get("property_origin") == "east_asia_default"]}
            result["table_count"] = len(plan.get("tables", ()))
            if plan.get("preserve_body_objects"):
                result["preserved_body_objects_planned"] = True
            operation = transactions.prepare_native(
                copy, request_id=request_id, generation=1, revision=revision,
                snapshot_path=snapshot, document_identity=identity, expected_source_sha256=baseline,
            )
            binding = {"request_id": request_id, "source_path": copy, "generation": 1,
                       "revision": revision, "document_identity": identity}
            return xml, snapshot, plan, operation, binding, expected

        xml, snapshot, plan, operation, binding, expected = prepare()
        durations["prepare"] = elapsed(preparation_start)
        proposed = None

        def capture_binding_change(stage, expected, actual):
            names = {"word/document.xml", "word/settings.xml", "word/styles.xml",
                     "word/fontTable.xml", "word/numbering.xml", "docProps/core.xml",
                     "word/_rels/document.xml.rels"}
            expected_package = flat_opc_to_docx(expected)
            actual_package = flat_opc_to_docx(actual)
            if stage in {"verify_structure", "before_commit"}:
                # Preserve both already-read packages for the isolated probe.
                (workspace / "structure-binding-expected.docx").write_bytes(expected_package)
                (workspace / "structure-binding-observed.docx").write_bytes(actual_package)
            elif stage in {"preflight", "before_write", "before_save", "host_preflight_readback", "host_post_save_readback"}:
                (workspace / ("retry-binding-expected.docx" if result.get("snapshot_retry_count") else "binding-expected.docx")).write_bytes(expected_package)
                (workspace / ("retry-binding-observed.docx" if result.get("snapshot_retry_count") else "binding-observed.docx")).write_bytes(actual_package)
            with ZipFile(BytesIO(expected_package)) as left, ZipFile(BytesIO(actual_package)) as right:
                old = {item.filename: item.CRC for item in left.infolist()}
                new = {item.filename: item.CRC for item in right.infolist()}
                changed = {name for name in old.keys() | new.keys() if old.get(name) != new.get(name)}
            result["binding_evidence"] = {
                "checkpoint": stage,
                "changed_parts": sorted(changed & names),
                "other_changed_part_count": len(changed - names),
                "redundant_table_row_margin_only": changed == {"word/document.xml"} and
                binding_diff_is_redundant_row_margin(expected_package, actual_package),
            }

        def check(details):
            session.check_target()
            expected = xml if details.get("requireRevision") else proposed
            if details.get("phase") != "after_save" and expected is not None:
                actual = normalize(read_xml())
                if actual != expected and not (formal_route and live_only and same_live_snapshot(actual, expected)):
                    capture_binding_change(details.get("phase"), expected, actual)
                    raise BackgroundBlocked("bound_snapshot_changed")
            return True

        def verify_structure(details):
            tick = time.monotonic()
            try:
                return verify_bound_structure(details)
            finally:
                durations["structure"] = elapsed(tick)

        def verify_bound_structure(details):
            nonlocal proposed
            proposed = details["wordOpenXml"]
            check({"phase": "verify_structure"})
            proposed_package = flat_opc_to_docx(proposed)
            try:
                verify_native_structure(snapshot.read_bytes(), Document(BytesIO(proposed_package)), expected)
                if expected.preserve_section_layout:
                    result["preserved_section_layout_verified"] = True
                if expected.preserve_body_objects:
                    result["preserved_body_objects_verified"] = True
            except NativeFormatPlanError as exc:
                result["structure_error_code"] = exc.code
                result["structure_evidence"] = exc.evidence or {}
                (workspace / "rejected-before-save.docx").write_bytes(proposed_package)
                raise
            return True

        def before_save(details):
            nonlocal proposed
            proposed = details["wordOpenXml"]
            check({"phase": "before_save"})
            receipt = transactions.start_native_commit(operation.operation_id, **binding)
            return {"status": receipt.state}

        host_writing = False
        saved_before_write = None

        def grid_planned():
            return formal_route and live_only and (bool(grid_factor) or corpus_scope is not None or
                                                   any(row.get("text_grid") for row in plan.get("sections", ())))

        def observe_snapshot(value):
            expected = proposed if proposed is not None else (None if host_writing else xml)
            if (expected is not None and value != expected and "binding_evidence" not in result
                    and not (formal_route and live_only and same_live_snapshot(value, expected))):
                phase = "before_save" if proposed is not None else "host_preflight_readback"
                capture_binding_change(phase, expected, value)

        def checkpoint(details):
            nonlocal host_writing, saved_before_write
            name = details.get("checkpoint")
            if name == "write_started":
                session.check_target()
                host_writing = True
                saved_before_write = bool(doc.Saved)
                if grid_planned():
                    result["grid_states"] = {"before_write": grid_state(doc)}
            if name == "native_stage_completed":
                durations["write_" + details["stage"]] = details["duration_ms"]
            elif name == "direct_format_cleanup":
                durations["direct_format_cleanup"] = details["duration_ms"]
                result["direct_format_cleanup"] = {k: v for k, v in details.items() if k.endswith("_count") or k == "state"}
            elif name == "preflight_passed":
                durations["preflight"] = details["duration_ms"]
            elif name == "write_before_set_proof" and details.get("property_action") in {
                "paragraph_delta_shadow", "paragraph_delta_candidate",
            }:
                result["paragraph_delta_proof"] = {
                    "capture_ms": details["total_duration_ms"],
                    "ordinary_source_rows": details.get("eligible_count"),
                    "matching_noops": details["xml_readback_property_count"],
                    "native_comparisons": details["native_readback_property_count"],
                    "disagreements": details["xml_readback_disagreement_count"],
                    "skipped_getters": details["skipped_count"],
                }
            observe_final_checks(result, details)
            if probe and name in ("text_grid_written", "native_stage_completed"):
                grid_probe(details.get("stage", name))
            log_event("DEBUG", "host", "format.native.checkpoint",
                      "后台原位验证检查点", {"request_id": request_id, **details})

        probe = bool(grid_factor or (corpus_scope and corpus_scope.get("case") == "T0-04-02"))

        def grid_probe(stage):
            result.setdefault("grid_trace", []).append({"step": stage, **grid_state(doc)})

        for attempt in range(2 if formal_route else 1):
            bridge = ComBridge(doc, lambda v: isinstance(v, (CDispatch, DispatchBaseClass)), {
                "check": check, "check_target": session.check_target, "check_window": session.check_window,
                "verify_structure": verify_structure,
                "before_save": before_save, "checkpoint": checkpoint, "observe_snapshot": observe_snapshot,
                "normalize_snapshot": normalize,
                **({"grid_probe": grid_probe} if probe else {}),
            }, coverage=coverage)
            result["phase"] = "host_apply"
            if refresh_probe:
                session.check_target()
                doc.Application.ScreenUpdating = True  # Owned hidden copy only: exercise the foreground repaint policy.
            reply = run_writer(plan, bridge, code_for_error, save_to_disk=not live_only, refresh_paragraphs=refresh_probe,
                               bound_snapshot=xml if formal_route else None, mixed_readback=mixed_readback,
                               trusted_build=result["wps_build"] if mixed_readback else None,
                               write_fast_path=write_fast_path, wide_body_groups=wide_body_groups,
                               **({"paragraph_delta_mode": paragraph_delta_mode} if paragraph_delta_mode else {}))
            result["snapshot_count"] += bridge.snapshot_count
            durations["snapshot"] = round(durations["snapshot"] + bridge.snapshot_ms, 3)
            result["bridge_calls"] = bridge.calls
            result["readback_requested"] = "mixed" if mixed_readback else "native"
            if attempt or not formal_route or not retryable_formal_snapshot(reply):
                break
            transactions.finish_native(operation.operation_id, request_id=request_id,
                                       outcome="rolled_back", save_called=False, verified=True)
            settled = True
            result["first_snapshot_drift"] = result.pop("binding_evidence", None)
            result["snapshot_retry_count"] = 1
            log_event("INFO", "host", "format.native.snapshot.retry",
                      "后台原位验证：旧计划已结束，重新读取同一文档",
                      {"request_id": request_id, "stage": reply["phase"],
                       "wait_attempts": 1, "write_attempted": False})
            session.check_target()
            xml, snapshot, plan, operation, binding, expected = prepare()
            settled = False
        if refresh_probe:
            session.check_target()
            result["refresh_probe_screen_updating"] = bool(doc.Application.ScreenUpdating)
        reply.pop("op", None)
        result.update(reply)
        if coverage is not None:
            result["write_coverage"] = coverage.report(result)
        if result["status"] == "PASS":
            session.check_target()
            if result.get("structure_verified") and any(s.get("text_grid") for s in plan.get("sections", ())):
                result["verified_grid_counts"] = {
                    key: section["text_grid"][key] for section in plan["sections"] if section.get("text_grid")
                    for key in ("chars", "lines") if key in section["text_grid"]}
            if live_only:
                if not reply["result"]["applied"] or bridge.save_requested or sha256_file(copy) != baseline:
                    raise RuntimeError("live-only operation modified the disk file")
                result["disk_copy_unchanged"] = True
                result["live_document_dirty"] = not doc.Saved
                # Bind this exact post-apply, pre-Undo memory capture to its own receipt.
                # Never obtain acceptance evidence by saving or reopening the source file.
                live_package = flat_opc_to_docx(normalize(read_xml()))
                (workspace / "live-formatted.docx").write_bytes(live_package)
                result["live_artifact_sha256"] = sha256(live_package).hexdigest()
                result["live_artifact_phase"] = "after_apply_before_undo"
                if pdf:
                    # WPS export can add its own undo entry. Verify immediate Undo separately.
                    doc.ExportAsFixedFormat(str(workspace / "candidate.pdf"), 17)
                    if not (workspace / "candidate.pdf").is_file() or sha256_file(copy) != baseline:
                        raise RuntimeError("live PDF missing or source unexpectedly changed")
                elif reply["result"]["change_count"]:
                    result["phase"] = "verify_undo"
                    session.check_target()
                    ticking = time.monotonic()
                    if grid_planned():
                        result.setdefault("grid_states", {})["after_write"] = grid_state(doc)
                    result["undo_attempted"] = True
                    result["undo_call_succeeded"] = bool(doc.Undo(1))
                    result["undo_saved_flag_immediately_after_call"] = bool(doc.Saved)
                    if grid_planned():
                        result["grid_states"]["at_undo"] = grid_state(doc)
                    restored = flat_opc_to_docx(normalize(read_xml()))
                    if grid_planned():
                        result["grid_states"]["after_snapshot"] = grid_state(doc)
                    (workspace / "live-after-undo.docx").write_bytes(restored)
                    result["undo_disk_copy_unchanged"] = sha256_file(copy) == baseline
                    result["undo_saved_flag_before_write"] = saved_before_write
                    result["undo_saved_flag_after_undo"] = bool(doc.Saved)
                    result["undo_saved_flag_matches"] = (
                        saved_before_write is not None and result["undo_saved_flag_after_undo"] == saved_before_write
                        and result["undo_saved_flag_immediately_after_call"] == saved_before_write
                    )
                    accepted = audit_undo(result, snapshot.read_bytes(), restored,
                                          native_planned_font_names(plan) if formal_route else set(),
                                          grid_planned=grid_planned(),
                                          corpus=corpus_scope is not None or bool(grid_factor or paragraph_delta_mode),
                                          applied_package=live_package if formal_route else None)
                    durations["undo_and_checks"] = elapsed(ticking)
                    session.check_target()
                    if not accepted:
                        result.setdefault("strict_undo_status", "UNKNOWN")
                        raise RuntimeError("single Undo evidence incomplete")
            elif not doc.Saved:
                raise RuntimeError("save unconfirmed")
            transactions.finish_native(operation.operation_id, request_id=request_id,
                                       outcome="applied" if live_only else "committed",
                                       save_called=not live_only, verified=True)
            settled = True
            if pdf and not live_only:
                result["phase"] = "pdf"
                doc.ExportAsFixedFormat(str(workspace / "candidate.pdf"), 17)
                if not (workspace / "candidate.pdf").is_file():
                    raise RuntimeError("PDF not produced")
        elif not settled:
            keep_open = result["status"] == "UNKNOWN"
            saved = bridge.post_save_snapshots
            if (keep_open and result.get("phase") == "after_save" and
                    result.get("evidence", {}).get("property_action") == "after_save_snapshot" and
                    len(saved) == 2 and saved[0] != saved[1]):
                capture_binding_change("host_post_save_readback", *saved)
            if (not keep_open and result.get("error_code") == "WPS_NATIVE_DOCUMENT_CHANGED"
                    and result.get("phase") == "preflight" and not result.get("binding_evidence")):
                # The JS guard re-reads after the managed callback. The two
                # reads can straddle a WPS serialization change.
                session.check_target()
                observed = doc.WordOpenXML
                if observed != xml:
                    capture_binding_change("host_preflight_readback", xml, observed)
                elif "binding_evidence" not in result:
                    result["binding_evidence"] = {"checkpoint": "host_preflight_readback", "snapshot_matches": True}
            transactions.finish_native(operation.operation_id, request_id=request_id,
                                       outcome="recovery_required" if keep_open else "rolled_back",
                                       save_called=None if keep_open else False, verified=not keep_open)
            settled = True
    except BackgroundBlocked as exc:
        result.update(status="UNKNOWN" if operation is not None and not settled else "BLOCKED",
                      reason=str(exc))
    except Exception as exc:
        result.update(status="UNKNOWN" if operation is not None and not settled else "FAIL",
                      error_code=code_for_error(exc), error_type=type(exc).__name__)
        if isinstance(exc, NativeFormatPlanError):
            fields = ("section_index", "failure_reason", "source_footer_count", "block_index", "expected_part",
                      "observed_part", "previous_part", "next_part",
                      "target_footer_count", "page_box_plan_ready", "property_name",
                      "property_group", "host_paragraph_index", "property_origin", "property_action",
                      "source_index", "output_index", "reference_matches", "paragraph_count",
                      "expected_count", "observed_count", "expected_length", "actual_length", "raw_utf16_length",
                      "source_section_break", "terminal_form_feed", "binding_status", "offset_utf16")
            evidence = exc.evidence or {}
            result["evidence"] = {key: evidence[key] for key in fields if key in evidence}

    finally:
        if operation is not None and not settled:
            keep_open = True
            try:
                transactions.finish_native(operation.operation_id, request_id=request_id,
                                           outcome="recovery_required")
            except DocumentTransactionError:
                pass  # Existing durable journal remains recovery-required.
        if session.owned and not keep_open:
            try:
                session.close()
                result["host_closed"] = True
                result["closed_without_save"] = bool(live_only and sha256_file(copy) == source_hash)
                if live_only and not result["closed_without_save"]:
                    result.update(status="FAIL", reason="disk_changed_on_close")
            except Exception as exc:
                result.update(status="FAIL", cleanup_error_type=type(exc).__name__)
        result["host_candidate_process_count"] = session.candidate_count
        result["activation_process_counts"] = session.activation_inventory
        result["host_binding_method"] = session.binding_proof
        result["baseline_possible_writer_processes"] = session.possible_writer_count
        result["existing_editor_frames"] = session.existing_editor_frames
        result["host_preopen"] = session.preopen
        result["target_window_check_count"] = session.target_checks
        if session.binding_proof:
            result["target_window"] = {"hwnd": session.hwnd, "pid": session.pid,
                                       "process_created": session.processes[session.pid][2]}
        result["host_ownership_confirmed_at_start"] = session.owned or result.get("host_closed", False)
        result["recovery_required"] = keep_open
        result["host_retained_for_recovery"] = bool(keep_open and session.owned)
        try:
            result["input_unchanged"] = sha256_file(original) == source_hash
        except OSError:
            result["input_unchanged"] = None
        if result["input_unchanged"] is not True:
            result["status"] = "FAIL"
        result["strict_source_trial"] = strict_source_trial
        result["formal_route"] = formal_route and not grid_factor
        result["duration_ms"] = round((time.monotonic() - started) * 1000)
        result["safe_to_continue"] = bool(
            result.get("window_hidden_and_bound") and result.get("host_closed") and result.get("closed_without_save")
            and result["input_unchanged"] and not keep_open
            and result["status"] in {"PASS", "PASS_WITH_WARNING"})
        (workspace / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Read-only session preflight")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--format-config", type=Path, help="Read a data-only format_config JSON for this copy only")
    parser.add_argument("--selected-index", action="append", type=int)
    parser.add_argument("--page-box-trial", action="store_true")
    parser.add_argument("--strict-source-trial", action="store_true",
                        help="Test the Engine's strict preservation mode on the isolated copy")
    parser.add_argument("--pdf", action="store_true")
    parser.add_argument("--live-only", action="store_true", help="Apply and undo without saving the WPS copy")
    parser.add_argument("--formal-route", action="store_true", help="Match live official native planning without trial snapshot normalization")
    parser.add_argument("--paragraph-delta", choices=("baseline", "shadow", "candidate"),
                        help="Compare explicit ordinary paragraph reads on an isolated formal-route copy")
    parser.add_argument("--grid-factor", choices=GRID_FACTORS,
                        help="Isolate one variable in an independent unsaved copy. Not a corpus receipt.")
    parser.add_argument("--refresh-probe", action="store_true", help="Exercise native refresh calls in an owned hidden WPS copy")
    args = parser.parse_args()
    if args.refresh_probe and not args.live_only:
        parser.error("--refresh-probe requires --live-only")
    if not args.check and args.input is None:
        parser.error("--input is required unless --check is used")
    if args.paragraph_delta and (not args.formal_route or args.selected_index or args.grid_factor or args.refresh_probe):
        parser.error("--paragraph-delta requires a whole-document --formal-route run")
    try:
        if args.check:
            pids = live_wps_pids()
            candidates = isolation.admission(pids)
            frames = isolation.editor_frames(pids)
            result = {"status": "READY_FOR_PROBE", "mode": "background",
                      "plugin_acceptance": False, "existing_wps_process_count": len(pids),
                      "baseline_possible_writer_processes": len(candidates), "existing_editor_frames": len(frames)}
        else:
            result = run(args.input, args.selected_index, args.page_box_trial, args.pdf,
                         strict_source_trial=args.strict_source_trial, live_only=args.live_only, refresh_probe=args.refresh_probe,
                         formal_route=args.formal_route or bool(args.grid_factor), format_config=args.format_config,
                         **({"paragraph_delta_mode": args.paragraph_delta} if args.paragraph_delta else {}),
                         **({"grid_factor": args.grid_factor} if args.grid_factor else {}))
    except BackgroundBlocked as exc:
        result = {"status": "BLOCKED", "mode": "background", "reason": str(exc)}
    except Exception as exc:
        result = {"status": "FAIL", "mode": "background", "error_type": type(exc).__name__}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if (result["status"] in {"PASS", "READY_FOR_PROBE"} or
                 ((args.grid_factor or args.paragraph_delta) and result.get("safe_to_continue"))) else 2


if __name__ == "__main__":
    raise SystemExit(main())
