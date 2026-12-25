"""Collect existing format-acceptance evidence without running or re-judging formats.

Standard output is a text-free report, not a new formatting or release approval.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import sys


STATUSES = frozenset({"PASS", "FAIL", "UNKNOWN", "NOT_RUN", "BLOCKED", "REVIEW", "PARTIAL", "PASS_WITH_WARNING"})
PHASES = (
    "plan", "export_package", "format_write", "final_readback", "structure",
    "input_unchanged", "undo", "saved_state", "host_closed", "visual", "exe",
)
CASE_ID = re.compile(r"(?:[0-9]{1,5}|(?:T[0-9]{1,3}|CASE|WEB|WPS|EXE)(?:-[A-Z0-9]{1,10}){1,4})\Z")
VERSION = re.compile(r"\d+(?:\.\d+){0,4}\Z")
REVISION = re.compile(r"native-run-locator-v\d+\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
MAX_RECEIPT_BYTES = 32 * 1024 * 1024

TRIAL_KEYS = {
    "A": ("stock", ("verifiedProperties", "propertyMs", "wholeReadbackMs")),
    "B": ("pureXml", (
        "snapshotMs", "resolveMs", "compareMs", "totalMs", "propertyScope", "candidateProperties",
        "agrees", "differs", "falsePass", "falseFail", "unsupported", "propertiesReadFromCom",
    )),
    "C": ("hybrid", (
        "snapshotMs", "resolveMs", "compareMs", "nativeMs", "totalMs", "xmlChecks", "nativeChecks",
        "totalVerifiedProperties", "primaryLiveChecksOmitted",
    )),
}
READBACK_PHASES = ("write_readback_passed", "live_readback_passed")
READBACK_COUNTS = (
    "xml_readback_property_count", "native_readback_property_count", "xml_readback_disagreement_count",
    "unconfirmed_property_count", "com_getter_count", "bridge_request_count",
)


def _load(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate receipt key")
        return result

    with path.open("rb") as stream:
        data = stream.read(MAX_RECEIPT_BYTES + 1)
    if len(data) > MAX_RECEIPT_BYTES:
        raise ValueError("receipt limit")
    value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("receipt must be an object")
    return value


def _num(value):
    if type(value) is int:
        return value if 0 <= value < 10**16 else None
    return value if type(value) is float and math.isfinite(value) and 0 <= value < 10**16 else None


def _count(value):
    return _num(value) if type(value) is int else None


def _status(value):
    return value if isinstance(value, str) and value in STATUSES else "UNKNOWN"


def _check(value):
    return "PASS" if value is True else "FAIL" if value is False else "UNKNOWN"


def _row(case, kind, *, declared, checks, source):
    if not isinstance(case, str) or not CASE_ID.fullmatch(case):
        raise ValueError("use an anonymous case ID")
    out = {
        "case": case,
        "evidence_kind": kind,
        "declared_status": declared,
        "checks": {phase: checks.get(phase, "NOT_RUN") for phase in PHASES},
    }
    # An older corpus-wide version does not prove a per-case build. Only
    # copy metadata actually supplied by this individual source receipt.
    for key in ("product_version", "writer_version", "wps_version"):
        value = source.get(key)
        if isinstance(value, str) and VERSION.fullmatch(value):
            out[key] = value
    if (profile := _count(source.get("profile_revision"))) is not None:
        out["profile_revision"] = profile
    for key in ("profile_sha256", "plan_sha256"):
        value = source.get(key)
        if isinstance(value, str) and SHA256.fullmatch(value):
            out[key + "_short"] = value[:12]
    if (duration := _num(source.get("duration_ms"))) is not None:
        out["duration_ms"] = duration
    return out


def _entries(data, key):
    rows = data.get(key)
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise ValueError("invalid receipt rows")
    return rows


def web_rows(data):
    """Old batch success is an export claim, not a verified current-template format."""
    for item in _entries(data, "\u7ed3\u679c"):
        succeeded = _check(item.get("\u6210\u529f"))
        alignment = item.get("\u6a21\u677f\u5bf9\u9f50")
        issues = _count(alignment.get("unexpected_differences")) if isinstance(alignment, dict) else None
        declared = "REVIEW" if succeeded == "PASS" and issues else succeeded
        yield _row(item.get("\u7f16\u53f7"), "web_historical_batch", declared=declared,
                   checks={"format_write": succeeded, "final_readback": "UNKNOWN"}, source=item)


def paired_rows(data):
    """Offline Engine plans do not prove a live Writer wrote or verified any property."""
    if data.get("mode") != "offline_engine_and_synthetic_host_plan" or data.get("real_wps") != "NOT_RUN":
        raise ValueError("unsupported planning receipt")
    for item in _entries(data, "rows"):
        plan = item.get("status")
        status = "PASS" if plan == "PLAN_PASS" else "FAIL" if plan == "PLAN_ERROR" else "UNKNOWN"
        yield _row(item.get("case"), "offline_wps_plan", declared=status, checks={"plan": status}, source=item)


def _undo_check(item, *, content_field):
    mismatch = (item.get(content_field) is False or item.get("undo_drawing_grid_readback_matches") is False
                or item.get("undo_saved_flag_matches") is False)
    if mismatch:
        return "FAIL"
    if item.get("undo_attempted") is False:
        return "NOT_RUN"
    if item.get("single_undo_restored") is True and item.get(content_field) is True:
        return "PASS"
    return "UNKNOWN"


def wps_row(case, data):
    if data.get("mode") != "background" or data.get("plugin_acceptance") is not False:
        raise ValueError("unsupported native background receipt")
    result = data.get("result")
    result = result if isinstance(result, dict) else {}
    applied = result.get("applied")
    # This receipt indicates success only after the production Writer's
    # return, which is gated on real writes and final property readback.
    performed = applied is True
    integrity = _check(data.get("input_unchanged"))
    if performed:
        if data.get("disk_copy_unchanged") is False:
            integrity = "FAIL"
        elif integrity == "PASS" and data.get("disk_copy_unchanged") is not True:
            integrity = "UNKNOWN"
    return _row(case, "wps_background", declared=_status(data.get("status")), source=data, checks={
        "format_write": _check(applied) if performed or applied is False else "UNKNOWN",
        "final_readback": "PASS" if performed else "UNKNOWN",
        "structure": ("FAIL" if isinstance(data.get("structure_error_code"), str)
                      else "PASS" if data.get("preserved_body_objects_verified") is True
                      or data.get("preserved_section_layout_verified") is True else "UNKNOWN"),
        "input_unchanged": integrity,
        "undo": _undo_check(data, content_field="undo_content_and_format_restored"),
        "saved_state": _check(data.get("undo_saved_flag_matches")),
        "host_closed": _check(data.get("host_closed")),
    })


def corpus_rows(data):
    """Adapt historical paired summaries; do not mix them into a fixed-build gate."""
    for case in _entries(data, "cases"):
        web, wps = case.get("web"), case.get("wps")
        if not isinstance(web, dict) or not isinstance(wps, dict):
            raise ValueError("invalid corpus case")
        yield _row(case.get("id"), "web_historical_corpus", declared=_status(web.get("status")), source=web, checks={
            "export_package": _check(web.get("output_valid")),
            "input_unchanged": _check(web.get("input_unchanged")),
            "final_readback": "UNKNOWN",
        })
        yield _row(case.get("id"), "wps_historical_corpus", declared=_status(wps.get("status")), source=wps, checks={
            "format_write": _check(wps.get("applied")),
            "final_readback": "UNKNOWN",
            "input_unchanged": _check(wps.get("source_unchanged")),
            "undo": ("FAIL" if wps.get("saved_flag_matches") is False
                     else _check(wps.get("undo_content_and_format_restored"))),
            "saved_state": _check(wps.get("saved_flag_matches")),
            "host_closed": _check(wps.get("host_closed")),
        })


def measurement_rows(data):
    """Keep experimental, per-lane timings separate from validation statuses."""
    case = data.get("case")
    if not isinstance(case, str) or not CASE_ID.fullmatch(case):
        raise ValueError("invalid measured case")
    metrics = data.get("metrics", [])
    if not isinstance(metrics, list) or not all(isinstance(row, dict) for row in metrics):
        raise ValueError("invalid measurement rows")
    for row in metrics:
        revision = row.get("measurementRevision")
        if not isinstance(revision, str) or not REVISION.fullmatch(revision):
            continue
        lanes = {}
        for lane, (name, allowed) in TRIAL_KEYS.items():
            values = row.get(name)
            if isinstance(values, dict):
                lanes[lane] = {key: valid for key in allowed if (valid := _num(values.get(key))) is not None}
                for flag in ("fullVerification", "identicalNativeEvidence"):
                    if type(values.get(flag)) is bool:
                        lanes[lane][flag] = values[flag]
                if values.get("provenance") == "bound_final_in_memory":
                    lanes[lane]["provenance"] = "bound_final_in_memory"
        yield {"case": case, "kind": "shadow_experiment", "measurement_revision": revision, "lanes": lanes}
    phases = data.get("readback_phases")
    if isinstance(phases, dict):
        for phase in READBACK_PHASES:
            values = phases.get(phase)
            if isinstance(values, dict):
                yield {"case": case, "kind": "writer_checkpoint", "phase": phase,
                       "counts": {key: valid for key in READBACK_COUNTS
                                  if (valid := _count(values.get(key))) is not None}}


def summarize(rows, measurements=()):
    if not rows and not measurements:
        raise ValueError("no acceptance evidence supplied")
    duplicate_guard = {(row["case"], row["evidence_kind"]) for row in rows}
    if len(duplicate_guard) != len(rows):
        raise ValueError("duplicate acceptance lanes")
    return {
        "schema_version": 1,
        "report_kind": "format_acceptance_evidence",
        "verification_performed_by_this_report": False,
        "rows": sorted(rows, key=lambda row: (row["case"], row["evidence_kind"])),
        "summary": {
            kind: dict(Counter(row["declared_status"] for row in rows if row["evidence_kind"] == kind))
            for kind in sorted({row["evidence_kind"] for row in rows})
        },
        "measurements": list(measurements),
        "real_ribbon_visual": "NOT_RUN",
        "frozen_exe_wps_acceptance": "NOT_RUN",
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--web-batch", type=Path, action="append", default=[])
    ap.add_argument("--offline-plan", type=Path, action="append", default=[])
    ap.add_argument("--historical-corpus", type=Path, action="append", default=[])
    ap.add_argument("--wps", nargs=2, metavar=("CASE", "RESULT_JSON"), action="append", default=[])
    ap.add_argument("--measurement", type=Path, action="append", default=[])
    args = ap.parse_args(argv)
    try:
        rows = []
        for paths, adapter in (
            (args.web_batch, web_rows), (args.offline_plan, paired_rows), (args.historical_corpus, corpus_rows)
        ):
            for path in paths:
                rows.extend(adapter(_load(path)))
        rows.extend(wps_row(case, _load(Path(path))) for case, path in args.wps)
        measured = [entry for path in args.measurement for entry in measurement_rows(_load(path))]
        print(json.dumps(summarize(rows, measured), ensure_ascii=True, indent=2))
    except (OSError, ValueError, RecursionError):
        # JSON exceptions and filenames can contain private input text.
        print('{"error":"invalid_acceptance_receipt"}', file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
