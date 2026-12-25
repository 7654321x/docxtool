"""Adversarial receipt, artifact and partial-run tests; they do not start WPS."""
import json

import pytest
from docx import Document

from scripts import document_corpus_acceptance as corpus


def document(path, text):
    d = Document()
    d.add_paragraph(text)
    d.save(path)


def window_proof():
    return dict(host_preopen=dict(method="new_hidden_frame", ordinary_documents=0, protected_views=0),
                host_binding_method="new_hidden_frame", window_hidden_and_bound=True, target_window_check_count=6,
                target_window={"hwnd": 101, "pid": 99, "process_created": "20261219120000.000000+480"})


def test_empty_host_proxy_requires_full_matching_receipt():
    proof = window_proof()
    method = "unique_new_automation_tree"
    proof.update(host_binding_method=method, existing_editor_frames=0,
                 baseline_possible_writer_processes=0, wps_build="12.1.0.30321")
    proof["host_preopen"].update(
        method=method, protected_views=1, empty_proxy=dict(corpus.native.isolation.EMPTY_PROXY_PROOF),
        first_view=dict(ordinary_windows=0, active_protected_view=False, item_present=True,
                        window_owner="unknown", active=False, visible=False),
    )
    assert corpus.verified_target(proof)
    for key, value in (("wps_build", "other"), ("existing_editor_frames", 1),
                       ("baseline_possible_writer_processes", None)):
        assert not corpus.verified_target(dict(proof, **{key: value}))
    proof["host_preopen"]["first_view"]["visible"] = True
    assert not corpus.verified_target(proof)


def test_existing_writer_empty_proxy_receipt_requires_bound_fresh_frame_and_target():
    proof = window_proof()
    method = "new_hidden_frame"
    birth = proof["target_window"]["process_created"]
    proof.update(host_binding_method=method, existing_editor_frames=1,
                 baseline_possible_writer_processes=2, host_candidate_process_count=2,
                 wps_build="12.1.0.30321")
    proof["host_preopen"].update(
        method=method, protected_views=1, empty_proxy=dict(corpus.native.isolation.EMPTY_PROXY_PROOF),
        first_view=dict(ordinary_windows=0, active_protected_view=False, item_present=True,
                        window_owner="unknown", active=False, visible=False),
        empty_proxy_binding=dict(frame_hwnd=201, frame_pid=98, prior_hwnds=[102],
                                 candidate_births={"98": birth, "99": birth}),
    )
    assert corpus.verified_target(proof)
    for key, value in (("existing_editor_frames", 0), ("baseline_possible_writer_processes", 0),
                       ("host_candidate_process_count", 4), ("wps_build", "other")):
        assert not corpus.verified_target(dict(proof, **{key: value}))
    for key, value in (("hwnd", 102), ("pid", 50), ("process_created", "reused")):
        assert not corpus.verified_target(dict(proof, target_window=dict(proof["target_window"], **{key: value})))
    preopen = proof["host_preopen"]
    for key, value in (("frame_hwnd", 102), ("frame_pid", 50), ("prior_hwnds", []),
                       ("candidate_births", {"99": birth})):
        altered = dict(preopen, empty_proxy_binding=dict(preopen["empty_proxy_binding"], **{key: value}))
        assert not corpus.verified_target(dict(proof, host_preopen=altered))
    assert not corpus.verified_target(dict(proof, host_preopen=dict(preopen, empty_proxy_binding={})))
    assert not corpus.verified_target(dict(proof, host_preopen=dict(
        preopen, first_view=dict(preopen["first_view"], active=True))))


def sample_fixture(tmp_path):
    original = tmp_path / "source.docx"
    document(original, "unformatted")
    directory = tmp_path / "run-case"
    directory.mkdir()
    (directory / "candidate.docx").write_bytes(original.read_bytes())
    live = directory / "live-formatted.docx"
    document(live, "post-apply fixture")
    profile = "a" * 64
    build = {"product_version": "8.0.60", "writer_version": "41", "code_sha256": "e" * 64}
    scope = {"batch": "test-batch", "case": "TEST-1"}
    data = dict(status="PASS", mode="background", formal_route=True, plugin_acceptance=False,
                run_id=directory.name, request_id="test-request", result=dict(applied=True, saved=False, change_count=1),
                input_unchanged=True, disk_copy_unchanged=True, host_ownership_confirmed_at_start=True,
                host_closed=True, recovery_required=False, host_retained_for_recovery=False,
                undo_call_succeeded=True, undo_content_and_format_restored=True, undo_disk_copy_unchanged=True,
                single_undo_restored=True, execution_input_sha256=corpus.baseline.sha(original),
                profile_sha256=profile, live_artifact_sha256=corpus.baseline.sha(live),
                live_artifact_phase="after_apply_before_undo", recognition_relay="local_test_double",
                corpus_scope=scope, **window_proof(), **build)
    return data, original, directory, dict(source=original, target=tmp_path / "out.docx",
        profile_sha256=profile, prior_ids=set(), native_root=tmp_path, build=build, scope=scope)


