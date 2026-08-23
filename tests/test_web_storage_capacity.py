from __future__ import annotations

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
    monkeypatch,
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

    result = web_compatibility._validate_task_output_capacity(
        {
            "status": "done",
            "output_path": "outputs/current/result.docx",
            "output_filename": "result.docx",
        },
        reservation_id="process:task-1",
    )

    assert events == [
        ("release", "process:task-1"),
        ("cleanup", "outputs/current/result.docx"),
    ]
    assert result["status"] == "error"
    assert result["error_code"] == "STORAGE_CAPACITY_EXCEEDED"
    assert result["output_path"] == ""
