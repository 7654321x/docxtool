from __future__ import annotations

from types import SimpleNamespace

from docxtool.web.admin_system_page import render_admin_system_page
from docxtool.web.admin_system_routes import handle_system_page
from docxtool.web.server_metrics import empty_system_metrics


def test_dispatch_get_calls_exact_admin_system_handler():
    from docxtool.web.handler_dispatch import dispatch_get

    calls = []
    handler = SimpleNamespace(
        _handle_admin_system=lambda _parsed: calls.append("system"),
        send_error=lambda status: calls.append(status),
    )
    dispatch_get(handler, SimpleNamespace(), "/admin/system")
    dispatch_get(handler, SimpleNamespace(), "/admin/system-extra")
    assert calls == ["system", 404]


def test_system_page_route_checks_admin_before_collecting_metrics():
    calls = []

    def unexpected():
        raise AssertionError("Unauthenticated requests must not collect server metrics")

    handler = SimpleNamespace(_text=lambda *_args: calls.append("render"))
    handle_system_page(
        handler,
        SimpleNamespace(),
        require_admin=lambda _parsed: False,
        collect_metrics=unexpected,
        csrf_input=lambda _token: "",
        render_page=lambda **_kwargs: "<main>server</main>",
    )

    assert calls == []


def test_system_page_route_renders_unknown_fallback_when_collection_fails():
    captured = {}

    class Handler:
        response = None

        def _admin_csrf_token(self, _parsed):
            return "csrf-token"

        def _text(self, body, mime):
            self.response = (body, mime)

    handler = Handler()
    handle_system_page(
        handler,
        SimpleNamespace(),
        require_admin=lambda _parsed: True,
        collect_metrics=lambda: (_ for _ in ()).throw(OSError("metrics unavailable")),
        csrf_input=lambda token: captured.setdefault("csrf", token),
        render_page=lambda **kwargs: captured.update(kwargs) or "<main>unknown</main>",
    )

    assert handler.response == ("<main>unknown</main>", "text/html; charset=utf-8")
    assert captured["csrf"] == "csrf-token"
    assert captured["metrics"]["collection_error"] is True
    assert captured["metrics"]["resources"]["cpu_percent"] is None


def test_server_monitor_page_renders_resources_services_queue_and_storage():
    metrics = {
        "collected_at": "2026-11-30 12:00:00",
        "resources": {
            "cpu_percent": 25.5,
            "cpu_cores": 8,
            "memory_total_bytes": 8 * 1024 ** 3,
            "memory_used_bytes": 6 * 1024 ** 3,
            "memory_percent": 75.0,
            "process_rss_bytes": 512 * 1024 ** 2,
            "disk_total_bytes": 100 * 1024 ** 3,
            "disk_used_bytes": 60 * 1024 ** 3,
            "disk_free_bytes": 40 * 1024 ** 3,
            "disk_percent": 60.0,
        },
        "services": {
            "web_database": True,
            "wps_database": False,
            "wps_format_config": True,
            "workers": True,
            "output_directory": True,
            "log_directory": True,
            "storage_capacity": True,
            "storage_free_space": True,
        },
        "workers": {"ok": True, "alive_count": 4, "expected_count": 4},
        "queue": {
            "queued": 2,
            "processing": 1,
            "capacity": 20,
            "utilization_percent": 10.0,
        },
        "storage": {
            "web_database_bytes": 1024,
            "web_database_wal_bytes": 0,
            "wps_database_bytes": 2048,
            "wps_database_wal_bytes": 128,
            "log_directory_bytes": 4096,
            "file_storage_bytes": 8192,
        },
        "runtime": {
            "version": "8.0.5",
            "build_version": "build-1",
            "git_revision": "revision-1",
            "started_at": "2026-11-30 10:00:00",
            "uptime_seconds": 7200,
        },
        "readiness_ok": False,
    }

    page = render_admin_system_page(metrics=metrics, csrf_input="")

    assert "服务器监控" in page
    assert '<span class="primary-nav-group active">系统运维</span>' in page
    assert 'href="/admin/system" aria-current="page">服务器监控</a>' in page
    assert "25.5%" in page
    assert "75.0%" in page
    assert "WPS 数据库" in page and "异常" in page
    assert "4 / 4" in page
    assert "队列占用率" in page and "10.0%" in page
    assert "Web SQLite WAL" in page
    assert "文件托管存储" in page
    assert "8.0.5" in page
    assert "服务检查未全部通过" in page


