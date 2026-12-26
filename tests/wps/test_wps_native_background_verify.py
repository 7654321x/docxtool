"""Developer runner isolation and real Node-to-host adapter contract tests."""
from contextlib import nullcontext
import json
from io import BytesIO
from zipfile import ZipFile
import shutil
import sys
from types import ModuleType

import pytest

from scripts import wps_native_background_verify as runner


@pytest.mark.parametrize("variant", [
    "derived", "clean", "float_drift", "custom", "lost", "disk", "page", "shape", "standalone",
    "unknown", "dirty", "both", "failed", "non_word", "grid_distance", "explicit_origin",
    "unreadable_objects", "missing_written", "invalid_margin", "missing_flag",
])
def test_undo_gate_preserves_exact_result_and_all_observations(variant):
    from docx import Document
    from docx.oxml import OxmlElement

    doc = Document()
    doc.add_paragraph("test")
    if variant == "explicit_origin":
        doc.settings.element.append(OxmlElement("w:drawingGridHorizontalOrigin"))
    buf = BytesIO()
    doc.save(buf)
    source = actual = buf.getvalue()
    if variant in ("lost", "non_word"):
        damaged = BytesIO()
        with ZipFile(BytesIO(source)) as z, ZipFile(damaged, "w") as out:
            for part in z.namelist():
                change = part == ("word/document.xml" if variant == "lost" else "docProps/core.xml")
                raw = z.read(part)
                if change:
                    raw = raw.replace(b">test<", b">lost<") if variant == "lost" else raw + b" "
                out.writestr(part, raw)
        actual = damaged.getvalue()

    def sample(margin, origin):
        page = dict.fromkeys(runner._PAGE_FIELDS, 72)
        page["LeftMargin"] = margin
        grid = dict.fromkeys(runner._DRAWING_GRID_NUMBERS, 1)
        grid.update(GridOriginFromMargin=variant != "custom", SnapToGrid=False, GridOriginHorizontal=origin,
                    GridOriginVertical=72)
        return {"grid": grid, "page": page, "objects": [0, 0]}

    origin = 90 if variant in ("clean", "dirty", "unreadable_objects", "missing_written", "invalid_margin") else 79.4
    states = dict(zip(runner._MOMENTS, (sample(90, 90), sample(79.4, 79.4), sample(90, origin), sample(90, origin))))
    final = states["after_snapshot"]
    if variant == "float_drift":
        final["grid"]["GridOriginHorizontal"] = 79.39
    if variant == "unknown":
        states["after_write"]["grid"] = None
    if variant == "missing_written":
        states.pop("after_write")
    if variant == "unreadable_objects":
        for state in states.values():
            state["objects"] = None
    if variant == "invalid_margin":
        states["after_write"]["page"]["TopMargin"] = float("nan")
    if variant == "missing_flag":
        states["after_write"]["grid"]["GridOriginFromMargin"] = 0
    if variant == "page":
        final["page"]["TopMargin"] = 74
    if variant == "shape":
        final["objects"] = [1, 0]
    if variant == "grid_distance":
        final["grid"]["GridDistanceHorizontal"] = 2
    flag = variant not in ("dirty", "both")
    row = dict(status="PASS", grid_states=states, undo_call_succeeded=variant != "failed",
               undo_disk_copy_unchanged=variant != "disk", undo_saved_flag_before_write=True,
               undo_saved_flag_after_undo=flag, undo_saved_flag_matches=flag)
    accepted = runner.audit_undo(row, source, actual, set(), grid_planned=True, corpus=variant != "standalone")
    assert accepted is (variant in ("derived", "clean", "dirty"))
    assert row["single_undo_restored"] is (variant == "clean")
    assert row["undo_package_restored"] is (variant not in ("lost", "non_word"))
    if variant in ("derived", "dirty"):
        assert row["status"] == "PASS_WITH_WARNING" and row["strict_undo_status"] != "PASS"
    if variant == "lost":
        assert not row["undo_drawing_grid_readback_matches"] and not row["undo_content_and_format_restored"]


@pytest.mark.parametrize("variant", [
    "cached", "single_axis", "wrong_axis", "stale_axis", "wrong_build", "origin", "object", "written",
    "immediate", "explicit", "outside_corpus",
])
def test_hidden_default_origin_requires_the_observed_pair_and_full_evidence(variant):
    from docx import Document
    from docx.oxml import OxmlElement

    doc = Document()
    if variant == "explicit":
        doc.settings.element.append(OxmlElement("w:drawingGridVerticalOrigin"))
    buf = BytesIO()
    doc.save(buf)
    states = {}
    for moment in runner._MOMENTS:
        x, y = (90, 72) if moment == "before_write" else (79.4, 104.9)
        page = dict.fromkeys(runner._PAGE_FIELDS, 72)
        page.update(LeftMargin=79.4 if moment == "after_write" else 56.7,
                    TopMargin=104.9 if moment == "after_write" else 96.4)
        grid = dict(GridOriginHorizontal=x, GridOriginVertical=y, GridDistanceHorizontal=9, GridDistanceVertical=9,
                    GridSpaceBetweenHorizontalLines=1, GridSpaceBetweenVerticalLines=1,
                    GridOriginFromMargin=True, SnapToGrid=True)
        states[moment] = dict(grid=grid, page=page, objects=[int(variant == "object"), 0])
    if variant == "origin":
        states["before_write"]["grid"]["GridOriginHorizontal"] = 89.99
    if variant == "written":
        states["after_write"]["page"]["TopMargin"] = 105
    if variant == "immediate":
        states["at_undo"]["grid"]["GridOriginHorizontal"] = 90
    if variant in ("single_axis", "wrong_axis", "stale_axis"):
        if variant != "wrong_axis":
            states["after_write"]["page"]["TopMargin"] = 96.4
        for when in runner._MOMENTS[1:]:
            states[when]["grid"]["GridOriginVertical"] = 72
        if variant == "stale_axis":
            states["after_write"]["grid"]["GridOriginVertical"] = 96.4
    row = dict(grid_states=states, wps_build="unknown" if variant == "wrong_build" else "12.1.0.30321",
               undo_call_succeeded=True, undo_disk_copy_unchanged=True, undo_saved_flag_matches=True)
    ok = runner.audit_undo(row, buf.getvalue(), buf.getvalue(), set(), grid_planned=True,
                           corpus=variant != "outside_corpus")
    assert ok is (variant in ("cached", "single_axis"))
    assert row["strict_undo_status"] == "UNKNOWN" and not row["single_undo_restored"]
    if ok:
        assert row["accepted_warning"] == "margin_derived_grid_origin"


@pytest.mark.parametrize("factor", runner.GRID_FACTORS)
def test_single_factor_probe_never_combines_page_grid_and_style_mutations(factor):
    plan = dict(kind="wps_native_format_plan", schema_version=1, document_identity="a", document_revision="b",
                host_generation=1, scope_mode="whole", paragraphs=[{"source_index": 0}], page_boxes=[{}],
                sections=[dict(section_index=0, format={"LeftMargin": 90, "PageWidth": 630, "HeaderDistance": 1},
                               text_grid={"lines": 22})],
                styles=[dict(style_id="Normal", source_exists=True, font={"Size": 16}, format={"Alignment": 3},
                             source_alignment=3, gallery={"QuickStyle": True})])
    before = json.dumps(plan)
    probe = runner.grid_factor_plan(plan, factor)
    assert not probe["paragraphs"] and "page_boxes" not in probe and json.dumps(plan) == before
    assert probe["sections"][0]["format"] == {"paper": {"PageWidth": 630}, "margins": {"LeftMargin": 90}}.get(factor, {})
    assert ("text_grid" in probe["sections"][0]) is (factor == "text_grid")
    if factor == "styles":
        assert probe["styles"] == plan["styles"]
    elif factor == "text_grid":
        normal, = probe["styles"]
        assert not (normal["font"] or normal["format"] or normal["gallery"] or "source_alignment" in normal)
    else:
        assert not probe["styles"]
    with pytest.raises(runner.BackgroundBlocked):
        runner.grid_factor_plan(dict(plan, sections=[]), factor)
    with pytest.raises(ValueError, match="separate"):
        runner.run(None, None, False, False, formal_route=True, grid_factor=factor, corpus_scope={"case": "X"})


@pytest.mark.parametrize(
    ("fields", "evidence", "expected"),
    [
        ({}, {}, True),
        ({"phase": "before_write", "error_code": "WPS_NATIVE_DOCUMENT_CHANGED"}, {}, True),
        ({"phase": "after_write"}, {}, False),
        ({"status": "UNKNOWN"}, {}, False),
        ({"error_code": "WPS_NATIVE_PROPERTY_UNSUPPORTED"}, {}, False),
        ({}, {"write_attempted": True}, False),
        ({}, {"save_called": True}, False),
        ({}, {"ownership_lost": True}, False),
        ({}, {"write_attempted": None}, False),
    ],
)
def test_formal_snapshot_retry_only_before_any_write(fields, evidence, expected):
    reply = {
        "status": "FAIL",
        "phase": "preflight",
        "error_code": "WPS_DOCUMENT_CHANGED_DURING_FORMAT",
        "evidence": {"write_attempted": False, "save_called": False, "ownership_lost": False, **evidence},
        **fields,
    }
    assert runner.retryable_formal_snapshot(reply) is expected


