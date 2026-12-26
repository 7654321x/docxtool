"""Native save/rollback evidence belongs to the live host, never to an on-disk guess."""
import hashlib
import json

import pytest

from tests.wps.support.historical_replacement import prepare_historical_replacement
from apps.wps.control.document_transaction import DocumentTransactionError, DocumentTransactionManager


REQ = "native-request"
REV = hashlib.sha256(b"WordOpenXML before formatting, including live changes").hexdigest()
RECOVERY = "WPS_TRANSACTION_RECOVERY_REQUIRED"


@pytest.fixture
def context(tmp_path):
    source, captured = tmp_path / "source.docx", tmp_path / "captured.docx"
    source.write_bytes(b"disk before save")
    captured.write_bytes(b"converted DOCX with unsaved edits")
    manager = DocumentTransactionManager(tmp_path / "logs")
    ref = {"request_id": REQ, "source_path": str(source), "generation": 5, "revision": REV}
    op = manager.prepare_native(snapshot_path=captured, **ref)
    return manager, op, ref, source, captured


def _finish(manager, op, outcome, save_called, verified=True):
    return manager.finish_native(op.operation_id, request_id=REQ, outcome=outcome,
                                 save_called=save_called, verified=verified)


def _journal(manager):
    return json.loads(manager.journal_path.read_text(encoding="utf-8"))


def test_native_snapshot_and_verified_save(context):
    m, op, ref, source, captured = context
    captured.unlink()  # The transport's input disappears after preparation.
    assert op.snapshot_path.read_bytes() == b"converted DOCX with unsaved edits"
    journal = _journal(m)
    assert (journal["state"], journal["transaction_mode"], journal["host_generation"],
            journal["document_revision"], journal["document_identity"]) == (
        "prepared", "native_in_place", 5, REV,
        hashlib.sha256(str(source).replace("/", "\\").lower().encode()).hexdigest())
    assert journal["snapshot_sha256"] != journal["original_source_sha256"]
    assert op.snapshot_path.parent == m.runtime_dir
    assert m.start_native_commit(op.operation_id, **ref) is op
    assert _journal(m)["state"] == "commit_started"
    with pytest.raises(DocumentTransactionError, match="INVALID_STATE"):
        m.start_native_commit(op.operation_id, **ref)
    assert source.read_bytes() == b"disk before save"
    source.write_bytes(b"saved only by fake WPS host")
    assert _finish(m, op, "committed", True) == "committed"
    assert not m.journal_path.exists() and not op.snapshot_path.exists()
    assert source.read_bytes() == b"saved only by fake WPS host"
    with pytest.raises(DocumentTransactionError, match="NOT_FOUND"):
        _finish(m, op, "committed", True)


def test_confirmed_in_memory_rollback_releases_all_modes_without_disk_restore(context):
    m, op, ref, source, captured = context
    with pytest.raises(DocumentTransactionError, match="WPS_FORMAT_BUSY"):
        prepare_historical_replacement(m, str(source), request_id="different")
    for legacy_action in (m.commit, m.rollback, m.finalize):
        with pytest.raises(DocumentTransactionError, match="NOT_FOUND"):
            legacy_action(op.operation_id, request_id=REQ)
    source.write_bytes(b"concurrent disk edits that must survive rollback")
    assert _finish(m, op, "rolled_back", False) == "rolled_back"
    assert not m.journal_path.exists() and op.snapshot_path.read_bytes() == captured.read_bytes()
    archived = m.runtime_dir / ("failed-" + op.operation_id) / "transaction-state.json"
    assert json.loads(archived.read_text(encoding="utf-8")) == op.journal_payload()
    assert source.read_bytes() == b"concurrent disk edits that must survive rollback"
    assert m.prepare_native(snapshot_path=captured, **ref).state == "prepared"


@pytest.mark.parametrize("key,value", [("request_id", "other"), ("generation", 6), ("revision", "e"*64),
                                       ("document_identity", "f"*64)])
