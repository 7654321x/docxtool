from hashlib import sha256
from threading import RLock
from types import SimpleNamespace

import pytest
from apps.wps.control import native_transport as transport
from apps.wps.control.document_transaction import DocumentTransactionError
from apps.wps.control.logging_adapter import NATIVE_LOG_BATCH_LIMIT


def endpoint(tmp_path, xml="<document>\u672a\u4fdd\u5b58\U0001F600</document>"):
    draft = tmp_path / "Draft.docx"
    draft.write_bytes(b"original disk content")
    path = str(draft)
    proof = {"host_context_id": "active", "host_generation": 2}
    doc = {
        "source_path": path,
        "document_identity": sha256(path.replace("/", "\\").lower().encode()).hexdigest(),
        "document_revision": sha256(xml.encode()).hexdigest(),
    }

    def validate_host(context, generation):
        if (context, generation) != ("active", 2):
            raise DocumentTransactionError("WPS_HOST_SESSION_MISMATCH")

    def claim(request_id):
        assert request_id == "r"
        app._authorized_requests[request_id]["state"] = "starting"
        return {"profile": "test"}

    app = SimpleNamespace(
        _authorization_lock=RLock(), _native_snapshots={},
        _authorized_requests={"r": {"command": "apply", "host_generation": 2, "state": "authorized"}},
        host_bridge=SimpleNamespace(validate_host=validate_host),
        transactions=SimpleNamespace(recovery_required_error=""),
        _claim_apply_authorization=claim,
    )

    def call(action, *, request_id="r", **payload):
        return transport.snapshot_request(app, action, {**proof, **payload}, request_id)

    return app, call, doc, xml


def test_margin_trial_exposes_only_the_explicit_source_document_identity(tmp_path, monkeypatch):
    doc = tmp_path / "sample.docx"
    monkeypatch.setenv("DOCXTOOL_WPS_NATIVE_MARGIN_TRIAL", "1")
    monkeypatch.setenv("DOCXTOOL_WPS_NATIVE_PAGE_BOX_TEST_FILE", str(doc))
    monkeypatch.delenv("DOCXTOOL_WPS_NATIVE_IN_PLACE_TEST", raising=False)
    assert transport.native_snapshot_trial_identity() is None
    monkeypatch.setenv("DOCXTOOL_WPS_NATIVE_IN_PLACE_TEST", "1")
    assert transport.native_snapshot_trial_identity() == transport.native_document_identity(doc.resolve())
    assert transport.native_snapshot_trial_identity() != transport.native_document_identity(tmp_path / "another.docx")
    monkeypatch.setenv("DOCXTOOL_WPS_NATIVE_PAGE_BOX_TEST_FILE", "relative.docx")
    assert transport.native_snapshot_trial_identity() is None
    monkeypatch.setenv("DOCXTOOL_WPS_NATIVE_PAGE_BOX_TEST_FILE", str(doc))
    monkeypatch.setattr(transport.sys, "frozen", True, raising=False)
    assert transport.native_snapshot_trial_identity() is None


def test_native_mode_defaults_off_and_is_never_enabled_in_packaged_launcher(monkeypatch):
    monkeypatch.delenv("DOCXTOOL_WPS_NATIVE_IN_PLACE_TEST", raising=False)
    assert not transport.native_format_test_enabled()
    monkeypatch.setenv("DOCXTOOL_WPS_NATIVE_IN_PLACE_TEST", "1")
    assert transport.native_format_test_enabled()
    monkeypatch.setattr(transport.sys, "frozen", True, raising=False)
    assert not transport.native_format_test_enabled()


def test_inline_first_chunk_retains_authorization_and_digest_checks(tmp_path):
    app, call, doc, xml = endpoint(tmp_path)
    with pytest.raises(DocumentTransactionError, match="WPS_HOST_SESSION_MISMATCH"):
        call("snapshot-start", host_context_id="stale", first_chunk=xml, **doc)
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_SNAPSHOT_CHUNK_INVALID"):
        call("snapshot-start", first_chunk="", **doc)
    assert not app._native_snapshots
    started = call("snapshot-start", first_chunk=xml[:12], **doc)
    assert started["received_chunks"] == 1
    with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_SNAPSHOT_CHUNK_INVALID"):
        call("snapshot-chunk", **started, index=0, text=xml[12:])
    assert call("snapshot-chunk", **started, index=1, text=xml[12:]) == {"received_chunks": 2}
    _, data, _ = call("prepare", **started, chunk_count=2)
    assert data == xml.encode() and not app._native_snapshots


def test_snapshot_binds_request_and_host_and_consumes_utf8_once(tmp_path):
    app, call, doc, xml = endpoint(tmp_path)
    with pytest.raises(DocumentTransactionError, match="WPS_APPLY_AUTHORIZATION_REQUIRED"):
        call("snapshot-start", request_id="other", **doc)
    with pytest.raises(DocumentTransactionError, match="WPS_HOST_SESSION_MISMATCH"):
        call("snapshot-start", host_context_id="stale", **doc)
    started = call("snapshot-start", **doc)
    stream = app._native_snapshots["r"].stream
    try:
        with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_SNAPSHOT_CHUNK_INVALID"):
            call("snapshot-chunk", **started, index=1, text=xml)
        assert call("snapshot-chunk", **started, index=0, text=xml) == {"received_chunks": 1}
        snapshot, data, config = call("prepare", **started, chunk_count=1)
        assert snapshot.source_sha256 == sha256(b"original disk content").hexdigest()
        assert data == xml.encode()
        assert config == {"profile": "test"}
        assert stream.closed and not app._native_snapshots
        with pytest.raises(DocumentTransactionError, match="WPS_APPLY_AUTHORIZATION_REQUIRED"):
            call("prepare", **started, chunk_count=1)
    finally:
        transport.discard_native_snapshot(app, "r")


@pytest.mark.parametrize("contents,count,code", [
    ("different", 1, "WPS_NATIVE_SNAPSHOT_REVISION_MISMATCH"),
    ("different", 2, "WPS_NATIVE_SNAPSHOT_INCOMPLETE"),
])
def test_invalid_snapshot_is_closed_without_consuming_authorization(tmp_path, contents, count, code):
    app, call, doc, _ = endpoint(tmp_path)
    started = call("snapshot-start", **doc)
    stream = app._native_snapshots["r"].stream
    call("snapshot-chunk", **started, index=0, text=contents)
    with pytest.raises(DocumentTransactionError, match=code):
        call("prepare", **started, chunk_count=count)
    assert stream.closed and not app._native_snapshots
    assert app._authorized_requests["r"]["state"] == "authorized"