def receipt(directory, data):
    (directory / "result.json").write_text(json.dumps(data), encoding="utf-8")


def test_local_output_checks_approve_only_actual_postwrite_artifact(tmp_path):
    data, _, directory, options = sample_fixture(tmp_path)
    receipt(directory, data)
    row = corpus.verify_wps_run(data, **options)
    assert row["status"] == "PASS" and row["output_valid"]
    assert row["recognition_relay"] == "local_test_double"
    assert options["target"].read_bytes() == (directory / "live-formatted.docx").read_bytes()


@pytest.mark.parametrize("field,value", [
    ("target_window", None), ("target_window", {"hwnd": 101, "pid": 99}),
    ("target_window", {"hwnd": 0, "pid": 99, "process_created": "born"}),
    ("target_window_check_count", 0), ("host_binding_method", "different"),
    ("host_preopen", dict(method="new_hidden_frame", ordinary_documents=0, protected_views=1)),
    ("window_hidden_and_bound", False),
])
def test_output_without_confirmed_window_is_not_accepted(tmp_path, field, value):
    data, _, directory, options = sample_fixture(tmp_path)
    data[field] = value
    receipt(directory, data)
    row = corpus.verify_wps_run(data, **options)
    assert row["reason"] == "target_window_unconfirmed" and not row["safe_to_continue"]
    assert not row["output_valid"] and not options["target"].exists()


def test_blocked_preopen_counts_reach_batch_without_a_target(tmp_path):
    _, _, _, options = sample_fixture(tmp_path)
    details = {"ordinary_documents": 0, "protected_views": 1}
    blocked = dict(status="BLOCKED", phase="host_ownership", host_preopen=details, target_window_check_count=0)
    row = corpus.verify_wps_run(blocked, **options)
    assert row["host_preopen"] == details and row["target_window_check_count"] == 0
    assert not row["output_valid"] and "target_window" not in row


@pytest.mark.parametrize("field,value", [
    ("execution_input_sha256", "d" * 64), ("profile_sha256", "b" * 64),
    ("live_artifact_phase", "after_undo"), ("live_artifact_sha256", ""),
])
def test_wrong_evidence_cannot_pass(tmp_path, field, value):
    data, _, directory, options = sample_fixture(tmp_path)
    data[field] = value
    receipt(directory, data)
    with pytest.raises(ValueError, match="WPS_LIVE_ARTIFACT_BINDING_INVALID"):
        corpus.verify_wps_run(data, **options)
    assert not options["target"].exists()


@pytest.mark.parametrize("field,value", [("writer_version", "wrong"), ("product_version", "wrong"),
                                          ("code_sha256", "bad"), ("corpus_scope", {"case": "different"})])
def test_mixed_build_or_batch_never_accepted(tmp_path, field, value):
    data, _, directory, options = sample_fixture(tmp_path)
    data[field] = value
    receipt(directory, data)
    with pytest.raises(ValueError, match="WPS_CANDIDATE_OR_BATCH_MISMATCH"):
        corpus.verify_wps_run(data, **options)


def test_reference_or_candidate_swapped_for_live_is_rejected(tmp_path):
    data, source, directory, options = sample_fixture(tmp_path)
    receipt(directory, data)
    (directory / "live-formatted.docx").write_bytes(source.read_bytes())
    with pytest.raises(ValueError, match="WPS_LIVE_ARTIFACT_BINDING_INVALID"):
        corpus.verify_wps_run(data, **options)


def test_old_run_is_not_current_or_an_implicit_web_fallback(tmp_path):
    data, _, directory, options = sample_fixture(tmp_path)
    receipt(directory, data)
    options["prior_ids"].add(directory.name)
    with pytest.raises(ValueError, match="FRESH_WPS_RUN_REQUIRED"):
        corpus.verify_wps_run(data, **options)


def test_error_on_missing_actual_live_even_if_writer_printed_pass(tmp_path):
    data, _, directory, options = sample_fixture(tmp_path)
    receipt(directory, data)
    (directory / "live-formatted.docx").unlink()
    row = corpus.verify_wps_run(data, **options)
    assert row["status"] != "PASS" and not row["output_valid"]
    assert not options["target"].exists()


