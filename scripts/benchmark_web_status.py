"""Loopback-only, data-free Web status concurrency and spawn microbenchmark.

No production URLs, accounts, tasks, tokens or real documents are used.
Use: python scripts/benchmark_web_status.py
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import multiprocessing
from pathlib import Path
from statistics import median
import sys
import threading
import time
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from docxtool.web.task_route_handlers import handle_status  # noqa: E402


class BenchServer(ThreadingHTTPServer):
    daemon_threads = True
    # Default matches TCPServer; CLI can compare a larger backlog.
    request_queue_size = 5

    def __init__(self, addr, handler):
        super().__init__(addr, handler)
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.reads = 0


class BenchHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def _json(self, value):
        body = json.dumps(value).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json_error_fields(self, error):
        raise AssertionError("isolated benchmark should not generate errors")

    def do_GET(self):
        with self.server.lock:
            self.server.active += 1
            self.server.peak = max(self.server.peak, self.server.active)
        try:
            def state(_task_id, _owner):
                with self.server.lock:
                    self.server.reads += 1
                return {"status": "queued", "phase": "queued"}

            handle_status(
                self, "synthetic",
                is_safe_uuid=lambda _id: True,
                invalid_task_id_error=lambda: (),
                task_not_found_error=lambda: (),
                principal=lambda _headers, _address: {"owner_id": "synthetic"},
                public_task_state=state,
                parsed=urlsplit(self.path),
                max_wait_ms=250,
                poll_interval_seconds=0.05,
            )
        finally:
            with self.server.lock:
                self.server.active -= 1


def _spawn_noop():
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backlog", type=int, choices=(5, 128), default=5)
    args = parser.parse_args()
    BenchServer.request_queue_size = args.backlog
    result = {"scope": "loopback simulation; not production load", "listen_backlog": args.backlog, "status": [], "spawn": []}
    server = BenchServer(("127.0.0.1", 0), BenchHandler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    url = "http://127.0.0.1:%d/status/synthetic?wait_ms=200&known_status=queued&known_phase=queued" % server.server_port
    try:
        for concurrency in (10, 50, 100):
            with server.lock:
                server.peak = 0
                server.reads = 0

            def request():
                started = time.perf_counter()
                try:
                    with urlopen(url, timeout=12) as response:
                        payload = json.loads(response.read())
                    assert payload["status"] == "queued"
                    return ((time.perf_counter() - started) * 1000, None)
                except OSError as exc:
                    return (None, type(exc).__name__)

            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                completed = [future.result() for future in as_completed(
                    [pool.submit(request) for _ in range(concurrency)]
                )]
            elapsed = (time.perf_counter() - started) * 1000
            timings = [elapsed_ms for elapsed_ms, err in completed if err is None]
            failures = sorted(err for _elapsed_ms, err in completed if err is not None)
            ordered = sorted(timings)
            with server.lock:
                peak = server.peak
                reads = server.reads
            row = {
                "concurrency": concurrency,
                "success": len(timings),
                "failures": len(failures),
                "failure_types": sorted(set(failures)),
                "median_ms": round(median(timings), 2) if timings else None,
                "p95_ms": round(ordered[int((len(ordered) - 1) * 0.95)], 2) if ordered else None,
                "wall_ms": round(elapsed, 2),
                "peak_active": peak,
                "state_reads": reads,
            }
            result["status"].append(row)
            print("STATUS", json.dumps(row), flush=True)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)

    ctx = multiprocessing.get_context("spawn")
    for _ in range(5):
        process = ctx.Process(target=_spawn_noop)
        start = time.perf_counter()
        process.start()
        process.join(timeout=10)
        assert process.exitcode == 0
        result["spawn"].append(round((time.perf_counter() - start) * 1000, 2))
    print("SPAWN", result["spawn"], flush=True)
    path = ROOT / "local_recycle" / "test-runs" / "reports" / f"web_round3_pressure_backlog{args.backlog}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPORT", path, flush=True)


if __name__ == "__main__":
    main()