@pytest.mark.parametrize("case", ["line", "text", "bookmarked_line", "inline", "multi",
                                  "changed_mark", "changed_style", "changed_id",
                                  "application-ribbon", "application-legacy", "application-test", "application-nonribbon"])
def test_whole_prepare_preserves_verified_mark_but_refuses_same_length_edit(tmp_path, monkeypatch, case):
    """Exercise snapshot transport, strict Engine and native planning, not a live Writer."""
    application_mode = case[len("application-"):] if case.startswith("application-") else None
    if application_mode:
        case = "inline"
        monkeypatch.delenv("DOCXTOOL_WPS_NATIVE_IN_PLACE_TEST", raising=False)
        if application_mode == "test":
            monkeypatch.setenv("DOCXTOOL_WPS_NATIVE_IN_PLACE_TEST", "1")
    from docx import Document

    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    from apps.wps.control import logging_adapter as adapter
    from apps.wps.control.native_format_plan import NativeFormatPlanError
    from apps.wps.control.server import WpsControlApplication
    from tests.wps.test_flat_opc import flat_opc_fixture
    from tests.wps.test_wps_native_format_plan import _host

    app = WpsControlApplication(tmp_path / "control", "test-token",
                                machine_runtime=SimpleNamespace(relay_document=lambda document, _kind: document))
    generation = app.host_bridge.register_host("test-host")["host_generation"]
    app._authorized_requests["r"] = {
        "state": "authorized", "command": "apply", "host_generation": generation, "format_config": None,
    }
    if application_mode and application_mode != "nonribbon":
        app._authorized_requests["r"]["source"] = "ribbon"

    def post(action, **body):
        return app.dispatch(transport.NATIVE_ROUTE_PREFIX + action, {
            "host_context_id": "test-host", "host_generation": generation, **body,
        }, request_id="r")

    draft = tmp_path / "Draft.docx"
    Document().save(draft)
    disk = draft.read_bytes()
    texts = [f"第{i}段普通正文内容。" for i in range(34)]
    texts[9] = "前🙂" + "甲" * 54 + "\n" + "乙" * 59 + "。"
    live = Document()
    for i, text in enumerate(texts):
        live.add_paragraph(text)._p.set(qn("w14:paraId"), "%08X" % (101 + i))
    if case == "bookmarked_line":
        para = live.paragraphs[9]._p
        begin, end = OxmlElement("w:bookmarkStart"), OxmlElement("w:bookmarkEnd")
        begin.set(qn("w:name"), "synthetic-bookmark")
        begin.set(qn("w:id"), "1")
        end.set(qn("w:id"), "1")
        para.insert(0, begin)
        para.append(end)
        live.settings._element.find(qn("w:defaultTabStop")).set(qn("w:val"), "610")
    inline = case not in ("line", "text", "bookmarked_line")
    if inline:
        line, = live.paragraphs[9]._p.xpath("./w:r/w:br")
        marker = OxmlElement("w:noBreakHyphen")
        line.getparent().replace(line, marker)
        texts[9] = live.paragraphs[9].text
    if case == "multi":
        from copy import deepcopy
        live.paragraphs[15]._p.get_or_add_pPr().append(deepcopy(live.sections[0]._sectPr))
    data, _ = flat_opc_fixture(live)
    identity = transport.native_document_identity(str(draft))
    raw = texts.copy()
    raw[9] = raw[9].replace("-", "\u2011") if inline else raw[9].replace("\n", "\v")
    if case == "text":
        raw[9] = raw[9].replace("乙", "丙", 1)
    host = _host(raw)
    host["document_identity"] = identity
    for i, item in enumerate(host["paragraphs"]):
        item["native_para_id"] = 101 + i
    if case == "multi":
        host["paragraphs"][15]["raw_text"] += "\f"
    row = host["paragraphs"][9]
    assert row["range_end"] - row["range_start"] == 119
    log_root = tmp_path / "diagnostic"
    adapter.configure_wps_logging(log_root)
    try:
        upload = post("snapshot-start", source_path=str(draft), document_identity=identity,
                      document_revision=sha256(data).hexdigest())
        post("snapshot-chunk", **upload, index=0, text=data.decode("utf-8"))
        if case == "text":
            with pytest.raises(NativeFormatPlanError, match="SOURCE_MAPPING"):
                post("prepare", **upload, chunk_count=1, host_snapshot=host)
            lines = (log_root / "logs/runtime.log").read_text(encoding="utf-8").splitlines()
            line = next(s for s in lines if "native.prepare.host_snapshot_unbound" in s)
            for field in ("request_id=r", "host_paragraph_index=9", "expected_length=118",
                          "actual_length=119", "raw_utf16_length=118", "offset_utf16=58",
                          "expected_in_table=False", "observed_in_table=False", "source_line_break_count=1",
                          "expected_part=text", "observed_part=text", "mismatch_count=1",
                          "failure_reason=host_text_mismatch"):
                assert field in line
            assert "Draft.docx" not in line and all(ch not in line for ch in "🙂甲乙丙")
        else:
            prepared = post("prepare", **upload, chunk_count=1, host_snapshot=host,
                            **({"format_verification": "not_run"} if application_mode and application_mode != "legacy" else {}))
            assert prepared.get("format_verification") == ("not_run" if application_mode == "ribbon" else None)
            plan = prepared["plan"]
            assert plan["preserve_body_objects"] is True
            # A plain manual line break is writable on both sides. An object,
            # bookmark or unsupported inline mark still preserves the whole row.
            writable_break = case == "line"
            assert prepared["preserved_inline_count"] == (0 if writable_break else 1)
            expected = list(range(34)) if writable_break else [i for i in range(34) if i != 9]
            assert [p["host_paragraph_index"] for p in plan["paragraphs"]] == expected
            if writable_break:
                target = plan["paragraphs"][9]
                assert (target["range_start"], target["range_end"]) == (row["range_start"], row["range_end"])
                left, marker_run, right = target["runs"]
                assert [(r["start_utf16"], r["end_utf16"]) for r in (left, marker_run, right)] == [
                    (0, 57), (57, 58), (58, 118)]
                assert left["font"] and right["font"] and marker_run["font"] == {}
                assert marker_run["text_sha256"] == sha256(b"\v").hexdigest()
            assert plan["paragraphs"][expected.index(10)]["range_start"] == row["range_end"]
            op = app.transactions.get_native(prepared["operation_id"], "r")
            assert [p.text for p in Document(op.snapshot_path).paragraphs] == texts
            if inline:
                assert plan["preserve_section_layout"] and not plan.get("page_boxes")
                if case == "multi":
                    from docx.shared import Pt
                    from docxtool.document.configuration.models import PageSettings
                    config = PageSettings.from_config_dict({})
                    fields = {"HeaderDistance": round(config.header_top_cm * 567) / 20,
                              "FooterDistance": round(config.footer_bottom_cm * 567) / 20}
                    assert plan["sections"] == [{"section_index": i, "format": fields} for i in range(2)]
                    # Simulate only the authorized distance writes on each section.
                    for existing in live.sections:
                        existing.header_distance = Pt(fields["HeaderDistance"])
                        existing.footer_distance = Pt(fields["FooterDistance"])
                else:
                    assert not plan["sections"]
                assert "Normal" not in {style["style_id"] for style in plan["styles"]}
                assert app._authorized_requests["r"]["native_structure_expectation"].retained_rows == (9,)
                # Simulate a changed neighbour plus a valid or tampered protected row in the live XML.
                live.paragraphs[8].runs[0].bold = True
                if case == "changed_mark":
                    marker.tag = qn("w:softHyphen")
                elif case == "changed_style":
                    live.styles["Normal"].font.italic = True
                elif case == "changed_id":
                    live.paragraphs[9]._p.set(qn("w14:paraId"), "00DDAAAA")
                proposed, _ = flat_opc_fixture(live)
                ref = dict(source_path=str(draft), document_identity=identity, document_revision=sha256(data).hexdigest(),
                           operation_id=op.operation_id, proposed_revision=sha256(proposed).hexdigest())
                if application_mode:
                    quick = dict(outcome="applied", save_called=False, format_verification="not_run",
                                 transaction_integrity_verified=True)
                    with pytest.raises(DocumentTransactionError, match=("SECTION_STRUCTURE_UNSUPPORTED" if application_mode == "ribbon"
                                                                        else "INVALID_STATE")):
                        post("finish", **ref, **quick)
                proof = post("verify-start", **ref)
                post("verify-chunk", **ref, **proof, index=0, text=proposed.decode())
                if case in ("inline", "multi"):
                    assert post("verify-finish", **ref, **proof, chunk_count=1)["verified"]
                    if application_mode == "ribbon":
                        with pytest.raises(DocumentTransactionError, match="INVALID_STATE"):
                            post("finish", **ref, **quick, verified=True)
                        with pytest.raises(DocumentTransactionError, match="SECTION_STRUCTURE_UNSUPPORTED"):
                            post("finish", **dict(ref, proposed_revision="0" * 64), **quick)
                        assert post("finish", **ref, **quick) == {"state": "applied", "format_verification": "not_run",
                                                                 "transaction_integrity_verified": True}
                        assert app._authorized_requests["r"]["format_verification"] == "not_run"
                        assert not op.live_journal.exists() and not op.snapshot_path.exists()
                    elif application_mode:
                        with pytest.raises(DocumentTransactionError, match="INVALID_STATE"):
                            post("finish", **ref, **quick)
                        assert post("finish", **ref, outcome="applied", save_called=False, verified=True) == {"state": "applied"}
                    else:
                        assert post("finish", **ref, outcome="rolled_back", save_called=False,
                                    verified=True, retry_snapshot=True)["state"] == "rolled_back"
                        assert "native_structure_expectation" not in app._authorized_requests["r"]
                else:
                    with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
                        post("verify-finish", **ref, **proof, chunk_count=1)
                    with pytest.raises(DocumentTransactionError, match="SECTION_STRUCTURE_UNSUPPORTED"):
                        post("start-commit", **ref)
        assert draft.read_bytes() == disk and not app._native_snapshots
    finally:
        adapter._close_wps_handlers(adapter.LOGGER)


