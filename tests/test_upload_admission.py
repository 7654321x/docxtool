"""聚焦测试：上传容量提前准入 (Admission Reservation) 与并发原子性。"""

import threading
from collections import OrderedDict
from unittest.mock import MagicMock

import pytest

from docxtool.web.task_queue import (
    try_reserve_task_slot,
    release_task_reservation,
    enqueue_task,
)
from docxtool.web.upload_route_handlers import handle_upload_raw


def test_try_reserve_task_slot_blocks_when_full():
    """当 active + queued + reservations >= max_queue 时，try_reserve 必须返回 False。"""
    queue_cond = threading.Condition()
    task_queue = OrderedDict({"t1": (), "t2": ()})
    reservations = {"r1", "r2"}
    max_queue = 4

    assert not try_reserve_task_slot(queue_cond, task_queue, lambda: 0, reservations, max_queue, "new_task")
    assert "new_task" not in reservations


def test_try_reserve_task_slot_succeeds_when_capacity_available():
    """有空余槽位时，原子预占成功并加入 reservations。"""
    queue_cond = threading.Condition()
    task_queue = OrderedDict({"t1": ()})
    reservations = set()
    max_queue = 4

    assert try_reserve_task_slot(queue_cond, task_queue, lambda: 1, reservations, max_queue, "r1")
    assert "r1" in reservations


def test_atomic_reservation_race_condition():
    """两个线程并发竞争最后 1 个 slot，只有 1 个成功。"""
    queue_cond = threading.Condition()
    task_queue = OrderedDict()
    reservations = set()
    max_queue = 1
    results = []

    def attempt(name):
        res = try_reserve_task_slot(queue_cond, task_queue, lambda: 0, reservations, max_queue, name)
        results.append(res)

    t1 = threading.Thread(target=attempt, args=("thread1",))
    t2 = threading.Thread(target=attempt, args=("thread2",))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert results.count(True) == 1
    assert results.count(False) == 1
    assert len(reservations) == 1


def test_release_task_reservation():
    """释放预占槽位后，后续请求可成功预占。"""
    queue_cond = threading.Condition()
    task_queue = OrderedDict()
    reservations = {"r1"}
    max_queue = 1

    assert not try_reserve_task_slot(queue_cond, task_queue, lambda: 0, reservations, max_queue, "r2")
    release_task_reservation(queue_cond, reservations, "r1")
    assert len(reservations) == 0
    assert try_reserve_task_slot(queue_cond, task_queue, lambda: 0, reservations, max_queue, "r2")


def test_enqueue_task_consumes_reservation_atomically():
    """成功入队时，reservation 被原子移除，不造成槽位泄漏。"""
    queue_cond = threading.Condition()
    task_queue = OrderedDict()
    reservations = {"task_123"}
    tasks = {}
    tasks_lock = threading.Lock()
    max_queue = 2

    enqueue_task(
        "task_123",
        "dummy.docx",
        "doc.docx",
        "127.0.0.1",
        "ua",
        task_queue=task_queue,
        queue_cond=queue_cond,
        tasks=tasks,
        tasks_lock=tasks_lock,
        max_queue=max_queue,
        active_count=lambda: 0,
        record_task_queued=lambda *args, **kwargs: None,
        task_queue_info=lambda t_id: {"queue_ahead": 0},
        task_processing_options=lambda c, m: "",
        prune_task_cache=lambda: None,
        reservations=reservations,
    )

    assert "task_123" not in reservations
    assert "task_123" in task_queue


def test_handle_upload_raw_rejects_with_503_before_reading_body_when_full():
    """当队列满时，handle_upload_raw 在读取 request body 之前立即返回 503，不调用 read_exact_to_file。"""
    handler = MagicMock()
    handler.headers = {"Content-Length": "100"}
    handler.client_address = ("127.0.0.1", 12345)

    read_mock = MagicMock()
    validate_mock = MagicMock()

    handle_upload_raw(
        handler=handler,
        logger=MagicMock(),
        max_size=1000,
        is_ip_banned=lambda ip: False,
        upload_limit_exceeded=lambda ip: False,
        allow_upload=lambda ip: True,
        principal=lambda h, addr: {"owner_id": "u1"},
        client_ip=lambda h, addr: "127.0.0.1",
        upload_ip_banned_error=lambda: ("IP_BANNED", "", 403),
        upload_limit_exceeded_error=lambda: ("LIMIT", "", 429),
        upload_rate_limited_error=lambda: ("RATE", "", 429),
        upload_request_meta=lambda h: {},
        decode_format_config=lambda h: None,
        format_config_error_type=ValueError,
        validate_requested_processing_mode=lambda c, m: None,
        new_task_id=lambda: "t_full",
        task_upload_dir=lambda t: "dummy_dir",
        task_upload_input_path=lambda t, n: "dummy_path",
        upload_read_timeout_seconds=10,
        read_exact_to_file=read_mock,
        timeout_errors=(TimeoutError,),
        cleanup_incomplete_upload=lambda t, p: None,
        upload_timeout_error=lambda: ("TIMEOUT", "", 504),
        upload_failed_error=lambda: ("FAILED", "", 500),
        incomplete_upload_error=lambda: ("INCOMPLETE", "", 400),
        validate_docx_upload=validate_mock,
        docx_validation_error_type=ValueError,
        docx_validation_limits={},
        detect_docx_complexity=lambda p: [],
        ensure_workers_started=lambda: None,
        enqueue_task=lambda *args, **kwargs: {},
        queue_full_error=lambda e: ("QUEUE_FULL", "服务器繁忙，请稍后再试", 503),
        queued_upload_body=lambda *args: {},
        optional_set_cookie_headers=lambda c: [],
        file_too_large_error=lambda: ("TOO_LARGE", "", 413),
        internal_server_error=lambda: ("INTERNAL", "", 500),
        reserve_storage=lambda tid, limit_value: None,
        release_storage=lambda tid: None,
        storage_capacity_error_type=ValueError,
        storage_capacity_error=lambda e: ("STORAGE_FULL", "", 507),
        try_reserve_task_slot=lambda tid: False,
        release_task_reservation=lambda tid: None,
    )

    handler._json_error_fields.assert_called_once_with(("QUEUE_FULL", "服务器繁忙，请稍后再试", 503))
    read_mock.assert_not_called()
    validate_mock.assert_not_called()