def test_host_binding_mismatch_never_permits_save(context, key, value):
    m, op, ref, source, _ = context
    with pytest.raises(DocumentTransactionError, match="REQUEST_MISMATCH|DOCUMENT_CHANGED"):
        m.start_native_commit(op.operation_id, **dict(ref, **{key: value}))
    assert source.read_bytes() == b"disk before save" and _journal(m)["state"] == "prepared"


def test_external_disk_change_blocks_save_even_if_snapshot_is_valid(context):
    m, op, ref, source, _ = context
    source.write_bytes(b"external edit after this operation's snapshot")
    with pytest.raises(DocumentTransactionError, match="DOCUMENT_CHANGED"):
        m.start_native_commit(op.operation_id, **ref)
    assert _finish(m, op, "rolled_back", False) == "rolled_back"
    assert source.read_bytes() == b"external edit after this operation's snapshot"


def test_disk_change_during_engine_run_cannot_be_adopted_as_new_baseline(context):
    m, op, ref, source, captured = context
    _finish(m, op, "rolled_back", False)
    before_engine = hashlib.sha256(source.read_bytes()).hexdigest()
    source.write_bytes(b"external change while engine was processing the active snapshot")
    with pytest.raises(DocumentTransactionError, match="DOCUMENT_CHANGED"):
        m.prepare_native(snapshot_path=captured, expected_source_sha256=before_engine, **ref)
    assert not m.journal_path.exists() and list(m.runtime_dir.glob("native-snapshot-*")) == [op.snapshot_path]
    new_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    assert m.prepare_native(snapshot_path=captured, expected_source_sha256=new_sha, **ref).source_sha256 == new_sha


@pytest.mark.parametrize("started,outcome,save_called,verified", [
    (False, "committed", True, True), (False, "rolled_back", False, False),
    (False, "rolled_back", None, True), (True, "rolled_back", False, True),
    (True, "committed", True, False), (True, "committed", None, True),
])
def test_unverified_or_impossible_receipts_block_all_writes(context, started, outcome, save_called, verified):
    m, op, ref, source, captured = context
    if started:
        m.start_native_commit(op.operation_id, **ref)
    with pytest.raises(DocumentTransactionError, match=RECOVERY):
        _finish(m, op, outcome, save_called, verified)
    assert _journal(m)["state"] == "recovery_required"
    assert source.read_bytes() == b"disk before save" and op.snapshot_path.is_file()
    with pytest.raises(DocumentTransactionError, match=RECOVERY):
        prepare_historical_replacement(m, str(source), request_id="legacy")
    with pytest.raises(DocumentTransactionError, match=RECOVERY):
        m.prepare_native(snapshot_path=captured, **ref)


@pytest.mark.parametrize("state", ["prepared", "commit_started", "recovery_required"])
def test_restart_does_not_copy_over_or_replay_any_nonterminal_native_state(context, state):
    m, op, ref, source, _ = context
    if state != "prepared":
        m.start_native_commit(op.operation_id, **ref)
    if state == "recovery_required":
        assert _finish(m, op, "recovery_required", None) == state
    source.write_bytes(b"unknown save or newer live user change")
    before = m.journal_path.read_bytes()
    restarted = DocumentTransactionManager(m.log_dir)
    assert restarted.recovery_required_error == RECOVERY
    assert restarted.journal_path.read_bytes() == before and op.snapshot_path.is_file()
    assert source.read_bytes() == b"unknown save or newer live user change"


def test_host_loss_while_prepared_does_not_guess_no_live_writes(context):
    m, op, _, source, _ = context
    assert m.rollback_request_if_uncommitted("unrelated") == "not_found"
    assert m.rollback_request("unrelated") is False
    assert m.rollback_request_if_uncommitted(REQ) == "recovery_required"
    with pytest.raises(DocumentTransactionError, match=RECOVERY):
        m.rollback_request(REQ)
    assert _journal(m)["state"] == "recovery_required"
    assert source.read_bytes() == b"disk before save" and op.snapshot_path.is_file()


