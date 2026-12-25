"""本地有限并发 smoke 验证。"""
import concurrent.futures
import http.client
import threading
import time
from docxtool.web import app as web_app


def test_local_load_concurrency_50():
    """并发 50 请求 /health 验证本地服务稳定性。"""
    httpd = web_app.ThreadingHTTPServer(("127.0.0.1", 0), web_app.Handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    results = {"success": 0, "controlled_503": 0, "unexpected_5xx": 0, "timeout": 0, "latencies": []}
    try:
        def req(i):
            start = time.time()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", "/health")
                resp = conn.getresponse()
                resp.read()
                return resp.status, time.time() - start
            except Exception:
                return "ERR", time.time() - start
            finally:
                conn.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=50) as executor:
            futs = [executor.submit(req, i) for i in range(50)]
            for f in concurrent.futures.as_completed(futs):
                status, elapsed = f.result()
                results["latencies"].append(elapsed)
                if status == 200:
                    results["success"] += 1
                elif status == 503:
                    results["controlled_503"] += 1
                elif isinstance(status, int) and status >= 500:
                    results["unexpected_5xx"] += 1
                else:
                    results["timeout"] += 1

        assert results["success"] == 50
        assert results["unexpected_5xx"] == 0
        assert results["timeout"] == 0
    finally:
        httpd.shutdown()
        httpd.server_close()
def test_admission_concurrency_8_slots_12_attempts():
    """8 个 slot 面对 12 个并发 admission 请求，严格接受 8 个，拒绝 4 个，无死锁或泄漏。"""
    from collections import OrderedDict
    from docxtool.web.task_queue import try_reserve_task_slot

    queue_cond = threading.Condition()
    task_queue = OrderedDict()
    reservations = set()
    max_queue = 8
    accepted = 0
    rejected = 0
    lock = threading.Lock()

    def attempt(tid):
        nonlocal accepted, rejected
        ok = try_reserve_task_slot(queue_cond, task_queue, lambda: 0, reservations, max_queue, tid)
        with lock:
            if ok:
                accepted += 1
            else:
                rejected += 1

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as executor:
        futures = [executor.submit(attempt, f"t_{i}") for i in range(12)]
        concurrent.futures.wait(futures)

    assert accepted == 8
    assert rejected == 4
    assert len(reservations) == 8