def test_snapshot_bounds_utf8_byte_size_and_releases_on_completion(monkeypatch, tmp_path):
    monkeypatch.setattr(transport, "_MAX_CHUNK_BYTES", 5)
    monkeypatch.setattr(transport, "_MAX_SNAPSHOT_BYTES", 7)
    app, call, doc, _ = endpoint(tmp_path)
    started = call("snapshot-start", **doc)
    stream = app._native_snapshots["r"].stream
    try:
        with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_SNAPSHOT_TOO_LARGE"):
            call("snapshot-chunk", **started, index=0, text="\u6587\u6587")
        call("snapshot-chunk", **started, index=0, text="\U0001F600")
        with pytest.raises(DocumentTransactionError, match="WPS_NATIVE_SNAPSHOT_TOO_LARGE"):
            call("snapshot-chunk", **started, index=1, text="\U0001F600")
        assert app._native_snapshots["r"].byte_count == 4
    finally:
        transport.discard_native_snapshot(app, "r")
    assert stream.closed and not app._native_snapshots


@pytest.mark.parametrize("lose_finish_response", [False, True, "structural_proof", "grid_without_footer", "same_verified_break", "unchanged_missing_break", "logged_plan_failure", "retry_snapshot", "review_after_restart", "interrupted", "other_document", "same_session", "unknown_save"])
def test_control_prepares_real_scoped_engine_plan_from_active_snapshot(tmp_path, monkeypatch, lose_finish_response):
    from docx import Document

    from apps.wps.control.server import WpsControlApplication
    from tests.wps.test_flat_opc import flat_opc_fixture
    from tests.wps.test_wps_native_format_plan import _host

    monkeypatch.delenv("DOCXTOOL_WPS_NATIVE_IN_PLACE_TEST", raising=False)
    machine = SimpleNamespace(relay_document=lambda document, _kind: document)
    app = WpsControlApplication(tmp_path / "control", "test-token", machine_runtime=machine)
    generation = app.host_bridge.register_host("test-host")["host_generation"]
    app._authorized_requests["r"] = {
        "state": "authorized", "command": "apply", "host_generation": generation, "format_config": None,
    }

    draft = tmp_path / "Draft.docx"
    saved = Document()
    saved.add_paragraph("Older disk content.")
    saved.save(draft)
    disk_bytes = draft.read_bytes()
    texts = ("\u666e\u901a\u6b63\u6587\u5185\u5bb9\u3002", "\u8fd9\u662f\u672c\u6b21\u6d4b\u8bd5\u7684\u7b2c\u4e8c\u6bb5\u6b63\u6587\u3002")
    live = Document()
    for paragraph in texts:
        live.add_paragraph(paragraph)
    if lose_finish_response is False:
        live.paragraphs[1].alignment = 2
    if lose_finish_response == "same_verified_break":
        live.paragraphs[0].paragraph_format.page_break_before = True
    data, _ = flat_opc_fixture(live)
    identity = transport.native_document_identity(str(draft))
    document_ref = {
        "source_path": str(draft),
        "document_identity": identity,
        "document_revision": sha256(data).hexdigest(),
    }
    host = _host(texts)
    host["document_identity"] = identity

    def post(action, **body):
        return app.dispatch(transport.NATIVE_ROUTE_PREFIX + action, {
            "host_context_id": "test-host", "host_generation": generation, **body,
        }, request_id="r")

    independent = lose_finish_response in ("review_after_restart", "interrupted", "other_document", "same_session", "unknown_save")
    if independent:
        from apps.wps.control.document_transaction import DocumentTransactionManager
        from apps.wps.control.transactions import native

        original = tmp_path / "original.docx"
        saved.save(original)
        prior_path = original if lose_finish_response == "other_document" else draft
        previous = app.transactions.prepare_native(prior_path, request_id="prior", generation=1,
                                                   revision="1" * 64, snapshot_path=original if prior_path == draft else draft)
        backup = previous.snapshot_path.read_bytes()
        if lose_finish_response == "unknown_save":
            app.transactions.start_native_commit(previous.operation_id, request_id="prior", source_path=draft,
                                                  generation=1, revision=previous.revision)
        elif lose_finish_response != "interrupted":
            app.transactions.mark_native_host_unknown("prior")
        marker = app.transactions.journal_path.read_bytes()
        if lose_finish_response != "same_session":
            app.transactions = DocumentTransactionManager(app.transactions.log_dir,
                                                           recognition_relay=app.transactions.recognition_relay)
        if lose_finish_response == "other_document":
            original.unlink()
        if lose_finish_response == "review_after_restart":
            saved.add_paragraph("a newer save")
            saved.save(draft)
            disk_bytes = draft.read_bytes()
        with pytest.raises(DocumentTransactionError, match="RECOVERY_REQUIRED"):
            post("snapshot-start", **document_ref)
        events = []
        monkeypatch.setattr(native, "log_event", lambda *args: events.append(args))
        app._authorized_requests["r"]["source"] = "ribbon"
        if lose_finish_response != "other_document":
            with pytest.raises(DocumentTransactionError, match="RECOVERY_REQUIRED"):
                post("snapshot-start", **document_ref)
            assert not app._native_snapshots
            assert app.transactions.recovery_required_error
            assert app.transactions.journal_path.read_bytes() == marker
            assert previous.snapshot_path.read_bytes() == backup
            assert draft.read_bytes() == disk_bytes
            assert events[-1][2] == "transaction.native.review.blocked"
            return
        upload = post("snapshot-start", **document_ref)
        assert app.transactions.recovery_required_error
        assert app.transactions.journal_path.read_bytes() == marker
    else:
        upload = post("snapshot-start", **document_ref)
    assert post("snapshot-chunk", **upload, index=0, text=data.decode("utf-8"))["received_chunks"] == 1
    if lose_finish_response == "logged_plan_failure":
        from apps.wps.control import logging_adapter as adapter
        from apps.wps.control import native_format_plan as planner

        def refuse(*args, **kwargs):
            raise planner.NativeFormatPlanError("WPS_NATIVE_PLAN_PARAGRAPH_PROPERTY_UNSUPPORTED", {
                "property_group": "paragraph_ooxml", "property_name": "tabs", "property_origin": "engine_paragraph",
                "host_paragraph_index": 1, "source_index": 1, "output_index": 1,
            })
        monkeypatch.setattr(planner, "build_native_format_plan", refuse)
        log_root = tmp_path / "diagnostic"
        adapter.configure_wps_logging(log_root)
        try:
            with pytest.raises(planner.NativeFormatPlanError, match="PARAGRAPH_PROPERTY_UNSUPPORTED"):
                post("prepare", **upload, chunk_count=1, host_snapshot=host, selected_host_paragraph_indexes=[1])
            output = (log_root / "logs/runtime.log").read_text(encoding="utf-8")
            line = next(line for line in output.splitlines() if "native.prepare.property_unsupported" in line)
            for value in ("request_id=r", "host_paragraph_index=1", "source_index=1",
                          "property_origin=engine_paragraph", "property_name=tabs"):
                assert value in line
            assert "Draft.docx" not in line and texts[1] not in line
            assert draft.read_bytes() == disk_bytes
            assert not app._native_snapshots
        finally:
            adapter._close_wps_handlers(adapter.LOGGER)
        return
    prepared = post("prepare", **upload, chunk_count=1, host_snapshot=host, selected_host_paragraph_indexes=[1],
                    direct_cleanup=lose_finish_response is False)
    assert prepared["native_log_batch_limit"] == NATIVE_LOG_BATCH_LIMIT
    planned, = prepared["plan"]["paragraphs"]
    if lose_finish_response is False:
        assert planned["direct_cleanup"] == {"paragraph": True}
    else:
        assert "direct_cleanup" not in planned
    assert planned["host_paragraph_index"] == 1
    assert planned["text_sha256"] == sha256(texts[1].encode()).hexdigest()
    assert planned["format"]["LineSpacing"] == 28
    operation = app.transactions.get_native(prepared["operation_id"], "r")
    assert [par.text for par in Document(operation.snapshot_path).paragraphs] == list(texts)
    assert draft.read_bytes() == disk_bytes
    if independent:
        assert app.transactions.recovery_required_error
        assert app.transactions.journal_path.read_bytes() == marker
        assert previous.snapshot_path.read_bytes() == backup
        assert prepared["operation_id"] != previous.operation_id
        assert post("finish", **document_ref, operation_id=operation.operation_id,
                    outcome="rolled_back", save_called=False, verified=True) == {"state": "rolled_back"}
        assert [event[2] for event in events] == [
            "transaction.native.prepare.completed", "transaction.native.review.pending",
            "transaction.native.review.completed", "transaction.native.receipt.completed",
        ]
        assert all(event[-1]["request_id"] == "r" for event in events)
        for event in events[1:3]:
            assert event[-1]["previous_state"] == "rolled_back"
            assert event[-1]["operation_id_short"] == operation.operation_id[:12]
            assert event[-1]["duration_ms"] >= 0
        assert "Draft.docx" not in str(events) and texts[1] not in str(events)
        return
    if lose_finish_response in ("structural_proof", "grid_without_footer"):
        from dataclasses import replace

        from apps.wps.control import native_format_plan as planner

        checked = []
        def verify(source, proposed, boxes, formatted_sections, planned_font_names):
            assert not planned_font_names
            checked.append((source.paragraphs[0].text, proposed.paragraphs[-1].text, boxes, formatted_sections))
        monkeypatch.setattr(planner, "verify_page_box_preservation", verify)
        boxes, sections = None, ()
        if lose_finish_response == "grid_without_footer":
            sections = ({"section_index": 0, "text_grid": {"layout_mode": 0}},)
        else:
            boxes = [{"kind": "default"}]
        pending = app._authorized_requests["r"]
        pending["native_structure_expectation"] = replace(
            pending["native_structure_expectation"], page_boxes=boxes, formatted_sections=sections,
        )
        proposed_doc = Document()
        proposed_doc.add_paragraph("isolated proposed snapshot")
        proposed, _ = flat_opc_fixture(proposed_doc)
        revision = sha256(proposed).hexdigest()
        ref = dict(document_ref, operation_id=operation.operation_id, proposed_revision=revision)
        with pytest.raises(DocumentTransactionError, match="SECTION_STRUCTURE_UNSUPPORTED"):
            post("start-commit", **ref)
        with pytest.raises(DocumentTransactionError, match="SECTION_STRUCTURE_UNSUPPORTED"):
            post("finish", **ref, outcome="applied", save_called=False, verified=True)
        proof = post("verify-start", **ref, first_chunk=proposed.decode())
        assert proof["received_chunks"] == 1
        assert post("verify-finish", **ref, **proof, chunk_count=1) == {"verified": True, "revision": revision}
        assert checked == [(texts[0], "isolated proposed snapshot", boxes, sections)]
        assert not app._native_snapshots
        with pytest.raises(DocumentTransactionError, match="SECTION_STRUCTURE_UNSUPPORTED"):
            post("start-commit", **dict(ref, proposed_revision="1" * 64))
        assert post("finish", **ref, outcome="applied", save_called=False, verified=True) == {"state": "applied"}
    elif lose_finish_response in ("same_verified_break", "unchanged_missing_break"):
        from dataclasses import replace

        from apps.wps.control.native_format_plan import NativeFormatPlanError

        pending = app._authorized_requests["r"]
        pending["native_structure_expectation"] = replace(pending["native_structure_expectation"], attachment_breaks=(0,))
        ref = dict(document_ref, operation_id=operation.operation_id, proposed_revision=document_ref["document_revision"])
        proof = post("verify-start", **ref)
        post("verify-chunk", **ref, **proof, index=0, text=data.decode())
        if lose_finish_response == "same_verified_break":
            assert post("verify-finish", **ref, **proof, chunk_count=1)["verified"] is True
            assert post("start-commit", **ref) == {"state": "commit_started"}
        else:
            with pytest.raises(NativeFormatPlanError, match="PROTECTED_RANGE"):
                post("verify-finish", **ref, **proof, chunk_count=1)
            with pytest.raises(DocumentTransactionError, match="SECTION_STRUCTURE_UNSUPPORTED"):
                post("start-commit", **ref)
    elif lose_finish_response == "retry_snapshot":
        assert post("finish", **document_ref, operation_id=operation.operation_id,
                    outcome="rolled_back", save_called=False, verified=True,
                    retry_snapshot=True) == {"state": "rolled_back"}
        assert operation.snapshot_path.is_file()
        other = tmp_path / "different.docx"
        other.write_bytes(disk_bytes)
        different = dict(document_ref, source_path=str(other),
                         document_identity=transport.native_document_identity(other))
        with pytest.raises(DocumentTransactionError, match="DOCUMENT_IDENTITY_INVALID"):
            post("snapshot-start", **different)
        upload = post("snapshot-start", **document_ref)
        post("snapshot-chunk", **upload, index=0, text=data.decode())
        prepared = post("prepare", **upload, chunk_count=1, host_snapshot=host,
                        selected_host_paragraph_indexes=[1])
        ref = dict(document_ref, operation_id=prepared["operation_id"])
        assert ref["operation_id"] != operation.operation_id
        with pytest.raises(DocumentTransactionError, match="INVALID_STATE"):
            post("finish", **ref, outcome="rolled_back", save_called=False, verified=True, retry_snapshot=True)
        assert post("finish", **ref, outcome="applied", save_called=False, verified=True) == {"state": "applied"}
    elif lose_finish_response:
        assert post("start-commit", **document_ref, operation_id=operation.operation_id) == {"state": "commit_started"}
        app._complete_local_request({"active_request": {
            "request_status": "UNKNOWN", "command": "apply", "request_id": "r",
            "error_code": "WPS_TRANSACTION_RECOVERY_REQUIRED",
        }})
        assert app.transactions.recovery_required_error == "WPS_TRANSACTION_RECOVERY_REQUIRED"
        assert operation.snapshot_path.exists()
        assert app.transactions.get_native(operation.operation_id, "r").state == "recovery_required"
    else:
        assert post("finish", **document_ref, operation_id=operation.operation_id,
                    outcome="rolled_back", save_called=False, verified=True) == {"state": "rolled_back"}
        assert operation.snapshot_path.is_file()
    assert draft.read_bytes() == disk_bytes