@pytest.mark.parametrize("flag", ["host_closed", "single_undo_restored", "undo_call_succeeded"])
def test_output_exists_but_transaction_not_confirmed(tmp_path, flag):
    data, _, directory, options = sample_fixture(tmp_path)
    data[flag] = False
    receipt(directory, data)
    row = corpus.verify_wps_run(data, **options)
    assert row["output_valid"] and row["status"] != "PASS"


def test_unexpected_recovery_not_accepted_as_formatting_success(tmp_path):
    data, _, directory, options = sample_fixture(tmp_path)
    data.update(status="UNKNOWN", recovery_required=True, host_retained_for_recovery=True)
    receipt(directory, data)
    assert corpus.verify_wps_run(data, **options)["status"] == "REVIEW"


def test_different_native_receipt_is_rejected(tmp_path):
    data, _, directory, options = sample_fixture(tmp_path)
    receipt(directory, dict(data, request_id="another-request"))
    with pytest.raises(ValueError, match="WPS_RECEIPT_MISMATCH"):
        corpus.verify_wps_run(data, **options)


def test_resident_process_defers_to_native_identity_gate(monkeypatch, tmp_path):
    # One unrelated PID is not the verdict. Only the native admission path knows
    # the identity of the actual automation object returned after activation.
    source, profile = tmp_path / "source.docx", tmp_path / "profile"
    profile.write_bytes(b"{}")
    monkeypatch.setattr(corpus.native, "live_wps_pids", lambda: {100})
    monkeypatch.setattr(corpus.native, "run", lambda *a, **kw: {
        "status": "BLOCKED", "reason": "fresh_com_host_not_bound_before_open",
    })
    row = corpus.run_wps({"source": source}, tmp_path / "output.docx", profile, build={}, scope={})
    assert row == {"status": "BLOCKED", "reason": "fresh_com_host_not_bound_before_open", "output_valid": False}


def test_separate_lanes_and_alias_selection():
    item = dict(id="T0-01-01", suite="baseline46", aliases=["SP-G-000"])
    assert corpus.selection([item], "all", ["T0-01-01", "SP-G-000"]) == [item]
    with pytest.raises(ValueError):
        corpus.selection([item], "additional", ["T0-01-01"])
    with pytest.raises(ValueError):
        corpus.selection([item], "all", ["MISSING"])
    assert corpus.verdict([{"status": "PASS"}, {"status": "NOT_RUN"}]) == "NOT_RUN"
    assert corpus.verdict([{"status": "FAIL"}, {"status": "PASS"}]) == "FAIL"
    assert corpus.verdict([{"status": "PASS"}, {"status": "PASS"}]) == "PASS"


@pytest.mark.parametrize("drift", ["none", "source", "output", "build", "in_flight", "profile", "unsafe"])
def test_resume_revalidates_every_completed_case(tmp_path, monkeypatch, drift):
    from scripts import corpus_web_output
    rows = []
    seen = []
    for name in ("T0-04-02", "T0-04-08"):
        source = tmp_path / (name + ".docx")
        document(source, name)
        rows.append(dict(id=name, source=source, source_sha256=corpus.baseline.sha(source),
                         reference=None, aliases=[], suite="baseline46", expected={"web": "output", "wps": "output"}))

    def web(case, target, profile):
        seen.append(case["id"])
        target.write_bytes(case["source"].read_bytes())
        return {"status": "PASS", "output_valid": True,
                "profile_sha256": corpus.hashlib.sha256(corpus.json_bytes(profile)).hexdigest()}

    monkeypatch.setattr(corpus_web_output, "run_web", web)
    monkeypatch.setattr(corpus, "candidate_identity", lambda: {"product_version": "1", "code_sha256": "fixed"})
    folder, report = corpus.run_batch(rows, ("web",), None, batch_root=tmp_path, limit=1)
    assert report["not_run"] == 1 and report["requested_gate"] == "NOT_RUN" and report["paused"]
    if drift in ("source", "output"):
        (folder / rows[0]["id"] / ("web.docx" if drift == "output" else "source.docx")).write_bytes(b"invalid")
    elif drift == "build":
        monkeypatch.setattr(corpus, "candidate_identity", lambda: {"product_version": "1", "code_sha256": "changed"})
    elif drift == "profile":
        (folder / "profile.json").write_bytes((folder / "profile.json").read_bytes() + b" ")
    elif drift in ("in_flight", "unsafe"):
        report["in_flight" if drift == "in_flight" else "stop_reason"] = "unknown"
        corpus.atomic_json(folder / "report.json", report)
    if drift == "none":
        _, again = corpus.run_batch(rows, ("web",), None, batch_root=tmp_path, resume=folder.name)
        assert again["complete"] and again["requested_gate"] == "PASS" and seen == [r["id"] for r in rows]
        assert not again["paused"] and again["acceptance_gate"] == "PASS"
    else:
        with pytest.raises(ValueError):
            corpus.run_batch(rows, ("web",), None, batch_root=tmp_path, resume=folder.name)
        assert seen == [rows[0]["id"]]


