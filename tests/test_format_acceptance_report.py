from __future__ import annotations

import json

from scripts import format_acceptance_report as report


def test_web_export_and_offline_engine_plan_are_not_format_readback():
    web = {"\u7ed3\u679c": [{
        "\u7f16\u53f7": "001", "\u6210\u529f": True,
        "\u539f\u59cb\u6587\u4ef6\u540d": r"C:\private\unpublished.docx",
        "\u6a21\u677f\u5bf9\u9f50": {"unexpected_differences": 1},
    }]}
    plans = {
        "mode": "offline_engine_and_synthetic_host_plan", "real_wps": "NOT_RUN",
        "rows": [{"case": "T2-01", "status": "PLAN_PASS", "planned_paragraphs": 37}],
    }
    normalized = report.summarize([*report.web_rows(web), *report.paired_rows(plans)])
    old_web, offline = normalized["rows"]
    assert old_web["checks"]["format_write"] == "PASS"
    assert old_web["declared_status"] == "REVIEW"
    assert old_web["checks"]["final_readback"] == "UNKNOWN"
    assert offline["checks"]["plan"] == "PASS"
    assert offline["checks"]["format_write"] == offline["checks"]["final_readback"] == "NOT_RUN"
    assert normalized["frozen_exe_wps_acceptance"] == normalized["real_ribbon_visual"] == "NOT_RUN"
    assert "private" not in repr(normalized) and "unpublished" not in repr(normalized)
    assert not normalized["verification_performed_by_this_report"]


def test_successful_native_format_and_returned_undo_do_not_mask_warning_or_missing_phase():
    data = {
        "mode": "background", "plugin_acceptance": False, "status": "UNKNOWN", "phase": "verify_undo",
        "input_unchanged": True, "disk_copy_unchanged": True,
        "result": {"applied": True, "saved": False, "change_count": 78},
        "undo_attempted": True, "undo_call_succeeded": True, "undo_drawing_grid_readback_matches": False,
        "undo_saved_flag_matches": True, "host_closed": None,
        "profile_revision": 3, "plan_sha256": "a" * 64, "document_revision": "b" * 64,
    }
    row = report.wps_row("CASE-01", data)
    assert row["declared_status"] == "UNKNOWN"
    assert row["checks"]["format_write"] == row["checks"]["final_readback"] == "PASS"
    assert row["checks"]["undo"] == "FAIL"
    assert row["checks"]["host_closed"] == "UNKNOWN"
    assert row["checks"]["structure"] == "UNKNOWN"
    assert report.wps_row("CASE-01", {
        **data, "preserved_body_objects_verified": True, "structure_error_code": "WPS_NATIVE_PRESERVATION_MISMATCH",
    })["checks"]["structure"] == "FAIL"
    assert row["checks"]["saved_state"] == "PASS"
    assert row["profile_revision"] == 3 and row["plan_sha256_short"] == "a" * 12
    assert "a" * 64 not in repr(row) and "b" * 64 not in repr(row)
    del data["profile_revision"]
    del data["plan_sha256"]
    del data["undo_drawing_grid_readback_matches"]
    row = report.wps_row("CASE-01", data)
    assert row["checks"]["undo"] == "UNKNOWN"
    assert "profile_revision" not in row and "plan_sha256_short" not in row


def test_historical_summary_does_not_promote_declared_pass_to_build_or_format_proof():
    data = {
        "product_version": "8.0.59",
        "cases": [{
            "id": "T0-01-04", "web": {"status": "PASS", "output_valid": True},
            "wps": {"status": "PASS_WITH_WARNING", "applied": True, "host_closed": True, "undo": True},
        }],
    }
    web, wps = report.corpus_rows(data)
    assert web["checks"]["export_package"] == "PASS"
    assert wps["declared_status"] == "PASS_WITH_WARNING"
    assert wps["checks"]["final_readback"] == wps["checks"]["undo"] == "UNKNOWN"
    assert wps["checks"]["host_closed"] == "PASS"
    assert all("product_version" not in row for row in (web, wps))


def test_abc_shadow_statistics_do_not_claim_coverage_or_live_pass():
    data = {
        "case": "T0-01-04",
        "metrics": [
            {"lane": "diagnostic"},
            {
                "measurementRevision": "native-run-locator-v2",
                "stock": {"wholeReadbackMs": 257888, "verifiedProperties": 104704},
                "pureXml": {"snapshotMs": 49, "agrees": 22986, "unsupported": 81718, "fullVerification": False, "private": "private"},
                "hybrid": {"nativeChecks": 81718, "xmlChecks": 22986, "totalMs": 302002},
            },
        ],
        "readback_phases": {"live_readback_passed": {"xml_readback_property_count": 151, "bridge_request_count": True}},
    }
    shadow, counts = report.measurement_rows(data)
    assert shadow["kind"] == "shadow_experiment"
    assert shadow["lanes"]["B"] == {"snapshotMs": 49, "agrees": 22986, "unsupported": 81718, "fullVerification": False}
    assert "snapshotMs" not in shadow["lanes"]["A"]
    assert counts == {
        "case": "T0-01-04", "kind": "writer_checkpoint", "phase": "live_readback_passed",
        "counts": {"xml_readback_property_count": 151},
    }
    assert report.summarize([], [shadow, counts])["rows"] == []


def test_cli_accepts_named_inputs_without_echoing_paths_or_modifying_receipts(tmp_path, capsys):
    path = tmp_path / "private-historical.json"
    payload = {"cases": [{"id": "T2-01", "web": {"status": "PASS", "output_valid": True}, "wps": {"status": "BLOCKED"}}]}
    payload_raw = json.dumps(payload).encode("utf-8")
    path.write_bytes(payload_raw)
    assert report.main(["--historical-corpus", str(path)]) == 0
    out = capsys.readouterr()
    assert "private-historical" not in out.out
    assert json.loads(out.out)["summary"] == {"web_historical_corpus": {"PASS": 1}, "wps_historical_corpus": {"BLOCKED": 1}}
    assert path.read_bytes() == payload_raw
    path.write_text('{"same":1,"same":2}', encoding="utf-8")
    assert report.main(["--historical-corpus", str(path)]) == 2
    out = capsys.readouterr()
    assert out.err.strip() == '{"error":"invalid_acceptance_receipt"}'
    assert not out.out