@pytest.mark.parametrize("first_outcome", ["rolled_back", "recovery_required", "applied"])
def test_reopened_ribbon_document_always_replans_unsaved_edits(tmp_path, first_outcome):
    from docx import Document

    from apps.wps.control.server import WpsControlApplication
    from tests.wps.test_flat_opc import flat_opc_fixture
    from tests.wps.test_wps_native_format_plan import _host

    source = tmp_path / "draft.docx"
    Document().save(source)
    original = source.read_bytes()
    identity = transport.native_document_identity(source)
    machine = SimpleNamespace(relay_document=lambda doc, kind: doc)
    app = WpsControlApplication(tmp_path / "control", "test-token", machine_runtime=machine)
    operations = []
    for request, outcome in [("first", first_outcome), ("second", "applied")]:
        generation = app.host_bridge.register_host(request)["host_generation"]
        app._authorized_requests[request] = dict(state="authorized", command="apply", source="ribbon",
                                                  host_generation=generation, format_config=None)
        texts = ["普通正文内容。", "本次未保存的第二段正文。" + request]
        live = Document()
        for text in texts:
            live.add_paragraph(text)
        data, _ = flat_opc_fixture(live)
        ref = dict(document_identity=identity, document_revision=sha256(data).hexdigest(), source_path=str(source))

        def post(action, **body):
            return app.dispatch(transport.NATIVE_ROUTE_PREFIX + action, {
                "host_context_id": request, "host_generation": generation, **body,
            }, request_id=request)

        upload = post("snapshot-start", **ref)
        post("snapshot-chunk", **upload, index=0, text=data.decode())
        result = post("prepare", **upload, chunk_count=1, host_snapshot=dict(_host(texts), document_identity=identity),
                      selected_host_paragraph_indexes=[1])
        assert result["plan"]["paragraphs"][0]["text_sha256"] == sha256(texts[1].encode()).hexdigest()
        op = app.transactions.get_native(result["operation_id"], request)
        operations.append(op)
        assert post("finish", **ref, operation_id=op.operation_id, outcome=outcome,
                    save_called=False, verified=outcome != "recovery_required") == {"state": outcome}
        assert source.read_bytes() == original
    first, second = operations
    assert first.request_id != second.request_id and first.operation_id != second.operation_id
    assert first.revision != second.revision
    assert not second.snapshot_path.exists() and not app.transactions.recovery_error
    if first_outcome == "applied":
        assert not first.snapshot_path.exists()
    else:
        assert Document(first.snapshot_path).paragraphs[1].text.endswith("first")


