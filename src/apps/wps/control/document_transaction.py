"""WPS document transaction owner (native in-place or explicit compatibility modes).

The formatting engine renders to a temporary DOCX while WPS keeps the source open. Only
after WPS closes the document does this module replace the source. A backup is
kept until WPS confirms that the formatted file reopened successfully. A small
local journal lets a restarted Control Server recover an interrupted replace.
Native mode instead journals the Host's save intent and keeps a pre-write
snapshot; Control never replaces the active document in that mode.
"""

from __future__ import annotations

import sys

import json
import os
from pathlib import Path
import shutil
import threading
from tempfile import NamedTemporaryFile
from typing import Callable, Dict, Optional, Union
import uuid

from apps.paper import PaperService

from .add_letterhead import LetterheadCommandError, add_letterhead_to_document
from .format_current_document import FormatResult
from .logging_adapter import (
    document_log_context,
    file_identity,
    log_event,
    log_failure_diagnostics,
)
from docxtool.document.diagnostics.logging import failure_diagnostic_logged
from .transactions.models import DocumentTransactionError, FormatOperation, sha256_file
from .transactions.native import NativeOperation, NativeTransactionLifecycle
from .transactions.journal_validation import file_state, journal_hash, validated_journal_paths
from .transactions.recovery import recover_stale_transaction, recover_stale_upgrade


def _error_code(error: Exception, default: str) -> str:
    code = getattr(error, "code", "")
    if isinstance(code, str) and code:
        return code
    value = str(error).strip()
    if value and value.upper() == value and len(value) <= 100:
        return value
    return default


def _cleanup_temporary_file(
    path: Path,
    *,
    operation_id: str,
    request_id: str,
    stage: str,
) -> None:
    """Remove a temporary artifact without replacing the primary operation result."""
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        fields = {
            "operation_id_short": operation_id[:12],
            "request_id": request_id,
            "stage": stage,
            "error_type": type(exc).__name__,
        }
        log_failure_diagnostics(
            "transaction",
            "transaction.temporary.cleanup.failed",
            exc,
            fields,
        )
        log_event(
            "WARNING",
            "transaction",
            "transaction.temporary.cleanup.failed",
            "WPS 临时文件清理失败，原操作结果保持不变",
            fields,
        )


def _log_transaction_hash_failure(
    error: OSError,
    *,
    operation_id: str,
    request_id: str,
    stage: str,
    event: str,
    message: str,
    error_code: str,
) -> None:
    fields = {
        "operation_id_short": operation_id[:12],
        "request_id": request_id,
        "stage": stage,
        "error_type": type(error).__name__,
        "error_code": error_code,
    }
    log_failure_diagnostics("transaction", event, error, fields)
    log_event("ERROR", "transaction", event, message, fields)


def _hash_temporary_file(
    path: Path,
    *,
    operation_id: str,
    request_id: str,
    stage: str,
    event: str,
    message: str,
) -> str:
    try:
        return sha256_file(path)
    except OSError as exc:
        _log_transaction_hash_failure(
            exc,
            operation_id=operation_id,
            request_id=request_id,
            stage=stage,
            event=event,
            message=message,
            error_code="WPS_TRANSACTION_OUTPUT_HASH_FAILED",
        )
        _cleanup_temporary_file(
            path,
            operation_id=operation_id,
            request_id=request_id,
            stage=f"{stage}_cleanup",
        )
        raise DocumentTransactionError("WPS_TRANSACTION_OUTPUT_HASH_FAILED") from exc


def _verify_source_unchanged(
    source: Path,
    expected_hash: str,
    temporary_path: Path,
    *,
    operation_id: str,
    request_id: str,
    stage: str,
    failure_event: str,
    changed_event: str,
) -> None:
    try:
        current_hash = sha256_file(source)
    except OSError as exc:
        _log_transaction_hash_failure(
            exc,
            operation_id=operation_id,
            request_id=request_id,
            stage=stage,
            event=failure_event,
            message="排版临时文档生成期间源文件状态复核失败",
            error_code="WPS_TRANSACTION_SOURCE_HASH_FAILED",
        )
        _cleanup_temporary_file(
            temporary_path,
            operation_id=operation_id,
            request_id=request_id,
            stage=f"{stage}_cleanup",
        )
        raise DocumentTransactionError("WPS_TRANSACTION_SOURCE_HASH_FAILED") from exc
    if current_hash != expected_hash:
        log_event(
            "ERROR",
            "transaction",
            changed_event,
            "生成临时文档期间源文件发生变化",
            {
                "operation_id_short": operation_id[:12],
                "request_id": request_id,
                "stage": stage,
                "error_code": "DOCUMENT_CHANGED",
            },
        )
        _cleanup_temporary_file(
            temporary_path,
            operation_id=operation_id,
            request_id=request_id,
            stage=f"{stage}_cleanup",
        )
        raise DocumentTransactionError("DOCUMENT_CHANGED")


