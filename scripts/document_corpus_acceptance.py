"""Paired official-document OUTPUT gate. It is not a visual or EXE acceptance.

Run from the project venv: python scripts/document_corpus_acceptance.py --lanes web
Use --lanes both in an isolated Windows Writer session; --case ID selects a smoke.
Resume only a verified prefix of the same frozen batch. Never import another batch.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from scripts import benchmark_real_docx_corpus as baseline  # noqa: E402
from scripts import wps_native_background_verify as native  # noqa: E402
from scripts.document_corpus_manifest import load_manifest  # noqa: E402
from scripts.document_corpus_identity import candidate_identity  # noqa: E402
from docxtool.document.importing.preflight import prepare_docx  # noqa: E402
from docxtool.paths import default_format_config_path  # noqa: E402
from docxtool.security import validate_docx_integrity  # noqa: E402

BATCH_ROOT = ROOT / "local_recycle/test-runs/dual-document-corpus"
NATIVE_ROOT = ROOT / "local_recycle/test-runs/wps-native-background"
LANES = ("web", "wps")
GATES = ("FAIL", "REVIEW", "BLOCKED", "NOT_RUN", "PASS_WITH_WARNING", "PASS")
ACCEPTED = {"PASS", "PASS_WITH_WARNING"}
# Cover the single- and dual-axis margin transitions before the long manuscripts.
PILOT = ("T0-04-02", "DEMO-01", "T0-01-01", "T0-04-08", "T2-02", "T0-01-15", "T0-03-01", "T0-02-02",
         "SP-F-049", "T2-01")


def serial_order(rows):
    """Exercise page setters first. Do not infer complexity from compressed byte size."""
    from lxml.etree import XMLParser, fromstring
    from docx.oxml.ns import qn

    def size(case):
        if case["id"] in PILOT:
            return 0, PILOT.index(case["id"])
        with ZipFile(case["source"]) as doc:
            root = fromstring(doc.read("word/document.xml"), XMLParser(resolve_entities=False, no_network=True))
            return 1, sum(1 for _ in root.iter(qn("w:p")))

    return sorted(rows, key=size)


def json_bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def atomic_json(path, value):
    work = path.with_suffix(".tmp")
    work.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    work.replace(path)


def writer_platform_reason():
    """Presence of WPS is not a batch failure. The native runner binds its own host."""
    if sys.platform != "win32":
        return "windows_required"
    try:
        import pythoncom  # noqa: F401
        import win32com.client  # noqa: F401
    except ImportError:
        return "wps_com_runtime_unavailable"
    return None


def verified_target(receipt):
    """Only a copy bound to a fresh host can be accepted or resumed."""
    target = receipt.get("target_window")
    preopen = receipt.get("host_preopen")
    checks = receipt.get("target_window_check_count")
    return (isinstance(target, dict) and isinstance(preopen, dict)
            and all(type(target.get(k)) is int and target[k] > 0 for k in ("hwnd", "pid"))
            and isinstance(target.get("process_created"), str) and bool(target["process_created"].strip())
            and type(checks) is int and checks > 0
            and receipt.get("window_hidden_and_bound") is True
            and preopen.get("method") in ("new_hidden_frame", "application_window_pid", "unique_new_automation_tree")
            and preopen["method"] == receipt.get("host_binding_method")
            and native.isolation.verified_preopen(preopen)
            and ("empty_proxy" not in preopen or _verified_empty_proxy_target(receipt, preopen, target)))


def _verified_empty_proxy_target(receipt, preopen, target):
    if receipt.get("wps_build") != preopen["empty_proxy"]["build"]:
        return False
    possible = receipt.get("baseline_possible_writer_processes")
    frames = receipt.get("existing_editor_frames")
    if type(possible) is not int or type(frames) is not int:
        return False
    if preopen["method"] == "unique_new_automation_tree":
        return possible == frames == 0
    # verified_preopen has already validated the persisted binding schema.
    binding = preopen["empty_proxy_binding"]
    count = receipt.get("host_candidate_process_count")
    return (possible > 0 and frames == len(binding["prior_hwnds"])
            and type(count) is int and count == len(binding["candidate_births"])
            and target["hwnd"] not in binding["prior_hwnds"]
            and binding["candidate_births"].get(str(target["pid"])) == target["process_created"])


def verify_wps_run(receipt, *, source, target, profile_sha256, build, scope, prior_ids, native_root=NATIVE_ROOT):
    """Accept only a fresh formal live artifact. Never use candidate or Engine reference."""
    status = receipt.get("status")
    if status == "BLOCKED":
        return {"status": "BLOCKED", "reason": receipt.get("reason", "host_unavailable"), "output_valid": False,
                **{k: receipt[k] for k in ("run_id", "phase", "host_candidate_process_count",
                                           "baseline_possible_writer_processes", "host_binding_method",
                                           "existing_editor_frames", "host_preopen", "target_window",
                                           "target_window_check_count", "input_unchanged", "safe_to_continue") if k in receipt}}
    run_id = receipt.get("run_id", "")
    if not re.fullmatch(r"run-[a-zA-Z0-9_-]+", run_id) or run_id in prior_ids:
        raise ValueError("FRESH_WPS_RUN_REQUIRED")
    work = native_root / run_id
    if (not build or not scope or receipt.get("corpus_scope") != scope
            or any(not build.get(k) or receipt.get(k) != build[k]
                   for k in ("product_version", "writer_version", "code_sha256"))):
        raise ValueError("WPS_CANDIDATE_OR_BATCH_MISMATCH")
    if "runtime_package_version" in build and (
            receipt.get("runtime_package_version") != build["runtime_package_version"]
            or (receipt.get("result", {}).get("applied") and receipt.get("loaded_writer_version") != build["writer_version"])):
        raise ValueError("WPS_EXECUTION_VERSION_MISMATCH")
    if work.is_symlink() or work.resolve().parent != native_root.resolve():
        raise ValueError("WPS_RECEIPT_LOCATION_INVALID")
    result = receipt.get("result", {})
    if json.loads((work / "result.json").read_text(encoding="utf-8")) != receipt:
        raise ValueError("WPS_RECEIPT_MISMATCH")
    if (receipt.get("mode") != "background" or receipt.get("formal_route") is not True or receipt.get("grid_factor")
            or receipt.get("plugin_acceptance") is not False or not receipt.get("request_id")):
        raise ValueError("WPS_FORMAL_BACKGROUND_REQUIRED")
    row = {"run_id": run_id, "request_id": receipt["request_id"], "runner_status": status,
           "status": "FAIL", "output_valid": False, "scope": "live_writer_formal_route_before_undo",
           "recognition_relay": receipt.get("recognition_relay"), "ribbon": "NOT_RUN"}
    for key in ("phase", "reason", "error_code", "host_closed", "recovery_required", "input_unchanged",
                "undo_content_and_format_restored", "undo_saved_flag_matches", "undo_drawing_grid_readback_matches",
                "undo_drawing_grid_changed_properties", "strict_undo_status", "undo_verification_method", "timings_ms",
                "bridge_calls", "readback", "write_coverage", "snapshot_count", "loaded_writer_version", "wps_build", "safe_to_continue",
                "duration_ms", "undo_call_succeeded", "undo_package_restored", "undo_drawing_grid_status",
                "host_binding_method", "host_preopen", "target_window", "target_window_check_count", "existing_editor_frames",
                "window_hidden_and_bound", "closed_without_save", "structure_verified",
                "preserved_section_layout_verified", "preserved_body_objects_verified", "disk_copy_unchanged",
                "undo_disk_copy_unchanged", "single_undo_restored", "readback_requested", "verified_grid_counts"):
        if key in receipt:
            row[key] = receipt[key]
    live = work / "live-formatted.docx"
    if result.get("applied") is not True or not live.is_file():
        return row
    if (live.is_symlink() or live.resolve().parent != work.resolve()
            or receipt.get("profile_sha256") != profile_sha256
            or receipt.get("execution_input_sha256") != baseline.sha(source)
            or receipt.get("live_artifact_phase") != "after_apply_before_undo"
            or receipt.get("live_artifact_sha256") != baseline.sha(live)):
        raise ValueError("WPS_LIVE_ARTIFACT_BINDING_INVALID")
    if not verified_target(receipt):
        row.update(reason="target_window_unconfirmed", safe_to_continue=False)
        return row
    if (receipt.get("input_unchanged") is not True or receipt.get("disk_copy_unchanged") is not True
            or receipt.get("host_ownership_confirmed_at_start") is not True or result.get("saved") is not False
            or baseline.sha(source) != baseline.sha(work / ("candidate" + source.suffix))):
        row["reason"] = "WPS_SOURCE_OR_OWNERSHIP_MISMATCH"
        return row
    # WPS has already performed the real writes and readbacks. Reopen the actual
    # post-write in-memory snapshot, not the unchanged candidate file.
    validate_docx_integrity(live)
    baseline.signature(live)
    shutil.copyfile(live, target)
    row["output_valid"] = True
    count = result.get("change_count")
    row["change_count"] = count
    row["format_applied"] = True
    if "runtime_package_version" in build and not all(receipt.get(key) is True for key in (
            "window_hidden_and_bound", "closed_without_save", "safe_to_continue")):
        row["status"] = "REVIEW" if status in {"UNKNOWN", "PARTIAL"} else "FAIL"
        row["safe_to_continue"] = False
        return row
    if "runtime_package_version" in build and count and (
            not receipt.get("undo_package_restored") or
            not all(native.complete_grid_state(receipt.get("grid_states", {}).get(k)) for k in native._MOMENTS)):
        row.update(status="REVIEW", safe_to_continue=False, reason="undo_evidence_incomplete")
        return row
    undo_ok = type(count) is int and (count == 0 or (count > 0 and
        all(receipt.get(k) is True for k in ("undo_call_succeeded", "undo_content_and_format_restored",
                                             "undo_disk_copy_unchanged", "single_undo_restored"))))
    clean = (receipt.get("host_closed") is True and receipt.get("recovery_required") is False
             and receipt.get("host_retained_for_recovery") is False)
    warning = receipt.get("accepted_warning")
    if (status == "PASS" and undo_ok and clean and receipt.get("undo_saved_flag_matches") is not False
            and receipt.get("undo_drawing_grid_readback_matches") is not False):
        row["status"] = "PASS"
    elif (status == "PASS_WITH_WARNING" and clean and type(count) is int and count > 0
          and receipt.get("single_undo_restored") is False and all(receipt.get(k) is True for k in (
              "undo_call_succeeded", "undo_content_and_format_restored", "undo_disk_copy_unchanged",
              "undo_package_restored", "window_hidden_and_bound", "closed_without_save", "safe_to_continue"))
          and ((warning == "wps_saved_flag_changed" and receipt.get("undo_saved_flag_matches") is False
                and receipt.get("undo_saved_flag_before_write") is True and receipt.get("undo_saved_flag_after_undo") is False
                and receipt.get("undo_drawing_grid_readback_matches") is not False)
               or (warning == "margin_derived_grid_origin" and receipt.get("undo_saved_flag_matches") is True
                   and receipt.get("undo_drawing_grid_readback_matches") is False
                   and native._derived_origin_only(receipt.get("grid_states", {}),
                                                   receipt.get("undo_drawing_grid_changed_properties"),
                                                   (work / "snapshot.docx").read_bytes(),
                                                   wps_build=receipt.get("wps_build"))))):
        row.update(status="PASS_WITH_WARNING", accepted_warning=warning)
    elif status in {"UNKNOWN", "PARTIAL", "PASS_WITH_WARNING"}:
        row["status"] = "REVIEW"
    return row


def run_wps(case, target, profile_path, *, build, scope, mixed_readback=False):
    prior = {p.name for p in NATIVE_ROOT.glob("run-*")}
    receipt = native.run(case["source"], None, False, False, formal_route=True, format_config=profile_path,
                         corpus_scope=scope, mixed_readback=mixed_readback)
    return verify_wps_run(receipt, source=case["source"], target=target, prior_ids=prior,
                          profile_sha256=baseline.sha(profile_path), build=build, scope=scope)


def selection(rows, suite, ids):
    by_id = {i: row["id"] for row in rows for i in [row["id"], *row["aliases"]]}
    invalid = set(ids) - by_id.keys()
    if invalid:
        raise ValueError("UNKNOWN_CORPUS_ID")
    selected = {by_id[i] for i in ids}
    chosen = [r for r in rows if (suite == "all" or r["suite"] == suite) and (not ids or r["id"] in selected)]
    if not chosen or (ids and {r["id"] for r in chosen} != selected):
        raise ValueError("EMPTY_OR_OUT_OF_SUITE_SELECTION")
    return chosen


def verdict(lane_rows):
    states = [r["status"] for r in lane_rows]
    return next(s for s in GATES if s in states) if states else "NOT_RUN"


def summarize(records):
    summary = {k: dict(Counter(r[k]["status"] for r in records)) for k in LANES}
    summary["paired_output_gate"] = dict(Counter(r["paired_output_gate"] for r in records))
    return summary


def public_case(case):
    return {"id": case["id"], "suite": case["suite"], "aliases": case["aliases"],
            "source_sha256": case["source_sha256"], "expected": case["expected"],
            "reference_sha256": baseline.sha(case["reference"]) if case["reference"] else None}


def verify_prefix(batch, report, maps, lanes):
    """A stopped native operation is not a safe checkpoint. Never open its document."""
    records = report["rows"]
    if len(records) > len(maps) or report.get("in_flight") or report.get("stop_reason"):
        raise ValueError("UNSETTLED_CORPUS_BATCH")
    for record, frozen in zip(records, maps):
        if any(record.get(k) != v for k, v in frozen.items()) or not record.get("source_unchanged"):
            raise ValueError("CORPUS_PREFIX_MISMATCH")
        folder = batch / frozen["id"]
        saved = folder / "source.docx"
        if (folder.resolve().parent != batch.resolve() or saved.is_symlink()
                or baseline.sha(saved) != frozen["source_sha256"]):
            raise ValueError("CORPUS_PREFIX_SOURCE_CHANGED")
        for lane in lanes:
            row = record[lane]
            target = folder / (lane + ".docx")
            if (row["status"] not in ACCEPTED or not row.get("output_valid")
                    or target.is_symlink() or baseline.sha(target) != row["output_sha256"]):
                raise ValueError("CORPUS_PREFIX_ARTIFACT_CHANGED")
            if lane == "wps":
                run_id = row.get("run_id", "")
                if not re.fullmatch(r"run-[a-zA-Z0-9_-]+", run_id) or not row.get("safe_to_continue"):
                    raise ValueError("CORPUS_PREFIX_HOST_UNCONFIRMED")
                root = NATIVE_ROOT / run_id
                raw = root / "result.json"
                if (root.resolve().parent != NATIVE_ROOT.resolve() or raw.is_symlink()
                        or baseline.sha(raw) != row["receipt_sha256"]):
                    raise ValueError("CORPUS_PREFIX_RECEIPT_CHANGED")
                receipt = json.loads(raw.read_bytes())
                if (not verified_target(receipt) or receipt["target_window"] != row.get("target_window")
                        or receipt.get("corpus_scope") != {"batch": batch.name, "case": frozen["id"]}
                        or receipt.get("live_artifact_sha256") != row["output_sha256"]
                        or receipt.get("execution_input_sha256") != record["execution_input_sha256"]
                        or receipt.get("profile_sha256") != report["format_config_sha256"]
                        or receipt.get("code_sha256") != report["code_sha256"]
                        or receipt.get("safe_to_continue") is not True or receipt.get("status") != row["status"]):
                    raise ValueError("CORPUS_PREFIX_RECEIPT_MISMATCH")


def run_batch(rows, lanes, profile_path, *, batch_root=BATCH_ROOT, wps_gate=writer_platform_reason,
              resume=None, limit=None, mixed_readback=False):
    lock = (native.isolation.activation_slot(batch=True) if "wps" in lanes and sys.platform == "win32"
            and wps_gate is writer_platform_reason and not wps_gate() else nullcontext())
    with lock:
        return _run_batch(rows, lanes, profile_path, batch_root=batch_root, wps_gate=wps_gate,
                          resume=resume, limit=limit, mixed_readback=mixed_readback)


def _run_batch(rows, lanes, profile_path, *, batch_root, wps_gate, resume, limit, mixed_readback):
    from scripts.corpus_web_output import run_web
    from scripts.document_corpus_compare import compare_outputs

    if tuple(lanes) not in {("web",), ("wps",), LANES} or not rows:
        raise ValueError("INVALID_CORPUS_LANES")
    batch_root.mkdir(parents=True, exist_ok=True)
    if limit is not None and limit < 1:
        raise ValueError("POSITIVE_BATCH_LIMIT_REQUIRED")
    if resume:
        if not re.fullmatch(r"batch-[a-zA-Z0-9_-]+", resume):
            raise ValueError("INVALID_BATCH_ID")
        batch = batch_root / resume
        if (batch.resolve().parent != batch_root.resolve() or batch.is_symlink()
                or any((batch / name).is_symlink() for name in ("profile.json", "report.json"))):
            raise ValueError("INVALID_BATCH_LOCATION")
    else:
        batch = Path(tempfile.mkdtemp(prefix="batch-", dir=batch_root))
    maps = [public_case(case) for case in rows]
    profile = native.read_verification_profile(profile_path)
    conf = batch / "profile.json"
    if not resume:
        conf.write_bytes(json_bytes(profile))
    if native.read_verification_profile(conf) != profile:
        raise ValueError("SHARED_NORMALIZED_PROFILE_NOT_STABLE")
    candidate = candidate_identity()
    report = {"schema": 2, "scope": "official_output_regression", "batch_id": batch.name,
              "mixed_readback": mixed_readback,
              "started_utc": datetime.now(timezone.utc).isoformat(), **candidate,
              "format_config_sha256": baseline.sha(conf),
              "manifest_sha256": hashlib.sha256(json_bytes(maps)).hexdigest(),
              "lanes_requested": list(lanes), "requested_case_count": len(rows),
              "planned_cases": [r["id"] for r in maps], "complete": False, "rows": [],
              "http_ui": "NOT_RUN", "ribbon": "NOT_RUN", "frozen_exe": "NOT_RUN",
              "scope_note": "A valid generated package is not proof of every formatting field or visible UI."}
    if resume:
        stored = json.loads((batch / "report.json").read_bytes())
        if any(stored.get(k) != report[k] for k in (
                *candidate, "schema", "batch_id", "scope", "format_config_sha256", "manifest_sha256",
                "lanes_requested", "planned_cases", "mixed_readback", "requested_case_count")):
            raise ValueError("FROZEN_BATCH_CHANGED_START_NEW_BATCH")
        verify_prefix(batch, stored, maps, lanes)
        report = stored
        if report.get("complete"):
            return batch, report
        report.pop("ended_utc", None)
        report.pop("paused", None)
    print("BATCH", batch.name, "CASES", len(rows), "VERIFIED_PREFIX", len(report["rows"]), flush=True)
    atomic_json(batch / "report.json", report)
    wps_block = wps_gate() if "wps" in lanes else None
    start = len(report["rows"])
    for index, (case, frozen) in enumerate(zip(rows[start:], maps[start:]), start + 1):
        if limit and index > start + limit:
            break
        if candidate != candidate_identity() or baseline.sha(conf) != report["format_config_sha256"]:
            report["stop_reason"] = "candidate_or_profile_changed"
            break
        report["in_flight"] = case["id"]
        atomic_json(batch / "report.json", report)
        folder = batch / case["id"]
        folder.mkdir()
        record = dict(frozen)
        for lane in LANES:
            record[lane] = {"status": "NOT_RUN", "output_valid": False}
        started = time.perf_counter()
        source = case["source"]
        try:
            cloned = folder / ("source" + source.suffix.lower())
            shutil.copyfile(source, cloned)
            if baseline.sha(cloned) != frozen["source_sha256"]:
                raise ValueError("SOURCE_CHANGED_DURING_COPY")
            with prepare_docx(cloned) as staged:
                executed = dict(case, source=staged.path)
                record["preflight_actions"] = list(staged.actions)
                effective = record["execution_input_sha256"] = baseline.sha(staged.path)
                if effective != frozen["source_sha256"] and not staged.actions:
                    raise ValueError("UNEXPLAINED_SOURCE_TRANSFORMATION")
                for lane in lanes:
                    target = folder / (lane + ".docx")
                    tick = time.perf_counter()
                    try:
                        if case["expected"][lane] != "output":
                            raise ValueError("UNSUPPORTED_CASE_ROLE")
                        if baseline.sha(staged.path) != effective or baseline.sha(conf) != report["format_config_sha256"]:
                            raise ValueError("BATCH_INPUT_OR_PROFILE_CHANGED")
                        if lane == "web":
                            actual = run_web(executed, target, json.loads(conf.read_bytes()))
                        elif wps_block:
                            actual = {"status": "BLOCKED", "output_valid": False, "reason": wps_block}
                        else:
                            actual = run_wps(executed, target, conf, build=candidate,
                                             scope={"batch": batch.name, "case": case["id"]},
                                             mixed_readback=mixed_readback)
                            if actual.get("run_id") and actual["status"] in ACCEPTED:
                                actual["receipt_sha256"] = baseline.sha(NATIVE_ROOT / actual["run_id"] / "result.json")
                        if actual.get("status") not in GATES:
                            raise ValueError("UNKNOWN_LANE_STATUS")
                        if (lane == "web" and actual.get("output_valid")
                                and actual.get("profile_sha256") != report["format_config_sha256"]):
                            raise ValueError("WEB_PROFILE_BINDING_INVALID")
                        if actual.get("output_valid"):
                            if not target.is_file() or target.is_symlink():
                                raise ValueError("DECLARED_OUTPUT_MISSING")
                            actual.update(output=f"{case['id']}/{lane}.docx", output_sha256=baseline.sha(target))
                        elif actual["status"] in ACCEPTED:
                            raise ValueError("PASS_REQUIRES_ACTUAL_OUTPUT")
                        if baseline.sha(staged.path) != effective:
                            raise ValueError("ADAPTER_MODIFIED_EXECUTION_INPUT")
                        record[lane] = actual
                        if lane == "wps" and (actual.get("recovery_required") or actual.get("status") not in ACCEPTED
                                              or actual.get("safe_to_continue") is not True):
                            wps_block = "prior_case_requires_isolation_or_recovery"
                    except Exception as exc:
                        record[lane] = {"status": "FAIL", "output_valid": False, "error": error_code(exc)}
                        if lane == "wps":
                            wps_block = "previous_native_execution_not_confirmed_clean"
                    record[lane]["elapsed_ms"] = round((time.perf_counter() - tick) * 1000)
                if all(record[k]["output_valid"] for k in LANES):
                    try:
                        record["comparison"] = compare_outputs(
                            staged.path, folder / "web.docx", folder / "wps.docx", record["wps"], profile=profile)
                    except Exception as exc:
                        record["comparison"] = {"status": "UNDETERMINED", "error": error_code(exc)}
        except Exception as exc:
            for lane in lanes:
                record[lane].update(status="FAIL", error=error_code(exc))
        record["source_unchanged"] = source.is_file() and baseline.sha(source) == frozen["source_sha256"]
        if not record["source_unchanged"]:
            for lane in lanes:
                record[lane].update(status="FAIL", error="ORIGINAL_CHANGED")
        record["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
        record["paired_output_gate"] = verdict([record[k] for k in LANES])
        report["rows"].append(record)
        report.pop("in_flight", None)
        if wps_block or any(record[k]["status"] not in ACCEPTED for k in lanes):
            report["stop_reason"] = wps_block or "case_not_verified"
        report["summary"] = summarize(report["rows"])
        atomic_json(batch / "report.json", report)
        print(index, case["id"], record["web"]["status"], record["wps"]["status"], flush=True)
        if report.get("stop_reason"):
            break
    report["complete"] = len(report["rows"]) == len(rows)
    report["not_run"] = len(rows) - len(report["rows"])
    report["summary"] = summarize(report["rows"])
    report["code_and_profile_unchanged"] = candidate == candidate_identity() and baseline.sha(conf) == report["format_config_sha256"]
    report["fresh_inputs_unchanged"] = all(
        case["source"].is_file() and baseline.sha(case["source"]) == frozen["source_sha256"]
        and (not case["reference"] or baseline.sha(case["reference"]) == frozen["reference_sha256"])
        for case, frozen in zip(rows, maps))
    valid = report["code_and_profile_unchanged"] and report["fresh_inputs_unchanged"]
    report["paused"] = bool(valid and limit and not report["complete"] and not report.get("stop_reason")
                            and len(report["rows"]) == start + limit)
    report["requested_gate"] = verdict([r[k] for r in report["rows"] for k in lanes]) if valid else "FAIL"
    report["paired_gate"] = verdict([r[k] for r in report["rows"] for k in LANES]) if valid else "FAIL"
    if not report["complete"]:
        for key in ("requested_gate", "paired_gate"):
            if report[key] in ACCEPTED:
                report[key] = "NOT_RUN"
    report["comparison_summary"] = dict(Counter(
        r.get("comparison", {}).get("status", "NOT_RUN") for r in report["rows"]))
    report["comparison_gate"] = ("NOT_RUN" if not report["complete"] or tuple(lanes) != LANES else
                                 "FAIL" if report["comparison_summary"].get("ERROR") else
                                 "REVIEW" if set(report["comparison_summary"]) - {"MATCH", "ALLOWED"} else "PASS")
    report["acceptance_gate"] = verdict([{"status": report["requested_gate"]},
                                         {"status": report["comparison_gate"]}]) if tuple(lanes) == LANES else report["requested_gate"]
    report["ended_utc"] = datetime.now(timezone.utc).isoformat()
    atomic_json(batch / "report.json", report)
    return batch, report


def error_code(exc):
    if isinstance(exc, ValueError) and re.fullmatch(r"[A-Z][A-Z0-9_]{3,80}", str(exc)):
        return str(exc)
    return baseline.safe_error(exc)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lanes", choices=["web", "wps", "both"], required=True)
    parser.add_argument("--suite", choices=["all", "baseline46", "additional"], default="all")
    parser.add_argument("--case", action="append", default=[], help="One manifest case ID or alias (repeatable)")
    parser.add_argument("--format-config", type=Path, help="One JSON profile for both paths")
    parser.add_argument("--wps-defaults", action="store_true", help="Use the WPS system profile for both lanes")
    parser.add_argument("--resume", help="Continue the same verified batch ID")
    parser.add_argument("--limit", type=int, help="Clean checkpoint after this many additional cases")
    parser.add_argument("--mixed-readback", action="store_true", help="Isolated, opt-in XML and COM comparison")
    parser.add_argument("--verbose", action="store_true", help="Include per-stage lower-level engine logs")
    args = parser.parse_args(argv)
    if not args.verbose:
        logging.disable(logging.INFO)
    try:
        rows = selection(load_manifest(), args.suite, args.case)
        if args.wps_defaults and args.format_config:
            raise ValueError("CONFLICTING_PROFILES")
        if args.lanes != "web":
            rows = serial_order(rows)
        folder, result = run_batch(rows, LANES if args.lanes == "both" else (args.lanes,),
                                   None if args.wps_defaults else args.format_config or default_format_config_path(),
                                   resume=args.resume, limit=args.limit, mixed_readback=args.mixed_readback)
        print("REPORT", (folder / "report.json").relative_to(ROOT), result["summary"], flush=True)
        return 0 if result["paused"] or result["acceptance_gate"] in ACCEPTED else 1
    except (OSError, ValueError, KeyError, native.BackgroundBlocked) as exc:
        print("BATCH_ERROR", error_code(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
