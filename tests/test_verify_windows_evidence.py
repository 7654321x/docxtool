import json
from hashlib import sha256

import pytest

from scripts.release.verify_windows_evidence import INDEX, RECEIPT, TESTS, evaluate, main


def _hash(path):
    return sha256(path.read_bytes()).hexdigest()


def _write(p, record):
    p.write_bytes(json.dumps(record, sort_keys=True).encode("ascii"))
    return _hash(p)


def _files(tmp, change=None, only_background=False):
    exe = tmp / "fixture.exe"
    exe.write_bytes(b"MZ-test-bytes-not-a-real-exe")  # synthetic provenance only
    (tmp / "SHA256SUMS.txt").write_bytes(f"{_hash(exe)}  {exe.name}\n".encode("ascii"))
    reviewed = {
        "schema": INDEX,
        "artifact_sha256": _hash(exe),
        "source_sha256": "f" * 64,
        "product": "8.0.59",
        "writer": 38,
        "wps": "12.1.0.29690",
        "receipts": {},
    }
    for stage, checks in TESTS.items():
        if only_background and stage != "frozen_background":
            continue
        receipt = {key: reviewed[key] for key in ("artifact_sha256", "source_sha256", "product", "writer", "wps")}
        proof = f"{stage}-proof.json"
        proof_sha = _write(tmp / proof, {"synthetic_test_archive": stage})
        receipt.update(schema=RECEIPT, stage=stage, checks=dict.fromkeys(checks, True),
                       observer_evidence={"file": proof, "sha256": proof_sha})
        if change:
            change(stage, receipt)
        name = stage + ".json"
        reviewed["receipts"][stage] = {"sha256": _write(tmp / name, receipt), "file": name}
    index = tmp / "index.json"
    return exe, index, _write(index, reviewed)


