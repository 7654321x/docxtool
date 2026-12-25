from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from docxtool.web import storage_capacity
from docxtool.web import compatibility as web_compatibility


def test_managed_storage_usage_deduplicates_nested_roots(tmp_path) -> None:
    root = tmp_path / "managed"
    nested = root / "nested"
    nested.mkdir(parents=True)
    (root / "one.bin").write_bytes(b"123")
    (nested / "two.bin").write_bytes(b"4567")

    assert storage_capacity.managed_storage_usage_bytes([root, nested]) == 7


def test_root_symlink_is_not_resolved_and_counted_as_managed_storage(tmp_path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    (target / "payload.bin").write_bytes(b"x" * 17)
    link = tmp_path / "managed-link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"directory symlink creation is unavailable: {type(error).__name__}")

    assert link.is_symlink()
    assert storage_capacity.managed_storage_usage_bytes([link]) == 0
    assert storage_capacity.managed_storage_usage_bytes([link, target]) == 17


def test_storage_status_accepts_a_precomputed_readiness_measurement(tmp_path, monkeypatch) -> None:
    root = tmp_path / "managed"
    root.mkdir()
    monkeypatch.setattr(
        storage_capacity,
        "managed_storage_usage_bytes",
        lambda _paths: pytest.fail("precomputed readiness usage must be reused"),
    )
    monkeypatch.setattr(
        storage_capacity.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=1000, used=0, free=1000),
    )

    status = storage_capacity.storage_capacity_status(
        storage_capacity.StorageCapacityPolicy(100, 1),
        [root],
        managed_bytes=17,
    )

    assert status["managed_bytes"] == 17
    assert status["capacity_ok"] is True


def test_root_symlink_detection_does_not_resolve_the_entry(tmp_path, monkeypatch) -> None:
    root = tmp_path / "managed-link"
    monkeypatch.setattr(
        storage_capacity.Path,
        "resolve",
        lambda *_args, **_kwargs: pytest.fail("managed roots must preserve symlink identity"),
    )
    monkeypatch.setattr(
        storage_capacity.Path,
        "is_symlink",
        lambda path: path == root,
    )

    assert storage_capacity.managed_storage_usage_bytes([root]) == 0


def test_storage_measurement_fails_closed_when_root_cannot_be_scanned(tmp_path, monkeypatch) -> None:
    root = tmp_path / "managed"
    root.mkdir()
    monkeypatch.setattr(
        storage_capacity.os,
        "scandir",
        lambda _path: (_ for _ in ()).throw(OSError("scan denied")),
    )

    with pytest.raises(storage_capacity.StorageCapacityMeasurementError) as error:
        storage_capacity.storage_capacity_status(
            storage_capacity.StorageCapacityPolicy(100, 1), [root]
        )

    assert error.value.code == "STORAGE_CAPACITY_MEASUREMENT_FAILED"


def test_storage_measurement_fails_closed_when_managed_file_cannot_be_stated(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "managed"
    root.mkdir()

    class BrokenEntry:
        path = str(root / "locked.bin")

        def is_symlink(self) -> bool:
            return False

        def is_file(self, *, follow_symlinks: bool) -> bool:
            return True

        def stat(self, *, follow_symlinks: bool):
            raise OSError("stat denied")

    monkeypatch.setattr(storage_capacity.os, "scandir", lambda _path: [BrokenEntry()])

    with pytest.raises(storage_capacity.StorageCapacityMeasurementError) as error:
        storage_capacity.managed_storage_usage_bytes([root])

    assert error.value.code == "STORAGE_CAPACITY_MEASUREMENT_FAILED"


def test_storage_measurement_fails_closed_when_disk_free_space_cannot_be_read(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "managed"
    root.mkdir()
    monkeypatch.setattr(
        storage_capacity.shutil,
        "disk_usage",
        lambda _path: (_ for _ in ()).throw(OSError("disk usage denied")),
    )

    with pytest.raises(storage_capacity.StorageCapacityMeasurementError) as error:
        storage_capacity.storage_capacity_status(
            storage_capacity.StorageCapacityPolicy(100, 1), [root]
        )

    assert error.value.code == "STORAGE_CAPACITY_MEASUREMENT_FAILED"


def test_storage_reservations_prevent_concurrent_overcommit(tmp_path, monkeypatch) -> None:
    root = tmp_path / "managed"
    root.mkdir()
    monkeypatch.setattr(
        storage_capacity.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=1000, used=0, free=1000),
    )
    policy = storage_capacity.StorageCapacityPolicy(10, 1)

    storage_capacity.reserve_storage("one", 6, policy=policy, paths=[root])
    try:
        with pytest.raises(storage_capacity.StorageCapacityError):
            storage_capacity.reserve_storage("two", 5, policy=policy, paths=[root])
    finally:
        storage_capacity.release_storage("one")

    storage_capacity.reserve_storage("two", 5, policy=policy, paths=[root])
    storage_capacity.release_storage("two")


def test_storage_capacity_rejects_low_free_space(tmp_path, monkeypatch) -> None:
    root = tmp_path / "managed"
    root.mkdir()
    monkeypatch.setattr(
        storage_capacity.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=100, used=95, free=5),
    )
    status = storage_capacity.storage_capacity_status(
        storage_capacity.StorageCapacityPolicy(100, 5), [root], incoming_bytes=1
    )

    assert status["capacity_ok"] is True
    assert status["free_space_ok"] is False
    assert status["ok"] is False