def test_both_margin_transitions_are_in_the_frozen_pilot():
    rows = [{"id": case} for case in ("T0-01-01", "T0-04-02", "DEMO-01", "T2-01")]
    assert [r["id"] for r in corpus.serial_order(rows)] == ["T0-04-02", "DEMO-01", "T0-01-01", "T2-01"]


def test_blocked_native_does_not_open_next_document(tmp_path):
    rows = []
    for name in ("T0-04-08", "T0-04-02"):
        source = tmp_path / (name + ".docx")
        document(source, name)
        rows.append(dict(id=name, source=source, source_sha256=corpus.baseline.sha(source),
                         reference=None, aliases=[], suite="baseline46", expected={"web": "output", "wps": "output"}))
    folder, report = corpus.run_batch(corpus.serial_order(rows), ("wps",), None, batch_root=tmp_path,
                                      wps_gate=lambda: "isolation_unknown")
    assert report["requested_gate"] == "BLOCKED" and report["not_run"] == 1
    assert not (folder / "T0-04-08").exists()


@pytest.mark.parametrize("drift", ["none", "receipt", "scope", "unsafe", "profile", "candidate", "input", "output", "window"])
def test_native_resume_only_accepts_the_bound_closed_receipt(tmp_path, monkeypatch, drift):
    folder, run = tmp_path / "batch-owned", tmp_path / "run-current"
    monkeypatch.setattr(corpus, "NATIVE_ROOT", tmp_path)
    run.mkdir()
    case = folder / "T0-04-02"
    case.mkdir(parents=True)
    document(case / "source.docx", "source")
    document(case / "wps.docx", "result")
    original, live = (corpus.baseline.sha(case / name) for name in ("source.docx", "wps.docx"))
    raw = dict(corpus_scope={"batch": folder.name, "case": case.name}, live_artifact_sha256=live,
               execution_input_sha256=original, profile_sha256="profile", code_sha256="code",
               safe_to_continue=True, status="PASS_WITH_WARNING", **window_proof())
    bad_key = dict(scope="corpus_scope", unsafe="safe_to_continue", profile="profile_sha256",
                   candidate="code_sha256", input="execution_input_sha256", output="live_artifact_sha256")
    if drift in bad_key:
        raw[bad_key[drift]] = False
    receipt(run, raw)
    stamp = corpus.baseline.sha(run / "result.json")
    if drift == "receipt":
        receipt(run, dict(raw, status="PASS"))
    frozen = dict(id=case.name, source_sha256=original)
    row = dict(frozen, execution_input_sha256=original, source_unchanged=True,
               wps=dict(run_id=run.name, safe_to_continue=True, output_valid=True, status="PASS_WITH_WARNING",
                        output_sha256=live, receipt_sha256=stamp, **window_proof()))
    if drift == "window":
        row["wps"]["target_window"]["hwnd"] += 1
    report = dict(code_sha256="code", format_config_sha256="profile", rows=[row])
    if drift == "none":
        corpus.verify_prefix(folder, report, [frozen], ("wps",))
    else:
        with pytest.raises(ValueError, match="CORPUS_PREFIX_RECEIPT"):
            corpus.verify_prefix(folder, report, [frozen], ("wps",))


def test_paired_observation_compares_last_run_and_effective_fields_without_text(tmp_path):
    from docx.shared import Pt, RGBColor
    from scripts.document_corpus_compare import compare_outputs

    first, second = tmp_path / "one.docx", tmp_path / "two.docx"
    doc = Document()
    p = doc.add_paragraph()
    for text in ("private", "😃", "Z"):
        run = p.add_run(text)
        run.font.size = Pt(12)
        run.font.color.rgb = RGBColor(0, 0, 0)
    doc.save(first)
    p.runs[-1].font.size = Pt(13)
    p.runs[-1].font.color.rgb = RGBColor(255, 0, 0)
    p.paragraph_format.space_after = Pt(4)
    doc.save(second)
    result = compare_outputs(first, first, second, {})
    assert "private" not in json.dumps(result)
    assert result["status"] == "ERROR"
    assert result["fields"]["font_size_pt"] == {"MATCH": 2, "ERROR": 1}
    assert result["fields"]["color"]["ERROR"] == 1
    assert next(d for d in result["differences"] if d["field"] == "color")["start_utf16"] == 9
    assert "space_after" in result["fields"]