def test_handler_system_route_uses_existing_runtime_and_database_paths(monkeypatch):
    import docxtool.web.handler as handler_module
    from docxtool.web.handler import Handler

    captured = {}
    monkeypatch.setattr(handler_module, "sync_app_namespace", lambda _namespace: None)
    monkeypatch.setattr(handler_module, "_DB_PATH", "data/web.sqlite", raising=False)
    monkeypatch.setattr(handler_module, "_WPS_DB_PATH", "data/wps.sqlite", raising=False)
    monkeypatch.setattr(handler_module, "LOG_DIR", "var/log", raising=False)
    monkeypatch.setattr(handler_module, "UPLOAD_DIR", "var/uploads", raising=False)
    monkeypatch.setattr(handler_module, "OUTPUT_DIR", "var/output", raising=False)
    monkeypatch.setattr(handler_module, "WORKER_THREADS", ["worker"], raising=False)
    monkeypatch.setattr(handler_module, "WORKERS_LOCK", "workers-lock", raising=False)
    monkeypatch.setattr(handler_module, "_version_payload", lambda: {"version": "8.0.5"}, raising=False)
    monkeypatch.setattr(handler_module, "_ready_payload", lambda: {"checks": {"database": True}}, raising=False)
    monkeypatch.setattr(handler_module, "_csrf_hidden_input", lambda token: f"csrf={token}", raising=False)
    monkeypatch.setattr(
        handler_module,
        "_server_metrics_collect",
        lambda **kwargs: captured.update(kwargs) or {"collected_at": "now"},
        raising=False,
    )
    monkeypatch.setattr(
        handler_module,
        "_admin_system_render_page",
        lambda **kwargs: "<main>system</main>",
        raising=False,
    )

    handler = object.__new__(Handler)
    handler._require_workspace_admin = lambda _parsed: True
    handler._admin_csrf_token = lambda _parsed: "token"
    handler._text = lambda body, mime: captured.update(response=(body, mime))
    Handler._handle_admin_system(handler, SimpleNamespace())

    assert captured["web_database_path"] == "data/web.sqlite"
    assert captured["wps_database_path"] == "data/wps.sqlite"
    assert captured["log_directory"] == "var/log"
    assert captured["upload_directory"] == "var/uploads"
    assert captured["output_directory"] == "var/output"
    assert captured["runtime"] == {"version": "8.0.5"}
    assert captured["readiness"] == {"checks": {"database": True}}
    assert captured["worker_threads"] == ["worker"]
    assert captured["workers_lock"] == "workers-lock"
    assert captured["response"] == ("<main>system</main>", "text/html; charset=utf-8")


def test_public_health_and_version_payloads_do_not_expose_host_metrics(tmp_path):
    from docxtool.web.health import health_payload, public_version_payload, ready_payload

    ready = ready_payload(
        database_check=lambda: True,
        output_dir=str(tmp_path / "output"),
        log_dir=str(tmp_path / "logs"),
    )
    public_version = public_version_payload({
        "version": "8.0.5",
        "package_version": "8.0.5",
        "build_version": "build-1",
        "cpu_percent": 30.0,
        "memory_total_bytes": 1024,
    })

    assert "cpu_percent" not in str(health_payload())
    assert "cpu_percent" not in str(ready)
    assert "cpu_percent" not in str(public_version)
    assert "memory_total_bytes" not in str(public_version)


def test_server_monitor_page_displays_unknown_instead_of_fake_zero_values():
    page = render_admin_system_page(
        metrics=empty_system_metrics(collected_at=1000),
        csrf_input="",
    )

    assert "指标采集暂时不可用" in page
    assert "未知" in page
    assert "0.0%" not in page
    assert "0 B" not in page
