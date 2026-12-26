"""Per-document live writing and the separate durable save transaction.

Only WPS can change, read back, roll back or save the live document. Control
retains its pre-write snapshot and durable intent; it never opens the source
for writing or treats the snapshot as a disk replacement.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
from time import monotonic
from typing import Optional
import uuid

from ..logging_adapter import log_event
from .models import DocumentTransactionError, sha256_file


_RECOVERY = "WPS_TRANSACTION_RECOVERY_REQUIRED"
_SHA256 = re.compile(r"[a-f0-9]{64}")
_FINAL = {"committed", "rolled_back", "applied"}
NATIVE_DOCUMENT_SUFFIXES = (".docx", ".doc", ".wps")


def _test_copy(source: Path) -> bool:
    """Recognize only the two generated acceptance workspaces, never a filename alone."""
    folder = source.parent
    if (source.stem == "candidate" and re.fullmatch(r"run-[a-z0-9_]{8}", folder.name)
            and folder.parent.parts[-3:] == ("local_recycle", "test-runs", "wps-native-background")):
        return (folder / "result.json").is_file()
    return (source.name == "WPS-Native-Full-Acceptance.docx"
            and folder.parts[-2:] == ("local_recycle", "wps-unified-live")
            and (folder / "serve_unified_acceptance.py").is_file()
            and (folder / "isolated-appdata").is_dir())


def _snapshot_path(runtime: Path, operation_id: str) -> Path:
    return runtime / ("native-snapshot-" + operation_id + ".docx")


def native_document_identity(source_path) -> str:
    """Match the WPS Host's normalized FullName identity without retaining it in logs."""
    return hashlib.sha256(str(source_path).replace("/", "\\").lower().encode("utf-8")).hexdigest()


def _binding(source_path, generation, revision, identity):
    if type(generation) is not int or generation < 1:
        raise DocumentTransactionError("WPS_HOST_GENERATION_INVALID")
    path = Path(source_path)
    if not path.is_absolute() or path.suffix.lower() not in NATIVE_DOCUMENT_SUFFIXES:
        raise DocumentTransactionError("INVALID_DOCX_INPUT")
    expected = native_document_identity(source_path)
    if ((identity is not None and identity != expected) or not isinstance(revision, str)
            or not _SHA256.fullmatch(revision)):
        raise DocumentTransactionError("DOCUMENT_CHANGED")
    return path.resolve(), generation, revision, expected


@dataclass
class NativeOperation:
    operation_id: str
    request_id: str
    source_path: Path
    generation: int
    revision: str
    document_identity: str
    source_sha256: str
    snapshot_path: Path
    snapshot_sha256: str
    state: str = "prepared"
    live_journal: Optional[Path] = None
    application_only_allowed: bool = False
    format_verification: Optional[str] = None
    transaction_mode = "native_in_place"

    def journal_payload(self):
        # No document content, bearer, raw COM handles or editable property plan.
        payload = {
            "version": 3, "transaction_mode": self.transaction_mode,
            "command": "apply", "state": self.state, "operation_id": self.operation_id,
            "request_id": self.request_id, "source_path": str(self.source_path),
            "host_generation": self.generation, "document_revision": self.revision,
            "document_identity": self.document_identity, "original_source_sha256": self.source_sha256,
            "snapshot_path": str(self.snapshot_path), "snapshot_sha256": self.snapshot_sha256,
        }
        if self.state == "applied" and self.format_verification == "not_run":
            payload["host_receipt"] = {"transaction_integrity_verified": True,
                                       "format_verification": "not_run", "save_called": False}
        elif self.state in _FINAL:
            payload["host_receipt"] = {"verified": True, "save_called": self.state == "committed"}
        return payload


def _log(level, event, message, operation=None, **fields):
    if operation is not None:
        fields.update(request_id=operation.request_id, operation_id_short=operation.operation_id[:12],
                      state=operation.state)
    log_event(level, "transaction", "transaction.native." + event, message, fields)