def test_spacing_cascade_and_live_coverage_are_independent(tmp_path):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from scripts.document_corpus_compare import compare_outputs, _character_spacing

    web, wps = tmp_path / "web.docx", tmp_path / "wps.docx"
    doc = Document()
    p = doc.add_paragraph("甲🙂")
    r = p.add_run("乙")
    assert _character_spacing(r, p) == 0
    spacing = OxmlElement("w:spacing")
    spacing.set(qn("w:val"), "-5")
    p.style.element.get_or_add_rPr().append(spacing)
    assert _character_spacing(r, p) == -0.25
    doc.save(web)
    override = OxmlElement("w:spacing")
    override.set(qn("w:val"), "0")
    r._r.get_or_add_rPr().append(override)
    doc.save(wps)
    result = compare_outputs(web, web, wps, {})
    assert result["fields"]["write_coverage"] == {"UNDETERMINED": 1}
    assert result["fields"]["character_spacing_pt"] == {"MATCH": 1, "ERROR": 1}
    assert next(d for d in result["differences"] if d["field"] == "character_spacing_pt")["start_utf16"] == 3
    override.set(qn("w:val"), "invalid")
    assert _character_spacing(r, p) is None
    receipt = dict(format_applied=True, write_coverage=dict(live_verified=True, eligible_count=1,
                                                            verified_count=0, missing_source_indexes=[0]))
    failed = compare_outputs(web, web, web, receipt)
    assert failed["fields"]["write_coverage"] == {"ERROR": 1}
    assert failed["status"] == "ERROR"


def test_paired_does_not_assume_punctuation_or_missing_sections_are_equivalent(tmp_path):
    from scripts.document_corpus_compare import compare_outputs

    first, second = tmp_path / "one.docx", tmp_path / "two.docx"
    document(first, "same text")
    document(second, "different content")
    report = compare_outputs(first, first, second, {})
    assert report["fields"]["text_order"] == {"ERROR": 1}
    assert report["fields"]["font_size_pt"] == {"UNDETERMINED": 1}
    assert report["fields"]["paragraph_mapping"] == {"UNDETERMINED": 1}


@pytest.mark.parametrize("fault", ["none", "width", "height", "custom", "margin", "count", "pitch", "font", "proof"])
def test_retained_a4_requires_source_geometry_and_independent_grid_recalculation(fault):
    from docx.oxml.ns import qn
    from docx.shared import Pt
    from scripts.document_corpus_compare import _verified_native_a4

    original, web, live = Document(), Document(), Document()
    for doc in (original, web, live):
        doc.styles["Normal"].font.size = Pt(16)
        section = doc.sections[0]._sectPr
        size = section.find(qn("w:pgSz"))
        size.attrib.clear()
        size.set(qn("w:w"), "11907" if doc is web else "11906")
        size.set(qn("w:h"), "16840" if doc is web else "16838")
        margins = section.find(qn("w:pgMar"))
        margins.set(qn("w:left"), "1588")
        margins.set(qn("w:right"), "1474")
        grid = section.find(qn("w:docGrid"))
        grid.set(qn("w:type"), "linesAndChars")
        grid.set(qn("w:linePitch"), "560")
        grid.set(qn("w:charSpace"), "-842" if doc is web else "-849")
        if doc is web:
            grid.set(qn("w:charsPerLine"), "28")
            grid.set(qn("w:linesPerPage"), "22")
    if fault == "width":
        size.set(qn("w:w"), "11905")
    if fault == "height":
        size.set(qn("w:h"), "16839")
    if fault == "custom":
        web.sections[0]._sectPr.find(qn("w:docGrid")).set(qn("w:charSpace"), "-841")
    if fault == "margin":
        margins.set(qn("w:left"), "1587")
    if fault == "pitch":
        grid.set(qn("w:charSpace"), "-848")
    if fault == "font":
        live.styles["Normal"].font.size = Pt(15)
    evidence = dict(verified_grid_counts={"chars": 27 if fault == "count" else 28, "lines": 22},
                    structure_verified=fault != "proof", format_applied=True)
    assert _verified_native_a4(original, web, live, evidence) is (fault == "none")


