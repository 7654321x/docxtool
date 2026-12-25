from __future__ import annotations

from datetime import datetime
import logging
import os
import threading
import time

from docxtool.web import server_metrics


def test_cpu_percent_uses_real_counter_delta():
    assert server_metrics._cpu_percent_from_counters((100, 50), (200, 130)) == 20.0
    assert server_metrics._cpu_percent_from_counters((100, 50), (100, 50)) is None
    assert server_metrics._cpu_percent_from_counters(None, (200, 130)) is None


def test_cpu_counters_exclude_guest_ticks_already_counted_in_user_time(tmp_path):
    stat_path = tmp_path / "stat"
    stat_path.write_text("cpu 100 0 20 80 0 0 0 0 100 50\n", encoding="ascii")
    assert server_metrics._read_cpu_counters(stat_path) == (200, 80)


def test_linux_memory_and_process_rss_are_read_from_proc(tmp_path):
    proc_root = tmp_path / "proc"
    (proc_root / "self").mkdir(parents=True)
    (proc_root / "meminfo").write_text(
        "MemTotal:       100000 kB\nMemAvailable:    25000 kB\n",
        encoding="ascii",
    )
    (proc_root / "self" / "status").write_text(
        "Name:\tpython\nVmRSS:\t5120 kB\n",
        encoding="ascii",
    )

    memory = server_metrics._memory_metrics(proc_root)
    assert memory == {
        "total_bytes": 102400000,
        "used_bytes": 76800000,
        "percent": 75.0,
    }
    assert server_metrics._process_rss_bytes(proc_root) == 5120 * 1024


def test_collect_system_metrics_uses_real_paths_and_runtime_state(tmp_path, monkeypatch):
    proc_root = tmp_path / "proc"
    (proc_root / "self").mkdir(parents=True)
    (proc_root / "meminfo").write_text(
        "MemTotal: 100000 kB\nMemAvailable: 25000 kB\n",
        encoding="ascii",
    )
    (proc_root / "self" / "status").write_text("VmRSS: 5120 kB\n", encoding="ascii")

    web_db = tmp_path / "web.db"
    web_db.write_bytes(b"w" * 100)
    (tmp_path / "web.db-wal").write_bytes(b"x" * 20)
    wps_db = tmp_path / "wps.db"
    wps_db.write_bytes(b"p" * 200)

    logs = tmp_path / "logs"
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    logs.mkdir()
    uploads.mkdir()
    outputs.mkdir()
    (logs / "server.log").write_bytes(b"l" * 30)
    (uploads / "input.docx").write_bytes(b"i" * 40)
    (outputs / "result.docx").write_bytes(b"o" * 50)

    samples = iter(((100, 50), (200, 100)))
    monkeypatch.setattr(server_metrics, "_read_cpu_counters", lambda _path: next(samples))

    class AliveWorker:
        def is_alive(self):
            return True

    now = time.mktime(datetime(2026, 11, 30, 1, 0, 0).timetuple())
    snapshot = server_metrics.collect_system_metrics(
        web_database_path=web_db,
        wps_database_path=wps_db,
        log_directory=logs,
        upload_directory=uploads,
        output_directory=outputs,
        runtime={
            "version": "8.0.5",
            "build_version": "build-1",
            "git_revision": "revision-1",
            "started_at": "2026-11-30 00:59:00",
            "max_workers": 1,
            "max_queue": 10,
            "queued": 2,
            "processing": 1,
        },
        readiness={
            "ok": False,
            "checks": {
                "database": True,
                "wps_database": False,
                "wps_format_config": True,
                "output_dir": True,
                "log_dir": True,
                "storage_capacity": True,
                "storage_free_space": True,
            },
        },
        worker_threads=[AliveWorker()],
        workers_lock=threading.Lock(),
        proc_root=proc_root,
        cpu_sample_interval=0,
        sleep=lambda _seconds: None,
        now=now,
    )

    assert snapshot["resources"]["cpu_percent"] == 50.0
    assert snapshot["resources"]["cpu_cores"] == os.cpu_count()
    assert snapshot["resources"]["memory_percent"] == 75.0
    assert snapshot["resources"]["process_rss_bytes"] == 5120 * 1024
    assert snapshot["resources"]["disk_total_bytes"] is not None
    assert snapshot["services"]["web_database"] is True
    assert snapshot["services"]["wps_database"] is False
    assert snapshot["services"]["wps_format_config"] is True
    assert snapshot["workers"] == {"ok": True, "alive_count": 1, "expected_count": 1}
    assert snapshot["queue"] == {
        "queued": 2,
        "processing": 1,
        "capacity": 10,
        "utilization_percent": 20.0,
    }
    assert snapshot["storage"] == {
        "web_database_bytes": 100,
        "web_database_wal_bytes": 20,
        "wps_database_bytes": 200,
        "wps_database_wal_bytes": 0,
        "log_directory_bytes": 30,
        "file_storage_bytes": 90,
    }
    assert snapshot["runtime"]["version"] == "8.0.5"
    assert snapshot["runtime"]["uptime_seconds"] == 60
    assert snapshot["readiness_ok"] is False