def test_failed_recovery_marker_retains_previous_durable_intent(context, monkeypatch):
    m, op, ref, source, _ = context
    m.start_native_commit(op.operation_id, **ref)
    def fail_marker(operation):
        raise DocumentTransactionError("WPS_TRANSACTION_JOURNAL_WRITE_FAILED")
    monkeypatch.setattr(m, "_write_journal", fail_marker)
    assert _finish(m, op, "recovery_required", None) == "recovery_required"
    assert _journal(m)["state"] == "commit_started" and op.snapshot_path.is_file()
    assert DocumentTransactionManager(m.log_dir).recovery_required_error == RECOVERY
    assert source.read_bytes() == b"disk before save"


def test_native_prepare_failure_releases_unpublished_slot_and_recovery_copy(context, monkeypatch):
    m, op, ref, source, captured = context
    _finish(m, op, "rolled_back", False)
    def fail_journal(operation):
        raise DocumentTransactionError("WPS_TRANSACTION_JOURNAL_WRITE_FAILED")
    with monkeypatch.context() as patch:
        patch.setattr(m, "_write_journal", fail_journal)
        with pytest.raises(DocumentTransactionError, match="JOURNAL_WRITE_FAILED"):
            m.prepare_native(snapshot_path=captured, **ref)
    assert not m.journal_path.exists() and list(m.runtime_dir.glob("native-snapshot-*")) == [op.snapshot_path]
    assert source.read_bytes() == b"disk before save"
    assert m.prepare_native(snapshot_path=captured, **ref).state == "prepared"


def test_commit_barrier_write_failure_does_not_permit_save(context, monkeypatch):
    m, op, ref, source, _ = context
    def fail_barrier(operation):
        raise DocumentTransactionError("WPS_TRANSACTION_JOURNAL_WRITE_FAILED")
    with monkeypatch.context() as patch:
        patch.setattr(m, "_write_journal", fail_barrier)
        with pytest.raises(DocumentTransactionError, match="JOURNAL_WRITE_FAILED"):
            m.start_native_commit(op.operation_id, **ref)
    assert op.state == "prepared" and _journal(m)["state"] == "prepared"
    assert source.read_bytes() == b"disk before save" and op.snapshot_path.is_file()
    assert _finish(m, op, "rolled_back", False) == "rolled_back"


def test_verified_save_without_durable_receipt_retains_snapshot(context, monkeypatch):
    m, op, ref, source, _ = context
    m.start_native_commit(op.operation_id, **ref)
    source.write_bytes(b"fake host save already happened")
    def fail_receipt(operation):
        raise DocumentTransactionError("WPS_TRANSACTION_JOURNAL_WRITE_FAILED")
    monkeypatch.setattr(m, "_write_journal", fail_receipt)
    with pytest.raises(DocumentTransactionError, match=RECOVERY):
        _finish(m, op, "committed", True)
    assert op.snapshot_path.is_file() and _journal(m)["state"] == "commit_started"
    assert DocumentTransactionManager(m.log_dir).recovery_required_error == RECOVERY
    assert source.read_bytes() == b"fake host save already happened"


def test_corrupt_recovery_snapshot_fails_closed(context):
    m, op, ref, source, _ = context
    op.snapshot_path.write_bytes(b"modified snapshot")
    with pytest.raises(DocumentTransactionError, match=RECOVERY):
        m.start_native_commit(op.operation_id, **ref)
    assert op.snapshot_path.read_bytes() == b"modified snapshot"
    assert _journal(m)["state"] == "recovery_required" and source.read_bytes() == b"disk before save"