def _copy_snapshot(from_path: Path, to_path: Path) -> str:
    """Hash the bytes actually copied and flush the private file before publishing the journal."""
    digest = hashlib.sha256()
    def create_private(name, flags):
        return os.open(name, flags, 0o600)

    with from_path.open("rb") as src, open(to_path, "xb", opener=create_private) as dst:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            dst.write(chunk)
            digest.update(chunk)
        if not dst.tell():
            raise DocumentTransactionError("INVALID_DOCX_INPUT")
        dst.flush()
        os.fsync(dst.fileno())
    return digest.hexdigest()


class NativeTransactionLifecycle:
    """Methods of DocumentTransactionManager sharing its admission lock."""

    def _native_request(self, request_id):
        return self._live_native.get(request_id) or self._native_operation

    def _live_journal(self, source):
        return self.runtime_dir / ("native-active-" + native_document_identity(source) + ".json")

    def _test_journal(self, source):
        return self.runtime_dir / "native-tests" / self._live_journal(source).name

    def _check_markers(self, source, request_id):
        for marker in (self._live_journal(source), self._test_journal(source)):
            if marker.is_symlink() or marker.exists():
                _log("WARNING", "review.blocked", "当前文档仍有写入任务，未启动第二次写入",
                     request_id=request_id, stage="write_guard", error_code=_RECOVERY)
                raise DocumentTransactionError(_RECOVERY)

    def check_live_available(self, source, request_id):
        with self._lock:
            if (self._operations or self._preparing or request_id in self._live_native
                    or any(op.source_path == source for op in self._live_native.values())):
                raise DocumentTransactionError("WPS_FORMAT_BUSY")
            legacy = self._native_operation
            if ((legacy and (legacy.source_path == source or legacy.request_id == request_id))
                    or (self.recovery_required_error and self._legacy_native_source in (None, source))):
                code = self.recovery_required_error or "WPS_FORMAT_BUSY"
                _log("WARNING", "review.blocked", "当前文档仍有保存事务，已暂停写入",
                     request_id=request_id, stage="write_guard", error_code=code)
                raise DocumentTransactionError(code)
            self._check_markers(source, request_id)

    def _archive_session(self, journal, operation_id, state, reason):
        try:
            self._archive_marker(journal, operation_id)
        except OSError as exc:
            _log("ERROR", "review.blocked", "前台记录归档失败，保留原记录和备份，请检查目录权限",
                 operation_id_short=operation_id[:12], stage="recovery_archive",
                 error_type=type(exc).__name__, error_code=_RECOVERY)
            raise DocumentTransactionError(_RECOVERY) from exc
        _log("INFO", "session.archived", "前台排版已结束，原结果和备份已保留",
             operation_id_short=operation_id[:12], previous_state=state, reason=reason)

    def close_live_session(self):
        with self._lock:
            for op in list(self._live_native.values()):
                try:
                    self._native_recovery_required(op, "service_closed")
                except DocumentTransactionError:
                    # The archive failure was logged. Keep the marker for next startup.
                    continue

    def _claim_live(self, source, request_id):
        self.check_live_available(source, request_id)
        journal = self._live_journal(source)
        if _test_copy(source):
            journal = self._test_journal(source)
            try:
                self._ensure_test_directory(journal.parent)
            except OSError as exc:
                raise DocumentTransactionError("WPS_TRANSACTION_JOURNAL_WRITE_FAILED") from exc
        self._preparing = True
        return journal

    def _ensure_test_directory(self, directory):
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.resolve() != self.runtime_dir.resolve() / "native-tests":
            raise OSError("unexpected test directory")

    @staticmethod
    def _archive_marker(journal, operation_id):
        archive = journal.parent / ("failed-" + operation_id)
        archive.mkdir(mode=0o700)
        try:
            journal.rename(archive / "transaction-state.json")
        except OSError:
            archive.rmdir()
            raise

    def _archive_rollback(self, journal, operation_id, request_id):
        # Keep the snapshot at its original private path. Moving just the
        # verified receipt atomically removes the active marker.
        started = monotonic()
        fields = dict(request_id=request_id, operation_id_short=operation_id[:12],
                      previous_state="rolled_back", stage="recovery_archive")
        _log("INFO", "review.pending", "已确认未写入或撤销成功，开始归档本次记录并保留原始备份",
             duration_ms=round((monotonic() - started) * 1000, 2), **fields)
        try:
            self._archive_marker(journal, operation_id)
        except OSError as exc:
            _log("ERROR", "review.blocked", "归档失败，保留已核验的事务记录及备份，请检查目录权限",
                 error_type=type(exc).__name__, error_code=_RECOVERY,
                 duration_ms=round((monotonic() - started) * 1000, 2), **fields)
            raise
        _log("INFO", "review.completed", "已归档本次回滚记录，原始备份保留在原处",
             duration_ms=round((monotonic() - started) * 1000, 2), **fields)

    def prepare_native(self, source_path, *, request_id, generation, revision, snapshot_path,
                       document_identity=None, expected_source_sha256=None, live_only=False,
                       allow_application_only=False) -> NativeOperation:
        if not isinstance(request_id, str) or not request_id or len(request_id) > 160:
            raise DocumentTransactionError("WPS_TRANSACTION_REQUEST_REQUIRED")
        source, generation, revision, identity = _binding(source_path, generation, revision, document_identity)
        snapshot = Path(snapshot_path)
        if not source.is_file() or not snapshot.is_file() or source.samefile(snapshot):
            raise DocumentTransactionError("INVALID_DOCX_INPUT")
        with self._lock:
            journal = None
            if live_only:
                journal = self._claim_live(source, request_id)
            else:
                self._claim_prepare(request_id, source)
            operation_id = uuid.uuid4().hex
            durable = _snapshot_path(journal.parent if journal else self.runtime_dir, operation_id)
            stage = "source_hash"
            copied = False
            try:
                original_sha = sha256_file(source)
                # The engine can run for some time. Never adopt a later external save
                # as the baseline for this earlier WPS snapshot.
                if expected_source_sha256 is not None and original_sha != expected_source_sha256:
                    raise DocumentTransactionError("DOCUMENT_CHANGED")
                stage = "snapshot_copy"
                if durable.exists() or durable.is_symlink():
                    raise DocumentTransactionError("WPS_TRANSACTION_PATH_COLLISION")
                try:
                    snapshot_sha = _copy_snapshot(snapshot, durable)
                except FileExistsError as exc:
                    raise DocumentTransactionError("WPS_TRANSACTION_PATH_COLLISION") from exc
                except (OSError, DocumentTransactionError):
                    # A partial private file is ours; no transaction was published.
                    copied = durable.is_file()
                    raise
                copied = True
                operation = NativeOperation(operation_id, request_id, source, generation, revision,
                                            identity, original_sha, durable, snapshot_sha, live_journal=journal,
                                            application_only_allowed=(allow_application_only is True
                                                                      and live_only and not _test_copy(source)))
                stage = "journal_write"
                self._write_journal(operation)
                if live_only:
                    self._live_native[request_id] = operation
                else:
                    self._native_operation = operation
            except (OSError, DocumentTransactionError) as exc:
                if copied:
                    try:
                        durable.unlink(missing_ok=True)
                    except OSError as cleanup_error:
                        _log("WARNING", "snapshot.cleanup.failed", "未发布的原位快照清理失败，请检查本机临时目录权限",
                             request_id=request_id, stage=stage, error_type=type(cleanup_error).__name__)
                stages = {"source_hash": "WPS_TRANSACTION_SOURCE_HASH_FAILED",
                          "snapshot_copy": "WPS_TRANSACTION_BACKUP_FAILED",
                          "journal_write": "WPS_TRANSACTION_JOURNAL_WRITE_FAILED"}
                code = getattr(exc, "code", stages[stage])
                _log("ERROR", "prepare.failed", "原位事务准备失败，未向宿主授权写入",
                     request_id=request_id, stage=stage, error_type=type(exc).__name__, error_code=code)
                if isinstance(exc, DocumentTransactionError):
                    raise
                raise DocumentTransactionError(code) from exc
            finally:
                self._release_prepare()
            _log("INFO", "prepare.completed", "已保留当前文档的排版前快照，尚未保存原文件", operation)
            return operation

    def get_native(self, operation_id, request_id) -> NativeOperation:
        with self._lock:
            operation = self._native_request(request_id)
            if operation is None or operation.operation_id != operation_id:
                raise DocumentTransactionError("WPS_TRANSACTION_NOT_FOUND")
            if operation.request_id != request_id:
                raise DocumentTransactionError("WPS_TRANSACTION_REQUEST_MISMATCH")
            return operation

    def mark_native_host_unknown(self, request_id):
        """Record a lost finish exchange observed on the independent Host state route."""
        with self._lock:
            operation = self._native_request(request_id)
            if operation is not None and operation.request_id == request_id:
                self._native_recovery_required(operation, "host_terminal_unknown")

    def _native_recovery_required(self, operation, reason):
        """Preserve the outcome. Only foreground tasks end with their session."""
        if operation.live_journal:
            self._unresolved_live.add(operation.live_journal)
        else:
            self.recovery_required_error = _RECOVERY
            self._legacy_native_source = operation.source_path
        if operation.state in _FINAL:
            # The live receipt is already proven. Only its private metadata cleanup failed.
            # A late failure/duplicate from Host must not erase that stronger durable evidence.
            return "recovery_required"
        if operation.state != "recovery_required":
            prior = operation.state
            operation.state = "recovery_required"
            try:
                self._write_journal(operation)
            except DocumentTransactionError as exc:
                _log("ERROR", "recovery.marker.failed", "未能更新恢复标记，保留原事务记录及快照，禁止重放",
                     operation, previous_state=prior, error_type=type(exc).__name__, error_code=exc.code)
        _log("ERROR", "recovery.required", "本次原位排版结果未确认，已保留快照，不自动重放",
             operation, stage=reason, error_code=_RECOVERY)
        if operation.live_journal and reason in {
            "host_outcome_unknown", "host_terminal_unknown", "host_disconnected",
            "service_closed", "request_rollback_unverified",
        }:
            self._archive_session(operation.live_journal, operation.operation_id, operation.state, reason)
            self._live_native.pop(operation.request_id)
            self._unresolved_live.discard(operation.live_journal)
        return "recovery_required"

    def start_native_commit(self, operation_id, *, request_id, source_path, generation, revision,
                            document_identity=None) -> NativeOperation:
        with self._lock:
            operation = self.get_native(operation_id, request_id)
            if self.recovery_required_error:
                raise DocumentTransactionError(_RECOVERY)
            if operation.live_journal or operation.state != "prepared" or operation.source_path.suffix.lower() != ".docx":
                raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
            if _binding(source_path, generation, revision, document_identity) != (
                    operation.source_path, operation.generation, operation.revision, operation.document_identity):
                raise DocumentTransactionError("DOCUMENT_CHANGED")
            try:
                if sha256_file(operation.snapshot_path) != operation.snapshot_sha256:
                    raise DocumentTransactionError(_RECOVERY)
                if sha256_file(operation.source_path) != operation.source_sha256:
                    raise DocumentTransactionError("DOCUMENT_CHANGED")
            except (OSError, DocumentTransactionError) as exc:
                if getattr(exc, "code", None) == "DOCUMENT_CHANGED":
                    _log("WARNING", "source.changed", "源文件已在磁盘上改变，本次排版不允许保存", operation)
                    raise
                self._native_recovery_required(operation, "snapshot_or_source_verification")
                raise DocumentTransactionError(_RECOVERY) from exc
            operation.state = "commit_started"
            try:
                self._write_journal(operation)
            except DocumentTransactionError:
                operation.state = "prepared"
                raise
            _log("INFO", "save.authorized", "保存意图已落盘，允许当前宿主调用一次原位保存", operation)
            return operation

    def finish_native(self, operation_id, *, request_id, outcome, save_called: Optional[bool] = None,
                      verified=False, format_verification=None, transaction_integrity_verified=False):
        """Settle once, only on an authenticated, current Host's positive evidence."""
        with self._lock:
            operation = self.get_native(operation_id, request_id)
            if outcome == "recovery_required":
                return self._native_recovery_required(operation, "host_outcome_unknown")
            if self.recovery_required_error and not operation.live_journal:
                raise DocumentTransactionError(_RECOVERY)
            if not isinstance(outcome, str) or outcome not in _FINAL:
                raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
            application_only = (format_verification == "not_run" and transaction_integrity_verified is True
                                and verified is False and operation.application_only_allowed
                                and operation.live_journal is not None and outcome == "applied"
                                and operation.state == "prepared" and save_called is False)
            complete_verified = (format_verification is None and transaction_integrity_verified is False
                                 and verified is True and (
                (outcome == "committed" and operation.state == "commit_started" and save_called is True)
                or (outcome in {"rolled_back", "applied"} and operation.state == "prepared" and save_called is False)
                or (outcome == "rolled_back" and operation.live_journal and
                    operation.state == "recovery_required" and save_called is False)
            ))
            if not (application_only or complete_verified):
                self._native_recovery_required(operation, "unverified_host_receipt")
                raise DocumentTransactionError(_RECOVERY)
            prior = operation.state
            operation.state = outcome
            if application_only:
                operation.format_verification = "not_run"
            try:
                # Persist the positive receipt before dropping its pre-write recovery material.
                self._write_journal(operation)
            except DocumentTransactionError as exc:
                operation.state = prior
                operation.format_verification = None
                self._native_recovery_required(operation, "receipt_write")
                raise DocumentTransactionError(_RECOVERY) from exc
            try:
                self._settle_native_receipt(operation.journal_payload(), operation.live_journal or self.journal_path)
            except (OSError, DocumentTransactionError) as exc:
                self._native_recovery_required(operation, "receipt_cleanup")
                _log("ERROR", "receipt.cleanup.failed", "已确认宿主结果，但本机快照清理失败，保留事务记录",
                     operation, error_type=type(exc).__name__, error_code=_RECOVERY)
                raise DocumentTransactionError(_RECOVERY) from exc
            if operation.live_journal:
                self._live_native.pop(request_id)
                self._unresolved_live.discard(operation.live_journal)
            else:
                self._native_operation = None
            _log("INFO", "receipt.completed", "已确认原位保存并清理事务记录" if outcome == "committed"
                 else "已确认当前文档原位排版完成（格式未逐项回读），未调用保存" if application_only
                 else "已确认当前文档原位排版完成，未调用保存" if outcome == "applied"
                 else "已确认未调用保存且无需恢复属性或已全部回滚，已归档事务记录", operation,
                 **({"format_verification": "not_run", "transaction_integrity_verified": True} if application_only else {}))
            return outcome

    def _settle_native_receipt(self, payload, journal):
        if payload["state"] == "rolled_back":
            self._archive_rollback(journal, payload["operation_id"], payload["request_id"])
            return
        snapshot = Path(payload["snapshot_path"])
        # Only a generated, verified private file is eligible for deletion, never source_path.
        if snapshot.is_symlink():
            raise DocumentTransactionError(_RECOVERY)
        if snapshot.exists():
            if sha256_file(snapshot) != payload["snapshot_sha256"]:
                raise DocumentTransactionError(_RECOVERY)
            snapshot.unlink()
        if journal == self.journal_path:
            self._clear_journal()
        else:
            journal.unlink()

    def _isolate_test_record(self, payload, journal):
        """Move legacy test evidence to its private directory before archival."""
        source = Path(payload["source_path"])
        target = self._test_journal(source)
        fields = dict(stage="restart", state=payload["state"], operation_id_short=payload["operation_id"][:12])
        try:
            self._ensure_test_directory(target.parent)
            if journal.is_symlink() or source.resolve() != source or not Path(payload["snapshot_path"]).is_file():
                raise OSError("unverified test transaction")
            # Publish the new guard before removing the old one, with no overwrite.
            if not target.is_symlink() and target.exists() and target.samefile(journal):
                pass  # Interrupted after the link was published.
            else:
                os.link(journal, target)
            journal.unlink()
        except OSError as exc:
            _log("ERROR", "test.isolation.failed", "测试记录隔离失败，保留写入保护，请检查备份和目录权限",
                 error_code=_RECOVERY, error_type=type(exc).__name__, **fields)
            raise DocumentTransactionError(_RECOVERY) from exc
        _log("INFO", "test.isolated", "已隔离测试副本记录，保留原备份和原始结果", **fields)

    def _recover_native_journal(self, payload, journal=None, *, new_session=False):
        """Never guess what happened from the on-disk document (it may have unsaved live edits)."""
        if not isinstance(payload, dict):
            raise DocumentTransactionError(_RECOVERY)
        state = payload.get("state")
        # A crash after a durable, positive terminal receipt only permits finishing metadata cleanup.
        operation_id = payload.get("operation_id")
        source_name = payload.get("source_path")
        receipt = payload.get("host_receipt")
        if (payload.get("version") != 3 or payload.get("command") != "apply"
                or not isinstance(operation_id, str) or not re.fullmatch(r"[a-f0-9]{32}", operation_id)
                or not isinstance(source_name, str) or not Path(source_name).is_absolute()
                or Path(source_name).suffix.lower() not in NATIVE_DOCUMENT_SUFFIXES
                or not isinstance(payload.get("request_id"), str) or not payload["request_id"]
                or type(payload.get("host_generation")) is not int or payload["host_generation"] < 1
                or any(not isinstance(payload.get(key), str) or not _SHA256.fullmatch(payload[key])
                       for key in ("document_identity", "document_revision", "original_source_sha256", "snapshot_sha256"))
                or payload.get("transaction_mode") != "native_in_place"):
            raise DocumentTransactionError(_RECOVERY)
        safe_snapshot = _snapshot_path(journal.parent if journal else self.runtime_dir, operation_id)
        # Previously isolated test records keep their backup at its original location.
        if journal and journal.parent != self.runtime_dir and state == "recovery_required":
            if payload.get("snapshot_path") == str(_snapshot_path(self.runtime_dir, operation_id)):
                safe_snapshot = _snapshot_path(self.runtime_dir, operation_id)
        if payload.get("snapshot_path") != str(safe_snapshot) or Path(source_name) == safe_snapshot:
            raise DocumentTransactionError(_RECOVERY)
        source = Path(source_name)
        if journal and journal not in (self._live_journal(source), self._test_journal(source)):
            raise DocumentTransactionError(_RECOVERY)
        if not isinstance(state, str) or state not in _FINAL:
            if (state == "recovery_required" and _test_copy(source)
                    and journal != self._test_journal(source)
                    and payload["document_identity"] == native_document_identity(source)):
                self._isolate_test_record(payload, journal or self.journal_path)
                return
            if journal and (state == "recovery_required" or (state == "prepared" and new_session)):
                self._archive_session(journal, operation_id, state, "session_restart")
                return
            if not journal and state in ("prepared", "commit_started", "recovery_required"):
                self._legacy_native_source = Path(source_name)
            if state == "recovery_required":
                self.recovery_required_error = _RECOVERY
                _log("INFO", "restart.protected", "保留未核实文档的写入保护和备份，不重放旧任务",
                     stage="restart", operation_id_short=operation_id[:12], state=state)
                return
            _log("ERROR", "restart.blocked", "原位事务结果未知，保留该文档的写入保护和备份，不执行重放",
                 stage="restart", operation_id_short=operation_id[:12], error_code=_RECOVERY)
            raise DocumentTransactionError(_RECOVERY)
        legacy_receipt = (isinstance(receipt, dict) and receipt.get("verified") is True
                          and "format_verification" not in receipt
                          and receipt.get("save_called") is (state == "committed"))
        application_receipt = (state == "applied" and journal is not None and not _test_copy(source)
                               and isinstance(receipt, dict) and "verified" not in receipt
                               and receipt.get("format_verification") == "not_run"
                               and receipt.get("transaction_integrity_verified") is True
                               and receipt.get("save_called") is False)
        if not (legacy_receipt or application_receipt):
            raise DocumentTransactionError(_RECOVERY)
        try:
            self._settle_native_receipt(payload, journal or self.journal_path)
        except (OSError, DocumentTransactionError) as exc:
            _log("ERROR", "restart.cleanup.failed", "清理已确认原位事务失败，保留现场等待核实",
                 stage="restart", error_code=_RECOVERY, error_type=type(exc).__name__)
            raise DocumentTransactionError(_RECOVERY) from exc
        _log("INFO", "restart.cleanup.completed", "已核对终态并清理本机事务记录，未修改原文件",
             state=state, operation_id_short=operation_id[:12])