def test_directory_size_uses_short_lived_cache(tmp_path, monkeypatch):
    calls = []
    clock = [0.0]
    monkeypatch.setattr(server_metrics.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        server_metrics,
        "managed_storage_usage_bytes",
        lambda paths: calls.append(tuple(paths)) or len(calls) * 100,
    )
    with server_metrics._DIRECTORY_SIZE_CACHE_LOCK:
        server_metrics._DIRECTORY_SIZE_CACHE.clear()

    path = str(tmp_path / "managed")
    assert server_metrics._cached_directory_size((path,)) == 100
    clock[0] = 1.0
    assert server_metrics._cached_directory_size((path,)) == 100
    assert len(calls) == 1

    clock[0] = server_metrics._DIRECTORY_SIZE_CACHE_TTL_SECONDS + 1
    assert server_metrics._cached_directory_size((path,)) == 200
    assert len(calls) == 2


def test_directory_cache_reuses_each_root_across_readiness_and_metrics_groups(
    tmp_path, monkeypatch
):
    calls = []
    sizes = {"logs": 30, "uploads": 40, "outputs": 50}
    monkeypatch.setattr(server_metrics.time, "monotonic", lambda: 0.0)
    monkeypatch.setattr(
        server_metrics,
        "managed_storage_usage_bytes",
        lambda paths: calls.append(tuple(paths)) or sizes[next(iter(paths)).name],
    )
    with server_metrics._DIRECTORY_SIZE_CACHE_LOCK:
        server_metrics._DIRECTORY_SIZE_CACHE.clear()

    logs = tmp_path / "logs"
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"

    assert server_metrics._cached_directory_size((logs, uploads, outputs)) == 120
    assert server_metrics._cached_directory_size((logs,)) == 30
    assert server_metrics._cached_directory_size((uploads, outputs)) == 90
    assert len(calls) == 3


def test_unavailable_proc_and_storage_metrics_are_unknown(tmp_path, monkeypatch):
    missing_proc = tmp_path / "missing-proc"
    monkeypatch.setattr(
        server_metrics,
        "managed_storage_usage_bytes",
        lambda _paths: (_ for _ in ()).throw(
            server_metrics.StorageCapacityMeasurementError("measurement failed")
        ),
    )
    with server_metrics._DIRECTORY_SIZE_CACHE_LOCK:
        server_metrics._DIRECTORY_SIZE_CACHE.clear()

    snapshot = server_metrics.collect_system_metrics(
        web_database_path=tmp_path / "missing-web.db",
        wps_database_path=tmp_path / "missing-wps.db",
        log_directory=tmp_path / "logs",
        upload_directory=tmp_path / "uploads",
        output_directory=tmp_path / "outputs",
        runtime={"max_workers": 0, "max_queue": 0, "queued": 0, "processing": 0},
        readiness={"checks": {}},
        worker_threads=[],
        workers_lock=threading.Lock(),
        proc_root=missing_proc,
        now=1000,
    )

    assert snapshot["resources"]["cpu_percent"] is None
    assert snapshot["resources"]["memory_total_bytes"] is None
    assert snapshot["resources"]["process_rss_bytes"] is None
    assert snapshot["storage"]["web_database_bytes"] is None
    assert snapshot["storage"]["log_directory_bytes"] is None
    assert snapshot["storage"]["file_storage_bytes"] is None


def test_empty_system_metrics_is_renderable_with_unknown_values():
    snapshot = server_metrics.empty_system_metrics(collected_at=1000)
    assert snapshot["collection_error"] is True
    assert snapshot["resources"]["cpu_percent"] is None
    assert snapshot["services"]["web_database"] is None
    assert snapshot["queue"]["queued"] is None


def test_storage_metric_failures_log_safe_diagnostics(monkeypatch, tmp_path, caplog):
    def fail_size(_path):
        raise PermissionError("private database path")

    def fail_disk_usage(_path):
        raise OSError("private mount path")

    def fail_directory_size(_paths):
        raise server_metrics.StorageCapacityMeasurementError("private storage path")

    monkeypatch.setattr(server_metrics.os.path, "getsize", fail_size)
    monkeypatch.setattr(server_metrics.shutil, "disk_usage", fail_disk_usage)
    monkeypatch.setattr(server_metrics, "managed_storage_usage_bytes", fail_directory_size)
    with server_metrics._DIRECTORY_SIZE_CACHE_LOCK:
        server_metrics._DIRECTORY_SIZE_CACHE.clear()

    with caplog.at_level(logging.DEBUG, logger="docx_tool.web.server_metrics"):
        assert server_metrics._file_size(tmp_path / "private.db") is None
        assert server_metrics._disk_metrics(tmp_path)["total_bytes"] is None
        assert server_metrics._cached_directory_size((tmp_path / "private-managed",)) is None

    expected_events = {
        "web.server_metrics.file_size.failed",
        "web.server_metrics.disk_usage.failed",
        "web.server_metrics.directory_size.failed",
    }
    failures = [record for record in caplog.records if getattr(record, "event", "") in expected_events]
    assert {record.event for record in failures} == expected_events
    assert "private database path" not in caplog.text
    assert "private mount path" not in caplog.text
    assert "private storage path" not in caplog.text
    assert str(tmp_path) not in caplog.text