def test_redundant_table_margin_diagnostic_does_not_equate_real_edits_or_other_parts():
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    margins = ('<w:tblCellMar><w:top w:w="0" w:type="dxa"/><w:left w:w="108" w:type="dxa"/>'
               '<w:bottom w:w="0" w:type="dxa"/><w:right w:w="108" w:type="dxa"/></w:tblCellMar>')
    matching = f"<w:tblPrEx>{margins}</w:tblPrEx>"
    def package(row="", text="cell", attachment=b"original"):
        buffer = BytesIO()
        with ZipFile(buffer, "w") as z:
            z.writestr("word/document.xml", f'<w:document xmlns:w="{w}"><w:body><w:tbl>'
                       f'<w:tblPr>{margins}</w:tblPr><w:tr>{row}<w:tc><w:p><w:r><w:t>{text}'
                       '</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
            z.writestr("word/media/image.png", attachment)
        return buffer.getvalue()
    expected = package(matching)
    compare = runner.binding_diff_is_redundant_row_margin
    assert compare(expected, package())
    assert not compare(expected, expected)
    assert not compare(expected, package(text="changed"))
    assert not compare(expected, package(attachment=b"changed"))
    assert not compare(package(matching.replace('w:w="108"', 'w:w="109"', 1)), package())
    assert not compare(package(matching.replace("</w:tblPrEx>", "<w:tblInd/></w:tblPrEx>")), package())
    assert runner.undo_evidence(expected, package())["redundant_table_row_margin_only"]

    border = '<w:tblBorders><w:top w:val="single" w:sz="4"/></w:tblBorders>'
    bordered = f"<w:tblPrEx>{border}{margins}</w:tblPrEx>"
    border_only = f"<w:tblPrEx>{border}</w:tblPrEx>"
    assert compare(package(bordered), package(border_only))
    assert compare(package(border_only), package(bordered))
    assert not compare(package(bordered), package())
    assert not compare(package(bordered), package(border_only.replace('w:sz="4"', 'w:sz="6"')))
    assert not compare(package(bordered.replace('w:w="108"', 'w:w="109"', 1)), package(border_only))

    def flat(row, **kw):
        with ZipFile(BytesIO(package(row, **kw))) as z:
            main = z.read("word/document.xml").decode()
        return ('<pkg:package xmlns:pkg="http://schemas.microsoft.com/office/2006/xmlPackage">'
                '<pkg:part pkg:name="/word/document.xml"><pkg:xmlData>'
                f'{main}</pkg:xmlData></pkg:part></pkg:package>')

    assert runner.same_live_snapshot(flat(bordered), flat(border_only))
    assert not runner.same_live_snapshot(flat(bordered), flat(border_only, text="changed"))
    assert not runner.same_live_snapshot(
        flat(bordered), flat(border_only.replace('w:sz="4"', 'w:sz="6"')),
    )
    assert not runner.same_live_snapshot(
        flat(bordered + "<w:tblPrEx/>"), flat(border_only + "<w:tblPrEx/>"),
    )


def test_undo_metadata_difference_remains_unconfirmed_and_private_names_are_redacted():
    def package(extra=False):
        buffer = BytesIO()
        with ZipFile(buffer, "w") as z:
            z.writestr("word/document.xml", "<document/>")
            z.writestr("word/settings.xml", "<modified/>" if extra else "<settings/>")
            if extra:
                z.writestr("word/fontTable.xml", "<fonts/>")
                z.writestr("word/media/private-image.png", b"private")
        return buffer.getvalue()

    before, after = package(), package(True)
    assert runner.equivalent_undo_packages(before, before)
    assert not runner.equivalent_undo_packages(before, after)
    assert runner.undo_evidence(before, after) == {
        "word_parts_match": False,
        "changed_parts": ["word/fontTable.xml", "word/settings.xml"],
        "other_changed_part_count": 1,
        "redundant_table_row_margin_only": False,
    }


@pytest.mark.parametrize(("trial", "formal", "refresh"), [
    (False, False, False), (True, False, False), (False, True, False), (False, True, True),
])
def test_strict_source_mode_is_explicit_on_the_developer_runner(monkeypatch, capsys, trial, formal, refresh):
    args = ["verify", "--input", "scratch.docx"]
    if trial:
        args.append("--strict-source-trial")
    if formal:
        args.append("--formal-route")
    if refresh:
        args.extend(["--live-only", "--refresh-probe"])
    monkeypatch.setattr(sys, "argv", args)
    seen = []
    def run(path, selected, boxes, pdf, *, strict_source_trial, live_only, refresh_probe, formal_route, format_config):
        assert format_config is None
        assert live_only is refresh and refresh_probe is refresh
        assert formal_route is formal
        seen.append((path.name, strict_source_trial))
        return {"status": "PASS"}
    monkeypatch.setattr(runner, "run", run)
    runner.main()
    assert seen == [("scratch.docx", trial)]
    assert json.loads(capsys.readouterr().out)["status"] == "PASS"


def test_developer_runner_has_no_fixed_animation_interval_option(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["verify", "--input", "scratch.docx", "--animation-interval-ms", "150"])
    with pytest.raises(SystemExit) as invalid:
        runner.main()
    assert invalid.value.code == 2
    assert "unrecognized arguments: --animation-interval-ms 150" in capsys.readouterr().err


@pytest.mark.parametrize(("safe", "exit_code"), [(True, 0), (False, 2)])
def test_paragraph_delta_experiment_reports_only_verified_warning_as_safe(monkeypatch, capsys, safe, exit_code):
    monkeypatch.setattr(sys, "argv", ["verify", "--input", "scratch.docx", "--formal-route", "--paragraph-delta", "baseline"])

    def run(path, selected, boxes, pdf, *, paragraph_delta_mode, **kwargs):
        assert paragraph_delta_mode == "baseline" and kwargs["formal_route"] is True
        return {"status": "PASS_WITH_WARNING" if safe else "UNKNOWN", "safe_to_continue": safe}

    monkeypatch.setattr(runner, "run", run)
    assert runner.main() == exit_code
    assert json.loads(capsys.readouterr().out)["safe_to_continue"] is safe


def test_session_process_guard_distinguishes_other_sessions():
    rows = [
        ["python.exe", "11", "Console", "1", "100 K"],
        ["wps.exe", "12", "Console", "1", "100 K"],
        ["WPS.EXE", "13", "RDP", "2", "100 K"],
        ["et.exe", "14", "Console", "1", "100 K"],
    ]
    assert runner.session_wps_pids(rows, 11) == {12}
    with pytest.raises(runner.BackgroundBlocked, match="process_session_unverified"):
        runner.session_wps_pids(rows, 99)
    with pytest.raises(runner.BackgroundBlocked, match="process_list_unverified"):
        runner.session_wps_pids(rows + [["unknown"]], 11)


def test_missing_input_does_not_create_a_copy_or_import_com(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    with pytest.raises(FileNotFoundError):
        runner.run(tmp_path / "not-opened.docx", None, False, False)
    assert list(tmp_path.iterdir()) == []


class Obj:
    def __init__(self, **fields):
        self.__dict__.update(fields)



def test_live_coverage_distinguishes_verified_unchanged_gaps_and_observed_setters():
    rows = {"paragraphs": [
        dict(raw_text="甲", is_in_table=False, range_start=0, range_end=2),
        dict(raw_text="格", is_in_table=True, range_start=2, range_end=4),
        dict(raw_text="乙", is_in_table=False, range_start=4, range_end=6),
        dict(raw_text="丙", is_in_table=False, range_start=6, range_end=8),
        dict(raw_text="丁", is_in_table=False, range_start=8, range_end=10),
    ]}
    span = dict(start_utf16=0, end_utf16=1, font={"Bold": False})
    plan = {"paragraphs": [dict(source_index=i, runs=[span]) for i in (0, 1)]}
    skip = dict(start_utf16=1, end_utf16=2, font={})
    assert runner.WriteCoverage._covers_text([span, skip], "甲\v")
    assert not runner.WriteCoverage._covers_text([span, skip], "甲乙")
    assert not runner.WriteCoverage._covers_text([span], "甲乙")
    coverage = runner.WriteCoverage(rows, plan, [dict(source_index=2, property_action="preserve_native_list")])
    doc = Obj(Range=lambda *_: Obj(Font=Obj()), Delete=lambda: None)
    bridge = runner.ComBridge(doc, lambda obj: isinstance(obj, Obj), {}, coverage)
    handle = bridge.dispatch(dict(op="call", id=0, name="Range", args=[4, 5]))["id"]
    font = bridge.dispatch(dict(op="get", id=handle, name="Font"))["id"]
    assert coverage.report({})["direct_font_setter_count"] == 0
    bridge.dispatch(dict(op="set", id=font, name="Bold", value=False))
    receipt = dict(status="PASS", result=dict(applied=True, saved=False, paragraph_count=2, change_count=1),
                   structure_verified=True)
    assert coverage.report(receipt)["verified_count"] is None
    receipt["readback"] = dict(change_count=1, property_op_count=3)
    observed = coverage.report(receipt)
    assert observed["verified_count"] == 2 and observed["eligible_count"] == 3
    assert observed["verified_percent"] == 66.67
    assert observed["direct_font_percent"] == 33.33
    assert coverage.report(dict(receipt, status="FAIL"))["verified_percent"] is None
    assert observed["missing_source_indexes"] == [3]
    assert observed["protected_by_reason"] == {"preserve_native_list": 1}
    assert observed["protected_source_indexes"] == {"2": "preserve_native_list"}
    assert observed["direct_font_source_indexes"] == [1] and observed["direct_font_setter_count"] == 1
    bridge.dispatch(dict(op="call", id=0, name="Delete", args=[]))
    assert coverage.report(receipt)["direct_font_mapping_complete"] is False
    assert coverage.report(receipt)["direct_font_percent"] is None


def test_developer_adapter_captures_only_first_two_live_snapshots_after_save():
    doc = Obj(WordOpenXML="before", Save=lambda: True)
    bridge = runner.ComBridge(doc, lambda _: False, {})
    get = {"op": "get", "id": 0, "name": "WordOpenXML"}
    assert bridge.dispatch(get) == "before"
    assert not bridge.post_save_snapshots
    assert bridge.dispatch({"op": "call", "id": 0, "name": "Save", "args": []})
    for label in ("saved-first", "saved-second", "irrelevant-third"):
        doc.WordOpenXML = label
        assert bridge.dispatch(get) == label
    assert bridge.post_save_snapshots == ["saved-first", "saved-second"]


class Collection(Obj):
    def __init__(self, *items):
        self.items = items
        self.Count = len(items)

    def Item(self, index):
        return self.items[index - 1]


class Styles(Obj):
    def Item(self, index):
        return self.styles[index]


def fake_wps(monkeypatch, path, *, window_pid=99, visible=False, child_parent=None, existing=(),
             host_pid=99, protected=0, helpers=()):
    processes, events = set(existing), []
    docs = Obj(Count=0)
    doc = Obj(FullName=str(path), Windows=Collection(Obj(Hwnd=101)))

    def open_copy(**kwargs):
        events.append("open")
        assert kwargs["FileName"] == str(path)
        assert kwargs["Visible"] is False and kwargs["AddToRecentFiles"] is False
        docs.Count = 1
        app.ActiveDocument = doc
        return doc

    def close_copy(save_changes):
        assert save_changes == 0
        docs.Count = 0
        events.append("close")

    doc.Close = close_copy
    docs.Open = open_copy
    app = Obj(Documents=docs, ProtectedViewWindows=Obj(Count=protected),
              Visible=True, ScreenUpdating=True, DisplayAlerts=-1)
    app.Quit = lambda: events.append("quit")

    def dispatch_ex(*_args, **_kwargs):
        processes.add(99)
        if child_parent is not None:
            processes.add(98)
        events.append("dispatch")
        return app

    modules = {name: ModuleType(name) for name in
               ("pythoncom", "win32com", "win32com.client", "win32gui", "win32process")}
    modules["pythoncom"].CLSCTX_LOCAL_SERVER = 4
    modules["win32com"].client = modules["win32com.client"]
    modules["win32com.client"].DispatchEx = dispatch_ex
    def query(_statement):
        return [
            Obj(ProcessId=pid, ParentProcessId=child_parent if pid == 98 else 1,
                ExecutablePath="wps.exe", CreationDate="20261210200000.000000+480")
            for pid in processes
        ]

    modules["win32com.client"].GetObject = lambda _name: Obj(ExecQuery=query)
    modules["win32gui"].IsWindow = lambda handle: handle == 101
    modules["win32gui"].EnumWindows = lambda _visit, _context: None
    modules["win32gui"].GetForegroundWindow = lambda: 501
    modules["win32gui"].IsWindowVisible = lambda _handle: visible
    modules["win32process"].GetWindowThreadProcessId = lambda _handle: (1, window_pid)
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(runner, "live_wps_pids", lambda: set(processes))
    monkeypatch.setattr(runner.isolation, "activation_slot", nullcontext)
    monkeypatch.setattr(runner.isolation, "admission", lambda pids: pids - set(helpers))
    monkeypatch.setattr(runner.isolation, "application_window_pid", lambda _app: host_pid)
    monkeypatch.setattr(runner.isolation, "automation_tree", lambda _p, _records: True)
    return app, events


def test_verified_copy_window_allows_silent_flags_and_owned_cleanup(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path)
    owned = runner.OwnedWps(path)
    owned.open()
    assert owned.owned and owned.check()
    assert (app.Visible, app.ScreenUpdating, app.DisplayAlerts) == (False, False, 0)
    owned.close()
    assert not owned.owned
    assert (app.Visible, app.ScreenUpdating, app.DisplayAlerts) == (False, True, -1)
    assert events == ["dispatch", "open", "close", "quit"]


@pytest.mark.parametrize("change", ["document", "hwnd", "visible", "absent", "active_window"])
def test_background_guard_rechecks_hidden_active_target_before_undo(monkeypatch, tmp_path, change):
    path = tmp_path / "test.docx"
    app, events = fake_wps(monkeypatch, path)
    session = runner.OwnedWps(path)
    app.ActiveDocument = session.open()
    session.check_target()
    if change == "document":
        app.ActiveDocument = Obj(FullName=str(tmp_path / "other.docx"), Windows=session.doc.Windows)
    elif change == "hwnd":
        app.ActiveDocument = Obj(FullName=str(path), Windows=Collection(Obj(Hwnd=102)))
    elif change == "visible":
        monkeypatch.setattr(sys.modules["win32gui"], "IsWindowVisible", lambda _: True)
    elif change == "active_window":
        app.ActiveWindow = Obj(Hwnd=105)
    else:
        app.ActiveDocument = None
    with pytest.raises(runner.BackgroundBlocked):
        session.check_target()
    assert "close" not in events and "quit" not in events


def test_verified_parent_child_allows_document_window_in_child(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path, window_pid=98, child_parent=99)
    owned = runner.OwnedWps(path)
    owned.open()
    assert owned.candidate_count == 2 and not app.Visible
    owned.close()
    assert events == ["dispatch", "open", "close", "quit"]


def test_independent_application_with_wps_already_running(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path, existing={50, 51})
    owned = runner.OwnedWps(path)
    owned.open()
    assert owned.pid == 99 and owned.candidate_count == 1
    owned.close()
    assert events == ["dispatch", "open", "close", "quit"]


def test_com_reusing_existing_process_never_opens_a_document(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path, existing={99})
    with pytest.raises(runner.BackgroundBlocked, match="activation_returned_no_new_writer"):
        runner.OwnedWps(path).open()
    assert app.Visible and events == ["dispatch"]


def test_independent_process_roots_block_before_open(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path, child_parent=55)
    with pytest.raises(runner.BackgroundBlocked, match="new_application_ownership_unverified"):
        runner.OwnedWps(path).open()
    assert app.Visible and events == ["dispatch"]


def test_unverified_window_pid_never_sets_app_flags_or_quits(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path, window_pid=100)
    owned = runner.OwnedWps(path)
    with pytest.raises(runner.BackgroundBlocked, match="copy_process_unverified"):
        owned.open()
    owned.close()
    assert not owned.owned
    assert (app.Visible, app.ScreenUpdating, app.DisplayAlerts) == (True, True, -1)
    assert events == ["dispatch", "open"]


def test_visible_window_fails_before_formatting(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path, visible=True)
    owned = runner.OwnedWps(path)
    with pytest.raises(runner.BackgroundBlocked, match="copy_window_not_hidden"):
        owned.open()
    assert owned.owned  # proven ownership permits cleanup, not formatting
    owned.close()
    assert (app.Visible, app.ScreenUpdating, app.DisplayAlerts) == (False, True, -1)
    assert events == ["dispatch", "open", "close", "quit"]


def test_lost_document_ownership_does_not_close_or_quit(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path)
    owned = runner.OwnedWps(path)
    owned.open()
    app.Documents.Count = 2
    with pytest.raises(runner.BackgroundBlocked, match="copy_ownership_lost"):
        owned.close()
    assert events == ["dispatch", "open"]


@pytest.mark.parametrize(("host_pid", "reason"), [
    (50, "activation_bound_to_different_writer"), (None, "fresh_com_host_not_bound_before_open"),
])
def test_returned_older_writer_or_unknown_binding_rejected_before_open(monkeypatch, tmp_path, host_pid, reason):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path, existing={50}, host_pid=host_pid)
    with pytest.raises(runner.BackgroundBlocked, match=reason):
        runner.OwnedWps(path).open()
    assert events == ["dispatch"] and app.Visible


def test_signed_helpers_do_not_need_window_handle_from_empty_application(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    _, events = fake_wps(monkeypatch, path, existing={50}, helpers={50}, host_pid=None)
    owned = runner.OwnedWps(path)
    owned.open()
    assert owned.binding_proof == "unique_new_automation_tree"
    owned.close()
    assert events == ["dispatch", "open", "close", "quit"]


def test_new_tree_that_is_not_registered_automation_cannot_get_open(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    _, events = fake_wps(monkeypatch, path)
    monkeypatch.setattr(runner.isolation, "automation_tree", lambda *_: False)
    with pytest.raises(runner.BackgroundBlocked, match="new_application_ownership_unverified"):
        runner.OwnedWps(path).open()
    assert events == ["dispatch"]


def test_protected_view_is_not_an_empty_application(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path, protected=1)
    owned = runner.OwnedWps(path)
    with pytest.raises(runner.BackgroundBlocked, match="returned_writer_not_empty"):
        owned.open()
    owned.close()
    assert app.Visible and events == ["dispatch"]
    assert owned.preopen["ordinary_documents"] == 0 and owned.preopen["protected_views"] == 1
    assert owned.preopen["first_view"]["item_error"] == "AttributeError"
    assert not owned.target_checks and owned.binding_proof is None


@pytest.mark.parametrize("value", [None, False, -1, 0.5, "0"])
def test_invalid_protected_view_count_never_means_empty(monkeypatch, tmp_path, value):
    path = tmp_path / "copy.docx"
    _, events = fake_wps(monkeypatch, path, protected=value)
    with pytest.raises(runner.BackgroundBlocked, match="protected_view_inventory_unverified"):
        runner.OwnedWps(path).open()
    assert events == ["dispatch"]


@pytest.mark.parametrize("owner,expected", [((101, 99), "candidate"), ((101, 50), "unknown"), (None, "unknown")])
def test_first_protected_view_is_diagnostic_only_and_never_enumerated(monkeypatch, tmp_path, owner, expected):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path, protected=2)
    app.Windows, app.ActiveProtectedViewWindow = Obj(Count=0), None
    def item(index):
        events.append(("item", index))
        return Obj(Active=False, Visible=False)
    app.ProtectedViewWindows.Item = item
    monkeypatch.setattr(runner.isolation, "_ole_window_owner", lambda _: owner)
    owned = runner.OwnedWps(path)
    with pytest.raises(runner.BackgroundBlocked, match="returned_writer_not_empty"):
        owned.open()
    assert owned.preopen["first_view"] == {"ordinary_windows": 0, "active_protected_view": False,
                                           "item_present": True, "active": False, "visible": False,
                                           "window_owner": expected}
    assert events == ["dispatch", ("item", 1)]


def fake_empty_proxy(monkeypatch, path, variant, existing=False):
    app, events = fake_wps(monkeypatch, path, protected=1, host_pid=None,
                           existing={50} if existing else ())
    iso = runner.isolation
    app.Visible = False
    app.ActiveProtectedViewWindow = object() if variant == "active" else None
    app.Windows = app.Documents

    class ComError(Exception):
        hresult = -2147352567
        excepinfo = (None, -1 if variant == "other_error" else -2146827864)

    class Proxy:
        @property
        def Windows(self):
            if variant == "real":
                return Collection(Obj(Hwnd=123))
            raise ComError()

    class View:
        Visible, Active, Index = variant == "visible", False, 1
        Width, Height = 1, 2 if variant == "size" else 1
        Application = object() if variant == "foreign" else app
        stable = Proxy()

        @property
        def Document(self):
            return self.stable if variant == "stable_doc" else Proxy()

    class Views:
        Count = 1
        stable = View()

        def Item(self, index):
            assert index == 1
            return self.stable if variant == "stable_view" else View()

    class StubApp(Obj):
        @property
        def ProtectedViewWindows(self):
            return Views()

    app.__class__ = StubApp
    monkeypatch.setattr(sys.modules["pythoncom"], "com_error", ComError, raising=False)
    monkeypatch.setattr(iso, "_com_identity", lambda obj: obj)
    monkeypatch.setattr(iso, "_ole_window_owner", lambda _: (101, 99) if variant == "hwnd" else None)
    monkeypatch.setattr(iso, "_file_version", lambda _: () if variant == "build" else (12, 1, 0, 30321))
    monkeypatch.setattr(iso, "editor_frames", lambda ids: {
        h: p for h, p in ((101, 99), (102, 50)) if p in ids})
    if existing:
        monkeypatch.setattr(sys.modules["win32gui"], "IsWindowVisible", lambda hwnd: hwnd == 102)
    return app, events


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("variant", ["active", "visible", "size", "stable_doc", "stable_view",
                                    "foreign", "hwnd", "build", "real", "other_error"])
def test_uncertain_proxy_never_opens_copy(monkeypatch, tmp_path, variant, existing):
    path = tmp_path / "copy.docx"
    _, events = fake_empty_proxy(monkeypatch, path, variant, existing=existing)
    with pytest.raises(runner.BackgroundBlocked, match="returned_writer_not_empty"):
        runner.OwnedWps(path).open()
    assert events == ["dispatch"]


def test_empty_proxy_identity_is_rechecked_and_raw_count_retained(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_empty_proxy(monkeypatch, path, "")
    owned = runner.OwnedWps(path)
    owned.open()
    assert owned.preopen["protected_views"] == 1
    assert runner.isolation.verified_preopen(owned.preopen)
    assert not runner.isolation.verified_preopen(dict(owned.preopen, empty_proxy={}))
    app.ActiveProtectedViewWindow = object()
    with pytest.raises(runner.BackgroundBlocked, match="copy_ownership_lost"):
        owned.close()
    assert events == ["dispatch", "open"]
    app.ActiveProtectedViewWindow = None
    owned.close()
    assert events == ["dispatch", "open", "close", "quit"]


def test_existing_user_window_does_not_block_proven_empty_automation_proxy(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_empty_proxy(monkeypatch, path, "", existing=True)
    owned = runner.OwnedWps(path)
    owned.open()
    binding = owned.preopen["empty_proxy_binding"]
    assert owned.binding_proof == "new_hidden_frame"
    assert owned.preopen["protected_views"] == 1
    assert binding == {"frame_hwnd": 101, "frame_pid": 99, "prior_hwnds": [102],
                       "candidate_births": {"99": "20261210200000.000000+480"}}
    assert runner.isolation.verified_preopen(owned.preopen)
    # A real or active protected document still stops even cleanup.
    app.ActiveProtectedViewWindow = object()
    with pytest.raises(runner.BackgroundBlocked, match="copy_ownership_lost"):
        owned.close()
    assert events == ["dispatch", "open"]
    app.ActiveProtectedViewWindow = None
    owned.close()
    assert events == ["dispatch", "open", "close", "quit"]


def test_reused_pid_with_same_hwnd_cannot_close_another_process(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    _, events = fake_wps(monkeypatch, path)
    owned = runner.OwnedWps(path)
    owned.open()
    monkeypatch.setattr(runner, "wps_process_lineage", lambda _: {99: (1, "wps.exe", "new-birth")})
    with pytest.raises(runner.BackgroundBlocked, match="copy_ownership_lost"):
        owned.close()
    assert events == ["dispatch", "open"]


def test_protected_view_after_open_suppresses_close_and_quit(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path)
    owned = runner.OwnedWps(path)
    owned.open()
    app.ProtectedViewWindows.Count = 1
    with pytest.raises(runner.BackgroundBlocked, match="copy_ownership_lost"):
        owned.close()
    assert events == ["dispatch", "open"]


def test_admission_counts_unknown_as_possible_writer_and_rejects_at_five(monkeypatch):
    iso = runner.isolation
    monkeypatch.setattr(iso.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    monkeypatch.setattr(iso.subprocess, "run", lambda *args, **kw: Obj(stdout=b'{"helpers":[1,2]}'))
    assert iso.admission(set(range(1, 7))) == {3, 4, 5, 6}
    with pytest.raises(runner.BackgroundBlocked, match="writer_instance_limit"):
        iso.admission(set(range(1, 8)))
    monkeypatch.setattr(iso.subprocess, "run", lambda *args, **kw: Obj(stdout=b'{"helpers":"bad"}'))
    with pytest.raises(runner.BackgroundBlocked, match="writer_instance_limit"):
        iso.admission(set(range(1, 6)))


@pytest.mark.parametrize("verified, expected", [(True, 3), (False, 6)])
def test_instance_budget_only_groups_verified_automation_parent_and_worker(monkeypatch, tmp_path, verified, expected):
    fake_wps(monkeypatch, tmp_path / "copy.docx")
    records = [Obj(ProcessId=i, ParentProcessId=i - 1 if i % 2 == 0 else 0,
                   ExecutablePath="wps.exe", CreationDate=str(i)) for i in range(1, 7)]
    monkeypatch.setattr(sys.modules["win32com.client"], "GetObject",
                        lambda _: Obj(ExecQuery=lambda _: records))
    monkeypatch.setattr(runner.isolation, "automation_tree", lambda *_: verified)
    assert runner.isolation._count_instances(set(range(1, 7))) == expected


@pytest.mark.parametrize("window_class,owner,expected", [
    ("OpusApp", 50, 1), ("OpusApp", 1010, 0), ("IME", 50, 0)])
def test_other_frames_are_inventory_only(monkeypatch, tmp_path, window_class, owner, expected):
    path = tmp_path / "copy.docx"
    _, events = fake_wps(monkeypatch, path, existing={50})
    gui = sys.modules["win32gui"]
    gui.EnumWindows = lambda visit, context: visit(102, context)
    gui.GetClassName = lambda _hwnd: window_class
    sys.modules["win32process"].GetWindowThreadProcessId = lambda hwnd: (1, owner if hwnd == 102 else 99)
    owned = runner.OwnedWps(path)
    owned.open()
    assert owned.existing_editor_frames == expected
    assert (owned.hwnd, owned.pid) == (101, 99)
    owned.close()
    assert events == ["dispatch", "open", "close", "quit"]


@pytest.mark.parametrize("change", ["none", "other_foreground", "visible", "busy", "missing",
                                    "multiple", "wrong_pid", "old_hwnd", "visible_app", "lost_target"])
def test_no_application_hwnd_requires_own_hidden_frame_then_exact_copy(monkeypatch, tmp_path, change):
    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path, existing={50}, host_pid=None)
    app.Visible = change == "visible_app"
    if change == "busy":
        app.Documents.Count = 1
    gui = sys.modules["win32gui"]
    process = sys.modules["win32process"]
    windows = {102: 50}
    if change == "old_hwnd":
        windows[101] = 50
    if change != "missing":
        windows[201] = 99
    if change == "multiple":
        windows[202] = 99
    gui.EnumWindows = lambda visit, ctx: [visit(h, ctx) for h in windows]
    gui.GetClassName = lambda _: "OpusApp"
    gui.IsWindowVisible = lambda h: h == 102 or (change == "visible" and h == 201)
    gui.GetForegroundWindow = lambda: 102
    process.GetWindowThreadProcessId = lambda h: (1, windows.get(h, 50 if change == "wrong_pid" else 99))
    owned = runner.OwnedWps(path)
    if change in {"visible", "busy", "missing", "multiple", "visible_app"}:
        with pytest.raises(runner.BackgroundBlocked):
            owned.open()
        assert events == ["dispatch"]
    elif change in {"old_hwnd", "wrong_pid"}:
        with pytest.raises(runner.BackgroundBlocked):
            owned.open()
        owned.close()
        assert events == ["dispatch", "open"] and app.ScreenUpdating and app.DisplayAlerts == -1
    else:
        owned.open()
        assert owned.binding_proof == "new_hidden_frame" and (owned.hwnd, owned.pid) == (101, 99)
        if change == "other_foreground":
            gui.GetForegroundWindow = lambda: 777
        if change == "lost_target":
            app.ActiveDocument = Obj(FullName=str(path), Windows=Collection(Obj(Hwnd=102)))
            with pytest.raises(runner.BackgroundBlocked):
                owned.close()
            assert events == ["dispatch", "open"]
        else:
            owned.check_target()
            owned.close()
            assert events == ["dispatch", "open", "close", "quit"]


@pytest.mark.parametrize("method", ["Undo", "Save", "StartCustomRecord", "EndCustomRecord"])
def test_bridge_requires_same_target_before_mutating_record_or_file(method):
    calls = []
    def lost():
        raise runner.BackgroundBlocked("active_test_copy_changed")
    doc = Obj(**{method: lambda: calls.append(method)})
    bridge = runner.ComBridge(doc, lambda _: False, {"check_target": lost})
    with pytest.raises(runner.BackgroundBlocked, match="active_test_copy_changed"):
        bridge.dispatch({"op": "call", "id": 0, "name": method, "args": []})
    assert calls == [] and not bridge.save_requested


@pytest.mark.parametrize("lost", ["hwnd", "pid", "visible", "foreground"])
def test_lost_window_stops_individual_writes_and_cleanup(monkeypatch, tmp_path, lost):
    path = tmp_path / "copy.docx"
    _, events = fake_wps(monkeypatch, path)
    session = runner.OwnedWps(path)
    doc = session.open()
    doc.Size = 12
    doc.Delete = lambda: events.append("delete")
    doc.Reset = lambda: events.append("reset")
    bridge = runner.ComBridge(doc, lambda _: False, {"check_window": session.check_window})
    gui = sys.modules["win32gui"]
    if lost == "pid":
        sys.modules["win32process"].GetWindowThreadProcessId = lambda _: (1, 123)
    elif lost == "hwnd":
        gui.IsWindow = lambda _: False
    elif lost == "foreground":
        gui.GetForegroundWindow = lambda: session.hwnd
    else:
        gui.IsWindowVisible = lambda _: True
    for message in (dict(op="set", id=0, name="Size", value=17), dict(op="call", id=0, name="Delete", args=[]),
                    dict(op="call", id=0, name="Reset", args=[])):
        with pytest.raises(runner.BackgroundBlocked, match="copy_ownership_lost"):
            bridge.dispatch(message)
    with pytest.raises(runner.BackgroundBlocked):
        session.close()
    assert doc.Size == 12 and events == ["dispatch", "open"]


def test_refresh_probe_stops_before_next_write_on_lost_window(monkeypatch, tmp_path):
    import asyncio
    from scripts.wps_native_refresh_minimal import trial

    path = tmp_path / "copy.docx"
    app, events = fake_wps(monkeypatch, path)
    session = runner.OwnedWps(path)
    doc = session.open()
    ranges = [Obj(Font=Obj(Size=12), Text=str(i)) for i in range(3)]
    doc.Paragraphs = Collection(*(Obj(Range=rng) for rng in ranges))
    app.UndoRecord = Obj(StartCustomRecord=lambda _: events.append("start"),
                         EndCustomRecord=lambda: events.append("end"))
    def lose_window():
        events.append("refresh")
        sys.modules["win32gui"].IsWindow = lambda _: False
    app.ScreenRefresh = lose_window
    doc.Undo = lambda n: events.append("undo")
    with pytest.raises(runner.BackgroundBlocked, match="copy_ownership_lost"):
        asyncio.run(trial(session, "continuous", lambda _: None))
    assert [rng.Font.Size for rng in ranges] == [18, 12, 12]
    assert events == ["dispatch", "open", "start", "refresh"]


def test_mutex_contention_never_dispatches(monkeypatch, tmp_path):
    path = tmp_path / "copy.docx"
    _, events = fake_wps(monkeypatch, path)
    def busy():
        raise runner.BackgroundBlocked("background_activation_in_progress")
    monkeypatch.setattr(runner.isolation, "activation_slot", busy)
    with pytest.raises(runner.BackgroundBlocked, match="background_activation_in_progress"):
        runner.OwnedWps(path).open()
    assert not events


def test_callable_com_range_is_transported_as_a_property():
    class ComRange:
        def __call__(self):
            raise AssertionError("COM default member should not be invoked")

    native_range = ComRange()
    bridge = runner.ComBridge(Obj(Range=native_range), lambda v: isinstance(v, ComRange), {})
    assert bridge.dispatch({"op": "get", "id": 0, "name": "Range"}) == {"kind": "object", "id": 1}
    assert bridge.objects[1] is native_range


class Document(Obj):
    def __init__(self, fail_save=False, fail_write=False):
        self.FullName = "isolated-copy.docx"
        self.Saved = True
        self.ReadOnly = False
        self.ProtectionType = -1
        self.TrackRevisions = False
        self.text = "测试😀"
        end = len(self.text.encode("utf-16-le")) // 2
        self.Content = Obj(Start=0, End=end + 1, Text=self.text + "\r")
        self.normal = Obj(NameLocal="Normal", BuiltIn=True)
        self.heading = Obj(NameLocal="Heading 1", BuiltIn=True)
        self.Styles = Styles(styles={-1: self.normal, -2: self.heading})
        self.font = Obj(Size=10)
        self.format = Obj(Alignment=0)
        self.paragraph = Obj(Style=self.normal, Range=Obj(
            Start=0, End=end + 1, Text=self.text + "\r", Tables=Collection(),
            StoryType=1, ParagraphFormat=self.format,
        ))
        self.Paragraphs = Collection(self.paragraph)
        self.PageSetup = Obj(PageWidth=600)
        self.Sections = Collection(Obj(PageSetup=self.PageSetup, Headers=Collection(), Footers=Collection()))
        for name in ("Tables", "Comments", "Footnotes", "Endnotes", "Fields", "Bookmarks",
                     "Hyperlinks", "InlineShapes", "Shapes"):
            setattr(self, name, Collection())
        self.save_calls = 0
        self.fail_save = fail_save
        if fail_write:
            self.format = self.paragraph.Range.ParagraphFormat = FailingFormat()

    def Range(self, start, end):
        assert (start, end) == (0, self.Content.End - 1)
        return Obj(Start=start, End=end, Text=self.text, Font=self.font)

    def Save(self):
        self.save_calls += 1
        if self.fail_save:
            raise RuntimeError("simulated save failure")
        self.Saved = True

    @property
    def WordOpenXML(self):
        return json.dumps([self.PageSetup.PageWidth, self.paragraph.Style.NameLocal,
                           self.format.Alignment, self.font.Size])


class FailingFormat(Obj):
    def __init__(self):
        self._alignment = 0

    @property
    def Alignment(self):
        return self._alignment

    @Alignment.setter
    def Alignment(self, value):
        self._alignment = value
        if value == 1:
            raise RuntimeError("simulated COM failure after mutation")


def plan_for(doc):
    length = doc.Content.End - 1
    return {
        "kind": "wps_native_format_plan", "schema_version": 1,
        "scope_mode": "whole", "document_identity": runner.digest(doc.FullName),
        "document_revision": runner.digest(doc.WordOpenXML), "host_generation": 1,
        "styles": [], "sections": [{"section_index": 0, "format": {"PageWidth": 595.3}}],
        "paragraphs": [{
            "source_index": 0, "output_index": 0, "host_paragraph_index": 0,
            "range_start": 0, "range_end": length + 1, "text_length_utf16": length,
            "text_sha256": runner.digest(doc.text), "style_id": "Heading1", "style_name": "Heading 1",
            "format": {"Alignment": 1}, "runs": [{
                "start_utf16": 0, "end_utf16": length,
                "text_sha256": runner.digest(doc.text), "font": {"Size": 16},
            }],
        }],
    }


def run_fake(doc):
    initial = doc.WordOpenXML
    events = []
    proposed = None

    def check(details):
        expected = initial if details.get("requireRevision") else proposed
        return details.get("phase") == "after_save" or expected is None or doc.WordOpenXML == expected

    def before_save(details):
        nonlocal proposed
        proposed = details["wordOpenXml"]
        assert proposed == doc.WordOpenXML
        events.append("journal")
        return {"status": "commit_started"}

    bridge = runner.ComBridge(doc, lambda v: isinstance(v, Obj), {
        "check": check, "before_save": before_save,
        "checkpoint": lambda details: events.append(details["checkpoint"]),
    })
    result = runner.run_writer(plan_for(doc), bridge, lambda _exc: "WPS_NATIVE_HOST_FAILURE")
    return result, events


@pytest.mark.skipif(shutil.which("node") is None, reason="Node developer runtime unavailable")
@pytest.mark.parametrize("marker", ["\v", "\f"])
def test_native_writer_reports_direct_setters_and_verified_noop_separately(marker):
    doc = Document()
    doc.text = "甲" + marker + "😀"
    doc.Content.Text = doc.paragraph.Range.Text = doc.text + "\r"
    fonts = {(0, 1): Obj(Size=10, Spacing=0), (2, 4): Obj(Size=16, Spacing=0)}
    visited = []

    def subrange(start, end):
        text = doc.text.encode("utf-16-le")[2 * start:2 * end].decode("utf-16-le")
        visited.append((start, end))
        span = Obj(Start=start, End=end, Text=text)
        if (start, end) in fonts:
            span.Font = fonts[start, end]
        return span

    doc.Range = subrange
    undo = Obj(IsRecordingCustomRecord=False)
    undo.StartCustomRecord = lambda _: setattr(undo, "IsRecordingCustomRecord", True)
    undo.EndCustomRecord = lambda: setattr(undo, "IsRecordingCustomRecord", False)
    doc.Application = Obj(UndoRecord=undo)
    doc.Undo = lambda _steps: False
    rows = {"paragraphs": [dict(raw_text=doc.text, range_start=0, range_end=5, is_in_table=False)]}
    for expected_count in (2, 0):
        plan = plan_for(doc)
        row, = plan["paragraphs"]
        row["verify_source_layout"] = True
        row["runs"] = [
            dict(start_utf16=start, end_utf16=end, text_sha256=runner.digest(text), font=font)
            for start, end, text, font in (
                (0, 1, "甲", {"Size": 16, "Spacing": -0.25}), (1, 2, marker, {}), (2, 4, "😀", {"Size": 16})
            )
        ]
        receipt = {"timings_ms": {}}
        coverage = runner.WriteCoverage(rows, plan, [])
        bridge = runner.ComBridge(doc, lambda v: isinstance(v, Obj), {
            "check": lambda _: True,
            "verify_structure": lambda _: doc.paragraph.Range.Text == doc.text + "\r",
            "checkpoint": lambda details: runner.observe_final_checks(receipt, details),
        }, coverage=coverage)
        receipt.update(runner.run_writer(plan, bridge, lambda _: "WPS_NATIVE_HOST_FAILURE", save_to_disk=False))
        assert receipt["status"] == "PASS", receipt
        observed = coverage.report(receipt)
        assert observed["verified_percent"] == 100
        assert observed["direct_font_setter_count"] == expected_count
        assert observed["direct_font_percent"] == (100 if expected_count else 0)
        assert observed["missing_source_indexes"] == []
        assert (1, 2) in visited and not doc.save_calls
        assert fonts[0, 1].Size == 16 and fonts[0, 1].Spacing == -0.25


@pytest.mark.skipif(shutil.which("node") is None, reason="Node developer runtime unavailable")
def test_background_cleanup_uses_production_writer_and_bound_range_without_save():
    doc = Document()
    plan = plan_for(doc)
    plan["paragraphs"][0]["direct_cleanup"] = {"paragraph": True, "font": True}
    events, checkpoints = [], []
    undo = Obj(IsRecordingCustomRecord=False, CustomRecordLevel=0, CustomRecordName="")

    def record(name):
        undo.IsRecordingCustomRecord = bool(name)
        undo.CustomRecordLevel = int(bool(name))
        undo.CustomRecordName = name
        events.append("begin" if name else "end")

    undo.StartCustomRecord = record
    undo.EndCustomRecord = lambda: record("")
    doc.Application = Obj(UndoRecord=undo)
    doc.Undo = lambda _steps: False
    original_range = doc.Range

    def bound(start, end):
        span = original_range(start, end)
        span.StoryType, span.Paragraphs, span.Sections = 1, doc.Paragraphs, doc.Sections
        span.ListFormat, span.ParagraphFormat = Obj(ListType=0), doc.format
        for name in ("Tables", "Fields", "Bookmarks", "InlineShapes", "Comments", "ContentControls", "Revisions", "Hyperlinks"):
            setattr(span, name, Collection())
        return span

    doc.Range = bound
    doc.format.Reset = lambda: events.append("paragraph")
    doc.font.Reset = lambda: events.append("font")
    bridge = runner.ComBridge(doc, lambda v: isinstance(v, Obj), {
        "check": lambda _: True, "checkpoint": checkpoints.append, "check_window": lambda: events.append("check"),
    })
    result = runner.run_writer(plan, bridge, lambda _: "WPS_NATIVE_HOST_FAILURE", save_to_disk=False)
    assert result["status"] == "PASS", result
    assert [e for e in events if e != "check"] == ["begin", "paragraph", "font", "end"]
    assert all(events[events.index(name) - 1] == "check" for name in ("paragraph", "font"))
    detail, = [item for item in checkpoints if item["checkpoint"] == "direct_format_cleanup"]
    assert detail["state"] == "completed" and detail["change_count"] == 2
    assert (doc.format.Alignment, doc.font.Size, doc.save_calls) == (1, 16, 0)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node developer runtime unavailable")
def test_same_native_writer_applies_properties_and_saves_once_through_bridge():
    doc = Document()
    result, events = run_fake(doc)
    assert result["status"] == "PASS", result
    assert result["result"]["saved"] is True
    assert doc.save_calls == 1
    assert doc.paragraph.Style is doc.heading
    assert doc.font.Size == 16
    assert doc.format.Alignment == 1
    assert doc.PageSetup.PageWidth == 595.3
    assert events.index("write_readback_passed") < events.index("journal") < events.index("save_started")
    assert events[-1] == "saved_readback_passed"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node developer runtime unavailable")
def test_bridge_write_failure_rolls_back_and_never_saves():
    doc = Document(fail_write=True)
    initial = doc.WordOpenXML
    result, events = run_fake(doc)
    assert result["status"] == "FAIL", result
    assert result["phase"] == "write"
    assert result["evidence"]["rollback_snapshot_matches"] is True
    assert doc.WordOpenXML == initial
    assert not doc.save_calls
    assert "journal" not in events
    assert events[-1] == "rollback_passed"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node developer runtime unavailable")
def test_bridge_ambiguous_save_never_replays_or_rolls_back():
    doc = Document(fail_save=True)
    result, events = run_fake(doc)
    assert result["status"] == "UNKNOWN", result
    assert result["error_code"] == "WPS_NATIVE_SAVE_UNCONFIRMED"
    assert doc.save_calls == 1
    assert doc.format.Alignment == 1
    assert "rollback_started" not in events


def test_background_table_profile_is_explicit_and_read_only(tmp_path):
    default = runner.read_verification_profile(None)
    profile = runner.read_verification_profile(None)
    profile["table_format"] = {"enabled": True, "header_bold": True, "header_repeat": False, "cell_margin_cm": 0}
    path = tmp_path / "isolated-profile.json"
    contents = json.dumps(profile).encode("utf-8")
    path.write_bytes(contents)
    resolved = runner.read_verification_profile(path)
    assert resolved["table_format"]["cell_margin_cm"] == 0
    assert resolved["table_format"]["header_repeat"] is False
    assert resolved["table_format"]["header_bold"] is True
    assert path.read_bytes() == contents
    assert runner.read_verification_profile(None) == default


@pytest.mark.skipif(shutil.which("node") is None, reason="Node developer runtime unavailable")
@pytest.mark.parametrize("factor", runner.GRID_FACTORS)
def test_factor_probe_uses_one_real_writer_record_and_only_target_setters(factor):
    doc = Document()
    doc.normal.Font = Obj(Size=10)
    doc.normal.ParagraphFormat = Obj(Alignment=0)
    page = doc.PageSetup
    page.PageHeight, page.TopMargin, page.BottomMargin, page.LeftMargin = 792, 72, 72, 90
    page.LayoutMode, page.LinesPage, page.CharsLine = 0, 36, 35
    for name in runner._DRAWING_GRID_NUMBERS:
        setattr(doc, name, 1)
    doc.GridOriginFromMargin, doc.SnapToGrid = False, False
    plan = plan_for(doc)
    plan["sections"][0]["format"]["LeftMargin"] = 79.4
    plan["sections"][0]["text_grid"] = {"chars": 28, "lines": 22, "line_pitch": 560, "char_space": -842}
    plan["styles"] = [dict(style_id="Normal", name="Normal", source_name="Normal", source_exists=True,
                           based_on=None, font={"Size": 16}, format={"Alignment": 3}, gallery={})]
    undo = Obj(IsRecordingCustomRecord=False)
    events, trace, checkpoints = [], [], []

    def mark(recording):
        undo.IsRecordingCustomRecord = recording
        events.append("begin" if recording else "end")

    undo.StartCustomRecord = lambda _name: mark(True)
    undo.EndCustomRecord = lambda: mark(False)
    doc.Application = Obj(UndoRecord=undo)
    doc.Undo = lambda _steps: False
    bridge = runner.ComBridge(doc, lambda v: isinstance(v, Obj), {
        "check": lambda _: True, "verify_structure": lambda _: True, "checkpoint": checkpoints.append,
        "grid_probe": trace.append,
    })
    result = runner.run_writer(runner.grid_factor_plan(plan, factor), bridge, lambda _: "WPS_NATIVE_HOST_FAILURE",
                               save_to_disk=False)
    assert result["status"] == "PASS" and result["result"]["applied"], result
    assert result["loaded_writer_version"] == json.loads(
        (runner.ROOT / "src/apps/wps/host_runtime/native_formatter_version.json").read_bytes())["version"]
    assert events == ["begin", "end"] and not doc.save_calls and not bridge.save_requested
    assert [s["stage"] for s in checkpoints if s["checkpoint"] == "native_stage_completed"] == [
        "page", "body_base", "headings", "body_detail", "structures"]
    assert (page.PageWidth, page.LeftMargin, page.LinesPage, doc.normal.Font.Size, doc.normal.ParagraphFormat.Alignment) == (
        595.3 if factor == "paper" else 600, 79.4 if factor == "margins" else 90, 22 if factor == "text_grid" else 36,
        16 if factor == "styles" else 10, 3 if factor == "styles" else 0)
    assert page.BottomMargin == 72
    assert trace == {"paper": ["PageWidth"], "margins": ["LeftMargin"], "styles": [],
                     "text_grid": ["LayoutMode", "CharsLine", "BottomMargin", "LinesPage", "BottomMargin"]}[factor]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node developer runtime unavailable")
def test_background_table_bridge_runs_production_writer_and_structure_proof_without_save():
    doc = Document()
    plan = plan_for(doc)
    cell_range = Obj(Start=0, End=doc.Content.End, Paragraphs=doc.Paragraphs)
    row = Obj(HeadingFormat=0, Cells=Collection(Obj(Range=cell_range)))
    table = Obj(Range=doc.Content, Rows=Collection(row), NestingLevel=1, PreferredWidthType=1,
                PreferredWidth=35, TopPadding=2, LeftPadding=2, BottomPadding=2, RightPadding=2)
    doc.Tables = doc.paragraph.Range.Tables = Collection(table)
    doc.font.Bold = 0
    events = []
    undo = Obj(IsRecordingCustomRecord=False)

    def mark(recording):
        undo.IsRecordingCustomRecord = recording
        events.append("begin" if recording else "end")

    undo.StartCustomRecord = lambda _name: mark(True)
    undo.EndCustomRecord = lambda: mark(False)
    doc.Application = Obj(UndoRecord=undo)
    doc.Undo = lambda _steps: False
    plan.update(paragraphs=[], sections=[], tables=[{
        "table_index": 0, "header_repeat": True, "width_pct": 95,
        "padding_pt": dict.fromkeys(("top", "bottom", "left", "right"), 0),
        "paragraphs": [{
            "row_index": 0, "cell_index": 0, "paragraph_index": 0, "host_paragraph_index": 0,
            "range_start": 0, "range_end": doc.Content.End, "text_length_utf16": doc.Content.End - 1,
            "text_sha256": runner.digest(doc.text), "alignment": 1, "bold": True,
        }],
    }])

    def proof(details):
        events.append("proof")
        return details["wordOpenXml"] == doc.WordOpenXML and table.PreferredWidthType == 2

    bridge = runner.ComBridge(doc, lambda v: isinstance(v, Obj), {
        "check": lambda _details: True, "verify_structure": proof, "checkpoint": lambda _details: None,
    })
    result = runner.run_writer(plan, bridge, lambda _exc: "WPS_NATIVE_HOST_FAILURE", save_to_disk=False)
    assert result["status"] == "PASS", result
    assert events == ["begin", "end", "proof"]
    assert doc.save_calls == 0 and doc.font.Bold and doc.format.Alignment == 1 and row.HeadingFormat
    assert table.PreferredWidth == 95 and table.TopPadding == table.LeftPadding == table.BottomPadding == table.RightPadding == 0


@pytest.mark.parametrize("mutation", [None, "footer", "grid", "page_geometry", "start_number"])
def test_background_checks_preservation_plan_without_page_box_or_grid_operations(mutation):
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from apps.wps.control.native_format_plan import NativeFormatPlanError

    before = Document()
    before.add_paragraph("Original body")
    section = before.sections[0]
    footer = section.footer.paragraphs[0]
    footer.add_run("Original footer")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    numbering = OxmlElement("w:pgNumType")
    numbering.set(qn("w:start"), "8")
    section._sectPr.append(numbering)
    data = BytesIO()
    before.save(data)
    after = Document(BytesIO(data.getvalue()))
    after.paragraphs[0].runs[0].bold = True
    section = after.sections[0]
    if mutation == "footer":
        section.footer.paragraphs[0].runs[0].text = "Changed"
    elif mutation == "grid":
        section._sectPr.find(qn("w:docGrid")).set(qn("w:linePitch"), "600")
    elif mutation == "page_geometry":
        section._sectPr.find(qn("w:pgMar")).set(qn("w:top"), "999")
    elif mutation == "start_number":
        section._sectPr.find(qn("w:pgNumType")).set(qn("w:start"), "13")
    plan = {"paragraphs": [{"source_index": 0}], "sections": [], "preserve_section_layout": True}
    if mutation:
        with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
            runner.verify_background_structure(before, after, plan)
    else:
        assert runner.verify_background_structure(before, after, plan) is True


def test_background_protected_body_requires_live_marker_even_without_table_or_grid_writes():
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from apps.wps.control.native_format_plan import NativeFormatPlanError

    before = Document()
    paragraph = before.add_paragraph("Body text.")
    boundary = OxmlElement("w:bookmarkEnd")
    boundary.set(qn("w:id"), "42")
    paragraph._p.addnext(boundary)
    data = BytesIO()
    before.save(data)
    after = Document(BytesIO(data.getvalue()))
    after.paragraphs[0].runs[0].bold = True
    plan = {"paragraphs": [{"source_index": 0}], "sections": [], "preserve_body_objects": True}
    runner.verify_background_structure(before, after, plan)
    after.paragraphs[0]._p.getnext().set(qn("w:id"), "43")
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        runner.verify_background_structure(before, after, plan)


def test_background_readback_requires_production_source_layout_check():
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from apps.wps.control.native_format_plan import NativeFormatPlanError

    before, after = Document(), Document()
    for doc in (before, after):
        p = doc.add_paragraph("example")
        p._p.get_or_add_pPr().append(OxmlElement("w:wordWrap"))
    plan = {"paragraphs": [{"source_index": 0, "verify_source_layout": True}]}
    assert runner.verify_background_structure(before, after, plan) is False
    after.paragraphs[0]._p.pPr.find(qn("w:wordWrap")).set(qn("w:val"), "off")
    with pytest.raises(NativeFormatPlanError, match="SOURCE_LAYOUT_CHANGED") as exc:
        runner.verify_background_structure(before, after, plan)
    assert exc.value.evidence["property_name"] == "wordWrap"


@pytest.mark.parametrize("case", [
    "registration", "unplanned", "replaced", "doc_update", "package_update",
    "wrong_meta", "meta_text", "nested", "embedding", "duplicate", "unchanged", "original_font_reference",
])
def test_formal_undo_font_registration_evidence_is_scoped_to_planned_metadata(case):
    from docx import Document
    from docx.opc.constants import RELATIONSHIP_TYPE as RT

    doc = Document()
    paragraph = doc.add_paragraph("测试")
    if case == "original_font_reference":
        paragraph.runs[0].font.name = "trialfamily"
    source = BytesIO()
    doc.save(source)
    addition = b'<w:font w:name="TrialFamily"><w:charset w:val="86"/></w:font>'
    if case == "wrong_meta":
        addition = addition.replace(b'w:val="86"', b'w:unknown="86"')
    elif case == "meta_text":
        addition = addition.replace(b'/>', b'>note</w:charset>')
    elif case == "nested":
        addition = addition.replace(b'/>', b'><w:charset/></w:charset>')
    elif case == "embedding":
        addition = addition.replace(b'charset', b'embedRegular')
    elif case == "duplicate":
        addition = addition + addition
    elif case == "unchanged":
        addition = b""
    part = doc.part.part_related_by(RT.FONT_TABLE)
    raw_name = str(part.partname).lstrip("/")
    target = BytesIO()
    with ZipFile(BytesIO(source.getvalue())) as before, ZipFile(target, "w") as after:
        for item in before.infolist():
            blob = before.read(item.filename)
            if item.filename == raw_name:
                blob = blob.replace(b"</w:fonts>", addition + b"</w:fonts>")
                if case == "replaced":
                    blob = blob.replace(b"Symbol", b"AlteredExisting")
            if item.filename == "word/document.xml" and case == "doc_update":
                blob = blob.replace("测试".encode(), "变更".encode())
            if item.filename == "docProps/core.xml" and case == "package_update":
                blob += b"\n"
            after.writestr(item, blob)
    allowed = {"OtherFamily"} if case == "unplanned" else {"TrialFamily"}
    assert runner.undo_font_registration_only(source.getvalue(), target.getvalue(), allowed) is (case == "registration")
    assert runner.equivalent_undo_packages(source.getvalue(), target.getvalue()) is (case == "unchanged")


@pytest.mark.parametrize("case", [
    "serialized_pair", "pair_with_planned_font", "different_grid_value", "different_grid_origin",
    "previously_explicit", "not_default", "duplicate", "extra_attr", "changed_body", "unknown_font",
])
def test_formal_undo_grid_serialization_requires_live_equivalence_and_exact_other_data(case):
    from docx import Document

    doc = Document()
    doc.add_paragraph("original text")
    source = BytesIO()
    doc.save(source)
    add = (b'<w:displayHorizontalDrawingGridEvery w:val="1"/>'
           b'<w:displayVerticalDrawingGridEvery w:val="1"/>')

    def edit(data, *, before=False):
        target = BytesIO()
        with ZipFile(BytesIO(data)) as old, ZipFile(target, "w") as new:
            for name in old.namelist():
                blob = old.read(name)
                if name == "word/settings.xml":
                    nodes = b""
                    if before and case == "previously_explicit":
                        nodes = add.split(b"/>")[0] + b"/>"
                    elif not before:
                        nodes = add
                        if case == "not_default":
                            nodes = nodes.replace(b'"1"', b'"2"')
                        elif case == "duplicate":
                            nodes *= 2
                        elif case == "extra_attr":
                            nodes = nodes.replace(b"/>", b' w:extra="1"/>')
                    blob = blob.replace(b"</w:settings>", nodes + b"</w:settings>")
                if not before and case == "changed_body" and name == "word/document.xml":
                    blob = blob.replace(b"original text", b"new text")
                if (not before and case in ("pair_with_planned_font", "unknown_font")
                        and name == "word/fontTable.xml"):
                    blob = blob.replace(b"</w:fonts>", b'<w:font w:name="TrialFamily"><w:charset w:val="86"/>'
                                        b'</w:font></w:fonts>')
                new.writestr(name, blob)
        return target.getvalue()

    before = {"GridSpaceBetweenHorizontalLines": 1, "GridSpaceBetweenVerticalLines": 1,
              "GridOriginHorizontal": 12.5, "GridOriginVertical": 22.5,
              "GridDistanceHorizontal": 42, "GridDistanceVertical": 16,
              "GridOriginFromMargin": False, "SnapToGrid": True}
    after = dict(before)
    if case == "different_grid_value":
        after["GridSpaceBetweenVerticalLines"] = 0
    elif case == "different_grid_origin":
        after["GridOriginHorizontal"] = 0
    assert runner.undo_drawing_grid_serialization_only(
        edit(source.getvalue(), before=True), edit(source.getvalue()),
        set() if case == "unknown_font" else {"TrialFamily"}, before, after,
    ) is (case in ("serialized_pair", "pair_with_planned_font"))


@pytest.mark.parametrize("case", ["unchanged", "immediate_only", "persisted_only", "unavailable"])
def test_live_draw_grid_undo_detects_different_immediate_or_serialized_readback(case):
    baseline = {"GridSpaceBetweenHorizontalLines": 1, "GridSpaceBetweenVerticalLines": 1,
                "GridOriginHorizontal": 90, "GridOriginVertical": 72,
                "GridDistanceHorizontal": 9, "GridDistanceVertical": 9,
                "GridOriginFromMargin": True, "SnapToGrid": True}
    immediate, after = dict(baseline), dict(baseline)
    if case == "immediate_only":
        immediate["GridOriginHorizontal"] = 79.4
    elif case == "persisted_only":
        after["GridOriginVertical"] = 104.9
    elif case == "unavailable":
        del immediate["GridDistanceHorizontal"]
    receipt = runner.drawing_grid_undo_evidence(baseline, immediate, after)
    assert receipt["undo_drawing_grid_readback_matches"] is (case == "unchanged")
    if case == "unavailable":
        assert receipt["undo_drawing_grid_status"] == "unavailable"
    elif case == "immediate_only":
        assert receipt["undo_drawing_grid_changed_properties"] == ["GridOriginHorizontal"]
    elif case == "persisted_only":
        assert receipt["undo_drawing_grid_changed_properties"] == ["GridOriginVertical"]


@pytest.mark.parametrize("matches", [True, False])
def test_verified_undo_keeps_saved_state_mismatch_distinct_from_content_restoration(matches):
    result = {"status": "PASS", "phase": "verify_undo", "undo_saved_flag_matches": matches}
    runner.record_verified_undo(result)
    assert result["undo_content_and_format_restored"] is True
    assert result["single_undo_restored"] is matches
    assert result["status"] == ("PASS" if matches else "PARTIAL")
    if not matches:
        assert result["phase"] == "verify_undo_saved_flag"
        assert result["reason"] == "wps_saved_flag_changed"


def test_title_blank_node_parser_preserves_main_story_attributes_content_and_rejects_doctype():
    p = "http://schemas.microsoft.com/office/2006/xmlPackage"
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    w14 = "http://schemas.microsoft.com/office/word/2010/wordml"
    xml = (
        f'<pkg:package xmlns:pkg="{p}" xmlns:w="{w}" xmlns:x="{w14}">'
        '<pkg:part pkg:name="/word/styles.xml"><pkg:xmlData>other</pkg:xmlData></pkg:part>'
        '<pkg:part pkg:name="/word/document.xml"><pkg:xmlData><w:document><w:body>'
        '<w:p x:paraId="00000017"><w:r><w:t>正文 🟢</w:t></w:r><!--保留检查--></w:p>'
        '</w:body></w:document></pkg:xmlData></pkg:part></pkg:package>'
    )
    dom = runner._flat_opc_dom(xml)
    assert len(dom["childNodes"]) == 1
    part = dom["childNodes"][0]
    assert {a["value"] for a in part["attributes"]} == {"/word/document.xml"}
    paragraph = part["childNodes"][0]["childNodes"][0]["childNodes"][0]["childNodes"][0]
    assert paragraph["attributes"] == [{"namespaceURI": w14, "localName": "paraId", "value": "00000017"}]
    assert paragraph["childNodes"][0]["childNodes"][0]["childNodes"] == [{"nodeType": 3, "nodeValue": "正文 🟢"}]
    assert paragraph["childNodes"][1] == {"nodeType": 8, "nodeValue": "保留检查"}
    with pytest.raises(ValueError, match="doctype"):
        runner._flat_opc_dom('<!DOCTYPE pkg:package [ <!ENTITY x "should not expand"> ]>' + xml)


def test_background_title_blank_readback_rebinds_cached_package_and_preserves_footer():
    from dataclasses import asdict
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from apps.wps.control.native_blank_cleanup import plan_title_adjacent_blanks
    from apps.wps.control.native_format_plan import NativeFormatPlanError

    before = Document()
    texts = ("正文", "", "短标题", "", "新正文")
    rows, start = [], 0
    for i, text in enumerate(texts):
        paragraph = before.add_paragraph(text)
        paragraph._p.set(qn("w14:paraId"), f"{i + 1:08X}")
        end = start + len(text) + 1
        rows.append(dict(host_paragraph_index=i, range_start=start, range_end=end,
                         story_type="main", is_in_table=False, raw_text=text))
        start = end
    footer = before.sections[0].footer.paragraphs[0]
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    buffer = BytesIO()
    before.save(buffer)
    raw = buffer.getvalue()
    edits = plan_title_adjacent_blanks(before, rows, title2_indexes={2})
    plan = {"paragraphs": [{"source_index": 2, "verify_source_layout": True}], "sections": [],
            "title_blank_deletions": [asdict(item) for item in edits]}
    after = Document(BytesIO(raw))
    source_rows = list(after.paragraphs)
    for edit in edits:
        element = source_rows[edit.source_index]._p
        element.getparent().remove(element)
    after.paragraphs[1].runs[0].bold = True
    assert [p.text for p in before.paragraphs] == list(texts)  # materialize the cached body
    assert runner.verify_background_structure(before, after, plan) is False
    assert [p.text for p in before.paragraphs] == list(texts)  # projection is private
    after.sections[0].footer.paragraphs[0].add_run("未授权尾注")
    with pytest.raises(NativeFormatPlanError, match="PROTECTED_STRUCTURE_CHANGED"):
        runner.verify_background_structure(Document(BytesIO(raw)), after, plan)


@pytest.mark.parametrize("mutation", [None, "marker", "ancestry", "para_id"])
def test_background_structure_requires_planner_owned_inline_anchor_evidence(mutation):
    from docx import Document
    from docx.oxml.ns import qn

    from apps.wps.control.native_format_plan import NativeFormatPlanError

    original = Document()
    original.add_paragraph("Editable neighbour")
    row = original.add_paragraph("Protected")
    row.runs[0].add_break()
    row.runs[0].add_text("literal")
    row._p.set(qn("w14:paraId"), "11223344")
    buf = BytesIO()
    original.save(buf)
    package = buf.getvalue()
    observed = Document(BytesIO(package))
    observed.paragraphs[0].runs[0].bold = True
    if mutation == "marker":
        observed.paragraphs[1].runs[0]._r.find(qn("w:br")).tag = qn("w:cr")
    elif mutation == "ancestry":
        observed.styles["Normal"].font.italic = True
    elif mutation == "para_id":
        observed.paragraphs[1]._p.set(qn("w14:paraId"), "55667788")

    plan = {
        "paragraphs": [{"source_index": 0}], "sections": [], "styles": [],
        "preserve_section_layout": True, "preserve_body_objects": True,
    }
    preservation = [{"source_index": 1, "property_action": "preserve_inline_anchor"}]
    if mutation is None:
        assert runner.verify_background_structure(package, observed, plan, preservation_records=preservation) is True
    else:
        with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE") as exc:
            runner.verify_background_structure(package, observed, plan, preservation_records=preservation)
        assert exc.value.evidence["source_index"] == 1
        assert exc.value.evidence["property_action"] == "verify_inline_anchor"
        assert exc.value.evidence["failure_reason"] == (
            "retained_style_ancestry_changed" if mutation == "ancestry" else "retained_paragraph_changed"
        )
    assert [p.text for p in Document(BytesIO(package)).paragraphs] == [
        "Editable neighbour", "Protected\nliteral",
    ]


@pytest.mark.parametrize("case", [None, "missing", "duplicate", "wrong_type", "wrong_wrapper", "wrong_ns", "extra_root"])
def test_vm_flat_opc_projects_only_an_unambiguous_standard_styles_part(case):
    pkg = "http://schemas.microsoft.com/office/2006/xmlPackage"
    word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"
    content_type = "text/plain" if case == "wrong_type" else mime
    style_xml = "<w:styles><w:docDefaults><w:rPrDefault><w:rPr><w:cs/></w:rPr></w:rPrDefault></w:docDefaults></w:styles>"
    if case == "wrong_ns":
        style_xml = "<pkg:styles/>"
    elif case == "extra_root":
        style_xml += "<w:styles/>"
    data_tag = "binaryData" if case == "wrong_wrapper" else "xmlData"
    styles = (f'<pkg:part pkg:name="/word/styles.xml" pkg:contentType="{content_type}">'
              f"<pkg:{data_tag}>{style_xml}</pkg:{data_tag}></pkg:part>")
    if case == "missing":
        styles = ""
    elif case == "duplicate":
        styles += (f'<pkg:part pkg:name="/word/styles.xml" pkg:contentType="{mime}">'
                   "<pkg:xmlData><w:styles/></pkg:xmlData></pkg:part>")
    document = '<pkg:part pkg:name="/word/document.xml"><pkg:xmlData><w:document/></pkg:xmlData></pkg:part>'
    other = '<pkg:part pkg:name="/word/footer1.xml"><pkg:xmlData><w:ftr/></pkg:xmlData></pkg:part>'
    xml = f'<pkg:package xmlns:pkg="{pkg}" xmlns:w="{word}">{document}{styles}{other}</pkg:package>'
    parsed = runner._flat_opc_dom(xml)
    kept = [node for node in parsed["childNodes"] if node["nodeType"] == 1]
    names = [next(a["value"] for a in node["attributes"] if a["localName"] == "name") for node in kept]
    assert names == (["/word/document.xml", "/word/styles.xml"] if case is None else ["/word/document.xml"])
    if case is None:
        styles_node = kept[1]["childNodes"][0]["childNodes"][0]
        assert (styles_node["namespaceURI"], styles_node["localName"]) == (word, "styles")
        assert styles_node["childNodes"][0]["localName"] == "docDefaults"


@pytest.mark.parametrize("change", ["retired", "replaced", "changed_frame", "baseline_gone", "unstable", "persistent"])
def test_third_activation_process_requires_stable_inventory(monkeypatch, tmp_path, change):
    """A simultaneous Writer must not be mistaken for a retired launcher."""
    path = tmp_path / "test.docx"
    fake_wps(monkeypatch, path)
    owned = runner.OwnedWps(path)
    owned.baseline_pids = {10}
    owned.possible_writer_count = 0
    old = {10, 21, 22, 23}
    stable = {10, 21, 22}
    if change == "replaced":
        current = {10, 21, 24}
    elif change == "baseline_gone":
        current = {21, 22}
    elif change == "persistent":
        current = old
    else:
        current = stable
    samples = iter([old, current, current if change != "unstable" else old, current])
    monkeypatch.setattr(runner, "live_wps_pids", lambda: next(samples))
    monkeypatch.setattr(sys.modules["win32gui"], "IsWindowVisible", lambda _: False)
    monkeypatch.setattr(runner.isolation, "editor_frames",
                        lambda pids: {102 if change == "changed_frame" and len(pids) == 2 else 101: 21})
    if change in {"replaced", "changed_frame", "baseline_gone", "unstable"}:
        with pytest.raises(runner.BackgroundBlocked, match="writer_inventory_changed_before_open"):
            owned._activation_candidates()
    else:
        assert owned._activation_candidates() == (stable if change == "retired" else old) - {10}

@pytest.mark.parametrize("mode", ["stable", "helper_replaced", "changed_twice", "second_at_limit"])
def test_admission_recenses_once_before_activation(monkeypatch, tmp_path, mode):
    owner = runner.OwnedWps(tmp_path / "copy.docx")
    a, b, c = {10}, {11}, {12}
    samples = iter([a, a] if mode == "stable" else [a, b, b, c if mode == "changed_twice" else b])
    seen = []
    monkeypatch.setattr(runner, "live_wps_pids", lambda: next(samples))
    def admit(pids):
        seen.append(pids.copy())
        if mode == "second_at_limit" and pids == b:
            raise runner.BackgroundBlocked("writer_instance_limit")
        return pids.copy()
    frames = []
    def frame(pids):
        frames.append(pids.copy())
        return {500 + min(pids): min(pids)}
    monkeypatch.setattr(runner.isolation, "admission", admit)
    monkeypatch.setattr(runner.isolation, "editor_frames", frame)
    if mode in ("changed_twice", "second_at_limit"):
        with pytest.raises(runner.BackgroundBlocked, match=("writer_instance_limit" if mode == "second_at_limit"
                                                             else "writer_inventory_changed_during_admission")):
            owner._admit_before_activation()
    else:
        last = a if mode == "stable" else b
        assert owner._admit_before_activation() == last
        assert owner.baseline_pids == last and owner.prior_frames == {500 + min(last): min(last)}
    assert seen == ([a] if mode == "stable" else [a, b])
    assert frames == ([a] if mode in ("stable", "second_at_limit") else [a, b])
    assert owner.app is None and owner.doc is None

@pytest.mark.parametrize("ids,expected,reads", [
    ([1, 0, 0x7fffffff, True, -1, 0x80000000], [1, None, 0x7fffffff, None, None, None], 6),
    ([None, 7], [None, None], 1),
])
def test_snapshot_preserves_only_native_para_ids(monkeypatch, ids, expected, reads):
    from types import SimpleNamespace

    seen = []

    class HostParagraph:
        def __init__(self, i):
            self.i = i
            self.Range = SimpleNamespace(Text="x\r", Start=i*2, End=i*2+2, Tables=SimpleNamespace(Count=0))

        @property
        def ParaID(self):
            seen.append(self.i)
            if ids[self.i] is None:
                raise AttributeError("ParaID")
            return ids[self.i]

    doc = SimpleNamespace(Paragraphs=SimpleNamespace(Count=len(ids), Item=lambda i: HostParagraph(i-1)))
    monkeypatch.setattr(runner, "_numbering_witness", lambda rng: {})
    rows = runner.snapshot_rows(doc, "test")["paragraphs"]
    assert [r.get("native_para_id") for r in rows] == expected
    assert len(seen) == reads


@pytest.mark.parametrize("variant", ["pair", "font_not_planned", "text", "row_margin", "style", "metadata", "font_used",
                                     "missing_undo", "disk_changed", "font_only", "margins_only"])
def test_undo_row_materialization_and_font_registry_need_independent_proofs(variant):
    from copy import deepcopy
    from docx import Document
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls
    from docx.oxml.ns import qn

    doc = Document()
    p = doc.add_paragraph("initial text")
    if variant == "font_used":
        p.runs[0].font.name = "TrialFamily"
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "table cell"
    margin = parse_xml('<w:tblCellMar %s><w:top w:w="0" w:type="dxa"/>'
                       '<w:left w:w="108" w:type="dxa"/><w:bottom w:w="0" w:type="dxa"/>'
                       '<w:right w:w="108" w:type="dxa"/></w:tblCellMar>' % nsdecls("w"))
    table._tbl.tblPr.append(margin)
    source = BytesIO()
    doc.save(source)
    if variant != "font_only":
        ex = OxmlElement("w:tblPrEx")
        ex.append(deepcopy(margin))
        table._tbl.tr_lst[0].insert(0, ex)
        if variant == "row_margin":
            ex[0][1].set(qn("w:w"), "107")
    if variant == "text":
        p.runs[0].text = "different text"
    if variant == "style":
        p.runs[0].bold = True
    modified = BytesIO()
    doc.save(modified)
    full = BytesIO()
    with ZipFile(modified) as zp, ZipFile(full, "w") as out:
        for item in zp.infolist():
            blob = zp.read(item)
            if item.filename == "word/fontTable.xml" and variant != "margins_only":
                blob = blob.replace(b"</w:fonts>", b'<w:font w:name="TrialFamily"><w:charset w:val="86"/></w:font></w:fonts>')
            if item.filename == "docProps/core.xml" and variant == "metadata":
                blob += b" "
            out.writestr(item, blob)
    row = {"undo_call_succeeded": variant != "missing_undo", "undo_disk_copy_unchanged": variant != "disk_changed",
           "undo_saved_flag_matches": True}
    accepted = runner.audit_undo(row, source.getvalue(), full.getvalue(),
                                 {"OtherFamily" if variant == "font_not_planned" else "TrialFamily"},
                                 grid_planned=False, corpus=True)
    assert accepted == (variant in {"pair", "font_only", "margins_only"})
    if variant in {"pair", "missing_undo", "disk_changed"}:
        assert row["undo_verification_method"] == "redundant_row_margin_and_planned_font_registration"
    if variant == "font_only":
        assert row["undo_verification_method"] == "planned_font_registration_only"
    elif variant == "margins_only":
        assert row["undo_verification_method"] == "redundant_row_margin_only"


@pytest.mark.parametrize("case", [
    "exact", "wrong_effect", "changed_left", "changed_extent", "changed_anchor", "changed_text",
    "changed_style", "changed_para_id", "changed_media", "changed_relation", "other_package_part",
    "applied_picture_changed", "applied_para_id_changed", "applied_media_changed", "applied_relation_changed",
    "unplanned_font", "one_font", "replaced_font", "referenced_font", "embedded_font",
    "missing_application", "wrong_application_digest", "wrong_application_phase", "unverified_structure",
    "unbound_window", "failed_undo", "disk_changed",
])
def test_undo_picture_and_two_font_registrations_requires_exact_three_capture_proof(case):
    from base64 import b64decode
    from hashlib import sha256
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from lxml import etree

    main, fonts, rels, media = ("word/document.xml", "word/fontTable.xml",
                               "word/_rels/document.xml.rels", "word/media/image1.png")
    doc = Document()
    paragraph = doc.add_paragraph("unmodified content")
    paragraph._p.set(qn("w14:paraId"), "11223344")
    paragraph.add_run().add_picture(BytesIO(b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg=="
    )))
    inline = paragraph._p.xpath(".//wp:inline")[0]
    effect = OxmlElement("wp:effectExtent")
    for key, value in {"l": "0", "t": "0", "r": "12700", "b": "12700"}.items():
        effect.set(key, value)
    inline.insert(1, effect)
    if case == "referenced_font":
        paragraph.runs[0].font.name = "TrialFamilyA"
    packed = BytesIO()
    doc.save(packed)

    def package(data, changes, *, extra=None):
        target = BytesIO()
        with ZipFile(BytesIO(data)) as old, ZipFile(target, "w") as new:
            for item in old.infolist():
                blob = old.read(item.filename)
                new.writestr(item, changes.get(item.filename, lambda b: b)(blob))
            for part, blob in (extra or {}).items():
                new.writestr(part, blob)
        return target.getvalue()

    def transform(data, edit=lambda root: None):
        root = etree.fromstring(data)
        edit(root)
        return etree.tostring(root, encoding="UTF-8")

    def extent(root):
        return next(root.iter(qn("wp:effectExtent")))

    def zero_effect(root):
        extent(root).set("r", "0")
        extent(root).set("b", "0")

    def changed_after(root):
        zero_effect(root)
        if case == "wrong_effect":
            extent(root).set("r", "1000")
        elif case == "changed_left":
            extent(root).set("l", "1")
        elif case == "changed_extent":
            next(root.iter(qn("wp:extent"))).set("cx", "1")
        elif case == "changed_anchor":
            next(root.iter(qn("wp:inline"))).tag = qn("wp:anchor")
        elif case == "changed_text":
            next(root.iter(qn("w:t"))).text = "different content"
        elif case == "changed_style":
            p = next(root.iter(qn("w:p")))
            p.insert(0, OxmlElement("w:pPr"))
        elif case == "changed_para_id":
            next(root.iter(qn("w:p"))).set(qn("w14:paraId"), "11223345")

    def changed_applied(root):
        if case == "applied_picture_changed":
            next(root.iter(qn("wp:extent"))).set("cx", "1")
        elif case == "applied_para_id_changed":
            next(root.iter(qn("w:p"))).set(qn("w14:paraId"), "11223345")

    def append_fonts(data):
        names = ("TrialFamilyA",) if case == "one_font" else ("TrialFamilyA", "TrialFamilyB")
        records = b"".join(f'<w:font w:name="{name}"><w:charset w:val="86"/></w:font>'.encode() for name in names)
        if case == "embedded_font":
            records = records.replace(b"charset", b"embedRegular")
        elif case == "replaced_font":
            data = data.replace(b"Symbol", b"AlteredExisting")
        return data.replace(b"</w:fonts>", records + b"</w:fonts>")

    source = package(packed.getvalue(), {main: transform})
    edits = {main: lambda b: transform(b, changed_after), fonts: append_fonts}
    writes = {main: lambda b: transform(b, changed_applied), fonts: append_fonts}
    if case == "changed_media":
        edits[media] = lambda b: b + b"x"
    elif case == "applied_media_changed":
        writes[media] = lambda b: b + b"x"
    elif case in {"changed_relation", "applied_relation_changed"}:
        (edits if case == "changed_relation" else writes)[rels] = (
            lambda b: b.replace(b"media/image1.png", b"media/image2.png")
        )
    elif case == "other_package_part":
        edits["docProps/core.xml"] = lambda b: b + b" "
    restored, applied = package(source, edits), package(source, writes)
    allowed = {"TrialFamilyA"} if case == "unplanned_font" else {"TrialFamilyA", "TrialFamilyB"}
    row = {
        "status": "PASS", "undo_call_succeeded": case != "failed_undo",
        "undo_disk_copy_unchanged": case != "disk_changed", "undo_saved_flag_matches": True,
        "window_hidden_and_bound": case != "unbound_window",
        "structure_verified": case != "unverified_structure",
        "live_artifact_phase": "before_apply" if case == "wrong_application_phase" else "after_apply_before_undo",
        "live_artifact_sha256": "different" if case == "wrong_application_digest" else sha256(applied).hexdigest(),
    }
    accepted = runner.audit_undo(
        row, source, restored, allowed, grid_planned=False, corpus=True,
        applied_package=None if case == "missing_application" else applied,
    )
    assert accepted is (case == "exact")
    assert row["undo_evidence"]["word_parts_match"] is False
    if accepted:
        assert row["status"] == "PASS" and row["strict_undo_status"] == "NOT_EXACT"
        assert row["undo_verification_method"] == "verified_picture_effect_extent_and_planned_font_registration"
        assert row["single_undo_restored"] is True and "accepted_warning" not in row
    else:
        assert row["single_undo_restored"] is False