@pytest.mark.parametrize("layout_aware", [False, True])
def test_ribbon_prepare_two_position_blank_and_nine_mark_properties(tmp_path, monkeypatch, layout_aware):
    from docx import Document
    from docx.oxml import OxmlElement

    from apps.wps.control import native_format_routes
    from apps.wps.control.server import WpsControlApplication
    from tests.wps.test_flat_opc import flat_opc_fixture
    from tests.wps.test_wps_native_format_plan import _host

    events = []
    monkeypatch.setattr(native_format_routes, "log_event", lambda *args: events.append(args))
    app = WpsControlApplication(tmp_path / "control", "test-token",
                                machine_runtime=SimpleNamespace(relay_document=lambda document, _kind: document))
    generation = app.host_bridge.register_host("blank-host")["host_generation"]
    app._authorized_requests["r"] = dict(source="ribbon", state="authorized", command="apply",
                                         host_generation=generation, format_config=None)

    def post(action, **body):
        return app.dispatch(transport.NATIVE_ROUTE_PREFIX + action,
                            dict(host_context_id="blank-host", host_generation=generation, **body), request_id="r")

    path = tmp_path / "saved.docx"
    doc = Document()
    doc.add_paragraph("旧稿")
    doc.save(path)
    disk = path.read_bytes()
    doc.paragraphs[0].clear()
    mark = OxmlElement("w:rPr")
    for tag in ("b", "i", "bCs", "iCs", "caps", "smallCaps", "strike", "noProof", "outline"):
        mark.append(OxmlElement("w:" + tag))
    title_paragraph = doc.add_paragraph("一、核对标题")
    title_paragraph._p.get_or_add_pPr().append(mark)
    title_paragraph.alignment = 2
    doc.add_paragraph("这是本次未保存的正文。").alignment = 2
    data, _ = flat_opc_fixture(doc)
    ref = dict(source_path=str(path), document_identity=transport.native_document_identity(str(path)),
               document_revision=sha256(data).hexdigest())
    host = dict(_host([p.text for p in doc.paragraphs]), document_identity=ref["document_identity"])
    for i, row in enumerate(host["paragraphs"]):
        row["range_start"] += int(i > 0)
        row["range_end"] += 1
    cap = post("snapshot-start", **ref)
    post("snapshot-chunk", **cap, index=0, text=data.decode())
    prepared = post("prepare", **cap, chunk_count=1, host_snapshot=host, direct_cleanup=True,
                    cleanup_with_layout=layout_aware)
    title, body = prepared["plan"]["paragraphs"]
    assert title["range_start"] == 2 and title["verify_source_layout"]
    assert title.get("direct_cleanup") == ({"paragraph": True} if layout_aware else None)
    plan_time, = [e[-1] for e in events if e[2] == "native.prepare.plan"]
    prepared_time, = [e[-1] for e in events if e[2] == "native.prepare.completed"]
    assert plan_time["paragraph_count"] == 2 and plan_time["request_id"] == prepared_time["request_id"] == "r"
    assert 0 <= plan_time["duration_ms"] <= prepared_time["duration_ms"]
    assert prepared_time["native_plan_ms"] == plan_time["duration_ms"]
    for field in ("flat_opc_ms", "engine_ms", "native_plan_ms", "transaction_ms"):
        assert 0 <= prepared_time[field] <= prepared_time["duration_ms"]
    decisions = [e[-1] for e in events if e[2] == "native.prepare.cleanup"]
    assert all(e["request_id"] == "r" and e["stage"] == "prepare" for e in decisions)
    assert sum(e["paragraph_count"] for e in decisions if e["property_group"] == "paragraph"
               and e["reason"] == "eligible") == (2 if layout_aware else 1)
    assert body["direct_cleanup"] == {"paragraph": True}
    assert prepared["preserved_inline_count"] == 0
    assert any(e[2] == "native.prepare.leading_empty_preserved" and e[-1]["source_index"] == 0 for e in events)
    assert "未保存的正文" not in repr(events) and "outline" not in repr(events)
    assert path.read_bytes() == disk
    assert post("finish", **ref, operation_id=prepared["operation_id"], outcome="rolled_back",
                save_called=False, verified=True)["state"] == "rolled_back"


