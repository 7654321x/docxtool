"""WPS transaction recovery policy; never owns the journal or live operation state.

DocumentTransactionManager remains the single state authority. The original
module namespace is passed for fault-injection and stable diagnostics.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

def recover_stale_upgrade(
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
    compat,
) -> None:
    DocumentTransactionError = compat.DocumentTransactionError
    file_identity = compat.file_identity
    log_event = compat.log_event
    os = compat.os
    sha256_file = compat.sha256_file

    def file_state(path: Path, expected: Optional[str]) -> str:
        if not path.is_file():
            return "missing"
        if expected is None:
            return "present"
        return "match" if sha256_file(path) == expected else "unexpected"

    source_state = file_state(source, original_hash)
    target_state = file_state(target, temporary_hash)
    conversion_state = file_state(conversion, conversion_hash)
    temporary_state = file_state(temporary, temporary_hash)
    backup_state = file_state(backup, original_hash)
    details = {
        "previous_state": state,
        "source_state": source_state,
        "target_state": target_state,
        "conversion_state": conversion_state,
        "temporary_state": temporary_state,
        "backup_state": backup_state,
    }
    if state == "conversion_pending":
        valid = (
            source_state == "match"
            and target_state == "missing"
            and temporary_state in {"missing", "present"}
            and backup_state == "missing"
            and conversion_state in {"missing", "present"}
        )
    elif state == "prepared":
        valid = (
            source_state == "match"
            and target_state == "missing"
            and temporary_state == "match"
            and backup_state == "missing"
            and conversion_state in {"match", "present"}
        )
    elif state in {"commit_started", "committed"}:
        valid = (
            target_state in {"missing", "match"}
            and temporary_state in {"missing", "match"}
            and conversion_state in {"missing", "match", "present"}
            and (
                (source_state == "match" and backup_state == "missing")
                or (source_state == "missing" and backup_state == "match")
            )
        )
    else:
        valid = False
    if not valid:
        log_event(
            "ERROR", "transaction", "upgrade.recovery.state.invalid",
            "旧格式升级事务文件状态不满足自动恢复条件",
            {"error_code": "WPS_TRANSACTION_RECOVERY_REQUIRED", **details},
        )
        raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
    try:
        if target_state == "match":
            target.unlink()
        if backup_state == "match":
            os.replace(backup, source)
        temporary.unlink(missing_ok=True)
        conversion.unlink(missing_ok=True)
        self._clear_journal()
    except OSError as exc:
        log_event(
            "ERROR", "transaction", "upgrade.recovery.cleanup.failed",
            "旧格式升级事务恢复失败",
            {
                "error_code": "WPS_TRANSACTION_RECOVERY_REQUIRED",
                "error_type": type(exc).__name__,
                **details,
            },
        )
        raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED") from exc
    log_event(
        "WARNING", "transaction", "transaction.recovery.completed",
        "Control Server 启动时已恢复未完成的旧格式升级事务",
        {"file_id": file_identity(source), **details},
    )


def recover_stale_transaction(self, compat) -> None:
    DocumentTransactionError = compat.DocumentTransactionError
    file_identity = compat.file_identity
    log_event = compat.log_event
    os = compat.os
    json = compat.json

    if not self.journal_path.is_file():
        return
    log_event(
        "INFO",
        "transaction",
        "transaction.recovery.start",
        "正在核对上次 WPS 排版事务记录",
        {"stage": "journal_validation"},
    )
    try:
        journal_text = self.journal_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        self._raise_recovery_error(
            "transaction.journal.read.failed",
            "WPS 事务日志读取失败",
            "journal_read",
            "WPS_TRANSACTION_JOURNAL_READ_FAILED",
            exc,
        )
    try:
        payload = json.loads(journal_text)
    except json.JSONDecodeError as exc:
        self._raise_recovery_error(
            "transaction.journal.parse.failed",
            "WPS 事务日志 JSON 无效",
            "journal_parse",
            "WPS_TRANSACTION_JOURNAL_JSON_INVALID",
            exc,
        )
    if isinstance(payload, dict) and payload.get("transaction_mode") == "native_in_place":
        self._recover_native_journal(payload)
        return
    if not isinstance(payload, dict) or payload.get("version") != 2:
        self._raise_recovery_error(
            "transaction.journal.schema.invalid",
            "WPS 事务日志结构无效",
            "journal_schema",
            "WPS_TRANSACTION_JOURNAL_SCHEMA_INVALID",
            ValueError("invalid journal schema"),
        )
    try:
        (
            _operation_id,
            state,
            transaction_mode,
            source,
            target,
            conversion,
            temporary,
            backup,
        ) = self._validated_journal_paths(payload)
    except (OSError, RuntimeError, ValueError) as exc:
        self._raise_recovery_error(
            "transaction.journal.paths.invalid",
            "WPS 事务日志路径无效",
            "journal_paths",
            "WPS_TRANSACTION_JOURNAL_PATH_INVALID",
            exc,
        )
    try:
        original_hash = self._journal_hash(payload, "original_source_sha256")
        temporary_hash = self._journal_hash(
            payload,
            "temporary_sha256",
            optional=transaction_mode == "legacy_upgrade",
        )
        conversion_hash = self._journal_hash(
            payload, "conversion_sha256", optional=True
        )
        backup_hash = self._journal_hash(payload, "backup_sha256", optional=True)
        formatted_hash = self._journal_hash(payload, "formatted_source_sha256", optional=True)
        if backup_hash not in {None, original_hash}:
            raise ValueError("invalid backup hash")
        if formatted_hash not in {None, temporary_hash}:
            raise ValueError("invalid formatted hash")
    except (TypeError, ValueError) as exc:
        self._raise_recovery_error(
            "transaction.journal.hashes.invalid",
            "WPS 事务日志哈希字段无效",
            "journal_hashes",
            "WPS_TRANSACTION_JOURNAL_HASH_INVALID",
            exc,
        )

    if transaction_mode == "legacy_upgrade":
        if conversion is None:
            raise DocumentTransactionError("WPS_TRANSACTION_JOURNAL_PATH_INVALID")
        self._recover_stale_upgrade(
            state=state,
            source=source,
            target=target,
            conversion=conversion,
            temporary=temporary,
            backup=backup,
            original_hash=original_hash,
            conversion_hash=conversion_hash,
            temporary_hash=temporary_hash,
        )
        return
    if temporary_hash is None:
        raise DocumentTransactionError("WPS_TRANSACTION_JOURNAL_HASH_INVALID")
    try:
        source_state = self._file_state(source, original_hash, temporary_hash)
    except OSError as exc:
        self._raise_recovery_error(
            "transaction.recovery.source_state.failed",
            "WPS 事务源文档状态读取失败",
            "source_state",
            "WPS_TRANSACTION_SOURCE_STATE_READ_FAILED",
            exc,
        )
    try:
        temporary_state = self._file_state(temporary, original_hash, temporary_hash)
    except OSError as exc:
        self._raise_recovery_error(
            "transaction.recovery.temporary_state.failed",
            "WPS 事务临时文档状态读取失败",
            "temporary_state",
            "WPS_TRANSACTION_TEMPORARY_STATE_READ_FAILED",
            exc,
        )
    try:
        backup_state = self._file_state(backup, original_hash, temporary_hash)
    except OSError as exc:
        self._raise_recovery_error(
            "transaction.recovery.backup_state.failed",
            "WPS 事务备份文档状态读取失败",
            "backup_state",
            "WPS_TRANSACTION_BACKUP_STATE_READ_FAILED",
            exc,
        )
    recovery_details = {
        "previous_state": state,
        "source_state": source_state,
        "temporary_state": temporary_state,
        "backup_state": backup_state,
    }
    file_id = file_identity(source)
    try:
        if state == "prepared":
            if source_state != "original_match" or temporary_state != "formatted_match" or backup_state != "missing":
                log_event(
                    "ERROR", "transaction", "transaction.recovery.prepared_state.invalid",
                    "prepared 事务文件状态不满足自动恢复条件",
                    {"error_code": "WPS_TRANSACTION_RECOVERY_REQUIRED", **recovery_details},
                )
                raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
            log_event("DEBUG", "transaction", "transaction.recovery.temporary_cleanup.start", "开始清理未提交的排版临时文档", recovery_details)
            try:
                temporary.unlink(missing_ok=True)
            except OSError as exc:
                log_event("ERROR", "transaction", "transaction.recovery.temporary_cleanup.failed", "未提交排版临时文档清理失败", {"error_code": "WPS_TRANSACTION_RECOVERY_TEMPORARY_CLEANUP_FAILED", "error_type": type(exc).__name__, **recovery_details})
                raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_TEMPORARY_CLEANUP_FAILED") from exc
            log_event("DEBUG", "transaction", "transaction.recovery.temporary_cleanup.completed", "未提交的排版临时文档已清理", recovery_details)
        elif state in {"commit_started", "committed"}:
            if source_state == "formatted_match" and backup_state == "original_match" and temporary_state == "missing":
                log_event("WARNING", "transaction", "transaction.recovery.source_restore.start", "开始使用备份恢复源文档", recovery_details)
                try:
                    os.replace(backup, source)
                except OSError as exc:
                    log_event("ERROR", "transaction", "transaction.recovery.source_restore.failed", "使用备份恢复源文档失败", {"error_code": "WPS_TRANSACTION_RECOVERY_SOURCE_RESTORE_FAILED", "error_type": type(exc).__name__, **recovery_details})
                    raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_SOURCE_RESTORE_FAILED") from exc
                log_event("WARNING", "transaction", "transaction.recovery.source_restore.completed", "源文档已从备份恢复", recovery_details)
            elif source_state == "original_match" and temporary_state == "formatted_match" and backup_state in {"missing", "original_match"}:
                log_event("DEBUG", "transaction", "transaction.recovery.temporary_cleanup.start", "开始清理未生效的排版临时文档", recovery_details)
                try:
                    temporary.unlink(missing_ok=True)
                except OSError as exc:
                    log_event("ERROR", "transaction", "transaction.recovery.temporary_cleanup.failed", "未生效排版临时文档清理失败", {"error_code": "WPS_TRANSACTION_RECOVERY_TEMPORARY_CLEANUP_FAILED", "error_type": type(exc).__name__, **recovery_details})
                    raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_TEMPORARY_CLEANUP_FAILED") from exc
                log_event("DEBUG", "transaction", "transaction.recovery.temporary_cleanup.completed", "未生效的排版临时文档已清理", recovery_details)
                log_event("DEBUG", "transaction", "transaction.recovery.backup_cleanup.start", "开始清理未使用的排版备份", recovery_details)
                try:
                    backup.unlink(missing_ok=True)
                except OSError as exc:
                    log_event("ERROR", "transaction", "transaction.recovery.backup_cleanup.failed", "未使用排版备份清理失败", {"error_code": "WPS_TRANSACTION_RECOVERY_BACKUP_CLEANUP_FAILED", "error_type": type(exc).__name__, **recovery_details})
                    raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_BACKUP_CLEANUP_FAILED") from exc
                log_event("DEBUG", "transaction", "transaction.recovery.backup_cleanup.completed", "未使用的排版备份已清理", recovery_details)
            elif (
                state == "committed"
                and source_state == "formatted_match"
                and backup_state == "missing"
                and temporary_state == "missing"
            ):
                log_event(
                    "WARNING",
                    "transaction",
                    "transaction.recovery.backup_missing.discarded",
                    "排版结果已生效但事务备份缺失，结束旧事务",
                    recovery_details,
                )
                try:
                    self._clear_journal()
                except OSError as exc:
                    log_event(
                        "ERROR",
                        "transaction",
                        "transaction.recovery.backup_missing.discard_failed",
                        "备份缺失的旧事务登记清理失败",
                        {
                            "error_code": "WPS_TRANSACTION_RECOVERY_JOURNAL_CLEAR_FAILED",
                            "error_type": type(exc).__name__,
                            **recovery_details,
                        },
                    )
                    raise DocumentTransactionError(
                        "WPS_TRANSACTION_RECOVERY_JOURNAL_CLEAR_FAILED"
                    ) from exc
                log_event(
                    "WARNING",
                    "transaction",
                    "transaction.recovery.backup_missing.discard_completed",
                    "备份缺失的旧事务已结束",
                    recovery_details,
                )
                return
            else:
                log_event(
                    "ERROR", "transaction", "transaction.recovery.committed_state.invalid",
                    "已提交事务文件状态不满足自动恢复条件",
                    {"error_code": "WPS_TRANSACTION_RECOVERY_REQUIRED", **recovery_details},
                )
                raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
        else:
            log_event(
                "ERROR", "transaction", "transaction.recovery.state.invalid",
                "WPS 事务日志状态无效",
                {"error_code": "WPS_TRANSACTION_JOURNAL_INVALID", **recovery_details},
            )
            raise DocumentTransactionError("WPS_TRANSACTION_JOURNAL_INVALID")
        log_event("DEBUG", "transaction", "transaction.recovery.journal_clear.start", "开始清理已恢复的 WPS 事务日志", recovery_details)
        try:
            self._clear_journal()
        except OSError as exc:
            log_event("ERROR", "transaction", "transaction.recovery.journal_clear.failed", "已恢复事务日志清理失败", {"error_code": "WPS_TRANSACTION_RECOVERY_JOURNAL_CLEAR_FAILED", "error_type": type(exc).__name__, **recovery_details})
            raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_JOURNAL_CLEAR_FAILED") from exc
        log_event("DEBUG", "transaction", "transaction.recovery.journal_clear.completed", "已恢复的 WPS 事务日志已清理", recovery_details)
    except DocumentTransactionError as exc:
        log_event(
            "ERROR",
            "transaction",
            "transaction.recovery.failed",
            "WPS 排版事务恢复失败",
            {
                "stage": "file_recovery",
                "error_type": type(exc).__name__,
                "error_code": exc.code,
                **recovery_details,
            },
        )
        raise
    except OSError as exc:
        # Keep the journal intact so closing WPS and restarting can retry.
        log_event(
            "ERROR",
            "transaction",
            "transaction.recovery.failed",
            "WPS 排版事务恢复失败",
            {
                "stage": "file_recovery",
                "error_type": type(exc).__name__,
                "error_code": "WPS_TRANSACTION_RECOVERY_REQUIRED",
                **recovery_details,
            },
        )
        raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED") from exc
    log_event(
        "WARNING",
        "transaction",
        "transaction.recovery.completed",
        "Control Server 启动时已恢复未完成的 WPS 排版事务",
        {"file_id": file_id, **recovery_details},
    )