def test_storage_reservations_also_protect_the_minimum_free_watermark(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "managed"
    root.mkdir()
    monkeypatch.setattr(
        storage_capacity.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=100, used=85, free=15),
    )
    policy = storage_capacity.StorageCapacityPolicy(100, 5)

    storage_capacity.reserve_storage("free-one", 6, policy=policy, paths=[root])
    try:
        with pytest.raises(storage_capacity.StorageCapacityError):
            storage_capacity.reserve_storage("free-two", 5, policy=policy, paths=[root])
    finally:
        storage_capacity.release_storage("free-one")


def test_finished_output_converts_reservation_and_cleans_only_current_output(
    monkeypatch, caplog,
) -> None:
    events = []
    monkeypatch.setattr(
        web_compatibility,
        "_storage_release",
        lambda reservation_id: events.append(("release", reservation_id)),
        raising=False,
    )
    monkeypatch.setattr(
        web_compatibility,
        "_storage_capacity_status",
        lambda _policy, _paths: {
            "ok": False,
            "capacity_ok": False,
            "free_space_ok": True,
        },
        raising=False,
    )
    monkeypatch.setattr(
        web_compatibility,
        "_cleanup_output_path",
        lambda path: events.append(("cleanup", path)),
        raising=False,
    )
    monkeypatch.setattr(web_compatibility, "_STORAGE_CAPACITY_POLICY", object(), raising=False)
    monkeypatch.setattr(web_compatibility, "_managed_storage_paths", lambda: [], raising=False)

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        result = web_compatibility._validate_task_output_capacity(
            {
                "status": "done",
                "output_path": "outputs/current/result.docx",
                "output_filename": "result.docx",
            },
            reservation_id="process:task-1",
        )

    assert any(getattr(record, "event", "") == "web.storage_capacity.output_rejected" for record in caplog.records)
    assert events == [
        ("release", "process:task-1"),
        ("cleanup", "outputs/current/result.docx"),
    ]
    assert result["status"] == "error"
    assert result["error_code"] == "STORAGE_CAPACITY_EXCEEDED"
    assert result["output_path"] == ""


def test_finished_output_rejects_when_capacity_measurement_fails(monkeypatch, caplog) -> None:
    events = []
    monkeypatch.setattr(
        web_compatibility,
        "_storage_release",
        lambda reservation_id: events.append(("release", reservation_id)),
        raising=False,
    )
    monkeypatch.setattr(
        web_compatibility,
        "_storage_capacity_status",
        lambda _policy, _paths: (_ for _ in ()).throw(
            storage_capacity.StorageCapacityMeasurementError(
                "STORAGE_CAPACITY_MEASUREMENT_FAILED"
            )
        ),
        raising=False,
    )
    monkeypatch.setattr(
        web_compatibility,
        "_cleanup_output_path",
        lambda path: events.append(("cleanup", path)),
        raising=False,
    )
    monkeypatch.setattr(web_compatibility, "_STORAGE_CAPACITY_POLICY", object(), raising=False)
    monkeypatch.setattr(web_compatibility, "_managed_storage_paths", lambda: [], raising=False)
    monkeypatch.setattr(
        web_compatibility,
        "_responses_storage_capacity_error",
        lambda code: (code, "存储状态无法确认", 503),
        raising=False,
    )

    with caplog.at_level(logging.DEBUG, logger="docx_tool"):
        result = web_compatibility._validate_task_output_capacity(
            {
                "status": "done",
                "output_path": "outputs/current/result.docx",
                "output_filename": "result.docx",
            },
            reservation_id="process:task-1",
        )

    assert any(getattr(record, "event", "") == "web.storage_capacity.output_measurement.failed" for record in caplog.records)
    assert events == [
        ("release", "process:task-1"),
        ("cleanup", "outputs/current/result.docx"),
    ]
    assert result["error_code"] == "STORAGE_CAPACITY_MEASUREMENT_FAILED"
    assert result["output_path"] == ""