@pytest.mark.parametrize("reject", [False, True])
def test_summary_receipt_overlaps_render_but_native_plan_waits_for_success(tmp_path, monkeypatch, reject):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from docx import Document
    from apps.wps.control import format_current_document as format_module
    from apps.wps.control.server import WpsControlApplication
    from tests.wps.test_flat_opc import flat_opc_fixture
    from tests.wps.test_wps_native_format_plan import _host

    entered, rendered, release = Event(), Event(), Event()
    summary_calls = []
    def summary(count, kind):
        summary_calls.append((count, kind))
        entered.set()
        assert release.wait(10)
        if reject:
            raise RuntimeError("WPS_RELAY_RESPONSE_INVALID")

    original_render = format_module.format_recognized_official_document
    def render(*args, **kwargs):
        assert entered.wait(5), "recognition receipt must be started before rendering"
        output = original_render(*args, **kwargs)
        rendered.set()
        return output
    monkeypatch.setattr(format_module, "format_recognized_official_document", render)
    def legacy(*_):
        pytest.fail("a positively negotiated summary must not use V1")
    runtime = SimpleNamespace(summary_relay_available=True, relay_summary=summary, relay_document=legacy)
    app = WpsControlApplication(tmp_path / "control", "test-token", machine_runtime=runtime)
    generation = app.host_bridge.register_host("summary-host")["host_generation"]
    app._authorized_requests["r"] = dict(source="ribbon", state="authorized", command="apply",
                                         host_generation=generation, format_config=None)
    def post(action, **body):
        return app.dispatch(transport.NATIVE_ROUTE_PREFIX + action,
                            dict(host_context_id="summary-host", host_generation=generation, **body), request_id="r")
    path = tmp_path / "saved.docx"
    doc = Document()
    doc.add_paragraph("Synthetic notification")
    doc.add_paragraph("Synthetic body text.")
    doc.save(path)
    disk = path.read_bytes()
    data, _ = flat_opc_fixture(doc)
    ref = dict(source_path=str(path), document_identity=transport.native_document_identity(str(path)),
               document_revision=sha256(data).hexdigest())
    host = dict(_host([p.text for p in doc.paragraphs]), document_identity=ref["document_identity"])
    cap = post("snapshot-start", **ref)
    post("snapshot-chunk", **cap, index=0, text=data.decode())
    with ThreadPoolExecutor(max_workers=1) as caller:
        pending = caller.submit(post, "prepare", **cap, chunk_count=1, host_snapshot=host)
        try:
            assert rendered.wait(10), "render should finish while the summary receipt remains pending"
            assert not pending.done()
            assert not app.transactions._live_native
            assert path.read_bytes() == disk
        finally:
            release.set()
        if reject:
            with pytest.raises(RuntimeError, match="WPS_RELAY_RESPONSE_INVALID"):
                pending.result(timeout=10)
            assert not app.transactions._live_native
        else:
            prepared = pending.result(timeout=10)
            assert prepared["state"] == "prepared"
            assert post("finish", **ref, operation_id=prepared["operation_id"], outcome="rolled_back",
                        save_called=False, verified=True)["state"] == "rolled_back"
    assert summary_calls == [(2, "official")]
    assert path.read_bytes() == disk


