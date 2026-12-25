"""Permanent-storage admission checks without deleting accepted user files."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import threading
from typing import Iterable


@dataclass(frozen=True)
class StorageCapacityPolicy:
    max_managed_bytes: int
    min_free_bytes: int


class StorageCapacityError(RuntimeError):
    code = "STORAGE_CAPACITY_EXCEEDED"


class StorageCapacityMeasurementError(StorageCapacityError):
    code = "STORAGE_CAPACITY_MEASUREMENT_FAILED"


_RESERVATIONS: dict[str, int] = {}
_RESERVATIONS_LOCK = threading.RLock()


def normalize_managed_storage_roots(
    paths: Iterable[str | os.PathLike[str]],
) -> list[Path]:
    """Normalize lexical absolute paths without resolving away root symlinks."""
    candidates = sorted(
        {
            Path(os.path.abspath(os.fspath(Path(path).expanduser())))
            for path in paths
            if str(path)
        },
        key=lambda item: (len(item.parts), str(item).lower()),
    )
    roots: list[Path] = []
    for candidate in candidates:
        if any(candidate == root or root in candidate.parents for root in roots if root.is_dir()):
            continue
        roots.append(candidate)
    return roots


def _path_size(path: Path) -> int:
    try:
        if path.is_symlink():
            return 0
        if path.is_file():
            return int(path.stat().st_size)
        if not path.is_dir():
            return 0
    except OSError as error:
        raise StorageCapacityMeasurementError(
            StorageCapacityMeasurementError.code
        ) from error
    total = 0
    try:
        entries = list(os.scandir(path))
    except OSError as error:
        raise StorageCapacityMeasurementError(
            StorageCapacityMeasurementError.code
        ) from error
    for entry in entries:
        try:
            if entry.is_symlink():
                continue
            if entry.is_file(follow_symlinks=False):
                total += int(entry.stat(follow_symlinks=False).st_size)
            elif entry.is_dir(follow_symlinks=False):
                total += _path_size(Path(entry.path))
        except OSError as error:
            raise StorageCapacityMeasurementError(
                StorageCapacityMeasurementError.code
            ) from error
    return total


def managed_storage_usage_bytes(paths: Iterable[str | os.PathLike[str]]) -> int:
    """Return the total size of unique managed roots without following links."""
    return sum(_path_size(path) for path in normalize_managed_storage_roots(paths))


def _disk_probe_path(path: Path) -> Path:
    current = path
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


def storage_capacity_status(
    policy: StorageCapacityPolicy,
    paths: Iterable[str | os.PathLike[str]],
    incoming_bytes: int = 0,
    *,
    managed_bytes: int | None = None,
) -> dict[str, int | bool]:
    """Calculate managed-capacity and free-space admission for one write.

    Admission callers omit managed_bytes and always receive a fresh measurement;
    readiness may supply its short-lived monitoring snapshot.
    """
    roots = normalize_managed_storage_roots(paths)
    if managed_bytes is None:
        managed_bytes = managed_storage_usage_bytes(roots)
    else:
        managed_bytes = max(0, int(managed_bytes))
    with _RESERVATIONS_LOCK:
        reserved_bytes = sum(_RESERVATIONS.values())
    free_values = []
    for root in roots:
        try:
            free_values.append(int(shutil.disk_usage(_disk_probe_path(root)).free))
        except OSError as error:
            raise StorageCapacityMeasurementError(
                StorageCapacityMeasurementError.code
            ) from error
    free_bytes = min(free_values) if free_values else 0
    projected_managed = managed_bytes + reserved_bytes + max(0, int(incoming_bytes))
    projected_free = free_bytes - reserved_bytes - max(0, int(incoming_bytes))
    capacity_ok = projected_managed <= policy.max_managed_bytes
    free_space_ok = projected_free >= policy.min_free_bytes
    return {
        "ok": capacity_ok and free_space_ok,
        "capacity_ok": capacity_ok,
        "free_space_ok": free_space_ok,
        "managed_bytes": managed_bytes,
        "reserved_bytes": reserved_bytes,
        "incoming_bytes": max(0, int(incoming_bytes)),
        "max_managed_bytes": policy.max_managed_bytes,
        "free_bytes": free_bytes,
        "min_free_bytes": policy.min_free_bytes,
    }


def reserve_storage(
    reservation_id: str,
    incoming_bytes: int,
    *,
    policy: StorageCapacityPolicy,
    paths: Iterable[str | os.PathLike[str]],
) -> dict[str, int | bool]:
    """Atomically reserve one admitted upload against all concurrent requests."""
    if not reservation_id or incoming_bytes <= 0:
        raise ValueError("STORAGE_RESERVATION_INVALID")
    with _RESERVATIONS_LOCK:
        if reservation_id in _RESERVATIONS:
            raise ValueError("STORAGE_RESERVATION_DUPLICATE")
        status = storage_capacity_status(policy, paths, incoming_bytes)
        if not status["ok"]:
            raise StorageCapacityError(StorageCapacityError.code)
        _RESERVATIONS[reservation_id] = int(incoming_bytes)
        return status


def release_storage(reservation_id: str) -> None:
    """Release an upload or processing reservation; missing IDs are idempotent."""
    with _RESERVATIONS_LOCK:
        _RESERVATIONS.pop(reservation_id, None)
