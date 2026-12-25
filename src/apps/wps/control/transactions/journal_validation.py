"""Canonical side-effect-free validation of WPS transaction journal facts.

The mutable DocumentTransactionManager remains the only transaction owner.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

def validated_journal_paths(
    payload: dict,
) -> tuple[str, str, str, Path, Path, Optional[Path], Path, Path]:
    operation_id = str(payload.get("operation_id", ""))
    state = str(payload.get("state", ""))
    transaction_mode = str(payload.get("transaction_mode", "replace"))
    command = str(payload.get("command", "apply"))
    if command not in {
        "preview",
        "apply",
        "paper_apply",
        "inspect_letterhead",
        "add_letterhead",
    }:
        raise ValueError("invalid command")
    if len(operation_id) != 32 or any(char not in "0123456789abcdef" for char in operation_id):
        raise ValueError("invalid operation id")
    source = Path(str(payload.get("source_path", ""))).expanduser().resolve()
    target = Path(str(payload.get("target_path", source))).expanduser().resolve()
    temporary = Path(str(payload.get("temporary_path", ""))).expanduser().resolve()
    backup = Path(str(payload.get("backup_path", ""))).expanduser().resolve()
    if transaction_mode == "replace":
        if source.suffix.lower() != ".docx" or target != source:
            raise ValueError("invalid source")
        conversion = None
        expected_temporary = source.with_name(
            f".{source.stem}.docxtool-{operation_id[:12]}.docx"
        )
        expected_backup = source.with_name(
            f".{source.stem}.docxtool-backup-{operation_id[:12]}.docx"
        )
    elif transaction_mode == "legacy_upgrade":
        if source.suffix.lower() not in {".doc", ".wps"}:
            raise ValueError("invalid legacy source")
        if target != source.with_suffix(".docx"):
            raise ValueError("invalid upgrade target")
        conversion = Path(
            str(payload.get("conversion_path", ""))
        ).expanduser().resolve()
        expected_temporary = source.with_name(
            f".{source.stem}.docxtool-{operation_id[:12]}.docx"
        )
        expected_backup = source.with_name(
            f".{source.stem}.docxtool-backup-{operation_id[:12]}{source.suffix.lower()}"
        )
        expected_conversion = source.with_name(
            f".{source.stem}.docxtool-convert-{operation_id[:12]}.docx"
        )
        if conversion != expected_conversion:
            raise ValueError("unexpected conversion path")
    else:
        raise ValueError("invalid transaction mode")
    if temporary != expected_temporary or backup != expected_backup:
        raise ValueError("unexpected transaction paths")
    return (
        operation_id,
        state,
        transaction_mode,
        source,
        target,
        conversion,
        temporary,
        backup,
    )


def journal_hash(payload: dict, name: str, *, optional: bool = False) -> Optional[str]:
    value = payload.get(name)
    if optional and value is None:
        return None
    if not isinstance(value, str) or len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError("invalid journal hash")
    return value


def file_state(path: Path, original: str, formatted: str, hash_file) -> str:
    if not path.is_file():
        return "missing"
    actual = hash_file(path)
    if actual == original:
        return "original_match"
    if actual == formatted:
        return "formatted_match"
    return "unexpected"