def test_concurrent_snapshot_uploads_do_not_displace_or_consume_one_another(tmp_path):
    app, call, doc, xml = endpoint(tmp_path)
    app._authorized_requests["second"] = dict(app._authorized_requests["r"])
    first = call("snapshot-start", **doc)
    second = call("snapshot-start", request_id="second", **doc)
    assert first != second
    with pytest.raises(DocumentTransactionError, match="SNAPSHOT_NOT_FOUND"):
        call("snapshot-chunk", **first, request_id="second", index=0, text=xml)
    with pytest.raises(DocumentTransactionError, match="SESSION_MISMATCH"):
        call("snapshot-chunk", **first, host_context_id="stale", index=0, text=xml)
    call("snapshot-chunk", **first, index=0, text=xml)
    stream = app._native_snapshots["second"].stream
    transport.discard_native_snapshot(app, "second")
    assert stream.closed
    assert call("prepare", **first, chunk_count=1)[1] == xml.encode()
    assert not app._native_snapshots


def test_stalled_preflight_warns_once_without_mutation_and_ignores_late_logs(tmp_path, monkeypatch):
    from apps.wps.control import server

    app = server.WpsControlApplication(tmp_path / "control", "isolated")
    op = "a" * 32
    app._authorized_requests["r"] = dict(state="executing", operation_id=op, native_in_place=True)
    messages = []
    monkeypatch.setattr(server, "log_event", lambda *args: messages.append(args))
    clock = SimpleNamespace(monotonic=lambda: 2)
    monkeypatch.setattr(server, "time", clock)

    def checkpoint(seq, name):
        app.dispatch("/v1/log", {"event": "format.native.checkpoint", "details": {
            "host_phase": "preflight", "event_sequence": seq, "operation_id_short": op[:12],
            "checkpoint": name, "stage": "original_readback",
        }}, request_id="r")

    checkpoint(1, "preflight_step")
    clock.monotonic = lambda: 18
    app.check_preflight_progress()
    app.check_preflight_progress()
    checkpoint(3, "preflight_passed")
    checkpoint(2, "preflight_progress")
    clock.monotonic = lambda: 40
    app.check_preflight_progress()
    warnings = [entry for entry in messages if entry[2] == "native.preflight.stalled"]
    assert len(warnings) == 1
    assert warnings[0][-1]["duration_ms"] == 16000
    assert warnings[0][-1]["stage"] == "original_readback"
    assert app._authorized_requests["r"]["state"] == "executing"
    assert not app.transactions.recovery_required_error

