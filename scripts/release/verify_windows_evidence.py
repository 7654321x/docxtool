"""Opt-in Windows pre-release evidence gate.

A neutral, reviewed producer must pin the evidence index out of band. This
consumer cannot infer trusted provenance from a user-entered PASS or measure
real WPS by itself. It never builds, installs, executes or publishes an EXE.
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping
from hashlib import sha256
import json
from pathlib import Path
import re

if __package__:
    from .organize_artifacts import _read_manifest_entries, sha256 as file_sha256
else:
    from organize_artifacts import _read_manifest_entries, sha256 as file_sha256

HASH = re.compile(r"[0-9a-f]{64}\Z")
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
WPS = re.compile(r"[0-9]+(?:\.[0-9]+){3}\Z")
TOKEN = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
LIMIT = 64 * 1024
INDEX = "docxtool.frozen-exe-evidence.v1"
RECEIPT = "docxtool.frozen-exe-wps-receipt.v1"
TESTS = {
    "frozen_background": frozenset({
        "image_path_and_pid_bound", "writer_and_control_loaded_from_candidate",
        "owned_document_bound", "profile_and_plan_bound", "whole_document_written",
        "formatting_readback_matched", "structure_readback_matched",
        "undo_once_restored", "original_unchanged_no_save",
        "owned_host_disposed", "short_medium_long_and_complex_covered",
    }),
    "frozen_ribbon": frozenset({
        "image_path_and_pid_bound", "writer_and_control_loaded_from_candidate",
        "owned_document_bound", "profile_and_plan_bound",
        "actual_ribbon_entry_executed", "format_visible_and_success_order_observed",
        "formatting_readback_matched", "structure_readback_matched",
        "undo_once_restored", "original_unchanged_no_save", "owned_host_disposed",
    }),
}


class EvidenceError(RuntimeError):
    pass


def _digest(value):
    if not isinstance(value, str) or HASH.fullmatch(value) is None:
        raise EvidenceError("INVALID_SHA256")
    return value


def _only(obj, names, code):
    if not isinstance(obj, Mapping) or set(obj) != names:
        raise EvidenceError(code)


def _unique(items):
    as_dict = dict(items)
    if len(as_dict) != len(items):
        raise EvidenceError("DUPLICATE_JSON_MEMBER")
    return as_dict


def _const(_):
    raise EvidenceError("INVALID_JSON_CONSTANT")


def _read_limited(path):
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise EvidenceError("EVIDENCE_TOO_LARGE")
    return raw


def _read_json(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_const)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceError("INVALID_EVIDENCE_JSON") from exc


def _bundled(index, path, *, extensions, missing_name):
    if not isinstance(path, str):
        raise EvidenceError(missing_name)
    name, _, suffix = path.rpartition(".")
    if suffix not in extensions or not TOKEN.fullmatch(name):
        raise EvidenceError(missing_name)
    direct = index.parent.resolve() / path
    if direct.is_symlink() or direct.resolve().parent != index.parent.resolve():
        raise EvidenceError("RECEIPT_NOT_BUNDLED")
    return direct


def _candidate(path):
    if path.suffix.casefold() != ".exe" or path.is_symlink():
        raise EvidenceError("INVALID_CANDIDATE")
    entries = _read_manifest_entries(path.parent)
    digest = entries.get(path.name)
    if digest is None:
        raise EvidenceError("CANDIDATE_MANIFEST_MISMATCH")
    return digest


def _index_receipts(index_path, reviewed_sha, candidate):
    raw = _read_limited(index_path)
    if sha256(raw).hexdigest() != _digest(reviewed_sha):
        raise EvidenceError("UNTRUSTED_EVIDENCE_INDEX")
    index = _read_json(raw)
    _only(index, {"schema", "artifact_sha256", "source_sha256", "product", "writer", "wps", "receipts"},
          "INVALID_INDEX_SCHEMA")
    if (index["schema"] != INDEX or _digest(index["artifact_sha256"]) != candidate
            or not isinstance(index["product"], str) or not VERSION.fullmatch(index["product"])
            or type(index["writer"]) is not int or index["writer"] < 1
            or not isinstance(index["wps"], str) or not WPS.fullmatch(index["wps"])):
        raise EvidenceError("WRONG_RELEASE_BINDING")
    _digest(index["source_sha256"])
    return index


def _verify_stage(index_path, index, stage, spec):
    _only(spec, {"file", "sha256"}, "INVALID_RECEIPT_REF")
    raw = _read_limited(_bundled(index_path, spec["file"], extensions={"json"},
                                 missing_name="INVALID_RECEIPT_NAME"))
    if sha256(raw).hexdigest() != _digest(spec["sha256"]):
        raise EvidenceError("RECEIPT_DIGEST_MISMATCH")
    obj = _read_json(raw)
    _only(obj, {"schema", "stage", "artifact_sha256", "source_sha256", "product",
                "writer", "wps", "checks", "observer_evidence"}, "INVALID_RECEIPT_SCHEMA")
    contexts = ("artifact_sha256", "source_sha256", "product", "writer", "wps")
    if (obj["schema"] != RECEIPT or obj["stage"] != stage
            or any(type(obj[k]) is not type(index[k]) or obj[k] != index[k] for k in contexts)):
        raise EvidenceError("WRONG_STAGE_OR_RUNNING_ARTIFACT")
    proof = obj["observer_evidence"]
    _only(proof, {"file", "sha256"}, "INVALID_OBSERVER_EVIDENCE_REF")
    proof_file = _bundled(index_path, proof["file"], extensions={"json", "zip"},
                          missing_name="INVALID_OBSERVER_EVIDENCE_NAME")
    expected_proof = _digest(proof["sha256"])
    if file_sha256(proof_file) != expected_proof:
        raise EvidenceError("OBSERVER_EVIDENCE_DIGEST_MISMATCH")
    _only(obj["checks"], TESTS[stage], "MISSING_OR_UNRECOGNIZED_CHECK")
    result = {key: value for key, value in obj["checks"].items() if value is not True}
    if any(value is False for value in result.values()):
        return "FAIL", "REQUIRED_CHECK_FAILED", expected_proof
    if result:
        if any(value is not None for value in result.values()):
            raise EvidenceError("INVALID_CHECK_STATE")
        return "UNKNOWN", "UNCONFIRMED_CHECK", expected_proof
    return "PASS", None, expected_proof


def evaluate(artifact, *, evidence_index=None, reviewed_index_sha256=None):
    """Return a read-only readiness receipt; authorization to publish is separate."""
    report = {
        "schema": "docxtool.frozen-exe-gate.v1",
        "artifact_manifest": "NOT_RUN",
        "frozen_background": "NOT_RUN",
        "frozen_ribbon": "NOT_RUN",
        "decision": "NOT_RUN",
        "reason": None,
    }
    try:
        candidate = _candidate(Path(artifact))
        report["artifact_manifest"] = "PASS"
    except (OSError, RuntimeError, ValueError):
        report.update(artifact_manifest="FAIL", decision="FAIL", reason="NO_MATCHING_ARTIFACT_MANIFEST")
        return report
    if evidence_index is None or reviewed_index_sha256 is None:
        report.update(reason="NO_REVIEWED_EVIDENCE_INDEX")
        return report
    index_path = Path(evidence_index)
    try:
        index = _index_receipts(index_path, reviewed_index_sha256, candidate)
        if not isinstance(index["receipts"], Mapping) or not set(index["receipts"]).issubset(TESTS):
            raise EvidenceError("UNRECOGNIZED_STAGE")
    except (EvidenceError, OSError) as exc:
        report.update(decision="UNKNOWN" if isinstance(exc, OSError) else "FAIL",
                      reason="REVIEWED_INDEX_UNAVAILABLE" if isinstance(exc, OSError) else str(exc))
        return report

    reasons = []
    proof_owners = {}
    for stage in TESTS:
        spec = index["receipts"].get(stage)
        if stage not in index["receipts"]:
            reasons.append((stage, "RECEIPT_NOT_RUN"))
            continue
        try:
            state, reason, proof = _verify_stage(index_path, index, stage, spec)
            if proof in proof_owners:
                previous_stage = proof_owners[proof]
                report[previous_stage] = "FAIL"
                reasons.append((previous_stage, "REUSED_BACKGROUND_OR_RIBBON_EVIDENCE"))
                state, reason = "FAIL", "REUSED_BACKGROUND_OR_RIBBON_EVIDENCE"
            proof_owners[proof] = stage
        except (EvidenceError, OSError) as exc:
            state = "UNKNOWN" if isinstance(exc, OSError) else "FAIL"
            reason = "REVIEWED_RECEIPT_UNAVAILABLE" if isinstance(exc, OSError) else str(exc)
        report[stage] = state
        if reason is not None:
            reasons.append((stage, reason))
    values = {report[stage] for stage in TESTS}
    if values == {"PASS"}:
        report.update(decision="EVIDENCE_READY_FOR_APPROVAL")
    else:
        report.update(decision="FAIL" if "FAIL" in values else "UNKNOWN", reason=dict(reasons))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--evidence-index", type=Path)
    parser.add_argument("--reviewed-index-sha256")
    args = parser.parse_args(argv)
    report = evaluate(args.exe, evidence_index=args.evidence_index,
                      reviewed_index_sha256=args.reviewed_index_sha256)
    print(json.dumps(report, sort_keys=True))
    return {"EVIDENCE_READY_FOR_APPROVAL": 0, "FAIL": 2}.get(report["decision"], 3)


if __name__ == "__main__":
    raise SystemExit(main())