@pytest.mark.parametrize("failure_type", [
    "timeout",
    "write_error",
    "incomplete",
    "invalid_docx",
    "storage_failure",
    "enqueue_failure",
])
def test_handle_upload_raw_releases_reservation_on_all_failure_paths(failure_type):
    """当上传发生 timeout、write exception、incomplete、invalid docx、storage 或 enqueue 失败时，slot 必须被安全释放。"""
    handler = MagicMock()
    handler.headers = {"Content-Length": "100"}
    handler.client_address = ("127.0.0.1", 12345)

    reservations = set()
    queue_cond = threading.Condition()
    task_queue = OrderedDict()
    max_queue = 1

    def try_res(tid):
        return try_reserve_task_slot(queue_cond, task_queue, lambda: 0, reservations, max_queue, tid)

    def rel_res(tid):
        release_task_reservation(queue_cond, reservations, tid)

    def read_exact(*args, **kwargs):
        if failure_type == "timeout":
            raise TimeoutError("read timeout")
        elif failure_type == "write_error":
            raise OSError("disk write error")
        elif failure_type == "incomplete":
            return 50  # written != length
        return 100

    def validate_docx(*args, **kwargs):
        if failure_type == "invalid_docx":
            err = Exception("invalid docx")
            err.code = "DOCX_INVALID"
            err.message = "not a docx"
            err.status = 400
            raise err

    def reserve_storage(tid, length):
        if failure_type == "storage_failure":
            raise ValueError("storage capacity exceeded")

    def enqueue_task_mock(*args, **kwargs):
        if failure_type == "enqueue_failure":
            raise OverflowError("QUEUE_FULL")
        return {}

    handle_upload_raw(
        handler=handler,
        logger=MagicMock(),
        max_size=1000,
        is_ip_banned=lambda ip: False,
        upload_limit_exceeded=lambda ip: False,
        allow_upload=lambda ip: True,
        principal=lambda h, addr: {"owner_id": "u1"},
        client_ip=lambda h, addr: "127.0.0.1",
        upload_ip_banned_error=lambda: ("IP_BANNED", "", 403),
        upload_limit_exceeded_error=lambda: ("LIMIT", "", 429),
        upload_rate_limited_error=lambda: ("RATE", "", 429),
        upload_request_meta=lambda h: {},
        decode_format_config=lambda h: None,
        format_config_error_type=ValueError,
        validate_requested_processing_mode=lambda c, m: None,
        new_task_id=lambda: "task_test_failure",
        task_upload_dir=lambda t: "dummy_dir",
        task_upload_input_path=lambda t, n: "dummy_path",
        upload_read_timeout_seconds=10,
        read_exact_to_file=read_exact,
        timeout_errors=(TimeoutError,),
        cleanup_incomplete_upload=lambda t, p: None,
        upload_timeout_error=lambda: ("TIMEOUT", "", 504),
        upload_failed_error=lambda: ("FAILED", "", 500),
        incomplete_upload_error=lambda: ("INCOMPLETE", "", 400),
        validate_docx_upload=validate_docx,
        docx_validation_error_type=Exception,
        docx_validation_limits={},
        detect_docx_complexity=lambda p: [],
        ensure_workers_started=lambda: None,
        enqueue_task=enqueue_task_mock,
        queue_full_error=lambda e: ("QUEUE_FULL", "", 503),
        queued_upload_body=lambda *args: {},
        optional_set_cookie_headers=lambda c: [],
        file_too_large_error=lambda: ("TOO_LARGE", "", 413),
        internal_server_error=lambda: ("INTERNAL", "", 500),
        reserve_storage=reserve_storage,
        release_storage=lambda tid: None,
        storage_capacity_error_type=ValueError,
        storage_capacity_error=lambda e: ("STORAGE_FULL", "", 507),
        try_reserve_task_slot=try_res,
        release_task_reservation=rel_res,
    )

    # 无论哪种失败，预占槽位都必须被完全释放，且下一次可以成功预占
    assert len(reservations) == 0
    assert try_res("next_task") is True


def test_eight_concurrent_admissions_cap():
    """8 个 admission 到达系统，第 9 个必须被拒绝。"""
    queue_cond = threading.Condition()
    task_queue = OrderedDict()
    reservations = set()
    max_queue = 8

    # 模拟前 8 个成功
    for i in range(8):
        assert try_reserve_task_slot(queue_cond, task_queue, lambda: 0, reservations, max_queue, f"task_{i}")
    assert len(reservations) == 8

    # 第 9 个必须失败
    assert not try_reserve_task_slot(queue_cond, task_queue, lambda: 0, reservations, max_queue, "task_8")
    assert len(reservations) == 8
