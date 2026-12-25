"""Read-only host, process, service, and storage metrics for the admin workspace."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
import logging
import os
from pathlib import Path
import shutil
import threading
import time
from typing import Callable

from docxtool.document.diagnostics import log_event
from docxtool.web.storage_capacity import (
    StorageCapacityMeasurementError,
    managed_storage_usage_bytes,
    normalize_managed_storage_roots,
)
from docxtool.web.task_worker import worker_readiness


_LOGGER = logging.getLogger("docx_tool.web.server_metrics")

_DIRECTORY_SIZE_CACHE_TTL_SECONDS = 30.0
_DIRECTORY_SIZE_CACHE: dict[tuple[str, ...], tuple[float, int]] = {}
_DIRECTORY_SIZE_CACHE_LOCK = threading.Lock()


def _read_cpu_counters(path: str | os.PathLike[str]) -> tuple[int, int] | None:
    try:
        line = Path(path).read_text(encoding="ascii").splitlines()[0]
        fields = line.split()
        if not fields or fields[0] != "cpu" or len(fields) < 5:
            return None
        values = [int(value) for value in fields[1:9]]
    except (OSError, IndexError, ValueError):
        return None
    total = sum(values)
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    return total, idle


def _cpu_percent_from_counters(
    first: tuple[int, int] | None,
    second: tuple[int, int] | None,
) -> float | None:
    if first is None or second is None:
        return None
    total_delta = second[0] - first[0]
    idle_delta = second[1] - first[1]
    if total_delta <= 0 or idle_delta < 0:
        return None
    used = max(0, min(total_delta, total_delta - idle_delta))
    return round(used * 100.0 / total_delta, 1)


def _cpu_usage_percent(
    proc_root: str | os.PathLike[str],
    *,
    sample_interval: float = 0.1,
    sleep: Callable[[float], None] = time.sleep,
) -> float | None:
    stat_path = Path(proc_root) / "stat"
    first = _read_cpu_counters(stat_path)
    if first is None:
        return None
    sleep(max(0.0, float(sample_interval)))
    second = _read_cpu_counters(stat_path)
    return _cpu_percent_from_counters(first, second)


def _memory_metrics(proc_root: str | os.PathLike[str]) -> dict[str, int | float | None]:
    values: dict[str, int] = {}
    try:
        for line in (Path(proc_root) / "meminfo").read_text(encoding="ascii").splitlines():
            key, separator, remainder = line.partition(":")
            if not separator or key not in {"MemTotal", "MemAvailable"}:
                continue
            parts = remainder.split()
            if parts:
                values[key] = int(parts[0]) * 1024
    except (OSError, ValueError):
        return {"total_bytes": None, "used_bytes": None, "percent": None}

    total = values.get("MemTotal")
    available = values.get("MemAvailable")
    if total is None or available is None or total <= 0:
        return {"total_bytes": None, "used_bytes": None, "percent": None}
    used = max(0, min(total, total - available))
    return {
        "total_bytes": total,
        "used_bytes": used,
        "percent": round(used * 100.0 / total, 1),
    }


def _process_rss_bytes(proc_root: str | os.PathLike[str]) -> int | None:
    try:
        lines = (Path(proc_root) / "self" / "status").read_text(encoding="ascii").splitlines()
        for line in lines:
            if line.startswith("VmRSS:"):
                parts = line.split()
                return int(parts[1]) * 1024 if len(parts) >= 2 else None
    except (OSError, ValueError, IndexError):
        return None
    return None


def _file_size(path: str | os.PathLike[str], *, missing_is_zero: bool = False) -> int | None:
    try:
        return int(os.path.getsize(path))
    except FileNotFoundError:
        return 0 if missing_is_zero else None
    except OSError as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.server_metrics.file_size.failed",
            "服务器监控读取文件大小失败，指标显示为未知",
            module="web",
            component="server_metrics",
            fields={"stage": "file_size"},
            error=exc,
        )
        return None


def _disk_metrics(path: str | os.PathLike[str]) -> dict[str, int | float | None]:
    probe = Path(path or ".")
    if probe.is_file():
        probe = probe.parent
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(str(probe))
    except OSError as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.server_metrics.disk_usage.failed",
            "服务器磁盘容量读取失败，磁盘指标显示为未知",
            module="web",
            component="server_metrics",
            fields={"stage": "disk_usage"},
            error=exc,
        )
        return {"total_bytes": None, "used_bytes": None, "free_bytes": None, "percent": None}
    percent = round(usage.used * 100.0 / usage.total, 1) if usage.total else None
    return {
        "total_bytes": int(usage.total),
        "used_bytes": int(usage.used),
        "free_bytes": int(usage.free),
        "percent": percent,
    }


def _cached_directory_size(paths: tuple[str | os.PathLike[str], ...]) -> int | None:
    roots = normalize_managed_storage_roots(paths)
    if not roots:
        return 0

    total = 0
    for root in roots:
        key = (str(root),)
        now = time.monotonic()
        with _DIRECTORY_SIZE_CACHE_LOCK:
            cached = _DIRECTORY_SIZE_CACHE.get(key)
            if cached is not None and now - cached[0] < _DIRECTORY_SIZE_CACHE_TTL_SECONDS:
                total += cached[1]
                continue

        try:
            size = managed_storage_usage_bytes((root,))
        except StorageCapacityMeasurementError as exc:
            log_event(
                _LOGGER,
                logging.WARNING,
                "web.server_metrics.directory_size.failed",
                "服务器托管目录容量读取失败，目录指标显示为未知",
                module="web",
                component="server_metrics",
                fields={"stage": "managed_directory_size"},
                error=exc,
            )
            return None

        with _DIRECTORY_SIZE_CACHE_LOCK:
            _DIRECTORY_SIZE_CACHE[key] = (time.monotonic(), int(size))
        total += int(size)
    return total


def _uptime_seconds(started_at: object, now: float) -> int | None:
    value = str(started_at or "").strip()
    if not value:
        return None
    try:
        started = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        return max(0, int(now - time.mktime(started.timetuple())))
    except (ValueError, OverflowError, OSError):
        return None


def collect_system_metrics(
    *,
    web_database_path: str | os.PathLike[str],
    wps_database_path: str | os.PathLike[str],
    log_directory: str | os.PathLike[str],
    upload_directory: str | os.PathLike[str],
    output_directory: str | os.PathLike[str],
    runtime: Mapping[str, object],
    readiness: Mapping[str, object],
    worker_threads: list,
    workers_lock,
    proc_root: str | os.PathLike[str] = "/proc",
    cpu_sample_interval: float = 0.1,
    sleep: Callable[[float], None] = time.sleep,
    now: float | None = None,
) -> dict[str, object]:
    """Collect one live snapshot without writing to databases or managed storage."""
    collected_at = time.time() if now is None else float(now)
    memory = _memory_metrics(proc_root)
    disk = _disk_metrics(web_database_path)
    checks = dict(readiness.get("checks") or {})
    max_workers = int(runtime.get("max_workers", 0) or 0)
    worker_state = worker_readiness(worker_threads, max_workers, workers_lock)
    queued = int(runtime.get("queued", 0) or 0)
    processing = int(runtime.get("processing", 0) or 0)
    max_queue = int(runtime.get("max_queue", 0) or 0)

    return {
        "collected_at": datetime.fromtimestamp(collected_at).strftime("%Y-%m-%d %H:%M:%S"),
        "resources": {
            "cpu_percent": _cpu_usage_percent(
                proc_root,
                sample_interval=cpu_sample_interval,
                sleep=sleep,
            ),
            "cpu_cores": os.cpu_count(),
            "memory_total_bytes": memory["total_bytes"],
            "memory_used_bytes": memory["used_bytes"],
            "memory_percent": memory["percent"],
            "process_rss_bytes": _process_rss_bytes(proc_root),
            "disk_total_bytes": disk["total_bytes"],
            "disk_used_bytes": disk["used_bytes"],
            "disk_free_bytes": disk["free_bytes"],
            "disk_percent": disk["percent"],
        },
        "services": {
            "web_database": checks.get("database"),
            "wps_database": checks.get("wps_database"),
            "wps_format_config": checks.get("wps_format_config"),
            "workers": worker_state["ok"],
            "output_directory": checks.get("output_dir"),
            "log_directory": checks.get("log_dir"),
            "storage_capacity": checks.get("storage_capacity"),
            "storage_free_space": checks.get("storage_free_space"),
        },
        "workers": worker_state,
        "queue": {
            "queued": queued,
            "processing": processing,
            "capacity": max_queue,
            "utilization_percent": round(queued * 100.0 / max_queue, 1) if max_queue > 0 else None,
        },
        "storage": {
            "web_database_bytes": _file_size(web_database_path),
            "web_database_wal_bytes": _file_size(os.fspath(web_database_path) + "-wal", missing_is_zero=True),
            "wps_database_bytes": _file_size(wps_database_path),
            "wps_database_wal_bytes": _file_size(os.fspath(wps_database_path) + "-wal", missing_is_zero=True),
            "log_directory_bytes": _cached_directory_size((log_directory,)),
            "file_storage_bytes": _cached_directory_size((upload_directory, output_directory)),
        },
        "runtime": {
            "version": runtime.get("version") or runtime.get("package_version"),
            "build_version": runtime.get("build_version"),
            "git_revision": runtime.get("git_revision"),
            "started_at": runtime.get("started_at"),
            "uptime_seconds": _uptime_seconds(runtime.get("started_at"), collected_at),
        },
        "readiness_ok": readiness.get("ok"),
    }


def empty_system_metrics(*, collected_at: float | None = None) -> dict[str, object]:
    """Return a renderable all-unknown snapshot when collection cannot start."""
    timestamp = time.time() if collected_at is None else float(collected_at)
    unknown = None
    return {
        "collected_at": datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S"),
        "resources": {
            "cpu_percent": unknown,
            "cpu_cores": unknown,
            "memory_total_bytes": unknown,
            "memory_used_bytes": unknown,
            "memory_percent": unknown,
            "process_rss_bytes": unknown,
            "disk_total_bytes": unknown,
            "disk_used_bytes": unknown,
            "disk_free_bytes": unknown,
            "disk_percent": unknown,
        },
        "services": {
            "web_database": unknown,
            "wps_database": unknown,
            "wps_format_config": unknown,
            "workers": unknown,
            "output_directory": unknown,
            "log_directory": unknown,
            "storage_capacity": unknown,
            "storage_free_space": unknown,
        },
        "workers": {"ok": unknown, "alive_count": unknown, "expected_count": unknown},
        "queue": {
            "queued": unknown,
            "processing": unknown,
            "capacity": unknown,
            "utilization_percent": unknown,
        },
        "storage": {
            "web_database_bytes": unknown,
            "web_database_wal_bytes": unknown,
            "wps_database_bytes": unknown,
            "wps_database_wal_bytes": unknown,
            "log_directory_bytes": unknown,
            "file_storage_bytes": unknown,
        },
        "runtime": {
            "version": unknown,
            "build_version": unknown,
            "git_revision": unknown,
            "started_at": unknown,
            "uptime_seconds": unknown,
        },
        "readiness_ok": unknown,
        "collection_error": True,
    }