@pytest.mark.parametrize("tamper", ["", "path", "receipt", "type"])
def test_terminal_cleanup_restart_never_trusts_external_path(context, monkeypatch, tamper):
    m, op, ref, source, _ = context
    m.start_native_commit(op.operation_id, **ref)
    source.write_bytes(b"confirmed save by WPS")
    def crash_before_cleanup(*args):
        raise OSError("mock interruption")
    monkeypatch.setattr(m, "_settle_native_receipt", crash_before_cleanup)
    with pytest.raises(DocumentTransactionError, match=RECOVERY):
        _finish(m, op, "committed", True)
    journal = _journal(m)
    assert journal["state"] == "committed" and op.snapshot_path.is_file()
    # A late "unknown" signal after verified receipt must not overwrite that durable evidence.
    assert _finish(m, op, "recovery_required", None) == "recovery_required"
    assert _journal(m)["state"] == "committed"
    if tamper == "path":
        journal.update(snapshot_path=str(source), snapshot_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
    elif tamper == "receipt":
        journal.pop("host_receipt")
    elif tamper == "type":
        journal["state"] = []
    if tamper:
        m.journal_path.write_text(json.dumps(journal), encoding="utf-8")
    restarted = DocumentTransactionManager(m.log_dir)
    assert restarted.recovery_required_error == (RECOVERY if tamper else "")
    assert m.journal_path.exists() is bool(tamper) and op.snapshot_path.exists() is bool(tamper)
    assert source.read_bytes() == b"confirmed save by WPS"


def test_native_live_apply_releases_receipt_without_saving(context):
    m, op, ref, source, captured = context
    assert _finish(m, op, "applied", False) == "applied"
    assert source.read_bytes() == b"disk before save"
    assert not m.journal_path.exists() and not op.snapshot_path.exists()
    for suffix in (".doc", ".wps"):
        legacy = source.with_suffix(suffix)
        legacy.write_bytes(b"existing legacy format")
        op = m.prepare_native(snapshot_path=captured, **dict(ref, source_path=str(legacy)))
        assert _finish(m, op, "applied", False) == "applied"
        assert legacy.read_bytes() == b"existing legacy format"


def _live(manager, source, snapshot, request_id):
    return manager.prepare_native(source, request_id=request_id, generation=1, live_only=True,
                                  revision=hashlib.sha256(snapshot.read_bytes()).hexdigest(), snapshot_path=snapshot)


def test_live_failure_archived_once_and_next_request_uses_new_unsaved_state(tmp_path):
    source, snapshot = tmp_path / "draft.docx", tmp_path / "live.docx"
    source.write_bytes(b"on disk")
    snapshot.write_bytes(b"first unsaved edit")
    manager = DocumentTransactionManager(tmp_path / "logs")
    first = _live(manager, source, snapshot, "first")
    assert manager.finish_native(first.operation_id, request_id="first", outcome="rolled_back",
                                 verified=True, save_called=False) == "rolled_back"
    receipt = manager.runtime_dir / ("failed-" + first.operation_id) / "transaction-state.json"
    assert json.loads(receipt.read_text(encoding="utf-8")) == first.journal_payload()
    snapshot.write_bytes(b"new unsaved edit")
    reopened = DocumentTransactionManager(manager.log_dir)
    second = _live(reopened, source, snapshot, "second")
    assert first.operation_id != second.operation_id and first.revision != second.revision
    assert second.snapshot_path.read_bytes() == b"new unsaved edit"
    assert first.snapshot_path.read_bytes() == b"first unsaved edit"
    assert source.read_bytes() == b"on disk"
    with pytest.raises(DocumentTransactionError, match="NOT_FOUND"):
        reopened.finish_native(first.operation_id, request_id="first", outcome="rolled_back",
                               verified=True, save_called=False)
    assert reopened.finish_native(second.operation_id, request_id="second", outcome="applied",
                                  verified=True, save_called=False) == "applied"
    assert receipt.exists() and not second.live_journal.exists()


@pytest.mark.parametrize("end", ["host_unknown", "disconnect", "shutdown", "crash", "finish"])
def test_live_ownership_ends_with_session_without_replaying_result(tmp_path, end):
    a, b, snapshot = (tmp_path / name for name in ("a.docx", "b.docx", "live.docx"))
    for item in (a, b, snapshot):
        item.write_bytes(b"fixture")
    m = DocumentTransactionManager(tmp_path / "logs")
    one = _live(m, a, snapshot, "one")
    with pytest.raises(DocumentTransactionError, match="BUSY"):
        _live(m, a, snapshot, "duplicate")
    two = _live(m, b, snapshot, "two")
    assert one.live_journal != two.live_journal
    with pytest.raises(DocumentTransactionError, match="NOT_FOUND"):
        m.finish_native(one.operation_id, request_id="two", outcome="rolled_back", verified=True, save_called=False)
    assert m.finish_native(two.operation_id, request_id="two", outcome="applied",
                           verified=True, save_called=False) == "applied"
    if end == "host_unknown":
        m.mark_native_host_unknown("one")
    elif end == "disconnect":
        assert m.rollback_request_if_uncommitted("one") == "archived"
    elif end == "shutdown":
        m.close_live_session()
    elif end == "crash":
        m = DocumentTransactionManager(m.log_dir, new_session=True)
    else:
        assert m.finish_native(one.operation_id, request_id="one", outcome="recovery_required",
                               save_called=False) == "recovery_required"
    archived = m.runtime_dir / ("failed-" + one.operation_id) / "transaction-state.json"
    assert json.loads(archived.read_bytes())["state"] == ("prepared" if end == "crash" else "recovery_required")
    assert not m.recovery_error and not one.live_journal.exists()
    assert one.snapshot_path.read_bytes() == b"fixture"
    snapshot.write_bytes(b"unsaved edits")
    fresh = _live(m, a, snapshot, "reopened")
    assert fresh.snapshot_path.read_bytes() == b"unsaved edits" and fresh.operation_id != one.operation_id
    with pytest.raises(DocumentTransactionError, match="NOT_FOUND"):
        m.finish_native(one.operation_id, request_id="one", outcome="rolled_back", verified=True, save_called=False)
    assert m.get_native(fresh.operation_id, "reopened") is fresh


@pytest.mark.parametrize("isolated", [False, True])
def test_archive_failure_preserves_backup_and_durable_receipt_for_restart(tmp_path, monkeypatch, isolated):
    source, snapshot = tmp_path / "a.docx", tmp_path / "live.docx"
    if isolated:
        folder = tmp_path / "local_recycle/test-runs/wps-native-background/run-abcd1234"
        folder.mkdir(parents=True)
        (folder / "result.json").touch()
        source = folder / "candidate.docx"
    source.write_bytes(b"disk")
    snapshot.write_bytes(b"original")
    m = DocumentTransactionManager(tmp_path / "logs")
    one = _live(m, source, snapshot, "one")
    with monkeypatch.context() as patch:
        def deny(*args):
            raise PermissionError("not writable")
        patch.setattr(type(one.live_journal), "rename", deny)
        with pytest.raises(DocumentTransactionError, match=RECOVERY):
            m.finish_native(one.operation_id, request_id="one", outcome="rolled_back",
                            verified=True, save_called=False)
    assert one.live_journal.exists() and one.snapshot_path.read_bytes() == b"original"
    restarted = DocumentTransactionManager(m.log_dir)
    assert not restarted.recovery_error and not one.live_journal.exists()
    expected = m.runtime_dir / "native-tests" if isolated else m.runtime_dir
    assert (expected / ("failed-" + one.operation_id) / "transaction-state.json").is_file()
    assert one.snapshot_path.read_bytes() == b"original"


@pytest.mark.parametrize("mode", ["clean", "restart", "strict_default", "test_copy", "legacy_save", "contradictory", "missing_integrity"])
def test_application_receipt_only_settles_negotiated_live_document(tmp_path, monkeypatch, mode):
    source, snapshot = tmp_path / "draft.docx", tmp_path / "snapshot.docx"
    if mode == "test_copy":
        folder = tmp_path / "local_recycle/test-runs/wps-native-background/run-abcd1234"
        folder.mkdir(parents=True)
        (folder / "result.json").touch()
        source = folder / "candidate.docx"
    source.write_bytes(b"disk")
    snapshot.write_bytes(b"unsaved")
    m = DocumentTransactionManager(tmp_path / "logs")
    op = m.prepare_native(source, request_id=REQ, generation=1, revision=REV, snapshot_path=snapshot,
                          live_only=mode != "legacy_save", allow_application_only=mode != "strict_default")
    assert op.application_only_allowed is (mode not in {"strict_default", "test_copy", "legacy_save"})
    receipt = dict(outcome="applied", save_called=False, format_verification="not_run",
                   transaction_integrity_verified=mode != "missing_integrity", verified=mode == "contradictory")
    if mode in {"clean", "restart"}:
        if mode == "restart":
            with monkeypatch.context() as patch:
                def lost_cleanup(*args):
                    raise PermissionError("restart before cleanup")
                patch.setattr(m, "_settle_native_receipt", lost_cleanup)
                with pytest.raises(DocumentTransactionError, match=RECOVERY):
                    m.finish_native(op.operation_id, request_id=REQ, **receipt)
            persisted = json.loads(op.live_journal.read_bytes())
            assert persisted["state"] == "applied"
            assert persisted["host_receipt"] == {"format_verification": "not_run", "transaction_integrity_verified": True,
                                                  "save_called": False}
            assert op.snapshot_path.exists()
            source.write_bytes(b"later user save")
            restarted = DocumentTransactionManager(m.log_dir, new_session=True)
            assert not restarted.recovery_error
            assert source.read_bytes() == b"later user save"
        else:
            assert m.finish_native(op.operation_id, request_id=REQ, **receipt) == "applied"
            assert op.journal_payload()["host_receipt"] == {"format_verification": "not_run", "transaction_integrity_verified": True,
                                                            "save_called": False}
            assert source.read_bytes() == b"disk"
        assert not op.snapshot_path.exists() and not op.live_journal.exists()
    else:
        with pytest.raises(DocumentTransactionError, match=RECOVERY):
            m.finish_native(op.operation_id, request_id=REQ, **receipt)
        assert source.read_bytes() == b"disk" and op.snapshot_path.exists()
        assert op.state == "recovery_required"


@pytest.mark.parametrize("legacy", [True, False])
def test_old_acceptance_copy_is_archived_without_blocking_new_work(tmp_path, legacy):
    root = tmp_path / "local_recycle"
    folder = root / "test-runs/wps-native-background/run-abcdefgh" if legacy else root / "wps-unified-live"
    folder.mkdir(parents=True)
    source = folder / ("candidate.docx" if legacy else "WPS-Native-Full-Acceptance.docx")
    source.write_bytes(b"disk")
    snapshot = tmp_path / "snapshot.docx"
    snapshot.write_bytes(b"unsaved")
    m = DocumentTransactionManager(tmp_path / "logs")
    op = m.prepare_native(source, request_id=REQ, generation=1, revision=REV,
                          snapshot_path=snapshot, live_only=not legacy)
    # Reproduce the previous version's persisted unknown record.
    op.state = "recovery_required"
    m._write_journal(op)
    original = op.live_journal or m.journal_path
    record = original.read_bytes()
    if legacy:
        (folder / "result.json").write_text("{}", encoding="utf-8")
    else:
        (folder / "serve_unified_acceptance.py").touch()
        (folder / "isolated-appdata").mkdir()
    for _ in range(2):
        m = DocumentTransactionManager(m.log_dir)
        assert not m.recovery_error and not original.exists()
        archived = m.runtime_dir / "native-tests" / ("failed-" + op.operation_id) / "transaction-state.json"
        assert archived.read_bytes() == record
        assert op.snapshot_path.read_bytes() == b"unsaved"
        assert source.read_bytes() == b"disk"
    snapshot.write_bytes(b"fresh edit")
    fresh = _live(m, source, snapshot, "same")
    assert fresh.snapshot_path.read_bytes() == b"fresh edit"
    ordinary = tmp_path / source.name
    ordinary.write_bytes(b"other document")
    other = _live(m, ordinary, snapshot, "other")
    assert other.live_journal.parent == m.runtime_dir


def test_new_test_copy_journal_snapshot_and_receipt_are_separate(tmp_path):
    folder = tmp_path / "local_recycle/test-runs/wps-native-background/run-abcd1234"
    folder.mkdir(parents=True)
    (folder / "result.json").touch()
    source, snapshot = folder / "candidate.docx", tmp_path / "snapshot.docx"
    source.write_bytes(b"disk")
    snapshot.write_bytes(b"unsaved")
    m = DocumentTransactionManager(tmp_path / "logs")
    op = _live(m, source, snapshot, REQ)
    assert op.live_journal.parent == op.snapshot_path.parent == m.runtime_dir / "native-tests"
    assert _finish(m, op, "rolled_back", False) == "rolled_back"
    assert (op.snapshot_path.parent / ("failed-" + op.operation_id) / "transaction-state.json").exists()
    assert _live(m, source, snapshot, "fresh").operation_id != op.operation_id


def test_failed_test_isolation_does_not_overwrite_another_guard(tmp_path):
    folder = tmp_path / "local_recycle/test-runs/wps-native-background/run-abcd1234"
    folder.mkdir(parents=True)
    (folder / "result.json").touch()
    source, snapshot = folder / "candidate.docx", tmp_path / "snapshot.docx"
    source.write_bytes(b"disk")
    snapshot.write_bytes(b"unsaved")
    m = DocumentTransactionManager(tmp_path / "logs")
    op = m.prepare_native(source, request_id=REQ, generation=1, revision=REV, snapshot_path=snapshot)
    m.mark_native_host_unknown(REQ)
    target = m._test_journal(source)
    target.parent.mkdir()
    target.write_bytes(b"existing")
    restarted = DocumentTransactionManager(m.log_dir)
    assert restarted.recovery_error == RECOVERY
    assert target.read_bytes() == b"existing" and m.journal_path.exists() and op.snapshot_path.exists()


@pytest.mark.parametrize("mode", ["verified_rollback", "unverified_rollback", "wrong_request"])
def test_application_only_transaction_keeps_existing_strict_rollback_contract(tmp_path, mode):
    source, snapshot = tmp_path / "source.docx", tmp_path / "snapshot.docx"
    source.write_bytes(b"original disk")
    snapshot.write_bytes(b"original live")
    manager = DocumentTransactionManager(tmp_path / "logs")
    op = manager.prepare_native(source, request_id=REQ, generation=1, revision=REV,
                                snapshot_path=snapshot, live_only=True, allow_application_only=True)
    assert op.application_only_allowed
    if mode == "verified_rollback":
        assert manager.finish_native(op.operation_id, request_id=REQ, outcome="rolled_back",
                                     save_called=False, verified=True) == "rolled_back"
        assert op.journal_payload()["host_receipt"] == {"verified": True, "save_called": False}
    else:
        with pytest.raises(DocumentTransactionError):
            manager.finish_native(op.operation_id, request_id="wrong-request" if mode == "wrong_request" else REQ,
                                  outcome="rolled_back", save_called=False, verified=mode == "wrong_request")
        assert op.snapshot_path.exists()
        assert op.state == ("prepared" if mode == "wrong_request" else "recovery_required")
    assert source.read_bytes() == b"original disk"