def test_wps_ascii_slot_inherits_independently_and_rejects_wrong_direct_font(tmp_path):
    from docx.oxml.ns import qn
    from scripts.document_corpus_compare import compare_outputs

    doc = Document()
    para = doc.add_paragraph("2026")
    para.style.font.name = "Times New Roman"
    run = para.runs[0]
    fonts = run._r.get_or_add_rPr().get_or_add_rFonts()
    fonts.set(qn("w:eastAsia"), "楷体")
    web, live = tmp_path / "web.docx", tmp_path / "live.docx"
    doc.save(live)
    fonts.set(qn("w:ascii"), "Times New Roman")
    doc.save(web)
    assert compare_outputs(live, web, live, {})["fields"]["ascii_font_name"] == {"MATCH": 1}
    fonts.set(qn("w:ascii"), "Arial")
    doc.save(live)
    assert compare_outputs(live, web, live, {})["fields"]["ascii_font_name"] == {"ERROR": 1}
    fonts.set(qn("w:asciiTheme"), "unresolved")
    doc.save(live)
    assert compare_outputs(live, web, live, {})["fields"]["ascii_font_name"] == {"UNDETERMINED": 1}


@pytest.mark.parametrize("variant", ["verified", "twip", "wrong_size", "missing_proof", "wrong_grid", "no_hint"])
def test_inline_heading_grid_checks_both_real_lanes(tmp_path, variant):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.enum.style import WD_STYLE_TYPE
    from docx.shared import Pt
    from scripts.document_corpus_compare import compare_outputs

    web, live = tmp_path / "web.docx", tmp_path / "live.docx"
    a, b = Document(), Document()
    for doc in (a, b):
        grid = doc.sections[0]._sectPr.find(qn("w:docGrid"))
        grid.set(qn("w:type"), "linesAndChars")
        grid.set(qn("w:charSpace"), "-820" if doc is b and variant == "wrong_grid" else "-842")
        if doc is a:
            grid.set(qn("w:charsPerLine"), "28")
            grid.set(qn("w:linesPerPage"), "22")
    mixed = b.add_paragraph(style="Heading 1")
    for style, text, name in (("DCT-Heading1", "一、事项", "黑体"), ("DCT-Body", "这是正文。", "仿宋")):
        a.styles.add_style(style, WD_STYLE_TYPE.PARAGRAPH)
        left = a.add_paragraph(text, style).runs[0]
        right = mixed.add_run(text + ("。" if style == "DCT-Heading1" else ""))
        for run in (left, right):
            run.font.name = name
            run.font.size = Pt(15 if run is right and variant == "wrong_size" else 16)
        if variant != "no_hint":
            left._r.rPr.rFonts.set(qn("w:hint"), "eastAsia")
        spacing = OxmlElement("w:spacing")
        spacing.set(qn("w:val"), "-4" if variant == "twip" else "-5")
        right._r.rPr.append(spacing)
    a.save(web)
    b.save(live)
    receipt = dict(verified_grid_counts={"chars": 28, "lines": 22}, format_applied=True,
                   write_coverage={"live_verified": True}, structure_verified=variant != "missing_proof")
    counts = compare_outputs(live, web, live, receipt)["fields"]["character_spacing_pt"]
    assert counts == {("ALLOWED" if variant == "verified" else "ERROR"): 2}


def test_inline_heading_maps_original_utf16_body_and_detects_wrong_font(tmp_path):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.enum.style import WD_STYLE_TYPE
    from scripts.document_corpus_compare import compare_outputs

    web, live = tmp_path / "web.docx", tmp_path / "live.docx"
    first, second = Document(), Document()
    for style in ("DCT-Heading1", "DCT-Body"):
        first.styles.add_style(style, WD_STYLE_TYPE.PARAGRAPH)
    lead, body = "一、𠮷村", "这是同段正文。"
    first.add_paragraph(lead, "DCT-Heading1").runs[0].font.name = "黑体"
    first.add_paragraph(body, "DCT-Body").runs[0].font.name = "仿宋"
    first.save(web)
    heading = second.styles["Heading 1"]
    heading.element.set(qn("w:styleId"), "3")
    p = second.add_paragraph(lead + "。" + body, heading)
    p.runs[0].font.name = "黑体"
    for tag in ("bookmarkStart", "bookmarkEnd"):
        marker = OxmlElement("w:" + tag)
        marker.set(qn("w:id"), "5")
        p._p.append(marker)
    second.save(live)
    report = compare_outputs(live, web, live, {})
    assert report["fields"]["text_order"] == {"ALLOWED": 1}
    assert report["fields"]["east_asia_font_name"] == {"MATCH": 1, "ERROR": 1}
    diff, = [d for d in report["differences"] if d["field"] == "east_asia_font_name"]
    assert diff["wps_start_utf16"] == 6 and diff["web_index"] == 1
    p.runs[0].text = lead + "。"
    p.add_run(body).font.name = "仿宋"
    second.save(live)
    assert compare_outputs(live, web, live, {})["fields"]["east_asia_font_name"] == {"MATCH": 2}