def test_all_independent_reviewed_evidence_means_ready_but_does_not_publish(tmp_path, capsys):
    exe, index, pinned = _files(tmp_path)
    before = {path.name: _hash(path) for path in tmp_path.iterdir()}
    assert main(["--exe", str(exe), "--evidence-index", str(index), "--reviewed-index-sha256", pinned]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "EVIDENCE_READY_FOR_APPROVAL"
    assert out["frozen_background"] == out["frozen_ribbon"] == "PASS"
    assert before == {path.name: _hash(path) for path in tmp_path.iterdir()}


def test_normal_manifest_without_wps_receipt_is_not_run_not_build_failure(tmp_path, capsys):
    exe, _, _ = _files(tmp_path)
    assert main(["--exe", str(exe)]) == 3
    out = json.loads(capsys.readouterr().out)
    assert out["artifact_manifest"] == "PASS"
    assert out["frozen_background"] == out["frozen_ribbon"] == out["decision"] == "NOT_RUN"


def test_background_alone_does_not_work_as_actual_ribbon(tmp_path):
    exe, index, pinned = _files(tmp_path, only_background=True)
    out = evaluate(exe, evidence_index=index, reviewed_index_sha256=pinned)
    assert out["frozen_background"] == "PASS"
    assert out["frozen_ribbon"] == "NOT_RUN"
    assert out["decision"] == "UNKNOWN"


@pytest.mark.parametrize(("value", "result"), [(None, "UNKNOWN"), (False, "FAIL"), (1, "FAIL")])
def test_undo_failure_unknown_or_int_never_pass(tmp_path, value, result):
    def mutate(stage, receipt):
        if stage == "frozen_background":
            receipt["checks"]["undo_once_restored"] = value

    exe, index, pinned = _files(tmp_path, change=mutate)
    out = evaluate(exe, evidence_index=index, reviewed_index_sha256=pinned)
    assert out["frozen_background"] == out["decision"] == result


def test_newly_rebuilt_exe_does_not_borrow_old_real_machine_evidence(tmp_path):
    exe, index, pinned = _files(tmp_path)
    exe.write_bytes(b"MZ-new-frozen-contents")
    (tmp_path / "SHA256SUMS.txt").write_bytes(f"{_hash(exe)}  {exe.name}\n".encode("ascii"))
    out = evaluate(exe, evidence_index=index, reviewed_index_sha256=pinned)
    assert out["artifact_manifest"] == "PASS"
    assert out["decision"] == "FAIL"
    assert out["reason"] == "WRONG_RELEASE_BINDING"


@pytest.mark.parametrize(("key", "new"), [("writer", 39), ("stage", "frozen_background"),
                                         ("source_sha256", "e" * 64), ("wps", "12.1.2.3")])
def test_cannot_borrow_another_context_or_source_build(tmp_path, key, new):
    def mutate(stage, receipt):
        if stage == "frozen_ribbon":
            receipt[key] = new

    exe, index, pinned = _files(tmp_path, change=mutate)
    out = evaluate(exe, evidence_index=index, reviewed_index_sha256=pinned)
    assert out["frozen_background"] == "PASS"
    assert out["frozen_ribbon"] == out["decision"] == "FAIL"


def test_missing_or_untrusted_index_or_receipt_does_not_elevate(tmp_path):
    exe, index, pinned = _files(tmp_path)
    untrusted = evaluate(exe, evidence_index=index, reviewed_index_sha256="d" * 64)
    assert untrusted["decision"] == "FAIL"
    assert untrusted["reason"] == "UNTRUSTED_EVIDENCE_INDEX"
    (tmp_path / "frozen_ribbon.json").unlink()
    missing = evaluate(exe, evidence_index=index, reviewed_index_sha256=pinned)
    assert missing["decision"] == missing["frozen_ribbon"] == "UNKNOWN"


def test_altered_receipt_even_same_status_is_not_silently_trusted(tmp_path):
    exe, index, pinned = _files(tmp_path)
    with (tmp_path / "frozen_ribbon.json").open("ab") as handle:
        handle.write(b" ")
    out = evaluate(exe, evidence_index=index, reviewed_index_sha256=pinned)
    assert out["frozen_ribbon"] == out["decision"] == "FAIL"
    assert out["reason"]["frozen_ribbon"] == "RECEIPT_DIGEST_MISMATCH"


def test_duplicate_json_key_not_allowed_even_if_index_has_reviewed_sha(tmp_path):
    exe, index, _ = _files(tmp_path)
    index.write_bytes(b'{"artifact_sha256":"one","artifact_sha256":"two"}')
    out = evaluate(exe, evidence_index=index, reviewed_index_sha256=_hash(index))
    assert out["decision"] == "FAIL" and out["reason"] == "DUPLICATE_JSON_MEMBER"


def test_evidence_path_traversal_is_not_followed(tmp_path):
    exe, index, _ = _files(tmp_path)
    obj = json.loads(index.read_text(encoding="ascii"))
    obj["receipts"]["frozen_ribbon"]["file"] = "../frozen_ribbon.json"
    out = evaluate(exe, evidence_index=index, reviewed_index_sha256=_write(index, obj))
    assert out["reason"]["frozen_ribbon"] == "INVALID_RECEIPT_NAME"



@pytest.mark.parametrize("disposition", ["missing", "altered", "reuse"])
def test_observed_archive_must_exist_match_and_be_independent(tmp_path, disposition):
    exe, index, _ = _files(tmp_path)
    proof = tmp_path / "frozen_ribbon-proof.json"
    orig = json.loads(index.read_text(encoding="ascii"))
    if disposition == "missing":
        proof.unlink()
    elif disposition == "altered":
        proof.write_bytes(b"altered")
    else:
        ribbon = tmp_path / "frozen_ribbon.json"
        receipt = json.loads(ribbon.read_text(encoding="ascii"))
        receipt["observer_evidence"] = json.loads(
            (tmp_path / "frozen_background.json").read_text(encoding="ascii")
        )["observer_evidence"]
        orig["receipts"]["frozen_ribbon"]["sha256"] = _write(ribbon, receipt)
    out = evaluate(exe, evidence_index=index, reviewed_index_sha256=_write(index, orig))
    assert out["frozen_ribbon"] == out["decision"] == ("UNKNOWN" if disposition == "missing" else "FAIL")
    assert out["frozen_background"] == ("FAIL" if disposition == "reuse" else "PASS")