@pytest.mark.parametrize(("shape", "changed"), [
    (shape, changed) for shape in ("plain", "mark", "bookmark") for changed in (False, True)
] + [("settings", True), ("template_removed", False), ("template_retained", False)])
def test_original_layout_bundle_and_an_external_footer_follow_formal_readback(tmp_path, monkeypatch, changed, shape):
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from apps.wps.control.native_format_plan import NativeFormatPlanError
    from apps.wps.control.server import WpsControlApplication
    from tests.wps.test_flat_opc import flat_opc_fixture
    from apps.wps.control import native_format_routes
    from tests.wps.test_wps_native_format_plan import _anchored_paragraphs, _host

    with_mark = shape in ("mark", "bookmark")
    with_bookmarks = shape == "bookmark"
    events = []
    monkeypatch.setattr(native_format_routes, "log_event", lambda *args: events.append(args))

    app = WpsControlApplication(tmp_path / "control", "test-token",
                                machine_runtime=SimpleNamespace(relay_document=lambda doc, _kind: doc))
    generation = app.host_bridge.register_host("layout-preservation")["host_generation"]
    app._authorized_requests["r"] = {
        "source": "ribbon", "state": "authorized", "command": "apply",
        "host_generation": generation, "format_config": None,
    }

    doc = Document()
    texts = ("关于对照测试的通知", "普通公文正文保持原位。")
    template = shape.startswith("template_")
    if template:
        texts += tuple(f"核对第{i}项，原有公文正文保持不变。" for i in range(86))
        doc.styles.add_style("Unused fixture", 1)._element.get_or_add_pPr().append(OxmlElement("w:bidi"))
    if with_mark:
        # Synthetic 49-paragraph reproduction. The user trace identified
        # pPr/rPr at index 1 but did not expose its child values.
        texts += tuple(f"第 {i} 项核查记录，普通正文内容保持不变。" for i in range(47))
    for text in texts:
        doc.add_paragraph(text)
    if with_mark:
        marker = OxmlElement("w:rPr")
        for key, values in (("rFonts", {"hint": "eastAsia", "eastAsia": "MarkerFont"}),
                            ("b", {}), ("sz", {"val": "38"}), ("lang", {"eastAsia": "zh-CN", "val": "en-US"})):
            child = OxmlElement("w:" + key)
            for name, value in values.items():
                child.set(qn("w:" + name), value)
            marker.append(child)
        doc.paragraphs[1]._p.get_or_add_pPr().append(marker)
    if with_bookmarks:
        _anchored_paragraphs(doc)
        texts = tuple(p.text for p in doc.paragraphs)
    footer = doc.sections[0].footer.paragraphs[0]
    footer.add_run("fixture footer")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    props = doc.paragraphs[0]._p.get_or_add_pPr()
    if template:
        mark = OxmlElement("w:rPr")
        mark.append(OxmlElement("w:privateDecoration"))
        props.append(mark)
        doc.paragraphs[1].runs[0].font.strike = True
    for tag, flag in (("wordWrap", None), ("topLinePunct", None), ("autoSpaceDE", None),
                      ("autoSpaceDN", None), ("bidi", "0"), ("adjustRightInd", None), ("textAlignment", "auto")):
        node = OxmlElement("w:" + tag)
        if flag is not None:
            node.set(qn("w:val"), flag)
        props.append(node)
    draft = tmp_path / "synthetic.docx"
    doc.save(draft)
    original = draft.read_bytes()
    data, _ = flat_opc_fixture(doc)
    identity = transport.native_document_identity(str(draft))
    ref = dict(source_path=str(draft), document_identity=identity, document_revision=sha256(data).hexdigest())
    host = _host(texts)
    host["document_identity"] = identity

    def post(action, **body):
        return app.dispatch(transport.NATIVE_ROUTE_PREFIX + action,
                            dict(host_context_id="layout-preservation", host_generation=generation, **body), request_id="r")

    cap = post("snapshot-start", **ref)
    post("snapshot-chunk", **ref, **cap, index=0, text=data.decode())
    draft_result = post("prepare", **ref, **cap, chunk_count=1, host_snapshot=host,
                        selected_host_paragraph_indexes=None, direct_cleanup=template, cleanup_with_layout=template,
                        template_cleanup=template)
    plan = draft_result["plan"]
    assert plan["preserve_section_layout"]
    assert plan["paragraphs"][0]["verify_source_layout"]
    assert "WordWrap" not in plan["paragraphs"][0]["format"]
    if template:
        assert len(plan["paragraphs"]) == 88 and plan["paragraphs"][1]["decoration_cleanup"] == {"font": True}
        decisions = {e[-1]["reason"] for e in events if e[2] == "native.prepare.template_format"}
        assert {"direction_verified", "metadata_preserved", "decoration_reset"} <= decisions
        if shape == "template_removed":
            doc.paragraphs[1].runs[0].font.strike = None
    if with_mark:
        assert len(texts) == 49
        omit = {5, 30} if with_bookmarks else set()
        assert [x["source_index"] for x in plan["paragraphs"]] == [i for i in range(49) if i not in omit]
        if with_bookmarks:
            assert plan["preserve_body_objects"]
            notices = [e[-1] for e in events if e[2] == "native.prepare.bookmark_preserved"]
            assert [e["source_index"] for e in notices] == [5, 30]
            assert all(e["request_id"] == "r" and e["stage"] == "prepare" for e in notices)
            assert "fixtureUserMark" not in repr(events)
        assert plan["paragraphs"][1]["verify_source_layout"]
        assert "MarkerFont" not in repr(plan)
        assert plan["paragraphs"][1]["runs"][-1]["end_utf16"] == len(texts[1])

    doc.paragraphs[0].paragraph_format.keep_with_next = True
    if shape == "settings":
        protected = OxmlElement("w:documentProtection")
        protected.set(qn("w:salt"), "private-source-setting")
        doc.settings._element.append(protected)
    elif changed and with_bookmarks:
        bookmark = doc.paragraphs[30]._p.xpath("./w:bookmarkEnd")[0]
        doc.paragraphs[30]._p.append(bookmark)
    elif changed and with_mark:
        marker.find(qn("w:sz")).set(qn("w:val"), "36")
    elif changed:
        props.find(qn("w:wordWrap")).set(qn("w:val"), "off")
    proposed, _ = flat_opc_fixture(doc)
    ref = dict(ref, operation_id=draft_result["operation_id"], proposed_revision=sha256(proposed).hexdigest())
    with pytest.raises(DocumentTransactionError, match="SECTION_STRUCTURE_UNSUPPORTED"):
        post("finish", **ref, outcome="applied", verified=True, save_called=False)
    cap = post("verify-start", **ref)
    post("verify-chunk", **ref, **cap, index=0, text=proposed.decode())
    if changed:
        error = {"settings": "DOCUMENT_SETTINGS_UNSUPPORTED", "bookmark": "PROTECTED_RANGE"}.get(
            shape, "SOURCE_LAYOUT_CHANGED",
        )
        with pytest.raises(NativeFormatPlanError, match=error) as exc:
            post("verify-finish", **ref, **cap, chunk_count=1)
        if shape == "settings":
            failure = [e[-1] for e in events if e[2] == "native.verify.failed"][-1]
            assert failure["error_code"] == f"WPS_NATIVE_PLAN_{error}"
            assert failure["request_id"] == "r" and failure["stage"] == "verify_structure"
            assert failure["property_group"] == "document_settings"
            assert failure["expected_part"] == "end" and failure["observed_part"] == "documentProtection"
            assert "private-source-setting" not in repr(events)
        else:
            index, prop = {"plain": (0, "wordWrap"), "mark": (1, "rPr"), "bookmark": (30, "bookmark")}[shape]
            assert exc.value.evidence["source_index"] == index
            assert exc.value.evidence["property_name"] == prop
        if shape == "mark":
            assert exc.value.evidence["observed_part"] == "sz"
            assert "MarkerFont" not in repr(exc.value.evidence)
        assert post("finish", **ref, outcome="rolled_back", verified=True, save_called=False)["state"] == "rolled_back"
    else:
        assert post("verify-finish", **ref, **cap, chunk_count=1)["verified"]
        if template:
            suffix = "cleared" if shape == "template_removed" else "retained"
            proof, = [e[-1] for e in events if e[2] == "native.verify.decoration_" + suffix]
            assert proof["source_index"] == 1 and proof["property_group"] == "font" and proof["request_id"] == "r"
            assert "privateDecoration" not in repr(events) and "Unused fixture" not in repr(events)
        assert post("finish", **ref, outcome="applied", verified=True, save_called=False)["state"] == "applied"
    assert draft.read_bytes() == original


def test_command_write_evidence_preserves_partial_rollback_semantics():
    from apps.wps.control.logging_adapter import sanitize_wps_log_fields

    evidence = {
        "command_font_count": 20,
        "command_paragraph_count": 10,
        "command_binding_count": 2,
        "retained_original_validation_obligations_count": 12,
        "rollback_snapshot_only_property_count": 32,
        "rollback_command_fields_verification": "snapshot_only",
        "rollback_property_readback_matches": None,
        "rollback_retained_property_readback_matches": True,
        "rollback_retained_standard_property_readback_matches": True,
        "rollback_undo_count": 1,
        "rollback_single_undo_confirmed": True,
        "rollback_grid_verification": "verified",
        "rollback_snapshot_receipt_verified": True,
        "rollback_snapshot_receipt_accepted": True,
    }
    assert sanitize_wps_log_fields(evidence) == evidence