@pytest.mark.parametrize("twips,verified,expected", [(-5, True, "ALLOWED"), (-4, True, "ERROR"), (-5, False, "ERROR")])
def test_retained_line_grid_requires_actual_web_advance_and_native_proof(tmp_path, twips, verified, expected):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.enum.style import WD_STYLE_TYPE
    from docx.shared import Pt
    from scripts.document_corpus_compare import compare_outputs

    web, live = tmp_path / "web.docx", tmp_path / "live.docx"
    doc = Document()
    doc.styles.add_style("DCT-Heading2", WD_STYLE_TYPE.PARAGRAPH)
    p = doc.add_paragraph("（一）要求。", "DCT-Heading2")
    p.add_run("同段正文内容。")
    grid = doc.sections[0]._sectPr.find(qn("w:docGrid"))
    grid.set(qn("w:type"), "lines")
    for r in p.runs:
        r.font.size = Pt(16)
        r._r.get_or_add_rPr().get_or_add_rFonts().set(qn("w:hint"), "eastAsia")
    doc.save(live)
    grid.set(qn("w:type"), "linesAndChars")
    grid.set(qn("w:charSpace"), "-842")
    for r in p.runs:
        node = OxmlElement("w:spacing")
        node.set(qn("w:val"), str(twips))
        r._r.rPr.append(node)
    doc.save(web)
    proof = dict(preserved_section_layout_verified=verified, structure_verified=True)
    assert compare_outputs(live, web, live, proof)["fields"]["character_spacing_pt"] == {expected: 2}


@pytest.mark.parametrize("variant", ["valid", "renamed", "custom", "duplicate"])
def test_numeric_heading_needs_unique_builtin_name(variant):
    from docx.oxml.ns import qn
    from copy import deepcopy
    from scripts.wps_paired_corpus_verify import paragraph_role

    doc = Document()
    heading = doc.styles["Heading 1"]
    heading.element.set(qn("w:styleId"), "3")
    para = doc.add_paragraph("一、事项", heading)
    if variant == "custom":
        heading.element.set(qn("w:customStyle"), "1")
    elif variant == "renamed":
        heading.name = "ordinary user style"
    elif variant == "duplicate":
        other = deepcopy(heading.element)
        other.set(qn("w:styleId"), "30")
        doc.styles.element.append(other)
    assert paragraph_role(para) == ("heading" if variant == "valid" else None)


@pytest.mark.parametrize("variant", ["original", "moved", "changed_font", "missing_receipt"])
def test_bookmark_font_difference_needs_exact_original_and_live_protection(tmp_path, variant):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt
    from scripts.document_corpus_compare import compare_outputs

    src, web, live = [tmp_path / (k + ".docx") for k in ("source", "web", "live")]
    doc = Document()
    p = doc.add_paragraph("前文")
    p.runs[0].font.size = Pt(10)
    start, end = OxmlElement("w:bookmarkStart"), OxmlElement("w:bookmarkEnd")
    for node in (start, end):
        node.set(qn("w:id"), "2")
    start.set(qn("w:name"), "original")
    p._p.append(start)
    p.add_run("原文").font.size = Pt(10)
    p._p.append(end)
    doc.save(src)
    if variant == "moved":
        p.runs[0]._r.addprevious(start)
    if variant == "changed_font":
        p.runs[0].font.size = Pt(11)
    doc.save(live)
    for run in p.runs:
        run.font.size = Pt(16)
    doc.save(web)
    proof = {"structure_verified": True, "format_applied": True,
             "write_coverage": {"live_verified": True, "protected_source_indexes": (
                 {} if variant == "missing_receipt" else {"0": "preserve_bookmark_paragraph"})}}
    fmt = compare_outputs(src, web, live, proof)["fields"]["font_size_pt"]
    assert fmt == {("ALLOWED" if variant == "original" else "ERROR"): 2}