class DocumentTransactionManager(NativeTransactionLifecycle):
    """Serialize admission and isolate live Ribbon transactions by document."""

    def __init__(
        self, log_dir: Path, recognition_relay=None, *, new_session=False,
        paper_service_provider: Callable[[], PaperService] = PaperService,
    ) -> None:
        self.log_dir = Path(log_dir)
        self._paper_service_provider = paper_service_provider
        self.recognition_relay = recognition_relay
        self.runtime_dir = self.log_dir.parent / "runtime"
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.journal_path = self.runtime_dir / "transaction-state.json"
        self._operations: Dict[str, FormatOperation] = {}
        self._native_operation: Optional[NativeOperation] = None
        self._live_native: Dict[str, NativeOperation] = {}
        self._unresolved_live = set()
        self._legacy_native_source = None
        self._preparing = False
        self._lock = threading.RLock()
        self.recovery_required_error = ""
        try:
            self._recover_stale_transaction()
        except DocumentTransactionError as exc:
            # Keep the journal and any backup files intact, but do not make a
            # single ambiguous document transaction prevent the Control Server
            # from starting. New mutations remain fail-closed in _claim_prepare.
            self.recovery_required_error = exc.code
        self._recover_live_records(self.runtime_dir, isolated=False, new_session=new_session)
        tests = self.runtime_dir / "native-tests"
        if tests.is_dir() and tests.resolve() == self.runtime_dir.resolve() / "native-tests":
            self._recover_live_records(tests, isolated=True, new_session=new_session)

    def _recover_live_records(self, directory: Path, *, isolated: bool, new_session: bool) -> None:
        for journal in directory.glob("native-active-*.json"):
            try:
                if journal.is_symlink():
                    raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
                payload = json.loads(journal.read_text(encoding="utf-8"))
                self._recover_native_journal(payload, journal, new_session=new_session)
            except (OSError, ValueError, DocumentTransactionError) as exc:
                if not isolated:
                    self._unresolved_live.add(journal)
                log_event("WARNING", "transaction", "transaction.native.review.blocked",
                          "原位记录暂不能结清，保留对应文档的写入保护",
                          {"stage": "restart", "error_type": type(exc).__name__})

    @property
    def recovery_error(self):
        return self.recovery_required_error or ("WPS_TRANSACTION_RECOVERY_REQUIRED" if self._unresolved_live else "")

    def _write_journal(self, operation: Union[FormatOperation, NativeOperation]) -> None:
        native = isinstance(operation, NativeOperation)
        payload = operation.journal_payload() if native else {
            "version": 2,
            "operation_id": operation.operation_id,
            "command": operation.command,
            "state": operation.state,
            "transaction_mode": operation.transaction_mode,
            "source_path": str(operation.source_path),
            "target_path": str(operation.target_path),
            "conversion_path": (
                str(operation.conversion_path) if operation.conversion_path else None
            ),
            "temporary_path": str(operation.temporary_path),
            "backup_path": str(operation.backup_path),
            "original_source_sha256": operation.source_sha256,
            "conversion_sha256": operation.conversion_sha256,
            "temporary_sha256": operation.temporary_sha256,
            "backup_sha256": operation.backup_sha256,
            "formatted_source_sha256": operation.formatted_source_sha256,
        }
        temporary = None if native else self.journal_path.with_suffix(".tmp")
        log_event("DEBUG", "transaction", "transaction.journal.write.start", "开始写入 WPS 事务日志", {"operation_id_short": operation.operation_id[:12], "request_id": operation.request_id, "state": operation.state})
        try:
            if native:
                with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.runtime_dir,
                                        prefix=".native-journal-", delete=False) as stream:
                    temporary = Path(stream.name)
                    json.dump(payload, stream, ensure_ascii=False)
                    stream.flush()
                    os.fsync(stream.fileno())
            else:
                temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            target = operation.live_journal if native and operation.live_journal else self.journal_path
            if native and operation.live_journal and operation.state == "prepared":
                # Publish a complete marker only if no other Control claimed this document.
                os.link(temporary, target)
                _cleanup_temporary_file(temporary, operation_id=operation.operation_id,
                                        request_id=operation.request_id, stage="journal_write")
            else:
                os.replace(temporary, target)
        except OSError:
            if temporary is not None:
                _cleanup_temporary_file(
                    temporary,
                    operation_id=operation.operation_id,
                    request_id=operation.request_id,
                    stage="journal_write",
                )
            log_event("ERROR", "transaction", "transaction.journal.write.failed", "WPS 事务日志写入失败", {"operation_id_short": operation.operation_id[:12], "request_id": operation.request_id, "stage": "journal_write", "state": operation.state, "error_type": "OSError", "error_code": "WPS_TRANSACTION_JOURNAL_WRITE_FAILED"})
            raise DocumentTransactionError("WPS_TRANSACTION_JOURNAL_WRITE_FAILED")
        log_event("DEBUG", "transaction", "transaction.journal.write.completed", "WPS 事务日志写入完成", {"operation_id_short": operation.operation_id[:12], "request_id": operation.request_id, "state": operation.state})

    def _clear_journal(self) -> None:
        self.journal_path.unlink(missing_ok=True)
        self.journal_path.with_suffix(".tmp").unlink(missing_ok=True)

    @staticmethod
    def _validated_journal_paths(payload: dict) -> tuple[str, str, str, Path, Path, Optional[Path], Path, Path]:
        """Compatibility facade for immutable journal coordinate validation."""
        return validated_journal_paths(payload)


    @staticmethod
    def _journal_hash(payload: dict, name: str, *, optional: bool = False) -> Optional[str]:
        return journal_hash(payload, name, optional=optional)


    @staticmethod
    def _file_state(path: Path, original: str, formatted: str) -> str:
        # Preserve transaction-module hash monkeypatch hooks for fault injection.
        return file_state(path, original, formatted, sha256_file)


    @staticmethod
    def _raise_recovery_error(
        event: str,
        message: str,
        stage: str,
        code: str,
        error: Exception,
    ) -> None:
        fields = {
            "stage": stage,
            "error_type": type(error).__name__,
            "error_code": code,
        }
        log_event("ERROR", "transaction", event, message, fields)
        log_event(
            "ERROR",
            "transaction",
            "transaction.recovery.failed",
            "WPS 排版事务恢复失败",
            fields,
        )
        raise DocumentTransactionError(code) from error

    def _recover_stale_upgrade(
        self,
        *,
        state: str,
        source: Path,
        target: Path,
        conversion: Path,
        temporary: Path,
        backup: Path,
        original_hash: str,
        conversion_hash: Optional[str],
        temporary_hash: Optional[str],
    ) -> None:
        """Compatibility facade: recovery state remains on this manager."""
        recover_stale_upgrade(
            self, state=state, source=source, target=target,
            conversion=conversion, temporary=temporary, backup=backup,
            original_hash=original_hash, conversion_hash=conversion_hash,
            temporary_hash=temporary_hash, compat=sys.modules[__name__],
        )


    def _recover_stale_transaction(self) -> None:
        """Compatibility facade; recovery policy is in transactions/recovery.py."""
        recover_stale_transaction(self, sys.modules[__name__])


    def _claim_prepare(self, request_id: str, source: Optional[Path] = None) -> None:
        with self._lock:
            if source is not None:
                self._check_markers(source, request_id)
            if self._unresolved_live:
                raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
            if self._live_native:
                raise DocumentTransactionError("WPS_FORMAT_BUSY")
            if self.recovery_required_error:
                log_event(
                    "ERROR", "transaction", "prepare.rejected.recovery_required",
                    "存在需要人工确认的旧 WPS 排版事务，拒绝开始新的写入事务",
                    {
                        "request_id": request_id,
                        "error_code": self.recovery_required_error,
                    },
                )
                raise DocumentTransactionError(self.recovery_required_error)
            if self._preparing or self._operations or self._native_operation is not None:
                log_event(
                    "WARNING", "transaction", "prepare.rejected.busy",
                    "已有 WPS 排版事务正在执行",
                    {"request_id": request_id, "error_code": "WPS_FORMAT_BUSY"},
                )
                error = DocumentTransactionError("WPS_FORMAT_BUSY")
                error.observed_transaction_state = (
                    "preparing" if self._preparing else self._native_operation.state
                    if self._native_operation is not None else next(iter(self._operations.values())).state
                )
                raise error
            self._preparing = True

    def _release_prepare(self) -> None:
        with self._lock:
            self._preparing = False

    def _prepare_document(
        self,
        source_path: str,
        renderer: Callable[[Path, Path, str, dict], object],
        *,
        command: str,
        request_id: str = "",
        host_snapshot: Optional[dict] = None,
        selected_host_paragraph_indexes: Optional[list[int]] = None,
    ) -> FormatOperation:
        """Prepare one replace-mode document through an explicit renderer."""
        if command not in {"apply", "paper_apply"}:
            raise DocumentTransactionError("WPS_TRANSACTION_COMMAND_INVALID")
        source = Path(source_path).expanduser().resolve()
        if source.suffix.lower() != ".docx" or not source.is_file():
            log_event(
                "ERROR", "transaction", "prepare.input.invalid",
                "WPS 排版事务源文件无效",
                {"request_id": request_id, "error_code": "INVALID_DOCX_INPUT"},
            )
            raise DocumentTransactionError("INVALID_DOCX_INPUT")
        self._claim_prepare(request_id, source)
        operation_id = uuid.uuid4().hex
        temporary = source.with_name(
            f".{source.stem}.docxtool-{operation_id[:12]}.docx"
        )
        backup = source.with_name(
            f".{source.stem}.docxtool-backup-{operation_id[:12]}.docx"
        )
        try:
            if temporary.exists() or backup.exists():
                log_event(
                    "ERROR", "transaction", "prepare.path_collision",
                    "WPS 排版事务临时路径已存在",
                    {
                        "operation_id_short": operation_id[:12],
                        "request_id": request_id,
                        "error_code": "WPS_TRANSACTION_PATH_COLLISION",
                    },
                )
                raise DocumentTransactionError("WPS_TRANSACTION_PATH_COLLISION")
            log_event(
                "DEBUG", "transaction", "prepare.source_hash.start",
                "开始记录排版前源文件状态",
                {"operation_id_short": operation_id[:12], "request_id": request_id},
            )
            try:
                source_hash = sha256_file(source)
            except OSError as exc:
                log_event(
                    "ERROR", "transaction", "prepare.source_hash.failed",
                    "排版前源文件状态读取失败",
                    {
                        "operation_id_short": operation_id[:12],
                        "request_id": request_id,
                        "error_code": "WPS_TRANSACTION_SOURCE_HASH_FAILED",
                        "error_type": type(exc).__name__,
                    },
                )
                raise DocumentTransactionError(
                    "WPS_TRANSACTION_SOURCE_HASH_FAILED"
                ) from exc
            log_event(
                "DEBUG", "transaction", "prepare.source_hash.completed",
                "排版前源文件状态已记录",
                {"operation_id_short": operation_id[:12], "request_id": request_id},
            )
            log_event(
                "INFO", "transaction", "prepare.start",
                "开始生成 WPS 排版临时文档",
                {
                    "operation_id_short": operation_id[:12],
                    "request_id": request_id,
                    "file_id": file_identity(source),
                    "command": command,
                },
            )
            scope_arguments = {}
            if selected_host_paragraph_indexes is not None:
                scope_arguments = {
                    "host_snapshot": host_snapshot,
                    "selected_host_paragraph_indexes": selected_host_paragraph_indexes,
                }
            try:
                result = renderer(source, temporary, operation_id, scope_arguments)
            except Exception as exc:
                _cleanup_temporary_file(
                    temporary,
                    operation_id=operation_id,
                    request_id=request_id,
                    stage="format_render",
                )
                log_event(
                    "ERROR", "transaction", "prepare.failed",
                    "WPS 排版临时文档生成失败",
                    {
                        "operation_id_short": operation_id[:12],
                        "request_id": request_id,
                        "stage": "temporary_format",
                        "file_id": file_identity(source),
                        "command": command,
                        "error_code": _error_code(exc, "WPS_FORMAT_PREPARE_FAILED"),
                        "error_type": type(exc).__name__,
                    },
                )
                raise
            if not temporary.is_file():
                raise DocumentTransactionError("WPS_TRANSACTION_OUTPUT_MISSING")
            temporary_hash = _hash_temporary_file(
                temporary,
                operation_id=operation_id,
                request_id=request_id,
                stage="output_hash",
                event="prepare.output_hash.failed",
                message="排版临时文档状态读取失败",
            )
            _verify_source_unchanged(
                source,
                source_hash,
                temporary,
                operation_id=operation_id,
                request_id=request_id,
                stage="source_verify",
                failure_event="prepare.source_hash.verify.failed",
                changed_event="prepare.source_changed",
            )
            operation = FormatOperation(
                operation_id=operation_id,
                source_path=source,
                target_path=source,
                source_sha256=source_hash,
                temporary_sha256=temporary_hash,
                temporary_path=temporary,
                backup_path=backup,
                format_result=result,
                request_id=request_id,
                command=command,
            )
            with self._lock:
                try:
                    self._write_journal(operation)
                except DocumentTransactionError:
                    _cleanup_temporary_file(
                        temporary,
                        operation_id=operation_id,
                        request_id=request_id,
                        stage="journal_write",
                    )
                    raise
                self._operations[operation_id] = operation
            result_log_file = getattr(getattr(result, "log_path", None), "name", "")
            log_event(
                "INFO", "transaction", "prepare.completed",
                "WPS 排版临时文档已生成，等待宿主关闭原文档",
                {
                    "operation_id_short": operation_id[:12],
                    "request_id": request_id,
                    "file_id": file_identity(source),
                    "command": command,
                    "log_file": result_log_file,
                },
            )
            return operation
        finally:
            self._release_prepare()

    def _render_paper(
        self,
        source: Path,
        temporary: Path,
        operation_id: str,
        template_id: str,
        request_id: str,
        config=None,
        profile_id: str = "",
        profile_revision: int = 0,
    ) -> FormatResult:
        with document_log_context(
            source, self.log_dir, operation_id, request_id
        ) as log_path:
            if self.recognition_relay is None:
                raise RuntimeError("WPS_PUBLIC_SERVER_UNAVAILABLE")
            result = self._paper_service_provider().format(
                source, temporary, template_id, config=config, recognition_relay=self.recognition_relay
            )
        warnings = result.get("warnings", [])
        if not isinstance(warnings, list):
            warnings = []
        paragraph_count = int(result.get("paragraph_count", 0))
        heading_count = int(result.get("heading_count", 0))
        toc_styles = result.get("paper_toc_styles")
        export_stats = {
            "compatibility_warnings": [str(item) for item in warnings],
            "paper_template_id": template_id,
            "paper_profile_id": profile_id or f"system:{template_id}",
            "paper_profile_revision": profile_revision,
        }
        if isinstance(toc_styles, dict):
            export_stats["paper_toc_styles"] = toc_styles
        return FormatResult(
            output_path=temporary,
            log_path=Path(log_path),
            document_mode="PAPER",
            paragraph_count=paragraph_count,
            heading_count=heading_count,
            body_count=max(0, paragraph_count - heading_count),
            export_stats=export_stats,
        )

    def reserve_upgrade(
        self, source_path: str, *, command: str, request_id: str = ""
    ) -> FormatOperation:
        if command == "apply":
            raise DocumentTransactionError("WPS_FORMAT_REPLACEMENT_RETIRED")
        if command not in {
            "preview",
            "inspect_letterhead",
            "add_letterhead",
        }:
            raise DocumentTransactionError("WPS_TRANSACTION_COMMAND_INVALID")
        source = Path(source_path).expanduser().resolve()
        if source.suffix.lower() not in {".doc", ".wps"} or not source.is_file():
            log_event(
                "ERROR", "transaction", "upgrade.reserve.input.invalid",
                "旧格式升级源文件无效",
                {"request_id": request_id, "error_code": "WPS_LEGACY_INPUT_INVALID"},
            )
            raise DocumentTransactionError("WPS_LEGACY_INPUT_INVALID")
        target = source.with_suffix(".docx")
        if target.exists():
            log_event(
                "ERROR", "transaction", "upgrade.reserve.target.exists",
                "旧格式升级目标 DOCX 已存在",
                {"request_id": request_id, "error_code": "WPS_LEGACY_UPGRADE_TARGET_EXISTS"},
            )
            raise DocumentTransactionError("WPS_LEGACY_UPGRADE_TARGET_EXISTS")
        self._claim_prepare(request_id, source)
        operation_id = uuid.uuid4().hex
        conversion = source.with_name(
            f".{source.stem}.docxtool-convert-{operation_id[:12]}.docx"
        )
        temporary = source.with_name(
            f".{source.stem}.docxtool-{operation_id[:12]}.docx"
        )
        backup = source.with_name(
            f".{source.stem}.docxtool-backup-{operation_id[:12]}{source.suffix.lower()}"
        )
        try:
            if conversion.exists() or temporary.exists() or backup.exists():
                log_event(
                    "ERROR", "transaction", "upgrade.reserve.path_collision",
                    "旧格式升级临时路径已存在",
                    {
                        "operation_id_short": operation_id[:12],
                        "request_id": request_id,
                        "error_code": "WPS_TRANSACTION_PATH_COLLISION",
                    },
                )
                raise DocumentTransactionError("WPS_TRANSACTION_PATH_COLLISION")
            try:
                source_hash = sha256_file(source)
            except OSError as exc:
                log_event(
                    "ERROR", "transaction", "upgrade.reserve.source_hash.failed",
                    "旧格式升级源文件状态读取失败",
                    {
                        "operation_id_short": operation_id[:12],
                        "request_id": request_id,
                        "error_code": "WPS_TRANSACTION_SOURCE_HASH_FAILED",
                        "error_type": type(exc).__name__,
                    },
                )
                raise DocumentTransactionError(
                    "WPS_TRANSACTION_SOURCE_HASH_FAILED"
                ) from exc
            operation = FormatOperation(
                operation_id=operation_id,
                source_path=source,
                target_path=target,
                source_sha256=source_hash,
                temporary_path=temporary,
                backup_path=backup,
                request_id=request_id,
                command=command,
                state="conversion_pending",
                transaction_mode="legacy_upgrade",
                conversion_path=conversion,
            )
            with self._lock:
                self._write_journal(operation)
                self._operations[operation_id] = operation
            log_event(
                "INFO", "transaction", "upgrade.reserve.completed",
                "旧格式升级事务已预留，等待 WPS 转换为 DOCX",
                {
                    "operation_id_short": operation_id[:12],
                    "request_id": request_id,
                    "file_id": file_identity(source),
                    "source_format": source.suffix.lower().lstrip("."),
                    "target_format": "docx",
                },
            )
            return operation
        finally:
            self._release_prepare()

    def prepare_upgrade(
        self,
        operation_id: str,
        format_config: Optional[dict] = None,
        *,
        request_id: str = "",
    ) -> FormatOperation:
        operation = self.get(operation_id, request_id)
        operation.request_id = request_id or operation.request_id
        if operation.command == "apply":
            raise DocumentTransactionError("WPS_FORMAT_REPLACEMENT_RETIRED")
        if operation.command != "add_letterhead":
            raise DocumentTransactionError("WPS_TRANSACTION_COMMAND_MISMATCH")
        if not operation.is_upgrade or operation.state != "conversion_pending":
            raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
        if operation.conversion_path is None or not operation.conversion_path.is_file():
            log_event(
                "ERROR", "transaction", "upgrade.prepare.conversion.missing",
                "WPS 转换后的临时 DOCX 不存在",
                {
                    "operation_id_short": operation_id[:12],
                    "request_id": operation.request_id,
                    "error_code": "WPS_LEGACY_CONVERTED_FILE_MISSING",
                },
            )
            raise DocumentTransactionError("WPS_LEGACY_CONVERTED_FILE_MISSING")
        if operation.target_path.exists():
            raise DocumentTransactionError("WPS_LEGACY_UPGRADE_TARGET_EXISTS")
        if sha256_file(operation.source_path) != operation.source_sha256:
            raise DocumentTransactionError("DOCUMENT_CHANGED")
        operation.conversion_sha256 = sha256_file(operation.conversion_path)
        log_event(
            "INFO", "transaction", "upgrade.prepare.start",
            "开始为 WPS 转换后的临时 DOCX 添加版头",
            {
                "operation_id_short": operation_id[:12],
                "request_id": operation.request_id,
                "file_id": file_identity(operation.source_path),
            },
        )
        try:
            result = add_letterhead_to_document(
                str(operation.conversion_path),
                str(operation.temporary_path),
                format_config,
                operation_id=operation_id,
                log_dir=self.log_dir,
                request_id=operation.request_id,
            )
        except Exception as exc:
            _cleanup_temporary_file(
                operation.temporary_path,
                operation_id=operation_id,
                request_id=operation.request_id,
                stage="upgrade_format_render",
            )
            log_event(
                "ERROR", "transaction", "upgrade.prepare.failed",
                "转换后的 DOCX 添加版头失败",
                {
                    "operation_id_short": operation_id[:12],
                    "request_id": operation.request_id,
                    "stage": "temporary_format",
                    "error_code": _error_code(exc, "WPS_FORMAT_PREPARE_FAILED"),
                    "error_type": type(exc).__name__,
                },
            )
            raise
        temporary_hash = _hash_temporary_file(
            operation.temporary_path,
            operation_id=operation_id,
            request_id=operation.request_id,
            stage="upgrade_output_hash",
            event="upgrade.prepare.output_hash.failed",
            message="转换后排版临时文档状态读取失败",
        )
        _verify_source_unchanged(
            operation.source_path,
            operation.source_sha256,
            operation.temporary_path,
            operation_id=operation_id,
            request_id=operation.request_id,
            stage="upgrade_source_verify",
            failure_event="upgrade.prepare.source_hash.verify.failed",
            changed_event="upgrade.prepare.source_changed",
        )
        if operation.target_path.exists():
            _cleanup_temporary_file(
                operation.temporary_path,
                operation_id=operation_id,
                request_id=operation.request_id,
                stage="upgrade_target_exists",
            )
            raise DocumentTransactionError("WPS_LEGACY_UPGRADE_TARGET_EXISTS")
        operation.format_result = result
        operation.temporary_sha256 = temporary_hash
        operation.state = "prepared"
        try:
            self._write_journal(operation)
        except DocumentTransactionError:
            operation.state = "conversion_pending"
            operation.format_result = None
            operation.temporary_sha256 = None
            _cleanup_temporary_file(
                operation.temporary_path,
                operation_id=operation_id,
                request_id=operation.request_id,
                stage="upgrade_journal_write",
            )
            raise
        log_event(
            "INFO", "transaction", "upgrade.prepare.completed",
            "旧格式升级版头结果已生成",
            {
                "operation_id_short": operation_id[:12],
                "request_id": operation.request_id,
                "log_file": result.log_path.name,
            },
        )
        return operation

    def prepare_converted_upgrade(
        self,
        operation_id: str,
        *,
        request_id: str = "",
    ) -> FormatOperation:
        operation = self.get(operation_id, request_id)
        operation.request_id = request_id or operation.request_id
        if operation.command != "preview":
            raise DocumentTransactionError("WPS_TRANSACTION_COMMAND_MISMATCH")
        if not operation.is_upgrade or operation.state != "conversion_pending":
            raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
        if operation.conversion_path is None or not operation.conversion_path.is_file():
            raise DocumentTransactionError("WPS_LEGACY_CONVERTED_FILE_MISSING")
        if operation.target_path.exists():
            raise DocumentTransactionError("WPS_LEGACY_UPGRADE_TARGET_EXISTS")
        if sha256_file(operation.source_path) != operation.source_sha256:
            raise DocumentTransactionError("DOCUMENT_CHANGED")
        operation.conversion_sha256 = sha256_file(operation.conversion_path)
        log_event(
            "INFO",
            "transaction",
            "upgrade.prepare_converted.start",
            "开始准备原样发布 WPS 转换后的 DOCX",
            {
                "operation_id_short": operation_id[:12],
                "request_id": operation.request_id,
                "file_id": file_identity(operation.source_path),
            },
        )
        try:
            shutil.copy2(operation.conversion_path, operation.temporary_path)
        except OSError as exc:
            _cleanup_temporary_file(
                operation.temporary_path,
                operation_id=operation_id,
                request_id=operation.request_id,
                stage="converted_copy",
            )
            log_event(
                "ERROR",
                "transaction",
                "upgrade.prepare_converted.copy.failed",
                "WPS 转换结果复制到发布临时文件失败",
                {
                    "operation_id_short": operation_id[:12],
                    "request_id": operation.request_id,
                    "error_code": "WPS_LEGACY_CONVERTED_COPY_FAILED",
                    "error_type": type(exc).__name__,
                },
            )
            raise DocumentTransactionError(
                "WPS_LEGACY_CONVERTED_COPY_FAILED"
            ) from exc
        temporary_hash = _hash_temporary_file(
            operation.temporary_path,
            operation_id=operation_id,
            request_id=operation.request_id,
            stage="converted_output_hash",
            event="upgrade.prepare_converted.output_hash.failed",
            message="WPS 转换结果临时副本状态读取失败",
        )
        if temporary_hash != operation.conversion_sha256:
            _cleanup_temporary_file(
                operation.temporary_path,
                operation_id=operation_id,
                request_id=operation.request_id,
                stage="converted_hash_mismatch",
            )
            raise DocumentTransactionError("WPS_LEGACY_CONVERTED_COPY_MISMATCH")
        _verify_source_unchanged(
            operation.source_path,
            operation.source_sha256,
            operation.temporary_path,
            operation_id=operation_id,
            request_id=operation.request_id,
            stage="converted_source_verify",
            failure_event="upgrade.prepare_converted.source_hash.verify.failed",
            changed_event="upgrade.prepare_converted.source_changed",
        )
        if operation.target_path.exists():
            _cleanup_temporary_file(
                operation.temporary_path,
                operation_id=operation_id,
                request_id=operation.request_id,
                stage="converted_target_exists",
            )
            raise DocumentTransactionError("WPS_LEGACY_UPGRADE_TARGET_EXISTS")
        operation.temporary_sha256 = temporary_hash
        operation.state = "prepared"
        try:
            self._write_journal(operation)
        except DocumentTransactionError:
            operation.state = "conversion_pending"
            operation.temporary_sha256 = None
            _cleanup_temporary_file(
                operation.temporary_path,
                operation_id=operation_id,
                request_id=operation.request_id,
                stage="converted_journal_write",
            )
            raise
        log_event(
            "INFO",
            "transaction",
            "upgrade.prepare_converted.completed",
            "WPS 转换结果已准备原样发布",
            {
                "operation_id_short": operation_id[:12],
                "request_id": operation.request_id,
            },
        )
        return operation

    def prepare_paper(
        self,
        source_path: str,
        template_id: str,
        *,
        request_id: str = "",
        config=None,
        profile_id: str = "",
        profile_revision: int = 0,
    ) -> FormatOperation:
        if not isinstance(template_id, str) or not template_id.strip():
            raise DocumentTransactionError("PAPER_TEMPLATE_REQUIRED")

        def render(source_file, target_file, operation_id, _scope_arguments):
            return self._render_paper(
                source_file,
                target_file,
                operation_id,
                template_id.strip(),
                request_id,
                config,
                profile_id,
                profile_revision,
            )

        return self._prepare_document(
            source_path,
            render,
            command="paper_apply",
            request_id=request_id,
        )

    def prepare_letterhead(
        self,
        source_path: str,
        letterhead_request: object,
        *,
        request_id: str = "",
    ) -> FormatOperation:
        source = Path(source_path).expanduser().resolve()
        if source.suffix.lower() != ".docx" or not source.is_file():
            raise DocumentTransactionError("INVALID_DOCX_INPUT")
        self._claim_prepare(request_id, source)
        operation_id = uuid.uuid4().hex
        temporary = source.with_name(
            f".{source.stem}.docxtool-{operation_id[:12]}.docx"
        )
        backup = source.with_name(
            f".{source.stem}.docxtool-backup-{operation_id[:12]}.docx"
        )
        try:
            if temporary.exists() or backup.exists():
                raise DocumentTransactionError("WPS_TRANSACTION_PATH_COLLISION")
            source_hash = sha256_file(source)
            try:
                result = add_letterhead_to_document(
                    str(source),
                    str(temporary),
                    letterhead_request,
                    operation_id=operation_id,
                    log_dir=self.log_dir,
                    request_id=request_id,
                )
            except Exception as exc:
                if not isinstance(exc, LetterheadCommandError) and not failure_diagnostic_logged(exc):
                    log_failure_diagnostics(
                        "transaction",
                        "letterhead.prepare.render.failed.diagnostic",
                        exc,
                        {
                            "operation_id_short": operation_id[:12],
                            "request_id": request_id,
                            "stage": "letterhead_render",
                        },
                    )
                    log_event(
                        "ERROR",
                        "transaction",
                        "letterhead.prepare.render.failed",
                        "WPS 版头临时文档生成失败",
                        {
                            "operation_id_short": operation_id[:12],
                            "request_id": request_id,
                            "stage": "letterhead_render",
                            "error_type": type(exc).__name__,
                        },
                    )
                _cleanup_temporary_file(
                    temporary,
                    operation_id=operation_id,
                    request_id=request_id,
                    stage="letterhead_render",
                )
                raise
            temporary_hash = _hash_temporary_file(
                temporary,
                operation_id=operation_id,
                request_id=request_id,
                stage="letterhead_output_hash",
                event="letterhead.prepare.output_hash.failed",
                message="添加版头临时文档状态读取失败",
            )
            _verify_source_unchanged(
                source,
                source_hash,
                temporary,
                operation_id=operation_id,
                request_id=request_id,
                stage="letterhead_source_verify",
                failure_event="letterhead.prepare.source_hash.verify.failed",
                changed_event="letterhead.prepare.source_changed",
            )
            operation = FormatOperation(
                operation_id=operation_id,
                source_path=source,
                target_path=source,
                source_sha256=source_hash,
                temporary_path=temporary,
                backup_path=backup,
                temporary_sha256=temporary_hash,
                format_result=result,
                request_id=request_id,
                command="add_letterhead",
            )
            with self._lock:
                try:
                    self._write_journal(operation)
                except DocumentTransactionError:
                    _cleanup_temporary_file(
                        temporary,
                        operation_id=operation_id,
                        request_id=request_id,
                        stage="letterhead_journal_write",
                    )
                    raise
                self._operations[operation_id] = operation
            return operation
        finally:
            self._release_prepare()

    def get(self, operation_id: str, request_id: str = "") -> FormatOperation:
        with self._lock:
            operation = self._operations.get(operation_id)
            if operation is None:
                log_event(
                    "ERROR", "transaction", "transaction.lookup.failed",
                    "WPS 排版事务不存在",
                    {
                        "operation_id_short": operation_id[:12],
                        "request_id": request_id,
                        "error_code": "WPS_TRANSACTION_NOT_FOUND",
                    },
                )
                raise DocumentTransactionError("WPS_TRANSACTION_NOT_FOUND")
            if operation.request_id and request_id != operation.request_id:
                log_event(
                    "ERROR",
                    "transaction",
                    "transaction.request.mismatch",
                    "WPS 排版事务与请求编号不匹配",
                    {
                        "operation_id_short": operation_id[:12],
                        "request_id": request_id,
                        "error_code": "WPS_TRANSACTION_REQUEST_MISMATCH",
                    },
                )
                raise DocumentTransactionError("WPS_TRANSACTION_REQUEST_MISMATCH")
            return operation

    def commit(self, operation_id: str, *, request_id: str = "") -> FormatOperation:
        with self._lock:
            operation = self.get(operation_id, request_id)
            operation.request_id = request_id or operation.request_id
            if operation.state != "prepared":
                log_event("ERROR", "transaction", "commit.state.invalid", "排版事务当前状态不能提交", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "state": operation.state, "error_code": "WPS_TRANSACTION_INVALID_STATE"})
                raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
            if not operation.source_path.is_file():
                log_event("ERROR", "transaction", "commit.source.missing", "提交前源文件不存在", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_TRANSACTION_SOURCE_MISSING"})
                raise DocumentTransactionError("WPS_TRANSACTION_SOURCE_MISSING")
            if sha256_file(operation.source_path) != operation.source_sha256:
                log_event("ERROR", "transaction", "commit.source.changed", "提交前源文件内容发生变化", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "DOCUMENT_CHANGED"})
                raise DocumentTransactionError("DOCUMENT_CHANGED")
            if not operation.temporary_path.is_file():
                log_event("ERROR", "transaction", "commit.output.missing", "排版临时文档不存在", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_FORMAT_OUTPUT_MISSING"})
                raise DocumentTransactionError("WPS_FORMAT_OUTPUT_MISSING")
            if operation.temporary_sha256 is None:
                raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
            if operation.is_upgrade and operation.target_path.exists():
                log_event("ERROR", "transaction", "upgrade.commit.target.exists", "旧格式升级目标 DOCX 已存在", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_LEGACY_UPGRADE_TARGET_EXISTS"})
                raise DocumentTransactionError("WPS_LEGACY_UPGRADE_TARGET_EXISTS")
            log_event("INFO", "transaction", "commit.start", "宿主已关闭原文档，开始原子替换", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "file_id": file_identity(operation.source_path)})
            prior_state = operation.state
            operation.state = "commit_started"
            try:
                self._write_journal(operation)
            except DocumentTransactionError:
                operation.state = prior_state
                raise
            if operation.is_upgrade:
                log_event("INFO", "transaction", "upgrade.source.retire.start", "开始将旧格式源文件移入事务备份", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "legacy_source_backup"})
                try:
                    os.replace(operation.source_path, operation.backup_path)
                except OSError as exc:
                    log_event("ERROR", "transaction", "upgrade.source.retire.failed", "旧格式源文件移入事务备份失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "legacy_source_backup", "error_type": type(exc).__name__, "error_code": "WPS_TRANSACTION_BACKUP_FAILED"})
                    raise DocumentTransactionError("WPS_TRANSACTION_BACKUP_FAILED") from exc
                operation.backup_sha256 = sha256_file(operation.backup_path)
                if operation.backup_sha256 != operation.source_sha256:
                    raise DocumentTransactionError("WPS_TRANSACTION_BACKUP_MISMATCH")
                self._write_journal(operation)
                log_event("INFO", "transaction", "upgrade.source.retire.completed", "旧格式源文件已移入事务备份", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "legacy_source_backup"})
                log_event("INFO", "transaction", "upgrade.target.publish.start", "开始发布升级后的 DOCX", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "upgrade_target_publish"})
                try:
                    os.replace(operation.temporary_path, operation.target_path)
                except OSError as exc:
                    log_event("ERROR", "transaction", "upgrade.target.publish.failed", "升级后的 DOCX 发布失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "upgrade_target_publish", "error_type": type(exc).__name__, "error_code": "WPS_TRANSACTION_REPLACE_FAILED"})
                    raise DocumentTransactionError("WPS_TRANSACTION_REPLACE_FAILED") from exc
                log_event("INFO", "transaction", "upgrade.target.publish.completed", "升级后的 DOCX 已发布", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "upgrade_target_publish"})
            else:
                log_event("INFO", "transaction", "backup.copy.start", "开始创建原文档事务备份", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "backup_copy"})
                try:
                    shutil.copy2(operation.source_path, operation.backup_path)
                except OSError as exc:
                    log_event("ERROR", "transaction", "backup.copy.failed", "原文档事务备份失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "backup_copy", "error_type": type(exc).__name__, "error_code": "WPS_TRANSACTION_BACKUP_FAILED"})
                    raise DocumentTransactionError("WPS_TRANSACTION_BACKUP_FAILED") from exc
                operation.backup_sha256 = sha256_file(operation.backup_path)
                if operation.backup_sha256 != operation.source_sha256:
                    log_event("ERROR", "transaction", "backup.verify.failed", "原文档事务备份校验失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "backup_verify", "error_code": "WPS_TRANSACTION_BACKUP_MISMATCH"})
                    raise DocumentTransactionError("WPS_TRANSACTION_BACKUP_MISMATCH")
                log_event("DEBUG", "transaction", "backup.verify.completed", "原文档事务备份校验完成", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "backup_verify"})
                log_event("INFO", "transaction", "backup.copy.completed", "原文档事务备份完成", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "backup_copy"})
                self._write_journal(operation)
                log_event("INFO", "transaction", "source.replace.start", "开始原子替换源文档", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "source_replace"})
                try:
                    os.replace(operation.temporary_path, operation.target_path)
                except OSError as exc:
                    log_event("ERROR", "transaction", "source.replace.failed", "源文档原子替换失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "source_replace", "error_type": type(exc).__name__, "error_code": "WPS_TRANSACTION_REPLACE_FAILED"})
                    raise DocumentTransactionError("WPS_TRANSACTION_REPLACE_FAILED")
                log_event("INFO", "transaction", "source.replace.completed", "源文档原子替换完成", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "source_replace"})
            operation.formatted_source_sha256 = sha256_file(operation.target_path)
            if operation.formatted_source_sha256 != operation.temporary_sha256:
                log_event("ERROR", "transaction", "source.replace.verify_failed", "替换后的源文档校验失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "source_verify", "error_code": "WPS_TRANSACTION_REPLACE_MISMATCH"})
                raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
            log_event("DEBUG", "transaction", "source.replace.verified", "替换后的源文档校验完成", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "stage": "source_verify"})
            operation.state = "committed"
            try:
                self._write_journal(operation)
            except DocumentTransactionError:
                operation.state = "commit_started"
                raise
        log_event("INFO", "transaction", "commit.completed", "格式化文档已提交，等待 WPS 重新打开确认", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "file_id": file_identity(operation.target_path)})
        return operation

    def finalize(self, operation_id: str, *, request_id: str = "") -> None:
        with self._lock:
            operation = self.get(operation_id, request_id)
            operation.request_id = request_id or operation.request_id
            if operation.state != "committed":
                log_event("ERROR", "transaction", "finalize.state.invalid", "排版事务当前状态不能完成", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "state": operation.state, "error_code": "WPS_TRANSACTION_INVALID_STATE"})
                raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
            log_event("INFO", "transaction", "finalize.cleanup.start", "开始清理排版事务备份和日志", {"operation_id_short": operation_id[:12], "request_id": operation.request_id})
            try:
                operation.backup_path.unlink(missing_ok=True)
                operation.temporary_path.unlink(missing_ok=True)
                if operation.conversion_path is not None:
                    operation.conversion_path.unlink(missing_ok=True)
                self._clear_journal()
            except OSError as exc:
                log_event("ERROR", "transaction", "finalize.cleanup.failed", "排版事务清理失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_TRANSACTION_FINALIZE_CLEANUP_FAILED", "error_type": type(exc).__name__})
                raise DocumentTransactionError("WPS_TRANSACTION_FINALIZE_CLEANUP_FAILED") from exc
            operation.state = "finalized"
            self._operations.pop(operation_id, None)
            log_event("INFO", "transaction", "finalize.cleanup.completed", "排版事务备份和日志已清理", {"operation_id_short": operation_id[:12], "request_id": operation.request_id})
        log_event("INFO", "transaction", "finalize.completed", "WPS 已重新打开格式化文档，事务完成", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "file_id": file_identity(operation.target_path)})

    def rollback(
        self,
        operation_id: str,
        *,
        request_id: str = "",
        preserve_conversion: bool = False,
    ) -> None:
        with self._lock:
            operation = self.get(operation_id, request_id)
            operation.request_id = request_id or operation.request_id
            log_event("WARNING", "transaction", "rollback.start", "开始回滚 WPS 排版事务", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "state": operation.state})
            if operation.is_upgrade:
                if operation.state not in {"conversion_pending", "prepared", "commit_started", "committed"}:
                    raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
                if operation.target_path.is_file():
                    if operation.temporary_sha256 is None or sha256_file(operation.target_path) != operation.temporary_sha256:
                        raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
                    log_event("WARNING", "transaction", "upgrade.rollback.target_remove.start", "开始移除未确认的升级 DOCX", {"operation_id_short": operation_id[:12], "request_id": operation.request_id})
                    operation.target_path.unlink()
                    log_event("WARNING", "transaction", "upgrade.rollback.target_remove.completed", "未确认的升级 DOCX 已移除", {"operation_id_short": operation_id[:12], "request_id": operation.request_id})
                if operation.backup_path.is_file():
                    if sha256_file(operation.backup_path) != operation.source_sha256:
                        raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
                    if operation.source_path.exists():
                        if sha256_file(operation.source_path) != operation.source_sha256:
                            raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
                        operation.backup_path.unlink()
                    else:
                        log_event("WARNING", "transaction", "upgrade.rollback.source_restore.start", "开始恢复旧格式源文件", {"operation_id_short": operation_id[:12], "request_id": operation.request_id})
                        os.replace(operation.backup_path, operation.source_path)
                        log_event("WARNING", "transaction", "upgrade.rollback.source_restore.completed", "旧格式源文件已恢复", {"operation_id_short": operation_id[:12], "request_id": operation.request_id})
                elif not operation.source_path.is_file() or sha256_file(operation.source_path) != operation.source_sha256:
                    raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
                operation.temporary_path.unlink(missing_ok=True)
                if operation.conversion_path is not None and not preserve_conversion:
                    operation.conversion_path.unlink(missing_ok=True)
                operation.state = "rolled_back"
                self._operations.pop(operation_id, None)
                self._clear_journal()
                log_event("WARNING", "transaction", "rollback.completed", "旧格式升级事务已回滚", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "file_id": file_identity(operation.source_path)})
                return
            if operation.state == "prepared":
                try:
                    operation.temporary_path.unlink(missing_ok=True)
                except OSError as exc:
                    log_event("ERROR", "transaction", "rollback.temporary_cleanup.failed", "排版临时文档清理失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_TRANSACTION_TEMPORARY_CLEANUP_FAILED", "error_type": type(exc).__name__})
                    raise DocumentTransactionError("WPS_TRANSACTION_TEMPORARY_CLEANUP_FAILED") from exc
            elif operation.state in {"commit_started", "committed"}:
                if not operation.backup_path.is_file():
                    log_event("ERROR", "transaction", "rollback.backup.missing", "回滚所需备份不存在", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_TRANSACTION_BACKUP_MISSING"})
                    raise DocumentTransactionError("WPS_TRANSACTION_BACKUP_MISSING")
                if sha256_file(operation.backup_path) != operation.source_sha256:
                    log_event("ERROR", "transaction", "rollback.backup.mismatch", "回滚备份校验失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_TRANSACTION_RECOVERY_REQUIRED"})
                    raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
                source_state = self._file_state(
                    operation.source_path,
                    operation.source_sha256,
                    operation.temporary_sha256,
                )
                if source_state == "formatted_match":
                    try:
                        os.replace(operation.backup_path, operation.source_path)
                    except OSError as exc:
                        log_event("ERROR", "transaction", "rollback.source_replace.failed", "回滚时恢复源文档失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_TRANSACTION_ROLLBACK_REPLACE_FAILED", "error_type": type(exc).__name__})
                        raise DocumentTransactionError("WPS_TRANSACTION_ROLLBACK_REPLACE_FAILED") from exc
                elif source_state == "original_match":
                    try:
                        operation.backup_path.unlink()
                    except OSError as exc:
                        log_event("ERROR", "transaction", "rollback.backup_cleanup.failed", "回滚时备份清理失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_TRANSACTION_BACKUP_CLEANUP_FAILED", "error_type": type(exc).__name__})
                        raise DocumentTransactionError("WPS_TRANSACTION_BACKUP_CLEANUP_FAILED") from exc
                else:
                    log_event("ERROR", "transaction", "rollback.source.ambiguous", "源文档状态不明确，拒绝自动回滚", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "source_state": source_state, "error_code": "WPS_TRANSACTION_RECOVERY_REQUIRED"})
                    raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
                try:
                    operation.temporary_path.unlink(missing_ok=True)
                except OSError as exc:
                    log_event("ERROR", "transaction", "rollback.temporary_cleanup.failed", "回滚时临时文档清理失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_TRANSACTION_TEMPORARY_CLEANUP_FAILED", "error_type": type(exc).__name__})
                    raise DocumentTransactionError("WPS_TRANSACTION_TEMPORARY_CLEANUP_FAILED") from exc
            else:
                log_event("ERROR", "transaction", "rollback.state.invalid", "排版事务当前状态不能回滚", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "state": operation.state, "error_code": "WPS_TRANSACTION_INVALID_STATE"})
                raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
            operation.state = "rolled_back"
            self._operations.pop(operation_id, None)
            try:
                self._clear_journal()
            except OSError as exc:
                log_event("ERROR", "transaction", "rollback.journal_clear.failed", "回滚事务日志清理失败", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "error_code": "WPS_TRANSACTION_JOURNAL_CLEAR_FAILED", "error_type": type(exc).__name__})
                raise DocumentTransactionError("WPS_TRANSACTION_JOURNAL_CLEAR_FAILED") from exc
        log_event("WARNING", "transaction", "rollback.completed", "WPS 排版事务已回滚", {"operation_id_short": operation_id[:12], "request_id": operation.request_id, "file_id": file_identity(operation.source_path)})

    def rollback_request_if_uncommitted(self, request_id: str) -> str:
        """Roll back only a request whose journal proves the source was not committed."""
        if not request_id:
            raise DocumentTransactionError("WPS_TRANSACTION_REQUEST_REQUIRED")
        with self._lock:
            if request_id in self._live_native:
                self._native_recovery_required(self._live_native[request_id], "host_disconnected")
                return "archived"
            if self.recovery_required_error:
                return "recovery_required"
            if self._native_operation is not None:
                if self._native_operation.request_id != request_id:
                    return "not_found"
                # Even prepared may already have live, unsaved property writes.
                return self._native_recovery_required(self._native_operation, "host_disconnected")
            operation = next(
                (
                    candidate
                    for candidate in self._operations.values()
                    if candidate.request_id == request_id
                ),
                None,
            )
            if operation is None:
                if self.journal_path.is_file():
                    self.recovery_required_error = "WPS_TRANSACTION_RECOVERY_REQUIRED"
                    return "recovery_required"
                return "not_found"

            safe_to_rollback = operation.state == "prepared" or (
                operation.is_upgrade and operation.state == "conversion_pending"
            )
            if not safe_to_rollback:
                self.recovery_required_error = "WPS_TRANSACTION_RECOVERY_REQUIRED"
                log_event(
                    "ERROR", "transaction", "transaction.host_replaced.recovery_required",
                    "Host 断连时文档事务已进入提交阶段，保留日志和备份等待恢复",
                    {
                        "operation_id_short": operation.operation_id[:12],
                        "request_id": request_id,
                        "state": operation.state,
                        "error_code": self.recovery_required_error,
                    },
                )
                return "recovery_required"

            try:
                self.rollback(operation.operation_id, request_id=request_id)
            except Exception as exc:
                self.recovery_required_error = "WPS_TRANSACTION_RECOVERY_REQUIRED"
                log_event(
                    "ERROR", "transaction", "transaction.host_replaced.rollback.failed",
                    "Host 断连后回滚未提交事务失败，保留恢复现场",
                    {
                        "operation_id_short": operation.operation_id[:12],
                        "request_id": request_id,
                        "error_code": _error_code(exc, "WPS_TRANSACTION_ROLLBACK_FAILED"),
                        "error_type": type(exc).__name__,
                    },
                )
                raise
            return "rolled_back"

    def rollback_request(self, request_id: str) -> bool:
        if not request_id:
            raise DocumentTransactionError("WPS_TRANSACTION_REQUEST_REQUIRED")
        with self._lock:
            native = self._native_request(request_id)
            if native is not None and native.request_id == request_id:
                self._native_recovery_required(native, "request_rollback_unverified")
                raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
            operation = next(
                (
                    candidate
                    for candidate in self._operations.values()
                    if candidate.request_id == request_id
                ),
                None,
            )
            if operation is None:
                log_event(
                    "DEBUG",
                    "transaction",
                    "transaction.request_rollback.not_found",
                    "未找到需要按请求回滚的 WPS 排版事务",
                    {"request_id": request_id},
                )
                return False
            operation_id = operation.operation_id
            state = operation.state
        log_event(
            "WARNING",
            "transaction",
            "transaction.request_rollback.start",
            "开始按请求编号回滚残留的 WPS 排版事务",
            {
                "request_id": request_id,
                "operation_id_short": operation_id[:12],
                "state": state,
            },
        )
        try:
            self.rollback(operation_id, request_id=request_id)
        except Exception as exc:
            log_event(
                "ERROR",
                "transaction",
                "transaction.request_rollback.failed",
                "按请求编号回滚残留的 WPS 排版事务失败",
                {
                    "request_id": request_id,
                    "operation_id_short": operation_id[:12],
                    "state": state,
                    "error_code": _error_code(
                        exc, "WPS_TRANSACTION_REQUEST_ROLLBACK_FAILED"
                    ),
                    "error_type": type(exc).__name__,
                },
            )
            raise
        log_event(
            "WARNING",
            "transaction",
            "transaction.request_rollback.completed",
            "已按请求编号回滚残留的 WPS 排版事务",
            {
                "request_id": request_id,
                "operation_id_short": operation_id[:12],
                "state": state,
            },
        )
        return True