def test_only_verified_dirty_flag_allows_continuation(tmp_path):
    data, _, directory, options = sample_fixture(tmp_path)
    data.update(status="PASS_WITH_WARNING", safe_to_continue=True, window_hidden_and_bound=True,
                closed_without_save=True, accepted_warning="wps_saved_flag_changed", undo_package_restored=True,
                undo_saved_flag_matches=False, single_undo_restored=False, undo_saved_flag_before_write=True,
                undo_saved_flag_after_undo=False)
    receipt(directory, data)
    assert corpus.verify_wps_run(data, **options)["status"] == "PASS_WITH_WARNING"
    for k in ("safe_to_continue", "closed_without_save", "undo_disk_copy_unchanged", "undo_package_restored"):
        altered = dict(data, **{k: False})
        receipt(directory, altered)
        assert corpus.verify_wps_run(altered, **options)["status"] not in corpus.ACCEPTED


def test_grid_probe_cannot_be_accepted_as_a_corpus_output(tmp_path):
    data, _, directory, options = sample_fixture(tmp_path)
    data["grid_factor"] = "margins"
    receipt(directory, data)
    with pytest.raises(ValueError, match="FORMAL_BACKGROUND"):
        corpus.verify_wps_run(data, **options)


def test_only_profile_authorized_punctuation_is_accepted(tmp_path):
    from scripts.document_corpus_compare import compare_outputs
    original, normalized = tmp_path / "in.docx", tmp_path / "out.docx"
    document(original, "中文,公文")
    document(normalized, "中文，公文")
    profile = {"punctuation": {"enabled": True, "scope": {"body": True}, "mode": "safe"}}
    assert compare_outputs(original, normalized, original, {}, profile=profile)["fields"]["text_order"] == {"ALLOWED": 1}
    profile["punctuation"]["enabled"] = False
    assert compare_outputs(original, normalized, original, {}, profile=profile)["fields"]["text_order"] == {"UNDETERMINED": 1}


def test_zero_indent_and_unused_font_slot_do_not_create_false_errors(tmp_path):
    from docx.oxml.ns import qn
    from docx.shared import Pt
    from scripts.document_corpus_compare import compare_outputs
    left, right = tmp_path / "left.docx", tmp_path / "right.docx"
    doc = Document()
    p = doc.add_paragraph("公文")
    p.paragraph_format.left_indent = Pt(0)
    p.runs[0].font.name = "Arial"
    doc.save(left)
    p._p.pPr.ind.set(qn("w:leftChars"), "0")
    p.runs[0].font.name = "Calibri"
    doc.save(right)
    fields = compare_outputs(left, left, right, {})["fields"]
    assert fields["indent"] == {"MATCH": 1}
    assert fields["ascii_font_name"] == {"UNDETERMINED": 1}


@pytest.mark.parametrize("units, expected", [("200", "UNDETERMINED"), ("100", "ERROR")])
def test_indent_character_units_distinguished_from_derived_lengths(tmp_path, units, expected):
    from docx.oxml.ns import qn
    from docx.shared import Pt
    from scripts.document_corpus_compare import compare_outputs

    left, right = tmp_path / "web.docx", tmp_path / "wps.docx"
    doc = Document()
    p = doc.add_paragraph("对照")
    p.paragraph_format.first_line_indent = Pt(32)
    p._p.pPr.ind.set(qn("w:firstLineChars"), "200")
    doc.save(left)
    p.paragraph_format.first_line_indent = Pt(31.6)
    p._p.pPr.ind.set(qn("w:firstLineChars"), units)
    doc.save(right)
    fields = compare_outputs(left, left, right, {})["fields"]
    assert fields["indent"] == {expected: 1}


@pytest.mark.parametrize("text", ["文稿", "文稿原始"])
def test_plain_character_loss_or_reordering_is_not_a_web_normalization(tmp_path, text):
    from scripts.document_corpus_compare import compare_outputs
    source, exported = tmp_path / "source.docx", tmp_path / "web.docx"
    document(source, "原始文稿")
    document(exported, text)
    assert compare_outputs(source, exported, source, {})["fields"]["text_order"] == {"ERROR": 1}
    both = compare_outputs(source, exported, exported, {})
    assert both["fields"]["source_text_preservation"] == {"ERROR": 1}


def test_numbering_changes_need_plan_evidence_but_do_not_mask_missing_words(tmp_path):
    from scripts.document_corpus_compare import compare_outputs

    src, web = tmp_path / "src.docx", tmp_path / "web.docx"
    document(src, "三、具体措施")
    document(web, "（一）具体措施")
    options = {"numbering": {"enabled": True}}
    assert compare_outputs(src, web, src, {}, profile=options)["fields"]["text_order"] == {"UNDETERMINED": 1}
    assert compare_outputs(src, web, src, {})["fields"]["text_order"] == {"ERROR": 1}
    document(web, "（一）措施")
    assert compare_outputs(src, web, src, {}, profile=options)["fields"]["text_order"] == {"ERROR": 1}
